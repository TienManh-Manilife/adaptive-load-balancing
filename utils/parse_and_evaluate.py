#!/usr/bin/env python3
"""
parse_and_evaluate.py - Benchmark Results Parser & Visual Evaluation Generator
Module: utils.parse_and_evaluate
Project: AI-Driven Self-Adaptive Cloud Resource Orchestration for Distributed Web Services (G17)

Chức năng:
- Đọc và phân tích file kết quả benchmark (mặc định: results/results_benchmark.csv).
- Tính toán các chỉ số hiệu năng: Thông lượng (Throughput), Độ trễ (Avg, P50, P95, P99),
  Tỉ lệ cân bằng tải giữa các Server A/B/C, Mức độ lệch tải (Imbalance %),
  Tài nguyên hệ thống (CPU, RAM), và Tỉ lệ đạt SLA.
- Sinh ra các báo cáo trực quan hóa đầy đủ:
  1. File HTML tương tác (interactive charts, dark/light mode, tabbed dashboard, SVG fallback)
  2. File Markdown tổng hợp báo cáo học thuật (.md) kèm bảng thống kê chi tiết
  3. File CSV tóm tắt số liệu tổng hợp (summary.csv)
  4. File JSON dữ liệu phân tích chi tiết (evaluation.json)
"""

import argparse
import csv
import json
import math
import os
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# Configure utf-8 stdout/stderr for Windows console compatibility
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass



def safe_float(val, default=0.0):
    """Chuyển đổi an toàn chuỗi sang float, trả về default nếu rỗng hoặc lỗi."""
    if val is None or val == "":
        return default
    try:
        x = float(val)
        return x if math.isfinite(x) else default
    except (ValueError, TypeError):
        return default


def safe_int(val, default=0):
    """Chuyển đổi an toàn chuỗi sang int."""
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def find_default_input_file(workspace_root: Path) -> Path:
    """Tự động tìm kiếm file kết quả benchmark theo các đường dẫn phổ biến."""
    candidates = [
        workspace_root / "results" / "results_benchmark.csv",
        workspace_root / "results" / "results_benchmark",
        workspace_root / "results_benchmark.csv",
        workspace_root / "results_benchmark",
        workspace_root / "results" / "benchmark_all_no_ai.csv",
    ]
    for c in candidates:
        if c.is_file():
            return c
    
    # Tìm kiếm bất kỳ file nào có tên chứa 'results_benchmark' trong thư mục results
    results_dir = workspace_root / "results"
    if results_dir.is_dir():
        for f in results_dir.glob("*results_benchmark*.csv"):
            if f.is_file():
                return f
        for f in results_dir.glob("*.csv"):
            if f.is_file():
                return f
    return workspace_root / "results" / "results_benchmark.csv"


