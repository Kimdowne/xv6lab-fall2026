# CODEX START
class LRUCache:
    def __init__(self, capacity):
        if capacity <= 0:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        # 블록 키를 가장 오래 사용하지 않은 쪽에서 가장 최근에 사용한 쪽 순서로 둡니다.
        self.blocks = []

    def peek(self, dev, blockno):
        hit = (dev, blockno) in self.blocks
        victim = None
        if not hit and len(self.blocks) == self.capacity:
            victim = self.blocks[0]
        return hit, victim

    def read(self, dev, blockno, admit=True):
        key = (dev, blockno)
        hit, victim = self.peek(dev, blockno)
        if hit:
            self.blocks.remove(key)
        elif not admit:
            return False, None
        elif victim is not None:
            self.blocks.pop(0)

        # 순차 읽기의 버퍼 반환으로 새 블록과 적중 블록을 모두 MRU 쪽에 놓습니다.
        self.blocks.append(key)
        return hit, victim
# CODEX END
