"""Local integration verification of Nginx/HAProxy URL routing using TEST HTTP proxies.
Real VM proxies must additionally be checked on the user's own machine.
"""
import csv
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
PORT = 18900


def launch(procs, module, port, env):
    environment = os.environ.copy()
    environment.update(env)
    environment["PYTHONPATH"] = str(ROOT)
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", module, "--host", "127.0.0.1",
                          "--port", str(port), "--log-level", "error"], cwd=ROOT,
                         env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    procs.append(p)


def wait_ready(port):
    until = time.monotonic() + 20
    while time.monotonic() < until:
        try:
            res = httpx.get(f"http://127.0.0.1:{port}/health", timeout=1)
            if res.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(.15)
    raise RuntimeError(f"port {port} not ready")


def main():
    procs = []
    try:
        for i, sid in enumerate("ABC", 1):
            launch(procs, "backend_servers.server:app", PORT+i, {"SERVER_ID": sid, "PORT": str(PORT+i)})
        backend_env = {f"BACKEND_{sid}_URL": f"http://127.0.0.1:{PORT+i}" for i, sid in enumerate("ABC", 1)}
        for port in (PORT+4, PORT+5):
            launch(procs, "tests.proxy_stub:app", port, backend_env)
        for port in range(PORT+1, PORT+6):
            wait_ready(port)
        print("PASS separate HTTP targets and A/B/C backend health")
        with tempfile.TemporaryDirectory(prefix="multiarch_") as directory:
            directory = Path(directory)
            scenarios = directory / "scenarios.txt"
            scenarios.write_text("""warmup=0.5
duration=2
repeat=1
cooldown=0
seed=42
[scenario]
id=smoke_nginx
architecture=nginx
workload=light
pattern=steady
rps=8
[scenario]
id=smoke_haproxy
architecture=haproxy
workload=light
pattern=steady
rps=8
[scenario]
id=smoke_ai
architecture=ai
workload=light
pattern=steady
rps=8
""", encoding="utf-8")
            output = directory / "multiarch.csv"
            cmd = [sys.executable, "utils/run_benchmark.py", "-f", str(scenarios),
                   "-o", str(output), "-a", "all", "--nginx-url", f"http://127.0.0.1:{PORT+4}",
                   "--haproxy-url", f"http://127.0.0.1:{PORT+5}",
                   "--gateway-url", "http://127.0.0.1:19999",  # verify NO Basic Gateway dependency
                   "--repeat", "1", "--warmup", ".5", "--cooldown", "0"]
            for sid in "abc":
                cmd += [f"--backend-{sid}-url", backend_env[f"BACKEND_{sid.upper()}_URL"]]
            result = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=90)
            print("RUNNER LOG:", result.stdout[-2800:])
            assert result.returncode == 0, (result.stdout, result.stderr)
            with output.open(encoding="utf-8-sig", newline="") as file:
                reader = csv.DictReader(file)
                rows = list(reader)
                assert len(reader.fieldnames) == 57, reader.fieldnames
            assert {r["architecture"] for r in rows} == {"nginx", "haproxy"}
            assert {r["architecture_variant"] for r in rows} == {"nginx", "haproxy"}
            for arch in ("nginx", "haproxy"):
                matched = [r for r in rows if r["architecture"] == arch]
                assert matched and sum(int(r["total_requests"]) for r in matched) > 0
                assert sum(int(r["success_requests"]) for r in matched) > 0
                assert sum(int(r["failed_requests"]) for r in matched) == 0
                assert all(r["gateway_overhead_ms"] == "" for r in matched)
                for sid in "abc":
                    assert any(float(r[f"server_{sid}_rps"] or 0) > 0 for r in matched), sid
                assert sum(int(r["total_requests"]) for r in matched) == sum(
                    int(r["success_requests"]) + int(r["failed_requests"]) for r in matched)
            print("PASS Nginx/HAProxy paths, independent from Basic, 57 columns, A/B/C load, accounting, AI skipped")
            report = subprocess.run([sys.executable, "analysis/analyze.py", str(output),
                                     "--output-dir", str(directory / "analysis")], cwd=ROOT,
                                    capture_output=True, text=True, timeout=15)
            assert report.returncode == 0, (report.stdout, report.stderr)
            assert (directory / "analysis" / "report.html").is_file()
            assert (directory / "analysis" / "summary.csv").is_file()
            print("PASS analysis reports for Nginx and HAProxy")
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            try:
                p.communicate(timeout=4)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()


if __name__ == "__main__":
    main()
