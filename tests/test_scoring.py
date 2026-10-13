"""Unit tests cho utils/scoring.py — chuẩn hóa metric, composite score, rerank."""
import math
import sys
from pathlib import Path

# Đảm bảo import được utils.scoring từ project root
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from utils.scoring import (
    METRIC_DEFINITIONS,
    DEFAULT_WEIGHTS,
    normalize_metric,
    normalize_all,
    composite_score,
    rerank,
)


# ---------------------------------------------------------------------------
# Test normalize_metric
# ---------------------------------------------------------------------------

def test_normalize_lower_is_better_boundaries():
    """avg_latency_ms: lower_is_better, min=0, max=500."""
    assert normalize_metric(0.0, "avg_latency_ms") == 100.0  # min -> 100
    assert normalize_metric(500.0, "avg_latency_ms") == 0.0   # max -> 0
    assert normalize_metric(250.0, "avg_latency_ms") == 50.0  # mid -> 50


def test_normalize_higher_is_better_boundaries():
    """sla_compliance_rate_pct: higher_is_better, min=0, max=100."""
    assert normalize_metric(100.0, "sla_compliance_rate_pct") == 100.0
    assert normalize_metric(0.0, "sla_compliance_rate_pct") == 0.0
    assert normalize_metric(50.0, "sla_compliance_rate_pct") == 50.0


def test_normalize_clamp_out_of_range():
    """Giá trị ngoài khoảng tham chiếu bị clamp."""
    # avg_latency_ms: max_ref=500, lower_is_better
    assert normalize_metric(1000.0, "avg_latency_ms") == 0.0   # > max -> 0
    assert normalize_metric(-10.0, "avg_latency_ms") == 100.0  # < min -> 100

    # throughput_ratio: higher_is_better, max_ref=1.0
    assert normalize_metric(1.5, "throughput_ratio") == 100.0   # > max -> 100
    assert normalize_metric(-0.1, "throughput_ratio") == 0.0    # < min -> 0


def test_normalize_none_and_invalid():
    """None, NaN, Inf trả về None."""
    assert normalize_metric(None, "avg_latency_ms") is None
    assert normalize_metric(float("nan"), "avg_latency_ms") is None
    assert normalize_metric(float("inf"), "avg_latency_ms") is None
    assert normalize_metric("abc", "avg_latency_ms") is None


def test_normalize_custom_range():
    """Cho phép ghi đè min/max ref."""
    # error_rate_pct default: 0-5, lower_is_better
    # Custom range: 0-10
    assert normalize_metric(5.0, "error_rate_pct", min_ref=0, max_ref=10) == 50.0


def test_normalize_unknown_metric_raises():
    """Metric không tồn tại phải raise ValueError."""
    try:
        normalize_metric(1.0, "unknown_metric")
        assert False, "Should have raised ValueError"
    except ValueError:
        pass


def test_normalize_error_rate_direction():
    """error_rate: 0% = tốt nhất (100 điểm), 5% = tệ nhất (0 điểm)."""
    assert normalize_metric(0.0, "error_rate_pct") == 100.0
    assert normalize_metric(5.0, "error_rate_pct") == 0.0
    assert normalize_metric(1.0, "error_rate_pct") == 80.0  # (1 - 1/5)*100


# ---------------------------------------------------------------------------
# Test normalize_all
# ---------------------------------------------------------------------------

def test_normalize_all_computes_throughput_ratio():
    """normalize_all tự tính throughput_ratio từ throughput_rps và target_rps."""
    metrics = {
        "throughput_rps": 8.0,
        "target_rps": 10.0,
        "avg_latency_ms": 100.0,
    }
    result = normalize_all(metrics)
    # throughput_ratio = 8/10 = 0.8 -> higher_is_better, range 0-1 -> 80.0
    assert result["throughput_ratio"] == 80.0
    # avg_latency 100/500 -> lower_is_better -> (1-0.2)*100 = 80.0
    assert result["avg_latency_ms"] == 80.0


def test_normalize_all_missing_metrics():
    """Metric thiếu trả về None, không crash."""
    result = normalize_all({})
    for defn in METRIC_DEFINITIONS:
        assert result[defn["name"]] is None


# ---------------------------------------------------------------------------
# Test composite_score
# ---------------------------------------------------------------------------

def test_composite_score_perfect():
    """Tất cả metric đạt 100 -> composite = 100."""
    normalized = {m["name"]: 100.0 for m in METRIC_DEFINITIONS}
    score = composite_score(normalized)
    assert score == 100.0


def test_composite_score_zero():
    """Tất cả metric đạt 0 -> composite = 0."""
    normalized = {m["name"]: 0.0 for m in METRIC_DEFINITIONS}
    score = composite_score(normalized)
    assert score == 0.0


def test_composite_score_partial():
    """Chỉ một số metric có giá trị, trọng số tự normalize lại."""
    normalized = {"avg_latency_ms": 80.0, "error_rate_pct": 90.0}
    weights = {"avg_latency_ms": 0.5, "error_rate_pct": 0.5}
    score = composite_score(normalized, weights=weights)
    assert score == 85.0


def test_composite_score_all_none():
    """Tất cả metric None -> composite = None."""
    normalized = {m["name"]: None for m in METRIC_DEFINITIONS}
    assert composite_score(normalized) is None


def test_composite_score_negative_weight_ignored():
    """Trọng số âm bị bỏ qua."""
    normalized = {"avg_latency_ms": 80.0, "error_rate_pct": 60.0}
    weights = {"avg_latency_ms": -1.0, "error_rate_pct": 1.0}
    score = composite_score(normalized, weights=weights)
    assert score == 60.0  # Chỉ error_rate được tính


