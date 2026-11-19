"""
python utils/parse_and_evaluate.py
"""

import argparse
import csv
import math
import re
from collections import defaultdict
from pathlib import Path
import math
import pandas as pd
import matplotlib.pyplot as plt

WORKLOADS = ["Low", "Medium", "High", "Ramp-up", "Burst"]

BACKENDS = ["server_a", "server_b", "server_c"]

# Các metric được ánh xạ trực tiếp với tên cột trong CSV.
METRICS = [
    # Performance
    ("Throughput (TP) [req/s]", "throughput_rps"),
    ("Average Latency (L_avg) [ms]", "avg_latency_ms"),
    ("P50 Latency [ms]", "p50_latency_ms"),
    ("P95 Latency [ms]", "p95_latency_ms"),
    ("P99 Latency [ms]", "p99_latency_ms"),

    # Reliability and SLA
    ("Error Rate (ER) [%]", "error_rate_pct"),
    ("SLA Pass Rate (SPR) [%]", "sla_pass_rate_pct"),
    ("SLA Evaluated Requests", "n_sla_evaluated"),
    ("SLA Passed Requests", "n_sla_pass"),
    ("SLA P95 Threshold [ms]", "sla_p95_limit_ms"),
    ("SLA Error Threshold [%]", "sla_error_limit_pct"),
    ("SLA Window Compliance [%]", "sla_compliance_rate_pct"),

    # Request distribution
    ("Request Share per Backend - A [%]", "server_a_request_share_pct"),
    ("Request Share per Backend - B [%]", "server_b_request_share_pct"),
    ("Request Share per Backend - C [%]", "server_c_request_share_pct"),
    ("Load Imbalance (LI: CV)", "load_imbalance_cv"),
    ("Request Imbalance [%]", "request_imbalance_pct"),

    # Active requests per backend
    ("ARpB Instant - A", "server_a_active_requests"),
    ("ARpB Instant - B", "server_b_active_requests"),
    ("ARpB Instant - C", "server_c_active_requests"),
    ("ARpB Average - A", "server_a_active_requests_avg"),
    ("ARpB Average - B", "server_b_active_requests_avg"),
    ("ARpB Average - C", "server_c_active_requests_avg"),
    ("ARpB Maximum - A", "server_a_active_requests_max"),
    ("ARpB Maximum - B", "server_b_active_requests_max"),
    ("ARpB Maximum - C", "server_c_active_requests_max"),

    # CPU per backend
    ("CPU_BA Average - A [%]", "server_a_cpu_pct"),
    ("CPU_BA Average - B [%]", "server_b_cpu_pct"),
    ("CPU_BA Average - C [%]", "server_c_cpu_pct"),
    ("System CPU Average [%]", "system_cpu_avg_pct"),
    ("Gateway Overhead [ms; N/A unless directly measured]", "gateway_overhead_ms"),

    # RAM per backend
    ("RAM_BA Instant - A [MB]", "server_a_ram_mb"),
    ("RAM_BA Instant - B [MB]", "server_b_ram_mb"),
    ("RAM_BA Instant - C [MB]", "server_c_ram_mb"),
    ("RAM_BA Average - A [MB]", "server_a_ram_avg_mb"),
    ("RAM_BA Average - B [MB]", "server_b_ram_avg_mb"),
    ("RAM_BA Average - C [MB]", "server_c_ram_avg_mb"),
    ("RAM_BA Maximum - A [MB]", "server_a_ram_max_mb"),
    ("RAM_BA Maximum - B [MB]", "server_b_ram_max_mb"),
    ("RAM_BA Maximum - C [MB]", "server_c_ram_max_mb"),
    ("System RAM Average [%]", "system_ram_avg_pct"),

    # Backend topology
    ("Number of Backends (N_backend)", "n_backend"),

    # Request counts
    ("Planned Requests (N_planned)", "n_planned"),
    ("Sent Requests (N_sent)", "n_sent"),
    ("Successful Requests (N_success)", "n_success"),
    ("Failed Requests (N_failed)", "n_failed"),
    ("Completed Requests (N_completed)", "n_completed"),
    ("Unresolved Requests (N_unresolved)", "n_unresolved"),
    ("Skipped Requests (N_skipped)", "n_skipped"),

    # Rates
    ("Completion Rate [%]", "completion_rate_pct"),
    ("Success Rate [%]", "success_rate_pct"),
    ("Unresolved Rate [%]", "unresolved_rate_pct"),
    ("Actual Request Rate [req/s]", "actual_rps"),
    ("Target Request Rate [req/s]", "target_rps"),
    ("Window Duration [s]", "window_sec"),

    # Adaptation and recovery
    ("Adaptation Time (AT) [ms]", "adaptation_time_ms"),
    ("Recovery Time (RT) [ms]", "recovery_time_ms"),
]

