// CODEX START
#include "kernel/types.h"
#include "kernel/fs.h"
#include "kernel/fcntl.h"
#include "kernel/cachetrace.h"
#include "user/user.h"

#define HOT_FILES 2
#define HOT_BLOCKS 4
#define COLD_FILES 32
#define COLD_BLOCKS 8

static char data[BSIZE];

static void
fail(char *message)
{
  fprintf(2, "CACHEWORK ERROR %s\n", message);
  exit(1);
}

static void
filename(char *name, int file)
{
  strcpy(name, "ct00");
  name[2] = '0' + file / 10;
  name[3] = '0' + file % 10;
}

static char
pattern(int file, int block)
{
  return 1 + file * 3 + block;
}

static void
prepare(void)
{
  for (int file = 0; file < HOT_FILES + COLD_FILES; file++) {
    char name[5];
    filename(name, file);
    int fd = open(name, O_CREATE | O_WRONLY | O_TRUNC);
    if (fd < 0)
      fail("open during preparation");
    int blocks = file < HOT_FILES ? HOT_BLOCKS : COLD_BLOCKS;
    for (int block = 0; block < blocks; block++) {
      memset(data, pattern(file, block), sizeof(data));
      if (write(fd, data, sizeof(data)) != sizeof(data))
        fail("prepare write");
    }
    close(fd);
  }
  sync();
  printf("CACHEWORK PREPARED\n");
}

static void
read_file(int file)
{
  char name[5];
  filename(name, file);
  int fd = open(name, O_RDONLY);
  if (fd < 0)
    fail("open during workload");
  int blocks = file < HOT_FILES ? HOT_BLOCKS : COLD_BLOCKS;
  for (int block = 0; block < blocks; block++) {
    if (read(fd, data, sizeof(data)) != sizeof(data))
      fail("short read");
    char expected = pattern(file, block);
    if (data[0] != expected || data[BSIZE - 1] != expected)
      fail("data check");
  }
  close(fd);
}

static int
number(char *text, int lower, int upper)
{
  if (text[0] == 0)
    fail("empty number");
  int value = 0;
  for (int i = 0; text[i]; i++) {
    if (text[i] < '0' || text[i] > '9')
      fail("invalid number");
    value = value * 10 + text[i] - '0';
    if (value > upper)
      fail("number out of range");
  }
  if (value < lower)
    fail("number out of range");
  return value;
}

int
main(int argc, char **argv)
{
  if (argc == 2 && strcmp(argv[1], "prep") == 0) {
    prepare();
    exit(0);
  }
  int lecture = argc == 6 && strcmp(argv[5], "lecture") == 0;
  if (argc != 5 && !lecture)
    fail("usage: cachework prep | cachework scan|interleaved|reuse|phase rounds seed cold-files [lecture]");

  char *mode = argv[1];
  int interleaved = strcmp(mode, "interleaved") == 0;
  int reuse = strcmp(mode, "reuse") == 0;
  int phase = strcmp(mode, "phase") == 0;
  if (!interleaved && !reuse && !phase && strcmp(mode, "scan") != 0)
    fail("unknown workload");

  int rounds = number(argv[2], 1, 256);
  int seed = number(argv[3], 0, 99999);
  int parts = number(argv[4], 4, 16);
  int stride = 2 * ((seed / COLD_FILES) % (COLD_FILES / 2)) + 1;
  printf("CACHEWORK RUN %s %d %d %d\n", mode, rounds, seed, parts);
  int begin = lecture ? CACHE_TRACE_LECTURE_BEGIN : CACHE_TRACE_BEGIN;
  if (cachetrace(begin) < 0)
    fail("trace start");

  // 초기 스냅샷 없이도 재생할 수 있도록 측정 전에 다른 Cold 블록을 32개 읽습니다.
  if (lecture) {
    for (int i = COLD_FILES - 4; i < COLD_FILES; i++)
      read_file(HOT_FILES + (seed + i * stride) % COLD_FILES);
  }

  // 두 번의 준비 읽기로 Hot 블록의 재사용 이력도 만듭니다.
  int hot = seed % HOT_FILES;
  read_file(hot);
  read_file(hot);
  if (cachetrace(CACHE_TRACE_MEASURE) < 0)
    fail("trace mark");

  for (int round = 0; round < rounds; round++) {
    if (phase && round == rounds / 2)
      hot = 1 - hot;

    // 홀수 간격을 사용해 Cold 파일 전체를 중복 없이 순회한 뒤 반복합니다.
    for (int i = 0; i < parts; i++) {
      int cold = HOT_FILES + (seed + (round * parts + i) * stride) % COLD_FILES;
      read_file(cold);
      if (reuse)
        read_file(cold);
      if (interleaved && i + 1 < parts)
        read_file(hot);
    }
    read_file(hot);
  }

  if (cachetrace(CACHE_TRACE_END) < 0)
    fail("trace stop");
  printf("CACHEWORK DONE\n");
  exit(0);
}
// CODEX END
