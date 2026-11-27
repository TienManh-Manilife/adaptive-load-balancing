#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Aggregate benchmark CSV and export 14 LaTeX longtables in four TXT files.
Each run has equal weight. Python 3.10+, standard library only.

python utils/parse_and_evaluate.py results/benchmark/results_benchmark.csv -o results/evaluation
"""
from __future__ import annotations
import argparse
import csv
import math
import re
from collections import defaultdict
from pathlib import Path
from statistics import fmean, pstdev
from typing import Any
ARCH_ORDER = ["RR", "R", "LC", "LRT", "WRR", "NginX", "HAProxy", "ALB-MTT"]
LOAD_ORDER = ["Low", "Medium", "High", "Burst", "Ramp-up", "Failure"]
def number(value: Any) -> float | None:
    if value is None or str(value).strip().lower() in {"", "n/a", "na", "none", "null", "nan", "inf", "-inf"}:
        return None
    try:
        result = float(str(value).strip())
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def first_number(row: dict, *fields: str) -> float | None:
    for field in fields:
        x = number(row.get(field))
        if x is not None:
            return x
    return None


def sum_column(rows: list[dict], *fields: str) -> float | None:
    """Sum counts across windows; missing count in ANY window => N/A."""
    values = [first_number(row, *fields) for row in rows]
    if any(value is None for value in values):
        return None
    return sum(values)


def mean_defined(values: list[float | None]) -> float | None:
    valid = [v for v in values if v is not None and math.isfinite(v)]
    return fmean(valid) if valid else None


def weighted_mean(pairs: list[tuple[float | None, float | None]]) -> float | None:
    valid = [(v, w) for v, w in pairs if v is not None and w is not None and w > 0]
    denominator = sum(w for _, w in valid)
    return sum(v * w for v, w in valid) / denominator if denominator > 0 else None


def percentage(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or denominator is None or denominator <= 0:
        return None
    return numerator / denominator * 100


def normalized_workload(row: dict) -> str:
    # In the uploaded CSV, failure scenarios have workload == 'Low'.
    sid = str(row.get("scenario_id", "")).lower()
    if sid.endswith("_failure") or sid.endswith("-failure"):
        return "Failure"
    return str(row.get("workload", "Unknown")).strip() or "Unknown"


def expected_identity(a: float | None, b: float | None) -> bool | None:
    if a is None or b is None:
        return None
    return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-7)


def add_defined(*values: float | None) -> float | None:
    return sum(values) if all(v is not None for v in values) else None


def backend_list(fieldnames: list[str]) -> list[str]:
    backends = {match.group(1).upper() for field in fieldnames
                if (match := re.fullmatch(r"server_([a-z])_request_count", field))}
    if not backends:
        raise ValueError("CSV thiếu cột server_a_request_count (hoặc các backend tương ứng).")
    return sorted(backends)


def row_label(row: dict) -> tuple[str, str]:
    arch = str(row.get("architecture_variant") or row.get("architecture") or "Unknown").strip()
    return arch, normalized_workload(row)


def summarize_run(rows: list[dict], backends: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    out["N_planned"] = sum_column(rows, "n_planned")
    out["N_sent"] = sum_column(rows, "n_sent", "total_requests")
    out["N_success"] = sum_column(rows, "n_success", "success_requests")
    out["N_failed"] = sum_column(rows, "n_failed", "failed_requests")
    out["N_completed"] = sum_column(rows, "n_completed")
    out["N_unresolved"] = sum_column(rows, "n_unresolved")
    out["N_skipped"] = sum_column(rows, "n_skipped")
    out["N_SLA_evaluated"] = sum_column(rows, "n_sla_evaluated")
    out["N_SLA_pass"] = sum_column(rows, "n_sla_pass")
    out["T_s"] = sum_column(rows, "window_sec")

    backend_ns = [number(r.get("n_backend")) for r in rows]
    out["N_backend"] = (backend_ns[0] if backend_ns and backend_ns[0] is not None
                        and all(x == backend_ns[0] for x in backend_ns) else None)

    n_success = out["N_success"]
    n_sent = out["N_sent"]
    n_failed = out["N_failed"]
    n_completed = out["N_completed"]
    n_unresolved = out["N_unresolved"]
    out["TP_req_s"] = (n_success / out["T_s"] if n_success is not None
                       and out["T_s"] is not None and out["T_s"] > 0 else None)

    # L_avg is exactly recoverable: each window average weighted by success count.
    success_windows = [(first_number(r, "n_success", "success_requests"),
                        number(r.get("avg_latency_ms"))) for r in rows]
    if n_success is not None and n_success > 0 and all(
        count is not None and (count == 0 or latency is not None)
        for count, latency in success_windows
    ):
        out["L_avg_ms"] = sum(count * (latency or 0)
                              for count, latency in success_windows) / n_success
    else:
        out["L_avg_ms"] = None

    # A percentile of pooled requests CANNOT be reconstructed from window p95/p99.
    # This is the average of each window's percentile, not pooled-request P95/P99.
    for metric in ("p95", "p99"):
        values = [number(r.get(f"{metric}_latency_ms")) for r in rows
                  if (first_number(r, "n_success", "success_requests") or 0) > 0]
        out[f"{metric.upper()}_window_avg_ms"] = mean_defined(values)

    out["ER_pct"] = percentage(n_failed, n_sent)
    out["SPR_pct"] = percentage(out["N_SLA_pass"], out["N_SLA_evaluated"])
    out["Completion_rate_pct"] = percentage(n_completed, n_sent)
    out["Success_rate_pct"] = percentage(n_success, n_sent)
    out["Unresolved_rate_pct"] = percentage(n_unresolved, n_sent)

    # RSpB: routed-request counts within each run (NOT successful-response shares).
    counts = {b: sum_column(rows, f"server_{b.lower()}_request_count") for b in backends}
    total_routed = add_defined(*counts.values())
    for b in backends:
        out[f"RSpB_{b}_pct"] = percentage(counts[b], total_routed)

    # LI uses the SAME routed-request counts for each backend in the SAME 1s window.
    # Average the per-window population CV; do not compute CV over all run totals.
    cv_samples = []
    for r in rows:
        values = [number(r.get(f"server_{b.lower()}_request_count")) for b in backends]
        if all(v is not None for v in values) and fmean(values) > 0:
            cv_samples.append((pstdev(values) / fmean(values), number(r.get("window_sec"))))
    out["LI_CV_window_avg"] = weighted_mean(cv_samples)

    # Time-series samples: average over time per run, then average across runs.
    for b in backends:
        prefix = f"server_{b.lower()}_"
        out[f"ARpB_{b}_avg"] = weighted_mean([
            (first_number(r, prefix + "active_requests_avg", prefix + "active_requests"),
             number(r.get("window_sec"))) for r in rows
        ])
        out[f"CPU_{b}_avg_pct"] = weighted_mean([
            (number(r.get(prefix + "cpu_pct")), number(r.get("window_sec"))) for r in rows
        ])
        out[f"RAM_{b}_avg_mb"] = weighted_mean([
            (first_number(r, prefix + "ram_avg_mb", prefix + "ram_mb"),
             number(r.get("window_sec"))) for r in rows
        ])
        peaks = [first_number(r, prefix + "ram_max_mb", prefix + "ram_mb") for r in rows]
        peaks = [v for v in peaks if v is not None]
        out[f"RAM_{b}_max_mb"] = max(peaks) if peaks else None

    out["Check_planned"] = expected_identity(
        out["N_planned"], add_defined(out["N_sent"], out["N_skipped"]))
    out["Check_sent"] = expected_identity(
        out["N_sent"], add_defined(out["N_success"], out["N_failed"], out["N_unresolved"]))
    out["Check_completed"] = expected_identity(
        out["N_completed"], add_defined(out["N_success"], out["N_failed"]))
    return out



# Only repair the specific unquoted missing-newline signature after notes.
# Validate the recovered ID against the next record's run_id. Other damage fails.
def read_rows(path, strict=False):
    rows, repaired = [], []
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f, strict=True)
        fields = next(reader, [])
        required = {"benchmark_id", "run_id", "repeat_index", "sample_index", "timestamp_utc",
                    "architecture_variant", "scenario_id", "workload", "window_sec",
                    "n_sent", "n_success", "n_failed", "n_planned", "n_skipped",
                    "n_completed", "n_unresolved", "n_sla_evaluated", "n_sla_pass",
                    "avg_latency_ms", "p95_latency_ms", "p99_latency_ms",
                    "n_backend"}
        missing = required - set(fields)
        if missing or len(set(fields)) != len(fields):
            raise ValueError(f"Invalid CSV header; missing={sorted(missing)} or duplicate fields")
        n = len(fields)
        for values in reader:
            if not values:
                continue
            if len(values) == n:
                rows.append(dict(zip(fields, values)))
                continue
            if not strict and fields[0] == "benchmark_id" and fields[-1] == "notes" and len(values) == 2*n-1:
                match = re.search(r"(bench_\d{8}T\d{6}_[0-9a-fA-F]+)$", values[n-1])
                if match:
                    left = values[:n-1] + [values[n-1][:match.start()]]
                    right = [match.group(1)] + values[n:]
                    d1, d2 = dict(zip(fields, left)), dict(zip(fields, right))
                    if all(d["run_id"].startswith(d["benchmark_id"]+"_") for d in (d1,d2)):
                        rows.extend([d1,d2]); repaired.append(reader.line_num); continue
            raise ValueError(f"CSV line {reader.line_num}: {len(values)} fields, expected {n}. Input unchanged.")
    if not rows:
        raise ValueError("Empty benchmark CSV")
    if repaired:
        print(f"WARNING: recovered joined records in memory at CSV lines {repaired}; input unchanged")
    return rows, backend_list(fields), repaired


def aggregate(rows, backends, batch_mode, expected_repeats):
    by_run = defaultdict(list)
    for r in rows:
        if not r["run_id"] or not r["benchmark_id"] or not all(row_label(r)):
            raise ValueError("Missing benchmark/run identity")
        by_run[(r["benchmark_id"], r["run_id"])].append(r)
    batches = defaultdict(lambda: defaultdict(list))
    for (bid, rid), rr in by_run.items():
        labels = {row_label(r) for r in rr}
        repeats = {r["repeat_index"] for r in rr}
        scenarios = {r["scenario_id"] for r in rr}
        if len(labels)!=1 or len(repeats)!=1 or len(scenarios)!=1:
            raise ValueError(f"Inconsistent identity in run {rid}")
        indices = [number(r["sample_index"]) for r in rr]
        if sorted(x for x in indices if x is not None) != list(range(1,len(rr)+1)):
            raise ValueError(f"Missing or duplicate sample_index in {rid}")
        for r in rr:
            if number(r["window_sec"]) is None or float(r["window_sec"]) <= 0:
                raise ValueError(f"Invalid duration in {rid}")
            counts = [number(r[k]) for k in ("n_planned","n_sent","n_skipped","n_success","n_failed","n_unresolved","n_completed","n_sla_evaluated","n_sla_pass")]
            if any(x is None or x < 0 or x != int(x) for x in counts):
                raise ValueError(f"Missing/invalid request counts in {rid}")
            p,s,sk,ok,fail,u,c,e,sp = counts
            if p != s+sk or s != ok+fail+u or c != ok+fail or sp>e or e>s:
                raise ValueError(f"Request identity violation in {rid}, sample {r['sample_index']}")
        batches[next(iter(labels))][bid].append(rr)
    selected, excluded = {}, []
    for label, choices in batches.items():
        order = sorted(choices, key=lambda b: min(r["timestamp_utc"] for rr in choices[b] for r in rr))
        if batch_mode == "all":
            selected[label] = [rr for b in order for rr in choices[b]]
        else:
            chosen = order[0 if batch_mode=="first" else -1]
            selected[label] = choices[chosen]
            for b in order:
                if b != chosen:
                    excluded.append((label,b,len(choices[b])))
        for b in order:
            ids = [rr[0]["repeat_index"] for rr in choices[b]]
            if len(ids)!=len(set(ids)):
                raise ValueError(f"Duplicate repeat_index for {label} in {b}")
        if len(selected[label]) != expected_repeats:
            print(f"WARNING: {label}: {len(selected[label])} runs (expected {expected_repeats})")
    for label,b,n in excluded:
        print(f"Excluded extra batch: {label} {b}, {n} runs")
    methods = [a for a in ARCH_ORDER if any(k[0]==a for k in selected)] + sorted({k[0] for k in selected}-set(ARCH_ORDER))
    loads = [a for a in LOAD_ORDER if any(k[1]==a for k in selected)] + sorted({k[1] for k in selected}-set(LOAD_ORDER))
    versions = sorted({r.get("controller_policy", "").strip() for rr in selected.values() for run in rr for r in run if row_label(r)[0]=="ALB-MTT" and r.get("controller_policy", "").strip().lower() not in {"", "n/a", "none"}})
    if len(versions)>1:
        raise ValueError(f"Mixed ALB-MTT versions in selected data: {versions}. Separate versions before comparison.")
    out, run_stats = {}, {}
    for key,runs in selected.items():
        stats = [summarize_run(rr,backends) for rr in runs]
        run_stats[key] = stats
        item = {"runs":len(stats)}
        for f in stats[0]:
            values = [s[f] for s in stats]
            if f.startswith("Check_"):
                item[f] = sum(v is True for v in values)
            else:
                item[f] = mean_defined(values)
        shares = [item[f"RSpB_{b}_pct"] for b in backends]
        item["RSpB_dev"] = mean_defined([abs(s-100/len(backends)) for s in shares]) if all(s is not None for s in shares) else None
        for prefix, suffix, name in [("ARpB_","_avg","ARpB"),("CPU_","_avg_pct","CPU"),("RAM_","_avg_mb","RAM"),("RAM_","_max_mb","RAM_peak")]:
            v = [item[prefix+b+suffix] for b in backends]
            item[name] = mean_defined(v) if all(x is not None for x in v) else None
        out[key] = item
    selected_rows = sum(len(rr) for runs in selected.values() for rr in runs)
    batch_ids = sorted({rr[0]["benchmark_id"] for runs in selected.values() for rr in runs})
    print(f"Selected {selected_rows}/{len(rows)} windows, {sum(len(r) for r in selected.values())}/{len(by_run)} runs, {len(batch_ids)} batches")
    return out,run_stats,methods,loads,versions,excluded,batch_ids,selected_rows


METRIC_GROUPS = {
    "01_Service.txt": [
        ("TP_req_s", "Thông lượng thành công (yêu cầu/giây)", -1, 2),
        ("L_avg_ms", "Độ trễ trung bình (ms)", 1, 2),
        ("P95_window_avg_ms", "P95 trung bình theo cửa sổ (ms)", 1, 2),
        ("P99_window_avg_ms", "P99 trung bình theo cửa sổ (ms)", 1, 2),
        ("ER_pct", "Tỷ lệ lỗi (\\%)", 1, 3),
        ("SPR_pct", "Tỷ lệ yêu cầu đạt chất lượng dịch vụ (\\%)", -1, 3),
    ],
    "02_Load.txt": [
        ("RSpB_dev", "Độ lệch tỷ trọng yêu cầu (điểm phần trăm)", 1, 3),
        ("LI_CV_window_avg", "Độ mất cân bằng tải theo hệ số biến thiên", 1, 3),
        ("ARpB", "Số yêu cầu đang xử lý trung bình mỗi máy chủ", 1, 3),
    ],
    "03_Resources.txt": [
        ("CPU", "Mức sử dụng CPU trung bình mỗi máy chủ (\\%)", 1, 2),
        ("RAM", "Mức sử dụng RAM trung bình mỗi máy chủ (MiB)", 1, 2),
    ],
    "04_Experiment.txt": [
        ("N_sent", "Số yêu cầu đã phát", -1, 1),
        ("N_failed", "Số yêu cầu thất bại", 1, 1),
        ("N_skipped", "Số thời điểm phát yêu cầu bị bỏ qua", 1, 1),
    ],
}


def latex_escape(value):
    mapping = {'\\': r'\textbackslash{}', '&': r'\&', '%': r'\%', '$': r'\$',
               '#': r'\#', '_': r'\_', '{': r'\{', '}': r'\}',
               '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'}
    return ''.join(mapping.get(c, c) for c in str(value))


def format_cell(value, decimals):
    if value is None or not math.isfinite(value):
        return r'\textit{N/A}'
    if abs(value) < 1e-12:
        value = 0.0
    return f'{value:.{decimals}f}'.replace('.', ',')


def latex_table(summary, methods, loads, key, caption, direction, decimals):
    # Compare methods within each workload (one column in the LaTeX table).
    # Compare the displayed precision, so visually equal cells always tie.
    def displayed_value(value):
        return float(format_cell(value, decimals).replace(',', '.'))
    extremes = {}
    for load in loads:
        values = [summary.get((a, load), {}).get(key) for a in methods]
        valid = [displayed_value(v) for v in values if v is not None and math.isfinite(v)]
        if len(valid) < 2:
            continue
        lo, hi = min(valid), max(valid)
        if lo == hi:
            continue  # All displayed valid values tie: no emphasis or color.
        extremes[load] = (lo, hi) if direction == 1 else (hi, lo)
    label = 'tab:m-' + key.replace('_', '-')
    header = ' & '.join([r'\textbf{Phương pháp}'] +
                        [r'\textbf{' + latex_escape(l) + '}' for l in loads]) + r' \\'
    lines = [r'\begingroup', r'\small', r'\setlength{\tabcolsep}{4pt}',
             r'\renewcommand{\arraystretch}{1.12}',
             r'\begin{longtable}{@{}l' + 'r'*len(loads) + '@{}}',
             r'\caption{' + caption  + " (Đen tốt nhất, đỏ tệ nhất)" + r'}\label{' + label + r'}\\',
             r'\toprule', header, r'\midrule', r'\endfirsthead',
             r'\toprule', header, r'\midrule', r'\endhead',
             r'\midrule', r'\endfoot', r'\bottomrule', r'\endlastfoot']
    for method in methods:
        cells = [latex_escape('Nginx' if method == 'NginX' else method)]
        for load in loads:
            value = summary.get((method, load), {}).get(key)
            cell = format_cell(value, decimals)
            if value is not None and math.isfinite(value) and load in extremes:
                best, worst = extremes[load]
                shown = displayed_value(value)
                if shown == best:
                    cell = r'\textbf{' + cell + '}'
                elif shown == worst:
                    cell = r'\textcolor{red}{' + cell + '}'
            cells.append(cell)
        lines.append(' & '.join(cells) + r' \\')
    lines.extend([r'\end{longtable}', r'\endgroup'])
    return '\n'.join(lines)


def main():
    p = argparse.ArgumentParser(description='Benchmark CSV -> 14 LaTeX tables in 4 TXT files')
    p.add_argument('input', nargs='?', type=Path, default=Path('results/benchmark/results_benchmark.csv'))
    p.add_argument('-o', '--output', type=Path, default=Path('results/evaluation'))
    p.add_argument('--batch', choices=['first', 'latest', 'all'], default='first')
    p.add_argument('--expected-repeats', type=int, default=3)
    p.add_argument('--strict-csv', action='store_true')
    args = p.parse_args()
    if args.expected_repeats < 1:
        p.error('expected-repeats >= 1')
    rows, backends, _ = read_rows(args.input, args.strict_csv)
    summary, _, methods, loads, versions, _, batches, _ = aggregate(
        rows, backends, args.batch, args.expected_repeats)
    if len(batches) > 1:
        print('WARNING: multiple benchmark batches; environment equivalence is not guaranteed')
    # Prepare all output before writing. Existing unrelated files are not deleted.
    outputs = {name: '\n\n'.join(latex_table(summary, methods, loads, *spec)
                               for spec in specs) + '\n'
               for name, specs in METRIC_GROUPS.items()}
    args.output.mkdir(parents=True, exist_ok=True)
    for name, content in outputs.items():
        path = args.output / name
        path.write_text(content, encoding='utf-8')
        print(path)
    print('Done: 14 tables in 4 TXT files; no PNG generated.')


if __name__ == '__main__':
    main()
