#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Read ONE benchmark CSV, output SIX average-metrics tables.

Each row = architecture x workload (e.g. RR-Low, ALB-MTT-Failure).
Each run is summarized from its 1-second windows first; the reported values
are then averaged across independent runs, giving each run equal weight.

Python 3.9+, standard library only.

Usage:
    python -m utils.parse_and_evaluate --dpi 300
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
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Rectangle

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


NAVY="#172b43"; MUTED="#526478"; TEAL="#137c80"; GREY="#edf1f5"
CMAP=LinearSegmentedColormap.from_list("rank",["#d3eee8","#ffffff","#f3d6c8"])
plt.rcParams.update({"font.family":"DejaVu Sans", "font.size":10, "axes.titlesize":12,
                     "axes.titleweight":"bold", "figure.facecolor":"white", "savefig.facecolor":"white"})


def ranks(values, direction):
    # Average ranks for ties, with tolerance for floating-point noise.
    result=np.full(len(values),np.nan); valid=[i for i,x in enumerate(values) if np.isfinite(x)]
    valid.sort(key=lambda i: direction*values[i]); j=0
    while j<len(valid):
        k=j+1
        while k<len(valid) and math.isclose(values[valid[j]],values[valid[k]],rel_tol=1e-9,abs_tol=1e-9): k+=1
        result[valid[j:k]]=(j+1+k)/2; j=k
    return result


def fmt(v, decimals=2):
    if v is None or not np.isfinite(v): return "—"
    if abs(v)<1e-12: v=0.0  # suppress floating-point noise in display only
    if v != 0 and abs(v)<10**(-decimals): return f"{v:.2g}"
    return f"{v:,.{decimals}f}"


def matrix(summary,methods,loads,key):
    return np.array([[np.nan if summary.get((a,l),{}).get(key) is None else summary[a,l][key] for l in loads] for a in methods],dtype=float)


def draw_matrix(ax,data,methods,loads,title,direction=0,decimals=2,labels=None):
    m,n=data.shape
    for j in range(n):
        rr=ranks(data[:,j],direction) if direction else np.full(m,np.nan)
        valid=np.isfinite(data[:,j]).sum()
        for i in range(m):
            v=data[i,j]
            color=GREY if not np.isfinite(v) else (CMAP((rr[i]-1)/max(1,valid-1)) if direction and valid>1 else "#f5f8fb")
            ax.add_patch(Rectangle((j-.5,i-.5),1,1,facecolor=color,edgecolor="white",linewidth=1.2))
            text=labels[i][j] if labels is not None else fmt(v,decimals)
            ax.text(j,i,text,ha="center",va="center",fontsize=8.4,color=NAVY if np.isfinite(v) else MUTED,fontweight="bold" if methods[i]=="ALB-MTT" else "normal")
    ax.set(xlim=(-.5,n-.5),ylim=(m-.5,-.5),xticks=range(n),yticks=range(m))
    ax.set_xticklabels(loads,fontsize=9,rotation=0 if n<=6 else 30,ha="center" if n<=6 else "right")
    ax.set_yticklabels(methods,fontsize=9)
    for t in ax.get_yticklabels():
        if t.get_text()=="ALB-MTT": t.set_color(TEAL);t.set_fontweight("bold")
    ax.tick_params(length=0,pad=5); ax.xaxis.tick_top()
    ax.set_title(title,loc="left",pad=12,color=NAVY,fontsize=11)
    for sp in ax.spines.values(): sp.set_visible(False)


def save(fig,path,dpi):
    fig.savefig(path,dpi=dpi,bbox_inches="tight",pad_inches=.18)
    plt.close(fig); print(f"  {path}")


def group_plot(out,name,title,subtitle,specs,summary,methods,loads,dpi,cols=2):
    nrows=math.ceil(len(specs)/cols)
    fig,axes=plt.subplots(nrows,cols,figsize=(8.0*cols,3.65*nrows+1.85),squeeze=False)
    fig.subplots_adjust(left=.085,right=.98,top=1-1.95/(3.65*nrows+1.85),bottom=.55/(3.65*nrows+1.85),wspace=.32,hspace=.55)
    fig.text(.045,.98,title,fontsize=21,fontweight="bold",color=NAVY,va="top")
    fig.text(.045,.98-.55/(3.65*nrows+1.85),subtitle,fontsize=10,color=MUTED,va="top")
    for ax,spec in zip(axes.flat,specs):
        key,label,direction,decimals=spec
        data=matrix(summary,methods,loads,key)
        draw_matrix(ax,data,methods,loads,label,direction,decimals)
    for ax in list(axes.flat)[len(specs):]: ax.axis("off")
    fig.text(.045,.018,"Xanh nhạt: thứ hạng tốt hơn trong cùng workload; cam nhạt: thấp hơn. Xám: N/A. Ô trung tính: không xếp hạng.",fontsize=9,color=MUTED)
    save(fig,out/name,dpi)


