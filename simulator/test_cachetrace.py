# CODEX START
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cache_trace import BlockRead, Trace, load_trace, verify_lru
from train_cachetrace import ADMIT, BYPASS, TraceEnvironment, benchmark_replays, evaluate, train


class CacheTraceTests(unittest.TestCase):
    def test_parse_and_verify_small_trace(self):
        content = """CACHEWORK RUN scan 1 1 4
CT BEGIN 1 1
CT INIT 1 10
CT READ 1 1 10 2 0 1 -1 -1
CT MEASURE
CT READ 2 1 20 3 0 0 1 10
CT END 2
CACHEWORK DONE
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "trace.log"
            path.write_text(content, encoding="utf-8")
            trace = load_trace(path)
            verify_lru(trace)
            self.assertEqual(evaluate(trace, [ADMIT] * 8)["misses"], 1)

            path.write_text(content.replace("READ 2", "READ 3"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "sequence"):
                load_trace(path)

            path.write_text(content.replace("CACHEWORK DONE", ""), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "unfinished"):
                load_trace(path)

    def test_lecture_replay_warms_cache_before_comparing_hits(self):
        warmup = "".join(f"B {block} 1\n" for block in range(1, 31))
        content = ("CACHEWORK RUN scan 1 1 4\n" + warmup +
                   "=== RUN ===\nB 1 1\nB 31 0\nB 2 0\n=== END ===\nCACHEWORK DONE\n")
        with TemporaryDirectory() as directory:
            path = Path(directory) / "lecture.log"
            path.write_text(content, encoding="utf-8")
            trace = load_trace(path, "lecture")
            verify_lru(trace)
            self.assertEqual(evaluate(trace, [ADMIT] * 4)["misses"], 2)
            self.assertEqual(TraceEnvironment(trace).advance(0.99)[0], 0)

            path.write_text(content.replace("B 30 1\n", ""), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "incomplete LRU warmup"):
                load_trace(path, "lecture")

            path.write_text(content.replace("B 31 0", "B 31 1"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "xv6 hit"):
                verify_lru(load_trace(path, "lecture"))

    def test_extended_trace_records_victim_hits_and_access_positions(self):
        content = """CACHEWORK RUN scan 1 1 4
