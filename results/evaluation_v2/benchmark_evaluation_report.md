# Báo cáo Đánh giá Benchmark Cloud Orchestrator — V2

> **Input:** `benchmark_all_no_ai.csv`  
> **Thời gian phân tích:** `2026-09-26 21:20:31`  
> **Raw windows:** `9287`  
> **Runs quan sát được:** `223`  
> **Scenario families:** `16`  
> **Dataset partial:** `True`  
> **AI deployed:** `False`

> **Lưu ý percentile:** P50/P95/P99 trong CSV là percentile theo từng cửa sổ. Báo cáo dùng tên `mean_window_p95_ms`, không coi trung bình các P95 cửa sổ là P95 toàn bộ run.

## 2. Tổng quan theo kiến trúc/thuật toán

| Variant | Coverage | Runs | Throughput macro | Load achievement | Mean-window P95 | Error | Imbalance | CPU | SLA | Status |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| Basic - Round Robin | 81.2% | 38 | 43.57 | 92.1% | 1474.98 ms | 1.48% | 3.87% | 27.55% | 75.8% | partial |
| Basic - Random | 81.2% | 38 | 43.38 | 91.8% | 1325.81 ms | 1.34% | 11.75% | 26.12% | 73.4% | partial |
| Basic - Least Connections | 81.2% | 38 | 43.97 | 93.2% | 1225.48 ms | 2.01% | 3.06% | 26.51% | 75.8% | partial |
| Basic - Least Response Time | 81.2% | 37 | 39.82 | 88.2% | 2250.14 ms | 3.43% | 193.62% | 19.82% | 72.5% | partial |
| Nginx | 75.0% | 36 | 41.80 | 92.2% | 1284.85 ms | 0.00% | 0.13% | 30.88% | 74.3% | partial |
| HAProxy | 75.0% | 36 | 41.47 | 92.5% | 1242.63 ms | 1.68% | 3.08% | 27.40% | 72.4% | partial |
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
| `ramp_medium` | ramp | Basic - Round Robin | 2 | 66.7% | 67.27 | 192.26 ms | 0.00% | 87.1% | 2989.0 | 84.5% |
| `ramp_medium` | ramp | Basic - Random | 2 | 66.7% | 61.51 | 654.38 ms | 0.00% | 79.9% | 4650.5 | 63.6% |
| `ramp_medium` | ramp | Basic - Least Connections | 2 | 66.7% | 72.78 | 338.40 ms | 0.00% | 94.5% | 1281.0 | 83.9% |
| `ramp_medium` | ramp | Basic - Least Response Time | 1 | 33.3% | 48.60 | 3369.66 ms | 0.02% | 63.8% | 8416.0 | 65.0% |
| `ramp_medium` | ramp | Nginx | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | HAProxy | 0 | 0.0% | None | None | None | None | None | None |
| `ramp_medium` | ramp | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_10` | steady | Basic - Round Robin | 3 | 100.0% | 9.93 | 271.30 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_heavy_10` | steady | Basic - Random | 3 | 100.0% | 9.93 | 278.10 ms | 0.00% | 100.0% | 0.0 | 91.1% |
| `steady_heavy_10` | steady | Basic - Least Connections | 3 | 100.0% | 9.93 | 268.51 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_heavy_10` | steady | Basic - Least Response Time | 3 | 100.0% | 9.93 | 285.17 ms | 0.00% | 100.0% | 0.0 | 84.4% |
| `steady_heavy_10` | steady | Nginx | 3 | 100.0% | 9.93 | 290.44 ms | 0.00% | 100.0% | 0.0 | 91.1% |
| `steady_heavy_10` | steady | HAProxy | 3 | 100.0% | 9.93 | 296.08 ms | 0.00% | 100.0% | 0.0 | 67.8% |
| `steady_heavy_10` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_100` | steady | Basic - Round Robin | 3 | 100.0% | 31.09 | 9159.52 ms | 12.65% | 43.1% | 1825.7 | 0.0% |
| `steady_heavy_100` | steady | Basic - Random | 3 | 100.0% | 32.46 | 7739.07 ms | 11.37% | 44.8% | 1778.0 | 0.0% |
| `steady_heavy_100` | steady | Basic - Least Connections | 3 | 100.0% | 28.23 | 7870.32 ms | 13.80% | 42.5% | 1866.0 | 0.0% |
| `steady_heavy_100` | steady | Basic - Least Response Time | 3 | 100.0% | 20.66 | 9632.60 ms | 23.48% | 34.5% | 2117.7 | 0.0% |
| `steady_heavy_100` | steady | Nginx | 3 | 100.0% | 32.21 | 6737.56 ms | 0.00% | 40.3% | 1908.0 | 0.0% |
| `steady_heavy_100` | steady | HAProxy | 3 | 100.0% | 27.39 | 6517.72 ms | 20.06% | 44.4% | 1811.3 | 0.0% |
| `steady_heavy_100` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_30` | steady | Basic - Round Robin | 3 | 100.0% | 27.82 | 1737.62 ms | 0.00% | 100.0% | 0.0 | 1.1% |
| `steady_heavy_30` | steady | Basic - Random | 3 | 100.0% | 29.30 | 1140.97 ms | 0.00% | 99.6% | 4.0 | 0.0% |
| `steady_heavy_30` | steady | Basic - Least Connections | 3 | 100.0% | 29.27 | 778.35 ms | 0.00% | 100.0% | 0.0 | 1.1% |
| `steady_heavy_30` | steady | Basic - Least Response Time | 3 | 100.0% | 20.06 | 7568.71 ms | 10.56% | 94.7% | 48.0 | 0.0% |
| `steady_heavy_30` | steady | Nginx | 3 | 100.0% | 28.59 | 1450.99 ms | 0.00% | 100.0% | 0.0 | 0.0% |
| `steady_heavy_30` | steady | HAProxy | 3 | 100.0% | 29.66 | 402.59 ms | 0.00% | 100.0% | 0.0 | 1.1% |
| `steady_heavy_30` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_heavy_60` | steady | Basic - Round Robin | 3 | 100.0% | 31.12 | 7189.04 ms | 6.64% | 67.3% | 590.7 | 0.0% |
| `steady_heavy_60` | steady | Basic - Random | 3 | 100.0% | 31.63 | 6791.98 ms | 6.08% | 68.7% | 564.7 | 0.0% |
| `steady_heavy_60` | steady | Basic - Least Connections | 3 | 100.0% | 32.29 | 6048.88 ms | 12.28% | 74.5% | 459.0 | 0.0% |
| `steady_heavy_60` | steady | Basic - Least Response Time | 3 | 100.0% | 22.58 | 7344.89 ms | 10.54% | 53.9% | 829.7 | 0.0% |
| `steady_heavy_60` | steady | Nginx | 3 | 100.0% | 31.72 | 6299.56 ms | 0.00% | 66.6% | 603.3 | 0.0% |
| `steady_heavy_60` | steady | HAProxy | 3 | 100.0% | 31.54 | 7076.75 ms | 0.14% | 66.0% | 613.7 | 0.0% |
| `steady_heavy_60` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_10` | steady | Basic - Round Robin | 3 | 100.0% | 10.00 | 35.62 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Random | 3 | 100.0% | 10.00 | 35.18 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Least Connections | 3 | 100.0% | 10.00 | 35.94 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Basic - Least Response Time | 3 | 100.0% | 10.00 | 37.17 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | Nginx | 3 | 100.0% | 10.00 | 35.01 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | HAProxy | 3 | 100.0% | 10.00 | 32.58 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_10` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_100` | steady | Basic - Round Robin | 3 | 100.0% | 99.91 | 36.25 ms | 0.00% | 100.0% | 2.7 | 100.0% |
| `steady_light_100` | steady | Basic - Random | 3 | 100.0% | 99.89 | 37.55 ms | 0.00% | 100.0% | 2.0 | 100.0% |
| `steady_light_100` | steady | Basic - Least Connections | 3 | 100.0% | 99.91 | 36.69 ms | 0.00% | 100.0% | 2.0 | 100.0% |
| `steady_light_100` | steady | Basic - Least Response Time | 3 | 100.0% | 99.90 | 36.84 ms | 0.00% | 100.0% | 2.3 | 100.0% |
| `steady_light_100` | steady | Nginx | 3 | 100.0% | 99.90 | 37.09 ms | 0.00% | 100.0% | 2.7 | 100.0% |
| `steady_light_100` | steady | HAProxy | 3 | 100.0% | 99.91 | 32.01 ms | 0.00% | 100.0% | 2.0 | 100.0% |
| `steady_light_100` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_30` | steady | Basic - Round Robin | 3 | 100.0% | 30.00 | 33.91 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_30` | steady | Basic - Random | 3 | 100.0% | 29.99 | 33.71 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_30` | steady | Basic - Least Connections | 3 | 100.0% | 30.00 | 33.04 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_30` | steady | Basic - Least Response Time | 3 | 100.0% | 30.00 | 33.35 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_30` | steady | Nginx | 3 | 100.0% | 29.98 | 33.87 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_30` | steady | HAProxy | 3 | 100.0% | 29.99 | 33.11 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_30` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_light_60` | steady | Basic - Round Robin | 3 | 100.0% | 59.97 | 32.33 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_60` | steady | Basic - Random | 3 | 100.0% | 59.97 | 32.12 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_60` | steady | Basic - Least Connections | 3 | 100.0% | 59.97 | 32.51 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_60` | steady | Basic - Least Response Time | 3 | 100.0% | 59.97 | 32.48 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_60` | steady | Nginx | 3 | 100.0% | 59.96 | 33.45 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_light_60` | steady | HAProxy | 3 | 100.0% | 59.97 | 32.28 ms | 0.00% | 100.0% | 0.7 | 100.0% |
| `steady_light_60` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_10` | steady | Basic - Round Robin | 3 | 100.0% | 9.97 | 117.47 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_10` | steady | Basic - Random | 3 | 100.0% | 9.97 | 118.88 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_10` | steady | Basic - Least Connections | 3 | 100.0% | 9.97 | 117.67 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_10` | steady | Basic - Least Response Time | 3 | 100.0% | 9.97 | 119.74 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_10` | steady | Nginx | 3 | 100.0% | 9.97 | 121.62 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_10` | steady | HAProxy | 3 | 100.0% | 9.97 | 119.91 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_10` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_100` | steady | Basic - Round Robin | 3 | 100.0% | 99.62 | 126.64 ms | 0.00% | 100.0% | 2.7 | 100.0% |
| `steady_medium_100` | steady | Basic - Random | 3 | 100.0% | 99.60 | 131.83 ms | 0.00% | 100.0% | 2.3 | 100.0% |
| `steady_medium_100` | steady | Basic - Least Connections | 3 | 100.0% | 99.52 | 127.28 ms | 0.00% | 99.9% | 5.3 | 100.0% |
| `steady_medium_100` | steady | Basic - Least Response Time | 3 | 100.0% | 96.30 | 548.91 ms | 0.00% | 99.3% | 22.3 | 93.3% |
| `steady_medium_100` | steady | Nginx | 3 | 100.0% | 99.61 | 129.97 ms | 0.00% | 100.0% | 2.7 | 100.0% |
| `steady_medium_100` | steady | HAProxy | 3 | 100.0% | 99.62 | 120.65 ms | 0.00% | 100.0% | 2.0 | 100.0% |
| `steady_medium_100` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_30` | steady | Basic - Round Robin | 3 | 100.0% | 29.90 | 120.58 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Random | 3 | 100.0% | 29.90 | 119.68 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Least Connections | 3 | 100.0% | 29.90 | 121.35 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Basic - Least Response Time | 3 | 100.0% | 29.90 | 120.28 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | Nginx | 3 | 100.0% | 29.90 | 122.12 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | HAProxy | 3 | 100.0% | 29.90 | 123.29 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_30` | steady | AI (Not deployed) | 0 | None | None | None | None | None | None | None |
| `steady_medium_60` | steady | Basic - Round Robin | 3 | 100.0% | 59.80 | 122.19 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_60` | steady | Basic - Random | 3 | 100.0% | 59.79 | 122.09 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_60` | steady | Basic - Least Connections | 3 | 100.0% | 59.79 | 122.25 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_60` | steady | Basic - Least Response Time | 3 | 100.0% | 59.79 | 121.97 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_60` | steady | Nginx | 3 | 100.0% | 59.78 | 126.47 ms | 0.00% | 100.0% | 0.0 | 100.0% |
| `steady_medium_60` | steady | HAProxy | 3 | 100.0% | 59.78 | 124.59 ms | 0.00% | 100.0% | 0.0 | 100.0% |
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
| `ramp_medium` | Basic - Round Robin | 105.00 | load_achievement<95% |
| `ramp_medium` | Basic - Random | 90.00 | load_achievement<95%;mean_window_p95>SLA |
| `ramp_medium` | Basic - Least Connections | 105.00 | load_achievement<95% |
| `ramp_medium` | Basic - Least Response Time | 100.00 | mean_window_p95>SLA |
| `ramp_medium` | AI (Not deployed) | None | None |

_Điểm bão hòa này là heuristic, không phải giới hạn công suất tuyệt đối._

## 5. Burst — phục hồi

| Scenario | Variant | Base P95 | Burst P95 | Recovery P95 | Recovery/Base | <=20% base? |
|---|---|---:|---:|---:|---:|---|

## 6. Diễn giải dữ liệu

- Steady/Stress: so sánh các variant trong **cùng scenario family**, không trộn light/medium/heavy hoặc RPS khác nhau.
- Ramp/Wave: giữ phase và target RPS để nhìn đường đáp ứng theo tải.
- Burst: giữ riêng base → burst → recovery.
- AI chưa triển khai: metric được giữ `None`, không thay bằng 0 và không dùng Basic làm dữ liệu giả.

*Tự động tạo bởi `parse_and_evaluate_v2.py` lúc 2026-09-26 21:20:31.*