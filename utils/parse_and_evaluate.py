#!/usr/bin/env python3
"""
parse_and_evaluate_v2.py
========================
Benchmark Results Parser & Visual Evaluation Generator - V2
Project: AI-Driven Self-Adaptive Cloud Resource Orchestration for Distributed Web Services (G17)

V2 goals
--------
1. Preserve the experiment hierarchy:
      raw window -> run -> scenario/repeat aggregation -> architecture comparison.
2. Never mix unrelated scenarios into one statistic.
3. Analyze Steady / Ramp / Burst / Wave / Stress separately.
4. Preserve missing values as None (JSON: null, CSV/HTML/Markdown: "None").
5. Keep AI visible even when it is not deployed; AI metrics remain None.
6. Avoid pretending that the mean of per-window P95/P99 values is a true
   run-wide percentile. These metrics are explicitly named mean_window_p95_ms,
   mean_window_p99_ms, etc.
7. Produce a modern HTML dashboard plus Markdown, CSV and JSON outputs.

Input
-----
The script accepts the current benchmark CSV schema, including the expanded metric columns, and also older 57-column CSVs.
It also works on an incomplete/partially resumed benchmark CSV.

Outputs
-------
- benchmark_evaluation_report.html
- benchmark_evaluation_report.md
- benchmark_evaluation.json
- benchmark_run_summary.csv
- benchmark_scenario_summary.csv
- benchmark_phase_summary.csv
- benchmark_architecture_summary.csv
- benchmark_summary.csv              (compatibility alias of scenario summary)
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import math
import re
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path


EXPECTED_VARIANTS = [
    "basic_round_robin",
    "basic_random",
    "basic_least_connections",
    "basic_least_response_time",
    "basic_weighted_round_robin",
    "basic_adaptive_rr_lcs",
    "basic_hybrid_rr_lcs",
    "nginx",
    "haproxy",
    "ai",
]

VARIANT_LABELS = {
    "basic_round_robin": "Basic - Round Robin",
    "basic_random": "Basic - Random",
    "basic_least_connections": "Basic - Least Connections",
    "basic_least_response_time": "Basic - Least Response Time",
    "basic_weighted_round_robin": "Basic - Weighted Round Robin",
    "basic_adaptive_rr_lcs": "Basic - Adaptive RR/LCS",
    "basic_hybrid_rr_lcs": "Basic - Hybrid RR/LCS 50/50",
    "nginx": "Nginx",
    "haproxy": "HAProxy",
    "ai": "AI (Not deployed)",
}

ARCHITECTURE_BY_VARIANT = {
    "basic_round_robin": "basic",
    "basic_random": "basic",
    "basic_least_connections": "basic",
    "basic_least_response_time": "basic",
    "basic_weighted_round_robin": "basic",
    "basic_adaptive_rr_lcs": "basic",
    "basic_hybrid_rr_lcs": "basic",
    "nginx": "nginx",
    "haproxy": "haproxy",
    "ai": "ai",
}

REQUIRED_COLUMNS = {
    "benchmark_id", "scenario_id", "run_id", "repeat_index",
    "architecture", "architecture_variant", "workload", "pattern", "phase",
    "target_rps", "actual_rps", "throughput_rps",
    "total_requests", "success_requests", "failed_requests",
    "avg_latency_ms", "p50_latency_ms", "p95_latency_ms", "p99_latency_ms",
    "server_a_rps", "server_b_rps", "server_c_rps",
    "system_cpu_avg_pct", "system_ram_avg_pct",
    "request_imbalance_pct", "sla_p95_limit_ms",
    "sla_error_limit_pct", "sla_pass", "notes",
}

SKIPPED_RE = re.compile(r"generator_skipped_(?:slots|total_for_run)=(\d+)")

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def opt_float(value):
    """Return finite float or None. Missing/invalid data is never silently 0."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def opt_int(value):
    """Return int or None."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def bool_value(value):
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"true", "1", "pass", "yes"}:
        return True
    if text in {"false", "0", "fail", "no"}:
        return False
    return None


def mean_or_none(values):
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return statistics.fmean(vals) if vals else None


def stdev_or_none(values):
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    if not vals:
        return None
    if len(vals) == 1:
        return 0.0
    return statistics.stdev(vals)


def min_or_none(values):
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return min(vals) if vals else None


def max_or_none(values):
    vals = [float(v) for v in values if v is not None and math.isfinite(float(v))]
    return max(vals) if vals else None


def weighted_mean(pairs):
    """pairs: iterable[(value, weight)]."""
    numerator = 0.0
    denominator = 0.0
    for value, weight in pairs:
        if value is None or weight is None:
            continue
        if not (math.isfinite(float(value)) and math.isfinite(float(weight))):
            continue
        if float(weight) <= 0:
            continue
        numerator += float(value) * float(weight)
        denominator += float(weight)
    return numerator / denominator if denominator > 0 else None


def round_or_none(value, digits=3):
    return None if value is None else round(float(value), digits)


def fmt(value, digits=2, suffix=""):
    if value is None:
        return "None"
    return f"{float(value):.{digits}f}{suffix}"


def csv_safe_row(row):
    """CSV should visibly say None instead of silently writing an empty cell."""
    return {k: ("None" if v is None else v) for k, v in row.items()}


def scenario_family(scenario_id, architecture):
    """Normalize architecture-specific scenario IDs for fair comparisons.

    Examples:
      steady_basic_light_10   -> steady_light_10
      steady_nginx_light_10   -> steady_light_10
      ramp_haproxy_medium     -> ramp_medium
    """
    sid = (scenario_id or "").strip()
    arch = (architecture or "").strip()
    if not sid:
        return ""
    tokens = sid.split("_")
    if arch and arch in tokens:
        removed = False
        out = []
        for token in tokens:
            if token == arch and not removed:
                removed = True
                continue
            out.append(token)
        return "_".join(out)
    for candidate in ("basic", "nginx", "haproxy", "ai"):
        if candidate in tokens:
            removed = False
            out = []
            for token in tokens:
                if token == candidate and not removed:
                    removed = True
                    continue
                out.append(token)
            return "_".join(out)
    return sid


def expected_variant_order(variant):
    try:
        return EXPECTED_VARIANTS.index(variant)
    except ValueError:
        return len(EXPECTED_VARIANTS)


def find_default_input_file(project_root: Path) -> Path:
    candidates = [
        project_root / "results" / "benchmark_all_no_ai.csv",
        project_root / "results" / "results_benchmark.csv",
        project_root / "results_benchmark.csv",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    results = project_root / "results"
    if results.is_dir():
        files = sorted(results.glob("*.csv"), key=lambda p: p.stat().st_mtime, reverse=True)
        if files:
            return files[0]
    return project_root / "results" / "benchmark_all_no_ai.csv"


def parse_scenario_specs(path: Path | None):
    """Parse enough of scenarios.txt to know the expected experiment matrix.

    The benchmark scenario file is intentionally simple key=value syntax.  V2 uses
    it not only for repeat counts but also to identify scenario families that have
    not appeared in a partial CSV yet.
    """
    if path is None or not path.is_file():
        return [], {}

    defaults = {"repeat": 3}
    current = None
    scenarios = []

    int_keys = {"repeat", "seed", "payload_size"}
    float_keys = {
        "warmup", "duration", "cooldown", "rps", "rps_start", "rps_end",
        "rps_step", "step_duration", "base_rps", "burst_rps",
        "base_duration", "burst_duration", "recovery_duration",
        "sla_p95_limit_ms", "sla_error_limit_pct",
    }

    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line == "[scenario]":
            if current is not None:
                scenarios.append(current)
            current = dict(defaults)
            continue
        if "=" not in line:
            continue

        key, value = [x.strip() for x in line.split("=", 1)]
        parsed = value
        try:
            if key in int_keys:
                parsed = int(value)
            elif key in float_keys:
                parsed = float(value)
        except ValueError:
            parsed = value

        if current is None:
            defaults[key] = parsed
        else:
            current[key] = parsed

    if current is not None:
        scenarios.append(current)

    repeat_map = {
        s.get("id"): int(s.get("repeat", defaults.get("repeat", 3)))
        for s in scenarios if s.get("id")
    }
    return scenarios, repeat_map


# ---------------------------------------------------------------------------
# Evaluator
# ---------------------------------------------------------------------------

class BenchmarkEvaluatorV2:
    def __init__(self, input_path: Path, output_dir: Path, title: str,
                 scenario_file: Path | None = None):
        self.input_path = Path(input_path)
        self.output_dir = Path(output_dir)
        self.title = title
        self.scenario_file = scenario_file

        self.headers = []
        self.raw_rows = []
        self.validation_warnings = []

        self.run_summaries = []
        self.phase_summaries = []
        self.scenario_summaries = []
        self.architecture_summaries = []
        self.pattern_analysis = {
            "ramp_saturation": [],
            "burst_recovery": [],
        }

        self.scenario_specs, self.expected_repeat_map = parse_scenario_specs(scenario_file)

        self.metadata = {
            "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "input_file": str(self.input_path.resolve()),
            "source_rows": 0,
            "run_count": 0,
            "scenario_family_count": 0,
            "dataset_partial": False,
            "ai_deployed": False,
            "validation_warnings": self.validation_warnings,
            "important_metric_note":
                "P50/P95/P99 in the input CSV are per-window percentiles. "
                "V2 reports mean_window_pXX_ms and max_window_pXX_ms; "
                "it does not mislabel these values as a true global percentile.",
        }

    # --------------------------- loading & validation -----------------------

    def load_data(self):
        if not self.input_path.is_file():
            alt = self.input_path.with_suffix(".csv")
            if alt.is_file():
                self.input_path = alt
            else:
                raise FileNotFoundError(f"Không tìm thấy file benchmark: {self.input_path}")

        with self.input_path.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            self.headers = reader.fieldnames or []
            if not self.headers:
                raise ValueError("CSV rỗng hoặc không có header.")

            missing = sorted(REQUIRED_COLUMNS - set(self.headers))
            if missing:
                raise ValueError(
                    "CSV thiếu các cột bắt buộc của benchmark V2: " + ", ".join(missing)
                )

            for line_no, row in enumerate(reader, start=2):
                if not any((v or "").strip() for v in row.values() if isinstance(v, str)):
                    continue
                row["_line_no"] = line_no
                self.raw_rows.append(row)

        if not self.raw_rows:
            raise ValueError("CSV không có dữ liệu benchmark hợp lệ.")

        self.metadata["source_rows"] = len(self.raw_rows)
        self.metadata["ai_deployed"] = any(
            r.get("architecture") == "ai" or r.get("architecture_variant") == "ai"
            for r in self.raw_rows
        )
        self._validate_raw_rows()

    def _validate_raw_rows(self):
        seen = set()
        duplicate_windows = 0
        invalid_accounting = 0
        invalid_duration = 0
        missing_identity = 0

        for row in self.raw_rows:
            key = (row.get("run_id"), row.get("sample_index"))
            if key in seen:
                duplicate_windows += 1
            else:
                seen.add(key)

            total = opt_int(row.get("total_requests"))
            success = opt_int(row.get("success_requests"))
            failed = opt_int(row.get("failed_requests"))
            if None not in (total, success, failed) and total != success + failed:
                invalid_accounting += 1

            duration = opt_float(row.get("window_sec"))
            if duration is None or duration <= 0:
                invalid_duration += 1

            if not row.get("run_id") or not row.get("scenario_id"):
                missing_identity += 1

        if duplicate_windows:
            self.validation_warnings.append(
                f"{duplicate_windows} duplicate (run_id, sample_index) window(s)."
            )
        if invalid_accounting:
            self.validation_warnings.append(
                f"{invalid_accounting} window(s) violate total=success+failed."
            )
        if invalid_duration:
            self.validation_warnings.append(
                f"{invalid_duration} window(s) have invalid/non-positive duration."
            )
        if missing_identity:
            self.validation_warnings.append(
                f"{missing_identity} row(s) miss run_id or scenario_id."
            )

    # --------------------------- generic row aggregation --------------------

    def _summarize_windows(self, rows, include_drain=False):
        selected = list(rows)
        if not include_drain:
            selected = [r for r in selected if r.get("phase") != "drain"]

        duration = sum(opt_float(r.get("window_sec")) or 0.0 for r in selected)
        total_requests = sum(opt_int(r.get("total_requests")) or 0 for r in selected)
        success_requests = sum(opt_int(r.get("success_requests")) or 0 for r in selected)
        failed_requests = sum(opt_int(r.get("failed_requests")) or 0 for r in selected)

        sent_est = sum(
            (opt_float(r.get("actual_rps")) or 0.0) *
            (opt_float(r.get("window_sec")) or 0.0)
            for r in selected
        )
        target_est = sum(
            (opt_float(r.get("target_rps")) or 0.0) *
            (opt_float(r.get("window_sec")) or 0.0)
            for r in selected
        )

        avg_latency = weighted_mean(
            (
                opt_float(r.get("avg_latency_ms")),
                opt_int(r.get("total_requests"))
            )
            for r in selected
            if opt_float(r.get("avg_latency_ms")) is not None
        )

        p50_values = [opt_float(r.get("p50_latency_ms")) for r in selected]
        p95_values = [opt_float(r.get("p95_latency_ms")) for r in selected]
        p99_values = [opt_float(r.get("p99_latency_ms")) for r in selected]

        server_counts = {}
        for sid in ("a", "b", "c"):
            server_counts[sid] = sum(
                (opt_float(r.get(f"server_{sid}_rps")) or 0.0) *
                (opt_float(r.get("window_sec")) or 0.0)
                for r in selected
            )
        server_total = sum(server_counts.values())
        shares = {
            sid: (server_counts[sid] / server_total * 100.0 if server_total > 0 else None)
            for sid in ("a", "b", "c")
        }
        overall_imbalance = None
        if server_total > 0:
            values = list(server_counts.values())
            average = server_total / 3.0
            overall_imbalance = (max(values) - min(values)) / average * 100.0

        cpu = weighted_mean(
            (opt_float(r.get("system_cpu_avg_pct")), opt_float(r.get("window_sec")))
            for r in selected
        )
        ram = weighted_mean(
            (opt_float(r.get("system_ram_avg_pct")), opt_float(r.get("window_sec")))
            for r in selected
        )

        sla_values = [bool_value(r.get("sla_pass")) for r in selected]
        sla_values = [v for v in sla_values if v is not None]
        sla_rate = (
            sum(1 for v in sla_values if v) / len(sla_values) * 100.0
            if sla_values else None
        )

        return {
            "duration_sec": duration,
            "total_requests": total_requests,
            "success_requests": success_requests,
            "failed_requests": failed_requests,
            "sent_estimate": sent_est,
            "target_request_estimate": target_est,
            "target_rps": target_est / duration if duration > 0 else None,
            "offered_rps": sent_est / duration if duration > 0 else None,
            "throughput_rps": success_requests / duration if duration > 0 else None,
            "error_rate_pct": (
                failed_requests / total_requests * 100.0
                if total_requests > 0 else None
            ),
            "load_achievement_pct": (
                sent_est / target_est * 100.0 if target_est > 0 else None
            ),
            "avg_latency_ms": avg_latency,
            "mean_window_p50_ms": mean_or_none(p50_values),
            "mean_window_p95_ms": mean_or_none(p95_values),
            "mean_window_p99_ms": mean_or_none(p99_values),
            "max_window_p95_ms": max_or_none(p95_values),
            "max_window_p99_ms": max_or_none(p99_values),
            "server_a_share_pct": shares["a"],
            "server_b_share_pct": shares["b"],
            "server_c_share_pct": shares["c"],
            "overall_request_imbalance_pct": overall_imbalance,
            "mean_window_imbalance_pct": mean_or_none(
                [opt_float(r.get("request_imbalance_pct")) for r in selected]
            ),
            "cpu_pct": cpu,
            "ram_pct": ram,
            "sla_compliance_rate_pct": sla_rate,
            "sla_windows": len(sla_values),
        }

    # --------------------------- run & phase summaries ----------------------

    def build_run_summaries(self):
        groups = defaultdict(list)
        for row in self.raw_rows:
            groups[row.get("run_id")].append(row)

        for run_id, rows in groups.items():
            rows.sort(key=lambda r: (opt_int(r.get("sample_index")) or 0))
            first = rows[0]
            measure = [r for r in rows if r.get("phase") != "drain"]
            drain = [r for r in rows if r.get("phase") == "drain"]
            all_rows = measure + drain

            measure_stats = self._summarize_windows(measure, include_drain=True)
            all_stats = self._summarize_windows(all_rows, include_drain=True)

            skipped_values = []
            invalid_windows = 0
            for row in rows:
                note = row.get("notes", "") or ""
                match = SKIPPED_RE.search(note)
                if match:
                    skipped_values.append(int(match.group(1)))
                if "invalid experiment window" in note:
                    invalid_windows += 1

            skipped_slots = max(skipped_values) if skipped_values else 0
            late_completions = sum(opt_int(r.get("total_requests")) or 0 for r in drain)
            all_completed = sum(opt_int(r.get("total_requests")) or 0 for r in all_rows)

            variant = first.get("architecture_variant") or first.get("architecture") or "unknown"
            arch = first.get("architecture") or ARCHITECTURE_BY_VARIANT.get(variant, "")
            sid = first.get("scenario_id", "")

            expected_repeat = self.expected_repeat_map.get(sid)
            repeat_idx = opt_int(first.get("repeat_index"))

            run = {
                "run_id": run_id,
                "benchmark_id": first.get("benchmark_id"),
                "scenario_id": sid,
                "scenario_family": scenario_family(sid, arch),
                "architecture": arch,
                "architecture_variant": variant,
                "variant_label": VARIANT_LABELS.get(variant, variant),
                "repeat_index": repeat_idx,
                "expected_repeats": expected_repeat,
                "seed": opt_int(first.get("seed")),
                "workload": first.get("workload"),
                "pattern": first.get("pattern"),
                "measurement_windows": len(measure),
                "drain_windows": len(drain),
                "measurement_duration_sec": measure_stats["duration_sec"],
                "drain_duration_sec": sum(opt_float(r.get("window_sec")) or 0.0 for r in drain),

                "target_rps": measure_stats["target_rps"],
                "offered_rps": measure_stats["offered_rps"],
                "throughput_rps": measure_stats["throughput_rps"],
                "load_achievement_pct": measure_stats["load_achievement_pct"],

                "measurement_total_requests": measure_stats["total_requests"],
                "measurement_success_requests": measure_stats["success_requests"],
                "measurement_failed_requests": measure_stats["failed_requests"],

                "completed_requests_with_drain": all_stats["total_requests"],
                "success_requests_with_drain": all_stats["success_requests"],
                "failed_requests_with_drain": all_stats["failed_requests"],
                "error_rate_pct": all_stats["error_rate_pct"],
                "late_completions": late_completions,
                "late_completion_rate_pct": (
                    late_completions / all_completed * 100.0 if all_completed > 0 else None
                ),

                "avg_latency_ms": all_stats["avg_latency_ms"],
                "mean_window_p50_ms": all_stats["mean_window_p50_ms"],
                "mean_window_p95_ms": all_stats["mean_window_p95_ms"],
                "mean_window_p99_ms": all_stats["mean_window_p99_ms"],
                "max_window_p95_ms": all_stats["max_window_p95_ms"],
                "max_window_p99_ms": all_stats["max_window_p99_ms"],

                "server_a_share_pct": all_stats["server_a_share_pct"],
                "server_b_share_pct": all_stats["server_b_share_pct"],
                "server_c_share_pct": all_stats["server_c_share_pct"],
                "overall_request_imbalance_pct": all_stats["overall_request_imbalance_pct"],
                "mean_window_imbalance_pct": all_stats["mean_window_imbalance_pct"],

                "cpu_pct": measure_stats["cpu_pct"],
                "ram_pct": measure_stats["ram_pct"],
                "sla_compliance_rate_pct": measure_stats["sla_compliance_rate_pct"],
                "all_measurement_windows_sla_pass": (
                    measure_stats["sla_compliance_rate_pct"] == 100.0
                    if measure_stats["sla_compliance_rate_pct"] is not None else None
                ),
                "sla_p95_limit_ms": opt_float(first.get("sla_p95_limit_ms")),
                "sla_error_limit_pct": opt_float(first.get("sla_error_limit_pct")),

                "generator_skipped_slots": skipped_slots,
                "invalid_metric_windows": invalid_windows,
                "data_quality_status": "warning" if invalid_windows else "ok",
            }

            # Round for stable export while preserving None.
            for key, value in list(run.items()):
                if isinstance(value, float):
                    run[key] = round_or_none(value, 4)

            self.run_summaries.append(run)

            # Phase summaries retain dynamic load structure.
            phase_groups = defaultdict(list)
            phase_order = []
            for row in measure:
                name = row.get("phase", "")
                if name not in phase_groups:
                    phase_order.append(name)
                phase_groups[name].append(row)

            for phase_index, phase_name in enumerate(phase_order, start=1):
                pstats = self._summarize_windows(phase_groups[phase_name], include_drain=True)
                phase_item = {
                    "run_id": run_id,
                    "scenario_id": sid,
                    "scenario_family": run["scenario_family"],
                    "architecture": arch,
                    "architecture_variant": variant,
                    "variant_label": run["variant_label"],
                    "repeat_index": repeat_idx,
                    "workload": run["workload"],
                    "pattern": run["pattern"],
                    "phase_index": phase_index,
                    "phase": phase_name,
                    **pstats,
                }
                for key, value in list(phase_item.items()):
                    if isinstance(value, float):
                        phase_item[key] = round_or_none(value, 4)
                self.phase_summaries.append(phase_item)

        self.run_summaries.sort(
            key=lambda r: (
                r["scenario_family"],
                expected_variant_order(r["architecture_variant"]),
                r["repeat_index"] or 0,
            )
        )
        self.metadata["run_count"] = len(self.run_summaries)

    # --------------------------- scenario aggregation -----------------------

    @staticmethod
    def _aggregate_run_group(runs):
        metric_keys = [
            "target_rps", "offered_rps", "throughput_rps", "load_achievement_pct",
            "error_rate_pct", "late_completion_rate_pct",
            "avg_latency_ms", "mean_window_p50_ms", "mean_window_p95_ms",
            "mean_window_p99_ms", "max_window_p95_ms", "max_window_p99_ms",
            "server_a_share_pct", "server_b_share_pct", "server_c_share_pct",
            "overall_request_imbalance_pct", "mean_window_imbalance_pct",
            "cpu_pct", "ram_pct", "sla_compliance_rate_pct",
            "generator_skipped_slots",
        ]

        result = {}
        for key in metric_keys:
            values = [r.get(key) for r in runs]
            result[key + "_mean"] = round_or_none(mean_or_none(values), 4)
            result[key + "_std"] = round_or_none(stdev_or_none(values), 4)

        result["total_completed_requests"] = sum(
            r.get("completed_requests_with_drain") or 0 for r in runs
        )
        result["total_success_requests"] = sum(
            r.get("success_requests_with_drain") or 0 for r in runs
        )
        result["total_failed_requests"] = sum(
            r.get("failed_requests_with_drain") or 0 for r in runs
        )
        result["total_late_completions"] = sum(r.get("late_completions") or 0 for r in runs)
        result["total_generator_skipped_slots"] = sum(
            r.get("generator_skipped_slots") or 0 for r in runs
        )
        return result

    def build_scenario_summaries(self):
        groups = defaultdict(list)
        family_meta = {}

        for run in self.run_summaries:
            key = (run["scenario_family"], run["architecture_variant"])
            groups[key].append(run)
            family_meta.setdefault(
                run["scenario_family"],
                {
                    "workload": run["workload"],
                    "pattern": run["pattern"],
                }
            )

        # Expected experiment matrix from scenarios.txt, when available.
        expected_entries = {}
        for spec in self.scenario_specs:
            sid = spec.get("id", "")
            arch = spec.get("architecture", "")
            family = scenario_family(sid, arch)
            if not family:
                continue

            family_meta.setdefault(
                family,
                {
                    "workload": spec.get("workload"),
                    "pattern": spec.get("pattern"),
                }
            )

            variants = (
                EXPECTED_VARIANTS[:4]
                if arch == "basic"
                else [arch] if arch in {"nginx", "haproxy", "ai"} else []
            )
            for variant in variants:
                expected_entries[(family, variant)] = {
                    "scenario_id": sid,
                    "scenario_family": family,
                    "architecture": arch,
                    "architecture_variant": variant,
                    "variant_label": VARIANT_LABELS.get(variant, variant),
                    "workload": spec.get("workload"),
                    "pattern": spec.get("pattern"),
                    "expected_repeats": int(spec.get("repeat", 3)),
                }

        output = []

        # Real data first.
        for (family, variant), runs in groups.items():
            first = runs[0]
            expected_from_spec = expected_entries.get((family, variant), {}).get("expected_repeats")
            expected_from_rows = max(
                [r.get("expected_repeats") for r in runs if r.get("expected_repeats") is not None]
                or [max(r.get("repeat_index") or 0 for r in runs)]
            )
            expected = expected_from_spec or expected_from_rows

            observed_indices = sorted(
                {r["repeat_index"] for r in runs if r.get("repeat_index") is not None}
            )
            item = {
                "scenario_family": family,
                "architecture": first["architecture"],
                "architecture_variant": variant,
                "variant_label": first["variant_label"],
                "workload": first["workload"],
                "pattern": first["pattern"],
                "observed_runs": len(runs),
                "observed_repeat_indices": ",".join(map(str, observed_indices)),
                "expected_repeats": expected,
                "repeat_coverage_pct": (
                    len(observed_indices) / expected * 100.0 if expected else None
                ),
                "data_status": (
                    "complete"
                    if expected and len(observed_indices) >= expected
                    else "partial"
                ),
                **self._aggregate_run_group(runs),
            }
            item["repeat_coverage_pct"] = round_or_none(item["repeat_coverage_pct"], 2)
            output.append(item)

        present_keys = {
            (s["scenario_family"], s["architecture_variant"])
            for s in output
        }

        # Add placeholders for expected-but-not-yet-run experiments.
        # AI is explicitly not_deployed; other missing entries are not_run.
        if expected_entries:
            for key, expected in expected_entries.items():
                if key in present_keys:
                    continue

                variant = expected["architecture_variant"]
                is_ai = variant == "ai" and not self.metadata["ai_deployed"]
                placeholder = {
                    "scenario_family": expected["scenario_family"],
                    "architecture": expected["architecture"],
                    "architecture_variant": variant,
                    "variant_label": expected["variant_label"],
                    "workload": expected["workload"],
                    "pattern": expected["pattern"],
                    "observed_runs": 0,
                    "observed_repeat_indices": "",
                    "expected_repeats": expected["expected_repeats"],
                    "repeat_coverage_pct": None if is_ai else 0.0,
                    "data_status": "not_deployed" if is_ai else "not_run",
                }
                for key_name in self._aggregate_run_group([]).keys():
                    placeholder[key_name] = None
                output.append(placeholder)

        # If scenarios.txt is unavailable, at least add AI placeholders for
        # families that are visible in the CSV.
        elif not self.metadata["ai_deployed"]:
            for family, meta in family_meta.items():
                placeholder = {
                    "scenario_family": family,
                    "architecture": "ai",
                    "architecture_variant": "ai",
                    "variant_label": VARIANT_LABELS["ai"],
                    "workload": meta["workload"],
                    "pattern": meta["pattern"],
                    "observed_runs": 0,
                    "observed_repeat_indices": "",
                    "expected_repeats": None,
                    "repeat_coverage_pct": None,
                    "data_status": "not_deployed",
                }
                for key_name in self._aggregate_run_group([]).keys():
                    placeholder[key_name] = None
                output.append(placeholder)

        self.scenario_summaries = sorted(
            output,
            key=lambda s: (
                s["pattern"] or "",
                s["scenario_family"],
                expected_variant_order(s["architecture_variant"]),
            )
        )

        families = sorted({s["scenario_family"] for s in self.scenario_summaries})
        self.metadata["scenario_family_count"] = len(families)

        # AI being intentionally undeployed does not make the non-AI benchmark
        # "partial". Missing or incomplete real experiments do.
        self.metadata["dataset_partial"] = any(
            s["data_status"] in {"partial", "not_run"}
            for s in self.scenario_summaries
            if s["architecture_variant"] != "ai"
        )

    # --------------------------- phase aggregation & pattern analysis -------

    def build_phase_aggregates(self):
        groups = defaultdict(list)
        for phase in self.phase_summaries:
            key = (
                phase["scenario_family"],
                phase["architecture_variant"],
                phase["phase_index"],
                phase["phase"],
            )
            groups[key].append(phase)

        aggregated = []
        for (family, variant, index, phase_name), rows in groups.items():
            first = rows[0]
            metric_keys = [
                "target_rps", "offered_rps", "throughput_rps",
                "load_achievement_pct", "error_rate_pct",
                "avg_latency_ms", "mean_window_p95_ms", "mean_window_p99_ms",
                "overall_request_imbalance_pct", "cpu_pct", "ram_pct",
                "sla_compliance_rate_pct",
            ]
            item = {
                "scenario_family": family,
                "architecture": first["architecture"],
                "architecture_variant": variant,
                "variant_label": first["variant_label"],
                "workload": first["workload"],
                "pattern": first["pattern"],
                "phase_index": index,
                "phase": phase_name,
                "observed_runs": len(rows),
            }
            for metric in metric_keys:
                vals = [r.get(metric) for r in rows]
                item[metric + "_mean"] = round_or_none(mean_or_none(vals), 4)
                item[metric + "_std"] = round_or_none(stdev_or_none(vals), 4)
            aggregated.append(item)

        self.phase_aggregates = sorted(
            aggregated,
            key=lambda p: (
                p["scenario_family"],
                expected_variant_order(p["architecture_variant"]),
                p["phase_index"],
            )
        )

        self._analyze_ramp()
        self._analyze_burst()

    def _analyze_ramp(self):
        by_pair = defaultdict(list)
        for row in self.phase_aggregates:
            if row.get("pattern") == "ramp":
                by_pair[(row["scenario_family"], row["architecture_variant"])].append(row)

        output = []
        for (family, variant), phases in by_pair.items():
            phases = sorted(
                phases,
                key=lambda p: (
                    p.get("target_rps_mean")
                    if p.get("target_rps_mean") is not None
                    else p["phase_index"]
                )
            )
            saturation = None
            trigger = None
            for phase in phases:
                target = phase.get("target_rps_mean")
                achieved = phase.get("load_achievement_pct_mean")
                err = phase.get("error_rate_pct_mean")
                p95 = phase.get("mean_window_p95_ms_mean")
                sla_error = None
                sla_p95 = None

                # Recover SLA thresholds from matching runs.
                matching_runs = [
                    r for r in self.run_summaries
                    if r["scenario_family"] == family
                    and r["architecture_variant"] == variant
                ]
                if matching_runs:
                    sla_error = matching_runs[0].get("sla_error_limit_pct")
                    sla_p95 = matching_runs[0].get("sla_p95_limit_ms")

                reasons = []
                if achieved is not None and achieved < 95.0:
                    reasons.append("load_achievement<95%")
                if err is not None and sla_error is not None and err > sla_error:
                    reasons.append("error_rate>SLA")
                if p95 is not None and sla_p95 is not None and p95 > sla_p95:
                    reasons.append("mean_window_p95>SLA")

                if reasons:
                    saturation = target
                    trigger = ";".join(reasons)
                    break

            output.append({
                "scenario_family": family,
                "architecture_variant": variant,
                "variant_label": VARIANT_LABELS.get(variant, variant),
                "heuristic_saturation_rps": round_or_none(saturation, 2),
                "trigger": trigger,
                "note": (
                    "Heuristic only: first ramp phase where offered load achievement "
                    "falls below 95%, error exceeds SLA, or mean per-window P95 exceeds SLA."
                ),
            })

        # AI placeholder.
        ramp_families = sorted({x["scenario_family"] for x in output})
        if not self.metadata["ai_deployed"]:
            for family in ramp_families:
                output.append({
                    "scenario_family": family,
                    "architecture_variant": "ai",
                    "variant_label": VARIANT_LABELS["ai"],
                    "heuristic_saturation_rps": None,
                    "trigger": None,
                    "note": "AI not deployed.",
                })
        self.pattern_analysis["ramp_saturation"] = sorted(
            output,
            key=lambda x: (x["scenario_family"], expected_variant_order(x["architecture_variant"]))
        )

    def _analyze_burst(self):
        groups = defaultdict(list)
        for row in self.phase_aggregates:
            if row.get("pattern") == "burst":
                groups[(row["scenario_family"], row["architecture_variant"])].append(row)

        result = []
        for (family, variant), phases in groups.items():
            by_name = {p["phase"]: p for p in phases}
            base = by_name.get("base")
            burst = by_name.get("burst")
            recovery = by_name.get("recovery")
            base_p95 = base.get("mean_window_p95_ms_mean") if base else None
            burst_p95 = burst.get("mean_window_p95_ms_mean") if burst else None
            recovery_p95 = recovery.get("mean_window_p95_ms_mean") if recovery else None

            recovery_ratio = (
                recovery_p95 / base_p95
                if recovery_p95 is not None and base_p95 not in (None, 0)
                else None
            )
            result.append({
                "scenario_family": family,
                "architecture_variant": variant,
                "variant_label": VARIANT_LABELS.get(variant, variant),
                "base_p95_ms": base_p95,
                "burst_p95_ms": burst_p95,
                "recovery_p95_ms": recovery_p95,
                "recovery_vs_base_ratio": round_or_none(recovery_ratio, 4),
                "recovered_within_20pct_of_base": (
                    recovery_ratio <= 1.20 if recovery_ratio is not None else None
                ),
                "note": (
                    "Recovery uses the configured recovery phase aggregate. "
                    "This is not an exact time-to-recovery metric because the source CSV "
                    "does not encode a recovery threshold crossing timestamp."
                ),
            })

        burst_families = sorted({x["scenario_family"] for x in result})
        if not self.metadata["ai_deployed"]:
            for family in burst_families:
                result.append({
                    "scenario_family": family,
                    "architecture_variant": "ai",
                    "variant_label": VARIANT_LABELS["ai"],
                    "base_p95_ms": None,
                    "burst_p95_ms": None,
                    "recovery_p95_ms": None,
                    "recovery_vs_base_ratio": None,
                    "recovered_within_20pct_of_base": None,
                    "note": "AI not deployed.",
                })
        self.pattern_analysis["burst_recovery"] = sorted(
            result,
            key=lambda x: (x["scenario_family"], expected_variant_order(x["architecture_variant"]))
        )

    # --------------------------- architecture macro summary -----------------

    def build_architecture_summaries(self):
        metrics = [
            "throughput_rps_mean",
            "load_achievement_pct_mean",
            "error_rate_pct_mean",
            "avg_latency_ms_mean",
            "mean_window_p95_ms_mean",
            "mean_window_p99_ms_mean",
            "overall_request_imbalance_pct_mean",
            "cpu_pct_mean",
            "ram_pct_mean",
            "sla_compliance_rate_pct_mean",
        ]

        rows = []
        for variant in EXPECTED_VARIANTS:
            expected_for_variant = [
                s for s in self.scenario_summaries
                if s["architecture_variant"] == variant
            ]
            matches = [
                s for s in expected_for_variant
                if s["data_status"] not in {"not_deployed", "not_run"}
            ]
            expected_count = len(expected_for_variant)

            if not matches:
                is_ai_missing = variant == "ai" and not self.metadata["ai_deployed"]
                row = {
                    "architecture": ARCHITECTURE_BY_VARIANT[variant],
                    "architecture_variant": variant,
                    "variant_label": VARIANT_LABELS[variant],
                    "scenario_coverage": 0,
                    "scenario_coverage_pct": None if is_ai_missing else 0.0,
                    "total_observed_runs": None if is_ai_missing else 0,
                    "data_status": "not_deployed" if is_ai_missing else "no_data",
                }
                for metric in metrics:
                    row["macro_" + metric] = None
                rows.append(row)
                continue

            coverage_pct = (
                len(matches) / expected_count * 100.0
                if expected_count
                else None
            )

            if expected_count and len(matches) < expected_count:
                architecture_status = "partial"
            elif any(s["data_status"] == "partial" for s in matches):
                architecture_status = "partial"
            else:
                architecture_status = "complete"

            row = {
                "architecture": ARCHITECTURE_BY_VARIANT.get(variant, matches[0]["architecture"]),
                "architecture_variant": variant,
                "variant_label": VARIANT_LABELS.get(variant, variant),
                "scenario_coverage": len(matches),
                "scenario_coverage_pct": coverage_pct,
                "total_observed_runs": sum(s["observed_runs"] for s in matches),
                "data_status": architecture_status,
            }
            for metric in metrics:
                row["macro_" + metric] = round_or_none(
                    mean_or_none([s.get(metric) for s in matches]), 4
                )
            row["scenario_coverage_pct"] = round_or_none(row["scenario_coverage_pct"], 2)
            rows.append(row)

        self.architecture_summaries = rows

    # --------------------------- public pipeline ----------------------------

    def evaluate(self):
        self.build_run_summaries()
        self.build_scenario_summaries()
        self.build_phase_aggregates()
        self.build_architecture_summaries()

    # --------------------------- exports ------------------------------------

    @staticmethod
    def _write_csv(path: Path, rows):
        rows = list(rows)
        if not rows:
            path.write_text("", encoding="utf-8-sig")
            return
        fields = []
        for row in rows:
            for key in row.keys():
                if key not in fields:
                    fields.append(key)
        with path.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for row in rows:
                writer.writerow(csv_safe_row({k: row.get(k) for k in fields}))

    def generate_csv_reports(self):
        self._write_csv(self.output_dir / "benchmark_run_summary.csv", self.run_summaries)
        self._write_csv(self.output_dir / "benchmark_scenario_summary.csv", self.scenario_summaries)
        self._write_csv(self.output_dir / "benchmark_phase_summary.csv", self.phase_aggregates)
        self._write_csv(self.output_dir / "benchmark_architecture_summary.csv", self.architecture_summaries)
        # Compatibility with V1 callers.
        self._write_csv(self.output_dir / "benchmark_summary.csv", self.scenario_summaries)

    def generate_json_report(self):
        payload = {
            "metadata": self.metadata,
            "architecture_summary": self.architecture_summaries,
            "scenario_summary": self.scenario_summaries,
            "run_summary": self.run_summaries,
            "phase_summary": self.phase_aggregates,
            "pattern_analysis": self.pattern_analysis,
            "notes": {
                "ai_missing_value_policy":
                    "Python None is serialized as JSON null. CSV/HTML/Markdown display None.",
                "percentile_policy":
                    "Input P50/P95/P99 are per-window percentiles. V2 does not claim "
                    "that their average is a true run-wide percentile.",
                "architecture_macro_policy":
                    "Macro metrics are descriptive unweighted means across available "
                    "scenario families; they are not a universal ranking.",
            },
        }
        (self.output_dir / "benchmark_evaluation.json").write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def generate_markdown_report(self):
        md = []
        md.append("# Báo cáo Đánh giá Benchmark Cloud Orchestrator — V2")
        md.append("")
        md.append(f"> **Input:** `{self.input_path.name}`  ")
        md.append(f"> **Thời gian phân tích:** `{self.metadata['evaluated_at']}`  ")
        md.append(f"> **Raw windows:** `{self.metadata['source_rows']}`  ")
        md.append(f"> **Runs quan sát được:** `{self.metadata['run_count']}`  ")
        md.append(f"> **Scenario families:** `{self.metadata['scenario_family_count']}`  ")
        md.append(f"> **Dataset partial:** `{self.metadata['dataset_partial']}`  ")
        md.append(f"> **AI deployed:** `{self.metadata['ai_deployed']}`")
        md.append("")
        md.append(
            "> **Lưu ý percentile:** P50/P95/P99 trong CSV là percentile theo từng "
            "cửa sổ. Báo cáo dùng tên `mean_window_p95_ms`, không coi trung bình các "
            "P95 cửa sổ là P95 toàn bộ run."
        )
        md.append("")

        if self.validation_warnings:
            md.append("## 1. Cảnh báo chất lượng dữ liệu")
            md.append("")
            for warning in self.validation_warnings:
                md.append(f"- {warning}")
            md.append("")

        md.append("## 2. Tổng quan theo kiến trúc/thuật toán")
        md.append("")
        md.append(
            "| Variant | Coverage | Runs | Throughput macro | Load achievement | "
            "Mean-window P95 | Error | Imbalance | CPU | SLA | Status |"
        )
        md.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
        for row in self.architecture_summaries:
            md.append(
                f"| {row['variant_label']} | "
                f"{fmt(row.get('scenario_coverage_pct'), 1, '%')} | "
                f"{'None' if row.get('total_observed_runs') is None else row.get('total_observed_runs')} | "
                f"{fmt(row.get('macro_throughput_rps_mean'), 2)} | "
                f"{fmt(row.get('macro_load_achievement_pct_mean'), 1, '%')} | "
                f"{fmt(row.get('macro_mean_window_p95_ms_mean'), 2, ' ms')} | "
                f"{fmt(row.get('macro_error_rate_pct_mean'), 2, '%')} | "
                f"{fmt(row.get('macro_overall_request_imbalance_pct_mean'), 2, '%')} | "
                f"{fmt(row.get('macro_cpu_pct_mean'), 2, '%')} | "
                f"{fmt(row.get('macro_sla_compliance_rate_pct_mean'), 1, '%')} | "
                f"{row.get('data_status')} |"
            )
        md.append("")
        md.append(
            "_Các giá trị macro chỉ là trung bình mô tả trên các scenario đã có dữ liệu, "
            "không phải một bảng xếp hạng tổng quát._"
        )
        md.append("")

        md.append("## 3. So sánh theo từng scenario")
        md.append("")
        md.append(
            "| Scenario | Pattern | Variant | Runs | Coverage | Throughput | "
            "Mean-window P95 | Error | Load achievement | Skipped slots | SLA |"
        )
        md.append("|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
        for row in self.scenario_summaries:
            md.append(
                f"| `{row['scenario_family']}` | {row['pattern']} | {row['variant_label']} | "
                f"{row['observed_runs']} | {fmt(row.get('repeat_coverage_pct'), 1, '%')} | "
                f"{fmt(row.get('throughput_rps_mean'), 2)} | "
                f"{fmt(row.get('mean_window_p95_ms_mean'), 2, ' ms')} | "
                f"{fmt(row.get('error_rate_pct_mean'), 2, '%')} | "
                f"{fmt(row.get('load_achievement_pct_mean'), 1, '%')} | "
                f"{fmt(row.get('generator_skipped_slots_mean'), 1)} | "
                f"{fmt(row.get('sla_compliance_rate_pct_mean'), 1, '%')} |"
            )
        md.append("")

        md.append("## 4. Ramp — điểm bão hòa heuristic")
        md.append("")
        md.append("| Scenario | Variant | Saturation RPS | Trigger |")
        md.append("|---|---|---:|---|")
        for row in self.pattern_analysis["ramp_saturation"]:
            md.append(
                f"| `{row['scenario_family']}` | {row['variant_label']} | "
                f"{fmt(row.get('heuristic_saturation_rps'), 2)} | "
                f"{row.get('trigger') or 'None'} |"
            )
        md.append("")
        md.append(
            "_Điểm bão hòa này là heuristic, không phải giới hạn công suất tuyệt đối._"
        )
        md.append("")

        md.append("## 5. Burst — phục hồi")
        md.append("")
        md.append(
            "| Scenario | Variant | Base P95 | Burst P95 | Recovery P95 | "
            "Recovery/Base | <=20% base? |"
        )
        md.append("|---|---|---:|---:|---:|---:|---|")
        for row in self.pattern_analysis["burst_recovery"]:
            md.append(
                f"| `{row['scenario_family']}` | {row['variant_label']} | "
                f"{fmt(row.get('base_p95_ms'), 2)} | "
                f"{fmt(row.get('burst_p95_ms'), 2)} | "
                f"{fmt(row.get('recovery_p95_ms'), 2)} | "
                f"{fmt(row.get('recovery_vs_base_ratio'), 3)} | "
                f"{row.get('recovered_within_20pct_of_base')} |"
            )
        md.append("")

        md.append("## 6. Diễn giải dữ liệu")
        md.append("")
        md.append(
            "- Steady/Stress: so sánh các variant trong **cùng scenario family**, "
            "không trộn light/medium/heavy hoặc RPS khác nhau."
        )
        md.append(
            "- Ramp/Wave: giữ phase và target RPS để nhìn đường đáp ứng theo tải."
        )
        md.append(
            "- Burst: giữ riêng base → burst → recovery."
        )
        md.append(
            "- AI chưa triển khai: metric được giữ `None`, không thay bằng 0 và "
            "không dùng Basic làm dữ liệu giả."
        )
        md.append("")
        md.append(
            f"*Tự động tạo bởi `parse_and_evaluate_v2.py` lúc "
            f"{self.metadata['evaluated_at']}.*"
        )

        (self.output_dir / "benchmark_evaluation_report.md").write_text(
            "\n".join(md), encoding="utf-8"
        )

    # --------------------------- HTML dashboard -----------------------------

    def generate_html_report(self):
        arch_json = json.dumps(self.architecture_summaries, ensure_ascii=False)
        scenario_json = json.dumps(self.scenario_summaries, ensure_ascii=False)
        run_json = json.dumps(self.run_summaries, ensure_ascii=False)
        phase_json = json.dumps(self.phase_aggregates, ensure_ascii=False)
        ramp_json = json.dumps(self.pattern_analysis["ramp_saturation"], ensure_ascii=False)
        burst_json = json.dumps(self.pattern_analysis["burst_recovery"], ensure_ascii=False)
        raw_windows = []
        for row in self.raw_rows:
            variant = row.get("architecture_variant") or row.get("architecture") or "unknown"
            architecture = row.get("architecture") or ARCHITECTURE_BY_VARIANT.get(variant, "")
            raw_windows.append({
                'sample_index': opt_int(row.get("sample_index")),
                'run_id': row.get("run_id") or "",
                'scenario_id': row.get("scenario_id") or "",
                'scenario_family': scenario_family(row.get("scenario_id") or "", architecture),
                'architecture_variant': variant,
                'variant_label': VARIANT_LABELS.get(variant, variant),
                'repeat_index': opt_int(row.get("repeat_index")),
                'phase': row.get("phase") or "",
                'target_rps': opt_float(row.get("target_rps")),
                'actual_rps': opt_float(row.get("actual_rps")),
                'throughput_rps': opt_float(row.get("throughput_rps")),
                'avg_latency_ms': opt_float(row.get("avg_latency_ms")),
                'p95_latency_ms': opt_float(row.get("p95_latency_ms")),
                'p99_latency_ms': opt_float(row.get("p99_latency_ms")),
                'server_a_rps': opt_float(row.get("server_a_rps")),
                'server_b_rps': opt_float(row.get("server_b_rps")),
                'server_c_rps': opt_float(row.get("server_c_rps")),
                'request_imbalance_pct': opt_float(row.get("request_imbalance_pct")),
                'system_cpu_avg_pct': opt_float(row.get("system_cpu_avg_pct")),
                'sla_pass': bool_value(row.get("sla_pass")),
            })
        raw_json = json.dumps(raw_windows, ensure_ascii=False)
        families = sorted({s["scenario_family"] for s in self.scenario_summaries if s.get("scenario_family")})
        default_family = next((f for f in families if f.startswith("steady_medium_")), families[0] if families else "")
        warning_html = ""
        if self.validation_warnings:
            warning_html = '<div class="notice warning"><strong>⚠️ Cảnh báo chất lượng dữ liệu</strong><ul>' + "".join(f"<li>{html.escape(w)}</li>" for w in self.validation_warnings) + "</ul></div>"
        css = '\n    :root {\n      --bg: #0f172a;\n      --bg-card: #1e293b;\n      --bg-card-hover: #283548;\n      --border: #334155;\n      --text: #f8fafc;\n      --text-muted: #94a3b8;\n      --primary: #3b82f6;\n      --primary-light: #60a5fa;\n      --success: #10b981;\n      --warning: #f59e0b;\n      --danger: #ef4444;\n      --purple: #8b5cf6;\n      --radius: 12px;\n      --shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.3), 0 8px 10px -6px rgba(0, 0, 0, 0.3);\n    }\n    .light-theme {\n      --bg: #f8fafc;\n      --bg-card: #ffffff;\n      --bg-card-hover: #f1f5f9;\n      --border: #e2e8f0;\n      --text: #0f172a;\n      --text-muted: #64748b;\n      --primary: #2563eb;\n      --primary-light: #3b82f6;\n      --shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.07), 0 2px 4px -2px rgba(0, 0, 0, 0.05);\n    }\n    * {\n      box-sizing: border-box;\n      margin: 0;\n      padding: 0;\n    }\n    body {\n      font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', Roboto, Arial, sans-serif;\n      background: var(--bg);\n      color: var(--text);\n      line-height: 1.5;\n      padding: 24px;\n      transition: background 0.25s, color 0.25s;\n    }\n    .container {\n      max-width: 1400px;\n      margin: 0 auto;\n    }\n    header {\n      display: flex;\n      justify-content: space-between;\n      align-items: center;\n      flex-wrap: wrap;\n      gap: 16px;\n      padding-bottom: 24px;\n      border-bottom: 1px solid var(--border);\n      margin-bottom: 24px;\n    }\n    .header-title h1 {\n      font-size: 1.75rem;\n      font-weight: 800;\n      letter-spacing: -0.02em;\n      background: linear-gradient(135deg, var(--primary-light), var(--purple));\n      -webkit-background-clip: text;\n      -webkit-text-fill-color: transparent;\n    }\n    .header-title p {\n      color: var(--text-muted);\n      font-size: 0.9rem;\n      margin-top: 4px;\n    }\n    .header-actions {\n      display: flex;\n      gap: 12px;\n      align-items: center;\n    }\n    button, .btn {\n      padding: 8px 16px;\n      border-radius: 8px;\n      font-weight: 600;\n      font-size: 0.875rem;\n      cursor: pointer;\n      border: 1px solid var(--border);\n      background: var(--bg-card);\n      color: var(--text);\n      display: inline-flex;\n      align-items: center;\n      gap: 8px;\n      transition: all 0.2s ease;\n      text-decoration: none;\n    }\n    button:hover, .btn:hover {\n      background: var(--bg-card-hover);\n      border-color: var(--primary);\n    }\n    .btn-primary {\n      background: var(--primary);\n      border-color: var(--primary);\n      color: #fff;\n    }\n    .btn-primary:hover {\n      background: var(--primary-light);\n    }\n\n    /* Stat Cards Grid */\n    .stats-grid {\n      display: grid;\n      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));\n      gap: 16px;\n      margin-bottom: 24px;\n    }\n    .stat-card {\n      background: var(--bg-card);\n      border: 1px solid var(--border);\n      border-radius: var(--radius);\n      padding: 18px 20px;\n      box-shadow: var(--shadow);\n      display: flex;\n      flex-direction: column;\n      position: relative;\n      overflow: hidden;\n    }\n    .stat-card::before {\n      content: "";\n      position: absolute;\n      top: 0; left: 0; right: 0;\n      height: 3px;\n      background: var(--accent-color, var(--primary));\n    }\n    .stat-card .label {\n      font-size: 0.8rem;\n      text-transform: uppercase;\n      letter-spacing: 0.05em;\n      color: var(--text-muted);\n      font-weight: 600;\n    }\n    .stat-card .value {\n      font-size: 1.8rem;\n      font-weight: 800;\n      margin: 8px 0 4px;\n      color: var(--text);\n    }\n    .stat-card .subtext {\n      font-size: 0.8rem;\n      color: var(--text-muted);\n    }\n\n    /* Tabs Navigation */\n    .tabs-nav {\n      display: flex;\n      gap: 8px;\n      border-bottom: 1px solid var(--border);\n      margin-bottom: 24px;\n      overflow-x: auto;\n      padding-bottom: 4px;\n    }\n    .tab-btn {\n      padding: 10px 18px;\n      border: none;\n      background: transparent;\n      color: var(--text-muted);\n      border-radius: 8px 8px 0 0;\n      font-weight: 600;\n      font-size: 0.95rem;\n      cursor: pointer;\n      position: relative;\n    }\n    .tab-btn.active {\n      color: var(--primary-light);\n      background: var(--bg-card);\n      border: 1px solid var(--border);\n      border-bottom: none;\n    }\n    .tab-btn.active::after {\n      content: "";\n      position: absolute;\n      bottom: -1px;\n      left: 0; right: 0;\n      height: 2px;\n      background: var(--bg-card);\n    }\n    .tab-content {\n      display: none;\n    }\n    .tab-content.active {\n      display: block;\n      animation: fadeIn 0.3s ease;\n    }\n    @keyframes fadeIn {\n      from { opacity: 0; transform: translateY(6px); }\n      to { opacity: 1; transform: translateY(0); }\n    }\n\n    /* Charts Grid */\n    .charts-grid {\n      display: grid;\n      grid-template-columns: repeat(auto-fit, minmax(620px, 1fr));\n      gap: 24px;\n      margin-bottom: 24px;\n    }\n    @media (max-width: 768px) {\n      .charts-grid {\n        grid-template-columns: 1fr;\n      }\n    }\n    .chart-box {\n      background: var(--bg-card);\n      border: 1px solid var(--border);\n      border-radius: var(--radius);\n      padding: 20px;\n      box-shadow: var(--shadow);\n    }\n    .chart-header {\n      display: flex;\n      justify-content: space-between;\n      align-items: center;\n      margin-bottom: 16px;\n    }\n    .chart-header h3 {\n      font-size: 1.1rem;\n      font-weight: 700;\n      color: var(--text);\n    }\n    .chart-header .badge {\n      font-size: 0.75rem;\n      padding: 4px 8px;\n      border-radius: 9999px;\n      background: rgba(59, 130, 246, 0.15);\n      color: var(--primary-light);\n      font-weight: 600;\n    }\n    .chart-container {\n      position: relative;\n      height: 320px;\n      width: 100%;\n    }\n\n    /* Modern Table Styling */\n    .table-container {\n      background: var(--bg-card);\n      border: 1px solid var(--border);\n      border-radius: var(--radius);\n      overflow-x: auto;\n      box-shadow: var(--shadow);\n      margin-bottom: 24px;\n    }\n    table {\n      width: 100%;\n      border-collapse: collapse;\n      text-align: left;\n      font-size: 0.875rem;\n    }\n    th {\n      background: rgba(255, 255, 255, 0.03);\n      padding: 14px 16px;\n      font-weight: 700;\n      text-transform: uppercase;\n      font-size: 0.75rem;\n      letter-spacing: 0.05em;\n      color: var(--text-muted);\n      border-bottom: 1px solid var(--border);\n      white-space: nowrap;\n    }\n    td {\n      padding: 12px 16px;\n      border-bottom: 1px solid var(--border);\n      white-space: nowrap;\n    }\n    tr:last-child td {\n      border-bottom: none;\n    }\n    tr:hover td {\n      background: var(--bg-card-hover);\n    }\n    .rank-badge {\n      display: inline-flex;\n      align-items: center;\n      justify-content: center;\n      width: 24px;\n      height: 24px;\n      border-radius: 50%;\n      font-size: 0.75rem;\n      font-weight: 800;\n      background: var(--border);\n      color: var(--text);\n    }\n    .rank-1 { background: #f59e0b; color: #000; }\n    .rank-2 { background: #94a3b8; color: #000; }\n    .rank-3 { background: #b45309; color: #fff; }\n\n    .badge-status {\n      display: inline-block;\n      padding: 3px 8px;\n      border-radius: 4px;\n      font-size: 0.75rem;\n      font-weight: 700;\n    }\n    .badge-pass { background: rgba(16, 185, 129, 0.15); color: var(--success); }\n    .badge-fail { background: rgba(239, 68, 68, 0.15); color: var(--danger); }\n    .badge-warn { background: rgba(245, 158, 11, 0.15); color: var(--warning); }\n\n    /* Insights Box */\n    .insights-card {\n      background: linear-gradient(135deg, rgba(59, 130, 246, 0.05), rgba(139, 92, 246, 0.05));\n      border: 1px solid rgba(59, 130, 246, 0.3);\n      border-radius: var(--radius);\n      padding: 20px;\n      margin-bottom: 24px;\n    }\n    .insights-card h3 {\n      font-size: 1.15rem;\n      margin-bottom: 12px;\n      display: flex;\n      align-items: center;\n      gap: 8px;\n      color: var(--primary-light);\n    }\n    .insights-card ul {\n      padding-left: 20px;\n      display: flex;\n      flex-direction: column;\n      gap: 8px;\n      font-size: 0.92rem;\n    }\n    .mono {\n      font-family: ui-monospace, SFMono-Regular, Consolas, \'Liberation Mono\', monospace;\n      font-size: 0.85em;\n    }\n    footer {\n      margin-top: 40px;\n      padding-top: 20px;\n      border-top: 1px solid var(--border);\n      text-align: center;\n      color: var(--text-muted);\n      font-size: 0.85rem;\n    }\n  \n    .scenario-toolbar {\n      display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap;\n      gap:12px; margin-bottom:24px; padding:14px 16px; background:var(--bg-card);\n      border:1px solid var(--border); border-radius:var(--radius); box-shadow:var(--shadow);\n    }\n    .scenario-toolbar .group { display:flex; align-items:center; gap:10px; flex-wrap:wrap; }\n    .scenario-toolbar label { color:var(--text-muted); font-size:.82rem; font-weight:700; }\n    select, input {\n      padding:8px 12px; border-radius:8px; border:1px solid var(--border);\n      background:var(--bg-card); color:var(--text); font-weight:600;\n    }\n    .notice {\n      padding:14px 18px; border-radius:10px; margin-bottom:20px;\n      background:var(--bg-card); border:1px solid var(--border); font-size:.87rem;\n    }\n    .notice.info { border-color:rgba(59,130,246,.35); background:rgba(59,130,246,.06); }\n    .notice.warning { border-color:rgba(245,158,11,.45); background:rgba(245,158,11,.06); }\n    .notice ul { padding-left:20px; margin-top:6px; }\n    .badge-none { background:rgba(148,163,184,.15); color:var(--text-muted); }\n    .filters {\n      display:flex; align-items:center; gap:10px; flex-wrap:wrap;\n      padding:14px 16px; border:1px solid var(--border); border-radius:var(--radius);\n      background:var(--bg-card); margin-bottom:14px;\n    }\n    .filters label { color:var(--text-muted); font-size:.8rem; font-weight:700; }\n    .pager {\n      display:flex; align-items:center; justify-content:space-between; gap:12px;\n      padding:12px 15px; color:var(--text-muted); font-size:.82rem;\n    }\n    .pager .buttons { display:flex; gap:8px; }\n    .empty { padding:28px!important; text-align:center; color:var(--text-muted); }\n    canvas { width:100%; height:100%; display:block; }\n    @media print {\n      .header-actions,.tabs-nav,.scenario-toolbar,.filters,.pager { display:none!important; }\n      .tab-content { display:block!important; }\n      body { background:#fff; color:#111; padding:0; }\n      .chart-box,.table-container,.stat-card { box-shadow:none; break-inside:avoid; }\n    }\n'
        body = '\n<div class="container">\n  <header>\n    <div class="header-title">\n      <h1>Cloud Orchestrator Benchmark Evaluation — V2</h1>\n      <p>Dự án G17 • Window → Run → Scenario/Repeat → Architecture • Dashboard offline hoàn toàn</p>\n    </div>\n    <div class="header-actions">\n      <button onclick="toggleTheme()">☀️ Chế độ Sáng/Tối</button>\n      <button onclick="window.print()">🖨️ In / Xuất PDF</button>\n      <button class="btn btn-primary" onclick="downloadScenarioCsv()">📥 Tải CSV scenario</button>\n    </div>\n  </header>\n\n  <div class="scenario-toolbar">\n    <div class="group">\n      <label for="scenarioSelect">Scenario:</label>\n      <select id="scenarioSelect" onchange="scenarioChanged()"></select>\n      <span id="scenarioStatus" class="badge-status badge-none">—</span>\n    </div>\n    <div id="scenarioMeta" style="color:var(--text-muted);font-size:.82rem"></div>\n  </div>\n\n  <div class="stats-grid">\n    <div class="stat-card" style="--accent-color:var(--primary)">\n      <div class="label">Tổng mẫu Benchmark</div>\n      <div class="value">__SOURCE_ROWS__ <span style="font-size:1rem;font-weight:normal;color:var(--text-muted)">cửa sổ</span></div>\n      <div class="subtext">Từ file: <span class="mono">__INPUT_FILE__</span></div>\n    </div>\n    <div class="stat-card" style="--accent-color:var(--success)">\n      <div class="label">Run đã ghi nhận</div>\n      <div class="value">__RUN_COUNT__</div>\n      <div class="subtext">Nhóm theo <span class="mono">run_id</span></div>\n    </div>\n    <div class="stat-card" style="--accent-color:var(--warning)">\n      <div class="label">Scenario Family</div>\n      <div class="value">__FAMILY_COUNT__</div>\n      <div class="subtext">Steady / Ramp / Burst / Wave / Stress</div>\n    </div>\n    <div class="stat-card" style="--accent-color:var(--purple)">\n      <div class="label">Trạng thái Dataset</div>\n      <div class="value">__DATASET_STATE__</div>\n      <div class="subtext">AI: <strong>__AI_STATE__</strong> • Missing metric = None</div>\n    </div>\n  </div>\n\n  <div class="notice info">\n    <strong>ℹ️ V2:</strong> mọi kiến trúc chỉ được so sánh trong <strong>cùng scenario family</strong>.\n    P95/P99 trong CSV là percentile của từng window, nên dashboard dùng <span class="mono">mean_window_p95</span>\n    thay vì giả định đó là percentile toàn run.\n  </div>\n  __WARNINGS__\n\n  <div class="tabs-nav">\n    <button class="tab-btn active" onclick="openTab(\'tab-overview\',this)">📊 Tổng quan & So sánh</button>\n    <button class="tab-btn" onclick="openTab(\'tab-latency\',this)">⚡ Độ trễ & Thông lượng</button>\n    <button class="tab-btn" onclick="openTab(\'tab-balance\',this)">⚖️ Cân bằng tải Backend (A/B/C)</button>\n    <button class="tab-btn" onclick="openTab(\'tab-resources\',this)">💻 Tài nguyên & SLA</button>\n    <button class="tab-btn" onclick="openTab(\'tab-dynamic\',this)">📈 Ramp / Wave / Burst</button>\n    <button class="tab-btn" onclick="openTab(\'tab-samples\',this)">📑 Nhật ký Mẫu Chi tiết</button>\n  </div>\n\n  <div id="tab-overview" class="tab-content active">\n    <div class="table-container"><table id="summaryTable"></table></div>\n    <div class="charts-grid">\n      <div class="chart-box">\n        <div class="chart-header"><h3>So sánh Mean-window P95 & Avg Latency</h3><span class="badge">ms • thấp hơn là tốt</span></div>\n        <div class="chart-container"><canvas id="chartLatencyOverview"></canvas></div>\n      </div>\n      <div class="chart-box">\n        <div class="chart-header"><h3>Mức độ Lệch Tải (Request Imbalance %)</h3><span class="badge">% • thấp hơn là cân bằng hơn</span></div>\n        <div class="chart-container"><canvas id="chartImbalanceOverview"></canvas></div>\n      </div>\n    </div>\n    <div class="insights-card">\n      <h3>💡 Phân tích tự động cho scenario đang chọn</h3>\n      <ul id="scenarioInsights"></ul>\n    </div>\n  </div>\n\n  <div id="tab-latency" class="tab-content">\n    <div class="charts-grid">\n      <div class="chart-box">\n        <div class="chart-header"><h3>Phổ Độ trễ: P50, P95 và P99 (ms)</h3><span class="badge">Mean per-window percentile</span></div>\n        <div class="chart-container"><canvas id="chartLatencyPercentiles"></canvas></div>\n      </div>\n      <div class="chart-box">\n        <div class="chart-header"><h3>Throughput vs Offered RPS</h3><span class="badge">Requests Per Second</span></div>\n        <div class="chart-container"><canvas id="chartThroughput"></canvas></div>\n      </div>\n    </div>\n    <div class="chart-box" style="margin-bottom:24px">\n      <div class="chart-header"><h3>Mean-window P95 theo từng Repeat</h3><span class="badge">run01 / run02 / run03</span></div>\n      <div class="chart-container" style="height:380px"><canvas id="chartRepeatTimeline"></canvas></div>\n    </div>\n  </div>\n\n  <div id="tab-balance" class="tab-content">\n    <div class="charts-grid">\n      <div class="chart-box">\n        <div class="chart-header"><h3>Tỉ lệ Phân chia Lưu lượng (%) giữa Server A, B, C</h3><span class="badge">Lý tưởng ≈ 33.3% mỗi server</span></div>\n        <div class="chart-container"><canvas id="chartServerShare"></canvas></div>\n      </div>\n      <div class="chart-box">\n        <div class="chart-header"><h3>Throughput ước tính trên từng Backend</h3><span class="badge">req/s = throughput × share</span></div>\n        <div class="chart-container"><canvas id="chartServerRps"></canvas></div>\n      </div>\n    </div>\n  </div>\n\n  <div id="tab-resources" class="tab-content">\n    <div class="charts-grid">\n      <div class="chart-box">\n        <div class="chart-header"><h3>Mức Sử Dụng Tài Nguyên Máy Chủ (CPU% & RAM%)</h3><span class="badge">Backend Process Metrics</span></div>\n        <div class="chart-container"><canvas id="chartResources"></canvas></div>\n      </div>\n      <div class="chart-box">\n        <div class="chart-header"><h3>Tỉ lệ Tuân Thủ SLA (%)</h3><span class="badge">Measurement window compliance</span></div>\n        <div class="chart-container"><canvas id="chartSlaCompliance"></canvas></div>\n      </div>\n    </div>\n  </div>\n\n  <div id="tab-dynamic" class="tab-content">\n    <div class="notice info">Ramp/Wave được giữ theo phase; Burst tách Base → Burst → Recovery. Không trộn toàn bộ phase thành một giá trị duy nhất.</div>\n    <div class="charts-grid">\n      <div class="chart-box">\n        <div class="chart-header"><h3>Throughput theo Phase</h3><span class="badge">Dynamic workload</span></div>\n        <div class="chart-container"><canvas id="chartDynamicThroughput"></canvas></div>\n      </div>\n      <div class="chart-box">\n        <div class="chart-header"><h3>Mean-window P95 theo Phase</h3><span class="badge">Dynamic workload</span></div>\n        <div class="chart-container"><canvas id="chartDynamicP95"></canvas></div>\n      </div>\n    </div>\n    <div class="table-container"><table id="dynamicTable"></table></div>\n  </div>\n\n  <div id="tab-samples" class="tab-content">\n    <div class="filters">\n      <label>Variant</label><select id="sampleVariant" onchange="resetSamples()"></select>\n      <label>Phase</label><select id="samplePhase" onchange="resetSamples()"></select>\n      <label>Tìm kiếm</label><input id="sampleSearch" placeholder="run_id / phase..." oninput="resetSamples()">\n      <label>Rows/page</label>\n      <select id="samplePageSize" onchange="resetSamples()"><option>25</option><option selected>50</option><option>100</option><option>250</option></select>\n    </div>\n    <div class="table-container" style="margin-bottom:0">\n      <table id="samplesTable"></table>\n      <div class="pager">\n        <div id="samplePagerInfo"></div>\n        <div class="buttons"><button onclick="changeSamplePage(-1)">← Trước</button><button onclick="changeSamplePage(1)">Sau →</button></div>\n      </div>\n    </div>\n  </div>\n\n  <footer>\n    <p>Báo cáo phân tích tự động từ <strong>adaptive-orchestrator</strong>\n    (Module: <span class="mono">utils.parse_and_evaluate_v2</span>) • __EVALUATED_AT__ • 100% offline</p>\n  </footer>\n</div>\n'
        js = '\nconst SCENARIOS=__SCENARIO_JSON__;\nconst RUNS=__RUN_JSON__;\nconst PHASES=__PHASE_JSON__;\nconst RAMP=__RAMP_JSON__;\nconst BURST=__BURST_JSON__;\nconst RAW=__RAW_JSON__;\nconst DEFAULT_FAMILY=__DEFAULT_FAMILY_JSON__;\nconst ORDER=["basic_round_robin","basic_random","basic_least_connections","basic_least_response_time","nginx","haproxy","ai"];\nconst COLORS=["#3b82f6","#10b981","#f59e0b","#ef4444","#8b5cf6","#06b6d4","#94a3b8"];\nlet samplePage=1;\n\nfunction esc(v){return String(v??"").replace(/[&<>"\']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",\'"\':"&quot;","\'":"&#39;"}[c]))}\nfunction num(v,d=2,s=""){return v===null||v===undefined||!Number.isFinite(Number(v))?"None":Number(v).toFixed(d)+s}\nfunction label(x){return x.variant_label||x.architecture_variant||"Unknown"}\nfunction fam(){return document.getElementById("scenarioSelect").value}\nfunction rows(){return SCENARIOS.filter(x=>x.scenario_family===fam()).sort((a,b)=>ORDER.indexOf(a.architecture_variant)-ORDER.indexOf(b.architecture_variant))}\nfunction available(){return rows().filter(x=>x.observed_runs>0&&x.data_status!=="not_deployed"&&x.data_status!=="not_run")}\nfunction badge(status){const c=status==="complete"?"badge-pass":status==="partial"?"badge-warn":status==="not_deployed"?"badge-none":"badge-fail";return `<span class="badge-status ${c}">${esc(status||"None")}</span>`}\nfunction openTab(id,btn){document.querySelectorAll(".tab-content").forEach(x=>x.classList.remove("active"));document.querySelectorAll(".tab-btn").forEach(x=>x.classList.remove("active"));document.getElementById(id).classList.add("active");btn.classList.add("active");requestAnimationFrame(redraw)}\nfunction toggleTheme(){document.body.classList.toggle("light-theme");localStorage.setItem("cloudBenchTheme",document.body.classList.contains("light-theme")?"light":"dark");requestAnimationFrame(redraw)}\nif(localStorage.getItem("cloudBenchTheme")==="light")document.body.classList.add("light-theme");\n\nfunction theme(){const l=document.body.classList.contains("light-theme");return {text:l?"#334155":"#e2e8f0",muted:l?"#64748b":"#94a3b8",grid:l?"rgba(71,85,105,.16)":"rgba(148,163,184,.14)",axis:l?"#94a3b8":"#475569"}}\nfunction setup(id){const c=document.getElementById(id);if(!c)return null;const r=c.getBoundingClientRect(),d=Math.max(1,devicePixelRatio||1),w=Math.max(320,Math.round(r.width||c.parentElement.clientWidth||640)),h=Math.max(240,Math.round(r.height||c.parentElement.clientHeight||320));c.width=w*d;c.height=h*d;c.style.width=w+"px";c.style.height=h+"px";const ctx=c.getContext("2d");ctx.setTransform(d,0,0,d,0,0);ctx.clearRect(0,0,w,h);return {ctx,w,h}}\nfunction nice(v){if(!Number.isFinite(v)||v<=0)return 1;const p=10**Math.floor(Math.log10(v)),n=v/p;return(n<=1?1:n<=2?2:n<=5?5:10)*p}\nfunction short(s,n=22){s=String(s??"");return s.length>n?s.slice(0,n-1)+"…":s}\nfunction axes(ctx,p,maxY,label=""){const t=theme();ctx.font="11px system-ui";ctx.textAlign="right";ctx.textBaseline="middle";for(let i=0;i<=5;i++){const f=i/5,y=p.bottom-f*(p.bottom-p.top);ctx.strokeStyle=t.grid;ctx.beginPath();ctx.moveTo(p.left,y);ctx.lineTo(p.right,y);ctx.stroke();ctx.fillStyle=t.muted;ctx.fillText((maxY*f).toFixed(maxY<10?1:0),p.left-8,y)}ctx.strokeStyle=t.axis;ctx.beginPath();ctx.moveTo(p.left,p.top);ctx.lineTo(p.left,p.bottom);ctx.lineTo(p.right,p.bottom);ctx.stroke();if(label){ctx.save();ctx.translate(14,(p.top+p.bottom)/2);ctx.rotate(-Math.PI/2);ctx.textAlign="center";ctx.fillStyle=t.muted;ctx.fillText(label,0,0);ctx.restore()}}\nfunction legend(ctx,sets,p){const t=theme();let x=p.left,y=18;ctx.font="11px system-ui";sets.forEach((s,i)=>{const txt=short(s.label,25),ww=ctx.measureText(txt).width+35;if(x+ww>p.right){x=p.left;y+=18}ctx.fillStyle=s.color||COLORS[i%COLORS.length];ctx.fillRect(x,y-6,12,8);ctx.fillStyle=t.text;ctx.textAlign="left";ctx.fillText(txt,x+17,y-2);x+=ww})}\nfunction xlabels(ctx,labels,p){const t=theme(),n=Math.max(1,labels.length),slot=(p.right-p.left)/n;ctx.font="10px system-ui";labels.forEach((s,i)=>{ctx.save();ctx.translate(p.left+i*slot+slot/2,p.bottom+11);ctx.rotate(-Math.PI/5);ctx.fillStyle=t.muted;ctx.textAlign="right";ctx.fillText(short(s,22),0,0);ctx.restore()})}\nfunction grouped(id,labels,sets,ylabel="",forced=null){const s=setup(id);if(!s)return;const{ctx,w,h}=s,vals=sets.flatMap(x=>x.data).map(Number).filter(Number.isFinite),maxY=forced??nice((vals.length?Math.max(...vals):1)*1.1),p={left:60,right:w-18,top:52,bottom:h-82};axes(ctx,p,maxY,ylabel);legend(ctx,sets,p);const n=Math.max(1,labels.length),slot=(p.right-p.left)/n,g=Math.max(1,sets.length),gw=Math.min(slot*.78,78),bw=Math.max(3,gw/g);labels.forEach((_,i)=>{const c=p.left+i*slot+slot/2;sets.forEach((set,j)=>{const v=set.data[i];if(v==null||!Number.isFinite(Number(v)))return;const bh=Number(v)/maxY*(p.bottom-p.top);ctx.fillStyle=set.color||COLORS[j%COLORS.length];ctx.fillRect(c-gw/2+j*bw,p.bottom-bh,Math.max(2,bw-2),bh)})});xlabels(ctx,labels,p)}\nfunction stacked(id,labels,sets){const s=setup(id);if(!s)return;const{ctx,w,h}=s,p={left:60,right:w-18,top:52,bottom:h-82};axes(ctx,p,100,"%");legend(ctx,sets,p);const n=Math.max(1,labels.length),slot=(p.right-p.left)/n,bw=Math.max(10,Math.min(55,slot*.58));labels.forEach((_,i)=>{let sum=0,x=p.left+i*slot+slot/2-bw/2;sets.forEach((set,j)=>{const v=Number(set.data[i]);if(!Number.isFinite(v))return;const y0=p.bottom-sum/100*(p.bottom-p.top);sum+=v;const y1=p.bottom-sum/100*(p.bottom-p.top);ctx.fillStyle=set.color||COLORS[j%COLORS.length];ctx.fillRect(x,y1,bw,y0-y1)})});xlabels(ctx,labels,p)}\nfunction line(id,labels,sets,ylabel=""){const s=setup(id);if(!s)return;const{ctx,w,h}=s,t=theme(),vals=sets.flatMap(x=>x.data).map(Number).filter(Number.isFinite),maxY=nice((vals.length?Math.max(...vals):1)*1.08),p={left:62,right:w-22,top:58,bottom:h-72};axes(ctx,p,maxY,ylabel);legend(ctx,sets,p);const n=Math.max(1,labels.length),xx=i=>n===1?(p.left+p.right)/2:p.left+i*(p.right-p.left)/(n-1),yy=v=>p.bottom-Number(v)/maxY*(p.bottom-p.top);sets.forEach((set,si)=>{ctx.strokeStyle=set.color||COLORS[si%COLORS.length];ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=2.2;ctx.beginPath();let on=false;set.data.forEach((v,i)=>{if(v==null||!Number.isFinite(Number(v))){on=false;return}if(!on){ctx.moveTo(xx(i),yy(v));on=true}else ctx.lineTo(xx(i),yy(v))});ctx.stroke();set.data.forEach((v,i)=>{if(v==null||!Number.isFinite(Number(v)))return;ctx.beginPath();ctx.arc(xx(i),yy(v),3,0,Math.PI*2);ctx.fill()})});const step=Math.max(1,Math.ceil(labels.length/Math.max(1,Math.floor((p.right-p.left)/90))));ctx.font="10px system-ui";labels.forEach((s,i)=>{if(i%step&&i!==labels.length-1)return;ctx.save();ctx.translate(xx(i),p.bottom+10);ctx.rotate(-Math.PI/5);ctx.fillStyle=t.muted;ctx.textAlign="right";ctx.fillText(short(s,18),0,0);ctx.restore()})}\nfunction table(id,heads,rs){document.getElementById(id).innerHTML="<thead><tr>"+heads.map(h=>`<th>${h}</th>`).join("")+"</tr></thead><tbody>"+(rs.length?rs.map(r=>"<tr>"+r.map(c=>`<td>${c}</td>`).join("")+"</tr>").join(""):`<tr><td class="empty" colspan="${heads.length}">Không có dữ liệu</td></tr>`)+"</tbody>"}\n\nfunction initScenario(){const fs=[...new Set(SCENARIOS.map(x=>x.scenario_family))].filter(Boolean).sort(),s=document.getElementById("scenarioSelect");s.innerHTML=fs.map(f=>`<option value="${esc(f)}">${esc(f)}</option>`).join("");if(fs.includes(DEFAULT_FAMILY))s.value=DEFAULT_FAMILY}\nfunction scenarioChanged(){samplePage=1;header();render();initSampleFilters();renderSamples()}\nfunction header(){const r=rows(),first=r.find(x=>x.data_status!=="not_deployed")||r[0];if(!first)return;const real=r.filter(x=>x.architecture_variant!=="ai"),complete=real.length&&real.every(x=>x.data_status==="complete"),any=real.some(x=>x.observed_runs>0),st=complete?"complete":any?"partial":"not_run";document.getElementById("scenarioStatus").outerHTML=`<span id="scenarioStatus" class="badge-status ${st==="complete"?"badge-pass":st==="partial"?"badge-warn":"badge-fail"}">${st}</span>`;document.getElementById("scenarioMeta").textContent=`Pattern: ${first.pattern||"—"} • Workload: ${first.workload||"—"} • ${r.filter(x=>x.observed_runs>0).length} variant có dữ liệu`}\nfunction renderSummary(){const r=rows();table("summaryTable",["Kiến trúc / Thuật toán","Runs","Coverage","Throughput","Avg Latency","Mean-window P95","P99","Imbalance","CPU","SLA","Trạng thái"],r.map(x=>[`<strong>${esc(label(x))}</strong><br><span class="mono" style="color:var(--text-muted)">${esc(x.architecture_variant)}</span>`,x.observed_runs??0,num(x.repeat_coverage_pct,1,"%"),`<strong>${num(x.throughput_rps_mean,2)}</strong>`,num(x.avg_latency_ms_mean,2," ms"),`<strong style="color:var(--primary-light)">${num(x.mean_window_p95_ms_mean,2," ms")}</strong>`,num(x.mean_window_p99_ms_mean,2," ms"),num(x.overall_request_imbalance_pct_mean,2,"%"),num(x.cpu_pct_mean,2,"%"),num(x.sla_compliance_rate_pct_mean,1,"%"),badge(x.data_status)]))}\nfunction renderOverview(){const r=rows(),labs=r.map(label);grouped("chartLatencyOverview",labs,[{label:"Mean-window P95",data:r.map(x=>x.mean_window_p95_ms_mean),color:"#3b82f6"},{label:"Avg Latency",data:r.map(x=>x.avg_latency_ms_mean),color:"#8b5cf6"}],"ms");grouped("chartImbalanceOverview",labs,[{label:"Request Imbalance",data:r.map(x=>x.overall_request_imbalance_pct_mean),color:"#f59e0b"}],"%")}\nfunction minrow(r,k){const v=r.filter(x=>x[k]!=null&&Number.isFinite(Number(x[k])));return v.length?v.reduce((a,b)=>Number(a[k])<=Number(b[k])?a:b):null}\nfunction maxrow(r,k){const v=r.filter(x=>x[k]!=null&&Number.isFinite(Number(x[k])));return v.length?v.reduce((a,b)=>Number(a[k])>=Number(b[k])?a:b):null}\nfunction insights(){const r=available(),ul=document.getElementById("scenarioInsights");if(!r.length){ul.innerHTML="<li>Scenario này chưa có dữ liệu.</li>";return}const p=minrow(r,"mean_window_p95_ms_mean"),t=maxrow(r,"throughput_rps_mean"),i=minrow(r,"overall_request_imbalance_pct_mean"),items=[];if(p)items.push(`<strong>${esc(label(p))}</strong> có mean-window P95 thấp nhất: <strong>${num(p.mean_window_p95_ms_mean,2," ms")}</strong>.`);if(t)items.push(`<strong>${esc(label(t))}</strong> có throughput cao nhất: <strong>${num(t.throughput_rps_mean,2," req/s")}</strong>.`);if(i)items.push(`<strong>${esc(label(i))}</strong> có request imbalance thấp nhất: <strong>${num(i.overall_request_imbalance_pct_mean,2,"%")}</strong>.`);if(r.some(x=>x.data_status!=="complete"))items.push(`<span style="color:var(--warning)"><strong>Lưu ý:</strong> scenario chưa đủ repeat cho mọi variant; nhận xét hiện tại chỉ mang tính mô tả.</span>`);ul.innerHTML=items.map(x=>`<li>${x}</li>`).join("")}\nfunction latency(){const r=rows(),labs=r.map(label);grouped("chartLatencyPercentiles",labs,[{label:"P50",data:r.map(x=>x.mean_window_p50_ms_mean),color:"#10b981"},{label:"P95",data:r.map(x=>x.mean_window_p95_ms_mean),color:"#3b82f6"},{label:"P99",data:r.map(x=>x.mean_window_p99_ms_mean),color:"#ef4444"}],"ms");grouped("chartThroughput",labs,[{label:"Throughput",data:r.map(x=>x.throughput_rps_mean),color:"#10b981"},{label:"Offered",data:r.map(x=>x.offered_rps_mean),color:"#94a3b8"}],"req/s");const rr=RUNS.filter(x=>x.scenario_family===fam()),reps=[...new Set(rr.map(x=>x.repeat_index).filter(x=>x!=null))].sort((a,b)=>a-b),vs=[...new Set(rr.map(x=>x.architecture_variant))].sort((a,b)=>ORDER.indexOf(a)-ORDER.indexOf(b));line("chartRepeatTimeline",reps.map(x=>"run"+String(x).padStart(2,"0")),vs.map((v,j)=>({label:(rr.find(x=>x.architecture_variant===v)||{variant_label:v}).variant_label,color:COLORS[j%COLORS.length],data:reps.map(rep=>{const x=rr.find(z=>z.architecture_variant===v&&z.repeat_index===rep);return x?x.mean_window_p95_ms:null})})),"P95 ms")}\nfunction balance(){const r=rows(),labs=r.map(label);stacked("chartServerShare",labs,[{label:"Server A",data:r.map(x=>x.server_a_share_pct_mean),color:"#3b82f6"},{label:"Server B",data:r.map(x=>x.server_b_share_pct_mean),color:"#10b981"},{label:"Server C",data:r.map(x=>x.server_c_share_pct_mean),color:"#f59e0b"}]);grouped("chartServerRps",labs,[{label:"Server A",data:r.map(x=>x.throughput_rps_mean==null||x.server_a_share_pct_mean==null?null:x.throughput_rps_mean*x.server_a_share_pct_mean/100),color:"#3b82f6"},{label:"Server B",data:r.map(x=>x.throughput_rps_mean==null||x.server_b_share_pct_mean==null?null:x.throughput_rps_mean*x.server_b_share_pct_mean/100),color:"#10b981"},{label:"Server C",data:r.map(x=>x.throughput_rps_mean==null||x.server_c_share_pct_mean==null?null:x.throughput_rps_mean*x.server_c_share_pct_mean/100),color:"#f59e0b"}],"req/s")}\nfunction resources(){const r=rows(),labs=r.map(label);grouped("chartResources",labs,[{label:"CPU %",data:r.map(x=>x.cpu_pct_mean),color:"#ec4899"},{label:"RAM %",data:r.map(x=>x.ram_pct_mean),color:"#8b5cf6"}],"%");grouped("chartSlaCompliance",labs,[{label:"SLA Compliance",data:r.map(x=>x.sla_compliance_rate_pct_mean),color:"#10b981"}],"%",100)}\nfunction dynamic(){const pr=PHASES.filter(x=>x.scenario_family===fam());if(!pr.length){["chartDynamicThroughput","chartDynamicP95"].forEach(id=>{const s=setup(id);if(s){s.ctx.fillStyle=theme().muted;s.ctx.font="14px system-ui";s.ctx.textAlign="center";s.ctx.fillText("Scenario này không có phase động",s.w/2,s.h/2)}});table("dynamicTable",["Variant","Phân tích","Giá trị","Chi tiết"],[]);return}const idx=[...new Set(pr.map(x=>x.phase_index))].sort((a,b)=>a-b),labs=idx.map(i=>{const x=pr.find(z=>z.phase_index===i);return x?`${x.phase} (${num(x.target_rps_mean,0)} RPS)`:`Phase ${i}`}),vs=[...new Set(pr.map(x=>x.architecture_variant))].sort((a,b)=>ORDER.indexOf(a)-ORDER.indexOf(b));line("chartDynamicThroughput",labs,vs.map((v,j)=>({label:(pr.find(x=>x.architecture_variant===v)||{variant_label:v}).variant_label,color:COLORS[j%COLORS.length],data:idx.map(pi=>{const x=pr.find(z=>z.architecture_variant===v&&z.phase_index===pi);return x?x.throughput_rps_mean:null})})),"req/s");line("chartDynamicP95",labs,vs.map((v,j)=>({label:(pr.find(x=>x.architecture_variant===v)||{variant_label:v}).variant_label,color:COLORS[j%COLORS.length],data:idx.map(pi=>{const x=pr.find(z=>z.architecture_variant===v&&z.phase_index===pi);return x?x.mean_window_p95_ms_mean:null})})),"ms");const rs=[];RAMP.filter(x=>x.scenario_family===fam()).forEach(x=>rs.push([esc(x.variant_label),"Ramp saturation",num(x.heuristic_saturation_rps,2," RPS"),esc(x.trigger||"None")]));BURST.filter(x=>x.scenario_family===fam()).forEach(x=>rs.push([esc(x.variant_label),"Burst recovery",num(x.recovery_vs_base_ratio,3),x.recovered_within_20pct_of_base==null?"None":String(x.recovered_within_20pct_of_base)]));table("dynamicTable",["Variant","Phân tích","Giá trị","Chi tiết"],rs)}\nfunction render(){renderSummary();renderOverview();insights();latency();balance();resources();dynamic()}\nfunction redraw(){renderOverview();latency();balance();resources();dynamic()}\nlet rt=null;addEventListener("resize",()=>{clearTimeout(rt);rt=setTimeout(redraw,130)});\n\nfunction initSampleFilters(){const rr=RAW.filter(x=>x.scenario_family===fam()),vs=[...new Set(rr.map(x=>x.architecture_variant))].sort((a,b)=>ORDER.indexOf(a)-ORDER.indexOf(b)),ps=[...new Set(rr.map(x=>x.phase).filter(Boolean))].sort(),v=document.getElementById("sampleVariant"),p=document.getElementById("samplePhase");v.innerHTML=\'<option value="">Tất cả</option>\'+vs.map(x=>`<option value="${esc(x)}">${esc((rr.find(z=>z.architecture_variant===x)||{variant_label:x}).variant_label)}</option>`).join("");p.innerHTML=\'<option value="">Tất cả</option>\'+ps.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join("")}\nfunction filtered(){const v=document.getElementById("sampleVariant").value,p=document.getElementById("samplePhase").value,q=document.getElementById("sampleSearch").value.trim().toLowerCase();return RAW.filter(x=>x.scenario_family===fam()&&(!v||x.architecture_variant===v)&&(!p||x.phase===p)&&(!q||`${x.run_id} ${x.phase} ${x.variant_label} ${x.scenario_id}`.toLowerCase().includes(q)))}\nfunction resetSamples(){samplePage=1;renderSamples()}\nfunction changeSamplePage(d){const a=filtered(),sz=Number(document.getElementById("samplePageSize").value)||50,m=Math.max(1,Math.ceil(a.length/sz));samplePage=Math.min(m,Math.max(1,samplePage+d));renderSamples()}\nfunction renderSamples(){const all=filtered(),sz=Number(document.getElementById("samplePageSize").value)||50,m=Math.max(1,Math.ceil(all.length/sz));if(samplePage>m)samplePage=m;const st=(samplePage-1)*sz,rr=all.slice(st,st+sz);table("samplesTable",["#","Repeat","Phase","Variant","Target","Actual","Throughput","Avg Latency","P95","P99","Server A/B/C","Imbalance","CPU","SLA"],rr.map((x,i)=>[`<span class="mono">${x.sample_index??st+i+1}</span>`,x.repeat_index??"None",esc(x.phase),`<strong>${esc(x.variant_label)}</strong>`,num(x.target_rps,1),num(x.actual_rps,2),`<strong>${num(x.throughput_rps,2)}</strong>`,num(x.avg_latency_ms,1," ms"),`<strong style="color:var(--primary-light)">${num(x.p95_latency_ms,1," ms")}</strong>`,num(x.p99_latency_ms,1," ms"),`<span class="mono">${num(x.server_a_rps,1)} / ${num(x.server_b_rps,1)} / ${num(x.server_c_rps,1)}</span>`,num(x.request_imbalance_pct,1,"%"),num(x.system_cpu_avg_pct,1,"%"),x.sla_pass===true?\'<span class="badge-status badge-pass">PASS</span>\':x.sla_pass===false?\'<span class="badge-status badge-fail">FAIL</span>\':\'<span class="badge-status badge-none">None</span>\']));document.getElementById("samplePagerInfo").textContent=`${all.length.toLocaleString()} rows • Trang ${samplePage}/${m} • ${all.length?st+1:0}–${Math.min(st+sz,all.length)}`}\nfunction downloadScenarioCsv(){const r=rows(),keys=["scenario_family","architecture_variant","variant_label","observed_runs","repeat_coverage_pct","throughput_rps_mean","throughput_rps_std","avg_latency_ms_mean","mean_window_p95_ms_mean","mean_window_p95_ms_std","error_rate_pct_mean","load_achievement_pct_mean","overall_request_imbalance_pct_mean","cpu_pct_mean","ram_pct_mean","sla_compliance_rate_pct_mean","data_status"],q=v=>`"${String(v??"None").replaceAll(\'"\',\'""\')}"`,csv=[keys.join(","),...r.map(x=>keys.map(k=>q(x[k])).join(","))].join("\\r\\n"),b=new Blob(["\\ufeff"+csv],{type:"text/csv;charset=utf-8"}),a=document.createElement("a");a.href=URL.createObjectURL(b);a.download=`${fam()}_summary.csv`;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000)}\naddEventListener("DOMContentLoaded",()=>{initScenario();header();render();initSampleFilters();renderSamples()});\n'
        replacements = {
            "__SOURCE_ROWS__": str(self.metadata["source_rows"]),
            "__INPUT_FILE__": html.escape(self.input_path.name),
            "__RUN_COUNT__": str(self.metadata["run_count"]),
            "__FAMILY_COUNT__": str(self.metadata["scenario_family_count"]),
            "__DATASET_STATE__": "PARTIAL" if self.metadata["dataset_partial"] else "COMPLETE",
            "__AI_STATE__": "DEPLOYED" if self.metadata["ai_deployed"] else "None / not_deployed",
            "__EVALUATED_AT__": html.escape(self.metadata["evaluated_at"]),
            "__WARNINGS__": warning_html,
        }
        for token, value in replacements.items():
            body = body.replace(token, value)
        js = js.replace("__SCENARIO_JSON__", scenario_json).replace("__RUN_JSON__", run_json).replace("__PHASE_JSON__", phase_json).replace("__RAMP_JSON__", ramp_json).replace("__BURST_JSON__", burst_json).replace("__RAW_JSON__", raw_json).replace("__DEFAULT_FAMILY_JSON__", json.dumps(default_family, ensure_ascii=False))
        html_doc = "<!DOCTYPE html><html lang=\"vi\"><head><meta charset=\"UTF-8\"><meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\"><meta name=\"offline-dashboard\" content=\"true\"><title>" + html.escape(self.title) + "</title><style>" + css + "</style></head><body>" + body + "<script>" + js + "</script></body></html>"
        (self.output_dir / "benchmark_evaluation_report.html").write_text(html_doc, encoding="utf-8")
    def generate_all(self):
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.generate_csv_reports()
        self.generate_json_report()
        self.generate_markdown_report()
        self.generate_html_report()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description=(
            "Benchmark evaluator V2: window -> run -> scenario/repeat -> architecture; "
            "Steady/Ramp/Burst/Wave/Stress aware; AI missing metrics remain None."
        )
    )
    parser.add_argument("-i", "--input", type=Path, default=None,
                        help="Benchmark CSV. Default: auto-detect under results/.")
    parser.add_argument("-o", "--output-dir", type=Path, default=None,
                        help="Output directory. Default: results/evaluation_v2")
    parser.add_argument("--scenarios-file", type=Path, default=None,
                        help="Optional scenarios.txt to determine expected repeat counts.")
    parser.add_argument("--title", default="Cloud Orchestrator Benchmark Evaluation — V2")
    args = parser.parse_args()

    project_root = Path(__file__).resolve().parents[1]

    input_path = args.input
    if input_path is None:
        input_path = find_default_input_file(project_root)
    elif not input_path.is_absolute():
        input_path = project_root / input_path

    output_dir = args.output_dir
    if output_dir is None:
        output_dir = project_root / "results" / "evaluation_v2"
    elif not output_dir.is_absolute():
        output_dir = project_root / output_dir

    scenario_file = args.scenarios_file
    if scenario_file is None:
        candidate = project_root / "utils" / "scenarios.txt"
        scenario_file = candidate if candidate.is_file() else None
    elif not scenario_file.is_absolute():
        scenario_file = project_root / scenario_file

    print("=" * 72)
    print("[+] Cloud Performance Benchmark Evaluation Tool — V2")
    print(f"[-] Input:           {input_path}")
    print(f"[-] Output:          {output_dir}")
    print(f"[-] Scenarios file:  {scenario_file or 'None'}")
    print("=" * 72)

    evaluator = BenchmarkEvaluatorV2(
        input_path=input_path,
        output_dir=output_dir,
        title=args.title,
        scenario_file=scenario_file,
    )

    print("[1/4] Reading and validating raw benchmark windows...")
    evaluator.load_data()

    print("[2/4] Building run, phase, scenario and architecture summaries...")
    evaluator.evaluate()

    print("[3/4] Generating HTML / Markdown / CSV / JSON reports...")
    evaluator.generate_all()

    print("[4/4] Completed.")
    print(f"  Raw windows:       {evaluator.metadata['source_rows']}")
    print(f"  Observed runs:     {evaluator.metadata['run_count']}")
    print(f"  Scenario families: {evaluator.metadata['scenario_family_count']}")
    print(f"  Partial dataset:   {evaluator.metadata['dataset_partial']}")
    print(f"  AI deployed:       {evaluator.metadata['ai_deployed']}")
    print("  Files:")
    for name in [
        "benchmark_evaluation_report.html",
        "benchmark_evaluation_report.md",
        "benchmark_evaluation.json",
        "benchmark_run_summary.csv",
        "benchmark_scenario_summary.csv",
        "benchmark_phase_summary.csv",
        "benchmark_architecture_summary.csv",
        "benchmark_summary.csv",
    ]:
        print(f"    - {output_dir / name}")
    print("=" * 72)


if __name__ == "__main__":
    main()
