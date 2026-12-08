# CODEX START
import argparse
from collections import Counter, deque
import json
from math import prod
from pathlib import Path
import random
from statistics import median
from time import perf_counter_ns, process_time_ns

from cache_trace import initial_cache, load_trace, verify_lru


ADMIT = 0
BYPASS = 1
HISTORY = 128
STATE_PROFILES = ("baseline", "incoming", "candidate", "combined", "bypass-history", "timed")
REWARDS = ("miss", "reuse", "hit-miss")


def state_dimensions(trace_format, profile):
    if trace_format == "lecture":
        if profile != "baseline":
            raise ValueError("extended state profiles require CT file access information")
        return (("victim_reused", 2), ("incoming_seen", 2))
    if profile in ("candidate", "combined", "bypass-history", "timed"):
        features = (("victim_frequent", 2), ("victim_age", 3))
    else:
        features = (("victim_reused", 2),)
    if profile == "bypass-history":
        features += (("incoming_last_action", 3),)
    elif profile in ("incoming", "combined", "timed"):
        features += (("incoming_history", 3),)
    else:
        features += (("incoming_seen", 2),)
    features += (("sequential", 2),)
    if profile == "timed":
        features += (("request_gap", 2),)
    return features


class TraceEnvironment:
    def __init__(self, trace, victim_feature="window", *, profile="baseline", reward="miss",
                 track_bypass=False):
        self.use_candidate = profile in ("candidate", "combined", "bypass-history", "timed")
        self.use_incoming = profile in ("incoming", "combined", "bypass-history", "timed")
        self.use_last_action = profile == "bypass-history"
        self.track_bypass = track_bypass or self.use_last_action
        self.last_bypassed = set()
        self.timed = profile == "timed"
        if self.timed:
            previous_tick = -1
            for access in trace.reads:
                if access.tick is None or access.tick < previous_tick:
                    raise ValueError("timed state requires ordered, nonnegative request ticks")
                previous_tick = access.tick
        self.reward_all_hits = reward == "hit-miss"
        self.reward_reuse = reward == "reuse"
        self.pending_reuse = set()
        self.seen_data = set()
        self.candidate_window = deque()
        self.candidate_counts = Counter()
        self.last_resident_read = {}
        self.trace = trace
        self.cache = initial_cache(trace)
        self.victim_feature = victim_feature
        self.resident_hits = {}
        self.initial_hot_files = {(read.dev, read.inum) for read in trace.reads
                                  if not read.measured and read.inum}
        self.initial_hot_misses = 0
        self.history = deque(maxlen=HISTORY)
        self.previous = None
        self.index = 0
        self.misses = 0
        self.bypasses = 0

    def state(self):
        access = self.trace.reads[self.index]
        _, victim = self.cache.peek(*access.key)
        if not access.measured or victim is None or (self.trace.format == "ct" and not access.inum):
            return None

        if self.use_candidate:
            now = access.tick if self.timed else self.index + 1
            self.expire_candidate_window(now)
            last = self.last_resident_read.get(victim)
            age = 0 if last is None else 1 if now - last <= self.trace.capacity else 2
            victim_state = 3 * (self.candidate_counts[victim] >= 2) + age
        elif self.victim_feature == "resident":
            victim_state = self.resident_hits.get(victim, 0) > 0
        else:
            victim_state = self.history.count(victim) >= 2
        seen = not self.use_last_action and access.key in self.history
        if self.trace.format == "lecture":
            return 2 * victim_state + seen
        if self.use_incoming:
            if self.use_last_action:
                # 이전 요청이 비수용된 뒤 다시 읽힌 블록을 별도로 구분합니다.
                incoming = 2 if access.key in self.last_bypassed else int(access.key in self.seen_data)
            else:
                incoming = 1 if seen else 2 if access.key in self.seen_data else 0
            state = 3 * victim_state + incoming
        else:
            state = 2 * victim_state + seen
        sequential = self.previous == (access.dev, access.inum, access.logical - 1)
        state = 2 * state + sequential
        if self.timed:
            gap = self.index > 0 and access.tick - self.trace.reads[self.index - 1].tick > 1
            state = 2 * state + gap
        return state

    def expire_candidate_window(self, now):
        # 현재 요청 직전까지의 접근만 관측 창에 유지합니다.
        while self.candidate_window and now - self.candidate_window[0][0] > HISTORY:
            _, key = self.candidate_window.popleft()
            self.candidate_counts[key] -= 1
            if not self.candidate_counts[key]:
                del self.candidate_counts[key]

    def read(self, action, decision=False):
        access = self.trace.reads[self.index]
        if self.reward_reuse and decision and action == BYPASS:
            self.pending_reuse.add(self.cache.peek(*access.key)[1])
        hit, victim = self.cache.read(*access.key, admit=action == ADMIT)
        bonus = 0
        if self.reward_reuse:
            if victim is not None:
                self.pending_reuse.discard(victim)
            if hit and access.key in self.pending_reuse:
                self.pending_reuse.remove(access.key)
                bonus = 1
            if decision and action == ADMIT:
                self.pending_reuse.add(access.key)
        if self.use_candidate:
            now = access.tick if self.timed else self.index + 1
            self.expire_candidate_window(now)
            self.candidate_window.append((now, access.key))
            self.candidate_counts[access.key] += 1
            if victim is not None:
                self.last_resident_read.pop(victim, None)
            if hit or action == ADMIT:
                self.last_resident_read[access.key] = now
        # LRU에서 기록된 사용 횟수 대신 재생한 정책의 캐시 체류 이력을 유지합니다.
        if self.victim_feature == "resident":
            if victim is not None:
                self.resident_hits.pop(victim, None)
            if hit:
                self.resident_hits[access.key] = self.resident_hits.get(access.key, 0) + 1
        if self.victim_feature is not None:
            if not self.use_last_action and (access.inum or self.trace.format == "lecture"):
                self.history.append(access.key)
            if self.track_bypass:
                if action == BYPASS and not hit:
                    self.last_bypassed.add(access.key)
                else:
                    self.last_bypassed.discard(access.key)
            if access.inum:
                if self.use_incoming:
                    self.seen_data.add(access.key)
                self.previous = access.dev, access.inum, access.logical
        if access.measured:
            self.misses += not hit
            if not hit and (access.dev, access.inum) in self.initial_hot_files:
                self.initial_hot_misses += 1
            self.bypasses += action == BYPASS
        self.index += 1
        # 대칭 보상은 행동과 관계없이 모든 적중에 1점을 줍니다.
        if self.reward_all_hits:
            return 1 if hit else -1
        return bonus - int(not hit)

    def advance(self, gamma):
        # 선택할 수 없는 접근을 처리하고 다음 선택 직전에 멈춥니다.
        reward = 0.0
        discount = 1.0
        steps = 0
        while self.index < len(self.trace.reads):
            state = self.state()
            if state is not None:
                return state, reward, steps
            reward += discount * self.read(ADMIT)
            discount *= gamma
            steps += 1
        return None, reward, steps

    def step(self, action, gamma):
        reward = self.read(action, decision=True)
        state, remaining_reward, steps = self.advance(gamma)
        return state, reward + gamma * remaining_reward, steps + 1


