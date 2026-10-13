"""Unit tests cho Smooth Weighted Round Robin trong gateway/balancer.py."""
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from gateway.balancer import LoadBalancer


# ---------------------------------------------------------------------------
# Test phân phối WRR cơ bản
# ---------------------------------------------------------------------------

def test_wrr_distribution_5_3_2():
    """Weight A:B:C = 5:3:2 -> phân phối khoảng 50%:30%:20%."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 5, "B": 3, "C": 2})

    total = 10000
    counts = Counter()
    for _ in range(total):
        chosen = lb.select()
        counts[chosen] += 1

    # Kiểm tra tỷ lệ với tolerance 2%
    a_pct = counts["A"] / total * 100
    b_pct = counts["B"] / total * 100
    c_pct = counts["C"] / total * 100

    assert abs(a_pct - 50.0) < 2.0, f"A: expected ~50%, got {a_pct:.1f}%"
    assert abs(b_pct - 30.0) < 2.0, f"B: expected ~30%, got {b_pct:.1f}%"
    assert abs(c_pct - 20.0) < 2.0, f"C: expected ~20%, got {c_pct:.1f}%"
    print(f"    Distribution: A={a_pct:.1f}% B={b_pct:.1f}% C={c_pct:.1f}%")


def test_wrr_smooth_distribution():
    """Smooth WRR: mỗi 10 request liên tiếp đều có đủ A, B, C (không bursty)."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 5, "B": 3, "C": 2})

    # Chạy 10 request (= tổng weight) → phải có đúng 5A, 3B, 2C
    selections = [lb.select() for _ in range(10)]
    c = Counter(selections)
    assert c["A"] == 5, f"Expected 5 A, got {c['A']}"
    assert c["B"] == 3, f"Expected 3 B, got {c['B']}"
    assert c["C"] == 2, f"Expected 2 C, got {c['C']}"


def test_wrr_exact_cycle():
    """Kiểm tra tính mượt: trong 10 request đầu, không có burst > 2 liên tiếp."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 5, "B": 3, "C": 2})

    selections = [lb.select() for _ in range(10)]
    # Đếm chuỗi liên tiếp dài nhất của cùng một backend
    max_consecutive = 1
    current_run = 1
    for i in range(1, len(selections)):
        if selections[i] == selections[i - 1]:
            current_run += 1
            max_consecutive = max(max_consecutive, current_run)
        else:
            current_run = 1
    # Smooth WRR không tạo burst dài hơn 2 cho weight 5:3:2
    assert max_consecutive <= 2, f"Burst quá dài: {max_consecutive} ({selections})"


# ---------------------------------------------------------------------------
# Test weight = 0
# ---------------------------------------------------------------------------

def test_wrr_weight_zero_excludes_backend():
    """Backend có weight = 0 không nhận request."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 5, "B": 0, "C": 5})

    counts = Counter()
    for _ in range(100):
        counts[lb.select()] += 1

    assert counts["B"] == 0, f"B (weight=0) received {counts['B']} requests"
    assert counts["A"] == 50
    assert counts["C"] == 50


def test_wrr_all_weight_zero_fallback():
    """Tất cả weight = 0 -> fallback round robin."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 0, "B": 0, "C": 0})

    # Không crash, dùng round robin fallback
    selections = [lb.select() for _ in range(9)]
    c = Counter(selections)
    # Round robin đều: mỗi backend 3 request
    assert c["A"] == 3
    assert c["B"] == 3
    assert c["C"] == 3


# ---------------------------------------------------------------------------
# Test backend offline
# ---------------------------------------------------------------------------

def test_wrr_unhealthy_backend_skipped():
    """Backend offline không nhận request ngay cả khi weight > 0."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 5, "B": 3, "C": 2})

    # Giả lập B offline
    remote = {
        "A": {"online": True},
        "B": {"online": False},
        "C": {"online": True},
    }

    counts = Counter()
    for _ in range(100):
        counts[lb.select(remote)] += 1

    assert counts["B"] == 0, f"B (offline) received {counts['B']} requests"
    assert counts["A"] > 0
    assert counts["C"] > 0
    # A:C ratio should be 5:2
    ratio = counts["A"] / counts["C"]
    assert abs(ratio - 2.5) < 0.3, f"A:C ratio expected ~2.5, got {ratio:.2f}"