def to_float(value):
    """Chuyển giá trị CSV thành float; dữ liệu không hợp lệ trả về None."""
    if value is None:
        return None

    value = str(value).strip()

    if value == "":
        return None

    try:
        number = float(value)
        if math.isfinite(number):
            return number
    except (ValueError, TypeError):
        pass

    return None


def mean(values):
    """Tính trung bình, bỏ qua các giá trị thiếu hoặc không hợp lệ."""
    valid = [v for v in values if v is not None]

    if not valid:
        return None

    return sum(valid) / len(valid)


def format_value(value):
    if value is None:
        return "N/A"

    return f"{value:.4f}".rstrip("0").rstrip(".")


def safe_filename(name):
    """Loại bỏ ký tự không phù hợp khi tạo tên file."""
    return re.sub(r'[\\/:*?"<>|]', "_", str(name)).strip()


def normalize_workload(value):
    if value is None:
        return None

    value = str(value).strip().lower()

    mapping = {
        "low": "Low",
        "medium": "Medium",
        "high": "High",
        "ramp-up": "Ramp-up",
        "ramp_up": "Ramp-up",
        "rampup": "Ramp-up",
        "burst": "Burst",
    }

    return mapping.get(value)


def read_csv(input_path):
    """Đọc toàn bộ dữ liệu CSV."""
    with open(input_path, "r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)

        if not reader.fieldnames:
            raise ValueError("CSV không có header.")

        rows = list(reader)
        columns = set(reader.fieldnames)

    return rows, columns


def get_metric_value(row, metric_name, columns):
    """
    Lấy giá trị metric từ một dòng CSV.

    RAM ưu tiên cột ram_avg_mb.
    Nếu không có dữ liệu, sử dụng ram_mb.
    """

    if metric_name.endswith("_ram_avg_mb"):
        value = to_float(row.get(metric_name))

        if value is None:
            fallback = metric_name.replace(
                "_ram_avg_mb", "_ram_mb"
            )
            value = to_float(row.get(fallback))

        return value

    return to_float(row.get(metric_name))


def calculate_metric(rows, metric_name, columns):
    """
    Tính trung bình metric trên các cửa sổ đo.

    AT/RT chỉ lấy các cửa sổ có sự kiện hoàn tất.
    SLA window compliance là tỷ lệ cửa sổ đạt SLA.
    Giá trị không có mẫu hợp lệ được giữ là N/A.
    """

    if metric_name in SUM_METRICS:
        valid = [to_float(row.get(metric_name)) for row in rows]
        valid = [x for x in valid if x is not None]
        return sum(valid) if valid else None

    if metric_name in RATIO_METRICS:
        numerator, denominator = RATIO_METRICS[metric_name]
        pairs = [(to_float(r.get(numerator)), to_float(r.get(denominator))) for r in rows]
        pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
        den = sum(b for _, b in pairs)
        return 100.0 * sum(a for a, _ in pairs) / den if den > 0 else None

    if metric_name in {"throughput_rps", "actual_rps", "target_rps"}:
        count_key = {"throughput_rps": "n_success", "actual_rps": "n_sent"}.get(metric_name)
        if count_key:
            count = sum(to_float(r.get(count_key)) or 0.0 for r in rows)
            seconds = sum(to_float(r.get("window_sec")) or 0.0 for r in rows)
            return count / seconds if seconds > 0 else None

    if metric_name.endswith("_request_share_pct"):
        prefix = metric_name.replace("_request_share_pct", "")
        numerator = sum(to_float(r.get(prefix + "_request_count")) or 0 for r in rows)
        denominator = sum(sum(to_float(r.get(f"server_{sid}_request_count")) or 0 for sid in "abc") for r in rows)
        return numerator / denominator * 100.0 if denominator > 0 else None

    if metric_name == "sla_compliance_rate_pct":
        evaluated = []

        for row in rows:
            value = str(row.get("sla_pass", "")).strip().lower()

            if value in {"true", "1", "yes", "pass"}:
                evaluated.append(1.0)
            elif value in {"false", "0", "no", "fail"}:
                evaluated.append(0.0)

        if not evaluated:
            return None

        return mean(evaluated) * 100.0

    values = []

    for row in rows:
        value = get_metric_value(row, metric_name, columns)

        if value is not None:
            values.append(value)

    return mean(values)

# Throughput, event counts and rate denominators must be aggregated over the
# underlying requests/time, not averaged as percentages from unequal windows.
COUNT_METRICS = {
    "n_backend", "n_planned", "n_sent", "n_success", "n_failed", "n_completed",
    "n_unresolved", "n_skipped", "n_sla_evaluated", "n_sla_pass",
    "total_requests", "success_requests", "failed_requests",
    "server_a_request_count", "server_b_request_count", "server_c_request_count",
    "server_a_error_count", "server_b_error_count", "server_c_error_count",
}
SUM_METRICS = COUNT_METRICS - {"n_backend"}
RATIO_METRICS = {
    "error_rate_pct": ("n_failed", "n_sent"),
    "sla_pass_rate_pct": ("n_sla_pass", "n_sla_evaluated"),
    "completion_rate_pct": ("n_completed", "n_sent"),
    "success_rate_pct": ("n_success", "n_sent"),
    "unresolved_rate_pct": ("n_unresolved", "n_sent"),
}


def build_markdown(algorithm, workload_data, columns):
    """Tạo Markdown chỉ gồm một bảng."""

    lines = []

    lines.append("| Metric | " + " | ".join(WORKLOADS) + " |")
    lines.append(
        "|---|"
        + "|".join(["---:"] * len(WORKLOADS))
        + "|"
    )

    reported = {name for _, name in METRICS}
    metadata = {"benchmark_id", "scenario_id", "run_id", "repeat_index", "seed",
                "timestamp_utc", "sample_index", "architecture", "architecture_variant",
                "controller_policy", "model_name", "model_version", "workload", "pattern",
                "phase", "selected_action", "notes", "sla_pass"}
    extra_metrics = [(col.replace("_", " ").title(), col) for col in sorted(columns)
                     if col not in reported and col not in metadata
                     and any(to_float(r.get(col)) is not None
                             for group in workload_data.values() for r in group)]
    for metric_label, metric_column in METRICS + extra_metrics:
        cells = []

        for workload in WORKLOADS:
            rows = workload_data.get(workload, [])

            value = calculate_metric(
                rows,
                metric_column,
                columns
            )

            cells.append(format_value(value))

        lines.append(
            "| "
            + metric_label
            + " | "
            + " | ".join(cells)
            + " |"
        )

    return "\n".join(lines) + "\n"


def parse_and_evaluate(input_path, output_dir):
    rows, columns = read_csv(input_path)

    required_columns = {
        "architecture_variant",
        "workload",
    }

    missing = required_columns - columns

    if missing:
        raise ValueError(
            "CSV thiếu các cột bắt buộc: "
            + ", ".join(sorted(missing))
        )

    # Nhóm dữ liệu theo thuật toán và trạng thái tải.
    grouped = defaultdict(
        lambda: defaultdict(list)
    )

    algorithms = set()

    for row in rows:
        algorithm = row.get("architecture_variant", "").strip()
        workload = normalize_workload(row.get("workload"))

        if not algorithm or not workload:
            continue

        algorithms.add(algorithm)
        grouped[algorithm][workload].append(row)

    if not algorithms:
        raise ValueError(
            "Không tìm thấy thuật toán hoặc trạng thái tải hợp lệ."
        )

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Xóa các file Markdown cũ để tránh giữ lại kết quả của lần chạy trước.
    for old_file in output_dir.glob("*.md"):
        old_file.unlink()

    for algorithm in sorted(algorithms):
        markdown = build_markdown(
            algorithm,
            grouped[algorithm],
            columns
        )

        output_file = (
            output_dir / f"{safe_filename(algorithm)}.md"
        )

        output_file.write_text(
            markdown,
            encoding="utf-8"
        )

        print(f"Created: {output_file}")

    print(f"\nCompleted: {len(algorithms)} algorithms.")
    print(f"Output directory: {output_dir.resolve()}")
    # Feed the measured windows into the existing weighted scoring engine.
    try:
        from .score_benchmark import score_csv
    except ImportError:
        from score_benchmark import score_csv
    score_file = output_dir / "scores.csv"
    print(f"Score evaluation: {score_csv(Path(input_path), score_file)} run/phase groups -> {score_file}")


def plot_evaluation_comparison(
    evaluation_dir="results/evaluation",
    states=("Low", "Medium", "High", "Ramp-up", "Burst"),
    plots_per_figure=4,
    dpi=300
):
    """
    Đọc các file Markdown trong evaluation_dir,
    vẽ đồ thị so sánh metric giữa các thuật toán.

    Mỗi figure gồm tối đa 4 đồ thị.
    Các figure được lưu trực tiếp trong evaluation_dir.
    """

    evaluation_dir = Path(evaluation_dir)

    if not evaluation_dir.exists():
        raise FileNotFoundError(
            f"Không tìm thấy folder: {evaluation_dir}"
        )

    md_files = sorted(evaluation_dir.glob("*.md"))

    if not md_files:
        raise FileNotFoundError(
            f"Không tìm thấy file Markdown trong {evaluation_dir}"
        )

    # metric -> algorithm -> state -> value
    metrics_data = {}

    def extract_value(cell):
        """Trích xuất giá trị số từ một ô Markdown."""

        cell = cell.strip()

        if not cell or cell.upper() in {"N/A", "NA", "-", "NONE"}:
            return None

        # Loại bỏ dấu phẩy phân cách hàng nghìn
        cell = cell.replace(",", "")

        # Lấy các giá trị số trong ô
        numbers = re.findall(
            r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?",
            cell
        )

        if not numbers:
            return None

        values = [float(number) for number in numbers]

        # Nếu ô chứa nhiều giá trị (ví dụ backend A/B/C),
        # lấy trung bình các giá trị số trong ô.
        return sum(values) / len(values)

    # Đọc tất cả file Markdown
    for md_file in md_files:

        algorithm = md_file.stem

        content = md_file.read_text(encoding="utf-8")

        for line in content.splitlines():

            line = line.strip()

            # Chỉ xử lý các dòng trong bảng Markdown
            if not line.startswith("|"):
                continue

            cells = [
                cell.strip()
                for cell in line.strip("|").split("|")
            ]

            if len(cells) < len(states) + 1:
                continue

            metric = cells[0]

            # Bỏ qua dòng tiêu đề và dòng phân cách
            if (
                metric.lower() in {"metric", "metrics"}
                or re.fullmatch(r"[-:\s]+", metric)
            ):
                continue

            # Chỉ lấy các cột trạng thái được yêu cầu
            state_values = {}

            for index, state in enumerate(states, start=1):

                if index >= len(cells):
                    state_values[state] = None
                else:
                    state_values[state] = extract_value(
                        cells[index]
                    )

            if metric not in metrics_data:
                metrics_data[metric] = {}

            metrics_data[metric][algorithm] = state_values

    if not metrics_data:
        raise ValueError(
            "Không đọc được bảng metric từ các file Markdown."
        )

    # Sắp xếp metric để kết quả ổn định
    metric_names = sorted(metrics_data.keys())

    # Chia metric thành từng nhóm, mỗi nhóm tối đa 4 metric
    total_figures = math.ceil(
        len(metric_names) / plots_per_figure
    )

    plt.rcParams.update({
        "font.size": 9,
        "axes.titlesize": 11,
        "axes.labelsize": 9,
        "legend.fontsize": 8
    })

    for figure_index in range(total_figures):

        start = figure_index * plots_per_figure
        end = start + plots_per_figure

        current_metrics = metric_names[start:end]

        fig, axes = plt.subplots(
            2,
            2,
            figsize=(15, 10)
        )

        axes = axes.flatten()

        for plot_index, metric in enumerate(current_metrics):

            ax = axes[plot_index]

            for algorithm, state_data in metrics_data[metric].items():

                values = [
                    state_data.get(state)
                    for state in states
                ]

                # Chuyển None thành NaN để matplotlib bỏ qua
                values = [
                    float("nan") if value is None else value
                    for value in values
                ]

                ax.plot(
                    states,
                    values,
                    marker="o",
                    linewidth=1.8,
                    markersize=5,
                    label=algorithm
                )

            ax.set_title(metric)
            ax.set_xlabel("Workload State")
            ax.set_ylabel("Value")
            ax.grid(True, linestyle="--", alpha=0.4)
            ax.legend(loc="best")
            ax.tick_params(axis="x", rotation=15)

        # Ẩn các subplot không sử dụng
        for unused_index in range(
            len(current_metrics),
            len(axes)
        ):
            axes[unused_index].set_visible(False)

        fig.tight_layout()

        output_path = evaluation_dir / (
            f"comparison_{figure_index + 1:02d}.png"
        )

        fig.savefig(
            output_path,
            dpi=dpi,
            bbox_inches="tight"
        )

        plt.close(fig)

        print(f"Saved: {output_path}")

    print(
        f"\nHoàn thành: {total_figures} figures, "
        f"{len(metric_names)} metrics, "
        f"{len(md_files)} algorithms."
    )


def main():
    parser = argparse.ArgumentParser(
        description="Parse benchmark CSV and generate Markdown metric tables."
    )

    parser.add_argument(
        "-i",
        "--input",
        default="results/results_benchmark.csv",
        help="Đường dẫn CSV đầu vào."
    )

    parser.add_argument(
        "-o",
        "--output",
        default="results/evaluation",
        help="Thư mục chứa các file Markdown."
    )

    args = parser.parse_args()

    input_path = Path(args.input)

    if not input_path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy file CSV: {input_path}"
        )

    parse_and_evaluate(
        input_path,
        args.output
    )


if __name__ == "__main__":
    main()
    # Optional charts may be generated separately using plot_evaluation_comparison().