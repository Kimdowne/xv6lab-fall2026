# CODEX START
from dataclasses import dataclass
import random


SCENARIOS = ("no-scan", "scanhot", "interleaved", "phase")


@dataclass(frozen=True)
class Access:
    dev: int
    blockno: int
    kind: str
    file_id: str
    logical_block: int
    hot: bool
    measured: bool


def file_reads(file_id, blocks, hot, measured):
    for logical_block, blockno in enumerate(blocks):
        yield Access(1, blockno, "data", file_id, logical_block, hot, measured)


def generate_accesses(scenario, rounds=4, hot_blocks=4, scan_blocks=64, hot_every=8, seed=1):
    if scenario not in SCENARIOS:
        raise ValueError("unknown scenario")
    if min(rounds, hot_blocks, scan_blocks, hot_every) <= 0:
        raise ValueError("rounds and block counts must be positive")

    # seed는 블록 번호를 바꾸고 같은 설정의 Cold 순서를 대조군 간에 같게 유지합니다.
    rng = random.Random(seed)
    cold_count = rounds * scan_blocks if scenario in ("scanhot", "interleaved") else 0
    blocks = rng.sample(range(1, (2 * hot_blocks + cold_count + 1) * 4),
                        2 * hot_blocks + cold_count)
    hot = blocks[:hot_blocks]
    next_hot = blocks[hot_blocks:2 * hot_blocks]
    cold = blocks[2 * hot_blocks:]

    yield from file_reads("hot", hot, hot=True, measured=False)

    for round_index in range(rounds):
        if scenario in ("scanhot", "interleaved"):
            start = round_index * scan_blocks
            scan = cold[start:start + scan_blocks]
            for offset in range(0, scan_blocks, hot_every):
                chunk = scan[offset:offset + hot_every]
                file_id = f"cold-{round_index}-{offset}"
                yield from file_reads(file_id, chunk, hot=False, measured=True)
                if scenario == "interleaved" and offset + len(chunk) < scan_blocks:
                    yield from file_reads("hot", hot, hot=True, measured=True)

        if scenario == "phase" and round_index >= rounds // 2:
            yield from file_reads("next-hot", next_hot, hot=True, measured=True)
        else:
            yield from file_reads("hot", hot, hot=True, measured=True)
# CODEX END
