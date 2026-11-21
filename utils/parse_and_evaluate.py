#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read ONE benchmark CSV, output SIX average-metrics tables.

Each row = architecture x workload (e.g. RR-Low, ALB-MTT-Failure).
Each run is summarized from its 1-second windows first; the reported values
are then averaged across independent runs, giving each run equal weight.

Python 3.9+, standard library only.

Usage:
    python parse_metrics_groups.py results_benchmark.csv
    python parse_metrics_groups.py results_benchmark.csv -o metrics_summary
"""
from __future__ import annotations

import argparse
import csv
import html
import math
import re
from collections import defaultdict
from pathlib import Path
from statistics import fmean, pstdev
from typing import Any

if __package__:
    from .scoring import RECOVERY_PENALTY_MS
else:
    from scoring import RECOVERY_PENALTY_MS

ARCH_ORDER = ["RR", "R", "LC", "LRT", "WRR", "NginX", "HAProxy", "ALB-MTT"]
LOAD_ORDER = ["Low", "Medium", "High", "Burst", "Ramp-up", "Failure"]
NA = "N/A"

# CSV column headers are deliberately explicit: each metric group = one table.
GROUPS = {
    "01_Service": [
        ("TP_req_s", "Throughput (req/s)"),
        ("L_avg_ms", "L_avg (ms)"),
        ("P95_window_avg_ms", "P95 TB cửa sổ (ms)"),
        ("P99_window_avg_ms", "P99 TB cửa sổ (ms)"),
        ("ER_pct", "ER (%)"),
        ("SPR_pct", "SPR (%)"),
    ],
    "02_Load": [
        # Per-backend columns inserted dynamically.
        ("LI_CV_window_avg", "LI CV TB cửa sổ"),
    ],
    "03_Adaptation": [
        ("AT_ms", "AT (ms)"),
        ("RT_ms", "RT (ms)"),
        ("AT_valid_runs", "AT_valid_runs"),
        ("RT_valid_runs", "RT_valid_runs"),
        ("RT_with_penalty_ms", "RT_with_penalty_ms"),
        ("RT_imputed_runs", "RT_imputed_runs"),
    ],
    "04_Resources": [
        # Per-backend columns inserted dynamically.
    ],
    "05_Experiment": [
        ("N_backend", "N_backend"),
        ("T_s", "T trung bình mỗi lần chạy (s)"),
        ("N_planned", "N_planned TB/lần chạy"),
        ("N_sent", "N_sent TB/lần chạy"),
        ("N_success", "N_success TB/lần chạy"),
        ("N_failed", "N_failed TB/lần chạy"),
        ("N_completed", "N_completed TB/lần chạy"),
        ("N_unresolved", "N_unresolved TB/lần chạy"),
        ("N_skipped", "N_skipped TB/lần chạy"),
        ("N_SLA_evaluated", "N_SLA_evaluated TB/lần chạy"),
        ("N_SLA_pass", "N_SLA_pass TB/lần chạy"),
    ],
    "06_Consistency": [
        ("Completion_rate_pct", "Completion Rate (%)"),
        ("Success_rate_pct", "Success Rate (%)"),
        ("ER_pct", "ER (%)"),
        ("Unresolved_rate_pct", "Unresolved Rate (%)"),
        ("Check_planned", "N_planned = N_sent + N_skipped"),
        ("Check_sent", "N_sent = N_success + N_failed + N_unresolved"),
        ("Check_completed", "N_completed = N_success + N_failed"),
    ],
}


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

    # These are event measurements. No observed event => N/A, never 0.
    out["AT_ms"] = mean_defined([number(r.get("adaptation_time_ms")) for r in rows])
    out["RT_ms"] = mean_defined([number(r.get("recovery_time_ms")) for r in rows])
    out["AT_valid_runs"] = int(out["AT_ms"] is not None)
    out["RT_valid_runs"] = int(out["RT_ms"] is not None)
    arch, workload = row_label(rows[0])
    eligible = workload == "Failure" and arch != "ALB-MTT"
    out["RT_imputed_runs"] = int(out["RT_ms"] is None) if eligible else None
    out["RT_with_penalty_ms"] = (
        (RECOVERY_PENALTY_MS if out["RT_ms"] is None else out["RT_ms"]) if eligible else None
    )

    out["Check_planned"] = expected_identity(
        out["N_planned"], add_defined(out["N_sent"], out["N_skipped"]))
    out["Check_sent"] = expected_identity(
        out["N_sent"], add_defined(out["N_success"], out["N_failed"], out["N_unresolved"]))
    out["Check_completed"] = expected_identity(
        out["N_completed"], add_defined(out["N_success"], out["N_failed"]))
    return out


def check_status(values: list[bool | None]) -> str:
    valid = [v for v in values if v is not None]
    if not valid:
        return NA
    passed = sum(1 for x in valid if x)
    return f"{'PASS' if passed == len(valid) and len(valid) == len(values) else 'FAIL'} ({passed}/{len(values)})"


def compact(value: float | str | None) -> str:
    if value is None:
        return NA
    if isinstance(value, str):
        return value
    if not math.isfinite(value):
        return NA
    # Keep readable precision without destroying small nonzero values.
    return f"{value:.3f}"


def columns_for_group(group_name: str, backends: list[str]) -> list[tuple[str, str]]:
    if group_name == "02_Load":
        return ([ (f"RSpB_{b}_pct", f"RSpB {b} (%)") for b in backends]
                + GROUPS[group_name]
                + [(f"ARpB_{b}_avg", f"ARpB {b} TB") for b in backends])
    if group_name == "04_Resources":
        return ([ (f"CPU_{b}_avg_pct", f"CPU {b} TB (%)") for b in backends]
                + [(f"RAM_{b}_avg_mb", f"RAM {b} TB (MB)") for b in backends]
                + [(f"RAM_{b}_max_mb", f"RAM {b} peak TB (MB)") for b in backends])
    return GROUPS[group_name]


def build_summary(rows: list[dict], backends: list[str]) -> list[dict]:
    by_run: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for row in rows:
        arch, load = row_label(row)
        # Avoid accidentally collapsing different repeats into the same run.
        rid = str(row.get("run_id") or "").strip()
        if not rid:
            rid = f"{row.get('scenario_id', '')}::repeat={row.get('repeat_index', '1')}"
        by_run[(arch, load, rid)].append(row)

    by_group: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for (arch, load, _rid), run_rows in by_run.items():
        by_group[(arch, load)].append(summarize_run(run_rows, backends))

    summary = []
    for (arch, load), runs in sorted(by_group.items(), key=lambda item: (
        ARCH_ORDER.index(item[0][0]) if item[0][0] in ARCH_ORDER else 999,
        LOAD_ORDER.index(item[0][1]) if item[0][1] in LOAD_ORDER else 999,
        item[0][0], item[0][1]
    )):
        item: dict[str, Any] = {"Kiến trúc - mức tải": f"{arch}-{load}", "Số lần chạy": len(runs), "_workload": load}
        for group_name in GROUPS:
            for field, _title in columns_for_group(group_name, backends):
                values = [r[field] for r in runs]
                if field.startswith("Check_"):
                    item[field] = check_status(values)
                elif field in {"AT_valid_runs", "RT_valid_runs", "RT_imputed_runs"}:
                    item[field] = str(sum(values)) if all(v is not None for v in values) else None
                else:
                    item[field] = mean_defined(values)
        summary.append(item)
    return summary


def export_csvs(outdir: Path, summary: list[dict], backends: list[str]) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    for group_name in GROUPS:
        cols = columns_for_group(group_name, backends)
        path = outdir / f"{group_name}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["Kiến trúc - mức tải", "Số lần chạy"] + [title for _, title in cols])
            for item in summary:
                writer.writerow([item["Kiến trúc - mức tải"], item["Số lần chạy"]]
                                + [compact(item[field]) for field, _ in cols])
        print(f"  {path}")


def export_html(outdir: Path, summary: list[dict], backends: list[str], input_name: str) -> None:
    group_labels = {
        "01_Service": "1. HIỆU NĂNG VÀ ĐỘ TIN CẬY CỦA DỊCH VỤ",
        "02_Load": "2. PHÂN PHỐI TẢI",
        "03_Adaptation": "3. KHẢ NĂNG THÍCH NGHI",
        "04_Resources": "4. CHI PHÍ TÀI NGUYÊN",
        "05_Experiment": "5. ĐỘ TIN CẬY THÍ NGHIỆM",
        "06_Consistency": "6. KIỂM TRA TÍNH NHẤT QUÁN",
    }
    parts = ["""<!doctype html><html lang="vi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Benchmark Metrics Summary</title>
