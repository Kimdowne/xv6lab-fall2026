// Buffer cache.
//
// The buffer cache is a linked list of buf structures holding
// cached copies of disk block contents.  Caching disk blocks
// in memory reduces the number of disk reads and also provides
// a synchronization point for disk blocks used by multiple processes.
//
// Interface:
// * To get a buffer for a particular disk block, call bread.
// * After changing buffer data, call bwrite to write it to disk.
// * When done with the buffer, call brelse.
// * Do not use the buffer after calling brelse.
// * Only one process at a time can use a buffer,
//     so do not keep them longer than necessary.

#include "types.h"
#include "param.h"
#include "spinlock.h"
#include "sleeplock.h"
#include "riscv.h"
#include "defs.h"
#include "fs.h"
#include "buf.h"
// CODEX START
#include "proc.h"
#include "cachetrace.h"
// CODEX END

struct {
  struct spinlock lock;
  struct buf buf[NBUF];

  // Linked list of all buffers, through prev/next.
  // Sorted by how recently the buffer was used.
  // head.next is most recent, head.prev is least.
  struct buf head;
} bcache;

// CODEX START
static int trace_pid;
static uint trace_seq;
static int trace_measured;
static int trace_lecture;

struct trace_eviction {
  int dev;
  int blockno;
  uint hits;
  uint last;
  uint previous;
};

int
cachetrace(int operation)
{
  int pid = myproc()->pid;
  if (operation == CACHE_TRACE_BEGIN || operation == CACHE_TRACE_LECTURE_BEGIN) {
    uint devices[NBUF], blocks[NBUF];
    int count = 0;

    acquire(&bcache.lock);
    if (__atomic_load_n(&trace_pid, __ATOMIC_RELAXED) != 0) {
      release(&bcache.lock);
      return -1;
    }
    // 초기 순서를 재생할 수 있도록 사용 중인 버퍼가 없는 시점만 허용합니다.
    for (struct buf *b = bcache.head.prev; b != &bcache.head; b = b->prev) {
      if (b->refcnt != 0) {
        release(&bcache.lock);
        return -1;
      }
      if (b->valid) {
        devices[count] = b->dev;
        blocks[count] = b->blockno;
        count++;
      }
    }
    // 현재 세션에서 관측한 캐시 체류 이력만 기록합니다.
    for (int i = 0; i < NBUF; i++) {
      bcache.buf[i].trace_hits = 0;
      bcache.buf[i].trace_last = 0;
      bcache.buf[i].trace_previous = 0;
    }
    trace_seq = 0;
    trace_measured = 0;
    trace_lecture = operation == CACHE_TRACE_LECTURE_BEGIN;
    __atomic_store_n(&trace_pid, pid, __ATOMIC_RELAXED);
    release(&bcache.lock);

    if (!trace_lecture) {
      printk("CT BEGIN 2 %d\n", NBUF);
      for (int i = 0; i < count; i++)
        printk("CT INIT %u %u\n", devices[i], blocks[i]);
    }
    return 0;
  }

  if (__atomic_load_n(&trace_pid, __ATOMIC_RELAXED) != pid)
    return -1;
  if (operation == CACHE_TRACE_MEASURE && !trace_measured) {
    trace_measured = 1;
    printk(trace_lecture ? "=== RUN ===\n" : "CT MEASURE\n");
    return 0;
  }
  if (operation == CACHE_TRACE_END && trace_measured) {
    if (trace_lecture)
      printk("=== END ===\n");
    else
      printk("CT END %u\n", trace_seq);
  } else if (operation == CACHE_TRACE_ABORT) {
    printk("CT ABORT\n");
  } else {
    return -1;
  }
  __atomic_store_n(&trace_pid, 0, __ATOMIC_RELAXED);
  return 0;
}
// CODEX END

void
binit(void)
{
  struct buf *b;

  initlock(&bcache.lock, "bcache");

  // Create linked list of buffers
  bcache.head.prev = &bcache.head;
  bcache.head.next = &bcache.head;
  for (b = bcache.buf; b < bcache.buf + NBUF; b++) {
    b->next = bcache.head.next;
    b->prev = &bcache.head;
    initsleeplock(&b->lock, "buffer");
    bcache.head.next->prev = b;
    bcache.head.next = b;
  }
}

