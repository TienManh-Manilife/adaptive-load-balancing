"""Request-level predictive routing for ALB-MTT."""
import math
import time

from ..balancer import LoadBalancer


class ALBMTTBalancer(LoadBalancer):
    VALID_ALGORITHMS = (*LoadBalancer.VALID_ALGORITHMS, "adaptive_predictive")
    # Cold-start estimates in seconds; updated separately for each workload.
    PRIOR = {"light": .02, "medium": .11, "heavy": .22}

    def __init__(self, backends):
        super().__init__(backends)
        self.algorithm = "adaptive_predictive"
        self.reset_stats()

    def reset_stats(self):
        super().reset_stats()
        self._service = {b: {} for b in self.backends}
        self._pending = {b: {} for b in self.backends}
        self._online = {}
        self._retry_at = dict.fromkeys(self.backends, 0.)
        self._failure_streak = dict.fromkeys(self.backends, 0)
        self._probing = set()
        self._overrides = dict.fromkeys(self.backends, 0)

    def update_telemetry(self, samples):
        for b, sample in samples.items():
            fresh = sample.get("online") is True and (sample.get("metrics_age_s") or 0) <= 5
            if fresh and self._online.get(b) is False:
                self._retry_at[b] = 0.
            self._online[b] = fresh

    def _cost(self, backend, workload):
        service = self._service[backend]
        own_cost = service.get(workload, self.PRIOR.get(workload, .1))
        backlog = sum(n * service.get(kind, self.PRIOR.get(kind, .1))
                      for kind, n in self._pending[backend].items())
        return own_cost + .45 * backlog

    def select(self, server_remote_metrics=None, workload="light"):
        if self.algorithm != "adaptive_predictive":
            return super().select(server_remote_metrics)
        now = time.monotonic()
        candidates = [b for b in self._available(server_remote_metrics)
                      if self._online.get(b, True) and self._retry_at[b] <= now
                      and b not in self._probing and self._wrr_weights[b] > 0]
        if not candidates:
            return ""
        self.last_strategy = "adaptive_predictive"
        for b in candidates:
            if self._failure_streak[b]:
                return b  # record_start reserves a single recovery probe
        planned = self._smooth_wrr(candidates)
        costs = {b: self._cost(b, workload) for b in candidates}
        best = min(costs, key=costs.get)
        gap = self.active_conns[planned] - self.active_conns[best]
        threshold = .07 if gap >= 4 else .25
        if costs[best] < (1 - threshold) * costs[planned]:
            # Periodically sample a bypassed idle node so it can demonstrate recovery.
            self._overrides[planned] += 1
            if self.active_conns[planned] or self._overrides[planned] < 16:
                return best
        self._overrides[planned] = 0
        return planned

    def record_start(self, backend, workload="light"):
        super().record_start(backend)
        pending = self._pending[backend]
        pending[workload] = pending.get(workload, 0) + 1
        if self._failure_streak[backend]:
            self._probing.add(backend)

    def record_finish(self, backend, duration_sec, *, workload="light",
                      processing_time_sec=None, success=True, probe=None):
        super().record_finish(backend, duration_sec)
        pending = self._pending[backend]
        pending[workload] = max(0, pending.get(workload, 0) - 1)
        if probe is None:
            probe = backend in self._probing
        if probe:
            self._probing.discard(backend)
        if not success:
            if not self._failure_streak[backend] or probe:
                self._failure_streak[backend] += 1
                self._retry_at[backend] = time.monotonic() + min(8, 2 * self._failure_streak[backend])
            return
        if probe:
            self._failure_streak[backend] = 0
            self._retry_at[backend] = 0.
        cost = processing_time_sec if processing_time_sec is not None else duration_sec
        if isinstance(cost, (int, float)) and math.isfinite(cost) and cost > 0:
            model = self._service[backend]
            model[workload] = .8 * model.get(workload, cost) + .2 * cost

    def is_recovery_probe(self, backend):
        return backend in self._probing

    def snapshot(self):
        now = time.monotonic()
        return {**super().snapshot(),
                "circuit_open": {b: t > now for b, t in self._retry_at.items()},
                "service_time_ema_ms": {b: {k: round(v * 1000, 2) for k, v in model.items()}
                                        for b, model in self._service.items()}}
