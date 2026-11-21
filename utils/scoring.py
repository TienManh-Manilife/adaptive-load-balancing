"""
scoring.py — Chuẩn hóa metric, tính điểm tổng hợp và xếp hạng kiến trúc.
===========================================================================
Tuần 5 – Nhóm G17, Các vấn đề hiện đại CNTT, UET.

Quy ước
-------
- Điểm chuẩn hóa: 0 = kém nhất, 100 = tốt nhất.
- Mỗi metric có "chiều" rõ ràng:
    + "lower_is_better"  (latency, error rate, CPU, RAM, imbalance, AT, RT)
    + "higher_is_better" (throughput, SLA compliance rate)
- Trọng số mặc định bao gồm SLA, hiệu năng, cân bằng tải, tài nguyên,
  khả năng thích nghi (AT) và phục hồi (RT).
- Rerank chỉ so sánh các kết quả cùng điều kiện benchmark
  (scenario_family, workload, target_rps).
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple


# ---------------------------------------------------------------------------
# Định nghĩa metric: tên, chiều, khoảng tham chiếu, giải thích
# ---------------------------------------------------------------------------

# Mỗi entry:  (tên metric, chiều, min_ref, max_ref, giải thích)
#
# min_ref, max_ref: khoảng tham chiếu dùng cho linear scaling.
#   - Với "lower_is_better": giá trị <= min_ref -> 100, >= max_ref -> 0.
#   - Với "higher_is_better": giá trị >= max_ref -> 100, <= min_ref -> 0.
#
# Lý do chọn khoảng:
#   - Latency: SLA thường yêu cầu P95 < 300ms (đã có sla_p95_limit_ms),
#     nên avg_latency 0-500ms là phạm vi thực tế cho hệ thống web phân tán.
#   - P95, P99: khoảng rộng hơn vì percentile cao luôn lớn hơn avg.
#   - Error rate: 0% là lý tưởng, > 5% là nghiêm trọng (SLA thường < 1%).
#   - Throughput ratio: tỷ lệ throughput/target. 100% là đạt tải mong muốn.
#   - CPU/RAM: 0% rảnh hoàn toàn, 100% bão hòa.
#   - Imbalance: 0% cân bằng hoàn hảo, 100% lệch hoàn toàn.
#   - SLA compliance: 0-100%, cao hơn là tốt.

METRIC_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "name": "avg_latency_ms",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 500.0,
        "explanation": (
            "Độ trễ trung bình end-to-end. Thấp hơn => trải nghiệm người dùng tốt hơn. "
            "Khoảng 0-500ms bao phủ từ light workload (~30ms) đến heavy overload (~500ms+)."
        ),
    },
    {
        "name": "mean_window_p95_ms",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 1000.0,
        "explanation": (
            "Trung bình P95 latency các cửa sổ đo. Phản ánh tail latency. "
            "SLA thường giới hạn P95 < 300ms; khoảng 0-1000ms cho phép đánh giá "
            "cả trường hợp quá tải."
        ),
    },
    {
        "name": "mean_window_p99_ms",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 2000.0,
        "explanation": (
            "Trung bình P99 latency. Tail latency nặng hơn P95. "
            "Khoảng rộng hơn (0-2000ms) vì P99 thường gấp 2-3x P95."
        ),
    },
    {
        "name": "error_rate_pct",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 5.0,
        "explanation": (
            "Tỷ lệ lỗi (%). SLA thường yêu cầu < 1%. "
            ">5% coi như dịch vụ không khả dụng."
        ),
    },
    {
        "name": "throughput_ratio",
        "direction": "higher_is_better",
        "min_ref": 0.0,
        "max_ref": 1.0,
        "explanation": (
            "Tỷ lệ throughput thực / target RPS. Giá trị 1.0 (100%) nghĩa là "
            "hệ thống phục vụ đủ tải yêu cầu. Metric dẫn xuất, tính từ "
            "throughput_rps / target_rps trong dữ liệu benchmark."
        ),
    },
    {
        "name": "cpu_pct",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 100.0,
        "explanation": (
            "CPU trung bình hệ thống (%). Thấp hơn => còn headroom cho burst. "
            "Khoảng tự nhiên 0-100%."
        ),
    },
    {
        "name": "ram_pct",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 100.0,
        "explanation": (
            "RAM trung bình hệ thống (%). Tương tự CPU, thấp hơn là tốt hơn."
        ),
    },
    {
        "name": "overall_request_imbalance_pct",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 100.0,
        "explanation": (
            "Độ lệch phân phối request giữa các backend (%). "
            "0% = cân bằng hoàn hảo, 100% = toàn bộ tải dồn vào 1 server."
        ),
    },
    {
        "name": "adaptation_time_ms",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 10000.0,
        "explanation": (
            "Thời gian từ lúc workload chuyển phase đến khi Policy giữ ổn định "
            "quyết định algorithm/weights qua ít nhất 3 mẫu liên tiếp."
        ),
    },
    {
        "name": "recovery_time_ms",
        "direction": "lower_is_better",
        "min_ref": 0.0,
        "max_ref": 30000.0,
        "explanation": (
            "Thời gian từ lúc backend failure đến khi có ít nhất 5 request thành công liên tiếp "
            "sau khi backend được khôi phục."
        ),
    },
    {
        "name": "sla_compliance_rate_pct",
        "direction": "higher_is_better",
        "min_ref": 0.0,
        "max_ref": 100.0,
        "explanation": (
            "Tỷ lệ cửa sổ đo đạt SLA (%). Trực tiếp đo khả năng tuân thủ cam kết "
            "dịch vụ. 100% = toàn bộ cửa sổ pass SLA."
        ),
    },
]

# Tra cứu nhanh theo tên metric
_METRIC_MAP: Dict[str, Dict[str, Any]] = {m["name"]: m for m in METRIC_DEFINITIONS}

# Fixed before comparing runs, independent of how many reruns are added.
RECOVERY_PENALTY_MS = _METRIC_MAP["recovery_time_ms"]["max_ref"]

# SLA is a gate: a high aggregate score cannot compensate for repeated
# violations. The 95% compliance floor is an initial project objective.
MIN_SLA_COMPLIANCE_RATE_PCT = 95.0
DEFAULT_SLA_P95_LIMIT_MS = 300.0
DEFAULT_SLA_ERROR_LIMIT_PCT = 1.0


# ---------------------------------------------------------------------------
# Trọng số mặc định
# ---------------------------------------------------------------------------
# Phân bổ dựa trên bốn nhóm ưu tiên:
#
# 1. SLA & Reliability (33%): error_rate (14%) + sla_compliance (19%).
# 2. Hiệu năng / Latency (27%): avg_latency (11%) + p95 (9%) + p99 (7%).
# 3. Throughput & Cân bằng tải (18%): throughput_ratio (11%) + imbalance (7%).
# 4. Tài nguyên (13%): CPU (7%) + RAM (6%).
# 5. Thích nghi & phục hồi (9%): AT (4.5%) + RT (4.5%).
# Tổng = 100%. Metric N/A được loại khỏi mẫu số và các trọng số còn lại
# được chuẩn hóa lại; cần ghi nhận coverage khi so sánh các kiến trúc.

DEFAULT_WEIGHTS: Dict[str, float] = {
    "avg_latency_ms": 0.11,
    "mean_window_p95_ms": 0.09,
    "mean_window_p99_ms": 0.07,
    "error_rate_pct": 0.14,
    "throughput_ratio": 0.11,
    "cpu_pct": 0.07,
    "ram_pct": 0.06,
    "overall_request_imbalance_pct": 0.07,
    "sla_compliance_rate_pct": 0.19,
    "adaptation_time_ms": 0.045,
    "recovery_time_ms": 0.045,
}


# ---------------------------------------------------------------------------
# Hàm chuẩn hóa từng metric
# ---------------------------------------------------------------------------

def normalize_metric(value: Optional[float], metric_name: str,
                     min_ref: Optional[float] = None,
                     max_ref: Optional[float] = None) -> Optional[float]:
    """Chuyển giá trị metric về thang 0–100.

    Parameters
    ----------
    value : float | None
        Giá trị gốc. None / NaN / Inf trả về None (không đánh giá được).
    metric_name : str
        Tên metric trong METRIC_DEFINITIONS.
    min_ref, max_ref : float | None
        Ghi đè khoảng tham chiếu nếu cần. Mặc định lấy từ METRIC_DEFINITIONS.

    Returns
    -------
    float trong [0, 100] hoặc None nếu không tính được.
    """
    if value is None:
        return None
    if not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value):
        return None

    defn = _METRIC_MAP.get(metric_name)
    if defn is None:
        raise ValueError(f"Metric '{metric_name}' không có trong METRIC_DEFINITIONS.")

    lo = min_ref if min_ref is not None else defn["min_ref"]
    hi = max_ref if max_ref is not None else defn["max_ref"]

    if hi == lo:
        # Khoảng suy biến: nếu value == lo, coi là tốt nhất.
        return 100.0 if value == lo else 0.0

    # Clamp về [lo, hi] rồi scale tuyến tính.
    clamped = max(lo, min(hi, float(value)))
    ratio = (clamped - lo) / (hi - lo)  # 0..1

    if defn["direction"] == "lower_is_better":
        # ratio = 0 (= lo, tốt nhất) -> 100; ratio = 1 (= hi, tệ nhất) -> 0
        score = (1.0 - ratio) * 100.0
    else:
        # ratio = 1 (= hi, tốt nhất) -> 100; ratio = 0 (= lo, tệ nhất) -> 0
        score = ratio * 100.0

    return round(score, 2)


def normalize_all(metrics: Dict[str, Optional[float]],
                  overrides: Optional[Dict[str, Dict[str, float]]] = None,
                  ) -> Dict[str, Optional[float]]:
    """Chuẩn hóa tất cả metric được định nghĩa.

    Parameters
    ----------
    metrics : dict
        Mapping tên metric -> giá trị gốc. Metric thiếu được bỏ qua (trả None).
        Ngoài các metric trong METRIC_DEFINITIONS, hàm tự tính ``throughput_ratio``
        từ ``throughput_rps`` và ``target_rps`` nếu có.
    overrides : dict | None
        ``{metric_name: {"min_ref": ..., "max_ref": ...}}`` để ghi đè khoảng tham chiếu.

    Returns
    -------
    dict  {metric_name: score 0–100 | None}
    """
    overrides = overrides or {}
    working = dict(metrics)

    # Tính throughput_ratio nếu chưa có
    if "throughput_ratio" not in working:
        tp = working.get("throughput_rps")
        target = working.get("target_rps")
        if tp is not None and target is not None and target > 0:
            working["throughput_ratio"] = tp / target
        else:
            working["throughput_ratio"] = None

    result: Dict[str, Optional[float]] = {}
    for defn in METRIC_DEFINITIONS:
        name = defn["name"]
        raw = working.get(name)
        ov = overrides.get(name, {})
        result[name] = normalize_metric(
            raw, name,
            min_ref=ov.get("min_ref"),
            max_ref=ov.get("max_ref"),
        )
    return result


# ---------------------------------------------------------------------------
# Điểm tổng hợp có trọng số
# ---------------------------------------------------------------------------

def composite_score(normalized: Dict[str, Optional[float]],
                    weights: Optional[Dict[str, float]] = None,
                    ) -> Optional[float]:
    """Tính điểm tổng hợp từ các metric đã chuẩn hóa.

    Parameters
    ----------
    normalized : dict
        Output từ ``normalize_all()`` hoặc dict {metric_name: score 0-100}.
    weights : dict | None
        Trọng số cho mỗi metric. Mặc định dùng DEFAULT_WEIGHTS.
        Trọng số được tự động chuẩn hóa tổng = 1. Trọng số âm bị loại bỏ.

    Returns
    -------
    float trong [0, 100] hoặc None nếu không có metric nào tính được.

    Raises
    ------
    ValueError
        Nếu tổng trọng số hợp lệ = 0.
    """
    weights = weights if weights is not None else DEFAULT_WEIGHTS

    # Lọc trọng số hợp lệ (>= 0) và metric có score
    pairs: List[Tuple[float, float]] = []
    for metric_name, w in weights.items():
        if w < 0:
            continue  # Bỏ qua trọng số âm
        score = normalized.get(metric_name)
        if score is not None:
            pairs.append((score, w))

    if not pairs:
        return None

    total_w = sum(w for _, w in pairs)
    if total_w == 0:
        raise ValueError(
            "Tổng trọng số hợp lệ = 0. Cần ít nhất một trọng số > 0 "
            "ứng với metric có giá trị."
        )

    weighted_sum = sum(s * w for s, w in pairs)
    result = weighted_sum / total_w
    return round(max(0.0, min(100.0, result)), 2)


# ---------------------------------------------------------------------------
# Rerank
# ---------------------------------------------------------------------------

def _comparison_key(entry: Dict[str, Any]) -> Tuple:
    """Khóa nhóm để chỉ so sánh kết quả cùng điều kiện benchmark."""
    return (
        entry.get("scenario_family", ""),
        entry.get("workload", ""),
        # target_rps làm tròn 1 chữ số để tránh sai lệch floating point nhỏ
        round(float(entry.get("target_rps") or entry.get("target_rps_mean") or 0), 1),
    )


def _sla_status(entry: Dict[str, Any]) -> Optional[bool]:
    """Return pass/fail when SLA evidence exists, otherwise None.

    Run-level explicit pass flags take precedence. Aggregated rows use the
    compliance floor, with error and P95 checks when those metrics are present.
    """
    for key in ("all_measurement_windows_sla_pass", "sla_pass"):
        value = entry.get(key)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            text = value.strip().lower()
            if text in {"true", "1", "pass", "yes"}:
                return True
            if text in {"false", "0", "fail", "no"}:
                return False

    compliance = entry.get("sla_compliance_rate_pct")
    if compliance is None:
        compliance = entry.get("sla_compliance_rate_pct_mean")
    checks = []
    if compliance is not None:
        try:
            checks.append(float(compliance) >= MIN_SLA_COMPLIANCE_RATE_PCT)
        except (TypeError, ValueError):
            pass

    error = entry.get("error_rate_pct")
    if error is None:
        error = entry.get("error_rate_pct_mean")
    if error is not None:
        try:
            limit = float(entry.get("sla_error_limit_pct", DEFAULT_SLA_ERROR_LIMIT_PCT))
            checks.append(float(error) <= limit)
        except (TypeError, ValueError):
            pass

    p95 = entry.get("mean_window_p95_ms")
    if p95 is None:
        p95 = entry.get("mean_window_p95_ms_mean")
    if p95 is not None:
        try:
            limit = float(entry.get("sla_p95_limit_ms", DEFAULT_SLA_P95_LIMIT_MS))
            checks.append(float(p95) <= limit)
        except (TypeError, ValueError):
            pass

    return all(checks) if checks else None


def rerank(entries: Sequence[Dict[str, Any]],
           weights: Optional[Dict[str, float]] = None,
           metric_overrides: Optional[Dict[str, Dict[str, float]]] = None,
           ) -> List[Dict[str, Any]]:
    """Xếp hạng lại các kiến trúc/biến thể dựa trên composite score.

    Parameters
    ----------
    entries : list[dict]
        Danh sách kết quả benchmark đã aggregate (run_summary hoặc scenario_summary).
        Mỗi entry chứa các metric key tương ứng METRIC_DEFINITIONS.
        Nếu metric có hậu tố ``_mean`` (từ scenario summary), hàm tự xử lý.
    weights : dict | None
        Trọng số tùy chỉnh. Mặc định dùng DEFAULT_WEIGHTS.
    metric_overrides : dict | None
        Ghi đè khoảng tham chiếu.

    Returns
    -------
    list[dict]
        Bản sao entries, mỗi entry được thêm:
        - ``"normalized_scores"``: dict metric -> score 0-100
        - ``"composite_score"``: điểm trên metric chung của nhóm so sánh
        - ``"composite_score_all_available"``: điểm trên metric có của từng dòng
        - ``"comparison_score_coverage_pct"``: % trọng số metric chung
        - ``"rank"``: int (1 = tốt nhất) trong cùng comparison group
        - ``"comparison_group"``: str mô tả nhóm so sánh
        Sắp xếp theo comparison_group rồi rank.

    Notes
    -----
    CHỈ xếp hạng trong cùng nhóm (scenario_family, workload, target_rps).
    Không trộn các điều kiện khác nhau.
    """
    # Xây dựng dict metric cho mỗi entry, xử lý cả key gốc và key _mean
    enriched: List[Dict[str, Any]] = []
    for entry in entries:
        metrics: Dict[str, Optional[float]] = {}
        metric_aliases = {
            "mean_window_p95_ms": [
                "mean_window_p95_ms",
                "mean_window_p95_ms_mean",
                "p95_latency_ms",
            ],
            "mean_window_p99_ms": [
                "mean_window_p99_ms",
                "mean_window_p99_ms_mean",
                "p99_latency_ms",
            ],
            "cpu_pct": [
                "cpu_pct",
                "cpu_pct_mean",
                "system_cpu_avg_pct",
            ],
            "ram_pct": [
                "ram_pct",
                "ram_pct_mean",
                "system_ram_avg_pct",
            ],
            "overall_request_imbalance_pct": [
                "overall_request_imbalance_pct",
                "overall_request_imbalance_pct_mean",
                "request_imbalance_pct",
                "load_imbalance_cv",
            ],
        }

        for defn in METRIC_DEFINITIONS:
            name = defn["name"]

            candidate_keys = metric_aliases.get(
                name,
                [name, name + "_mean"]
            )

            val = None

            for key in candidate_keys:
                raw = entry.get(key)
                if raw is not None:
                    try:
                        candidate = float(raw)
                        if math.isfinite(candidate):
                            val = candidate
                            break
                    except (TypeError, ValueError):
                        continue
            if val is not None:
                try:
                    metrics[name] = float(val)
                except (TypeError, ValueError):
                    metrics[name] = None
            else:
                metrics[name] = None

        # throughput_ratio: tính từ throughput_rps / target_rps
        if "throughput_ratio" not in metrics or metrics.get("throughput_ratio") is None:
            tp = entry.get("throughput_rps") or entry.get("throughput_rps_mean")
            target = entry.get("target_rps") or entry.get("target_rps_mean")
            if tp is not None and target is not None:
                try:
                    tp_f, tgt_f = float(tp), float(target)
                    metrics["throughput_ratio"] = tp_f / tgt_f if tgt_f > 0 else None
                except (TypeError, ValueError):
                    metrics["throughput_ratio"] = None

        norm = normalize_all(metrics, overrides=metric_overrides)
        try:
            score = composite_score(norm, weights=weights)
        except ValueError:
            score = None

        result = dict(entry)
        result["normalized_scores"] = norm
        result["composite_score"] = score
        effective_weights = weights if weights is not None else DEFAULT_WEIGHTS
        total_configured_weight = sum(max(0.0, float(w)) for w in effective_weights.values())
        available_weight = sum(
            max(0.0, float(w)) for name, w in effective_weights.items()
            if norm.get(name) is not None
        )
        result["score_coverage_pct"] = (
            round(available_weight / total_configured_weight * 100.0, 2)
            if total_configured_weight > 0 else None
        )
        result["sla_status"] = _sla_status(entry)
        result["sla_eligible"] = result["sla_status"] is True
        result["comparison_group"] = "|".join(str(x) for x in _comparison_key(entry))
        enriched.append(result)

    # Xếp hạng trong từng nhóm
    from collections import defaultdict
    groups: Dict[Tuple, List[Dict[str, Any]]] = defaultdict(list)
    for item in enriched:
        groups[_comparison_key(item)].append(item)

    for group_entries in groups.values():
        # All architectures in a comparison group must use the SAME metrics.
        # Fixed baselines have AT=N/A, while ALB-MTT can measure AT; scoring
        # each on a different weight subset would be an unfair comparison.
        effective_weights = weights if weights is not None else DEFAULT_WEIGHTS
        common_weights = {
            name: float(w) for name, w in effective_weights.items()
            if float(w) > 0 and all(e["normalized_scores"].get(name) is not None
                                    for e in group_entries)
        }
        total_w = sum(max(0.0, float(w)) for w in effective_weights.values())
        common_coverage = round(sum(common_weights.values()) / total_w * 100, 2) if total_w > 0 else None
        for item in group_entries:
            item["composite_score_all_available"] = item["composite_score"]
            item["composite_score"] = (
                composite_score(item["normalized_scores"], weights=common_weights)
                if common_weights else None
            )
            item["comparison_score_coverage_pct"] = common_coverage
        # SLA pass first, unknown SLA evidence next, and known failures last.
        # Composite score uses only common measured metrics within SLA tiers.
        group_entries.sort(
            key=lambda x: (
                2 if x["sla_status"] is True else 1 if x["sla_status"] is None else 0,
                x["composite_score"] is not None,
                x["composite_score"] or 0,
            ),
            reverse=True,
        )
        for rank, item in enumerate(group_entries, start=1):
            item["rank"] = rank

    # Sắp xếp output: theo group rồi rank
    enriched.sort(key=lambda x: (x["comparison_group"], x["rank"]))
    return enriched


# ---------------------------------------------------------------------------
# Tiện ích cho console / debug
# ---------------------------------------------------------------------------

def print_metric_definitions() -> None:
    """In bảng định nghĩa metric ra stdout."""
    print(f"{'Metric':<35} {'Chiều':<20} {'Min ref':>8} {'Max ref':>8}")
    print("-" * 75)
    for m in METRIC_DEFINITIONS:
        print(f"{m['name']:<35} {m['direction']:<20} {m['min_ref']:>8.1f} {m['max_ref']:>8.1f}")
        print(f"  → {m['explanation']}")
    print()


def print_default_weights() -> None:
    """In bảng trọng số mặc định ra stdout."""
    print(f"{'Metric':<35} {'Weight':>8} {'Group'}")
    print("-" * 60)
    groups = {
        "SLA & Reliability": ["error_rate_pct", "sla_compliance_rate_pct"],
        "Hiệu năng / Latency": ["avg_latency_ms", "mean_window_p95_ms", "mean_window_p99_ms"],
        "Throughput & Cân bằng tải": ["throughput_ratio", "overall_request_imbalance_pct"],
        "Tài nguyên": ["cpu_pct", "ram_pct"],
        "Khả năng thích nghi & phục hồi": ["adaptation_time_ms", "recovery_time_ms"],
    }
    for group_name, metrics in groups.items():
        for m in metrics:
            w = DEFAULT_WEIGHTS.get(m, 0)
            print(f"  {m:<33} {w:>8.2f}   {group_name}")
    print(f"\n  Tổng: {sum(DEFAULT_WEIGHTS.values()):.2f}")
