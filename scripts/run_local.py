"""Run only the Gateway/Web/Load Generator on port 8000.

Server A/B/C are intentionally NOT created here; they belong to the
Server/Performance task and are expected at ports 8001/8002/8003 by default.
"""
import os
import subprocess
import sys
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

print("Starting Gateway/Web/Load Generator...")
print("Expected backends:")
print(f"  GATEWAY: {env['GATEWAY_URL']}")
print(f"        A: {env['BACKEND_A_URL']}")
print(f"        B: {env['BACKEND_B_URL']}")
print(f"        C: {env['BACKEND_C_URL']}")
print(f"Dashboard: http://127.0.0.1:8000")
print("Press Ctrl+C to stop.\n")

try:
    webbrowser.open("http://127.0.0.1:8000")
except Exception:
    pass

# raise SystemExit(subprocess.call([
#     sys.executable, "-m", "uvicorn", "gateway.app:app",
#     "--host", "0.0.0.0", "--port", "8004"
# ], cwd=ROOT, env=env))