def train(traces, epochs, alpha, gamma, epsilon, seed, victim_feature="window", *,
          profile="baseline", reward="miss"):
    rng = random.Random(seed)
    state_count = prod(size for _, size in state_dimensions(traces[0].format, profile))
    q = [[0.0, 0.0] for _ in range(state_count)]
    visits = [[0, 0] for _ in range(state_count)]
    for _ in range(epochs):
        for trace in traces:
            env = TraceEnvironment(trace, victim_feature, profile=profile, reward=reward)
            state, _, _ = env.advance(gamma)
            while state is not None:
                if rng.random() < epsilon:
                    action = rng.randrange(2)
                else:
                    action = int(q[state][BYPASS] > q[state][ADMIT])
                visits[state][action] += 1

                next_state, step_reward, steps = env.step(action, gamma)
                target = step_reward
                if next_state is not None:
                    target += gamma ** steps * max(q[next_state])
                q[state][action] += alpha * (target - q[state][action])
                state = next_state
    if not sum(map(sum, visits)):
        raise ValueError("training traces contain no eligible admission decisions")
    # 두 행동을 모두 본 상태만 Bypass 선택을 허용합니다.
    policy = [int(min(counts) > 0 and values[BYPASS] > values[ADMIT])
              for values, counts in zip(q, visits)]
    return q, visits, policy