// Look through buffer cache for block on device dev.
// If not found, allocate a buffer.
// In either case, return locked buffer.
static struct buf *
// CODEX START
bget(uint dev, uint blockno, struct trace_eviction *eviction)
// CODEX END
{
  struct buf *b;

  acquire(&bcache.lock);

  // Is the block already cached?
  for (b = bcache.head.next; b != &bcache.head; b = b->next) {
    if (b->dev == dev && b->blockno == blockno) {
      b->refcnt++;
      release(&bcache.lock);
      acquiresleep(&b->lock);
      return b;
    }
  }

  // Not cached.
  // Recycle the least recently used (LRU) unused buffer.
  for (b = bcache.head.prev; b != &bcache.head; b = b->prev) {
    if (b->refcnt == 0) {
      // CODEX START
      if (eviction && b->valid) {
        eviction->dev = b->dev;
        eviction->blockno = b->blockno;
        eviction->hits = b->trace_hits;
        eviction->last = b->trace_last;
        eviction->previous = b->trace_previous;
      }
      b->trace_hits = 0;
      b->trace_last = 0;
      b->trace_previous = 0;
      // CODEX END
      b->dev = dev;
      b->blockno = blockno;
      b->valid = 0;
      b->refcnt = 1;
      release(&bcache.lock);
      acquiresleep(&b->lock);
      return b;
    }
  }
  panic("bget: no buffers");
}

// Return a locked buf with the contents of the indicated block.
// CODEX START
static struct buf *
bread_trace(uint dev, uint blockno, uint inum, uint logical)
{
  int owner = __atomic_load_n(&trace_pid, __ATOMIC_RELAXED);
  struct proc *p = owner ? myproc() : 0;
  int tracing = p && p->pid == owner;
  int extended = tracing && !trace_lecture;
  struct trace_eviction victim = {.dev = -1, .blockno = -1};
  struct buf *b = bget(dev, blockno, extended ? &victim : 0);

  // 교체 후보의 이력은 직전 상태로 출력하고 현재 버퍼에는 이번 접근을 기록합니다.
  if (extended) {
    b->trace_previous = b->trace_last;
    b->trace_last = ++trace_seq;
    if (b->valid)
      b->trace_hits++;
    printk("CT READ %u %u %u %u %u %d %d %d %u %u %u\n", trace_seq, dev,
           blockno, inum, logical, b->valid, victim.dev, victim.blockno,
           victim.hits, victim.last, victim.previous);
  } else if (tracing) {
    printk("B %u %d\n", blockno, b->valid);
  }
  if (!b->valid) {
    virtio_disk_rw(b, 0);
    b->valid = 1;
  }
  return b;
}

struct buf *
bread(uint dev, uint blockno)
{
  return bread_trace(dev, blockno, 0, 0);
}

struct buf *
bread_data(uint dev, uint blockno, uint inum, uint logical)
{
  return bread_trace(dev, blockno, inum, logical);
}
// CODEX END

// Write b's contents to disk.  Must be locked.
// Only the log calls bwrite.
void
bwrite(struct buf *b)
{
  if (!holdingsleep(&b->lock))
    panic("bwrite");
  virtio_disk_rw(b, 1);
}

// Release a locked buffer.
// Move to the head of the most-recently-used list.
void
brelse(struct buf *b)
{
  if (!holdingsleep(&b->lock))
    panic("brelse");

  releasesleep(&b->lock);

  acquire(&bcache.lock);
  b->refcnt--;
  if (b->refcnt == 0) {
    // no one is waiting for it.
    b->next->prev = b->prev;
    b->prev->next = b->next;
    b->next = bcache.head.next;
    b->prev = &bcache.head;
    bcache.head.next->prev = b;
    bcache.head.next = b;
  }

  release(&bcache.lock);
}

void
bpin(struct buf *b)
{
  acquire(&bcache.lock);
  b->refcnt++;
  release(&bcache.lock);
}

void
bunpin(struct buf *b)
{
  acquire(&bcache.lock);
  b->refcnt--;
  release(&bcache.lock);
}
