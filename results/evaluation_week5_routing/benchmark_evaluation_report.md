# Báo cáo Đánh giá Benchmark Cloud Orchestrator — V2

> **Input:** `week5_routing_benchmark.csv`  
> **Thời gian phân tích:** `2026-10-14 07:30:37`  
> **Raw windows:** `448`  
> **Runs quan sát được:** `42`  
> **Scenario families:** `16`  
> **Dataset partial:** `True`  
> **AI deployed:** `False`

> **Lưu ý percentile:** P50/P95/P99 trong CSV là percentile theo từng cửa sổ. Báo cáo dùng tên `mean_window_p95_ms`, không coi trung bình các P95 cửa sổ là P95 toàn bộ run.

## 2. Tổng quan theo kiến trúc/thuật toán

| Variant | Coverage | Runs | Throughput macro | Load achievement | Mean-window P95 | Error | Imbalance | CPU | SLA | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Basic - Round Robin | 18.8% | 6 | 16.48 | 100.0% | 150.00 ms | 0.00% | 2.00% | 7.61% | 100.0% | partial |
| Basic - Random | 18.8% | 6 | 16.48 | 100.0% | 157.44 ms | 0.00% | 12.33% | 7.63% | 83.3% | partial |
| Basic - Least Connections | 18.8% | 6 | 16.50 | 100.0% | 152.08 ms | 0.00% | 2.00% | 7.38% | 96.7% | partial |
| Basic - Least Response Time | 18.8% | 6 | 16.50 | 100.0% | 162.06 ms | 0.00% | 213.17% | 7.03% | 78.3% | partial |
| Basic - Weighted Round Robin | 100.0% | 6 | 16.48 | 100.0% | 150.33 ms | 0.00% | 2.00% | 6.73% | 100.0% | partial |
| Basic - Adaptive RR/LCS | 100.0% | 6 | 16.45 | 100.0% | 162.42 ms | 0.00% | 2.00% | 7.90% | 98.3% | partial |
| Basic - Hybrid RR/LCS 50/50 | 100.0% | 6 | 16.50 | 100.0% | 154.20 ms | 0.00% | 2.00% | 9.46% | 91.7% | partial |
| Nginx | 0.0% | 0 | None | None | None | None | None | None | None | no_data |
| HAProxy | 0.0% | 0 | None | None | None | None | None | None | None | no_data |
| AI (Not deployed) | None | None | None | None | None | None | None | None | None | not_deployed |

_Các giá trị macro chỉ là trung bình mô tả trên các scenario đã có dữ liệu, không phải một bảng xếp hạng tổng quát._

## 3. So sánh theo từng scenario

