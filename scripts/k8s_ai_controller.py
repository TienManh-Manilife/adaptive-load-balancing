"""Kubernetes AI Dynamic Scaling & Elasticity Controller.

This controller interfaces between the AI decision engine and Kubernetes cluster
(or the distributed orchestrator backends). It allows AI to dynamically scale
server resources in the range [0.0, CLOUD_MAX] (e.g. Server C up to 8 GiB RAM and 4 Cores).
"""
import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from typing import Dict, Optional

import httpx

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("k8s_ai_controller")

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8000")
K8S_NAMESPACE = os.getenv("K8S_NAMESPACE", "adaptive-orchestrator")

# Maximum Cloud Resource Quotas
CLOUD_SPECS = {
    "A": {"max_ram_gib": 2.0, "max_cpu_cores": 1.0, "tier": "Small/Eco"},
    "B": {"max_ram_gib": 4.0, "max_cpu_cores": 2.0, "tier": "Medium/Standard"},
    "C": {"max_ram_gib": 8.0, "max_cpu_cores": 4.0, "tier": "Large/Performance"},
}


class K8sAIController:
    def __init__(self, gateway_url: str = GATEWAY_URL, namespace: str = K8S_NAMESPACE):
        self.gateway_url = gateway_url.rstrip("/")
        self.namespace = namespace
        self.has_kubectl = shutil.which("kubectl") is not None

    def get_status(self) -> dict:
        """Fetch current telemetry and resource state from Gateway/Backends."""
        try:
            with httpx.Client(timeout=3.0) as client:
                resp = client.get(f"{self.gateway_url}/api/ai/state")
                if resp.status_code == 200:
                    return resp.json()
        except Exception as exc:
            logger.warning(f"Gateway state unavailable: {exc}")
        return {}

    def scale_k8s_deployment(self, server_id: str, ram_gib: float, cpu_cores: float) -> bool:
        """Patch Kubernetes Deployment resource limits & requests using kubectl if available."""
        if not self.has_kubectl:
            logger.info("kubectl not found in PATH; skipping direct k8s manifest patch.")
            return False

        dep_name = f"backend-{server_id.lower()}"
        mem_limit_str = f"{int(ram_gib * 1024)}Mi"
        cpu_limit_str = f"{int(cpu_cores * 1000)}m"
        mem_req_str = f"{max(128, int(ram_gib * 256))}Mi"
        cpu_req_str = f"{max(100, int(cpu_cores * 250))}m"

        cmd = [
            "kubectl", "set", "resources", f"deployment/{dep_name}",
            f"--limits=cpu={cpu_limit_str},memory={mem_limit_str}",
            f"--requests=cpu={cpu_req_str},memory={mem_req_str}",
            "-n", self.namespace,
        ]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
            if res.returncode == 0:
                logger.info(f"[K8s Patch SUCCESS] {dep_name} -> limits(cpu={cpu_limit_str}, mem={mem_limit_str})")
                return True
            else:
                logger.warning(f"[K8s Patch Error] {res.stderr.strip()}")
        except Exception as exc:
            logger.warning(f"[K8s Patch Exception] {exc}")
        return False

    def scale_server(self, server_id: str, ram_gib: Optional[float] = None, cpu_cores: Optional[float] = None) -> dict:
        """Scale a backend server's active resource within [0.0, CLOUD_MAX]."""
        sid = server_id.upper()
        if sid not in CLOUD_SPECS:
            raise ValueError(f"Unknown server ID {sid}. Must be A, B, or C.")

        max_spec = CLOUD_SPECS[sid]
        if ram_gib is not None:
            ram_gib = max(0.1, min(max_spec["max_ram_gib"], ram_gib))
        if cpu_cores is not None:
            cpu_cores = max(0.1, min(max_spec["max_cpu_cores"], cpu_cores))

        # 1. Update live running process via Gateway AI Tune API
        payload = {"server_id": sid}
        if ram_gib is not None:
            payload["allocated_ram_gib"] = round(ram_gib, 2)
        if cpu_cores is not None:
            payload["allocated_cpu_cores"] = round(cpu_cores, 2)

        result = {}
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.post(f"{self.gateway_url}/api/ai/tune", json=payload)
                if resp.status_code == 200:
                    result = resp.json()
                    logger.info(f"Successfully tuned Server {sid} via API: {result}")
        except Exception as exc:
            logger.error(f"Failed to tune Server {sid} via Gateway API: {exc}")

        # 2. Update Kubernetes Deployment definition if kubectl is present
        if ram_gib is not None and cpu_cores is not None:
            k8s_ok = self.scale_k8s_deployment(sid, ram_gib, cpu_cores)
            result["k8s_patched"] = k8s_ok

        return result

    def set_auto_mode(self, enabled: bool = True, target_p95_ms: float = 120.0) -> dict:
        """Enable or disable autonomous auto-scaling loop in Gateway."""
        try:
            with httpx.Client(timeout=5.0) as client:
                resp = client.post(
                    f"{self.gateway_url}/api/ai/auto-mode",
                    json={"enabled": enabled, "target_p95_ms": target_p95_ms},
                )
                if resp.status_code == 200:
                    logger.info(f"AI Auto-Mode set to {enabled}")
                    return resp.json()
        except Exception as exc:
            logger.error(f"Failed to set AI auto mode: {exc}")
        return {}


