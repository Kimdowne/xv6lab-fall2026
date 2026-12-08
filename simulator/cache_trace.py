# CODEX START
from dataclasses import dataclass

from lru import LRUCache


@dataclass
class BlockRead:
    dev: int
    blockno: int
    inum: int
    logical: int
    hit: bool
    victim: tuple | None
    measured: bool
    victim_history: tuple | None = None
    tick: int | None = None

    @property
    def key(self):
        return self.dev, self.blockno


@dataclass
class Trace:
    workload: tuple
    capacity: int
    initial: list
    reads: list
    format: str = "ct"
    version: int = 1


def load_lecture_trace(path):
    workload = None
    reads = []
    measured = ended = done = False
    warm_blocks = set()
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            fields = line.split()
            if fields[:2] == ["CACHEWORK", "ERROR"] or fields == ["CT", "ABORT"]:
                raise ValueError(line.strip())
            if fields[:2] == ["CACHEWORK", "RUN"]:
                if workload is not None or len(fields) != 6:
                    raise ValueError("expected one workload header")
                workload = fields[2], *(int(value) for value in fields[3:])
            elif fields == ["===", "RUN", "==="]:
                if workload is None or measured or len(warm_blocks) < 30:
                    raise ValueError("incomplete LRU warmup or duplicate RUN marker")
                measured = True
            elif fields == ["===", "END", "==="]:
                if not measured or ended:
                    raise ValueError("misplaced END marker")
                ended = True
            elif fields == ["CACHEWORK", "DONE"]:
                if not ended or done:
                    raise ValueError("misplaced workload completion")
                done = True
            elif fields and fields[0] == "B":
                if workload is None or ended or len(fields) != 3:
                    raise ValueError("misplaced or invalid lecture record")
                blockno, hit = map(int, fields[1:])
                if blockno < 0 or hit not in (0, 1):
                    raise ValueError("invalid block or hit flag")
                if not measured:
                    warm_blocks.add(blockno)
                reads.append(BlockRead(1, blockno, 0, 0, bool(hit), None, measured))
    if not done or not any(access.measured for access in reads):
        raise ValueError("unfinished lecture trace")
    return Trace(workload, 30, [], reads, "lecture")


def load_trace(path, trace_format="ct"):
    if trace_format == "lecture":
        return load_lecture_trace(path)
    workload = None
    capacity = None
    version = None
    initial = []
    reads = []
    measured = ended = done = False
    with path.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            fields = line.split()
            if fields[:2] == ["CACHEWORK", "ERROR"]:
                raise ValueError(line.strip())
            if fields[:2] == ["CACHEWORK", "RUN"]:
                if workload is not None or len(fields) != 6:
                    raise ValueError("expected one workload header")
                workload = fields[2], *(int(value) for value in fields[3:])
            if fields == ["CACHEWORK", "DONE"]:
                if not ended or done:
                    raise ValueError("misplaced workload completion")
                done = True
            if not fields or fields[0] != "CT":
                continue
            if ended:
                raise ValueError("unexpected record after end")
            event = fields[1]
            if event == "BEGIN":
                if capacity is not None or workload is None or fields[2] not in ("1", "2"):
                    raise ValueError("unexpected trace header")
                version = int(fields[2])
                capacity = int(fields[3])
                if capacity <= 0:
                    raise ValueError("invalid cache capacity")
            elif capacity is None:
                raise ValueError("missing trace header")
            elif event == "INIT":
                if reads or measured:
                    raise ValueError("misplaced initial cache record")
                key = tuple(map(int, fields[2:]))
                if len(key) != 2 or min(key) < 0 or key in initial or len(initial) >= capacity:
                    raise ValueError("invalid initial cache record")
                initial.append(key)
            elif event == "MEASURE":
                if measured:
                    raise ValueError("duplicate measurement marker")
                measured = True
            elif event == "READ":
                values = list(map(int, fields[2:]))
                if len(values) != (11 if version == 2 else 8):
                    raise ValueError("wrong read record size")
                seq, dev, blockno, inum, logical, hit, vdev, vblock = values[:8]
                if seq != len(reads) + 1 or hit not in (0, 1):
                    raise ValueError("bad read sequence or hit flag")
                if min(dev, blockno, inum, logical) < 0 or (vdev < 0) != (vblock < 0):
                    raise ValueError("bad block or victim identity")
                victim = None if vdev < 0 else (vdev, vblock)
                history = tuple(values[8:]) if version == 2 else None
                if history is not None:
                    hits, last, previous = history
                    if hits < 0 or not 0 <= previous <= last < seq:
                        raise ValueError("invalid victim history")
                reads.append(BlockRead(dev, blockno, inum, logical, bool(hit), victim, measured,
                                       history))
            elif event == "END":
                if not measured or int(fields[2]) != len(reads) or not any(r.measured for r in reads):
                    raise ValueError("missing measurements or wrong read count")
                ended = True
            else:
                raise ValueError(f"unexpected trace record: {event}")
    if not ended or not done:
        raise ValueError("unfinished trace")
    return Trace(workload, capacity, initial, reads, version=version)


def initial_cache(trace):
    cache = LRUCache(trace.capacity)
    for key in trace.initial:
        cache.read(*key)
    return cache


def verify_lru(trace):
    # 기존 LRU 기록은 비교에만 사용하고 학습 정책의 미스는 다시 계산합니다.
    cache = initial_cache(trace)
    history = {}
    for seq, access in enumerate(trace.reads, 1):
        actual = cache.read(*access.key)
        if trace.format == "lecture":
            # 준비 읽기로 초기 캐시 차이가 사라진 뒤에는 적중 여부를 모두 비교합니다.
            if access.measured and actual[0] != access.hit:
                raise ValueError(f"read {seq}: xv6 hit={access.hit}, Python hit={actual[0]}")
            continue
        expected = access.hit, access.victim
        if actual != expected:
            raise ValueError(f"read {seq}: xv6 {expected}, Python {actual}, block {access.key}")
        if trace.version == 2:
            observed_history = history.pop(access.victim, (0, 0, 0))
            if observed_history != access.victim_history:
                raise ValueError(f"read {seq}: xv6 history {access.victim_history}, Python {observed_history}")
            hits, last, _ = history.get(access.key, (0, 0, 0))
            history[access.key] = hits + access.hit, seq, last
# CODEX END