def evaluate(trace, policy, victim_feature="window", *, profile="baseline", guard_bypass=False):
    if policy is None:
        env = TraceEnvironment(trace, None)
        for _ in trace.reads:
            env.read(ADMIT)
    else:
        env = TraceEnvironment(trace, victim_feature, profile=profile, track_bypass=guard_bypass)
        # 고정 정책 평가에서는 학습용 누적 보상을 계산하지 않습니다.
        for access in trace.reads:
            state = env.state()
            action = ADMIT if state is None else policy[state]
            if guard_bypass and action == BYPASS and access.key in env.last_bypassed:
                action = ADMIT
            env.read(action)
    return {"misses": env.misses, "bypasses": env.bypasses,
            "initial_hot_misses": env.initial_hot_misses if env.initial_hot_files else None}


def benchmark_replays(traces, policies, repeats, victim_feature="window"):
    reads = sum(len(trace.reads) for trace in traces)

    def replay(policy, profile, guard_bypass=False):
        return [evaluate(trace, policy, victim_feature, profile=profile, guard_bypass=guard_bypass)
                for trace in traces]

    # 파싱과 최초 순회를 측정 밖에 두고 반복 결과가 같은지 확인합니다.
    expected = {name: replay(*config) for name, config in policies.items()}
    samples = {name: [] for name in policies}
    order = list(policies)
    rng = random.Random(0)
    for _ in range(repeats):
        rng.shuffle(order)
        for name in order:
            started_wall = perf_counter_ns()
            started_cpu = process_time_ns()
            result = replay(*policies[name])
            elapsed_cpu = process_time_ns() - started_cpu
            elapsed_wall = perf_counter_ns() - started_wall
            if result != expected[name]:
                raise RuntimeError(f"timed replay changed results: {name}")
            samples[name].append((elapsed_cpu, elapsed_wall))
    return {
        name: {
            "reads": reads,
            "cpu_ns": [cpu for cpu, _ in times],
            "wall_ns": [wall for _, wall in times],
            "median_cpu_ns_per_read": median(cpu for cpu, _ in times) / reads,
            "median_wall_ns_per_read": median(wall for _, wall in times) / reads,
        }
        for name, times in samples.items()
    }


