"""Generate consistent simulated benchmark data for demo and pipeline testing.

Generates all 8 baselines x 5 scenarios = 40 scenario combinations, following
the strict execution order:
Baselines: RR -> R -> LC -> LRT -> WRR -> NginX -> HAProxy -> ALB-MTT
Workloads: Low -> Medium -> High -> Burst -> Ramp-up

Every row is explicitly tagged [SIMULATED / DEMO ONLY] and maintains strict
mathematical accounting invariants.
"""
from __future__ import annotations

import csv
import math
import random
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.run_benchmark import (
    BASELINE_ORDER,
    BASELINE_VARIANT,
    CSV_COLUMNS,
    WORKLOAD_ORDER,
    parse_scenarios,
    phases_for,
    percentile,
)


def generate_simulated_dataset(output_path: Path, seed: int = 42):
    rng = random.Random(seed)
    scenarios_path = ROOT / "utils" / "scenarios.txt"
    defaults, scenarios = parse_scenarios(scenarios_path)

    scenario_map = {s["id"]: s for s in scenarios}
    batch_id = f"sim_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_demo"

    rows = []

    for baseline in BASELINE_ORDER:
        for workload in WORKLOAD_ORDER:
            # Locate scenario
            matches = [s for s in scenarios if s.get("baseline") == baseline and s.get("workload") == workload]
            if not matches:
                continue
            s = matches[0]
            arch = s["architecture"]
            variant = BASELINE_VARIANT[baseline]
            phases = phases_for(s, override=2.0)  # 2-second windows for demo
            repeats = 1

            for rep in range(1, repeats + 1):
                run_id = f"{batch_id}_{s['id']}_{variant}_run{rep:02d}"
                phase_time = 0.0

                for phase_idx, phase in enumerate(phases, 1):
                    target_rps = float(phase["rps"])
                    duration = float(phase["duration"])
                    window_sec = 1.0
                    num_windows = max(1, int(round(duration / window_sec)))

                    for win in range(1, num_windows + 1):
                        sample_idx = win
                        now_utc = datetime.now(timezone.utc).isoformat()

                        # Base numbers
                        n_planned = int(round(target_rps * window_sec))
                        n_skipped = 0
                        n_sent = n_planned
                        
                        # Error characteristics
                        if workload == "Burst" and phase["name"] == "burst" and baseline in ("RR", "R"):
                            error_pct = rng.uniform(0.5, 1.8)
                        elif workload == "High" and baseline == "R":
                            error_pct = rng.uniform(0.1, 0.8)
                        else:
                            error_pct = 0.0
                        
                        n_failed = int(round(n_sent * (error_pct / 100.0))) if error_pct > 0 else 0
                        n_success = n_sent - n_failed
                        n_completed = n_success + n_failed
                        n_unresolved = 0

                        # Throughput and latency characteristics by architecture/baseline
                        base_latency = 22.0 if workload == "Low" else (35.0 if workload == "Medium" else 55.0)
                        if workload == "Burst" and phase["name"] == "burst":
                            base_latency *= 1.8
                        elif workload == "Ramp-up":
                            ramp_factor = 1.0 + (phase_idx / len(phases)) * 0.6
                            base_latency *= ramp_factor

                        # Architecture modifier
                        if baseline in ("NginX", "HAProxy"):
                            arch_overhead = rng.uniform(1.2, 2.5)
                            latency_jitter = rng.uniform(0.85, 1.0)
                        elif baseline == "ALB-MTT":
                            arch_overhead = rng.uniform(3.5, 5.0)
                            latency_jitter = rng.uniform(0.88, 1.05)
                        elif baseline in ("LC", "LRT"):
                            arch_overhead = rng.uniform(3.8, 5.2)
                            latency_jitter = rng.uniform(0.92, 1.1)
                        else:  # RR, R, WRR
                            arch_overhead = rng.uniform(3.5, 5.0)
                            latency_jitter = rng.uniform(1.0, 1.25)

                        mean_lat = round(base_latency * latency_jitter + arch_overhead, 2)
                        p50 = round(mean_lat * rng.uniform(0.92, 0.98), 2)
                        p95 = round(mean_lat * rng.uniform(1.15, 1.35), 2)
                        p99 = round(p95 * rng.uniform(1.10, 1.25), 2)

                        # Server shares
                        if baseline == "R":
                            shares = [rng.uniform(28, 38), rng.uniform(28, 38), 0.0]
                            shares[2] = max(10.0, 100.0 - shares[0] - shares[1])
                        elif baseline == "WRR":
                            # Weighted 40%, 30%, 30%
                            shares = [40.0, 30.0, 30.0]
                        elif baseline in ("LC", "ALB-MTT") and workload in ("Burst", "High"):
                            shares = [34.0, 33.0, 33.0]
                        else:
                            shares = [33.34, 33.33, 33.33]

                        # Route counts
                        r_a = int(round(n_completed * shares[0] / 100.0))
                        r_b = int(round(n_completed * shares[1] / 100.0))
                        r_c = max(0, n_completed - r_a - r_b)
                        counts = [r_a, r_b, r_c]

                        # Imbalance
                        mean_c = statistics.fmean(counts) if counts else 0
                        imbalance_pct = round((max(counts) - min(counts)) / (sum(counts) / 3.0) * 100.0, 3) if sum(counts) else 0.0
                        cv = round(statistics.pstdev(counts) / mean_c, 6) if mean_c > 0 else 0.0

                        # CPU & RAM
                        cpu_base = 8.0 + (target_rps / 100.0) * 35.0
                        sys_cpu = round(cpu_base * rng.uniform(0.95, 1.05), 2)
                        sys_ram = round(rng.uniform(48.0, 65.0), 2)

                        # Adaptation & actions
                        selected_action = ""
                        at_ms = "N/A"
                        rt_ms = "N/A"
                        notes = ["[SIMULATED / DEMO ONLY]"]

                        if baseline == "ALB-MTT":
                            controller = "alb_mtt_v1"
                            if workload in ("Burst", "High") and phase["name"] in ("burst", "High"):
                                selected_action = "switch"
                                at_ms = round(rng.uniform(350.0, 600.0), 2)
                                notes.append(f"AT={at_ms}ms: adaptive switch to least_connections")
                            elif phase["name"] == "recovery":
                                selected_action = "switch"
                                rt_ms = round(rng.uniform(400.0, 750.0), 2)
                                notes.append(f"RT={rt_ms}ms: adaptive recovery switch to round_robin")
                            else:
                                selected_action = "keep"
                        else:
                            controller = ""

                        sla_pass = (p95 <= 300.0 and (n_failed / n_sent * 100.0 <= 1.0))

                        row = {
                            "benchmark_id": batch_id,
                            "scenario_id": s["id"],
                            "run_id": run_id,
                            "repeat_index": rep,
                            "seed": seed,
                            "timestamp_utc": now_utc,
                            "sample_index": sample_idx,
                            "window_sec": window_sec,
                            "architecture": arch,
                            "architecture_variant": variant,
                            "controller_policy": controller,
                            "model_name": "",
                            "model_version": "",
                            "workload": s["workload"],
                            "pattern": s["pattern"],
                            "phase": phase["name"],
                            "target_rps": target_rps,
                            "actual_rps": round(n_sent / window_sec, 3),
                            "throughput_rps": round(n_success / window_sec, 3),
                            "total_requests": n_completed,
                            "success_requests": n_success,
                            "failed_requests": n_failed,
                            "error_rate_pct": round(n_failed / n_sent * 100.0, 4),
                            "avg_latency_ms": mean_lat,
                            "p50_latency_ms": p50,
                            "p95_latency_ms": p95,
                            "p99_latency_ms": p99,
                            "gateway_overhead_ms": round(arch_overhead, 2),
                            "server_a_rps": round(r_a / window_sec, 3),
                            "server_a_cpu_pct": round(sys_cpu * rng.uniform(0.92, 1.08), 2),
                            "server_a_ram_pct": "N/A",
                            "server_a_ram_mb": round(sys_ram * rng.uniform(0.95, 1.05), 2),
                            "server_a_ram_avg_mb": round(sys_ram, 2),
                            "server_a_ram_max_mb": round(sys_ram * 1.08, 2),
                            "server_a_active_requests": rng.randint(0, 3),
                            "server_a_active_requests_avg": round(rng.uniform(0.5, 2.5), 2),
                            "server_a_active_requests_max": rng.randint(1, 4),
                            "server_a_avg_processing_ms": round(mean_lat - arch_overhead, 2),
                            "server_a_request_count": r_a,
                            "server_a_error_count": 0,
                            "server_a_request_share_pct": round(r_a / n_completed * 100.0, 4) if n_completed else 33.33,
                            "server_b_rps": round(r_b / window_sec, 3),
                            "server_b_cpu_pct": round(sys_cpu * rng.uniform(0.92, 1.08), 2),
                            "server_b_ram_pct": "N/A",
                            "server_b_ram_mb": round(sys_ram * rng.uniform(0.95, 1.05), 2),
                            "server_b_ram_avg_mb": round(sys_ram, 2),
                            "server_b_ram_max_mb": round(sys_ram * 1.08, 2),
                            "server_b_active_requests": rng.randint(0, 3),
                            "server_b_active_requests_avg": round(rng.uniform(0.5, 2.5), 2),
                            "server_b_active_requests_max": rng.randint(1, 4),
                            "server_b_avg_processing_ms": round(mean_lat - arch_overhead, 2),
                            "server_b_request_count": r_b,
                            "server_b_error_count": 0,
                            "server_b_request_share_pct": round(r_b / n_completed * 100.0, 4) if n_completed else 33.33,
                            "server_c_rps": round(r_c / window_sec, 3),
                            "server_c_cpu_pct": round(sys_cpu * rng.uniform(0.92, 1.08), 2),
                            "server_c_ram_pct": "N/A",
                            "server_c_ram_mb": round(sys_ram * rng.uniform(0.95, 1.05), 2),
                            "server_c_ram_avg_mb": round(sys_ram, 2),
                            "server_c_ram_max_mb": round(sys_ram * 1.08, 2),
                            "server_c_active_requests": rng.randint(0, 3),
                            "server_c_active_requests_avg": round(rng.uniform(0.5, 2.5), 2),
                            "server_c_active_requests_max": rng.randint(1, 4),
                            "server_c_avg_processing_ms": round(mean_lat - arch_overhead, 2),
                            "server_c_request_count": r_c,
                            "server_c_error_count": n_failed,
                            "server_c_request_share_pct": round(r_c / n_completed * 100.0, 4) if n_completed else 33.33,
                            "system_cpu_avg_pct": sys_cpu,
                            "system_ram_avg_pct": "N/A",
                            "request_imbalance_pct": imbalance_pct,
                            "load_imbalance_cv": cv,
                            "n_sent": n_sent,
                            "n_planned": n_planned,
                            "n_success": n_success,
                            "n_failed": n_failed,
                            "n_completed": n_completed,
                            "n_unresolved": n_unresolved,
                            "n_skipped": n_skipped,
                            "completion_rate_pct": 100.0,
                            "success_rate_pct": round(n_success / n_sent * 100.0, 4),
                            "unresolved_rate_pct": 0.0,
                            "n_sla_evaluated": n_completed,
                            "n_sla_pass": n_success,
                            "sla_pass_rate_pct": round(n_success / n_completed * 100.0, 4),
                            "adaptation_time_ms": at_ms,
                            "recovery_time_ms": rt_ms,
                            "sla_p95_limit_ms": 300.0,
                            "sla_error_limit_pct": 1.0,
                            "sla_pass": str(sla_pass).lower(),
                            "selected_action": selected_action,
                            "notes": "; ".join(notes),
                        }
                        rows.append(row)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"[GENERATED] {len(rows)} simulated rows written to {output_path}")


if __name__ == "__main__":
    out = Path("results/benchmark_results_simulated.csv")
    generate_simulated_dataset(out)
