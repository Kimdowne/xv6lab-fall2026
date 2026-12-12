// fsdump이 사용자에게 돌려주는 파일 정보 (커널과 사용자가 함께 씀)
struct fsinfo {
  uint inum;            // inode 번호
  short type;           // T_FILE, T_DIR, T_DEVICE
  short nlink;
  uint size;            // 바이트
  uint nblocks;         // 데이터 블록 수 (간접 블록 자체는 뺌)
  uint indirect;        // 간접 블록 번호 (없으면 0)
  uint blocks[NDIRECT + NINDIRECT]; // 파일의 0번째, 1번째, ... 블록 번호
};