"""Self-contained routing engine for ALB-MTT.

The fixed baseline balancer is deliberately not imported here.  In addition to
its legacy algorithms this engine implements request-time predictive routing.
The controller samples slower resource signals, while the data plane reacts to
in-flight work and failed requests immediately.
"""
from __future__ import annotations

from collections import Counter, deque
import math
import random
import statistics
import time
from typing import Any, Dict, List, Optional


class ALBMTTBalancer:
    VALID_ALGORITHMS = (
        "round_robin", "random", "least_connections", "least_response_time",
        "weighted_round_robin", "hybrid_rr_lcs", "adaptive_predictive",
    )

    def __init__(self, backends: List[str]):
        if not backends:
            raise ValueError("At least one backend is required")
        self.backends = list(backends)
        self.algorithm = "adaptive_predictive"
        self.rng = random.Random()
        self.rr_index = 0
        self.hybrid_rr_lcs_cursor = 0
        self.last_strategy = self.algorithm
        self.active_conns: Dict[str, int] = {b: 0 for b in backends}
        self.response_times: Dict[str, Optional[float]] = {b: None for b in backends}
        self._wrr_weights: Dict[str, int] = {b: 1 for b in backends}
        self._wrr_current: Dict[str, int] = {b: 0 for b in backends}
        self._service_ema: Dict[str, Dict[str, float]] = {b: {} for b in backends}
        self._inflight_classes: Dict[str, Counter] = {b: Counter() for b in backends}
        self._recent_dispatches = deque(maxlen=192)
        self._blocked_until: Dict[str, float] = {b: 0.0 for b in backends}
        self._failure_streak: Dict[str, int] = {b: 0 for b in backends}
        self._health_seen_offline: Dict[str, bool] = {b: False for b in backends}
        self._telemetry: Dict[str, dict] = {b: {} for b in backends}
        self._last_prediction_ms: Dict[str, float] = {}
        self._routing_count = 0

    @staticmethod
    def _normalize_algorithm(algo: str) -> str:
        return algo.strip().lower().replace("-", "_").replace(" ", "_")

    def set_algorithm(self, algo: str) -> bool:
        normalized = self._normalize_algorithm(algo)
        if normalized in self.VALID_ALGORITHMS:
            self.algorithm = normalized
            return True
        return False

    def set_weights(self, weights: Dict[str, int]) -> bool:
        updated = dict(self._wrr_weights)
        for backend, weight in weights.items():
            if backend in updated:
                updated[backend] = max(0, int(weight))
        if updated != self._wrr_weights:
            self._wrr_weights = updated
            self._wrr_current = {b: 0 for b in self.backends}
        return any(weight > 0 for weight in self._wrr_weights.values())

    def get_weights(self) -> Dict[str, int]:
        return dict(self._wrr_weights)

    @staticmethod
    def _safe_percentage(value: Any) -> Optional[float]:
        try:
            if value is None or isinstance(value, bool):
                return None
            result = float(value)
            return min(100.0, max(0.0, result)) if math.isfinite(result) else None
        except (TypeError, ValueError):
            return None

    def update_telemetry(self, snapshots: Dict[str, dict]) -> None:
        """Accept only fresh per-backend telemetry, never inferred host CPU/RAM."""
        for backend in self.backends:
            item = snapshots.get(backend, {})
            if not isinstance(item, dict) or item.get("online") is not True:
                self._health_seen_offline[backend] = True
                self._telemetry[backend] = {}
                continue
            if self._health_seen_offline[backend]:
                # Only a confirmed offline -> online transition clears circuit
                # state early.  Avoid eagerly reopening on a stale true value.
                self._blocked_until[backend] = 0.0
                self._failure_streak[backend] = 0
                self._health_seen_offline[backend] = False
            age = item.get("metrics_age_s")
            try:
                fresh = age is None or (0.0 <= float(age) <= 5.0)
            except (TypeError, ValueError):
                fresh = False
            self._telemetry[backend] = {
                "cpu": self._safe_percentage(item.get("cpu_ba")) if fresh else None,
                "ram": self._safe_percentage(item.get("ram_usage_pct")) if fresh else None,
            }

    def _available(self, server_remote_metrics: Optional[Dict[str, Any]]) -> List[str]:
        if not server_remote_metrics:
            return list(self.backends)
        return [
            b for b in self.backends
            if isinstance(server_remote_metrics.get(b), dict)
            and server_remote_metrics[b].get("online") is True
        ]

    def _smooth_wrr(self, available: List[str]) -> str:
        candidates = [b for b in available if self._wrr_weights.get(b, 0) > 0]
        if not candidates:
            return self._round_robin_from(available)
        total_weight = sum(self._wrr_weights[b] for b in candidates)
        for b in candidates:
            self._wrr_current[b] = self._wrr_current.get(b, 0) + self._wrr_weights[b]
        chosen = max(candidates, key=lambda b: self._wrr_current[b])
        self._wrr_current[chosen] -= total_weight
        return chosen

    def _round_robin_from(self, available: List[str]) -> str:
        for _ in range(len(self.backends)):
            candidate = self.backends[self.rr_index % len(self.backends)]
            self.rr_index = (self.rr_index + 1) % len(self.backends)
            if candidate in available:
                return candidate
        return available[0]

    def _least_connections_from(self, available: List[str]) -> str:
        minimum = min(self.active_conns.get(b, 0) for b in available)
        tied = [b for b in available if self.active_conns.get(b, 0) == minimum]
        return self._round_robin_from(tied)

    def _service_estimate(self, backend: str, workload: str) -> float:
        """Use class-specific backend processing time rather than mixed gateway RTT.

        Unseen backends use peer observations, avoiding a permanent cold-start
        penalty or a flood toward a backend with an artificially low prior.
        """
        observed = self._service_ema[backend].get(workload)
        if observed is not None:
            return observed
        peers = [
            times[workload] for times in self._service_ema.values()
            if workload in times
        ]
        return statistics.median(peers) if peers else 0.05

    def _predictive_select(self, available: List[str], workload: str) -> str:
        now = time.monotonic()
        # A failed /work is known faster than the periodic /health poll.  Do not
        # send another request to a recently failed node while the sampler is
        # still reporting its old healthy state.
        eligible = [b for b in available if self._blocked_until[b] <= now]
        if not eligible:
            return ""  # fail fast; do not knowingly route to quarantined nodes

        cpus = [v["cpu"] for b in eligible if (v := self._telemetry[b]).get("cpu") is not None]
        rams = [v["ram"] for b in eligible if (v := self._telemetry[b]).get("ram") is not None]
        cpu_floor = min(cpus) if cpus else None
        ram_floor = min(rams) if rams else None
        max_weight = max((self._wrr_weights[b] for b in eligible), default=1)
        prediction: Dict[str, float] = {}
        for b in eligible:
            service = self._service_estimate(b, workload)
            # Sum outstanding service for different workload classes; requests
            # are also counted on their fast per-request gateway start/finish.
            classes = self._inflight_classes[b]
            backlog = sum(
                count * self._service_estimate(b, kind)
                for kind, count in classes.items()
            )
            unknown = max(0, self.active_conns[b] - sum(classes.values()))
            backlog += unknown * service
            # Only a portion of overlapping async work creates real queueing;
            # assuming serial processing would over-penalize I/O-bound nodes.
            predicted = service + 0.45 * backlog
            telemetry = self._telemetry[b]
            cpu = telemetry.get("cpu")
            ram = telemetry.get("ram")
            if cpu is not None and cpu_floor is not None:
                predicted *= 1.0 + 0.40 * max(0.0, cpu - cpu_floor - 12.0) / 100.0
            if ram is not None and ram_floor is not None:
                predicted *= 1.0 + 0.25 * max(0.0, ram - ram_floor - 12.0) / 100.0
            # Capacity weights are a slow, bounded prior; live queue and
            # service time still dominate to prevent double-counting latency.
            weight = max(1, self._wrr_weights.get(b, 1))
            predicted *= 1.0 + 0.30 * (max_weight - weight) / max_weight
            prediction[b] = predicted
        self._last_prediction_ms = {b: round(v * 1000.0, 3) for b, v in prediction.items()}

        # Smooth WRR is an important stability anchor: pure shortest-delay
        # schedulers chase transient queue/latency noise, causing bursts even on
        # identical nodes (especially with Python CPU-heavy workloads).
        # Override the smooth schedule only for a *material* anomaly.
        anchor = self._smooth_wrr(eligible)
        best = min(prediction.values())
        backlog_gap = self.active_conns[anchor] - min(self.active_conns[b] for b in eligible)
        service_gap = self._service_estimate(anchor, workload) / max(
            0.001, min(self._service_estimate(b, workload) for b in eligible)
        )
        cpu_anchor = self._telemetry[anchor].get("cpu")
        cpu_gap = ((cpu_anchor - cpu_floor) if cpu_anchor is not None and cpu_floor is not None
                   else 0.0)
        meaningful_anomaly = backlog_gap >= 4 or service_gap > 1.40 or cpu_gap >= 30.0
        if prediction[anchor] <= best * 1.35 + 0.008 or not meaningful_anomaly:
            chosen = anchor
        else:
            # Ignore close predictions and balance recent requests.  Do not
            # steer all traffic to the same momentarily fast backend.
            margin = max(0.005, 0.12 * best)
            candidates = [b for b in eligible if prediction[b] <= best + margin]
            recent = Counter(b for b in self._recent_dispatches if b in eligible)
            least = min(recent[b] for b in candidates)
            tied = [b for b in candidates if recent[b] == least]
            chosen = self._round_robin_from(tied)
        self._recent_dispatches.append(chosen)
        return chosen

    def select(self, server_remote_metrics: Optional[Dict[str, Any]] = None,
               *, workload: str = "default") -> str:
        available = self._available(server_remote_metrics)
        if not available:
            return ""
        self._routing_count += 1
        if self.algorithm == "adaptive_predictive":
            self.last_strategy = "predictive_shortest_expected_delay"
            return self._predictive_select(available, workload)
        if self.algorithm == "hybrid_rr_lcs":
            use_rr = self.hybrid_rr_lcs_cursor % 2 == 0
            self.hybrid_rr_lcs_cursor += 1
            if use_rr:
                self.last_strategy = "round_robin"
                return self._round_robin_from(available)
            self.last_strategy = "least_connections"
            return self._least_connections_from(available)
        self.last_strategy = self.algorithm
        if self.algorithm == "random":
            return self.rng.choice(available)
        if self.algorithm == "least_connections":
            return self._least_connections_from(available)
        if self.algorithm == "least_response_time":
            unmeasured = [b for b in available if self.response_times[b] is None]
            if unmeasured:
                return self._least_connections_from(unmeasured)
            return min(available, key=lambda b: (self.response_times[b], self.active_conns[b]))
        if self.algorithm == "weighted_round_robin":
            return self._smooth_wrr(available)
        return self._round_robin_from(available)

    def record_start(self, backend: str, workload: str = "default") -> None:
        self.active_conns[backend] = self.active_conns.get(backend, 0) + 1
        self._inflight_classes[backend][workload] += 1

    def record_finish(self, backend: str, duration_sec: float,
                      *, workload: str = "default", success: bool = True,
                      processing_time_sec: Optional[float] = None) -> None:
        self.active_conns[backend] = max(0, self.active_conns.get(backend, 0) - 1)
        classes = self._inflight_classes.get(backend)
        if classes is not None and classes.get(workload, 0) > 0:
            classes[workload] -= 1
            if not classes[workload]:
                del classes[workload]
        if not success:
            # Exponential backoff is deliberately short; a restored backend
            # can rejoin automatically without waiting for historical ER to fade.
            streak = min(5, self._failure_streak.get(backend, 0) + 1)
            self._failure_streak[backend] = streak
            self._blocked_until[backend] = max(
                self._blocked_until.get(backend, 0.0),
                time.monotonic() + min(2.0, 0.7 * 2 ** (streak - 1)),
            )
            return
        self._failure_streak[backend] = 0
        self._blocked_until[backend] = 0.0
        if not math.isfinite(duration_sec) or duration_sec < 0:
            return
        old_rt = self.response_times.get(backend)
        self.response_times[backend] = (
            duration_sec if old_rt is None else 0.65 * old_rt + 0.35 * duration_sec
        )
        # Processing time, when present, avoids conflating gateway/network
        # overhead with backend capacity.  Fallback to observed RTT only when
        # the backend does not provide processing_time_ms.
        service = processing_time_sec if processing_time_sec is not None else duration_sec
        if not math.isfinite(service) or service <= 0:
            return
        service = min(service, 30.0)
        old = self._service_ema[backend].get(workload)
        self._service_ema[backend][workload] = (
            service if old is None else 0.72 * old + 0.28 * service
        )

    def set_seed(self, seed: int) -> None:
        self.rng.seed(seed)

    def reset_stats(self) -> None:
        self.rr_index = 0
        self.hybrid_rr_lcs_cursor = 0
        self.last_strategy = self.algorithm
        self.active_conns = {b: 0 for b in self.backends}
        self.response_times = {b: None for b in self.backends}
        self._wrr_current = {b: 0 for b in self.backends}
        self._service_ema = {b: {} for b in self.backends}
        self._inflight_classes = {b: Counter() for b in self.backends}
        self._recent_dispatches.clear()
        self._blocked_until = {b: 0.0 for b in self.backends}
        self._failure_streak = {b: 0 for b in self.backends}
        self._health_seen_offline = {b: False for b in self.backends}
        self._telemetry = {b: {} for b in self.backends}
        self._last_prediction_ms.clear()
        self._routing_count = 0

    def snapshot(self) -> dict:
        now = time.monotonic()
        return {
            "current_algorithm": self.algorithm,
            "available_algorithms": list(self.VALID_ALGORITHMS),
            "active_conns": dict(self.active_conns),
            "response_time_ema_ms": {
                b: round(v * 1000.0, 2) if v is not None else None
                for b, v in self.response_times.items()
            },
            "service_time_ema_ms": {
                b: {k: round(v * 1000.0, 3) for k, v in models.items()}
                for b, models in self._service_ema.items()
            },
            "prediction_ms": dict(self._last_prediction_ms),
            "circuit_open": {b: self._blocked_until[b] > now for b in self.backends},
            "wrr_weights": dict(self._wrr_weights),
            "last_routing_strategy": self.last_strategy,
            "routed_requests": self._routing_count,
            "hybrid_split": {"round_robin": 0.5, "least_connections": 0.5},
        }
