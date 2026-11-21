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
from statistics import fmean

try:
    from .scoring import METRIC_DEFINITIONS, RECOVERY_PENALTY_MS, rerank
except ImportError:
    from scoring import METRIC_DEFINITIONS, RECOVERY_PENALTY_MS, rerank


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


def scoring_inputs(entries):
    """Impute applicable run/phase metrics for fixed baselines using measured peers only."""
    peers = defaultdict(lambda: defaultdict(list))
    def group_key(row):
        return (row["scenario_family"], row["workload"], row["target_rps"],
                row["n_backend"], row["sla_p95_limit_ms"], row["sla_error_limit_pct"])

    for row in entries:
        if row["architecture_variant"] == "ALB-MTT":
            continue
        for metric in METRIC_DEFINITIONS:
            name = metric["name"]
            if row[name] is not None:
                peers[group_key(row), name][row["architecture_variant"]].append(row[name])

    result = []
    for row in entries:
        adjusted = dict(row)
        fills = {}
        for metric in METRIC_DEFINITIONS:
            name = metric["name"]
            if row["architecture_variant"] == "ALB-MTT" or row[name] is not None:
                continue
            if name == "adaptation_time_ms":
                continue
            if name == "recovery_time_ms" and row["workload"] != "Failure":
                continue
            if name == "throughput_ratio" and not row["target_rps"]:
                continue
            if row["n_sent"] == 0 and name in {
                "avg_latency_ms", "mean_window_p95_ms", "mean_window_p99_ms",
                "error_rate_pct", "sla_compliance_rate_pct", "overall_request_imbalance_pct",
            }:
                continue
            # No identified traffic -> request-share imbalance is undefined.
            if name == "overall_request_imbalance_pct" and row["_routed"] == 0:
                continue
            if name == "recovery_time_ms":
                value, rule = RECOVERY_PENALTY_MS, "unconfirmed_recovery"
            elif (name in {"avg_latency_ms", "mean_window_p95_ms", "mean_window_p99_ms"}
                  and (row["n_sent"] or 0) > 0 and row["n_success"] == 0):
                value, rule = metric["max_ref"], "no_success"
            else:
                samples = peers[group_key(row), name]
                if samples:
                    value = fmean(fmean(values) for values in samples.values())
                    rule = "architecture_balanced_mean"
                else:
                    value = (metric["min_ref"] + metric["max_ref"]) / 2
                    rule = "reference_midpoint"
            adjusted[name] = value
            fills[name] = {"value": value, "rule": rule}
        adjusted["score_imputations"] = fills
        result.append(adjusted)
    return result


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
    entries = []
    for group in groups.values():
        entry = aggregate_windows(group)
        counts = [total(group, f"server_{b}_request_count") for b in "abc"]
        entry["_routed"] = sum(counts) if None not in counts else None
        entries.append(entry)
    # Phase included: ramp phases have different RPS and must not be mixed.
    for e in entries:
        e["scenario_family"] = e["scenario_family"] + ":" + e["phase"]
    ranked = rerank(scoring_inputs(entries))
    originals = {(e["run_id"], e["phase"], e["target_rps"]): e for e in entries}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    header = [name for name in entries[0] if not name.startswith("_")] + [
        "composite_score", "composite_score_all_available", "score_coverage_pct",
        "comparison_score_coverage_pct", "sla_status", "sla_eligible",
        "comparison_group", "rank", "normalized_scores", "recovery_time_with_penalty_ms",
        "recovery_time_imputed", "score_imputations",
    ]
    with output_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        for item in sorted(ranked, key=lambda r: r["architecture_variant"] == "ALB-MTT"):
            line = dict(item)
            fills = item["score_imputations"]
            if item["workload"] == "Failure" and item["architecture_variant"] != "ALB-MTT":
                line["recovery_time_with_penalty_ms"] = item["recovery_time_ms"]
                line["recovery_time_imputed"] = int("recovery_time_ms" in fills)
            original = originals[item["run_id"], item["phase"], item["target_rps"]]
            for name in fills:
                line[name] = original[name]
            line["score_imputations"] = json.dumps(fills)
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
