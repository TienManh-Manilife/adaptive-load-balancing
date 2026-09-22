"""Automated Benchmark Runner for Distributed Cloud Performance Lab.

Pipeline:
    utils/scenarios.txt -> utils/run_benchmark.py -> Gateway/Backends -> results/results_benchmark.csv
"""

import argparse
import csv
import datetime
import os
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx

# Ensure UTF-8 output on Windows terminal
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

# ---------------------------------------------------------------------------
# Project Paths
# ---------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIOS_PATH = PROJECT_ROOT / "utils" / "scenarios.txt"
DEFAULT_OUTPUT_PATH = PROJECT_ROOT / "results" / "results_benchmark.csv"
DEFAULT_DEMO_CSV_PATH = PROJECT_ROOT / "results" / "benchmark_result_demo.csv"
DEFAULT_GATEWAY_URL = os.getenv("GATEWAY_URL", "http://127.0.0.1:8000")

# ---------------------------------------------------------------------------
# Standard CSV Header (57 columns matching benchmark_result_demo.csv)
# ---------------------------------------------------------------------------
CSV_COLUMNS = [
    "benchmark_id",
    "scenario_id",
    "run_id",
    "repeat_index",
    "seed",
    "timestamp_utc",
    "sample_index",
    "window_sec",
    "architecture",
    "architecture_variant",
    "controller_policy",
    "model_name",
    "model_version",
    "workload",
    "pattern",
    "phase",
    "target_rps",
    "actual_rps",
    "throughput_rps",
    "total_requests",
    "success_requests",
    "failed_requests",
    "error_rate_pct",
    "avg_latency_ms",
    "p50_latency_ms",
    "p95_latency_ms",
    "p99_latency_ms",
    "gateway_overhead_ms",
    "server_a_rps",
    "server_a_cpu_pct",
    "server_a_ram_pct",
    "server_a_active_requests",
    "server_a_avg_processing_ms",
    "server_a_request_count",
    "server_a_error_count",
    "server_b_rps",
    "server_b_cpu_pct",
    "server_b_ram_pct",
    "server_b_active_requests",
    "server_b_avg_processing_ms",
    "server_b_request_count",
    "server_b_error_count",
    "server_c_rps",
    "server_c_cpu_pct",
    "server_c_ram_pct",
    "server_c_active_requests",
    "server_c_avg_processing_ms",
    "server_c_request_count",
    "server_c_error_count",
    "system_cpu_avg_pct",
    "system_ram_avg_pct",
    "request_imbalance_pct",
    "sla_p95_limit_ms",
    "sla_error_limit_pct",
    "sla_pass",
    "selected_action",
    "notes",
]

BASIC_ALGORITHMS = [
    "round_robin",
    "random",
    "least_connections",
    "least_response_time",
]


