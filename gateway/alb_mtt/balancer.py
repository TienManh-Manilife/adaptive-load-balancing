"""ALB-MTT v6: capacity-aware routing with FIFO backpressure and congestion feedback.

All timing values are seconds internally. The Gateway contract is unchanged.
"""
import asyncio
from collections import deque
import math
import time

from ..balancer import LoadBalancer


class ALBMTTBalancer(LoadBalancer):
    VALID_ALGORITHMS = (*LoadBalancer.VALID_ALGORITHMS, "adaptive_predictive")
    PRIOR = {"light": .02, "medium": .11, "heavy": .22}
    # These are heuristic defaults, not benchmark-fitted constants.
    EXPLORE_AFTER = 6.0
    BACKLOG_FACTOR = .65
    STALE_AFTER = 5.0
    # Conservative initial concurrency, not a rate limit. Online observations
    # adjust these limits; the FIFO queue never discards work to improve latency.
    INITIAL_LIMIT = {"light": 16, "medium": 16, "heavy": 8}
    MIN_LIMIT = 2
    MAX_LIMIT = 64
    WAIT_TIMEOUT = 15.0
    MAX_WAITERS = 1024
    RATE_WINDOW = 1.0

    def __init__(self, backends):
        super().__init__(backends)
        self.algorithm = "adaptive_predictive"
        self.reset_stats()

    def reset_stats(self):
        super().reset_stats()
        self._service = {b: {} for b in self.backends}
        self._floor = {b: {} for b in self.backends}
        self._pending = {b: {} for b in self.backends}
        self._online = {}
        self._retry_at = dict.fromkeys(self.backends, 0.)
        self._failure_streak = dict.fromkeys(self.backends, 0)
        self._probing = set()
        self._last_used = dict.fromkeys(self.backends, time.monotonic())
        self._credit = dict.fromkeys(self.backends, 0.)
        self._eligible = set()
        self._limits = {b: {} for b in self.backends}
        self._rate = {b: {} for b in self.backends}
        self._epoch = {b: None for b in self.backends}
        self._remote_active = dict.fromkeys(self.backends, 0)
        self._remote_at = dict.fromkeys(self.backends, -math.inf)
        self._cpu = dict.fromkeys(self.backends, None)
        self._congested_until = dict.fromkeys(self.backends, 0.)
        self._waiters = deque()
        self._queued_total = self._queue_timeouts = self._queue_rejections = 0
        self._queue_wait_seconds = 0.
        self._queue_peak = 0
        self._routing_counts = dict.fromkeys(
            ("weighted", "predictive", "explore", "recovery_probe"), 0)

    @staticmethod
    def _positive(value):
        return (isinstance(value, (int, float)) and not isinstance(value, bool)
                and math.isfinite(value) and value > 0)

    def update_telemetry(self, samples):
        for b in self.backends:
            sample = samples.get(b)
            if not isinstance(sample, dict):
                continue
            age = sample.get("metrics_age_s")
            fresh = sample.get("online") is True and (age is None or (
                isinstance(age, (int, float)) and not isinstance(age, bool)
                and math.isfinite(age) and 0 <= age <= self.STALE_AFTER))
            if fresh and self._online.get(b) is False:
                self._retry_at[b] = 0.
                # Old residence times can be dominated by the pre-failure queue.
                self._service[b].clear()
                self._floor[b].clear()
                self._credit[b] = 0.
                self._limits[b].clear()
                self._rate[b].clear()
                self._epoch[b] = None
                self._congested_until[b] = 0.
            self._online[b] = fresh
            active = sample.get("arpb", sample.get("active_requests"))
            if fresh and isinstance(active, (int, float)) and math.isfinite(active) and active >= 0:
                self._remote_active[b] = int(active)
                self._remote_at[b] = time.monotonic() - (age or 0.)
            cpu = sample.get("cpu_ba")
            self._cpu[b] = float(cpu) if self._positive(cpu) or cpu == 0 else None
        self._wake_head()

    def _estimate(self, backend, workload):
        return self._floor[backend].get(workload, self.PRIOR.get(workload, .1))

    def _effective_active(self, backend, now=None):
        # Remote backlog is only trusted after a timeout, when local accounting
        # may no longer include work still executing in the backend.
        now = time.monotonic() if now is None else now
        local = self.active_conns[backend]
        if now < self._congested_until[backend] and now - self._remote_at[backend] <= 2.:
            return max(local, self._remote_active[backend])
        return local

    def _limit(self, backend, workload):
        kinds = {workload} | {k for k, n in self._pending[backend].items() if n}
        return min(self._limits[backend].get(k, self.INITIAL_LIMIT.get(k, 8)) for k in kinds)

    def _eligible_backends(self, metrics):
        now = time.monotonic()
        return [b for b in self._available(metrics)
                if self._online.get(b, True) and self._retry_at[b] <= now
                and b not in self._probing and self._wrr_weights[b] > 0]

    def _wake_head(self):
        if self._waiters:
            self._waiters[0].set()

    def _admissible(self, metrics, workload):
        return [b for b in self._eligible_backends(metrics)
                if self._effective_active(b) < self._limit(b, workload)]

    async def wait_select(self, metrics, workload="light"):
        """Work-conserving FIFO admission. The caller records start before yielding.

        A wait is included in gateway/client latency. No synthetic success,
        retry, extra capacity, or silent request drop is used.
        """
        if not self._waiters:
            candidates = self._admissible(metrics, workload)
            if candidates:
                return self.select(metrics, workload, candidates=candidates)
            if not self._available(metrics):
                return ""
        if len(self._waiters) >= self.MAX_WAITERS:
            self._queue_rejections += 1
            raise TimeoutError("ALB-MTT admission queue is full")
        event = asyncio.Event()
        self._waiters.append(event)
        self._queued_total += 1
        self._queue_peak = max(self._queue_peak, len(self._waiters))
        entered = time.monotonic()
        deadline = entered + self.WAIT_TIMEOUT
        try:
            while True:
                if self._waiters[0] is event:
                    candidates = self._admissible(metrics, workload)
                    if candidates:
                        return self.select(metrics, workload, candidates=candidates)
                    if not self._available(metrics):
                        return ""
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._queue_timeouts += 1
                    raise TimeoutError("ALB-MTT admission wait exceeded deadline")
                event.clear()
                try:
                    await asyncio.wait_for(event.wait(), min(.25, remaining)
                                           if self._waiters[0] is event else remaining)
                except TimeoutError:
                    pass
        finally:
            self._queue_wait_seconds += time.monotonic() - entered
            self._waiters.remove(event)
            self._wake_head()

    def _cost(self, backend, workload):
        own = self._estimate(backend, workload)
        pending = self._pending[backend]
        # Backend-reported processing time is residence time, including internal
        # contention. Use a slowly rising lower envelope for queued work, not
        # the full residence EMA multiplied by every outstanding request.
        backlog = sum(n * self._estimate(backend, kind)
                      for kind, n in pending.items() if n)
        # Account for any active work recorded without a matching class.
        missing = max(0, self._effective_active(backend) - sum(pending.values()))
        backlog += missing * own
        queue_prediction = own + self.BACKLOG_FACTOR * backlog
        observed = self._service[backend].get(workload, own)
        # Do not add the two queue estimates. At idle, use the lower envelope
        # rather than letting a stale overloaded EMA permanently exclude a node.
        active = self._effective_active(backend)
        if not active:
            return own * (1.25 if time.monotonic() < self._congested_until[backend] else 1.)
        # If saturated completion-rate observations exist, estimate the time
        # needed to drain the outstanding work. Only use homogeneous estimates.
        rate = self._rate[backend].get(workload)
        if rate and all(k == workload or not n for k, n in pending.items()):
            queue_prediction = max(own, (active + 1) / rate)
        cost = max(queue_prediction, min(observed, 2 * queue_prediction))
        # A short-lived penalty for congestion, distinct from circuit opening.
        if time.monotonic() < self._congested_until[backend]:
            cost *= 1.25
        return cost

    def _weighted_plan(self, candidates):
        total = sum(self._wrr_weights[b] for b in candidates)
        eligible = set(candidates)
        # Don't accumulate unused quota while a node is unavailable. Bound debt
        # and surplus to prevent a catch-up burst after bypass/recovery.
        for b in self.backends:
            if b not in eligible or b not in self._eligible:
                self._credit[b] = 0.
        self._eligible = eligible
        for b in candidates:
            self._credit[b] = max(-2.0, min(2.0,
                self._credit[b] + self._wrr_weights[b] / total))
        return max(candidates, key=lambda b: self._credit[b])

    def _commit(self, backend, reason):
        self._credit[backend] = max(-2., self._credit[backend] - 1.)
        self._routing_counts[reason] += 1
        return backend

    def select(self, server_remote_metrics=None, workload="light", *, candidates=None):
        if self.algorithm != "adaptive_predictive":
            return super().select(server_remote_metrics)
        now = time.monotonic()
        if candidates is None:
            candidates = self._eligible_backends(server_remote_metrics)
        if not candidates:
            self._eligible.clear()
            return ""
        self.last_strategy = "adaptive_predictive"
        # A half-open probe gets one request, before normal routing. Gateway
        # calls record_start synchronously before awaiting backend I/O.
        recovering = [b for b in candidates if self._failure_streak[b]]
        if recovering:
            chosen = min(recovering, key=lambda b: (self._retry_at[b], self._last_used[b]))
            self._routing_counts["recovery_probe"] += 1
            return chosen
        planned = self._weighted_plan(candidates)
        # Bounded exploration is time-based and only uses an idle eligible node.
        stale = [b for b in candidates if not self._effective_active(b, now)
                 and now >= self._congested_until[b]
                 and now - self._last_used[b] >= self.EXPLORE_AFTER]
        if stale:
            return self._commit(min(stale, key=lambda b: self._last_used[b]), "explore")
        costs = {b: self._cost(b, workload) for b in candidates}
        best = min(candidates, key=lambda b: (costs[b], -self._credit[b]))
        # Choose by weighted credit among all near-optimal candidates, not just
        # the single SWRR proposal. Otherwise an excluded high-credit node can
        # prevent another equally good backend from ever receiving traffic.
        def near_best(b):
            gap = self._effective_active(b) - self._effective_active(best)
            threshold = .03 if gap >= 4 else .08 if gap > 0 else .25
            return costs[best] >= (1 - threshold) * costs[b]

        feasible = [b for b in candidates if near_best(b)]
        chosen = max(feasible, key=lambda b: self._credit[b])
        return self._commit(chosen, "weighted" if chosen == planned else "predictive")

    def record_start(self, backend, workload="light"):
        if not self.active_conns[backend]:
            self._epoch[backend] = None
        super().record_start(backend)
        now = time.monotonic()
        if self._epoch[backend] is None:
            self._epoch[backend] = {"at": now, "kind": workload, "done": 0,
                                    "peak": 0, "mixed": False, "errors": 0}
        epoch = self._epoch[backend]
        epoch["mixed"] |= epoch["kind"] != workload
        epoch["peak"] = max(epoch["peak"], self.active_conns[backend])
        pending = self._pending[backend]
        pending[workload] = pending.get(workload, 0) + 1
        self._last_used[backend] = time.monotonic()
        if self._failure_streak[backend]:
            self._probing.add(backend)

    def record_finish(self, backend, duration_sec, *, workload="light",
                      processing_time_sec=None, success=True, probe=None, failure_kind="backend"):
        # Base response-time telemetry retains its existing semantics.
        super().record_finish(backend, duration_sec)
        pending = self._pending[backend]
        pending[workload] = max(0, pending.get(workload, 0) - 1)
        self._last_used[backend] = time.monotonic()
        if probe is None:
            probe = backend in self._probing
        if probe:
            self._probing.discard(backend)
        if not success:
            if failure_kind in ("congestion", "application") and not probe:
                if failure_kind == "congestion":
                    self._congested_until[backend] = time.monotonic() + 3.
                    self._limits[backend][workload] = max(self.MIN_LIMIT,
                        self._limit(backend, workload) // 2)
                    self._rate[backend].pop(workload, None)
                self._observe_completion(backend, workload, None, False)
                self._wake_head()
                return
            if not self._failure_streak[backend] or probe:
                self._failure_streak[backend] += 1
                self._retry_at[backend] = time.monotonic() + min(8, 2 * self._failure_streak[backend])
            self._observe_completion(backend, workload, None, False)
            self._wake_head()
            return
        if probe:
            self._failure_streak[backend] = 0
            self._retry_at[backend] = 0.
        cost = processing_time_sec if self._positive(processing_time_sec) else duration_sec
        if not self._positive(cost):
            self._observe_completion(backend, workload, None, False)
            self._wake_head()
            return
        model = self._service[backend]
        model[workload] = .8 * model.get(workload, cost) + .2 * cost
        # An asymmetric filter follows improved service quickly but learns
        # increases conservatively while there are outstanding requests.
        floor = self._floor[backend]
        previous = floor.get(workload)
        if previous is None:
            prior = self.PRIOR.get(workload, .1)
            floor[workload] = min(cost, 2 * prior) if self.active_conns[backend] else cost
        else:
            alpha = .45 if cost < previous else (.01 if self.active_conns[backend] else .20)
            # Bound each upward update so a single long completion cannot poison
            # the intrinsic-work estimate for every pending request.
            floor[workload] = previous + alpha * (min(cost, 3 * previous) - previous)

        self._observe_completion(backend, workload, cost, True)
        self._wake_head()

    def _observe_completion(self, backend, workload, cost, success):
        """Learn completion rate only during sustained, homogeneous busy epochs.

        Use conservative additive increase / multiplicative decrease. No target
        RPS or benchmark metric is used as input; all work classes use the same rule.
        """
        epoch = self._epoch[backend]
        if epoch is None:
            return
        now = time.monotonic()
        epoch["mixed"] |= epoch["kind"] != workload
        epoch["done"] += int(success)
        epoch["errors"] += int(not success)
        elapsed = now - epoch["at"]
        limit = self._limits[backend].get(workload, self.INITIAL_LIMIT.get(workload, 8))
        if elapsed >= self.RATE_WINDOW:
            if (not epoch["mixed"] and not epoch["errors"] and epoch["done"] >= 3
                    and epoch["peak"] >= max(2, .75 * limit) and self.active_conns[backend]):
                observed_rate = epoch["done"] / elapsed
                previous_rate = self._rate[backend].get(workload, observed_rate)
                rate = .65 * previous_rate + .35 * observed_rate
                self._rate[backend][workload] = rate
                floor = self._estimate(backend, workload)
                residence = self._service[backend].get(workload, floor)
                inflation = residence / max(floor, 1e-6)
                cpu = self._cpu[backend]
                # BDP-like target: enough concurrency to keep a pipeline full,
                # without multiplying observed queueing delay by queue length.
                target = max(self.MIN_LIMIT, min(self.MAX_LIMIT, math.ceil(1.5 * rate * floor)))
                if inflation > 1.6 and (cpu is None or cpu >= 80 or inflation > 2.5):
                    limit = max(target, math.ceil(.8 * limit)) if target < limit else limit
                elif (inflation < 1.4 and (cpu is None or cpu < 90)
                      and now >= self._congested_until[backend]):
                    limit += 1
                self._limits[backend][workload] = max(self.MIN_LIMIT, min(self.MAX_LIMIT, limit))
            self._epoch[backend] = {"at": now, "kind": workload, "done": 0,
                                    "peak": self.active_conns[backend], "mixed": any(
                                        k != workload and n for k, n in self._pending[backend].items()), "errors": 0}
        if not self.active_conns[backend]:
            self._epoch[backend] = None

    def is_recovery_probe(self, backend):
        return backend in self._probing

    def snapshot(self):
        now = time.monotonic()
        return {**super().snapshot(),
                "circuit_open": {b: t > now for b, t in self._retry_at.items()},
                "service_time_ema_ms": {b: {k: round(v * 1000, 2) for k, v in model.items()}
                                        for b, model in self._service.items()},
                "service_floor_ms": {b: {k: round(v * 1000, 2) for k, v in model.items()}
                                     for b, model in self._floor.items()},
                "routing_decisions": dict(self._routing_counts),
                "concurrency_limits": {b: dict(v) for b, v in self._limits.items()},
                "initial_concurrency_limits": dict(self.INITIAL_LIMIT),
                "completion_rate_rps": {b: dict(v) for b, v in self._rate.items()},
                "admission_waiters": len(self._waiters),
                "admission_queued_total": self._queued_total,
                "admission_peak_waiters": self._queue_peak,
                "admission_timeouts": self._queue_timeouts,
                "admission_rejections": self._queue_rejections,
                "admission_total_wait_ms": round(self._queue_wait_seconds * 1000, 3)}
