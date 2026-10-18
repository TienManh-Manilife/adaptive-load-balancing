"""One-click runner for Distributed Cloud Performance Lab & AI Adaptive Orchestrator.

Starts:
- Backend A: port 8001 (Cloud Max: 2 GiB RAM, 1 Core CPU, 10 GiB Disk)
- Backend B: port 8002 (Cloud Max: 4 GiB RAM, 2 Cores CPU, 20 GiB Disk)
- Backend C: port 8003 (Cloud Max: 8 GiB RAM, 4 Cores CPU, 40 GiB Disk)
- Gateway & Web Dashboard: port 8000
"""
import os
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
procs = []

CLOUD_CONFIGS = [
    ("A", 8001, "2.0", "1.0", "10.0"),
    ("B", 8002, "4.0", "2.0", "20.0"),
    ("C", 8003, "8.0", "4.0", "40.0"),
]


def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def start_backend(server_id: str, port: int, max_ram: str, max_cpu: str, max_storage: str):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["SERVER_ID"] = server_id
    env["PORT"] = str(port)
    env["MAX_RAM_GIB"] = max_ram
    env["MAX_CPU_CORES"] = max_cpu
    env["MAX_STORAGE_GIB"] = max_storage
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend_servers.server:app",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
    )


def start_gateway(port: int = 8000):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["BACKEND_A_URL"] = "http://127.0.0.1:8001"
    env["BACKEND_B_URL"] = "http://127.0.0.1:8002"
    env["BACKEND_C_URL"] = "http://127.0.0.1:8003"
    env["SELF_URL"] = f"http://127.0.0.1:{port}"
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "gateway.app:app",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
    )


def main():
    local_ip = get_local_ip()
    print("======================================================================")
    print("  DISTRIBUTED CLOUD PERFORMANCE LAB — AI ADAPTIVE ORCHESTRATOR ")
    print("======================================================================")
    print("Starting 3 Heterogeneous Backend Cloud Servers:")
    for sid, port, ram, cpu, storage in CLOUD_CONFIGS:
        p = start_backend(sid, port, ram, cpu, storage)
        procs.append(p)
        print(f"  [+] Server {sid} (port {port}): Max {ram} GiB RAM · {cpu} Core CPU · {storage} GiB Storage")

    print("\nStarting Gateway & AI Orchestrator on port 8000...")
    gw = start_gateway(8000)
    procs.append(gw)

    time.sleep(1.5)
    print("\n----------------------------------------------------------------------")
    print("  SYSTEM IS READY & LISTENING! ")
    print("----------------------------------------------------------------------")
    print(f"  Local Dashboard:    http://127.0.0.1:8000")
    print(f"  Remote LAN Access:  http://{local_ip}:8000")
    print("  Remote Internet Access Options:")
    print(f"    1. Ngrok:        ngrok http 8000")
    print(f"    2. Cloudflare:   cloudflared tunnel --url http://localhost:8000")
    print(f"    3. Kubernetes:   kubectl port-forward svc/gateway 8000:8000 -n adaptive-orchestrator")
    print("----------------------------------------------------------------------")
    print("Press Ctrl+C to stop all servers.\n")

    try:
        webbrowser.open("http://127.0.0.1:8000")
    except Exception:
        pass

    try:
        while True:
            for p in procs:
                if p.poll() is not None:
                    raise RuntimeError("A server process terminated unexpectedly.")
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nShutting down lab servers gracefully...")
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=3)
            except Exception:
                p.kill()
        print("All servers stopped.")


if __name__ == "__main__":
    main()
