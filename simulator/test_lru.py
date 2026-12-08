# CODEX START
from pathlib import Path
import unittest

from lru import LRUCache
from run_lru import simulate
from workloads import Access, generate_accesses


class LRUCacheTests(unittest.TestCase):
    def test_hand_calculated_sequence(self):
        cache = LRUCache(2)
        results = [cache.read(1, block) for block in (10, 20, 10, 30, 20, 10)]
        self.assertEqual(results, [
            (False, None), (False, None), (True, None),
            (False, (1, 20)), (False, (1, 10)), (False, (1, 30)),
        ])

    def test_block_key_includes_device(self):
        cache = LRUCache(2)
        self.assertEqual(cache.read(1, 10), (False, None))
        self.assertEqual(cache.read(2, 10), (False, None))
        self.assertEqual(cache.read(1, 10), (True, None))
        self.assertEqual(cache.read(1, 20), (False, (2, 10)))

    def test_metadata_uses_a_cache_slot(self):
        accesses = [
            Access(1, 10, "data", "hot", 0, True, False),
            Access(1, 20, "indirect", "scan", 0, False, True),
            Access(1, 10, "data", "hot", 0, True, True),
        ]
        stats = simulate(accesses, capacity=1)
        self.assertEqual((stats["misses"], stats["other_misses"], stats["hot_misses"]),
                         (2, 1, 1))


class WorkloadTests(unittest.TestCase):
    def test_scan_and_interleaved_have_the_same_cold_order(self):
        scan = list(generate_accesses("scanhot", seed=42))
        interleaved = list(generate_accesses("interleaved", seed=42))
        self.assertEqual(scan, list(generate_accesses("scanhot", seed=42)))
        self.assertNotEqual(scan, list(generate_accesses("scanhot", seed=43)))
        self.assertEqual([a for a in scan if not a.hot], [a for a in interleaved if not a.hot])
        self.assertEqual(len({a.blockno for a in scan if not a.hot}), 256)

    def test_default_workload_counts(self):
        for scenario, expected in {
            "no-scan": (16, 16, 0, 0, 0),
            "scanhot": (272, 0, 272, 16, 256),
            "interleaved": (384, 128, 256, 0, 256),
            "phase": (16, 12, 4, 4, 0),
        }.items():
            with self.subTest(scenario=scenario):
                stats = simulate(generate_accesses(scenario))
                keys = ("accesses", "hits", "misses", "hot_misses", "cold_misses")
                self.assertEqual(tuple(stats[key] for key in keys), expected)

    def test_interleaved_keeps_a_partial_final_chunk(self):
        accesses = list(generate_accesses("interleaved", rounds=1, hot_blocks=1,
                                          scan_blocks=5, hot_every=3))
        measured = [a for a in accesses if a.measured]
        self.assertEqual([a.hot for a in measured], [False] * 3 + [True] + [False] * 2 + [True])
        self.assertEqual([a.logical_block for a in measured if not a.hot], [0, 1, 2, 0, 1])


class Xv6TraceTests(unittest.TestCase):
    def test_stock_xv6_reads_and_victims_match(self):
        # 실제 커널의 초기 캐시와 읽기 순서를 재생해 적중 여부 및 교체 블록을 비교합니다.
        trace = Path(__file__).resolve().parents[1] / "reports/lru_xv6_reference.log"
        expected = {"no-scan": (80, 10), "scanhot": (392, 78), "interleaved": (483, 74)}
        completed = set()
        with trace.open(encoding="utf-8") as stream:
            for line in stream:
                fields = line.split()
                if not fields or fields[0].startswith("#"):
                    continue
                event = fields[0]
                if event == "CASE":
                    case = fields[1]
                    cache = LRUCache(30)
                    reads = misses = snapshot_count = 0
                elif event == "CACHE":
                    dev, blockno, valid, refs = map(int, fields[1:])
                    self.assertEqual(refs, 0)
                    if valid:
                        cache.read(dev, blockno)
                    snapshot_count += 1
                elif event == "READ":
                    dev, blockno, valid, victim_dev, victim_block = map(int, fields[1:])
                    victim = None if victim_dev < 0 else (victim_dev, victim_block)
                    reads += 1
                    misses += not valid
                    self.assertEqual(cache.read(dev, blockno), (bool(valid), victim),
                                     f"{case}, read {reads}, block {(dev, blockno)}")
                elif event == "MATCH":
                    self.assertEqual(snapshot_count, 30)
                    self.assertEqual((reads, misses), expected[case])
                    completed.add(case)
        self.assertEqual(completed, set(expected))


if __name__ == "__main__":
    unittest.main()
# CODEX END
