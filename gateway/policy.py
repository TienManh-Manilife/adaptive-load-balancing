"""Multi-metric adaptive routing policy for the Gateway."""
from __future__ import annotations

import time
from typing import Dict, Optional, Any


class AdaptivePolicy:
    """Choose RR/LC/WRR and derive backend weights from live telemetry.

    Scores are normalized to [0, 1]. A higher score means a more heavily
    loaded/degraded backend. Missing metrics are excluded and the remaining
    metric weights are renormalized; unavailable backends receive WRR weight 0.
    """

    POLICY_VERSION = "multi_metric_adaptive_wrr_v1"
    METRIC_WEIGHTS = {
        "cpu": 0.30,
        "ram": 0.15,
        "active": 0.25,
        "latency": 0.20,
        "error": 0.10,
    }

    def __init__(
        self,
        *,
        confirmations: int = 3,
        cooldown_seconds: float = 10.0,
        sample_interval: float = 1.0,
        low_load_threshold: float = 0.25,
        imbalance_threshold: float = 0.15,
        latency_target_ms: float = 500.0,
        error_target_pct: float = 5.0,
        max_weight: int = 10,
        stale_after_seconds: float = 5.0,
        weight_smoothing_alpha: float = 0.30,
    ):
        self.enabled = False
        self.confirmations = confirmations
        self.cooldown_seconds = cooldown_seconds
        self.sample_interval = sample_interval
        self.low_load_threshold = low_load_threshold
        self.imbalance_threshold = imbalance_threshold
        self.latency_target_ms = latency_target_ms
        self.error_target_pct = error_target_pct
        self.max_weight = max(2, int(max_weight))
        self.stale_after_seconds = stale_after_seconds
        self.weight_smoothing_alpha = min(1.0, max(0.0, weight_smoothing_alpha))
        self.current_algorithm = "round_robin"
        self.current_weights: Dict[str, int] = {}
        self._candidate: Optional[str] = None
        self._candidate_count = 0
        self._last_sample_at = 0.0
        self._last_change_at = 0.0
        self.last_decision = {
            "action": "keep",
            "reason": "automatic policy disabled",
            "policy_version": self.POLICY_VERSION,
        }
        self.decisions = 0

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._candidate = None
        self._candidate_count = 0
        self._last_sample_at = 0.0
        self.last_decision = {
            "action": "enabled" if self.enabled else "disabled",
            "reason": "operator configuration",
            "policy_version": self.POLICY_VERSION,
        }

    def reset(self) -> None:
        """Return controller state to a clean benchmark starting point."""
        self.enabled = False
        self.current_algorithm = "round_robin"
        self.current_weights = {}
        self._candidate = None
        self._candidate_count = 0
        self._last_sample_at = 0.0
        self._last_change_at = 0.0
        self.decisions = 0
        self.last_decision = {
            "action": "reset",
            "reason": "benchmark reset",
            "policy_version": self.POLICY_VERSION,
        }

    @staticmethod
    def _number(value: Any) -> Optional[float]:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            result = float(value)
            if result >= 0 and result < float("inf"):
                return result
        return None

    def _backend_score(self, data: dict, active_reference: float) -> tuple[Optional[float], dict]:
        values: Dict[str, float] = {}
        cpu = self._number(data.get("cpu_ba"))
        ram_pct = self._number(data.get("ram_usage_pct"))
        active = self._number(data.get("arpb", data.get("active_requests")))
        latency = self._number(data.get("l_avg"))
        error = self._number(data.get("er"))

        if cpu is not None:
            values["cpu"] = min(1.0, cpu / 100.0)
        if ram_pct is not None:
            values["ram"] = min(1.0, ram_pct / 100.0)
        if active is not None:
            # A saturating scale avoids a single busy node dominating the score.
            values["active"] = min(1.0, active / max(5.0, active_reference))
        if latency is not None:
            values["latency"] = min(1.0, latency / max(1.0, self.latency_target_ms))
        if error is not None:
            values["error"] = min(1.0, error / max(0.1, self.error_target_pct))

        available_weight = sum(self.METRIC_WEIGHTS[key] for key in values)
        if available_weight <= 0:
            return None, {"available_metrics": [], "components": {}}
        score = sum(self.METRIC_WEIGHTS[key] * value for key, value in values.items()) / available_weight
        return score, {"available_metrics": list(values), "components": values}

    def _make_weights(self, scores: Dict[str, float], online: list[str]) -> Dict[str, int]:
        weights = {backend: 0 for backend in self._backend_ids}
        if not online:
            return weights
        # Inverse-load allocation: a healthier backend receives more requests.
        raw = {backend: max(0.05, 1.0 - scores[backend]) for backend in online}
        maximum = max(raw.values())
        for backend, value in raw.items():
            desired = max(1, min(self.max_weight, int(round(value / maximum * self.max_weight))))
            previous = self.current_weights.get(backend)
            if previous is not None and previous > 0:
                alpha = self.weight_smoothing_alpha
                desired = int(round((alpha * desired) + ((1.0 - alpha) * previous)))
                desired = max(1, min(self.max_weight, desired))
            weights[backend] = desired
        return weights

    def observe(
        self,
        backends: Dict[str, dict],
        global_metrics: Optional[dict] = None,
        *,
        now: Optional[float] = None,
    ) -> dict:
        now = time.monotonic() if now is None else now
        if not self.enabled:
            return self.snapshot()
        if now - self._last_sample_at < self.sample_interval:
            return self.snapshot()
        self._last_sample_at = now
        self.decisions += 1
        self._backend_ids = list(backends)

        online = []
        active_values = []
        for backend, item in backends.items():
            if not isinstance(item, dict) or item.get("online") is not True:
                continue
            age = self._number(item.get("metrics_age_s"))
            if age is not None and age > self.stale_after_seconds:
                continue
            online.append(backend)
            active = self._number(item.get("arpb", item.get("active_requests")))
            if active is not None:
                active_values.append(active)

        if len(online) < 1:
            self.last_decision = {
                "action": "hold", "reason": "no healthy backend has fresh metrics",
                "policy_version": self.POLICY_VERSION,
                "online_backends": online,
            }
            return self.snapshot()

        active_reference = max(5.0, max(active_values, default=0.0))
        scores: Dict[str, float] = {}
        details: Dict[str, dict] = {}
        for backend in online:
            score, detail = self._backend_score(backends[backend], active_reference)
            if score is not None:
                scores[backend] = score
                details[backend] = detail

        # If telemetry is incomplete, retain a safe connection-aware strategy.
        if len(scores) != len(online):
            target = "least_connections"
            weights = {backend: (1 if backend in online else 0) for backend in backends}
            average_load = None
            imbalance = None
        else:
            values = list(scores.values())
            average_load = sum(values) / len(values)
            imbalance = max(values) - min(values) if len(values) > 1 else 0.0
            global_metrics = global_metrics or {}
            global_p95 = self._number(global_metrics.get("l_95"))
            global_error = self._number(global_metrics.get("er"))
            global_congested = (
                (global_p95 is not None and global_p95 >= self.latency_target_ms)
                or (global_error is not None and global_error >= self.error_target_pct)
            )
            if (
                average_load < self.low_load_threshold
                and imbalance < self.imbalance_threshold
                and not global_congested
            ):
                target = "round_robin"
            elif imbalance >= self.imbalance_threshold:
                target = "weighted_round_robin"
            else:
                # Similar backend scores under congestion: LC is safer than
                # assigning nearly identical WRR weights and repeatedly tuning them.
                target = "least_connections"
            weights = self._make_weights(scores, online)

        # Apply new weights continuously; algorithm switching remains guarded.
        self.current_weights = weights
        if target == self.current_algorithm:
            self._candidate = None
            self._candidate_count = 0
            action = "weights_updated"
            reason = "backend scores refreshed; current algorithm retained"
        elif now - self._last_change_at < self.cooldown_seconds:
            action = "hold"
            reason = "algorithm switch suppressed by cooldown"
        else:
            if target == self._candidate:
                self._candidate_count += 1
            else:
                self._candidate = target
                self._candidate_count = 1
            if self._candidate_count >= self.confirmations:
                previous = self.current_algorithm
                self.current_algorithm = target
                self._last_change_at = now
                self._candidate = None
                self._candidate_count = 0
                action = "switch"
                reason = f"target algorithm {target} confirmed by consecutive metric samples"
            else:
                action = "confirming"
                reason = "waiting for consecutive metric confirmations"

        self.last_decision = {
            "action": action,
            "reason": reason,
            "policy_version": self.POLICY_VERSION,
            "target_algorithm": target,
            "current_algorithm": self.current_algorithm,
            "weights": dict(weights),
            "backend_scores": {k: round(v, 4) for k, v in scores.items()},
            "backend_metric_details": details,
            "online_backends": online,
            "average_load_score": round(average_load, 4) if average_load is not None else None,
            "load_imbalance": round(imbalance, 4) if imbalance is not None else None,
            "candidate_confirmations": self._candidate_count,
            "required_confirmations": self.confirmations,
            "global_p95_ms": global_metrics.get("l_95") if global_metrics else None,
            "global_error_rate_pct": global_metrics.get("er") if global_metrics else None,
            "global_congested": global_congested if len(scores) == len(online) else None,
        }
        return self.snapshot()

    def snapshot(self) -> dict:
        return {
            "enabled": self.enabled,
            "policy_version": self.POLICY_VERSION,
            "current_algorithm": self.current_algorithm,
            "current_weights": dict(self.current_weights),
            "confirmations_required": self.confirmations,
            "cooldown_seconds": self.cooldown_seconds,
            "sample_interval_seconds": self.sample_interval,
            "last_decision": dict(self.last_decision),
            "decision_samples": self.decisions,
        }