def test_composite_score_zero_total_weight():
    """Tổng trọng số = 0 phải raise ValueError."""
    normalized = {"avg_latency_ms": 80.0}
    weights = {"avg_latency_ms": 0.0}
    try:
        composite_score(normalized, weights=weights)
        assert False, "Should have raised ValueError"
    except ValueError:
        pass


def test_composite_score_in_range():
    """Score luôn trong [0, 100]."""
    normalized = {m["name"]: 50.0 for m in METRIC_DEFINITIONS}
    score = composite_score(normalized)
    assert 0.0 <= score <= 100.0


def test_default_weights_sum():
    """Tổng trọng số mặc định phải = 1.0."""
    total = sum(DEFAULT_WEIGHTS.values())
    assert abs(total - 1.0) < 1e-9


# ---------------------------------------------------------------------------
# Test rerank
# ---------------------------------------------------------------------------

def test_rerank_basic_ordering():
    """Biến thể có latency thấp hơn xếp hạng cao hơn (cùng điều kiện)."""
    entries = [
        {
            "architecture_variant": "basic_round_robin",
            "scenario_family": "steady_light_10",
            "workload": "light",
            "target_rps": 10.0,
            "avg_latency_ms": 200.0,
            "error_rate_pct": 0.0,
            "throughput_rps": 10.0,
            "sla_compliance_rate_pct": 100.0,
        },
        {
            "architecture_variant": "basic_random",
            "scenario_family": "steady_light_10",
            "workload": "light",
            "target_rps": 10.0,
            "avg_latency_ms": 50.0,   # Thấp hơn -> tốt hơn
            "error_rate_pct": 0.0,
            "throughput_rps": 10.0,
            "sla_compliance_rate_pct": 100.0,
        },
    ]
    ranked = rerank(entries)
    # basic_random (latency thấp) nên xếp hạng 1
    assert ranked[0]["architecture_variant"] == "basic_random"
    assert ranked[0]["rank"] == 1
    assert ranked[1]["rank"] == 2


def test_rerank_different_scenarios_not_mixed():
    """Entries từ scenario khác nhau xếp hạng độc lập."""
    entries = [
        {
            "architecture_variant": "A",
            "scenario_family": "steady_light_10",
            "workload": "light",
            "target_rps": 10.0,
            "avg_latency_ms": 100.0,
        },
        {
            "architecture_variant": "B",
            "scenario_family": "steady_medium_60",  # Khác scenario
            "workload": "medium",
            "target_rps": 60.0,
            "avg_latency_ms": 50.0,
        },
    ]
    ranked = rerank(entries)
    # Mỗi entry nằm trong group khác nhau, cả hai đều rank 1
    assert ranked[0]["rank"] == 1
    assert ranked[1]["rank"] == 1
    assert ranked[0]["comparison_group"] != ranked[1]["comparison_group"]


def test_rerank_with_mean_suffix():
    """Rerank xử lý được key có hậu tố _mean từ scenario summary."""
    entries = [
        {
            "architecture_variant": "nginx",
            "scenario_family": "steady_light_10",
            "workload": "light",
            "target_rps_mean": 10.0,
            "avg_latency_ms_mean": 30.0,
            "error_rate_pct_mean": 0.0,
            "throughput_rps_mean": 10.0,
            "sla_compliance_rate_pct_mean": 100.0,
        },
    ]
    ranked = rerank(entries)
    assert ranked[0]["composite_score"] is not None
    assert ranked[0]["rank"] == 1


def test_rerank_no_valid_metrics():
    """Entry không có metric hợp lệ -> composite_score = None, rank cuối."""
    entries = [
        {
            "architecture_variant": "ai",
            "scenario_family": "steady_light_10",
            "workload": "light",
            "target_rps": 10.0,
        },
        {
            "architecture_variant": "basic_rr",
            "scenario_family": "steady_light_10",
            "workload": "light",
            "target_rps": 10.0,
            "avg_latency_ms": 50.0,
            "error_rate_pct": 0.0,
            "throughput_rps": 10.0,
            "sla_compliance_rate_pct": 100.0,
        },
    ]
    ranked = rerank(entries)
    # basic_rr có score nên rank 1, ai không có metric nên rank 2
    rr = [r for r in ranked if r["architecture_variant"] == "basic_rr"][0]
    ai = [r for r in ranked if r["architecture_variant"] == "ai"][0]
    assert rr["rank"] == 1
    assert ai["rank"] == 2
    assert ai["composite_score"] is None


def test_rerank_score_direction_correct():
    """Kiểm tra chiều metric: error_rate cao -> điểm thấp -> rank xấu."""
    entries = [
        {
            "architecture_variant": "good",
            "scenario_family": "test",
            "workload": "light",
            "target_rps": 10.0,
            "error_rate_pct": 0.0,
        },
        {
            "architecture_variant": "bad",
            "scenario_family": "test",
            "workload": "light",
            "target_rps": 10.0,
            "error_rate_pct": 5.0,
        },
    ]
    ranked = rerank(entries)
    good = [r for r in ranked if r["architecture_variant"] == "good"][0]
    bad = [r for r in ranked if r["architecture_variant"] == "bad"][0]
    assert good["rank"] < bad["rank"]
    assert good["composite_score"] > bad["composite_score"]


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_all_tests():
    tests = [v for k, v in globals().items() if k.startswith("test_") and callable(v)]
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            print(f"  PASS  {test.__name__}")
            passed += 1
        except Exception as e:
            print(f"  FAIL  {test.__name__}: {e}")
            failed += 1

    print(f"\n{'='*50}")
    print(f"Scoring tests: {passed} passed, {failed} failed, {passed+failed} total")
    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
