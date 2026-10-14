# Tuần 5 — so sánh định tuyến

Phạm vi: 3 kịch bản tải steady (light 10 RPS, medium 30 RPS, heavy 10 RPS), 7 thuật toán, 2 lần lặp mỗi tổ hợp. Tổng 42 lần chạy, 448 cửa sổ đo. Load generator ghi nhận 0 request lỗi. Các kết quả mang tính thăm dò; chưa đủ để kết luận tổng quát.

SLA: P95 ≤ 300 ms, lỗi ≤ 1%. Bảng tổng hợp theo trung bình hai lần chạy; ưu tiên đọc SLA compliance, sau đó error và P95.

| Kịch bản | Thuật toán | Lần chạy | SLA đạt (%) | Lỗi (%) | P95 trung bình cửa sổ (ms) | Throughput (RPS) | Tải đạt (%) |
|---|---|---:|---:|---:|---:|---:|---:|
| steady_basic_heavy_10 | basic_adaptive_rr_lcs | 2 | 95.0 | 0.0 | 310.82 | 9.7 | 100.0 |
| steady_basic_heavy_10 | basic_hybrid_rr_lcs | 2 | 75.0 | 0.0 | 285.69 | 9.8 | 100.0 |
| steady_basic_heavy_10 | basic_least_connections | 2 | 90.0 | 0.0 | 280.12 | 9.8 | 100.0 |
| steady_basic_heavy_10 | basic_least_response_time | 2 | 35.0 | 0.0 | 308.13 | 9.8 | 100.0 |
| steady_basic_heavy_10 | basic_random | 2 | 50.0 | 0.0 | 296.41 | 9.75 | 100.0 |
| steady_basic_heavy_10 | basic_round_robin | 2 | 100.0 | 0.0 | 273.28 | 9.8 | 100.0 |
| steady_basic_heavy_10 | basic_weighted_round_robin | 2 | 100.0 | 0.0 | 273.59 | 9.8 | 100.0 |
| steady_basic_light_10 | basic_adaptive_rr_lcs | 2 | 100.0 | 0.0 | 43.48 | 10.0 | 100.0 |
| steady_basic_light_10 | basic_hybrid_rr_lcs | 2 | 100.0 | 0.0 | 43.99 | 10.0 | 100.0 |
| steady_basic_light_10 | basic_least_connections | 2 | 100.0 | 0.0 | 42.16 | 10.0 | 100.0 |
| steady_basic_light_10 | basic_least_response_time | 2 | 100.0 | 0.0 | 44.0 | 10.0 | 100.0 |
| steady_basic_light_10 | basic_random | 2 | 100.0 | 0.0 | 42.06 | 10.0 | 100.0 |
| steady_basic_light_10 | basic_round_robin | 2 | 100.0 | 0.0 | 44.35 | 10.0 | 100.0 |
| steady_basic_light_10 | basic_weighted_round_robin | 2 | 100.0 | 0.0 | 44.67 | 10.0 | 100.0 |
| steady_basic_medium_30 | basic_adaptive_rr_lcs | 2 | 100.0 | 0.0 | 132.97 | 29.65 | 100.0 |
| steady_basic_medium_30 | basic_hybrid_rr_lcs | 2 | 100.0 | 0.0 | 132.93 | 29.7 | 100.0 |
| steady_basic_medium_30 | basic_least_connections | 2 | 100.0 | 0.0 | 133.95 | 29.7 | 100.0 |
| steady_basic_medium_30 | basic_least_response_time | 2 | 100.0 | 0.0 | 134.05 | 29.7 | 100.0 |
| steady_basic_medium_30 | basic_random | 2 | 100.0 | 0.0 | 133.86 | 29.7 | 100.0 |
| steady_basic_medium_30 | basic_round_robin | 2 | 100.0 | 0.0 | 132.37 | 29.65 | 100.0 |
| steady_basic_medium_30 | basic_weighted_round_robin | 2 | 100.0 | 0.0 | 132.72 | 29.65 | 100.0 |

Dataset gộp benchmark cũ và lượt mới có 193 dòng run-level, đủ 7 nhãn thuật toán, không có nhãn trống hay dòng lỗi chất lượng. Đây là dữ liệu chuẩn bị huấn luyện; chưa có huấn luyện AI.
