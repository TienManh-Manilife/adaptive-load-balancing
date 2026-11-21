"""Telemetry controller for the request-level predictive router."""
import time

from ..policy import AdaptivePolicy


class ALBMTTPolicy(AdaptivePolicy):
    POLICY_VERSION = "alb_mtt_predictive_v4"

    def __init__(self, **options):
        super().__init__(**options)
        self._capacity = {}

    def reset(self):
        super().reset()
        self._capacity.clear()

    def set_enabled(self, enabled):
        super().set_enabled(enabled)
        if enabled:
            self.current_algorithm = "adaptive_predictive"

    def observe(self, backends, global_metrics=None, *, now=None):
        now = time.monotonic() if now is None else now
        if not self.enabled or now - self._last_sample_at < self.sample_interval:
            return self.snapshot()
        self.decisions += 1
        self._last_sample_at = now
        online = [b for b, item in backends.items() if item.get("online") is True
                  and (item.get("metrics_age_s") or 0) <= self.stale_after_seconds]
        active_reference = max([5.] + [self._number(backends[b].get("arpb")) or 0 for b in online])
        scores = {}
        for b in online:
            value, _ = self._backend_score(backends[b], active_reference)
            if value is not None:
                scores[b] = value
        # Unknown node health metrics receive the observed peer mean.
        neutral = sum(scores.values()) / len(scores) if scores else .5
        for b in online:
            scores.setdefault(b, neutral)
        # Smooth before integer quantization. Rounding intermediate steps
        # would freeze a node one weight unit away from its long-term target.
        weights = dict.fromkeys(backends, 0)
        capacity = {b: max(.05, 1 - score) for b, score in scores.items()}
        peak = max(capacity.values(), default=1)
        smoothed = {}
        for b, value in capacity.items():
            target = self.max_weight * value / peak
            previous = self._capacity.get(b, target)
            smoothed[b] = previous + self.weight_smoothing_alpha * (target - previous)
            old = self.current_weights.get(b, 0)
            weights[b] = old if old and abs(old - smoothed[b]) < .75 else max(1, round(smoothed[b]))
        self._capacity = smoothed
        changed = weights != self.current_weights
        self.current_weights = weights
        self.last_decision = {
            "action": "weights_updated" if changed else "keep",
            "policy_version": self.POLICY_VERSION,
            "target_algorithm": self.current_algorithm,
            "weights": dict(weights), "backend_scores": scores,
            "online_backends": online,
        }
        return self.snapshot()
