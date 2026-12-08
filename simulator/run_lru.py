# CODEX START
import argparse

from lru import LRUCache
from workloads import SCENARIOS, generate_accesses


def simulate(accesses, capacity=30):
    cache = LRUCache(capacity)
    stats = {
        "accesses": 0,
        "hits": 0,
        "misses": 0,
        "hot_misses": 0,
        "cold_misses": 0,
        "other_misses": 0,
        "evictions": 0,
    }
    for access in accesses:
        hit, victim = cache.read(access.dev, access.blockno)
        # 준비 단계도 캐시를 채우며 결과 집계는 측정 구간부터 시작합니다.
        if not access.measured:
            continue

        stats["accesses"] += 1
        if hit:
            stats["hits"] += 1
            continue

        stats["misses"] += 1
        if access.kind != "data":
            stats["other_misses"] += 1
        elif access.hot:
            stats["hot_misses"] += 1
        else:
            stats["cold_misses"] += 1
        if victim is not None:
            stats["evictions"] += 1
    return stats


def main():
    parser = argparse.ArgumentParser(description="Replay generated block accesses through LRU.")
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--capacity", type=int, default=30)
    parser.add_argument("--rounds", type=int, default=4)
    parser.add_argument("--hot-blocks", type=int, default=4)
    parser.add_argument("--scan-blocks", type=int, default=64)
    parser.add_argument("--hot-every", type=int, default=8)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()

    if min(args.capacity, args.rounds, args.hot_blocks, args.scan_blocks, args.hot_every) <= 0:
        parser.error("capacity, rounds and block counts must be positive")

    accesses = generate_accesses(args.scenario, args.rounds, args.hot_blocks,
                                 args.scan_blocks, args.hot_every, args.seed)
    stats = simulate(accesses, args.capacity)
    print(f"{args.scenario}: capacity={args.capacity}, rounds={args.rounds}, seed={args.seed}")
    for name, count in stats.items():
        print(f"{name}: {count}")


if __name__ == "__main__":
    main()
# CODEX END
