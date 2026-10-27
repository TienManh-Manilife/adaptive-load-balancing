"""Explainable runtime policy for ALB-MTT (Adaptive Load Balancing - MTT).

Supports multi-signal adaptation across:
- Round Robin (RR): Used under low/uniform load with balanced connections.
- Least Connections (LC): Used when active connection spread indicates queue disparity.
- Least Response Time (LRT): Used when response latency spikes or node disparity is detected.

Includes anti-flapping mechanisms (confirmations and cooldown) and full backward-compatibility.
"""
from __future__ import annotations

import time
from typing import Any, Dict, List, Optional


class ALBMTTPolicy:
    """Adaptive Load Balancing Policy for ALB-MTT.

    Observes 2-3 key operational signals:
    1. Active connection spread (max(active) - min(active))
    2. Systemic average response time EMA (ms)
    3. Latency disparity ratio between slowest and fastest backend

    Switches deterministically with confirmation counts and cooldown to prevent flapping.
    """

    SUPPORTED_ALGORITHMS = ("round_robin", "least_connections", "least_response_time")

    def __init__(
        self,
        *,
        spread_threshold: int = 2,
        latency_high_threshold_ms: float = 60.0,
        latency_disparity_ratio: float = 2.0,
        confirmations: int = 3,
        cooldown_seconds: float = 8.0,
        sample_interval: float = 0.5,
    ):
        self.enabled = False
        # Thresholds
        self.spread_threshold = spread_threshold
        self.latency_high_threshold_ms = latency_high_threshold_ms
        self.latency_disparity_ratio = latency_disparity_ratio
        self.confirmations = confirmations
        self.cooldown_seconds = cooldown_seconds
        self.sample_interval = sample_interval

        # State tracking
        self.current_algorithm = "round_robin"
        self._candidate: Optional[str] = None
        self._candidate_count = 0
        self._candidate_first_seen_at = 0.0
        self._last_sample_at = -float("inf")
        self._last_change_at = -float("inf")
        self._last_adaptation_time_ms: Optional[float] = None
        self.last_decision: Dict[str, Any] = {
            "action": "keep",
            "reason": "automatic policy disabled",
        }
        self.decisions = 0

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._candidate = None
        self._candidate_count = 0
        self._candidate_first_seen_at = 0.0
        self.last_decision = {
            "action": "enabled" if self.enabled else "disabled",
            "reason": "operator configuration",
        }

    def _evaluate_target(
        self,
        active: Dict[str, int],
        response_times: Optional[Dict[str, Optional[float]]],
    ) -> tuple[str, str, Dict[str, Any]]:
        """Evaluate operational signals and determine recommended algorithm.

        Returns (target_algorithm, reason, metrics_summary)
        """
        active_vals = list(active.values()) if active else [0]
        spread = (max(active_vals) - min(active_vals)) if len(active_vals) >= 2 else 0

        # Parse response times (stored in seconds in LoadBalancer, convert to ms)
        rt_ms_map: Dict[str, float] = {}
        if response_times:
            for b, v in response_times.items():
                if v is not None and v > 0:
                    rt_ms_map[b] = round(v * 1000.0, 2)

        valid_rts = list(rt_ms_map.values())
        avg_rt_ms = (sum(valid_rts) / len(valid_rts)) if valid_rts else 0.0
        max_rt_ms = max(valid_rts) if valid_rts else 0.0
        min_rt_ms = min(valid_rts) if valid_rts else 0.0
        latency_ratio = (max_rt_ms / min_rt_ms) if (min_rt_ms > 0 and len(valid_rts) >= 2) else 1.0

        metrics_summary = {
            "active_spread": spread,
            "avg_latency_ema_ms": round(avg_rt_ms, 2),
            "max_latency_ema_ms": round(max_rt_ms, 2),
            "min_latency_ema_ms": round(min_rt_ms, 2),
            "latency_ratio": round(latency_ratio, 2),
        }

        # Rule 1 (Latency Disparity / Slow Node Degradation):
        # If one backend is significantly slower than others (ratio >= threshold with max_rt >= 25ms)
        # OR systemic latency is high (avg_rt >= latency_high_threshold_ms), route away with LRT.
        if (latency_ratio >= self.latency_disparity_ratio and max_rt_ms >= 25.0) or (
            avg_rt_ms >= self.latency_high_threshold_ms
        ):
            target = "least_response_time"
            reason = (
                f"latency disparity ratio {latency_ratio:.2f} >= {self.latency_disparity_ratio}"
                if latency_ratio >= self.latency_disparity_ratio
                else f"avg latency EMA {avg_rt_ms:.1f}ms >= {self.latency_high_threshold_ms}ms"
            )
            return target, reason, metrics_summary

        # Rule 2 (Concurrency Imbalance):
        # If active connection spread is elevated, use LC to balance queue lengths.
        if spread >= self.spread_threshold:
            target = "least_connections"
            reason = f"active request spread {spread} >= threshold {self.spread_threshold}"
            return target, reason, metrics_summary

        # Rule 3 (Normal / Homogeneous Load):
        # Both latency and connection spread are low/normal -> Round Robin (lowest overhead).
        target = "round_robin"
        reason = "load and latency are balanced; round_robin provides optimal uniform spread"
        return target, reason, metrics_summary

    def observe(
        self,
        active: Dict[str, int],
        response_times: Optional[Dict[str, Optional[float]]] = None,
        *,
        now: Optional[float] = None,
    ) -> dict:
        now = time.monotonic() if now is None else now
        if not self.enabled:
            return self.snapshot()
        if now - self._last_sample_at < self.sample_interval:
            return self.snapshot()
        self._last_sample_at = now

        values = list(active.values())
        if len(values) < 2:
            return self.snapshot()

        target, reason, summary = self._evaluate_target(active, response_times)
        self.decisions += 1

        # Case 1: Target matches current algorithm -> no switch needed
        if target == self.current_algorithm:
            self._candidate = None
            self._candidate_count = 0
            self._candidate_first_seen_at = 0.0
            self.last_decision = {
                "action": "keep",
                "reason": f"current algorithm matches: {reason}",
                "target": target,
                "active_requests": dict(active),
                **summary,
            }
            return self.snapshot()

        # Case 2: In cooldown period -> hold current algorithm
        if now - self._last_change_at < self.cooldown_seconds:
            remaining_cooldown = round(self.cooldown_seconds - (now - self._last_change_at), 2)
            self.last_decision = {
                "action": "hold",
                "reason": f"in cooldown ({remaining_cooldown}s remaining)",
                "candidate": target,
                "active_requests": dict(active),
                **summary,
            }
            return self.snapshot()

        # Case 3: Candidate tracking and confirmation counting
        if target == self._candidate:
            self._candidate_count += 1
        else:
            self._candidate = target
            self._candidate_count = 1
            self._candidate_first_seen_at = now

        # Case 4: Confirmation reached -> trigger algorithm switch!
        if self._candidate_count >= self.confirmations:
            previous = self.current_algorithm
            self.current_algorithm = target
            self._last_change_at = now
            adaptation_time_ms = round((now - self._candidate_first_seen_at) * 1000.0, 2)
            self._last_adaptation_time_ms = adaptation_time_ms
            self._candidate = None
            self._candidate_count = 0
            self._candidate_first_seen_at = 0.0
            self.last_decision = {
                "action": "switch",
                "from": previous,
                "to": target,
                "reason": reason,
                "adaptation_time_ms": adaptation_time_ms,
                "active_requests": dict(active),
                **summary,
            }
        else:
            self.last_decision = {
                "action": "confirming",
                "candidate": target,
                "confirmations": self._candidate_count,
                "required_confirmations": self.confirmations,
                "reason": reason,
                "active_requests": dict(active),
                **summary,
            }
        return self.snapshot()

    def snapshot(self) -> dict:
        return {
            "policy_name": "ALB-MTT",
            "version": "1.0",
            "enabled": self.enabled,
            "current_algorithm": self.current_algorithm,
            "spread_threshold": self.spread_threshold,
            "latency_high_threshold_ms": self.latency_high_threshold_ms,
            "latency_disparity_ratio": self.latency_disparity_ratio,
            "confirmations_required": self.confirmations,
            "cooldown_seconds": self.cooldown_seconds,
            "last_adaptation_time_ms": self._last_adaptation_time_ms,
            "last_decision": dict(self.last_decision),
            "decision_samples": self.decisions,
        }


# Compatibility alias
AdaptivePolicy = ALBMTTPolicy
