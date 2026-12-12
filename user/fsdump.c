// user/fsdump.c — 파일의 inode 번호, 크기, 블록 번호를 출력
#include "kernel/types.h"
#include "kernel/fs.h"
#include "kernel/fcntl.h"
#include "kernel/fsinfo.h"
#include "user/user.h"

struct fsinfo fi;

int
main(int argc, char *argv[])
{
  for (int i = 1; i < argc; i++) {
    int fd = open(argv[i], O_RDONLY);
    if (fd < 0 || fsdump(fd, &fi) < 0) {
      printf("fsdump: %s failed\n", argv[i]);
      exit(1);
    }
    close(fd);
    printf("%s: inode %d, type %d, nlink %d, size %d, %d blocks\n",
           argv[i], fi.inum, fi.type, fi.nlink, fi.size, fi.nblocks);
    printf("  blocks:");
    for (int j = 0; j < fi.nblocks; j++)
      printf(" %d", fi.blocks[j]);
    if (fi.indirect)
      printf("  (indirect %d)", fi.indirect);
    printf("\n");
  }
  exit(0);
}