def main():
    parser = argparse.ArgumentParser(description="Train Q-learning on xv6 cachework traces.")
    parser.add_argument("--train", type=Path, nargs="+", required=True)
    parser.add_argument("--eval", type=Path, nargs="+", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--format", choices=("ct", "lecture"), default="ct")
    parser.add_argument("--victim-feature", choices=("window", "resident"), default="window")
    parser.add_argument("--state-profile", choices=STATE_PROFILES[:-1], default="baseline")
    parser.add_argument("--reward", choices=REWARDS, default="miss")
    parser.add_argument("--epochs", type=int, default=20)
    parser.add_argument("--alpha", type=float, default=0.1)
    parser.add_argument("--gamma", type=float, default=0.99)
    parser.add_argument("--epsilon", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--timing-repeats", type=int, default=0)
    parser.add_argument("--rule-bypass-guard", action="store_true")
    args = parser.parse_args()
    if args.timing_repeats < 0:
        parser.error("timing repeats must be nonnegative")
    if (args.epochs <= 0 or not 0 < args.alpha <= 1 or not 0 <= args.gamma <= 1
            or not 0 < args.epsilon <= 1):
        parser.error("invalid learning parameters")

    traces = []
    for path in args.train + args.eval:
        try:
            trace = load_trace(path, args.format)
            verify_lru(trace)
        except (OSError, ValueError, IndexError) as error:
            parser.error(f"{path}: {error}")
        traces.append(trace)
        print(f"LRU replay verified: {path} ({len(trace.reads)} reads)")

    training = traces[:len(args.train)]
    evaluation = traces[len(args.train):]
    if {t.workload for t in training} & {t.workload for t in evaluation}:
        parser.error("training and evaluation workloads overlap")
    if len({t.capacity for t in traces}) != 1:
        parser.error("cache capacities differ")

    training_started = process_time_ns() if args.timing_repeats else 0
    try:
        q, visits, policy = train(training, args.epochs, args.alpha, args.gamma,
                                  args.epsilon, args.seed, args.victim_feature,
                                  profile=args.state_profile, reward=args.reward)
    except ValueError as error:
        parser.error(str(error))

    training_cpu = process_time_ns() - training_started if args.timing_repeats else None
    results = []
    rule_state = 2 if args.format == "lecture" else 5
    baseline_states = prod(size for _, size in state_dimensions(args.format, "baseline"))
    rule_policy = [BYPASS if state == rule_state else ADMIT for state in range(baseline_states)]
    for path, trace in zip(args.eval, evaluation):
        lru = evaluate(trace, None)
        rule = evaluate(trace, rule_policy, args.victim_feature, guard_bypass=args.rule_bypass_guard)
        learned = evaluate(trace, policy, args.victim_feature, profile=args.state_profile)
        observed = sum(not read.hit for read in trace.reads if read.measured)
        if lru["misses"] != observed:
            raise RuntimeError(f"always-admit replay changed the baseline: {path}")
        results.append({"trace": str(path), "workload": trace.workload, "lru": lru,
                        "rule": rule, "q_learning": learned})
        print(f"{path}: LRU={lru['misses']} rule={rule['misses']} Q={learned['misses']}"
              f" (Q bypasses={learned['bypasses']})")

    features = state_dimensions(args.format, args.state_profile)
    weights = [prod(size for _, size in features[i + 1:]) for i in range(len(features))]
    model = {"trace_format": args.format, "trace_versions": sorted({t.version for t in traces}),
             "victim_feature": args.victim_feature, "capacity": traces[0].capacity, "history": HISTORY,
             "state": [name for name, _ in features], "state_index_weights": weights,
             "state_profile": args.state_profile, "reward": args.reward, "actions": ["Admit", "Bypass"],
             "epochs": args.epochs, "alpha": args.alpha, "gamma": args.gamma,
             "epsilon": args.epsilon, "seed": args.seed, "q": q, "visits": visits,
             "policy": policy, "training": [str(path) for path in args.train],
             "evaluation": results}
    if args.rule_bypass_guard:
        model["rule_bypass_guard"] = True
    if args.timing_repeats:
        policies = {"lru": (None, "baseline"), "rule": (rule_policy, "baseline", args.rule_bypass_guard),
                    "q_learning": (policy, args.state_profile)}
        model["timing"] = {
            "training_cpu_ns": training_cpu,
            "replay": benchmark_replays(evaluation, policies, args.timing_repeats, args.victim_feature),
        }
    if args.output == Path("-"):
        print(json.dumps(model))
    else:
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(model, stream, indent=2)
            stream.write("\n")
    print("policy:", policy)


if __name__ == "__main__":
    main()
# CODEX END
