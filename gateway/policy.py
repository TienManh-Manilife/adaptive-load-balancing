"""Explainable runtime policy for switching between RR and LCS."""
from __future__ import annotations

import time
from typing import Dict, Optional


class AdaptivePolicy:
    """Switch only after sustained imbalance, with a cooldown to avoid flapping."""

    def __init__(self, *, spread_threshold: int = 2, confirmations: int = 3,
                 cooldown_seconds: float = 10.0, sample_interval: float = 1.0):
        self.enabled = False
        self.spread_threshold = spread_threshold
        self.confirmations = confirmations
        self.cooldown_seconds = cooldown_seconds
        self.sample_interval = sample_interval
        self.current_algorithm = "round_robin"
        self._candidate: Optional[str] = None
        self._candidate_count = 0
        self._last_sample_at = 0.0
        self._last_change_at = 0.0
        self.last_decision = {"action": "keep", "reason": "automatic policy disabled"}
        self.decisions = 0

    def set_enabled(self, enabled: bool) -> None:
        self.enabled = bool(enabled)
        self._candidate = None
        self._candidate_count = 0
        self.last_decision = {
            "action": "enabled" if self.enabled else "disabled",
            "reason": "operator configuration",
        }

    def observe(self, active: Dict[str, int], *, now: Optional[float] = None) -> dict:
        now = time.monotonic() if now is None else now
        if not self.enabled:
            return self.snapshot()
        if now - self._last_sample_at < self.sample_interval:
            return self.snapshot()
        self._last_sample_at = now
        values = list(active.values())
        if len(values) < 2:
            return self.snapshot()

        spread = max(values) - min(values)
        target = "least_connections" if spread >= self.spread_threshold else "round_robin"
        self.decisions += 1
        if target == self.current_algorithm:
            self._candidate = None
            self._candidate_count = 0
            self.last_decision = {
                "action": "keep", "reason": "current algorithm matches observed load",
                "active_requests": dict(active), "spread": spread,
            }
            return self.snapshot()

        if now - self._last_change_at < self.cooldown_seconds:
            self.last_decision = {
                "action": "hold", "reason": "cooldown", "candidate": target,
                "active_requests": dict(active), "spread": spread,
            }
            return self.snapshot()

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
            self.last_decision = {
                "action": "switch", "from": previous, "to": target,
                "reason": f"active request spread {spread} reached threshold {self.spread_threshold}",
                "active_requests": dict(active), "spread": spread,
            }
        else:
            self.last_decision = {
                "action": "confirming", "candidate": target,
                "confirmations": self._candidate_count,
                "required_confirmations": self.confirmations,
                "active_requests": dict(active), "spread": spread,
            }
        return self.snapshot()

    def snapshot(self) -> dict:
        return {
            "enabled": self.enabled,
            "current_algorithm": self.current_algorithm,
            "spread_threshold": self.spread_threshold,
            "confirmations_required": self.confirmations,
            "cooldown_seconds": self.cooldown_seconds,
            "last_decision": dict(self.last_decision),
            "decision_samples": self.decisions,
        }
