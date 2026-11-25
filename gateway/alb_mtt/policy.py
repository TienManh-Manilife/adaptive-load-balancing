"""ALB-MTT v6: bounded, peer-relative multi-metric feedback controller."""
import statistics
import time

from ..policy import AdaptivePolicy


class ALBMTTPolicy(AdaptivePolicy):
    POLICY_VERSION = "alb_mtt_predictive_v6"

    def __init__(self, **options):
        super().__init__(**options)
        self._capacity = {}
        self._previous_online = set()

    def reset(self):
        super().reset()
        self._capacity.clear()
        self._previous_online.clear()

    def set_enabled(self, enabled):
        super().set_enabled(enabled)
        if enabled:
            self.current_algorithm = "adaptive_predictive"

    def _fresh(self, item):
        if not isinstance(item, dict) or item.get("online") is not True:
            return False
        raw = item.get("metrics_age_s")
        age = self._number(raw)
        return raw is None or (age is not None and age <= self.stale_after_seconds)

    def _components(self, item, active_ref, latency_ref):
        values = {}
        cpu = self._number(item.get("cpu_ba"))
        ram = self._number(item.get("ram_usage_pct"))
        active = self._number(item.get("arpb", item.get("active_requests")))
        latency = self._number(item.get("l_avg"))
        error = self._number(item.get("er"))
        if cpu is not None:
            values["cpu"] = min(1., max(0., (cpu - 60.) / 40.))
        if ram is not None:
            values["ram"] = min(1., max(0., (ram - 75.) / 25.))
        if active is not None:
            values["active"] = min(1., active / active_ref)
        if latency is not None:
            # Common overload should not create arbitrary huge relative weight
            # differences from a few milliseconds of measurement noise.
            values["latency"] = min(1., max(0., latency - latency_ref) /
                                    max(self.latency_target_ms, latency_ref, 1.))
        if error is not None:
            values["error"] = min(1., error / max(.1, self.error_target_pct))
        return values

    def observe(self, backends, global_metrics=None, *, now=None):
        now = time.monotonic() if now is None else now
        if not self.enabled or (self.decisions and now - self._last_sample_at < self.sample_interval):
            return self.snapshot()
        previous_samples = self.decisions
        self.decisions += 1
        self._last_sample_at = now
        online = [b for b, item in backends.items() if self._fresh(item)]
        active_ref = max([5.] + [self._number(backends[b].get("arpb", backends[b].get("active_requests"))) or 0
                                for b in online])
        latencies = [self._number(backends[b].get("l_avg")) for b in online]
        latency_ref = statistics.median([v for v in latencies if v is not None]) if any(
            v is not None for v in latencies) else 0.
        components = {b: self._components(backends[b], active_ref, latency_ref) for b in online}
        # Missing metrics are imputed with the observed peer mean, so missing
        # telemetry is neither rewarded nor treated as a hard failure.
        peer = {}
        for metric in self.METRIC_WEIGHTS:
            observed = [c[metric] for c in components.values() if metric in c]
            if observed:
                peer[metric] = statistics.fmean(observed)
        total = sum(self.METRIC_WEIGHTS[k] for k in peer)
        scores = {b: (sum(self.METRIC_WEIGHTS[k] * c.get(k, v) for k, v in peer.items()) / total
                      if total else .5) for b, c in components.items()}
        # A bounded inverse-load function prevents transient queueing latency
        # from nearly starving a healthy backend (v4 capacity floor was .05).
        capacity = {b: 1. / (1. + 2. * score) for b, score in scores.items()}
        peak = max(capacity.values(), default=1.)
        weights = dict.fromkeys(backends, 0)
        smoothed = {}
        for b, value in capacity.items():
            target = self.max_weight * value / peak
            if previous_samples and b not in self._previous_online:
                previous = min(target, max(1., self.max_weight * .35))
            else:
                previous = self._capacity.get(b, target)
            alpha = self.weight_smoothing_alpha
            # Reduce load faster than increasing it; respect alpha=0 or 1.
            if target < previous:
                alpha = min(1., alpha * 1.5)
            value = previous + alpha * (target - previous)
            smoothed[b] = value
            old = self.current_weights.get(b, 0)
            weights[b] = (old if old and abs(old - value) < .75 else
                          max(1, min(self.max_weight, round(value))))
        self._capacity = smoothed
        self._previous_online = set(online)
        changed = weights != self.current_weights
        self.current_weights = weights
        self.last_decision = {
            "action": "weights_updated" if changed else "keep",
            "policy_version": self.POLICY_VERSION,
            "target_algorithm": self.current_algorithm,
            "weights": dict(weights), "backend_scores": scores,
            "online_backends": online,
            "backend_metric_details": components,
            "latency_reference_ms": latency_ref,
        }
        return self.snapshot()