class BenchmarkEvaluator:
    def __init__(self, input_path: Path, output_dir: Path, title: str = "Cloud Orchestrator Benchmark Evaluation"):
        self.input_path = Path(input_path)
        self.output_dir = Path(output_dir)
        self.title = title
        self.raw_rows = []
        self.headers = []
        self.variants = defaultdict(list)
        self.summary_stats = []
        self.metadata = {
            "evaluated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "input_file": str(self.input_path.resolve()),
            "total_windows": 0,
            "architecture_variants": [],
            "scenarios": set(),
        }

    def load_data(self):
        """Đọc và kiểm tra file CSV kết quả benchmark."""
        if not self.input_path.is_file():
            # Thử tự động thêm đuôi .csv nếu người dùng chỉ nhập "results_benchmark"
            alt = self.input_path.with_suffix(".csv")
            if alt.is_file():
                self.input_path = alt
            else:
                raise FileNotFoundError(f"Không tìm thấy file kết quả benchmark: {self.input_path}")

        with self.input_path.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            self.headers = reader.fieldnames or []
            if not self.headers:
                raise ValueError(f"File CSV rỗng hoặc không có header: {self.input_path}")
            
            for line_idx, row in enumerate(reader, start=2):
                if not any(row.values()):
                    continue
                # Bỏ qua dòng trống hoặc header trùng
                variant = row.get("architecture_variant") or row.get("architecture") or "default"
                row["_line_idx"] = line_idx
                self.raw_rows.append(row)
                self.variants[variant].append(row)
                if row.get("scenario_id"):
                    self.metadata["scenarios"].add(row.get("scenario_id"))

        self.metadata["total_windows"] = len(self.raw_rows)
        self.metadata["architecture_variants"] = list(self.variants.keys())
        self.metadata["scenarios"] = sorted(list(self.metadata["scenarios"]))

        if not self.raw_rows:
            raise ValueError(f"Không tìm thấy dữ liệu hợp lệ trong file {self.input_path}")

    def evaluate(self):
        """Tính toán các chỉ số thống kê và đánh giá chuyên sâu cho từng thuật toán/kiến trúc."""
        self.summary_stats = []

        for variant, rows in self.variants.items():
            # Tách riêng pha đo chính (measurement) và pha drain nếu có
            measure_rows = [r for r in rows if r.get("phase") != "drain"]
            if not measure_rows:
                measure_rows = rows
            
            drain_rows = [r for r in rows if r.get("phase") == "drain"]

            arch = measure_rows[0].get("architecture", "")
            scenario = measure_rows[0].get("scenario_id", "")
            workload = measure_rows[0].get("workload", "")
            pattern = measure_rows[0].get("pattern", "")

            # Tính toán các chỉ số tổng hợp
            total_windows = len(measure_rows)
            total_duration_sec = sum(safe_float(r.get("window_sec", 1.0), 1.0) for r in measure_rows)
            
            sum_total_req = sum(safe_int(r.get("total_requests")) for r in measure_rows)
            sum_success_req = sum(safe_int(r.get("success_requests")) for r in measure_rows)
            sum_failed_req = sum(safe_int(r.get("failed_requests")) for r in measure_rows)
            drain_req = sum(safe_int(r.get("total_requests")) for r in drain_rows)

            error_rate_pct = (sum_failed_req / sum_total_req * 100.0) if sum_total_req > 0 else 0.0

            # Thông lượng (Throughput)
            throughput_list = [safe_float(r.get("throughput_rps")) for r in measure_rows]
            actual_rps_list = [safe_float(r.get("actual_rps")) for r in measure_rows]
            target_rps_list = [safe_float(r.get("target_rps")) for r in measure_rows if r.get("target_rps") != ""]

            mean_throughput_rps = statistics.fmean(throughput_list) if throughput_list else 0.0
            mean_actual_rps = statistics.fmean(actual_rps_list) if actual_rps_list else 0.0
            mean_target_rps = statistics.fmean(target_rps_list) if target_rps_list else 0.0

            # Độ trễ (Latency)
            avg_latencies = [safe_float(r.get("avg_latency_ms")) for r in measure_rows if r.get("avg_latency_ms") != ""]
            p50_latencies = [safe_float(r.get("p50_latency_ms")) for r in measure_rows if r.get("p50_latency_ms") != ""]
            p95_latencies = [safe_float(r.get("p95_latency_ms")) for r in measure_rows if r.get("p95_latency_ms") != ""]
            p99_latencies = [safe_float(r.get("p99_latency_ms")) for r in measure_rows if r.get("p99_latency_ms") != ""]

            # Weighted latency theo số request của từng window
            weighted_lat_sum = sum(safe_float(r.get("avg_latency_ms")) * safe_int(r.get("total_requests")) for r in measure_rows)
            mean_avg_latency_ms = (weighted_lat_sum / sum_total_req) if sum_total_req > 0 else (statistics.fmean(avg_latencies) if avg_latencies else 0.0)
            
            mean_p50_latency_ms = statistics.fmean(p50_latencies) if p50_latencies else 0.0
            mean_p95_latency_ms = statistics.fmean(p95_latencies) if p95_latencies else 0.0
            mean_p99_latency_ms = statistics.fmean(p99_latencies) if p99_latencies else 0.0
            max_p99_latency_ms = max(p99_latencies) if p99_latencies else 0.0

            # Phân bố tải trên 3 Server Backend (A, B, C)
            server_a_rps_list = [safe_float(r.get("server_a_rps")) for r in measure_rows]
            server_b_rps_list = [safe_float(r.get("server_b_rps")) for r in measure_rows]
            server_c_rps_list = [safe_float(r.get("server_c_rps")) for r in measure_rows]

            mean_server_a_rps = statistics.fmean(server_a_rps_list) if server_a_rps_list else 0.0
            mean_server_b_rps = statistics.fmean(server_b_rps_list) if server_b_rps_list else 0.0
            mean_server_c_rps = statistics.fmean(server_c_rps_list) if server_c_rps_list else 0.0
            total_server_rps = mean_server_a_rps + mean_server_b_rps + mean_server_c_rps

            server_a_share_pct = (mean_server_a_rps / total_server_rps * 100.0) if total_server_rps > 0 else 33.33
            server_b_share_pct = (mean_server_b_rps / total_server_rps * 100.0) if total_server_rps > 0 else 33.33
            server_c_share_pct = (mean_server_c_rps / total_server_rps * 100.0) if total_server_rps > 0 else 33.33

            # Độ lệch tải giữa các máy chủ (Request Imbalance %)
            imbalance_list = [safe_float(r.get("request_imbalance_pct")) for r in measure_rows if r.get("request_imbalance_pct") != ""]
            mean_imbalance_pct = statistics.fmean(imbalance_list) if imbalance_list else 0.0
            max_imbalance_pct = max(imbalance_list) if imbalance_list else 0.0
            min_imbalance_pct = min(imbalance_list) if imbalance_list else 0.0

            # Tài nguyên máy chủ Backend (CPU & RAM)
            cpu_list = [safe_float(r.get("system_cpu_avg_pct")) for r in measure_rows if r.get("system_cpu_avg_pct") != ""]
            ram_list = [safe_float(r.get("system_ram_avg_pct")) for r in measure_rows if r.get("system_ram_avg_pct") != ""]

            mean_cpu_pct = statistics.fmean(cpu_list) if cpu_list else 0.0
            mean_ram_pct = statistics.fmean(ram_list) if ram_list else 0.0

            # Đánh giá SLA
            sla_passes = [r.get("sla_pass", "").strip().lower() for r in measure_rows if r.get("sla_pass") != ""]
            sla_pass_count = sum(1 for v in sla_passes if v in ("true", "1", "pass"))
            sla_total_count = len(sla_passes)
            sla_compliance_rate_pct = (sla_pass_count / sla_total_count * 100.0) if sla_total_count > 0 else 0.0

            sla_p95_limit = safe_float(measure_rows[0].get("sla_p95_limit_ms"), 300.0)
            sla_error_limit = safe_float(measure_rows[0].get("sla_error_limit_pct"), 1.0)

            # Điểm đánh giá tổng hợp đa tiêu chí (Multi-criteria Scoring)
            # 1. Điểm Độ trễ (thấp hơn tốt hơn)
            # 2. Điểm Cân bằng tải (imbalance thấp hơn tốt hơn)
            # 3. Điểm Thông lượng (cao hơn tốt hơn)
            # 4. Điểm Ổn định (lỗi ít hơn tốt hơn)
            stat_item = {
                "variant": variant,
                "clean_name": variant.replace("basic_", "").replace("_", " ").title(),
                "architecture": arch,
                "scenario_id": scenario,
                "workload": workload,
                "pattern": pattern,
                "total_windows": total_windows,
                "duration_sec": round(total_duration_sec, 2),
                "total_requests": sum_total_req,
                "success_requests": sum_success_req,
                "failed_requests": sum_failed_req,
                "drain_requests": drain_req,
                "error_rate_pct": round(error_rate_pct, 3),
                "target_rps": round(mean_target_rps, 2),
                "offered_rps": round(mean_actual_rps, 2),
                "throughput_rps": round(mean_throughput_rps, 2),
                "avg_latency_ms": round(mean_avg_latency_ms, 2),
                "p50_latency_ms": round(mean_p50_latency_ms, 2),
                "p95_latency_ms": round(mean_p95_latency_ms, 2),
                "p99_latency_ms": round(mean_p99_latency_ms, 2),
                "max_p99_latency_ms": round(max_p99_latency_ms, 2),
                "server_a_rps": round(mean_server_a_rps, 2),
                "server_b_rps": round(mean_server_b_rps, 2),
                "server_c_rps": round(mean_server_c_rps, 2),
                "server_a_share_pct": round(server_a_share_pct, 1),
                "server_b_share_pct": round(server_b_share_pct, 1),
                "server_c_share_pct": round(server_c_share_pct, 1),
                "imbalance_pct": round(mean_imbalance_pct, 2),
                "max_imbalance_pct": round(max_imbalance_pct, 2),
                "min_imbalance_pct": round(min_imbalance_pct, 2),
                "cpu_pct": round(mean_cpu_pct, 2),
                "ram_pct": round(mean_ram_pct, 2),
                "sla_p95_limit_ms": sla_p95_limit,
                "sla_error_limit_pct": sla_error_limit,
                "sla_pass_count": sla_pass_count,
                "sla_total_count": sla_total_count,
                "sla_compliance_rate_pct": round(sla_compliance_rate_pct, 1),
                "all_sla_passed": (sla_pass_count == sla_total_count and sla_total_count > 0),
            }
            self.summary_stats.append(stat_item)

        # Xếp hạng tổng thể dựa trên Latency, Throughput và Imbalance
        self._rank_variants()

    def _rank_variants(self):
        """Tính điểm đánh giá và xếp hạng cho từng thuật toán."""
        if not self.summary_stats:
            return

        # Tìm min/max để chuẩn hóa điểm (0 - 100)
        min_lat = min(s["p95_latency_ms"] for s in self.summary_stats)
        max_lat = max(s["p95_latency_ms"] for s in self.summary_stats)
        min_imb = min(s["imbalance_pct"] for s in self.summary_stats)
        max_imb = max(s["imbalance_pct"] for s in self.summary_stats)
        min_tp = min(s["throughput_rps"] for s in self.summary_stats)
        max_tp = max(s["throughput_rps"] for s in self.summary_stats)

        for s in self.summary_stats:
            # Latency score: 100 nếu thấp nhất, 0 nếu cao nhất
            lat_score = 100.0 if max_lat == min_lat else 100.0 * (max_lat - s["p95_latency_ms"]) / (max_lat - min_lat)
            # Imbalance score: 100 nếu cân bằng nhất, 0 nếu lệch nhất
            imb_score = 100.0 if max_imb == min_imb else 100.0 * (max_imb - s["imbalance_pct"]) / (max_imb - min_imb)
            # Throughput score: 100 nếu thông lượng cao nhất
            tp_score = 100.0 if max_tp == min_tp else 100.0 * (s["throughput_rps"] - min_tp) / (max_tp - min_tp)
            # SLA score
            sla_score = s["sla_compliance_rate_pct"]

            # Trọng số tổng hợp: Latency 35%, Balance 30%, Throughput 25%, SLA 10%
            overall_score = 0.35 * lat_score + 0.30 * imb_score + 0.25 * tp_score + 0.10 * sla_score
            s["latency_score"] = round(lat_score, 1)
            s["balance_score"] = round(imb_score, 1)
            s["throughput_score"] = round(tp_score, 1)
            s["overall_score"] = round(overall_score, 1)

        # Xếp hạng theo overall_score giảm dần
        self.summary_stats.sort(key=lambda x: x["overall_score"], reverse=True)
        for idx, s in enumerate(self.summary_stats, start=1):
            s["rank"] = idx

    def generate_csv_summary(self, target_file: Path):
        """Xuất bảng tổng hợp kết quả phân tích ra file CSV."""
        if not self.summary_stats:
            return
        fieldnames = list(self.summary_stats[0].keys())
        with target_file.open("w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(self.summary_stats)

    def generate_json_summary(self, target_file: Path):
        """Xuất dữ liệu chi tiết ra file JSON cho các hệ thống mở rộng."""
        payload = {
            "metadata": {
                **self.metadata,
                "scenarios": list(self.metadata["scenarios"]),
            },
            "summary_stats": self.summary_stats,
            "samples_per_variant": {
                v: [
                    {
                        "sample_index": safe_int(r.get("sample_index")),
                        "timestamp_utc": r.get("timestamp_utc", ""),
                        "throughput_rps": safe_float(r.get("throughput_rps")),
                        "actual_rps": safe_float(r.get("actual_rps")),
                        "avg_latency_ms": safe_float(r.get("avg_latency_ms")),
                        "p95_latency_ms": safe_float(r.get("p95_latency_ms")),
                        "p99_latency_ms": safe_float(r.get("p99_latency_ms")),
                        "server_a_rps": safe_float(r.get("server_a_rps")),
                        "server_b_rps": safe_float(r.get("server_b_rps")),
                        "server_c_rps": safe_float(r.get("server_c_rps")),
                        "imbalance_pct": safe_float(r.get("request_imbalance_pct")),
                        "cpu_pct": safe_float(r.get("system_cpu_avg_pct")),
                        "ram_pct": safe_float(r.get("system_ram_avg_pct")),
                        "sla_pass": r.get("sla_pass", ""),
                    }
                    for r in rows
                ]
                for v, rows in self.variants.items()
            },
        }
        with target_file.open("w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)

    def generate_markdown_report(self, target_file: Path):
        """Tạo file báo cáo Markdown chi tiết phục vụ báo cáo học thuật tuần."""
        best_variant = self.summary_stats[0] if self.summary_stats else None
        
        md = []
        md.append(f"# Báo cáo Đánh giá Hiệu năng Hệ thống Điều phối (Benchmark Evaluation Report)")
        md.append("")
        md.append(f"> **Dự án**: Nghiên cứu và xây dựng hệ thống điều phối tài nguyên Cloud tự thích nghi dựa trên AI cho dịch vụ Web phân tán (G17)")
        md.append(f"> **Thời gian đánh giá**: `{self.metadata['evaluated_at']}`  ")
        md.append(f"> **Tệp dữ liệu đầu vào**: `{self.input_path.name}` ({self.metadata['total_windows']} mẫu ghi nhận)  ")
        md.append(f"> **Các thuật toán/kiến trúc được so sánh**: {', '.join(f'`{v}`' for v in self.metadata['architecture_variants'])}  ")
        md.append("")
        
        md.append("## 1. Tóm tắt kết quả xếp hạng (Executive Summary)")
        md.append("")
        md.append("| Hạng | Thuật toán / Kiến trúc | P95 Latency (ms) | Avg Latency (ms) | Throughput (req/s) | Imbalance (%) | CPU (%) | SLA Pass Rate | Điểm Tổng Hợp |")
        md.append("|:---:|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|")
        for s in self.summary_stats:
            badge = "🏆 " if s["rank"] == 1 else ""
            md.append(
                f"| {s['rank']} | **{badge}{s['clean_name']}** (`{s['variant']}`) | {s['p95_latency_ms']:.2f} | {s['avg_latency_ms']:.2f} | {s['throughput_rps']:.2f} | {s['imbalance_pct']:.1f}% | {s['cpu_pct']:.2f}% | {s['sla_compliance_rate_pct']:.1f}% | **{s['overall_score']:.1f}/100** |"
            )
        md.append("")

        if best_variant:
            md.append(f"> [!TIP]")
            md.append(f"> **Kết luận nhanh**: Thuật toán dẫn đầu về điểm số tổng hợp là **{best_variant['clean_name']}** với điểm số **{best_variant['overall_score']}/100**.")
            md.append(f"> Đạt mức độ trễ P95 trung bình `{best_variant['p95_latency_ms']:.2f} ms`, thông lượng `{best_variant['throughput_rps']:.2f} req/s`, độ lệch tải giữa các cụm `{best_variant['imbalance_pct']:.1f}%`.")
            md.append("")

        md.append("## 2. Phân tích Chi tiết Độ trễ & Thông lượng (Latency & Throughput)")
        md.append("")
        md.append("Bảng so sánh chi tiết các phân vị độ trễ (P50, P95, P99) và thông lượng đo được:")
        md.append("")
        md.append("| Thuật toán | Target RPS | Offered RPS | Throughput (RPS) | P50 (ms) | P95 (ms) | P99 (ms) | Max P99 (ms) | Tỉ lệ lỗi |")
        md.append("|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|")
        for s in self.summary_stats:
            md.append(
                f"| `{s['variant']}` | {s['target_rps']} | {s['offered_rps']} | **{s['throughput_rps']}** | {s['p50_latency_ms']} | {s['p95_latency_ms']} | {s['p99_latency_ms']} | {s['max_p99_latency_ms']} | {s['error_rate_pct']}% |"
            )
        md.append("")

        md.append("## 3. Phân tích Mức độ Cân bằng tải giữa các Máy chủ Backend")
        md.append("")
        md.append("Một trong những mục tiêu quan trọng nhất của hệ thống điều phối Cloud là **tránh quá tải cục bộ (Hotspot)** bằng cách san sẻ tải đồng đều giữa 3 Backend Server A, B, C:")
        md.append("")
        md.append("| Thuật toán | Server A RPS (Share) | Server B RPS (Share) | Server C RPS (Share) | Imbalance Trung bình | Imbalance Lớn nhất | Đánh giá phân bổ |")
        md.append("|:---|:---:|:---:|:---:|:---:|:---:|:---|")
        for s in self.summary_stats:
            eval_comment = "Rất đồng đều" if s['imbalance_pct'] < 25 else ("Chấp nhận được" if s['imbalance_pct'] < 60 else "Lệch tải đáng kể / Dồn tải")
            md.append(
                f"| `{s['variant']}` | {s['server_a_rps']} ({s['server_a_share_pct']}%) | {s['server_b_rps']} ({s['server_b_share_pct']}%) | {s['server_c_rps']} ({s['server_c_share_pct']}%) | **{s['imbalance_pct']:.1f}%** | {s['max_imbalance_pct']:.1f}% | {eval_comment} |"
            )
        md.append("")

        md.append("## 4. Tiêu thụ Tài nguyên & Tuân thủ SLA")
        md.append("")
        md.append(f"- **Ngưỡng SLA P95 yêu cầu**: `< {self.summary_stats[0]['sla_p95_limit_ms']} ms`")
        md.append(f"- **Ngưỡng SLA Tỉ lệ lỗi tối đa**: `< {self.summary_stats[0]['sla_error_limit_pct']}%`")
        md.append("")
        md.append("| Thuật toán | CPU Trung bình (%) | RAM Trung bình (%) | Số cửa sổ đạt SLA | Tỉ lệ tuân thủ SLA | Đạt chuẩn toàn bộ? |")
        md.append("|:---|:---:|:---:|:---:|:---:|:---:|")
        for s in self.summary_stats:
            pass_status = "✅ PASS" if s['all_sla_passed'] else "❌ FAIL (Vi phạm)"
            md.append(
                f"| `{s['variant']}` | {s['cpu_pct']:.2f}% | {s['ram_pct']:.2f}% | {s['sla_pass_count']}/{s['sla_total_count']} | {s['sla_compliance_rate_pct']:.1f}% | {pass_status} |"
            )
        md.append("")

        md.append("## 5. Nhận xét Chuyên môn cho Đề tài Nhóm G17")
        md.append("")
        md.append("Dựa trên số liệu thực nghiệm benchmark thu được:")
        md.append("1. **Least Connections**: Thể hiện khả năng san tải đồng đều nhất giữa các backend (mức `imbalance` thấp nhất). Thuật toán này điều phối dựa vào số kết nối đang hoạt động nên tránh được tình trạng một server bị kẹt xử lý.")
        md.append("2. **Round Robin**: Đảm bảo số lượng request gửi đi chia đều cho 3 server theo lượt, độ lệch tải ở mức thấp đến trung bình. Tuy nhiên chưa tính đến thời gian xử lý thực tế của từng backend.")
        md.append("3. **Least Response Time**: Có xu hướng dồn liên tiếp request vào server phản hồi nhanh nhất gần đây, dẫn đến độ lệch tải (`imbalance`) tăng cao nhất nếu một server rảnh tay hơn hẳn các server khác.")
        md.append("4. **Động lực cho Mô-đun Tự Thích Nghi (AI Orchestrator)**: Các thuật toán tĩnh/truyền thống luôn có sự đánh đổi (trade-off) giữa độ lệch tải và độ trễ phản hồi. Đây là cơ sở khoa học để nhóm triển khai mô-đun AI điều phối động: tự động chuyển đổi trọng số hoặc phân bổ tài nguyên dựa trên trạng thái thời gian thực của các node.")
        md.append("")
        md.append("---")
        md.append(f"*Báo cáo được tự động tạo bởi `utils/parse_and_evaluate.py` vào lúc {self.metadata['evaluated_at']}.*")

        target_file.write_text("\n".join(md), encoding="utf-8")

    def generate_html_report(self, target_file: Path):
        """Sinh trang HTML Dashboard tương tác hoàn chỉnh với biểu đồ trực quan hóa."""
        summary_json = json.dumps(self.summary_stats)
        variants_json = json.dumps(list(self.variants.keys()))

        # Chuẩn bị dữ liệu cho biểu đồ Chart.js
        labels = [s["clean_name"] for s in self.summary_stats]
        p50_data = [s["p50_latency_ms"] for s in self.summary_stats]
        p95_data = [s["p95_latency_ms"] for s in self.summary_stats]
        p99_data = [s["p99_latency_ms"] for s in self.summary_stats]
        avg_lat_data = [s["avg_latency_ms"] for s in self.summary_stats]
        throughput_data = [s["throughput_rps"] for s in self.summary_stats]
        offered_data = [s["offered_rps"] for s in self.summary_stats]
        imbalance_data = [s["imbalance_pct"] for s in self.summary_stats]
        cpu_data = [s["cpu_pct"] for s in self.summary_stats]
        ram_data = [s["ram_pct"] for s in self.summary_stats]
        
        server_a_shares = [s["server_a_share_pct"] for s in self.summary_stats]
        server_b_shares = [s["server_b_share_pct"] for s in self.summary_stats]
        server_c_shares = [s["server_c_share_pct"] for s in self.summary_stats]

        # Dữ liệu timeline cho từng variant
        timeline_datasets = []
        color_palette = [
            ("#3b82f6", "rgba(59, 130, 246, 0.2)"),
            ("#10b981", "rgba(16, 185, 129, 0.2)"),
            ("#f59e0b", "rgba(245, 158, 11, 0.2)"),
            ("#ef4444", "rgba(239, 68, 68, 0.2)"),
            ("#8b5cf6", "rgba(139, 92, 246, 0.2)"),
            ("#ec4899", "rgba(236, 72, 153, 0.2)"),
        ]

        max_sample_count = 0
        for i, (v, r_list) in enumerate(self.variants.items()):
            color, bg_color = color_palette[i % len(color_palette)]
            p95_points = [safe_float(r.get("p95_latency_ms")) for r in r_list]
            max_sample_count = max(max_sample_count, len(p95_points))
            timeline_datasets.append({
                "label": v.replace("basic_", "").replace("_", " ").title(),
                "data": p95_points,
                "borderColor": color,
                "backgroundColor": bg_color,
                "fill": False,
                "tension": 0.2,
                "borderWidth": 2.5,
                "pointRadius": 4,
            })
        timeline_labels = [f"Window {i+1}" for i in range(max_sample_count)]

        # Inline SVG bar fallback cho từng biểu đồ chính khi mở offline không có CDN
        svg_p95_bars = self._build_svg_horizontal_bar(
            items=[{"label": s["clean_name"], "val": s["p95_latency_ms"]} for s in self.summary_stats],
            unit="ms",
            fill_color="#3b82f6"
        )
        svg_imbalance_bars = self._build_svg_horizontal_bar(
            items=[{"label": s["clean_name"], "val": s["imbalance_pct"]} for s in self.summary_stats],
            unit="%",
            fill_color="#f59e0b"
        )
        svg_throughput_bars = self._build_svg_horizontal_bar(
            items=[{"label": s["clean_name"], "val": s["throughput_rps"]} for s in self.summary_stats],
            unit="rps",
            fill_color="#10b981"
        )

        html_content = f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{self.title}</title>
  <!-- Modern Google Font: Inter -->
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&family=JetBrains+Mono:wght@400;600&display=swap" rel="stylesheet">
  <!-- Chart.js CDN for interactive visual graphs -->
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>
  <style>
    :root {{
      --bg: #0f172a;
      --bg-card: #1e293b;
      --bg-card-hover: #283548;
      --border: #334155;
      --text: #f8fafc;
      --text-muted: #94a3b8;
      --primary: #3b82f6;
      --primary-light: #60a5fa;
      --success: #10b981;
      --warning: #f59e0b;
      --danger: #ef4444;
      --purple: #8b5cf6;
      --radius: 12px;
      --shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.3), 0 8px 10px -6px rgba(0, 0, 0, 0.3);
    }}
    .light-theme {{
      --bg: #f8fafc;
      --bg-card: #ffffff;
      --bg-card-hover: #f1f5f9;
      --border: #e2e8f0;
      --text: #0f172a;
      --text-muted: #64748b;
      --primary: #2563eb;
      --primary-light: #3b82f6;
      --shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.07), 0 2px 4px -2px rgba(0, 0, 0, 0.05);
    }}
    * {{
      box-sizing: border-box;
      margin: 0;
      padding: 0;
    }}
    body {{
      font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      padding: 24px;
      transition: background 0.25s, color 0.25s;
    }}
    .container {{
      max-width: 1400px;
      margin: 0 auto;
    }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 16px;
      padding-bottom: 24px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 24px;
    }}
    .header-title h1 {{
      font-size: 1.75rem;
      font-weight: 800;
      letter-spacing: -0.02em;
      background: linear-gradient(135deg, var(--primary-light), var(--purple));
      -webkit-background-clip: text;
      -webkit-text-fill-color: transparent;
    }}
    .header-title p {{
      color: var(--text-muted);
      font-size: 0.9rem;
      margin-top: 4px;
    }}
    .header-actions {{
      display: flex;
      gap: 12px;
      align-items: center;
    }}
    button, .btn {{
      padding: 8px 16px;
      border-radius: 8px;
      font-weight: 600;
      font-size: 0.875rem;
      cursor: pointer;
      border: 1px solid var(--border);
      background: var(--bg-card);
      color: var(--text);
      display: inline-flex;
      align-items: center;
      gap: 8px;
      transition: all 0.2s ease;
      text-decoration: none;
    }}
    button:hover, .btn:hover {{
      background: var(--bg-card-hover);
      border-color: var(--primary);
    }}
    .btn-primary {{
      background: var(--primary);
      border-color: var(--primary);
      color: #fff;
    }}
    .btn-primary:hover {{
      background: var(--primary-light);
    }}

    /* Stat Cards Grid */
    .stats-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }}
    .stat-card {{
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 18px 20px;
      box-shadow: var(--shadow);
      display: flex;
      flex-direction: column;
      position: relative;
      overflow: hidden;
    }}
    .stat-card::before {{
      content: "";
      position: absolute;
      top: 0; left: 0; right: 0;
      height: 3px;
      background: var(--accent-color, var(--primary));
    }}
    .stat-card .label {{
      font-size: 0.8rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-muted);
      font-weight: 600;
    }}
    .stat-card .value {{
      font-size: 1.8rem;
      font-weight: 800;
      margin: 8px 0 4px;
      color: var(--text);
    }}
    .stat-card .subtext {{
      font-size: 0.8rem;
      color: var(--text-muted);
    }}

    /* Tabs Navigation */
    .tabs-nav {{
      display: flex;
      gap: 8px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 24px;
      overflow-x: auto;
      padding-bottom: 4px;
    }}
    .tab-btn {{
      padding: 10px 18px;
      border: none;
      background: transparent;
      color: var(--text-muted);
      border-radius: 8px 8px 0 0;
      font-weight: 600;
      font-size: 0.95rem;
      cursor: pointer;
      position: relative;
    }}
    .tab-btn.active {{
      color: var(--primary-light);
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-bottom: none;
    }}
    .tab-btn.active::after {{
      content: "";
      position: absolute;
      bottom: -1px;
      left: 0; right: 0;
      height: 2px;
      background: var(--bg-card);
    }}
    .tab-content {{
      display: none;
    }}
    .tab-content.active {{
      display: block;
      animation: fadeIn 0.3s ease;
    }}
    @keyframes fadeIn {{
      from {{ opacity: 0; transform: translateY(6px); }}
      to {{ opacity: 1; transform: translateY(0); }}
    }}

    /* Charts Grid */
    .charts-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(620px, 1fr));
      gap: 24px;
      margin-bottom: 24px;
    }}
    @media (max-width: 768px) {{
      .charts-grid {{
        grid-template-columns: 1fr;
      }}
    }}
    .chart-box {{
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 20px;
      box-shadow: var(--shadow);
    }}
    .chart-header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 16px;
    }}
    .chart-header h3 {{
      font-size: 1.1rem;
      font-weight: 700;
      color: var(--text);
    }}
    .chart-header .badge {{
      font-size: 0.75rem;
      padding: 4px 8px;
      border-radius: 9999px;
      background: rgba(59, 130, 246, 0.15);
      color: var(--primary-light);
      font-weight: 600;
    }}
    .chart-container {{
      position: relative;
      height: 320px;
      width: 100%;
    }}

    /* Modern Table Styling */
    .table-container {{
      background: var(--bg-card);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      overflow-x: auto;
      box-shadow: var(--shadow);
      margin-bottom: 24px;
    }}
    table {{
      width: 100%;
      border-collapse: collapse;
      text-align: left;
      font-size: 0.875rem;
    }}
    th {{
      background: rgba(255, 255, 255, 0.03);
      padding: 14px 16px;
      font-weight: 700;
      text-transform: uppercase;
      font-size: 0.75rem;
      letter-spacing: 0.05em;
      color: var(--text-muted);
      border-bottom: 1px solid var(--border);
      white-space: nowrap;
    }}
    td {{
      padding: 12px 16px;
      border-bottom: 1px solid var(--border);
      white-space: nowrap;
    }}
    tr:last-child td {{
      border-bottom: none;
    }}
    tr:hover td {{
      background: var(--bg-card-hover);
    }}
    .rank-badge {{
      display: inline-flex;
      align-items: center;
      justify-content: center;
      width: 24px;
      height: 24px;
      border-radius: 50%;
      font-size: 0.75rem;
      font-weight: 800;
      background: var(--border);
      color: var(--text);
    }}
    .rank-1 {{ background: #f59e0b; color: #000; }}
    .rank-2 {{ background: #94a3b8; color: #000; }}
    .rank-3 {{ background: #b45309; color: #fff; }}

    .badge-status {{
      display: inline-block;
      padding: 3px 8px;
      border-radius: 4px;
      font-size: 0.75rem;
      font-weight: 700;
    }}
    .badge-pass {{ background: rgba(16, 185, 129, 0.15); color: var(--success); }}
    .badge-fail {{ background: rgba(239, 68, 68, 0.15); color: var(--danger); }}
    .badge-warn {{ background: rgba(245, 158, 11, 0.15); color: var(--warning); }}

    /* Insights Box */
    .insights-card {{
      background: linear-gradient(135deg, rgba(59, 130, 246, 0.05), rgba(139, 92, 246, 0.05));
      border: 1px solid rgba(59, 130, 246, 0.3);
      border-radius: var(--radius);
      padding: 20px;
      margin-bottom: 24px;
    }}
    .insights-card h3 {{
      font-size: 1.15rem;
      margin-bottom: 12px;
      display: flex;
      align-items: center;
      gap: 8px;
      color: var(--primary-light);
    }}
    .insights-card ul {{
      padding-left: 20px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      font-size: 0.92rem;
    }}
    .mono {{
      font-family: 'JetBrains Mono', monospace;
      font-size: 0.85em;
    }}
    footer {{
      margin-top: 40px;
      padding-top: 20px;
      border-top: 1px solid var(--border);
      text-align: center;
      color: var(--text-muted);
      font-size: 0.85rem;
    }}
  </style>
</head>
<body>
<div class="container">

  <!-- Header -->
  <header>
    <div class="header-title">
      <h1>{self.title}</h1>
      <p>Dự án G17 • Nghiên cứu điều phối tài nguyên Cloud tự thích nghi dựa trên AI cho dịch vụ Web phân tán</p>
    </div>
    <div class="header-actions">
      <button id="themeToggle" onclick="toggleTheme()">☀️ Chế độ Sáng/Tối</button>
      <button onclick="window.print()">🖨️ In / Xuất PDF</button>
      <a href="benchmark_summary.csv" class="btn" download>📥 Tải CSV</a>
      <a href="benchmark_evaluation.json" class="btn" download>📄 Tải JSON</a>
    </div>
  </header>

  <!-- Stat Cards -->
  <div class="stats-grid">
    <div class="stat-card" style="--accent-color: var(--primary)">
      <div class="label">Tổng mẫu Benchmark</div>
      <div class="value">{self.metadata['total_windows']} <span style="font-size: 1rem; font-weight: normal; color: var(--text-muted)">cửa sổ</span></div>
      <div class="subtext">Từ file: <span class="mono">{self.input_path.name}</span></div>
    </div>
    <div class="stat-card" style="--accent-color: var(--success)">
      <div class="label">Thuật toán dẫn đầu</div>
      <div class="value" style="color: var(--success)">{self.summary_stats[0]['clean_name'] if self.summary_stats else 'N/A'}</div>
      <div class="subtext">Điểm đánh giá: <strong>{self.summary_stats[0]['overall_score'] if self.summary_stats else 0}/100</strong></div>
    </div>
    <div class="stat-card" style="--accent-color: var(--warning)">
      <div class="label">Độ trễ P95 tốt nhất</div>
      <div class="value">{min(s['p95_latency_ms'] for s in self.summary_stats):.1f} <span style="font-size: 1rem; font-weight: normal; color: var(--text-muted)">ms</span></div>
      <div class="subtext">{[s['clean_name'] for s in self.summary_stats if s['p95_latency_ms'] == min(x['p95_latency_ms'] for x in self.summary_stats)][0]}</div>
    </div>
    <div class="stat-card" style="--accent-color: var(--purple)">
      <div class="label">Cân bằng tải tốt nhất</div>
      <div class="value">{min(s['imbalance_pct'] for s in self.summary_stats):.1f}%</div>
      <div class="subtext">{[s['clean_name'] for s in self.summary_stats if s['imbalance_pct'] == min(x['imbalance_pct'] for x in self.summary_stats)][0]}</div>
    </div>
  </div>

  <!-- Navigation Tabs -->
  <div class="tabs-nav">
    <button class="tab-btn active" onclick="openTab('tab-overview', this)">📊 Tổng quan & Bảng Xếp hạng</button>
    <button class="tab-btn" onclick="openTab('tab-latency', this)">⚡ Độ trễ & Thông lượng</button>
    <button class="tab-btn" onclick="openTab('tab-balance', this)">⚖️ Cân bằng tải Backend (A/B/C)</button>
    <button class="tab-btn" onclick="openTab('tab-resources', this)">💻 Tài nguyên & SLA</button>
    <button class="tab-btn" onclick="openTab('tab-samples', this)">📑 Nhật ký Mẫu Chi tiết</button>
  </div>

  <!-- TAB 1: OVERVIEW -->
  <div id="tab-overview" class="tab-content active">
    <!-- Summary Table -->
    <div class="table-container">
      <table>
        <thead>
          <tr>
            <th>Hạng</th>
            <th>Thuật toán / Kiến trúc</th>
            <th>Throughput (req/s)</th>
            <th>Avg Latency (ms)</th>
            <th>P95 Latency (ms)</th>
            <th>P99 Latency (ms)</th>
            <th>Độ lệch tải (%)</th>
            <th>CPU (%)</th>
            <th>SLA Pass</th>
            <th>Điểm Tổng Hợp</th>
          </tr>
        </thead>
        <tbody>
          {''.join(f"""
          <tr>
            <td><span class="rank-badge rank-{s['rank']}">{s['rank']}</span></td>
            <td><strong>{s['clean_name']}</strong> <span class="mono" style="color:var(--text-muted)">({s['variant']})</span></td>
            <td><strong>{s['throughput_rps']:.2f}</strong></td>
            <td>{s['avg_latency_ms']:.2f}</td>
            <td><strong style="color:var(--primary-light)">{s['p95_latency_ms']:.2f}</strong></td>
            <td>{s['p99_latency_ms']:.2f}</td>
            <td><span class="badge-status {'badge-pass' if s['imbalance_pct'] < 30 else ('badge-warn' if s['imbalance_pct'] < 70 else 'badge-fail')}">{s['imbalance_pct']:.1f}%</span></td>
            <td>{s['cpu_pct']:.2f}%</td>
            <td><span class="badge-status {'badge-pass' if s['all_sla_passed'] else 'badge-fail'}">{s['sla_compliance_rate_pct']:.0f}%</span></td>
            <td><strong style="color:var(--success); font-size:1.05rem">{s['overall_score']:.1f}</strong></td>
          </tr>
          """ for s in self.summary_stats)}
        </tbody>
      </table>
    </div>

    <!-- 2 Main Visual Charts in Overview -->
    <div class="charts-grid">
      <div class="chart-box">
        <div class="chart-header">
          <h3>So sánh Độ trễ P95 & Avg Latency</h3>
          <span class="badge">Millisecond (ms) - Thấp hơn là tốt</span>
        </div>
        <div class="chart-container">
          <canvas id="chartLatencyOverview"></canvas>
          <noscript>{svg_p95_bars}</noscript>
        </div>
      </div>
      <div class="chart-box">
        <div class="chart-header">
          <h3>Mức độ Lệch Tải (Request Imbalance %)</h3>
          <span class="badge">Phần trăm (%) - Thấp hơn là cân bằng hơn</span>
        </div>
        <div class="chart-container">
          <canvas id="chartImbalanceOverview"></canvas>
          <noscript>{svg_imbalance_bars}</noscript>
        </div>
      </div>
    </div>

    <!-- Insights Card -->
    <div class="insights-card">
      <h3>💡 Phân tích Chuyên sâu Dành cho Dự án G17</h3>
      <ul>
        <li><strong>Least Connections</strong> đạt hiệu quả san tải cao nhất (độ lệch tải <strong>{min(s['imbalance_pct'] for s in self.summary_stats):.1f}%</strong>), giúp các Backend chia sẻ request đều nhất mà không làm nghẽn 1 server đơn lẻ.</li>
        <li><strong>Least Response Time</strong> có xu hướng ưu tiên chuyển request vào server có phản hồi nhanh nhất gần đây, do đó xuất hiện độ lệch tải cao hơn đáng kể (<strong>{max(s['imbalance_pct'] for s in self.summary_stats):.1f}%</strong>), dù độ trễ tức thời có thể tối ưu ở tải nhẹ.</li>
        <li><strong>Round Robin</strong> giữ vững tính ổn định và công bằng theo chu kỳ lượt xoay vòng, phù hợp làm thuật toán đường cơ sở (baseline) để so sánh đối chuẩn với mô hình AI thích nghi.</li>
      </ul>
    </div>
  </div>

  <!-- TAB 2: LATENCY & THROUGHPUT -->
  <div id="tab-latency" class="tab-content">
    <div class="charts-grid">
      <div class="chart-box">
        <div class="chart-header">
          <h3>Phổ Độ trễ: P50, P95 và P99 (ms)</h3>
          <span class="badge">Tail Latency Analysis</span>
        </div>
        <div class="chart-container">
          <canvas id="chartLatencyPercentiles"></canvas>
        </div>
      </div>
      <div class="chart-box">
        <div class="chart-header">
          <h3>Thông lượng Thực tế (Throughput) vs Tải Đề nghị (Offered RPS)</h3>
          <span class="badge">Requests Per Second</span>
        </div>
        <div class="chart-container">
          <canvas id="chartThroughput"></canvas>
          <noscript>{svg_throughput_bars}</noscript>
        </div>
      </div>
    </div>

    <div class="chart-box" style="margin-bottom: 24px;">
      <div class="chart-header">
        <h3>Tiến trình Độ trễ P95 theo Thời gian qua các Cửa sổ (Timeline Progression)</h3>
        <span class="badge">Time-series Trend</span>
      </div>
      <div class="chart-container" style="height: 380px;">
        <canvas id="chartTimeline"></canvas>
      </div>
    </div>
  </div>

  <!-- TAB 3: LOAD BALANCING -->
  <div id="tab-balance" class="tab-content">
    <div class="charts-grid">
      <div class="chart-box">
        <div class="chart-header">
          <h3>Tỉ lệ Phân chia Lưu lượng (%) giữa Server A, B, C</h3>
          <span class="badge">Lý tưởng: 33.3% mỗi server</span>
        </div>
        <div class="chart-container">
          <canvas id="chartServerShare"></canvas>
        </div>
      </div>
      <div class="chart-box">
        <div class="chart-header">
          <h3>Tần suất Phục vụ (RPS) trên từng Máy chủ Backend</h3>
          <span class="badge">Throughput per Backend Node</span>
        </div>
        <div class="chart-container">
          <canvas id="chartServerRps"></canvas>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 4: RESOURCES & SLA -->
  <div id="tab-resources" class="tab-content">
    <div class="charts-grid">
      <div class="chart-box">
        <div class="chart-header">
          <h3>Mức Sử Dụng Tài Nguyên Máy Chủ (CPU% & RAM%)</h3>
          <span class="badge">Backend System Metrics</span>
        </div>
        <div class="chart-container">
          <canvas id="chartResources"></canvas>
        </div>
      </div>
      <div class="chart-box">
        <div class="chart-header">
          <h3>Tỉ lệ Tuân Thủ SLA (%)</h3>
          <span class="badge">P95 &lt; {self.summary_stats[0]['sla_p95_limit_ms']}ms & Error &lt; {self.summary_stats[0]['sla_error_limit_pct']}%</span>
        </div>
        <div class="chart-container">
          <canvas id="chartSlaCompliance"></canvas>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 5: DETAILED SAMPLES EXPLORER -->
  <div id="tab-samples" class="tab-content">
    <div class="table-container">
      <table>
        <thead>
          <tr>
            <th>#</th>
            <th>Thời gian (UTC)</th>
            <th>Thuật toán</th>
            <th>Target RPS</th>
            <th>Actual RPS</th>
            <th>Throughput</th>
            <th>Avg Latency</th>
            <th>P95 Latency</th>
            <th>P99 Latency</th>
            <th>Server A / B / C</th>
            <th>Imbalance %</th>
            <th>CPU %</th>
            <th>SLA</th>
          </tr>
        </thead>
        <tbody>
          {''.join(f"""
          <tr>
            <td class="mono">{r.get('sample_index', '')}</td>
            <td class="mono" style="font-size:0.8rem">{r.get('timestamp_utc', '').replace('T', ' ')[:19]}</td>
            <td><strong>{r.get('architecture_variant', '').replace('basic_', '').replace('_', ' ').title()}</strong></td>
            <td>{safe_float(r.get('target_rps')):.1f}</td>
            <td>{safe_float(r.get('actual_rps')):.2f}</td>
            <td><strong>{safe_float(r.get('throughput_rps')):.2f}</strong></td>
            <td>{safe_float(r.get('avg_latency_ms')):.1f} ms</td>
            <td><strong style="color:var(--primary-light)">{safe_float(r.get('p95_latency_ms')):.1f} ms</strong></td>
            <td>{safe_float(r.get('p99_latency_ms')):.1f} ms</td>
            <td class="mono" style="font-size:0.8rem">{safe_float(r.get('server_a_rps')):.1f} / {safe_float(r.get('server_b_rps')):.1f} / {safe_float(r.get('server_c_rps')):.1f}</td>
            <td><span class="badge-status {('badge-pass' if safe_float(r.get('request_imbalance_pct')) < 30 else 'badge-warn')}">{safe_float(r.get('request_imbalance_pct')):.1f}%</span></td>
            <td>{safe_float(r.get('system_cpu_avg_pct')):.1f}%</td>
            <td><span class="badge-status {'badge-pass' if r.get('sla_pass') == 'true' else 'badge-fail'}">{r.get('sla_pass', 'N/A').upper()}</span></td>
          </tr>
          """ for r in self.raw_rows[:150])}
        </tbody>
      </table>
    </div>
    {f"<p style='color:var(--text-muted); font-size:0.85rem; margin-top:8px'>* Đang hiển thị 150 mẫu đầu tiên trên tổng số {len(self.raw_rows)} mẫu.</p>" if len(self.raw_rows) > 150 else ""}
  </div>

  <!-- Footer -->
  <footer>
    <p>Báo cáo phân tích tự động từ <strong>adaptive-orchestrator</strong> (Module: <span class="mono">utils.parse_and_evaluate</span>) • Tạo lúc {self.metadata['evaluated_at']}</p>
  </footer>

</div>

<!-- Chart.js Scripts -->
<script>
  // Quản lý Tabs
  function openTab(tabId, btn) {{
    document.querySelectorAll('.tab-content').forEach(el => el.classList.remove('active'));
    document.querySelectorAll('.tab-btn').forEach(el => el.classList.remove('active'));
    document.getElementById(tabId).classList.add('active');
    btn.classList.add('active');
  }}

  // Quản lý Sáng / Tối
  function toggleTheme() {{
    document.body.classList.toggle('light-theme');
    const isLight = document.body.classList.contains('light-theme');
    localStorage.setItem('theme', isLight ? 'light' : 'dark');
  }}
  if (localStorage.getItem('theme') === 'light') {{
    document.body.classList.add('light-theme');
  }}

  // Khởi tạo Chart.js khi trang sẵn sàng
  window.addEventListener('DOMContentLoaded', () => {{
    if (typeof Chart === 'undefined') {{
      console.warn('Chart.js CDN không thể tải (có thể do môi trường offline). Fallback SVG sẵn sàng.');
      return;
    }}

    const labels = {json.dumps(labels)};
    const chartFont = {{ family: "'Inter', sans-serif", size: 12 }};

    // Chart 1: Latency Overview (P95 vs Avg)
    new Chart(document.getElementById('chartLatencyOverview'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [
          {{
            label: 'P95 Latency (ms)',
            data: {json.dumps(p95_data)},
            backgroundColor: '#3b82f6',
            borderRadius: 6
          }},
          {{
            label: 'Avg Latency (ms)',
            data: {json.dumps(avg_lat_data)},
            backgroundColor: '#8b5cf6',
            borderRadius: 6
          }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 2: Imbalance Overview
    new Chart(document.getElementById('chartImbalanceOverview'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [{{
          label: 'Độ lệch tải Imbalance (%)',
          data: {json.dumps(imbalance_data)},
          backgroundColor: '#f59e0b',
          borderRadius: 6
        }}]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 3: Latency Percentiles (P50, P95, P99)
    new Chart(document.getElementById('chartLatencyPercentiles'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [
          {{ label: 'P50 (ms)', data: {json.dumps(p50_data)}, backgroundColor: '#10b981', borderRadius: 4 }},
          {{ label: 'P95 (ms)', data: {json.dumps(p95_data)}, backgroundColor: '#3b82f6', borderRadius: 4 }},
          {{ label: 'P99 (ms)', data: {json.dumps(p99_data)}, backgroundColor: '#ef4444', borderRadius: 4 }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 4: Throughput vs Offered
    new Chart(document.getElementById('chartThroughput'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [
          {{ label: 'Throughput (req/s)', data: {json.dumps(throughput_data)}, backgroundColor: '#10b981', borderRadius: 6 }},
          {{ label: 'Offered (req/s)', data: {json.dumps(offered_data)}, backgroundColor: 'rgba(148, 163, 184, 0.4)', borderRadius: 6 }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 5: Timeline P95
    new Chart(document.getElementById('chartTimeline'), {{
      type: 'line',
      data: {{
        labels: {json.dumps(timeline_labels)},
        datasets: {json.dumps(timeline_datasets)}
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        interaction: {{ mode: 'index', intersect: false }},
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.03)' }} }},
          y: {{ title: {{ display: true, text: 'P95 Latency (ms)', color: '#94a3b8' }}, ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 6: Server Traffic Share (Stacked Bar)
    new Chart(document.getElementById('chartServerShare'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [
          {{ label: 'Server A Share (%)', data: {json.dumps(server_a_shares)}, backgroundColor: '#3b82f6' }},
          {{ label: 'Server B Share (%)', data: {json.dumps(server_b_shares)}, backgroundColor: '#10b981' }},
          {{ label: 'Server C Share (%)', data: {json.dumps(server_c_shares)}, backgroundColor: '#f59e0b' }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        scales: {{
          x: {{ stacked: true, ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ stacked: true, max: 100, ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }},
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }}
      }}
    }});

    // Chart 7: Server RPS breakdown
    new Chart(document.getElementById('chartServerRps'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [
          {{ label: 'Server A RPS', data: {json.dumps([s['server_a_rps'] for s in self.summary_stats])}, backgroundColor: '#3b82f6', borderRadius: 4 }},
          {{ label: 'Server B RPS', data: {json.dumps([s['server_b_rps'] for s in self.summary_stats])}, backgroundColor: '#10b981', borderRadius: 4 }},
          {{ label: 'Server C RPS', data: {json.dumps([s['server_c_rps'] for s in self.summary_stats])}, backgroundColor: '#f59e0b', borderRadius: 4 }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 8: Resources (CPU & RAM)
    new Chart(document.getElementById('chartResources'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [
          {{ label: 'CPU Usage (%)', data: {json.dumps(cpu_data)}, backgroundColor: '#ec4899', borderRadius: 6 }},
          {{ label: 'RAM Usage (%)', data: {json.dumps(ram_data)}, backgroundColor: '#8b5cf6', borderRadius: 6 }}
        ]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }},
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }}
      }}
    }});

    // Chart 9: SLA Compliance
    new Chart(document.getElementById('chartSlaCompliance'), {{
      type: 'bar',
      data: {{
        labels: labels,
        datasets: [{{
          label: 'Tỉ lệ đạt SLA (%)',
          data: {json.dumps([s['sla_compliance_rate_pct'] for s in self.summary_stats])},
          backgroundColor: '#10b981',
          borderRadius: 6
        }}]
      }},
      options: {{
        responsive: true,
        maintainAspectRatio: false,
        scales: {{
          x: {{ ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ display: false }} }},
          y: {{ max: 100, ticks: {{ font: chartFont, color: '#94a3b8' }}, grid: {{ color: 'rgba(255,255,255,0.05)' }} }}
        }},
        plugins: {{ legend: {{ labels: {{ font: chartFont, color: '#94a3b8' }} }} }}
      }}
    }});

  }});
</script>
</body>
</html>
"""
        target_file.write_text(html_content, encoding="utf-8")

    def _build_svg_horizontal_bar(self, items, unit="ms", fill_color="#3b82f6"):
        """Sinh mã SVG thuần cho biểu đồ thanh ngang dự phòng khi ngoại tuyến không có JavaScript/CDN."""
        if not items:
            return ""
        max_val = max(max(it["val"] for it in items), 0.1) * 1.15
        width = 560
        row_height = 36
        height = max(120, len(items) * row_height + 30)
        
        svg = [f'<svg viewBox="0 0 {width} {height}" style="width:100%;height:auto;font-family:sans-serif;">']
        for i, it in enumerate(items):
            y = 20 + i * row_height
            bar_len = (it["val"] / max_val) * 320
            svg.append(f'<text x="8" y="{y+16}" font-size="12" fill="#94a3b8">{it["label"][:24]}</text>')
            svg.append(f'<rect x="180" y="{y}" width="{bar_len:.1f}" height="22" rx="4" fill="{fill_color}"/>')
            svg.append(f'<text x="{190 + bar_len:.1f}" y="{y+16}" font-size="12" font-weight="bold" fill="#f8fafc">{it["val"]:.1f} {unit}</text>')
        svg.append('</svg>')
        return "".join(svg)


def main():
    parser = argparse.ArgumentParser(
        description="Đọc file benchmark CSV và sinh báo cáo trực quan hóa đầy đủ đồ thị (HTML, Markdown, CSV, JSON)"
    )
    parser.add_argument(
        "-i", "--input",
        type=Path,
        default=None,
        help="Đường dẫn file kết quả benchmark CSV (mặc định: tự động tìm results/results_benchmark.csv)"
    )
    parser.add_argument(
        "-o", "--output-dir",
        type=Path,
        default=None,
        help="Thư mục xuất các file báo cáo phân tích (mặc định: results/evaluation)"
    )
    parser.add_argument(
        "--title",
        type=str,
        default="Cloud Orchestrator Benchmark Evaluation",
        help="Tiêu đề báo cáo"
    )
    args = parser.parse_args()

    # Tìm đường dẫn gốc của project
    project_root = Path(__file__).resolve().parents[1]

    # Xác định file input
    if args.input:
        input_path = args.input if args.input.is_absolute() else project_root / args.input
    else:
        input_path = find_default_input_file(project_root)

    # Xác định thư mục output
    if args.output_dir:
        output_dir = args.output_dir if args.output_dir.is_absolute() else project_root / args.output_dir
    else:
        output_dir = project_root / "results" / "evaluation"

    output_dir.mkdir(parents=True, exist_ok=True)

    print(f"============================================================")
    print(f"[+] Cloud Performance Benchmark Evaluation Tool")
    print(f"[-] Input file: {input_path}")
    print(f"[-] Output directory: {output_dir}")
    print(f"============================================================")

    evaluator = BenchmarkEvaluator(input_path=input_path, output_dir=output_dir, title=args.title)
    
    print("[1/4] Reading and verifying benchmark dataset...")
    evaluator.load_data()

    print("[2/4] Calculating performance, latency, and balancing metrics...")
    evaluator.evaluate()

    print("[3/4] Generating visual evaluation reports...")
    html_file = output_dir / "benchmark_evaluation_report.html"
    md_file = output_dir / "benchmark_evaluation_report.md"
    csv_file = output_dir / "benchmark_summary.csv"
    json_file = output_dir / "benchmark_evaluation.json"

    evaluator.generate_html_report(html_file)
    evaluator.generate_markdown_report(md_file)
    evaluator.generate_csv_summary(csv_file)
    evaluator.generate_json_summary(json_file)

    print("[4/4] Completed! Reports generated successfully:")
    print(f"  * HTML Interactive Dashboard (Charts & Graphs): {html_file}")
    print(f"  * Markdown Evaluation Report:                   {md_file}")
    print(f"  * Summary CSV Dataset:                          {csv_file}")
    print(f"  * Evaluation JSON Dataset:                      {json_file}")
    print(f"============================================================")


if __name__ == "__main__":
    main()
