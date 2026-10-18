"""Test suite for Kubernetes Cloud Heterogeneous Allocation & AI Elastic Scaling."""
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PORT = 19700
procs = []


def launch(mod, port, env=None):
    e = os.environ.copy()
    e["PYTHONPATH"] = str(ROOT)
    if env:
        e.update(env)
    p = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            mod,
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "error",
        ],
        cwd=ROOT,
        env=e,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    procs.append(p)
    return p


def wait_ready(url, deadline=20):
    until = time.monotonic() + deadline
    while time.monotonic() < until:
        try:
            r = httpx.get(url + "/health", timeout=1.0)
            if r.status_code == 200:
                return r.json()
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Service not ready: {url}")


def run_tests():
    try:
        print("[1/5] Launching 3 heterogeneous backend servers & gateway...")
        # Server A: 2GiB, Server B: 4GiB, Server C: 8GiB
        cloud_quotas = {
            "A": {"MAX_RAM_GIB": "2.0", "MAX_CPU_CORES": "1.0", "MAX_STORAGE_GIB": "10.0"},
            "B": {"MAX_RAM_GIB": "4.0", "MAX_CPU_CORES": "2.0", "MAX_STORAGE_GIB": "20.0"},
            "C": {"MAX_RAM_GIB": "8.0", "MAX_CPU_CORES": "4.0", "MAX_STORAGE_GIB": "40.0"},
        }

        for i, sid in enumerate("ABC", 1):
            env_vars = {
                "SERVER_ID": sid,
                "PORT": str(PORT + i),
                **cloud_quotas[sid],
            }
            launch("backend_servers.server:app", PORT + i, env_vars)

        gw_env = {
            f"BACKEND_{sid}_URL": f"http://127.0.0.1:{PORT+i}"
            for i, sid in enumerate("ABC", 1)
        }
        gw_env["SELF_URL"] = f"http://127.0.0.1:{PORT}"
        launch("gateway.app:app", PORT, gw_env)

        gw_url = f"http://127.0.0.1:{PORT}"
        wait_ready(gw_url)
        for i, sid in enumerate("ABC", 1):
            health = wait_ready(f"http://127.0.0.1:{PORT+i}")
            assert health["cloud_limits"]["max_ram_gib"] == float(cloud_quotas[sid]["MAX_RAM_GIB"])
            assert health["cloud_limits"]["max_cpu_cores"] == float(cloud_quotas[sid]["MAX_CPU_CORES"])
            print(f"  -> Server {sid}: Cloud Max = {health['cloud_limits']['max_ram_gib']} GiB RAM, {health['cloud_limits']['max_cpu_cores']} vCPU")

        print("[PASS] Verified 3 servers launched with heterogeneous cloud hardware specs (A: 2GiB, B: 4GiB, C: 8GiB)!")

        # Wait for Gateway sampler
        time.sleep(2.0)
        snap = httpx.get(f"{gw_url}/metrics-json").json()
        assert all(snap["servers"][sid]["online"] for sid in "ABC")
        print("[PASS] Gateway successfully detected all 3 heterogeneous nodes!")

        print("[2/5] Testing AI Dynamic Resource Scaling [0.0 - MAX]...")
        # Test AI scaling Server C up to 8.0 GiB RAM and 4.0 Cores
        tune_resp = httpx.post(
            f"{gw_url}/api/ai/tune",
            json={"server_id": "C", "allocated_ram_gib": 8.0, "allocated_cpu_cores": 4.0},
        ).json()
        assert tune_resp["status"] == "success"
        server_c_alloc = tune_resp["results"]["C"]["ai_allocation"]
        assert server_c_alloc["allocated_ram_gib"] == 8.0
        assert server_c_alloc["allocated_cpu_cores"] == 4.0
        assert server_c_alloc["intensity_pct"] == 100.0
        print("  -> Scaled Server C to MAX 8.0 GiB RAM & 4.0 CPU cores (100% intensity)!")

        # Test AI scaling Server A down to 0.5 GiB RAM (Eco mode)
        tune_a = httpx.post(
            f"{gw_url}/api/ai/tune",
            json={"server_id": "A", "allocated_ram_gib": 0.5, "allocated_cpu_cores": 0.25},
        ).json()
        assert tune_a["results"]["A"]["ai_allocation"]["allocated_ram_gib"] == 0.5
        print("  -> Scaled Server A down to 0.5 GiB RAM (25% intensity)!")

        # Test clamping above max: trying to set 100 GiB on Server A (Max is 2.0 GiB)
        tune_clamp = httpx.post(
            f"{gw_url}/api/ai/tune",
            json={"server_id": "A", "allocated_ram_gib": 50.0},
        ).json()
        assert tune_clamp["results"]["A"]["ai_allocation"]["allocated_ram_gib"] == 2.0
        print("  -> Verified safety clamp: Server A correctly clamped to Cloud Max 2.0 GiB RAM!")

        print("[PASS] AI Dynamic Resource Allocation [0.0 - MAX] verified!")

        print("[3/5] Testing Adaptive AI routing algorithm on Gateway...")
        algo_resp = httpx.post(f"{gw_url}/algorithm/adaptive_ai").json()
        assert algo_resp["current_algorithm"] == "adaptive_ai"
        work_res = httpx.post(
            f"{gw_url}/work",
            json={"workload": "light", "payload_size": 100},
            timeout=5.0,
        )
        assert work_res.status_code == 200
        assert work_res.json()["routing_algorithm"] == "adaptive_ai"
        print("[PASS] Adaptive AI resource-weighted routing selected and processing requests!")

        print("[4/5] Testing AI Autonomous Auto-Scaler Loop...")
        auto_resp = httpx.post(
            f"{gw_url}/api/ai/auto-mode",
            json={"enabled": True, "target_p95_ms": 100.0},
        ).json()
        assert auto_resp["auto_scaler"]["enabled"] is True
        print("[PASS] AI Autonomous Auto-Scaler loop enabled!")

        print("[5/5] Checking AI state endpoint...")
        ai_state = httpx.get(f"{gw_url}/api/ai/state").json()
        assert "auto_scaler" in ai_state
        assert "servers" in ai_state
        assert "C" in ai_state["servers"]
        assert ai_state["servers"]["C"]["cloud_limits"]["max_ram_gib"] == 8.0
        print("[PASS] /api/ai/state returns complete telemetry and allocation details!")

        print("\n==============================================================")
        print(" ALL 5 AI ORCHESTRATION TESTS PASSED SUCCESSFULLY! ")
        print("==============================================================")
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            try:
                p.communicate(timeout=3)
            except Exception:
                p.kill()


if __name__ == "__main__":
    run_tests()
