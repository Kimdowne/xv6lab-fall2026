// user/fragtest.c — 두 파일에 1 KB씩 번갈아 써서 블록이 섞이는지 본다
#include "kernel/types.h"
#include "kernel/fs.h"
#include "kernel/fcntl.h"
#include "kernel/fsinfo.h"
#include "user/user.h"

#define NBLK 8      // 파일마다 쓸 블록 수

char buf[BSIZE];
struct fsinfo fi;

void
show(char *name, int fd)
{
  fsdump(fd, &fi);
  printf("%s: inode %d, %d blocks:", name, fi.inum, fi.nblocks);
  for (int i = 0; i < fi.nblocks; i++)
    printf(" %d", fi.blocks[i]);
  printf("\n  fragments = %d\n", get_fragmentation(fd));
}

int
main(void)
{
  unlink("/f1");
  unlink("/f2");
  int a = open("/f1", O_CREATE | O_RDWR);
  int b = open("/f2", O_CREATE | O_RDWR);

  for (int i = 0; i < NBLK; i++) {   // f1, f2, f1, f2, ... 한 블록씩
    memset(buf, 'A' + i, BSIZE);
    write(a, buf, BSIZE);
    write(b, buf, BSIZE);
  }

  // 5.1.2 답변 확인용
  /*
  for (int i = 0; i < NBLK; i++) {
  memset(buf, 'A' + i, BSIZE);
  write(a, buf, BSIZE);
  }

  for (int i = 0; i < NBLK; i++) {
    memset(buf, 'A' + i, BSIZE);
    write(b, buf, BSIZE);
  }
  */
  show("f1", a);
  show("f2", b);
  close(a);
  close(b);
  exit(0);
}