def main():
    parser = argparse.ArgumentParser(description="Kubernetes AI Dynamic Scaling Controller")
    parser.add_argument("--status", action="store_true", help="Print current cluster & AI resource state")
    parser.add_argument("--scale-server", choices=["A", "B", "C"], help="Target server ID to scale")
    parser.add_argument("--ram", type=float, help="Allocated RAM in GiB (e.g. 8.0 for Server C)")
    parser.add_argument("--cpu", type=float, help="Allocated CPU cores (e.g. 4.0 for Server C)")
    parser.add_argument("--auto-mode", choices=["on", "off"], help="Enable/disable autonomous AI scaling")
    parser.add_argument("--target-p95", type=float, default=120.0, help="Target P95 latency in ms")
    parser.add_argument("--gateway-url", default=GATEWAY_URL, help="Gateway URL")

    args = parser.parse_args()
    ctrl = K8sAIController(gateway_url=args.gateway_url)

    if args.scale_server:
        res = ctrl.scale_server(args.scale_server, ram_gib=args.ram, cpu_cores=args.cpu)
        print(json.dumps(res, indent=2))
        return

    if args.auto_mode:
        res = ctrl.set_auto_mode(enabled=(args.auto_mode == "on"), target_p95_ms=args.target_p95)
        print(json.dumps(res, indent=2))
        return

    # Default: show status
    status = ctrl.get_status()
    print("==============================================================")
    print(" KUBERNETES AI RESOURCE ORCHESTRATION STATUS ")
    print("==============================================================")
    print(f"Gateway URL: {ctrl.gateway_url}")
    print(f"kubectl CLI present: {ctrl.has_kubectl}")
    print("\nCloud Hardware Specifications (Maximum Quotas):")
    for sid, sp in CLOUD_SPECS.items():
        print(f"  Server {sid} ({sp['tier']}): Max {sp['max_ram_gib']} GiB RAM, {sp['max_cpu_cores']} vCPU")

    if status.get("servers"):
        print("\nLive Server Allocations:")
        for sid, s in status["servers"].items():
            ai = s.get("ai_allocation", {})
            print(f"  Server {sid}: {ai.get('allocated_ram_gib', 'N/A')} GiB RAM, {ai.get('allocated_cpu_cores', 'N/A')} Cores ({ai.get('intensity_pct', 'N/A')}%) - Active Conns: {s.get('active_requests')}")

    if status.get("auto_scaler"):
        asc = status["auto_scaler"]
        print(f"\nAI Auto-Scaler: {'ENABLED' if asc.get('enabled') else 'DISABLED'} (Target P95: {asc.get('target_p95_ms')}ms)")
        print(f"Last Action: {asc.get('last_action')}")


if __name__ == "__main__":
    main()