<style>
:root{color-scheme:light;font-family:Arial,system-ui,sans-serif}
body{margin:24px;color:#172334;background:#f5f7fa}
h1{font-size:24px;margin:0 0 10px}p{color:#465466;line-height:1.55}
section{background:white;padding:16px;border-radius:10px;margin:24px 0;box-shadow:0 1px 5px #0001}
h2{font-size:17px;margin:0 0 16px}
.scroll{overflow-x:auto;max-height:720px}table{border-collapse:separate;border-spacing:0;width:100%;font-size:13px}
th,td{padding:9px 12px;border-bottom:1px solid #e6e9ee;text-align:right;white-space:nowrap}
th{position:sticky;top:0;background:#e9eef7;color:#273b5d;font-weight:700;z-index:2}
tr:nth-child(even) td{background:#fafbfc}td:first-child,th:first-child{text-align:left;position:sticky;left:0;z-index:1;background:#fff;font-weight:bold}
th:first-child{z-index:3;background:#e9eef7}
input[type="search"]{padding:10px;border:1px solid #bec9d6;border-radius:6px;max-width:420px;width:95%;font-size:14px}
.filters{background:#fff;padding:14px 18px;border-radius:10px;margin:18px 0;box-shadow:0 1px 5px #0001}
.filters .load-list{display:flex;flex-wrap:wrap;gap:10px 16px;margin:10px 0}
.filters .load-option{display:inline-flex;align-items:center;gap:6px;padding:7px 11px;border:1px solid #d6deea;border-radius:7px;cursor:pointer;user-select:none}
.filters .load-option:has(input:checked){background:#eaf1ff;border-color:#668ed2;color:#153c7a}
.filters .load-option input{width:auto;margin:0;accent-color:#2456a5}
.filters button{padding:7px 12px;border-radius:6px;border:1px solid #9bb0ce;background:white;cursor:pointer;color:#2456a5}
.filters button:hover{background:#eaf1ff}
.row-count{font-size:12px;color:#576b84;font-weight:normal;margin-left:10px}
tr[hidden]{display:none!important}
small{color:#596b80}nav a{display:inline-block;margin:6px 14px 6px 0;color:#2456a5}
</style></head><body>"""]
    parts += ["<h1>Bảng tổng hợp metrics benchmark</h1>",
              f"<p>Nguồn dữ liệu: <strong>{html.escape(input_name)}</strong> (chỉ 1 CSV). "
              "Mỗi hàng = kiến trúc × mức tải. Mỗi giá trị = trung bình các lần chạy độc lập.</p>",
              "<p><strong>Lưu ý:</strong> P95/P99 trong file nguồn được đo theo cửa sổ; "
              "bảng trình bày trung bình P95/P99 cửa sổ, không phải phân vị chính xác của toàn bộ request. "
              "AT/RT không có sự kiện đo được sẽ là N/A.</p>",
              '<div class="filters"><label for="search"><strong>Tìm kiến trúc / mức tải:</strong></label> '
              '<input id="search" type="search" placeholder="VD: ALB-MTT-High" oninput="applyFilters()">',
              '<p><strong>Lọc mức tải (chọn nhiều):</strong> Không chọn mức tải nào = hiển thị tất cả.</p>',
              '<div class="load-list" id="loadFilters">'
              + "".join(
                  f'<label class="load-option"><input type="checkbox" class="load-filter" '
                  f'value="{html.escape(load, quote=True)}" onchange="applyFilters()">'
                  f'{html.escape(load)}</label>'
                  for load in (list(LOAD_ORDER) + sorted({r["_workload"] for r in summary} - set(LOAD_ORDER)))
                  if any(r["_workload"] == load for r in summary)
              )
              + '</div><button type="button" onclick="clearLoadFilters()">Bỏ lọc mức tải</button></div>',
              "<nav>" + "".join(f'<a href="#{g}">{html.escape(label)}</a>'
                                      for g, label in group_labels.items()) + "</nav>"]
    for group_name, title in group_labels.items():
        cols = columns_for_group(group_name, backends)
        parts.append(f'<section class="metrics-group" id="{group_name}"><h2>{html.escape(title)}'
                     f'<span class="row-count"></span></h2><div class="scroll"><table>')
        headers = ["Kiến trúc - mức tải", "Số lần chạy"] + [title for _, title in cols]
        parts.append("<thead><tr>" + "".join(f"<th>{html.escape(h)}</th>" for h in headers) + "</tr></thead><tbody>")
        for item in summary:
            cells = [item["Kiến trúc - mức tải"], str(item["Số lần chạy"])]
            cells += [compact(item[field]) for field, _ in cols]
            parts.append(
                f'<tr data-workload="{html.escape(item["_workload"], quote=True)}">'
                + "".join(f"<td>{html.escape(value)}</td>" for value in cells)
                + "</tr>"
            )
        parts.append("</tbody></table></div></section>")
    parts.append("""<script>
function applyFilters() {
  const search = document.getElementById('search').value.toLocaleLowerCase().trim();
  const selectedLoads = new Set(
    [...document.querySelectorAll('.load-filter:checked')].map(input => input.value)
  );
  for (const section of document.querySelectorAll('.metrics-group')) {
    let visible = 0;
    const rows = section.querySelectorAll('tbody tr');
    for (const row of rows) {
      const matchLoad = selectedLoads.size === 0 || selectedLoads.has(row.dataset.workload);
      const matchSearch = row.cells[0].textContent.toLocaleLowerCase().includes(search);
      row.hidden = !(matchLoad && matchSearch);
      if (!row.hidden) visible++;
    }
    section.querySelector('.row-count').textContent = `(${visible}/${rows.length} dòng)`;
  }
}
function clearLoadFilters() {
  for (const checkbox of document.querySelectorAll('.load-filter')) checkbox.checked = false;
  applyFilters();
}
document.addEventListener('DOMContentLoaded', applyFilters);
</script></body></html>""")
    path = outdir / "metrics_summary.html"
    path.write_text("\n".join(parts), encoding="utf-8")
    print(f"  {path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse ONE benchmark CSV into 6 average-metrics tables")
    parser.add_argument("input", type=Path, nargs="?", default=Path("results/results_benchmark.csv"),
                        help="Đường dẫn đến DUY NHẤT 1 file results_benchmark.csv")
    parser.add_argument("-o", "--output", type=Path, default=Path("results/evaluation"),
                        help="Thư mục lưu 6 bảng CSV và 1 báo cáo HTML")
    args = parser.parse_args()

    with args.input.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        fieldnames = reader.fieldnames or []
        required = {"architecture_variant", "workload", "scenario_id", "window_sec", "n_sent", "n_success"}
        missing = sorted(required - set(fieldnames))
        if missing:
            raise ValueError(f"CSV thiếu các cột bắt buộc: {', '.join(missing)}")
        backends = backend_list(fieldnames)
        rows = list(reader)
    if not rows:
        raise ValueError("CSV không chứa dòng dữ liệu")

    summary = build_summary(rows, backends)
    print(f"Đã đọc {len(rows)} cửa sổ đo; tổng hợp thành {len(summary)} hàng kiến trúc-mức tải.")
    print(f"Đang xuất 6 bảng tại {args.output}:")
    export_csvs(args.output, summary, backends)
    export_html(args.output, summary, backends, args.input.name)
    print("Hoàn tất. Mở metrics_summary.html để xem cả 6 bảng.")


if __name__ == "__main__":
    main()
