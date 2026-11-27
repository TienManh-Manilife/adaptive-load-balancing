"""Run only the Gateway/Web/Load Generator on port 8000.

Server A/B/C are intentionally NOT created here; they belong to the
Server/Performance task and are expected at ports 8001/8002/8003 by default.
"""
import os
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
env = os.environ.copy()
env["PYTHONPATH"] = str(ROOT)
env.setdefault("GATEWAY_URL", "http://127.0.0.1:8000")
env.setdefault("BACKEND_A_URL", "http://127.0.0.1:8001")
env.setdefault("BACKEND_B_URL", "http://127.0.0.1:8002")
env.setdefault("BACKEND_C_URL", "http://127.0.0.1:8003")
env.setdefault("SELF_URL", "http://127.0.0.1:8000")
env.setdefault("NGINX_URL", "http://127.0.0.1:8080")
env.setdefault("HAPROXY_URL", "http://127.0.0.1:8081")

print("Starting Gateway/Web/Load Generator...")
print("Expected backends:")
print(f"  GATEWAY: {env['GATEWAY_URL']}")
print(f"        A: {env['BACKEND_A_URL']}")
print(f"        B: {env['BACKEND_B_URL']}")
print(f"        C: {env['BACKEND_C_URL']}")
print(f"    Nginx: {env['NGINX_URL']}")
print(f"  HAProxy: {env['HAPROXY_URL']}")
print("Dashboard: http://127.0.0.1:8000")
print("Press Ctrl+C to stop.")

def open_when_ready():
    for _ in range(60):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8000/health", timeout=0.5) as response:
                if response.status == 200:
                    webbrowser.open("http://127.0.0.1:8000")
                    return
        except Exception:
            pass
        time.sleep(0.25)


threading.Thread(target=open_when_ready, daemon=True).start()

# The launcher must keep running the actual Gateway process.
raise SystemExit(subprocess.call([
    sys.executable, "-m", "uvicorn", "gateway.app:app",
    "--host", "127.0.0.1", "--port", "8000"
], cwd=ROOT, env=env))