def test_wrr_all_offline_returns_empty():
    """Tất cả backend offline -> select trả empty string."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")

    remote = {
        "A": {"online": False},
        "B": {"online": False},
        "C": {"online": False},
    }
    assert lb.select(remote) == ""


# ---------------------------------------------------------------------------
# Test runtime weight update
# ---------------------------------------------------------------------------

def test_wrr_runtime_weight_update():
    """Thay đổi weight runtime ảnh hưởng ngay phân phối."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 1, "B": 1, "C": 1})

    # Ban đầu đều nhau
    counts1 = Counter(lb.select() for _ in range(30))
    assert counts1["A"] == 10

    # Đổi weight runtime
    lb.set_weights({"A": 8, "B": 1, "C": 1})
    counts2 = Counter(lb.select() for _ in range(100))
    assert counts2["A"] == 80, f"Expected 80, got {counts2['A']}"


def test_set_weights_returns_false_all_zero():
    """set_weights trả False khi tất cả weight = 0."""
    lb = LoadBalancer(["A", "B"])
    result = lb.set_weights({"A": 0, "B": 0})
    assert result is False


def test_set_weights_returns_true():
    """set_weights trả True khi có ít nhất 1 weight > 0."""
    lb = LoadBalancer(["A", "B"])
    result = lb.set_weights({"A": 5, "B": 0})
    assert result is True


def test_set_weights_ignores_unknown_backend():
    """set_weights bỏ qua backend không đăng ký."""
    lb = LoadBalancer(["A", "B"])
    lb.set_weights({"A": 5, "B": 3, "X": 99})
    weights = lb.get_weights()
    assert "X" not in weights
    assert weights["A"] == 5
    assert weights["B"] == 3


def test_set_weights_negative_clipped_to_zero():
    """Weight âm bị clip về 0."""
    lb = LoadBalancer(["A", "B"])
    lb.set_weights({"A": -5, "B": 3})
    weights = lb.get_weights()
    assert weights["A"] == 0
    assert weights["B"] == 3


# ---------------------------------------------------------------------------
# Test giữ nguyên thuật toán cũ
# ---------------------------------------------------------------------------

def test_old_algorithms_still_work():
    """4 thuật toán cũ vẫn hoạt động bình thường."""
    lb = LoadBalancer(["A", "B", "C"])
    for algo in ["round_robin", "random", "least_connections", "least_response_time"]:
        assert lb.set_algorithm(algo)
        result = lb.select()
        assert result in ["A", "B", "C"], f"{algo} returned '{result}'"


def test_wrr_in_valid_algorithms():
    """weighted_round_robin nằm trong VALID_ALGORITHMS."""
    assert "weighted_round_robin" in LoadBalancer.VALID_ALGORITHMS


def test_snapshot_includes_wrr_weights():
    """snapshot() bao gồm wrr_weights."""
    lb = LoadBalancer(["A", "B"])
    lb.set_weights({"A": 5, "B": 3})
    snap = lb.snapshot()
    assert "wrr_weights" in snap
    assert snap["wrr_weights"] == {"A": 5, "B": 3}


def test_reset_stats_clears_wrr_current():
    """reset_stats() reset trạng thái WRR current weights."""
    lb = LoadBalancer(["A", "B", "C"])
    lb.set_algorithm("weighted_round_robin")
    lb.set_weights({"A": 5, "B": 3, "C": 2})
    # Chạy vài request
    for _ in range(5):
        lb.select()
    lb.reset_stats()
    # Sau reset, phân phối phải deterministic lại từ đầu
    seq1 = [lb.select() for _ in range(10)]
    lb.reset_stats()
    seq2 = [lb.select() for _ in range(10)]
    assert seq1 == seq2, "Sequence after reset should be identical"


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
    print(f"WRR tests: {passed} passed, {failed} failed, {passed+failed} total")
    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
