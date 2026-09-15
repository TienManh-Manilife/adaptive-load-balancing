import random
import time
from typing import Dict, List, Any

class LoadBalancer:
    def __init__(self, backends: List[str]):
        self.backends = backends
        self.algorithm = "round_robin"
        self.rr_index = 0
        # dem connection dang xu ly tren tung backend
        self.active_conns: Dict[str, int] = {b: 0 for b in backends}
        # tinh response time trung binh luu lai
        self.response_times: Dict[str, float] = {b: 0.05 for b in backends}

    def set_algorithm(self, algo: str) -> bool:
        valid_algos = ["round_robin", "random", "least_connections", "least_response_time"]
        if algo in valid_algos:
            self.algorithm = algo
            return True
        return False

    def select(self, server_remote_metrics: Dict[str, Any] = None) -> str:
        # chi lay nhung server con song
        available = self.backends
        if server_remote_metrics:
            alive = [
                b for b in self.backends 
                if server_remote_metrics.get(b, {}).get("online", True)
            ]
            if alive:
                available = alive

        if self.algorithm == "random":
            return random.choice(available)

        elif self.algorithm == "least_connections":
            # chon node it request nhat
            def get_conns(b):
                if server_remote_metrics and b in server_remote_metrics:
                    m = server_remote_metrics[b].get("metrics", {})
                    if "active_requests" in m:
                        return m["active_requests"]
                return self.active_conns.get(b, 0)
            return min(available, key=get_conns)

        elif self.algorithm == "least_response_time":
            # uu tien node phan hoi nhanh nhat
            def get_rt(b):
                if server_remote_metrics and b in server_remote_metrics:
                    m = server_remote_metrics[b].get("metrics", {})
                    if "processing_time_ms" in m:
                        return m["processing_time_ms"]
                return self.response_times.get(b, 0.05)
            return min(available, key=get_rt)

        else:
            # mac dinh chay xoay vong round robin
            choice = available[self.rr_index % len(available)]
            self.rr_index = (self.rr_index + 1) % len(available)
            return choice

    def record_start(self, backend: str):
        self.active_conns[backend] = self.active_conns.get(backend, 0) + 1

    def record_finish(self, backend: str, duration_sec: float):
        self.active_conns[backend] = max(0, self.active_conns.get(backend, 1) - 1)
        # cong thuc ema lam min thoi gian phan hoi
        old_rt = self.response_times.get(backend, 0.05)
        self.response_times[backend] = 0.8 * old_rt + 0.2 * duration_sec