| Scenario | Pattern | Variant | Runs | Coverage | Throughput | Mean-window P95 | Error | Load achievement | Skipped slots | SLA |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `burst_medium` | burst | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `burst_medium` | burst | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `burst_medium` | burst | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `burst_medium` | burst | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `burst_medium` | burst | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `burst_medium` | burst | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `burst_medium` | burst | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `ramp_medium` | ramp | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_10` | steady | Basic - Round Robin | 2 | 66.7% | 9.80 | 273.28 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_heavy_10` | steady | Basic - Random | 2 | 66.7% | 9.75 | 296.41 ms | 0.00% | 100.0% | 0.0 | 50.0% |
| `steady_heavy_10` | steady | Basic - Least Connections | 2 | 66.7% | 9.80 | 280.12 ms | 0.00% | 100.0% | 0.0 | 90.0% |
| `steady_heavy_10` | steady | Basic - Least Response Time | 2 | 66.7% | 9.80 | 308.13 ms | 0.00% | 100.0% | 0.0 | 35.0% |
| `steady_heavy_10` | steady | Basic - Weighted Round Robin | 2 | 66.7% | 9.80 | 273.59 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_heavy_10` | steady | Basic - Adaptive RR/LCS | 2 | 66.7% | 9.70 | 310.82 ms | 0.00% | 100.0% | 0.0 | 95.0% |
| `steady_heavy_10` | steady | Basic - Hybrid RR/LCS 50/50 | 2 | 66.7% | 9.80 | 285.69 ms | 0.00% | 100.0% | 0.0 | 75.0% |
| `steady_heavy_10` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_10` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_10` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_100` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_100` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_100` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_100` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_100` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_100` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_100` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_30` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_30` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_30` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_30` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_30` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_30` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_30` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_60` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_60` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_60` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_60` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_60` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_60` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_heavy_60` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_10` | steady | Basic - Round Robin | 2 | 66.7% | 10.00 | 44.35 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Random | 2 | 66.7% | 10.00 | 42.06 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Least Connections | 2 | 66.7% | 10.00 | 42.16 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Least Response Time | 2 | 66.7% | 10.00 | 44.00 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Weighted Round Robin | 2 | 66.7% | 10.00 | 44.67 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Adaptive RR/LCS | 2 | 66.7% | 10.00 | 43.48 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Hybrid RR/LCS 50/50 | 2 | 66.7% | 10.00 | 43.99 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_10` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_10` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_100` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_100` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_100` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_100` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_100` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_100` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_100` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_30` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_30` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_30` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_30` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_30` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_30` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_30` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_60` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_60` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_60` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_60` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_60` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_60` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_light_60` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_10` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_10` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_10` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_10` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_10` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_10` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_10` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_100` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_100` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_100` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_100` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_100` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_100` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_100` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_30` | steady | Basic - Round Robin | 2 | 66.7% | 29.65 | 132.37 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Random | 2 | 66.7% | 29.70 | 133.86 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Least Connections | 2 | 66.7% | 29.70 | 133.95 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Least Response Time | 2 | 66.7% | 29.70 | 134.04 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Weighted Round Robin | 2 | 66.7% | 29.65 | 132.72 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Adaptive RR/LCS | 2 | 66.7% | 29.65 | 132.97 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Hybrid RR/LCS 50/50 | 2 | 66.7% | 29.70 | 132.93 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_30` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_30` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_60` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_60` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_60` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_60` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_60` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_60` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `steady_medium_60` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `stress_heavy_150` | steady | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `stress_heavy_150` | steady | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `stress_heavy_150` | steady | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `stress_heavy_150` | steady | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `stress_heavy_150` | steady | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `stress_heavy_150` | steady | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `stress_heavy_150` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `wave_medium` | wave | Basic - Round Robin | 0 | 0.0% | None | None | None | None | None | None |
| `wave_medium` | wave | Basic - Random | 0 | 0.0% | None | None | None | None | None | None |
| `wave_medium` | wave | Basic - Least Connections | 0 | 0.0% | None | None | None | None | None | None |
| `wave_medium` | wave | Basic - Least Response Time | 0 | 0.0% | None | None | None | None | None | None |
| `wave_medium` | wave | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `wave_medium` | wave | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `wave_medium` | wave | AI (Not deployed) | 0 | None | None | None | None | None | None | None |

## 4. Ramp — điểm bão hòa heuristic

| Scenario | Variant | Saturation RPS | Trigger |
|---|---|---:|---|

_Điểm bão hòa này là heuristic, không phải giới hạn công suất tuyệt đối._

## 5. Burst — phục hồi

| Scenario | Variant | Base P95 | Burst P95 | Recovery P95 | Recovery/Base | <=20% base? |
|---|---|---:|---:|---:|---:|---|

## 6. Diễn giải dữ liệu

- Steady/Stress: so sánh các variant trong **cùng scenario family**, không trộn light/medium/heavy hoặc RPS khác nhau.
- Ramp/Wave: giữ phase và target RPS để nhìn đường đáp ứng theo tải.
- Burst: giữ riêng base → burst → recovery.
- AI chưa triển khai: metric được giữ `None`, không thay bằng 0 và không dùng Basic làm dữ liệu giả.

*Tự động tạo bởi `parse_and_evaluate_v2.py` lúc 2026-10-14 07:30:37.*