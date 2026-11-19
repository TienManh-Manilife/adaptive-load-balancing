import random
from typing import Any, Dict, List, Optional


class ALBMTTBalancer:
    VALID_ALGORITHMS = (
        "round_robin",
        "random",
        "least_connections",
        "least_response_time",
        "weighted_round_robin",
        "hybrid_rr_lcs",
    )

    def __init__(self, backends: List[str]):
        if not backends:
            raise ValueError("At least one backend is required")
        self.backends = list(backends)
        self.algorithm = "round_robin"
        self.rng = random.Random()
        self.rr_index = 0
        self.hybrid_rr_lcs_cursor = 0
        self.last_strategy = self.algorithm
        self.active_conns: Dict[str, int] = {b: 0 for b in backends}
        # None means that backend has not completed a request yet.
        self.response_times: Dict[str, Optional[float]] = {b: None for b in backends}

        # --- Weighted Round Robin (Smooth WRR, Nginx-style) ---
        # Trọng số cấu hình: mặc định mỗi backend weight = 1 (cân bằng).
        self._wrr_weights: Dict[str, int] = {b: 1 for b in backends}
        # Current weight tích lũy cho thuật toán Smooth WRR.
        self._wrr_current: Dict[str, int] = {b: 0 for b in backends}

    @staticmethod
    def _normalize_algorithm(algo: str) -> str:
        return algo.strip().lower().replace("-", "_").replace(" ", "_")

    def set_algorithm(self, algo: str) -> bool:
        normalized = self._normalize_algorithm(algo)
        if normalized in self.VALID_ALGORITHMS:
            self.algorithm = normalized
            return True
        return False

    # --- WRR weight management ---

    def set_weights(self, weights: Dict[str, int]) -> bool:
        """Cập nhật trọng số cho Weighted Round Robin.

        Parameters
        ----------
        weights : dict
            Mapping backend_id -> weight (int >= 0).
            Weight = 0 loại backend khỏi phân phối WRR.
            Chỉ backend đã đăng ký mới được cập nhật.

        Returns
        -------
        bool  True nếu có ít nhất một weight > 0, False nếu tất cả = 0.
        """
        updated = dict(self._wrr_weights)
        for backend, w in weights.items():
            if backend in updated:
                updated[backend] = max(0, int(w))
        # Preserve Smooth-WRR phase when a sampler repeats the same weights.
        # Reset only when the effective configuration actually changes.
        if updated != self._wrr_weights:
            self._wrr_weights = updated
            self._wrr_current = {b: 0 for b in self.backends}
        return any(v > 0 for v in self._wrr_weights.values())

    def get_weights(self) -> Dict[str, int]:
        """Trả về trọng số WRR hiện tại."""
        return dict(self._wrr_weights)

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

    def _smooth_wrr(self, available: List[str]) -> str:
        """Smooth Weighted Round Robin (thuật toán Nginx).

        Mỗi lần chọn:
        1. current_weight[i] += effective_weight[i]   (chỉ cho backend available & weight > 0)
        2. Chọn backend có current_weight lớn nhất.
        3. current_weight[chosen] -= tổng effective_weight.

        Kết quả: phân phối mượt mà theo tỷ lệ weight, không bursty.
        """
        # Effective weights: chỉ tính backend vừa available vừa weight > 0
        candidates = [b for b in available if self._wrr_weights.get(b, 0) > 0]
        if not candidates:
            # Fallback: tất cả weight = 0 hoặc không ai available → round robin thường
            return self._round_robin_from(available)

        total_weight = sum(self._wrr_weights[b] for b in candidates)

        # Bước 1: tăng current_weight
        for b in candidates:
            self._wrr_current[b] = self._wrr_current.get(b, 0) + self._wrr_weights[b]

        # Bước 2: chọn backend có current_weight lớn nhất
        chosen = max(candidates, key=lambda b: self._wrr_current[b])

        # Bước 3: giảm current_weight của chosen
        self._wrr_current[chosen] -= total_weight

        return chosen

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

        if self.algorithm == "hybrid_rr_lcs":
            # Deterministic 50/50 request split for controlled experiments.
            use_round_robin = self.hybrid_rr_lcs_cursor % 2 == 0
            self.hybrid_rr_lcs_cursor += 1
            if use_round_robin:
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
            # First gather one observation from each backend. When several are
            # still unmeasured, prefer the one with fewer active requests.
            unmeasured = [b for b in available if self.response_times.get(b) is None]
            if unmeasured:
                minimum = min(self.active_conns.get(b, 0) for b in unmeasured)
                tied = [b for b in unmeasured if self.active_conns.get(b, 0) == minimum]
                return self._round_robin_from(tied)

            # Response time is Gateway-observed end-to-end latency (EMA). Use
            # active connections as a tie breaker so a fast node is not flooded.
            return min(
                available,
                key=lambda b: (
                    self.response_times.get(b) or float("inf"),
                    self.active_conns.get(b, 0),
                ),
            )

        if self.algorithm == "weighted_round_robin":
            return self._smooth_wrr(available)

        return self._round_robin_from(available)

    def _least_connections_from(self, available: List[str]) -> str:
        minimum = min(self.active_conns.get(b, 0) for b in available)
        tied = [b for b in available if self.active_conns.get(b, 0) == minimum]
        return self._round_robin_from(tied)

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
        self.hybrid_rr_lcs_cursor = 0
        self.last_strategy = self.algorithm
        self.active_conns = {b: 0 for b in self.backends}
        self.response_times = {b: None for b in self.backends}
        self._wrr_current = {b: 0 for b in self.backends}

    def snapshot(self) -> dict:
        return {
            "current_algorithm": self.algorithm,
            "available_algorithms": list(self.VALID_ALGORITHMS),
            "active_conns": dict(self.active_conns),
            "response_time_ema_ms": {
                b: (round(v * 1000.0, 2) if v is not None else None)
                for b, v in self.response_times.items()
            },
            "wrr_weights": dict(self._wrr_weights),
            "last_routing_strategy": self.last_strategy,
            "hybrid_split": {"round_robin": 0.5, "least_connections": 0.5},
        }
