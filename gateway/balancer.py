import random
from typing import Any, Dict, List, Optional


class LoadBalancer:
    VALID_ALGORITHMS = (
        "round_robin",
        "random",
        "least_connections",
        "least_response_time",
        "adaptive_ai",
    )

    def __init__(self, backends: List[str]):
        if not backends:
            raise ValueError("At least one backend is required")
        self.backends = list(backends)
        self.algorithm = "round_robin"
        self.rng = random.Random()
        self.rr_index = 0
        self.active_conns: Dict[str, int] = {b: 0 for b in backends}
        # None means that backend has not completed a request yet.
        self.response_times: Dict[str, Optional[float]] = {b: None for b in backends}

    @staticmethod
    def _normalize_algorithm(algo: str) -> str:
        return algo.strip().lower().replace("-", "_").replace(" ", "_")

    def set_algorithm(self, algo: str) -> bool:
        normalized = self._normalize_algorithm(algo)
        if normalized in self.VALID_ALGORITHMS:
            self.algorithm = normalized
            return True
        return False

    def _available(self, server_remote_metrics: Optional[Dict[str, Any]]) -> List[str]:
        if not server_remote_metrics:
            return list(self.backends)

        alive = [
            b
            for b in self.backends
            if server_remote_metrics.get(b, {}).get("online") is True
        ]
        # During startup the health sampler may not have run yet. Fall back to
        # all configured backends so the Gateway can still attempt requests.
        return alive

    def _round_robin_from(self, available: List[str]) -> str:
        # Keep round robin deterministic even when some servers are offline.
        for _ in range(len(self.backends)):
            candidate = self.backends[self.rr_index % len(self.backends)]
            self.rr_index = (self.rr_index + 1) % len(self.backends)
            if candidate in available:
                return candidate
        return available[0]

    def select(self, server_remote_metrics: Optional[Dict[str, Any]] = None) -> str:
        available = self._available(server_remote_metrics)
        if not available:
            return ""

        if self.algorithm == "random":
            return self.rng.choice(available)

        if self.algorithm == "least_connections":
            minimum = min(self.active_conns.get(b, 0) for b in available)
            tied = [b for b in available if self.active_conns.get(b, 0) == minimum]
            return self._round_robin_from(tied)

        if self.algorithm == "least_response_time":
            unmeasured = [b for b in available if self.response_times.get(b) is None]
            if unmeasured:
                minimum = min(self.active_conns.get(b, 0) for b in unmeasured)
                tied = [b for b in unmeasured if self.active_conns.get(b, 0) == minimum]
                return self._round_robin_from(tied)

            return min(
                available,
                key=lambda b: (
                    self.response_times.get(b) or float("inf"),
                    self.active_conns.get(b, 0),
                ),
            )

        if self.algorithm == "adaptive_ai":
            # AI-Adaptive routing: routes traffic weighted by AI-allocated resources & EMA latency
            weights = []
            for b in available:
                remote = (server_remote_metrics or {}).get(b, {})
                metrics = remote.get("metrics") or {}
                ai_alloc = metrics.get("ai_allocation") or {}
                ram_alloc = float(ai_alloc.get("allocated_ram_gib", 1.0))
                cpu_alloc = float(ai_alloc.get("allocated_cpu_cores", 1.0))
                cap = max(0.2, ram_alloc * 0.4 + cpu_alloc * 0.6)

                conns = self.active_conns.get(b, 0)
                rt = self.response_times.get(b) or 0.05
                score = cap / ((1.0 + conns * 0.5) * (1.0 + rt * 10.0))
                weights.append(max(0.01, score))

            total = sum(weights)
            if total > 0:
                normalized = [w / total for w in weights]
                return self.rng.choices(available, weights=normalized, k=1)[0]
            return self._round_robin_from(available)

        return self._round_robin_from(available)

    def record_start(self, backend: str) -> None:
        self.active_conns[backend] = self.active_conns.get(backend, 0) + 1

    def record_finish(self, backend: str, duration_sec: float) -> None:
        self.active_conns[backend] = max(0, self.active_conns.get(backend, 0) - 1)
        old_rt = self.response_times.get(backend)
        if old_rt is None:
            self.response_times[backend] = duration_sec
        else:
            self.response_times[backend] = 0.8 * old_rt + 0.2 * duration_sec

    def set_seed(self, seed: int) -> None:
        self.rng.seed(seed)

    def reset_stats(self) -> None:
        self.rr_index = 0
        self.active_conns = {b: 0 for b in self.backends}
        self.response_times = {b: None for b in self.backends}

    def snapshot(self) -> dict:
        return {
            "current_algorithm": self.algorithm,
            "available_algorithms": list(self.VALID_ALGORITHMS),
            "active_conns": dict(self.active_conns),
            "response_time_ema_ms": {
                b: (round(v * 1000.0, 2) if v is not None else None)
                for b, v in self.response_times.items()
            },
        }
