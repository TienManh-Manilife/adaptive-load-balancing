"""Build grouped, SLA-first recommendation data from benchmark window CSVs.

Rows represent one completed run/algorithm. The recommendation label is chosen
among algorithms measured for the same scenario and repeat. Scenario families
are kept intact between train/test to reduce leakage across related variants.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import math
import re
from collections import defaultdict
from pathlib import Path

VARIANTS = {
    "basic_round_robin": "round_robin",
    "basic_random": "random",
    "basic_least_connections": "least_connections",
    "basic_least_response_time": "least_response_time",
    "basic_weighted_round_robin": "weighted_round_robin",
    "basic_adaptive_rr_lcs": "adaptive_rr_lcs",
    "basic_hybrid_rr_lcs": "hybrid_rr_lcs",
}
OUTPUT_COLUMNS = [
    "scenario_id", "scenario_family", "repeat_index", "seed", "workload",
    "pattern", "phase_mix", "target_rps_mean", "architecture_variant",
    "algorithm", "recommend_algorithm", "is_recommended", "data_split",
    "measurement_windows", "sla_compliance_rate_pct", "error_rate_pct",
    "mean_window_p95_ms", "throughput_rps", "load_achievement_pct",
    "request_imbalance_pct", "total_requests", "data_quality_status",
]


def number(row: dict, name: str):
    try:
        value = float(row.get(name, ""))
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def scenario_family(scenario_id: str) -> str:
    return re.sub(r"_(basic|ai|nginx|haproxy)_", "_", scenario_id, count=1)


def split_for(family: str, holdout_pct: int) -> str:
    digest = hashlib.sha256(family.encode("utf-8")).hexdigest()
    bucket = int(digest[:8], 16) % 100
    return "test" if bucket < holdout_pct else "train"


def aggregate_run(rows: list[dict]) -> dict | None:
    usable = []
    for row in rows:
        requests = number(row, "total_requests")
        p95 = number(row, "p95_latency_ms")
        duration = number(row, "window_sec")
        target = number(row, "target_rps")
        throughput = number(row, "throughput_rps")
        failed = number(row, "failed_requests")
        sla = str(row.get("sla_pass", "")).strip().lower()
        if (requests is None or requests <= 0 or p95 is None or duration is None
                or duration <= 0 or target is None or throughput is None
                or failed is None or sla not in {"true", "false", "1", "0"}):
            continue
        if row.get("phase") == "drain":
            continue
        usable.append((row, requests, p95, duration, target, throughput, failed, sla in {"true", "1"}))
    if not usable:
        return None

    total_requests = sum(item[1] for item in usable)
    total_failed = sum(item[6] for item in usable)
    total_duration = sum(item[3] for item in usable)
    offered = sum(item[4] * item[3] for item in usable)
    served = sum(item[5] * item[3] for item in usable)
    pass_windows = sum(item[7] for item in usable)
    p95_values = [item[2] for item in usable]
    imbalance = [number(item[0], "request_imbalance_pct") for item in usable]
    imbalance_pairs = [(v, item[1]) for v, item in zip(imbalance, usable) if v is not None]
    return {
        "measurement_windows": len(usable),
        "sla_compliance_rate_pct": 100.0 * pass_windows / len(usable),
        "error_rate_pct": 100.0 * total_failed / total_requests,
        "mean_window_p95_ms": sum(p95_values) / len(p95_values),
        "throughput_rps": served / total_duration,
        "load_achievement_pct": 100.0 * served / offered if offered else 0.0,
        "request_imbalance_pct": (
            sum(value * weight for value, weight in imbalance_pairs) / sum(weight for _, weight in imbalance_pairs)
            if imbalance_pairs else None
        ),
        "total_requests": total_requests,
        "phase_mix": ",".join(dict.fromkeys(item[0].get("phase", "") for item in usable)),
        "target_rps_mean": offered / total_duration if total_duration else 0.0,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="57-column benchmark window CSV")
    parser.add_argument("output", type=Path, help="Run-level training CSV to create")
    parser.add_argument("--test-family-pct", type=int, default=20,
                        help="Deterministic holdout percentage of scenario families (default: 20)")
    args = parser.parse_args()
    if not 1 <= args.test_family_pct <= 50:
        raise ValueError("--test-family-pct must be between 1 and 50")

    by_run: dict[tuple, list[dict]] = defaultdict(list)
    with args.input.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        required = {"run_id", "scenario_id", "architecture_variant", "repeat_index", "seed",
                    "workload", "pattern", "phase", "window_sec", "target_rps",
                    "throughput_rps", "total_requests", "failed_requests", "p95_latency_ms", "sla_pass"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Input is missing required columns: {sorted(missing)}")
        for row in reader:
            variant = row.get("architecture_variant", "")
            if variant not in VARIANTS:
                continue
            by_run[(row.get("run_id", ""), variant)].append(row)

    candidates: dict[tuple, list[dict]] = defaultdict(list)
    for (_, variant), rows in by_run.items():
        metrics = aggregate_run(rows)
        if metrics is None:
            continue
        first = rows[0]
        scenario_id = first.get("scenario_id", "")
        family = scenario_family(scenario_id)
        repeat = first.get("repeat_index", "")
        seed = first.get("seed", "")
        group_key = (family, repeat, seed)
        candidate = {
            "scenario_id": scenario_id,
            "scenario_family": family,
            "repeat_index": repeat,
            "seed": seed,
            "workload": first.get("workload", ""),
            "pattern": first.get("pattern", ""),
            "architecture_variant": variant,
            "algorithm": VARIANTS[variant],
            "data_split": split_for(family, args.test_family_pct),
            "data_quality_status": "ok",
            **metrics,
        }
        candidates[group_key].append(candidate)

    output_rows = []
    for group in candidates.values():
        # Lexicographic objective: SLA compliance, error rate, tail latency,
        # load achievement, then imbalance. This prevents high throughput from
        # compensating for an SLA failure.
        best = max(group, key=lambda row: (
            row["sla_compliance_rate_pct"],
            -row["error_rate_pct"],
            -row["mean_window_p95_ms"],
            row["load_achievement_pct"],
            -(row["request_imbalance_pct"] or 0.0),
        ))
        for candidate in group:
            candidate["recommend_algorithm"] = best["algorithm"]
            candidate["is_recommended"] = int(candidate["algorithm"] == best["algorithm"])
            output_rows.append(candidate)

    output_rows.sort(key=lambda row: (row["data_split"], row["scenario_family"],
                                      row["repeat_index"], row["algorithm"]))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8-sig") as target:
        writer = csv.DictWriter(target, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        for row in output_rows:
            writer.writerow({key: row.get(key, "") for key in OUTPUT_COLUMNS})
    print(f"Wrote {len(output_rows)} run-level rows from {len(by_run)} observed runs to {args.output}")
    print("Labels prioritize SLA compliance; split is grouped by scenario family.")


if __name__ == "__main__":
    main()