CT BEGIN 2 1
CT INIT 1 10
CT READ 1 1 10 2 0 1 -1 -1 0 0 0
CT READ 2 1 10 2 0 1 -1 -1 0 0 0
CT MEASURE
CT READ 3 1 20 3 0 0 1 10 2 2 1
CT READ 4 1 10 2 0 0 1 20 0 3 0
CT END 4
CACHEWORK DONE
"""
        with TemporaryDirectory() as directory:
            path = Path(directory) / "v2.log"
            path.write_text(content, encoding="utf-8")
            trace = load_trace(path)
            self.assertEqual(trace.version, 2)
            verify_lru(trace)
            self.assertEqual(trace.reads[2].victim_history, (2, 2, 1))
            result = evaluate(trace, [ADMIT, ADMIT, ADMIT, ADMIT, BYPASS, ADMIT, ADMIT, ADMIT],
                              "resident")
            self.assertEqual((result["misses"], result["initial_hot_misses"]), (1, 0))

            path.write_text(content.replace("1 10 2 2 1", "1 10 1 2 1"), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "xv6 history"):
                verify_lru(load_trace(path))

    def test_resident_hit_survives_the_recent_history_window(self):
        warm_reads = [
            BlockRead(1, 10, 0, 0, True, None, False),
            BlockRead(1, 10, 0, 0, True, None, False),
        ]
        warm_reads += [BlockRead(1, 20, 0, 0, True, None, False)] * 128
        new_read = BlockRead(1, 30, 0, 0, False, None, True)
        trace = Trace(("scan", 1, 1, 4), 2, [(1, 10), (1, 20)],
                      warm_reads + [new_read], "lecture")
        self.assertEqual(TraceEnvironment(trace, "window").advance(0.99)[0], 0)
        self.assertEqual(TraceEnvironment(trace, "resident").advance(0.99)[0], 2)

    def test_bypass_changes_future_hit_and_learns(self):
        trace = Trace(("scan", 1, 1, 4), 1, [(1, 10)], [
            BlockRead(1, 10, 2, 0, True, None, False),
            BlockRead(1, 10, 2, 0, True, None, False),
            BlockRead(1, 20, 3, 0, False, (1, 10), True),
            BlockRead(1, 10, 2, 0, False, (1, 20), True),
        ])
        verify_lru(trace)
        env = TraceEnvironment(trace)
        self.assertEqual(env.advance(0.9)[0], 4)
        self.assertEqual(env.step(BYPASS, 0.9), (None, -1.0, 2))
        self.assertEqual(env.misses, 1)
        self.assertEqual(evaluate(trace, [ADMIT] * 8)["misses"], 2)
        _, visits, policy = train([trace], epochs=200, alpha=0.2,
                                  gamma=0.9, epsilon=0.3, seed=2)
        self.assertTrue(all(visits[4]))
        self.assertEqual(policy[4], BYPASS)
        self.assertEqual(evaluate(trace, policy)["misses"], 1)


    def test_extended_state_retains_earlier_input_and_candidate_age(self):
        old = BlockRead(1, 7, 2, 0, False, None, False)
        warm = BlockRead(1, 10, 3, 0, False, None, False)
        repeated = BlockRead(1, 20, 4, 0, True, None, False)
        target = BlockRead(1, 7, 2, 0, False, None, True)
        trace = Trace(("reuse", 1, 1, 4), 2, [], [old, warm] + [repeated] * 128 + [target])
        self.assertEqual(TraceEnvironment(trace, "resident").advance(0.99)[0], 0)
        self.assertEqual(TraceEnvironment(trace, "resident", profile="incoming").advance(0.99)[0], 4)
        env = TraceEnvironment(trace, "resident", profile="combined")
        self.assertEqual(env.advance(0.99)[0], 16)
        self.assertEqual(env.candidate_counts[(1, 10)], 0)
        self.assertEqual(env.last_resident_read[(1, 10)], 2)

    def test_timed_state_requires_ticks_and_observes_interarrival_gap(self):
        def trace_at(tick):
            reads = [BlockRead(1, 10, 2, 0, False, None, False, tick=1),
                     BlockRead(1, 20, 3, 0, False, None, True, tick=tick)]
            return Trace(("scan", 1, 1, 4), 1, [], reads)
        short = TraceEnvironment(trace_at(2), profile="timed").advance(0.99)[0]
        long = TraceEnvironment(trace_at(4), profile="timed").advance(0.99)[0]
        self.assertEqual((short, long), (12, 25))
        with self.assertRaisesRegex(ValueError, "request ticks"):
            TraceEnvironment(trace_at(None), profile="timed")

    def test_hit_miss_reward_includes_all_hits_between_decisions(self):
        trace = Trace(("scan", 1, 1, 4), 1, [(1, 10)], [
            BlockRead(1, 20, 3, 0, False, (1, 10), True),
            BlockRead(1, 10, 2, 0, True, None, True),
            BlockRead(1, 10, 0, 0, True, None, True),
            BlockRead(1, 30, 0, 0, False, (1, 10), True),
        ])
        env = TraceEnvironment(trace, reward="hit-miss")
        state, reward, steps = env.step(BYPASS, 0.9)
        self.assertIsNone(state)
        self.assertAlmostEqual(reward, -1 + 0.9 + 0.9 ** 2 - 0.9 ** 3)
        self.assertEqual((steps, env.misses, env.bypasses), (4, 2, 1))

    def test_reuse_bonus_is_paid_once_for_each_pending_block(self):
        for action, key in ((ADMIT, 20), (BYPASS, 10)):
            trace = Trace(("scan", 1, 1, 4), 1, [(1, 10)], [
                BlockRead(1, 20, 3, 0, False, (1, 10), True),
                BlockRead(1, key, 3, 0, True, None, True),
                BlockRead(1, key, 3, 0, True, None, True),
            ])
            env = TraceEnvironment(trace, reward="reuse")
            state, reward, steps = env.step(action, 0.9)
            self.assertIsNone(state)
            self.assertAlmostEqual(reward, -0.1)
            self.assertEqual(steps, 3)
            self.assertEqual(env.misses, 1)

    def test_reuse_credit_is_cleared_when_block_is_evicted(self):
        trace = Trace(("scan", 1, 1, 4), 1, [(1, 10)], [
            BlockRead(1, 20, 3, 0, False, (1, 10), True),
            BlockRead(1, 30, 0, 0, False, (1, 20), True),
            BlockRead(1, 20, 0, 0, False, (1, 30), True),
            BlockRead(1, 20, 0, 0, True, None, True),
        ])
        result = TraceEnvironment(trace, reward="reuse").step(ADMIT, 0.9)
        self.assertEqual(result[0], None)
        self.assertAlmostEqual(result[1], -1 - 0.9 - 0.9 ** 2)
        self.assertEqual(result[2], 4)


    def test_training_keeps_reuse_reward_across_traces_and_epochs(self):
        reads = [BlockRead(1, 20, 3, 0, False, (1, 10), True),
                 BlockRead(1, 10, 2, 0, False, (1, 20), True)]
        traces = [Trace(("scan", 1, seed, 4), 1, [(1, 10)], reads) for seed in (1, 2)]
        with patch("train_cachetrace.TraceEnvironment", wraps=TraceEnvironment) as env:
            train(traces, epochs=2, alpha=0.1, gamma=0.99, epsilon=0.2, seed=7, reward="reuse")
        self.assertEqual([call.kwargs["reward"] for call in env.call_args_list], ["reuse"] * 4)


    def test_timed_replay_preserves_lru_counts_and_starts_fresh(self):
        reads = [BlockRead(1, 10, 2, 0, True, None, False),
                 BlockRead(1, 20, 3, 0, False, (1, 10), True),
                 BlockRead(1, 10, 2, 0, False, (1, 20), True)]
        trace = Trace(("scan", 1, 1, 4), 1, [(1, 10)], reads)
        self.assertEqual(evaluate(trace, None), evaluate(trace, [ADMIT] * 8))
        self.assertEqual(evaluate(trace, None)["misses"], 2)
        results = benchmark_replays([trace], {"lru": (None, "baseline"),
                                             "bypass": ([BYPASS] * 8, "baseline")}, 2)
        for result in results.values():
            self.assertEqual(result["reads"], 3)
            self.assertEqual(len(result["cpu_ns"]), 2)
            self.assertEqual(len(result["wall_ns"]), 2)


    def test_bypass_history_distinguishes_requests_long_after_bypass(self):
        first = BlockRead(1, 20, 3, 0, False, (1, 10), True)
        filler = BlockRead(1, 10, 2, 0, True, None, True)
        trace = Trace(("reuse", 1, 1, 4), 1, [(1, 10)], [first] + [filler] * 130 + [first])
        env = TraceEnvironment(trace, "resident", profile="bypass-history")
        self.assertEqual(env.state(), 0)
        state, _, _ = env.step(BYPASS, 0.99)
        self.assertEqual(state, 28)
        self.assertIn(first.key, env.last_bypassed)
        env.read(ADMIT)
        self.assertNotIn(first.key, env.last_bypassed)

    def test_fixed_guard_admits_a_repeated_bypassed_request(self):
        first = BlockRead(1, 20, 3, 0, False, (1, 10), True)
        trace = Trace(("reuse", 1, 1, 4), 1, [(1, 10)], [first] * 3)
        baseline = evaluate(trace, [BYPASS] * 8)
        guarded = evaluate(trace, [BYPASS] * 8, guard_bypass=True)
        self.assertEqual((baseline["misses"], baseline["bypasses"]), (3, 3))
        self.assertEqual((guarded["misses"], guarded["bypasses"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
# CODEX END
