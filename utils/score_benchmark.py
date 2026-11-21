"""Score each benchmark run from measured CSV windows without silent metric fabrication.

Usage: python -m utils.score_benchmark -i results/results_benchmark.csv
Scores are comparable only within identical workload, pattern, phase and target RPS.
CSV keeps normalized values and coverage so N/A metrics remain visible.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
from collections import defaultdict
from pathlib import Path

try:
    from .scoring import rerank
except ImportError:
    from scoring import rerank


def num(value):
    try:
        x = float(value)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def average(rows, name):
    vals = [num(row.get(name)) for row in rows]
    vals = [v for v in vals if v is not None]
    return sum(vals) / len(vals) if vals else None


def total(rows, name):
    vals = [num(row.get(name)) for row in rows]
    # A missing count in any window must invalidate the run-level count.
    if not vals or any(v is None for v in vals):
        return None
    return sum(vals)


def ratio(rows, numerator, denominator):
    a, b = total(rows, numerator), total(rows, denominator)
    return a / b if a is not None and b is not None and b > 0 else None


def aggregate_windows(rows):
    """Build a single comparable result from windows of one run AND phase."""
    row = rows[0]
    duration = total(rows, "window_sec")
    n_success, n_sent = total(rows, "n_success"), total(rows, "n_sent")
    n_failed = total(rows, "n_failed")
    tp = n_success / duration if duration and n_success is not None else None
    target = average(rows, "target_rps")
    sla_flags = [str(r.get("sla_pass", "")).strip().lower() for r in rows]
    valid_flags = [flag == "true" for flag in sla_flags if flag in {"true", "false"}]
    # Recovery/adaptation events are recorded only in the event-completion window.
    at = [num(r.get("adaptation_time_ms")) for r in rows]
    rt = [num(r.get("recovery_time_ms")) for r in rows]
    at = [v for v in at if v is not None]
    rt = [v for v in rt if v is not None]
    return {
        "benchmark_id": row.get("benchmark_id", ""),
        "run_id": row.get("run_id", ""),
        "scenario_id": row.get("scenario_id", ""),
        "architecture_variant": row.get("architecture_variant", ""),
        "scenario_family": row.get("pattern", ""),
        "workload": (
            "Failure" if str(row.get("scenario_id", "")).lower().endswith("_failure")
            else row.get("workload", "")
        ),
        "phase": row.get("phase", ""),
        "target_rps": target,
        "throughput_rps": tp,
        "throughput_ratio": tp / target if tp is not None and target and target > 0 else None,
        "avg_latency_ms": (sum((num(r.get("avg_latency_ms")) or 0) * (num(r.get("n_success")) or 0) for r in rows) / n_success)
            if n_success and all(num(r.get("avg_latency_ms")) is not None or (num(r.get("n_success")) or 0) == 0 for r in rows) else None,
        "mean_window_p95_ms": average(rows, "p95_latency_ms"),
        "mean_window_p99_ms": average(rows, "p99_latency_ms"),
        "error_rate_pct": (100 * n_failed / n_sent) if n_sent and n_failed is not None else None,
        "cpu_pct": average(rows, "system_cpu_avg_pct"),
        "ram_pct": average(rows, "system_ram_avg_pct"),
        "overall_request_imbalance_pct": average(rows, "request_imbalance_pct"),
        "sla_compliance_rate_pct": 100 * sum(valid_flags) / len(valid_flags) if valid_flags else None,
        "sla_pass_rate_pct": (100 * x) if (x := ratio(rows, "n_sla_pass", "n_sla_evaluated")) is not None else None,
        "adaptation_time_ms": sum(at)/len(at) if at else None,
        "recovery_time_ms": sum(rt)/len(rt) if rt else None,
        "sla_p95_limit_ms": average(rows, "sla_p95_limit_ms"),
        "sla_error_limit_pct": average(rows, "sla_error_limit_pct"),
        "n_sent": n_sent,
        "n_success": n_success,
        "n_failed": n_failed,
        "n_planned": total(rows, "n_planned"),
        "n_unresolved": total(rows, "n_unresolved"),
        "n_skipped": total(rows, "n_skipped"),
        "n_backend": average(rows, "n_backend"),
    }


def score_csv(input_path: Path, output_path: Path):
    with input_path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError("Benchmark CSV contains no measurement windows")
    groups = defaultdict(list)
    for row in rows:
        key = tuple(row.get(k, "") for k in
                    ("run_id", "architecture_variant", "workload", "pattern", "phase", "target_rps"))
        groups[key].append(row)
    entries = [aggregate_windows(group) for group in groups.values()]
    # Phase included: ramp phases have different RPS and must not be mixed.
    for e in entries:
        e["scenario_family"] = e["scenario_family"] + ":" + e["phase"]
    ranked = rerank(entries)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    header = list(entries[0]) + [
        "composite_score", "composite_score_all_available", "score_coverage_pct",
        "comparison_score_coverage_pct", "sla_status", "sla_eligible",
        "comparison_group", "rank", "normalized_scores",
    ]
    with output_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        for item in ranked:
            line = dict(item)
            line["normalized_scores"] = json.dumps(line.get("normalized_scores", {}), ensure_ascii=False)
            writer.writerow(line)
    return len(ranked)


def main():
    parser = argparse.ArgumentParser(description="Score the measured benchmark CSV")
    parser.add_argument("-i", "--input", type=Path, default=Path("results/results_benchmark.csv"))
    parser.add_argument("-o", "--output", type=Path, default=Path("results/evaluation/scores.csv"))
    args = parser.parse_args()
    n = score_csv(args.input, args.output)
    print(f"Scored {n} run/phase groups: {args.output}")


if __name__ == "__main__":
    main()
