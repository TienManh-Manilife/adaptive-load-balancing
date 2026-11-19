"""ALB-MTT v2 slow-loop multi-metric capacity controller.

The predictive data plane in balancer.py reacts on *each request*.  This
controller only updates coarse capacity priors once per telemetry sample; it
does not postpone congestion response behind RR/LC/WRR switch confirmations.
"""
from __future__ import annotations

import math
import statistics
import time
from typing import Any, Dict, Optional


class ALBMTTPolicy:
    POLICY_VERSION = "alb_mtt_predictive_multimetric_v2"
    ALGORITHM = "adaptive_predictive"
    METRIC_WEIGHTS = {
        "cpu": 0.12,
        "ram": 0.06,
        "active": 0.28,
        "latency": 0.36,
        "error": 0.18,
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
        # Legacy configuration remains accepted for API compatibility.  There
        # is no algorithm-switch cooldown because the scheduler is always live.
        self.confirmations = max(1, int(confirmations))
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self.sample_interval = max(0.0, float(sample_interval))
        self.low_load_threshold = max(0.0, float(low_load_threshold))
        self.imbalance_threshold = max(0.0, float(imbalance_threshold))
        self.latency_target_ms = max(1.0, float(latency_target_ms))
        self.error_target_pct = max(0.1, float(error_target_pct))
        self.max_weight = max(2, int(max_weight))
        self.stale_after_seconds = max(0.1, float(stale_after_seconds))
        self.weight_smoothing_alpha = min(1.0, max(0.0, float(weight_smoothing_alpha)))
        self.current_algorithm = self.ALGORITHM
        self.current_weights: Dict[str, int] = {}
        self._last_sample_at: Optional[float] = None
        self._last_totals: Dict[str, tuple[int, int]] = {}
        self._recent_error_pct: Dict[str, float] = {}
        self.last_decision = {
            "action": "keep", "reason": "automatic policy disabled",
            "policy_version": self.POLICY_VERSION,
        }
        self.decisions = 0

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self.current_algorithm = self.ALGORITHM
        self._last_sample_at = None
        self._last_totals.clear()
        self._recent_error_pct.clear()
        self.current_weights.clear()
        self.last_decision = {
            "action": "enabled" if self.enabled else "disabled",
            "reason": "predictive routing immediately active" if self.enabled else "operator configuration",
            "policy_version": self.POLICY_VERSION,
            "current_algorithm": self.current_algorithm,
        }

    def reset(self) -> None:
        self.enabled = False
        self.current_algorithm = self.ALGORITHM
        self.current_weights.clear()
        self._last_sample_at = None
        self._last_totals.clear()
        self._recent_error_pct.clear()
        self.decisions = 0
        self.last_decision = {
            "action": "reset", "reason": "benchmark reset",
            "policy_version": self.POLICY_VERSION,
        }

    @staticmethod
    def _number(value: Any) -> Optional[float]:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            result = float(value)
            if 0.0 <= result and math.isfinite(result):
                return result
        return None

    def _recent_error(self, backend: str, data: dict) -> Optional[float]:
        totals = data.get("totals")
        if not isinstance(totals, dict):
            return self._number(data.get("er"))
        sent = self._number(totals.get("requests"))
        failed = self._number(totals.get("failed"))
        if sent is None or failed is None:
            return self._number(data.get("er"))
        counters = (int(sent), int(failed))
        previous = self._last_totals.get(backend)
        self._last_totals[backend] = counters
        if previous is None or counters[0] < previous[0] or counters[1] < previous[1]:
            return self._recent_error_pct.get(backend, 0.0)
        delta_sent = counters[0] - previous[0]
        delta_failed = counters[1] - previous[1]
        current = 100.0 * delta_failed / delta_sent if delta_sent else 0.0
        old = self._recent_error_pct.get(backend, 0.0)
        # Old outage errors decay rather than punishing a recovered server for
        # the rest of a benchmark run.
        result = 0.50 * old + 0.50 * current
        self._recent_error_pct[backend] = result
        return result

    def _backend_score(self, data: dict, active_reference: float) -> tuple[Optional[float], dict]:
        values: Dict[str, float] = {}
        cpu = self._number(data.get("cpu_ba"))
        ram_pct = self._number(data.get("ram_usage_pct"))
        active = self._number(data.get("arpb", data.get("active_requests")))
        latency = self._number(data.get("l_avg"))
        error = self._number(data.get("_recent_error_pct", data.get("er")))
        if cpu is not None:
            values["cpu"] = min(1.0, cpu / 100.0)
        if ram_pct is not None:
            values["ram"] = min(1.0, ram_pct / 100.0)
        if active is not None:
            values["active"] = min(1.0, active / max(1.0, active_reference))
        if latency is not None:
            values["latency"] = min(1.0, latency / self.latency_target_ms)
        if error is not None:
            values["error"] = min(1.0, error / self.error_target_pct)
        available_weight = sum(self.METRIC_WEIGHTS[name] for name in values)
        if available_weight <= 0:
            return None, {"available_metrics": [], "components": {}}
        result = sum(self.METRIC_WEIGHTS[name] * val for name, val in values.items()) / available_weight
        return result, {"available_metrics": list(values), "components": values}

    def _make_weights(self, scores: Dict[str, float], online: list[str],
                      backends: list[str]) -> Dict[str, int]:
        weights = {backend: 0 for backend in backends}
        if not online:
            return weights
        if not scores:
            return {backend: (self.max_weight if backend in online else 0) for backend in backends}
        span = max(scores.values()) - min(scores.values())
        # Equal-capacity nodes should not be made unequal by telemetry jitter.
        if span < max(0.18, self.imbalance_threshold):
            target = {backend: self.max_weight for backend in online}
        else:
            minimum = min(scores.values())
            target = {
                backend: max(2, min(self.max_weight, int(round(
                    self.max_weight * math.exp(-2.0 * (scores[backend] - minimum))
                ))))
                for backend in online
            }
        for backend in online:
            desired = target[backend]
            previous = self.current_weights.get(backend)
            if previous and previous > 0:
                alpha = self.weight_smoothing_alpha
                smoothed = int(round(alpha * desired + (1.0 - alpha) * previous))
                # One-step noisy fluctuations do not reset Smooth WRR or
                # the benchmark's control-plane stability signature.
                if abs(smoothed - previous) <= 1 and abs(desired - previous) <= 2:
                    smoothed = previous
                desired = max(1, min(self.max_weight, smoothed))
            weights[backend] = desired
        return weights

    def observe(self, backends: Dict[str, dict], global_metrics: Optional[dict] = None,
                *, now: Optional[float] = None) -> dict:
        now = time.monotonic() if now is None else now
        if not self.enabled:
            return self.snapshot()
        if self._last_sample_at is not None and now - self._last_sample_at < self.sample_interval:
            return self.snapshot()
        self._last_sample_at = now
        self.decisions += 1
        self.current_algorithm = self.ALGORITHM
        online = []
        active_values = []
        with_recent_error: Dict[str, dict] = {}
        for backend, item in backends.items():
            if not isinstance(item, dict):
                continue
            # Update error history even for nodes that went offline; the
            # online/fresh check is separately authoritative for routing.
            recent_error = self._recent_error(backend, item)
            enriched = dict(item)
            enriched["_recent_error_pct"] = recent_error
            with_recent_error[backend] = enriched
            if item.get("online") is not True:
                continue
            age = self._number(item.get("metrics_age_s"))
            if age is not None and age > self.stale_after_seconds:
                continue
            online.append(backend)
            active = self._number(item.get("arpb", item.get("active_requests")))
            if active is not None:
                active_values.append(active)

        if not online:
            self.current_weights = {backend: 0 for backend in backends}
            self.last_decision = {
                "action": "hold", "reason": "no healthy backend has fresh metrics",
                "policy_version": self.POLICY_VERSION,
                "current_algorithm": self.current_algorithm,
                "online_backends": [],
                "weights": dict(self.current_weights),
            }
            return self.snapshot()

        active_reference = max(1.0, statistics.fmean(active_values) if active_values else 1.0)
        scores: Dict[str, float] = {}
        details: Dict[str, dict] = {}
        for backend in online:
            score, detail = self._backend_score(with_recent_error[backend], active_reference)
            if score is not None:
                scores[backend] = score
                details[backend] = detail
        # A node with missing telemetry receives equal capacity until enough
        # evidence exists, not an arbitrarily extreme preference.
        if len(scores) != len(online):
            weights = {b: (self.max_weight if b in online else 0) for b in backends}
        else:
            weights = self._make_weights(scores, online, list(backends))
        action = "weights_updated" if weights != self.current_weights else "keep"
        self.current_weights = weights
        values = list(scores.values())
        global_metrics = global_metrics or {}
        global_p95 = self._number(global_metrics.get("l_95"))
        global_error = self._number(global_metrics.get("er"))
        self.last_decision = {
            "action": action,
            "reason": "per-request predictive routing; slow capacity priors refreshed",
            "policy_version": self.POLICY_VERSION,
            "target_algorithm": self.current_algorithm,
            "current_algorithm": self.current_algorithm,
            "weights": dict(weights),
            "backend_scores": {k: round(v, 4) for k, v in scores.items()},
            "backend_metric_details": details,
            "online_backends": online,
            "average_load_score": round(statistics.fmean(values), 4) if values else None,
            "load_imbalance": round(max(values) - min(values), 4) if len(values) > 1 else 0.0,
            "candidate_confirmations": 0,
            "required_confirmations": self.confirmations,
            "global_p95_ms": global_p95,
            "global_error_rate_pct": global_error,
            "global_congested": (
                (global_p95 is not None and global_p95 >= self.latency_target_ms)
                or (global_error is not None and global_error >= self.error_target_pct)
            ),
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