def load_plot(out,summary,methods,loads,backends,subtitle,dpi):
    specs=[("RSpB_dev","RSpB — Độ lệch TB so với chia đều (điểm %) ↓",1,3),
           ("LI_CV_window_avg","LI CV — TB cửa sổ ↓",1,3)]
    specs += [(f"ARpB_{b}_avg",f"ARpB {b} — Active requests TB",0,2) for b in backends]
    nrows=1+math.ceil(len(specs)/2)
    fig=plt.figure(figsize=(16,3.65*nrows+1.85))
    gs=fig.add_gridspec(nrows,2,left=.085,right=.98,top=.88,bottom=.055,wspace=.32,hspace=.65)
    fig.text(.045,.98,"02 / Phân phối tải",fontsize=21,fontweight="bold",color=NAVY,va="top")
    fig.text(.045,.945,subtitle,fontsize=10,color=MUTED,va="top")
    labels=[]
    valid=np.full((len(methods),len(loads)),np.nan)
    for i,a in enumerate(methods):
        cells=[]
        for j,l in enumerate(loads):
            item=summary.get((a,l),{})
            shares=[item.get(f"RSpB_{b}_pct") for b in backends]
            if all(v is not None and np.isfinite(v) for v in shares): valid[i,j]=1
            cells.append("-".join("—" if v is None or not np.isfinite(v) else f"{v:.2f}".replace(".",",") for v in shares))
        labels.append(cells)
    draw_matrix(fig.add_subplot(gs[0,:]),valid,methods,loads,"RSpB — Tỷ lệ request (%) theo thứ tự " + "–".join(backends),0,2,labels)
    for i,(key,label,direction,decimals) in enumerate(specs):
        draw_matrix(fig.add_subplot(gs[1+i//2,i%2]),matrix(summary,methods,loads,key),methods,loads,label,direction,decimals)
    fig.text(.045,.018,"RSpB: thứ tự backend, không xếp hạng từng tỷ lệ. Xanh: hạng tốt hơn; cam: hạng thấp hơn; xám: N/A.",fontsize=9,color=MUTED)
    save(fig,out/"02_Load.png",dpi)


def rank_plot(out,summary,methods,loads,dpi):
    metrics=[("TP_req_s","TP",-1), ("L_avg_ms","L_avg",1),("P95_window_avg_ms","P95",1),("P99_window_avg_ms","P99",1),("ER_pct","ER",1),("SPR_pct","SPR",-1),
             ("RSpB_dev","RSpB dev.",1),("LI_CV_window_avg","LI CV",1),("ARpB","ARpB",1),("CPU","CPU",1),("RAM","RAM",1),("N_sent","Sent",-1),("N_failed","Failed",1),("N_skipped","Skipped",1)]
    arr=np.full((len(methods),len(metrics)),np.nan); coverage=[]
    for j,(key,label,direction) in enumerate(metrics):
        data=matrix(summary,methods,loads,key)
        valid=[]
        for k,l in enumerate(loads):
            if not np.isfinite(data[:,k]).all(): continue
            valid.append(ranks(data[:,k],direction))
        if valid: arr[:,j]=np.mean(valid,axis=0)
        coverage.append(len(valid))
    fig,ax=plt.subplots(figsize=(17,5.7)); fig.subplots_adjust(left=.085,right=.985,top=.72,bottom=.18)
    fig.text(.045,.96,f"06 / Thứ hạng {len(metrics)} metrics",fontsize=22,fontweight="bold",color=NAVY,va="top")
    fig.text(.045,.89,"Hạng 1 tốt nhất • Trung bình thứ hạng theo workload • Đồng hạng dùng hạng trung bình",fontsize=11,color=MUTED)
    labels=[f"{label}\n[{n}/{len(loads)}]" for (key,label,_),n in zip(metrics,coverage)]
    draw_matrix(ax,arr,methods,labels,"Số workload so sánh được trong ngoặc vuông",1,2)
    fig.text(.045,.09,"RAM peak được trình bày ở bảng tài nguyên, không thêm vào bộ metric xếp hạng cũ.",fontsize=10,color=MUTED)
    fig.text(.045,.045,"RSpB dev.: lệch tuyệt đối TB so với 100/n backend. CPU/ARpB thấp không tự động đồng nghĩa hiệu suất cao. Không gộp thành hạng tổng tuyệt đối.",fontsize=10,color=MUTED)
    save(fig,out/"06_Metric_Ranks.png",dpi)
    # Equal weighting by comparable group, never by a missing event or invented penalty.
    group_names=["Dịch vụ", "Phân phối tải", "Tài nguyên", "Thực nghiệm"]
    sections=[range(0,6),range(6,9),range(9,11),range(11,14)]
    g=np.full((len(methods),len(group_names)),np.nan); used=[]
    for j,section in enumerate(sections):
        cols=[k for k in section if np.isfinite(arr[:,k]).all() and coverage[k]==len(loads)]
        if cols: g[:,j]=arr[:,cols].mean(axis=1); used.append(j)
    overall=g[:,used].mean(axis=1) if used else np.full(len(methods),np.nan)
    # An incomplete group is shown, not silently replaced by an artificial score.
    order=sorted(range(len(methods)),key=lambda i: overall[i] if np.isfinite(overall[i]) else math.inf)
    fig,ax=plt.subplots(figsize=(13,6.5)); fig.subplots_adjust(left=.14,right=.97,top=.72,bottom=.19)
    fig.text(.05,.96,"08 / Tổng hợp thứ hạng theo nhóm",fontsize=22,fontweight="bold",color=NAVY,va="top")
    fig.text(.05,.875,f"Trung bình hạng metric trong nhóm; các nhóm có dữ liệu so sánh được có trọng số bằng nhau ({len(used)}/4 nhóm).",fontsize=11,color=MUTED)
    table=np.column_stack([g,overall])[order]
    draw_matrix(ax,table,[methods[i] for i in order],group_names+["TB hạng"],"Thấp hơn tốt hơn — chỉ số mô tả, không phải Composite Score",1,2)
    fig.text(.05,.09,"Bốn nhóm có trọng số bằng nhau (25% mỗi nhóm nếu đủ dữ liệu).",fontsize=10,color=MUTED)
    fig.text(.05,.045,"Chỉ dùng metric đủ mọi workload áp dụng; CPU/ARpB và số đếm có thể tương quan với throughput. Không phải kiểm định thống kê.",fontsize=10,color=MUTED)
    save(fig,out/"08_Group_Ranks.png",dpi)


def high_plot(out,summary,run_stats,methods,dpi):
    specs=[("TP_req_s","Goodput (req/s)"),("L_avg_ms","Latency TB (ms)"),("P95_window_avg_ms","P95 TB cửa sổ (ms)"),("ER_pct","Error Rate (%)"),("SPR_pct","SLA Pass Rate (%)"),("N_skipped","Request bỏ lịch TB/run")]
    fig,axes=plt.subplots(2,3,figsize=(17,9)); fig.subplots_adjust(left=.075,right=.98,top=.84,bottom=.14,wspace=.34,hspace=.45)
    fig.text(.045,.96,"07 / Đối chứng tại High",fontsize=22,fontweight="bold",color=NAVY,va="top")
    fig.text(.045,.91,"Cột: trung bình các lượt chạy. Chấm: từng lượt chạy độc lập (không phải khoảng tin cậy).",color=MUTED,fontsize=11)
    for ax,(key,title) in zip(axes.flat,specs):
        y=np.array([summary.get((a,"High"),{}).get(key,np.nan) if summary.get((a,"High"),{}).get(key) is not None else np.nan for a in methods],dtype=float)
        x=np.arange(len(methods)); ax.bar(x,y,color=[TEAL if a=="ALB-MTT" else "#9aafc1" for a in methods],width=.68)
        for i,a in enumerate(methods):
            values=[s[key] for s in run_stats.get((a,"High"),[]) if s[key] is not None]
            if values: ax.scatter(np.full(len(values),i),values,facecolors="white",edgecolors=NAVY,s=25,zorder=3)
        ax.set_title(title,loc="left",color=NAVY);ax.set_xticks(x,methods,rotation=35,ha="right",fontsize=9); ax.set_ylim(bottom=0);ax.grid(axis="y",alpha=.2);ax.set_axisbelow(True)
        ax.spines[["top","right"]].set_visible(False)
        for t in ax.get_xticklabels():
            if t.get_text()=="ALB-MTT":t.set_color(TEAL);t.set_fontweight("bold")
    fig.text(.045,.045,"P95/P99 từ CSV là trung bình phân vị cửa sổ, không phải phân vị của toàn bộ request. Latency chỉ trên request thành công.",color=MUTED,fontsize=10)
    save(fig,out/"07_High_Comparison.png",dpi)


def main():
    p=argparse.ArgumentParser(description="Benchmark CSV -> comparison PNGs only")
    p.add_argument("input",nargs="?",type=Path,default=Path("results/results_benchmark.csv"))
    p.add_argument("-o","--output",type=Path,default=Path("results/evaluation"))
    p.add_argument("--batch",choices=["first","latest","all"],default="first",help="Duplicate method/workload batches: earliest (default), latest, or all")
    p.add_argument("--expected-repeats",type=int,default=3)
    p.add_argument("--strict-csv",action="store_true",help="Reject joined lines instead of the narrow in-memory repair")
    p.add_argument("--dpi",type=int,default=200)
    args=p.parse_args()
    if args.dpi<80 or args.expected_repeats<1: p.error("dpi >= 80 and expected-repeats >= 1")
    rows,b,repaired=read_rows(args.input,args.strict_csv)
    s,rs,methods,loads,versions,excluded,bids,n=aggregate(rows,b,args.batch,args.expected_repeats)
    args.output.mkdir(parents=True,exist_ok=True)
    note=f"{sum(v['runs'] for v in s.values())} runs • {n:,} cửa sổ • batch={args.batch} • {len(bids)} batch • {', '.join(versions) or 'policy không ghi nhận'}"
    print(note)
    if len(bids)>1: print("WARNING: multiple benchmark batches; environment equivalence is not guaranteed")
    groups=[
        ("01_Service.png","01 / Hiệu năng và độ tin cậy dịch vụ",[("TP_req_s","TP — Goodput (req/s) ↑",-1,2),("L_avg_ms","L_avg — Latency (ms) ↓",1,2),("P95_window_avg_ms","P95 TB cửa sổ (ms) ↓",1,2),("P99_window_avg_ms","P99 TB cửa sổ (ms) ↓",1,2),("ER_pct","ER — Error Rate (%) ↓",1,3),("SPR_pct","SPR — SLA Pass Rate (%) ↑",-1,3)],2),
        ("04_Resources.png","04 / Chi phí tài nguyên — trung bình các backend",[("CPU","CPU TB mỗi backend (%) ↓",1,2),("RAM","RAM TB mỗi backend (MiB) ↓",1,2),("RAM_peak","RAM peak TB mỗi backend (MiB) ↓",1,2)],2),
        ("05_Experiment.png","05 / Độ tin cậy thực nghiệm",[("N_sent","Sent TB/run ↑",-1,1),("N_success","Success TB/run ↑",-1,1),("N_failed","Failed TB/run ↓",1,1),("N_completed","Completed TB/run",0,1),("N_unresolved","Unresolved TB/run ↓",1,1),("N_skipped","Skipped TB/run ↓",1,1),("N_SLA_evaluated","SLA evaluated TB/run",0,1),("N_SLA_pass","SLA pass TB/run ↑",-1,1)],3),
    ]
    for name,title,specs,cols in groups: group_plot(args.output,name,title,note,specs,s,methods,loads,args.dpi,cols)
    load_plot(args.output,s,methods,loads,b,note,args.dpi)
    rank_plot(args.output,s,methods,loads,args.dpi)
    if "High" in loads: high_plot(args.output,s,rs,methods,args.dpi)
    # Remove only the obsolete generated adaptation image, after successful rendering.
    obsolete=args.output / "03_Adaptation.png"
    if obsolete.is_file():
        obsolete.unlink()
        print(f"Removed obsolete generated image: {obsolete}")
    print("Done. PNG only; existing non-PNG files were not removed.")

if __name__=="__main__": main()