# ---------------------------------------------------------------------------
# Scenario Parsing
# ---------------------------------------------------------------------------
def parse_scenarios(file_path: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Parse utils/scenarios.txt into global defaults and a list of scenario dicts."""
    if not file_path.exists():
        raise FileNotFoundError(f"Scenarios file not found: {file_path}")

    with open(file_path, "r", encoding="utf-8") as f:
        lines = f.readlines()

    global_defaults: Dict[str, Any] = {
        "warmup": 5.0,
        "duration": 30.0,
        "repeat": 3,
        "cooldown": 3.0,
        "seed": 42,
    }
    scenarios: List[Dict[str, Any]] = []
    current: Optional[Dict[str, Any]] = None

    for line_no, raw_line in enumerate(lines, 1):
        line = raw_line.split("#")[0].strip()
        if not line:
            continue

        if line == "[scenario]":
            if current is not None:
                scenarios.append(current)
            current = dict(global_defaults)
            continue

        if "=" in line:
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()

            if current is None:
                # Global defaults section before first [scenario]
                if key in ("warmup", "duration", "cooldown"):
                    try:
                        global_defaults[key] = float(val)
                    except ValueError:
                        global_defaults[key] = val
                elif key in ("repeat", "seed"):
                    try:
                        global_defaults[key] = int(val)
                    except ValueError:
                        global_defaults[key] = val
                else:
                    global_defaults[key] = val
            else:
                # Inside a scenario block
                if key in ("rps", "rps_start", "rps_end", "rps_step", "step_duration",
                           "base_rps", "burst_rps", "base_duration", "burst_duration",
                           "recovery_duration", "duration", "warmup", "cooldown"):
                    try:
                        current[key] = float(val)
                    except ValueError:
                        current[key] = val
                elif key in ("repeat", "seed", "payload_size"):
                    try:
                        current[key] = int(val)
                    except ValueError:
                        current[key] = val
                else:
                    current[key] = val

    if current is not None:
        scenarios.append(current)

    return global_defaults, scenarios


def validate_scenario(scenario: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
    """Validate scenario schema and parameters."""
    if "id" not in scenario:
        return False, "Missing required field: 'id'"
    if "architecture" not in scenario:
        return False, f"Scenario '{scenario.get('id')}': missing 'architecture'"
    if "workload" not in scenario:
        return False, f"Scenario '{scenario.get('id')}': missing 'workload'"
    if "pattern" not in scenario:
        return False, f"Scenario '{scenario.get('id')}': missing 'pattern'"

    workload = scenario.get("workload")
    if workload not in ("light", "medium", "heavy"):
        return False, f"Scenario '{scenario.get('id')}': invalid workload '{workload}' (must be light/medium/heavy)"

    pattern = scenario.get("pattern")
    if pattern == "steady":
        if "rps" not in scenario:
            return False, f"Scenario '{scenario.get('id')}': pattern 'steady' requires 'rps'"
    elif pattern == "ramp":
        required = ("rps_start", "rps_end", "rps_step", "step_duration")
        for req in required:
            if req not in scenario:
                return False, f"Scenario '{scenario.get('id')}': pattern 'ramp' requires '{req}'"
    elif pattern == "burst":
        required = ("base_rps", "burst_rps", "base_duration", "burst_duration", "recovery_duration")
        for req in required:
            if req not in scenario:
                return False, f"Scenario '{scenario.get('id')}': pattern 'burst' requires '{req}'"
    elif pattern == "wave":
        if "rps_values" not in scenario or "step_duration" not in scenario:
            return False, f"Scenario '{scenario.get('id')}': pattern 'wave' requires 'rps_values' and 'step_duration'"
    else:
        return False, f"Scenario '{scenario.get('id')}': unknown pattern '{pattern}'"

    return True, None


# ---------------------------------------------------------------------------
# Health & Environment Pre-flight
# ---------------------------------------------------------------------------
def check_environment(gateway_url: str) -> bool:
    """Verify that the Gateway and all expected Backends are online."""
    print(f"\n[INFO] Checking environment at {gateway_url}...")
    try:
        with httpx.Client(timeout=5.0) as client:
            res = client.get(f"{gateway_url}/health")
            if res.status_code != 200:
                print(f"[ERROR] Gateway health check returned status {res.status_code}: {res.text}")
                return False

            metrics_res = client.get(f"{gateway_url}/metrics-json")
            if metrics_res.status_code != 200:
                print(f"[ERROR] Gateway /metrics-json returned status {metrics_res.status_code}")
                return False

            data = metrics_res.json()
            servers = data.get("servers", {})
            online_count = 0
            for sid, sinfo in servers.items():
                is_online = sinfo.get("online")
                print(f"  Backend {sid} ({sinfo.get('url')}): {'ONLINE' if is_online else 'OFFLINE'}")
                if is_online:
                    online_count += 1

            if online_count == 0:
                print("[ERROR] No backend servers are online. Please start backends using: python scripts/run_backends.py")
                return False

            if online_count < len(servers):
                print(f"[WARNING] Only {online_count}/{len(servers)} backend servers are online.")

            print("[SUCCESS] Gateway and backends are ready for benchmarking.\n")
            return True

    except (httpx.ConnectError, httpx.ConnectTimeout):
        print(f"[ERROR] Could not connect to Gateway at {gateway_url}.")
        print("[HINT] Ensure the gateway is running: python scripts/run_gateway.py")
        return False
    except Exception as exc:
        print(f"[ERROR] Unexpected failure checking environment: {exc}")
        return False


# ---------------------------------------------------------------------------
# Scenario Phase Generation
# ---------------------------------------------------------------------------
def build_phases(scenario: Dict[str, Any], default_duration: float) -> List[Dict[str, Any]]:
    """Build the execution phases for a scenario based on its load pattern."""
    pattern = scenario.get("pattern", "steady")
    workload = scenario.get("workload", "light")
    payload_size = int(scenario.get("payload_size", 100))

    if pattern == "steady":
        target_rps = float(scenario.get("rps", 10))
        duration = float(scenario.get("duration", default_duration))
        return [{
            "phase": "steady",
            "target_rps": target_rps,
            "duration": duration,
            "workload": workload,
            "payload_size": payload_size,
        }]

    if pattern == "ramp":
        rps_start = float(scenario["rps_start"])
        rps_end = float(scenario["rps_end"])
        rps_step = float(scenario["rps_step"])
        step_duration = float(scenario["step_duration"])
        phases = []
        curr = rps_start
        while curr <= rps_end:
            phases.append({
                "phase": f"ramp_step_{int(curr)}",
                "target_rps": curr,
                "duration": step_duration,
                "workload": workload,
                "payload_size": payload_size,
            })
            curr += rps_step
        return phases

    if pattern == "burst":
        base_rps = float(scenario["base_rps"])
        burst_rps = float(scenario["burst_rps"])
        base_dur = float(scenario["base_duration"])
        burst_dur = float(scenario["burst_duration"])
        rec_dur = float(scenario["recovery_duration"])
        return [
            {"phase": "base", "target_rps": base_rps, "duration": base_dur, "workload": workload, "payload_size": payload_size},
            {"phase": "burst", "target_rps": burst_rps, "duration": burst_dur, "workload": workload, "payload_size": payload_size},
            {"phase": "recovery", "target_rps": base_rps, "duration": rec_dur, "workload": workload, "payload_size": payload_size},
        ]

    if pattern == "wave":
        step_duration = float(scenario["step_duration"])
        raw_values = str(scenario["rps_values"]).split(",")
        phases = []
        for v in raw_values:
            v = v.strip()
            if not v:
                continue
            val_rps = float(v)
            phases.append({
                "phase": f"wave_{int(val_rps)}",
                "target_rps": val_rps,
                "duration": step_duration,
                "workload": workload,
                "payload_size": payload_size,
            })
        return phases

    return []


# ---------------------------------------------------------------------------
# Metric Calculation Helper
# ---------------------------------------------------------------------------
def compute_metric_row(
    benchmark_id: str,
    scenario_id: str,
    run_id: str,
    repeat_index: int,
    seed: int,
    sample_index: int,
    window_sec: float,
    architecture: str,
    architecture_variant: str,
    controller_policy: str,
    model_name: str,
    model_version: str,
    workload: str,
    pattern: str,
    phase: str,
    target_rps: float,
    curr_snap: Dict[str, Any],
    prev_snap: Optional[Dict[str, Any]],
    notes: str,
    dt: float,
) -> Dict[str, Any]:
    """Compute all 57 columns matching results_benchmark_demo.csv from real gateway metrics."""
    curr_totals = curr_snap.get("totals", {})
    prev_totals = prev_snap.get("totals", {}) if prev_snap else {}

    # Delta requests in this sample window
    total_reqs = max(0, curr_totals.get("requests", 0) - prev_totals.get("requests", 0))
    succ_reqs = max(0, curr_totals.get("successful", 0) - prev_totals.get("successful", 0))
    fail_reqs = max(0, curr_totals.get("failed", 0) - prev_totals.get("failed", 0))

    effective_dt = max(dt, 0.001)
    actual_rps = round(total_reqs / effective_dt, 2)
    throughput_rps = round(succ_reqs / effective_dt, 2)
    error_rate_pct = round((fail_reqs / total_reqs * 100.0), 4) if total_reqs > 0 else 0.0

    avg_lat = float(curr_snap.get("avg_latency_ms") or 0.0)
    p50_lat = float(curr_snap.get("p50_latency_ms") or 0.0)
    p95_lat = float(curr_snap.get("p95_latency_ms") or 0.0)
    p99_lat = float(curr_snap.get("p99_latency_ms") or 0.0)

    # Server snapshots
    curr_servers = curr_snap.get("servers", {})
    prev_servers = prev_snap.get("servers", {}) if prev_snap else {}

    server_stats = {}
    server_rps_list = []
    cpu_list = []
    ram_list = []
    proc_times = []

    for sid in ("A", "B", "C"):
        cs = curr_servers.get(sid, {})
        ps = prev_servers.get(sid, {})

        c_totals = cs.get("totals", {})
        p_totals = ps.get("totals", {})
        srv_reqs = max(0, c_totals.get("requests", 0) - p_totals.get("requests", 0))
        srv_rps = round(srv_reqs / effective_dt, 2)
        server_rps_list.append(srv_rps)

        cpu = cs.get("cpu_percent")
        ram = cs.get("ram_percent")
        active = cs.get("active_requests", 0)
        proc_ms = cs.get("avg_processing_time_ms")
        req_count = cs.get("backend_request_count", 0)
        err_count = cs.get("backend_error_count", 0)

        if cpu is not None:
            cpu_list.append(float(cpu))
        if ram is not None:
            ram_list.append(float(ram))
        if proc_ms is not None and float(proc_ms) > 0:
            proc_times.append(float(proc_ms))

        server_stats[sid] = {
            "rps": srv_rps,
            "cpu_pct": cpu if cpu is not None else "",
            "ram_pct": ram if ram is not None else "",
            "active": active,
            "proc_ms": proc_ms if proc_ms is not None else "",
            "req_count": req_count,
            "err_count": err_count,
        }

    # Gateway overhead: average total latency minus backend average processing time
    avg_backend_proc = statistics.fmean(proc_times) if proc_times else 0.0
    gateway_overhead = max(0.0, round(avg_lat - avg_backend_proc, 2)) if avg_lat > 0 else 0.0

    system_cpu_avg = round(statistics.fmean(cpu_list), 2) if cpu_list else 0.0
    system_ram_avg = round(statistics.fmean(ram_list), 2) if ram_list else 0.0

    mean_srv_rps = statistics.fmean(server_rps_list) if server_rps_list else 0.0
    if mean_srv_rps > 0 and len(server_rps_list) > 1:
        imbalance = round(((max(server_rps_list) - min(server_rps_list)) / mean_srv_rps) * 100.0, 2)
    else:
        imbalance = 0.0

    sla_p95_limit_ms = 300.0
    sla_error_limit_pct = 1.0
    sla_pass = "true" if (p95_lat <= sla_p95_limit_ms and error_rate_pct <= sla_error_limit_pct) else "false"
    selected_action = "rebalance_weights" if architecture == "ai" else ""

    timestamp_utc = datetime.datetime.now(datetime.timezone.utc).isoformat()

    return {
        "benchmark_id": benchmark_id,
        "scenario_id": scenario_id,
        "run_id": run_id,
        "repeat_index": repeat_index,
        "seed": seed,
        "timestamp_utc": timestamp_utc,
        "sample_index": sample_index,
        "window_sec": window_sec,
        "architecture": architecture,
        "architecture_variant": architecture_variant,
        "controller_policy": controller_policy,
        "model_name": model_name,
        "model_version": model_version,
        "workload": workload,
        "pattern": pattern,
        "phase": phase,
        "target_rps": target_rps,
        "actual_rps": actual_rps,
        "throughput_rps": throughput_rps,
        "total_requests": total_reqs,
        "success_requests": succ_reqs,
        "failed_requests": fail_reqs,
        "error_rate_pct": error_rate_pct,
        "avg_latency_ms": avg_lat,
        "p50_latency_ms": p50_lat,
        "p95_latency_ms": p95_lat,
        "p99_latency_ms": p99_lat,
        "gateway_overhead_ms": gateway_overhead,
        "server_a_rps": server_stats["A"]["rps"],
        "server_a_cpu_pct": server_stats["A"]["cpu_pct"],
        "server_a_ram_pct": server_stats["A"]["ram_pct"],
        "server_a_active_requests": server_stats["A"]["active"],
        "server_a_avg_processing_ms": server_stats["A"]["proc_ms"],
        "server_a_request_count": server_stats["A"]["req_count"],
        "server_a_error_count": server_stats["A"]["err_count"],
        "server_b_rps": server_stats["B"]["rps"],
        "server_b_cpu_pct": server_stats["B"]["cpu_pct"],
        "server_b_ram_pct": server_stats["B"]["ram_pct"],
        "server_b_active_requests": server_stats["B"]["active"],
        "server_b_avg_processing_ms": server_stats["B"]["proc_ms"],
        "server_b_request_count": server_stats["B"]["req_count"],
        "server_b_error_count": server_stats["B"]["err_count"],
        "server_c_rps": server_stats["C"]["rps"],
        "server_c_cpu_pct": server_stats["C"]["cpu_pct"],
        "server_c_ram_pct": server_stats["C"]["ram_pct"],
        "server_c_active_requests": server_stats["C"]["active"],
        "server_c_avg_processing_ms": server_stats["C"]["proc_ms"],
        "server_c_request_count": server_stats["C"]["req_count"],
        "server_c_error_count": server_stats["C"]["err_count"],
        "system_cpu_avg_pct": system_cpu_avg,
        "system_ram_avg_pct": system_ram_avg,
        "request_imbalance_pct": imbalance,
        "sla_p95_limit_ms": sla_p95_limit_ms,
        "sla_error_limit_pct": sla_error_limit_pct,
        "sla_pass": sla_pass,
        "selected_action": selected_action,
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Benchmark Execution Engine
# ---------------------------------------------------------------------------
class BenchmarkRunner:
    def __init__(
        self,
        gateway_url: str = DEFAULT_GATEWAY_URL,
        output_file: Path = DEFAULT_OUTPUT_PATH,
        scenarios_file: Path = DEFAULT_SCENARIOS_PATH,
        algorithms: Optional[List[str]] = None,
        repeat_override: Optional[int] = None,
        duration_override: Optional[float] = None,
        warmup_override: Optional[float] = None,
        cooldown_override: Optional[float] = None,
    ):
        self.gateway_url = gateway_url.rstrip("/")
        self.output_file = output_file
        self.scenarios_file = scenarios_file
        self.algorithms = algorithms or BASIC_ALGORITHMS
        self.repeat_override = repeat_override
        self.duration_override = duration_override
        self.warmup_override = warmup_override
        self.cooldown_override = cooldown_override

        self.benchmark_id = f"bench_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}"
        # Use generous timeout for control operations during high stress
        self.client = httpx.Client(timeout=45.0)

        # Ensure output directory exists
        self.output_file.parent.mkdir(parents=True, exist_ok=True)
        self._init_csv()

    def _init_csv(self):
        """Initialize CSV file with headers if it does not already exist."""
        if not self.output_file.exists() or self.output_file.stat().st_size == 0:
            with open(self.output_file, "w", newline="", encoding="utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
                writer.writeheader()

    def record_row(self, row: Dict[str, Any]):
        """Append a single benchmark result row to the output CSV file and flush."""
        with open(self.output_file, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
            writer.writerow(row)

    def reset_system(self, retries: int = 3):
        """Reset Gateway and Backend metrics and state with retries."""
        for attempt in range(1, retries + 1):
            try:
                res = self.client.post(f"{self.gateway_url}/experiment/reset")
                if res.status_code == 200:
                    return
                print(f"  [WARNING] Reset attempt {attempt} status {res.status_code}: {res.text}")
            except Exception as exc:
                print(f"  [WARNING] Reset attempt {attempt} error: {exc}")
                time.sleep(1.0)

    def stop_load(self):
        """Stop any active load on the Gateway."""
        try:
            self.client.post(f"{self.gateway_url}/experiment/stop")
        except Exception:
            pass

    def set_algorithm(self, algo: str, retries: int = 3) -> bool:
        """Set the routing algorithm on the Gateway with retries."""
        for attempt in range(1, retries + 1):
            try:
                res = self.client.post(f"{self.gateway_url}/algorithm/{algo}")
                if res.status_code == 200:
                    return True
            except Exception as exc:
                if attempt < retries:
                    time.sleep(1.0)
                else:
                    print(f"  [ERROR] Failed to set algorithm '{algo}': {exc}")
        return False

    def get_metrics(self) -> Dict[str, Any]:
        """Fetch current metrics snapshot from the Gateway."""
        res = self.client.get(f"{self.gateway_url}/metrics-json", timeout=10.0)
        res.raise_for_status()
        return res.json()

    def run_single_variant(
        self,
        scenario: Dict[str, Any],
        arch_variant: str,
        algo: Optional[str],
        repeat_idx: int,
        seed: int,
        warmup_sec: float,
        cooldown_sec: float,
        default_duration: float,
    ) -> int:
        """Execute a single scenario run (one variant, one repeat) and record samples."""
        scenario_id = scenario["id"]
        architecture = scenario["architecture"]
        workload = scenario["workload"]
        pattern = scenario["pattern"]
        run_id = f"{scenario_id}_run{repeat_idx:02d}"

        notes = f"Benchmark - {architecture.title()}"
        if algo:
            notes += f" / {algo.replace('_', ' ').title()}"

        print(f"  -> Run: {run_id} (Variant: {arch_variant}, Workload: {workload}, Pattern: {pattern})")

        # 1. Reset metrics and state
        self.reset_system()
        time.sleep(0.5)

        # 2. Configure algorithm if applicable
        if algo:
            if not self.set_algorithm(algo):
                print(f"  [ERROR] Could not set algorithm '{algo}' on gateway. Skipping run.")
                return 0

        # 3. Build phases
        phases = build_phases(scenario, default_duration)
        if not phases:
            print(f"  [ERROR] No phases generated for scenario {scenario_id}. Skipping.")
            return 0

        warmup = self.warmup_override if self.warmup_override is not None else warmup_sec
        sample_idx = 1
        window_sec = 1.0

        for phase_idx, phase_info in enumerate(phases):
            phase_name = phase_info["phase"]
            target_rps = phase_info["target_rps"]
            phase_dur = phase_info["duration"]
            if self.duration_override is not None:
                phase_dur = self.duration_override

            payload_size = phase_info["payload_size"]

            # Start workload on Gateway via /experiment/start
            load_request_duration = phase_dur + (warmup if phase_idx == 0 else 0.0) + 10.0
            try:
                start_res = self.client.post(
                    f"{self.gateway_url}/experiment/start",
                    json={
                        "custom_rps": target_rps,
                        "duration_s": load_request_duration,
                        "payload_size": payload_size,
                        "workload": workload,
                    },
                )
                start_res.raise_for_status()
            except Exception as exc:
                print(f"  [ERROR] Failed to start experiment workload for {phase_name}: {exc}")
                self.stop_load()
                return sample_idx - 1

            # Warmup phase (only before the first phase of this run)
            if phase_idx == 0 and warmup > 0:
                print(f"     [Warmup] Warming up for {warmup}s at {target_rps} RPS...")
                time.sleep(warmup)

            # Baseline snapshot right before measuring this phase
            try:
                prev_snap = self.get_metrics()
            except Exception as exc:
                print(f"  [ERROR] Failed to fetch baseline metrics: {exc}")
                self.stop_load()
                return sample_idx - 1

            prev_time = time.time()
            num_samples = max(1, int(round(phase_dur / window_sec)))

            for _ in range(num_samples):
                time.sleep(window_sec)
                now = time.time()
                dt = now - prev_time

                try:
                    curr_snap = self.get_metrics()
                except Exception as exc:
                    print(f"  [WARNING] Metric poll failed at sample {sample_idx}: {exc}")
                    continue

                row = compute_metric_row(
                    benchmark_id=self.benchmark_id,
                    scenario_id=scenario_id,
                    run_id=run_id,
                    repeat_index=repeat_idx,
                    seed=seed,
                    sample_index=sample_idx,
                    window_sec=window_sec,
                    architecture=architecture,
                    architecture_variant=arch_variant,
                    controller_policy="",
                    model_name="",
                    model_version="",
                    workload=workload,
                    pattern=pattern,
                    phase=phase_name,
                    target_rps=target_rps,
                    curr_snap=curr_snap,
                    prev_snap=prev_snap,
                    notes=notes,
                    dt=dt,
                )
                self.record_row(row)

                print(
                    f"     Sample {sample_idx:02d} [{phase_name}]: "
                    f"RPS={row['actual_rps']:.1f}/{target_rps:.0f} | "
                    f"AvgLat={row['avg_latency_ms']:.1f}ms | "
                    f"P95={row['p95_latency_ms']:.1f}ms | "
                    f"CPU={row['system_cpu_avg_pct']:.1f}% | "
                    f"Imbalance={row['request_imbalance_pct']:.1f}% | "
                    f"SLA={'PASS' if row['sla_pass'] == 'true' else 'FAIL'}"
                )

                prev_snap = curr_snap
                prev_time = now
                sample_idx += 1

        # Stop load after completing all phases of this run
        self.stop_load()

        # Cooldown between runs
        cooldown = self.cooldown_override if self.cooldown_override is not None else cooldown_sec
        if cooldown > 0:
            time.sleep(cooldown)

        return sample_idx - 1

    def run_scenario(
        self,
        scenario: Dict[str, Any],
        global_defaults: Dict[str, Any],
    ) -> int:
        """Execute all variants and repeats for a single validated scenario."""
        scenario_id = scenario["id"]
        architecture = scenario["architecture"]

        # Only basic architecture is currently hosted by the local Gateway
        if architecture != "basic":
            print(f"[SKIP] Architecture '{architecture}' is not hosted by the local Gateway. Skipping scenario '{scenario_id}'.")
            return 0

        repeat = self.repeat_override or int(scenario.get("repeat", global_defaults.get("repeat", 3)))
        warmup = float(scenario.get("warmup", global_defaults.get("warmup", 5.0)))
        cooldown = float(scenario.get("cooldown", global_defaults.get("cooldown", 3.0)))
        default_dur = float(scenario.get("duration", global_defaults.get("duration", 30.0)))
        seed = int(scenario.get("seed", global_defaults.get("seed", 42)))

        total_samples = 0
        print(f"\n=======================================================")
        print(f"[SCENARIO] {scenario_id} ({architecture} - {scenario.get('workload')} - {scenario.get('pattern')})")
        print(f"=======================================================")

        for r_idx in range(1, repeat + 1):
            print(f"--- Repeat {r_idx}/{repeat} (Seed: {seed}) ---")

            # Basic expands into 4 algorithms
            for algo in self.algorithms:
                arch_variant = f"basic_{algo}"
                samples = self.run_single_variant(
                    scenario=scenario,
                    arch_variant=arch_variant,
                    algo=algo,
                    repeat_idx=r_idx,
                    seed=seed,
                    warmup_sec=warmup,
                    cooldown_sec=cooldown,
                    default_duration=default_dur,
                )
                total_samples += samples

        return total_samples

    def close(self):
        """Clean up HTTP client resources."""
        self.client.close()


# ---------------------------------------------------------------------------
# Main CLI Entrypoint
# ---------------------------------------------------------------------------
def main():
    parser = argparse.ArgumentParser(
        description="Automated Benchmark Runner for Distributed Cloud Performance Lab"
    )
    parser.add_argument(
        "--scenarios-file",
        "-f",
        type=Path,
        default=DEFAULT_SCENARIOS_PATH,
        help="Path to scenarios configuration file (default: utils/scenarios.txt)",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Path to output CSV file (default: results/results_benchmark.csv)",
    )
    parser.add_argument(
        "--gateway-url",
        "-g",
        type=str,
        default=DEFAULT_GATEWAY_URL,
        help="Gateway URL (default: http://127.0.0.1:8000)",
    )
    parser.add_argument(
        "--scenario",
        "-s",
        type=str,
        default=None,
        help="Filter: Run only specific scenario ID(s) (comma-separated)",
    )
    parser.add_argument(
        "--architecture",
        "-a",
        type=str,
        default="basic",
        choices=["all", "basic", "ai", "nginx", "haproxy"],
        help="Filter: Target architecture (default: basic)",
    )
    parser.add_argument(
        "--algorithms",
        type=str,
        default=None,
        help="Comma-separated algorithms for Basic (default: all 4)",
    )
    parser.add_argument(
        "--limit",
        "-n",
        type=int,
        default=None,
        help="Limit number of scenarios to execute",
    )
    parser.add_argument(
        "--repeat",
        "-r",
        type=int,
        default=None,
        help="Override repeat count from scenarios.txt",
    )
    parser.add_argument(
        "--duration",
        "-d",
        type=float,
        default=None,
        help="Override duration per phase in seconds",
    )
    parser.add_argument(
        "--warmup",
        "-w",
        type=float,
        default=None,
        help="Override warmup duration in seconds",
    )
    parser.add_argument(
        "--cooldown",
        "-c",
        type=float,
        default=None,
        help="Override cooldown duration in seconds",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and display scenarios without sending traffic",
    )

    args = parser.parse_args()

    # 1. Parse scenarios
    print(f"[INFO] Reading scenarios from: {args.scenarios_file}")
    try:
        global_defaults, scenarios = parse_scenarios(args.scenarios_file)
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}")
        sys.exit(1)
    except Exception as exc:
        print(f"[ERROR] Failed to parse scenarios file: {exc}")
        sys.exit(1)

    print(f"[INFO] Parsed {len(scenarios)} scenarios. Global defaults: {global_defaults}")

    # 2. Filter scenarios
    selected_ids = [s.strip() for s in args.scenario.split(",")] if args.scenario else None
    filtered = []
    for sc in scenarios:
        valid, err = validate_scenario(sc)
        if not valid:
            print(f"[WARNING] Skipping invalid scenario: {err}")
            continue

        if selected_ids and sc["id"] not in selected_ids:
            continue

        if args.architecture != "all" and sc.get("architecture") != args.architecture:
            continue

        filtered.append(sc)

    if args.limit:
        filtered = filtered[: args.limit]

    print(f"[INFO] {len(filtered)} scenario(s) selected for execution.")
    if not filtered:
        print("[WARNING] No matching scenarios to run. Exiting.")
        return

    if args.dry_run:
        print("\n[DRY RUN] Scenarios that would be executed:")
        for i, sc in enumerate(filtered, 1):
            print(f"  {i:02d}. ID: {sc['id']:<30} Arch: {sc['architecture']:<8} Workload: {sc['workload']:<8} Pattern: {sc['pattern']}")
        print("\n[DRY RUN] Dry run completed.")
        return

    # 3. Pre-flight check
    if not check_environment(args.gateway_url):
        sys.exit(1)

    # 4. Prepare runner
    algos = [a.strip() for a in args.algorithms.split(",")] if args.algorithms else BASIC_ALGORITHMS
    runner = BenchmarkRunner(
        gateway_url=args.gateway_url,
        output_file=args.output,
        scenarios_file=args.scenarios_file,
        algorithms=algos,
        repeat_override=args.repeat,
        duration_override=args.duration,
        warmup_override=args.warmup,
        cooldown_override=args.cooldown,
    )

    start_time = time.time()
    total_recorded_samples = 0

    try:
        for idx, sc in enumerate(filtered, 1):
            print(f"\nProgress: Scenario {idx}/{len(filtered)}")
            samples = runner.run_scenario(sc, global_defaults)
            total_recorded_samples += samples
    except KeyboardInterrupt:
        print("\n[WARNING] Benchmark interrupted by user (Ctrl+C). Cleaning up...")
        runner.stop_load()
    finally:
        runner.close()

    elapsed = round(time.time() - start_time, 1)
    print("\n=======================================================")
    print(f"[COMPLETE] Benchmark finished in {elapsed}s.")
    print(f"Recorded samples: {total_recorded_samples}")
    print(f"Output saved to: {args.output}")
    print(f"=======================================================\n")


if __name__ == "__main__":
    main()
