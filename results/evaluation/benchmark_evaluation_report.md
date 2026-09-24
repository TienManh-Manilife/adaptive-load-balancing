# Báo cáo Đánh giá Hiệu năng Hệ thống Điều phối (Benchmark Evaluation Report)

> **Dự án**: Nghiên cứu và xây dựng hệ thống điều phối tài nguyên Cloud tự thích nghi dựa trên AI cho dịch vụ Web phân tán (G17)
> **Thời gian đánh giá**: `2026-09-24 13:41:58`  
> **Tệp dữ liệu đầu vào**: `results_benchmark.csv` (20 mẫu ghi nhận)  
> **Các thuật toán/kiến trúc được so sánh**: `basic_round_robin`, `basic_random`, `basic_least_connections`, `basic_least_response_time`  

## 1. Tóm tắt kết quả xếp hạng (Executive Summary)

| Hạng | Thuật toán / Kiến trúc | P95 Latency (ms) | Avg Latency (ms) | Throughput (req/s) | Imbalance (%) | CPU (%) | SLA Pass Rate | Điểm Tổng Hợp |
|:---:|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| 1 | **🏆 Least Response Time** (`basic_least_response_time`) | 4582.02 | 3540.39 | 6.11 | 238.8% | 0.63% | 0.0% | **60.0/100** |
| 2 | **Least Connections** (`basic_least_connections`) | 4892.57 | 3679.73 | 5.59 | 13.9% | 0.56% | 0.0% | **46.1/100** |
| 3 | **Round Robin** (`basic_round_robin`) | 4744.85 | 3621.48 | 4.65 | 21.6% | 0.80% | 0.0% | **45.6/100** |
| 4 | **Random** (`basic_random`) | 4872.22 | 3690.55 | 5.68 | 93.2% | 0.71% | 0.0% | **39.4/100** |

> [!TIP]
> **Kết luận nhanh**: Thuật toán dẫn đầu về điểm số tổng hợp là **Least Response Time** với điểm số **60.0/100**.
> Đạt mức độ trễ P95 trung bình `4582.02 ms`, thông lượng `6.11 req/s`, độ lệch tải giữa các cụm `238.8%`.

## 2. Phân tích Chi tiết Độ trễ & Thông lượng (Latency & Throughput)

Bảng so sánh chi tiết các phân vị độ trễ (P50, P95, P99) và thông lượng đo được:

| Thuật toán | Target RPS | Offered RPS | Throughput (RPS) | P50 (ms) | P95 (ms) | P99 (ms) | Max P99 (ms) | Tỉ lệ lỗi |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| `basic_least_response_time` | 60.0 | 5.05 | **6.11** | 3612.87 | 4582.02 | 4784.15 | 6286.22 | 0.0% |
| `basic_least_connections` | 60.0 | 4.56 | **5.59** | 3720.49 | 4892.57 | 5095.71 | 6039.98 | 0.0% |
| `basic_round_robin` | 60.0 | 5.12 | **4.65** | 3569.3 | 4744.85 | 4893.6 | 6400.83 | 0.0% |
| `basic_random` | 60.0 | 4.63 | **5.68** | 3744.94 | 4872.22 | 5161.18 | 6375.17 | 0.0% |

## 3. Phân tích Mức độ Cân bằng tải giữa các Máy chủ Backend

Một trong những mục tiêu quan trọng nhất của hệ thống điều phối Cloud là **tránh quá tải cục bộ (Hotspot)** bằng cách san sẻ tải đồng đều giữa 3 Backend Server A, B, C:

| Thuật toán | Server A RPS (Share) | Server B RPS (Share) | Server C RPS (Share) | Imbalance Trung bình | Imbalance Lớn nhất | Đánh giá phân bổ |
|:---|:---:|:---:|:---:|:---:|:---:|:---|
| `basic_least_response_time` | 1.16 (22.9%) | 1.05 (20.8%) | 2.84 (56.3%) | **238.8%** | 300.0% | Lệch tải đáng kể / Dồn tải |
| `basic_least_connections` | 1.56 (34.3%) | 1.44 (31.5%) | 1.56 (34.3%) | **13.9%** | 42.4% | Rất đồng đều |
| `basic_round_robin` | 1.59 (31.2%) | 1.77 (34.6%) | 1.75 (34.2%) | **21.6%** | 27.3% | Rất đồng đều |
| `basic_random` | 1.48 (32.1%) | 1.73 (37.3%) | 1.42 (30.6%) | **93.2%** | 150.0% | Lệch tải đáng kể / Dồn tải |

## 4. Tiêu thụ Tài nguyên & Tuân thủ SLA

- **Ngưỡng SLA P95 yêu cầu**: `< 300.0 ms`
- **Ngưỡng SLA Tỉ lệ lỗi tối đa**: `< 1.0%`

| Thuật toán | CPU Trung bình (%) | RAM Trung bình (%) | Số cửa sổ đạt SLA | Tỉ lệ tuân thủ SLA | Đạt chuẩn toàn bộ? |
|:---|:---:|:---:|:---:|:---:|:---:|
| `basic_least_response_time` | 0.63% | 0.34% | 0/5 | 0.0% | ❌ FAIL (Vi phạm) |
| `basic_least_connections` | 0.56% | 0.33% | 0/5 | 0.0% | ❌ FAIL (Vi phạm) |
| `basic_round_robin` | 0.80% | 0.34% | 0/5 | 0.0% | ❌ FAIL (Vi phạm) |
| `basic_random` | 0.71% | 0.33% | 0/5 | 0.0% | ❌ FAIL (Vi phạm) |

## 5. Nhận xét Chuyên môn cho Đề tài Nhóm G17

Dựa trên số liệu thực nghiệm benchmark thu được:
1. **Least Connections**: Thể hiện khả năng san tải đồng đều nhất giữa các backend (mức `imbalance` thấp nhất). Thuật toán này điều phối dựa vào số kết nối đang hoạt động nên tránh được tình trạng một server bị kẹt xử lý.
2. **Round Robin**: Đảm bảo số lượng request gửi đi chia đều cho 3 server theo lượt, độ lệch tải ở mức thấp đến trung bình. Tuy nhiên chưa tính đến thời gian xử lý thực tế của từng backend.
3. **Least Response Time**: Có xu hướng dồn liên tiếp request vào server phản hồi nhanh nhất gần đây, dẫn đến độ lệch tải (`imbalance`) tăng cao nhất nếu một server rảnh tay hơn hẳn các server khác.
4. **Động lực cho Mô-đun Tự Thích Nghi (AI Orchestrator)**: Các thuật toán tĩnh/truyền thống luôn có sự đánh đổi (trade-off) giữa độ lệch tải và độ trễ phản hồi. Đây là cơ sở khoa học để nhóm triển khai mô-đun AI điều phối động: tự động chuyển đổi trọng số hoặc phân bổ tài nguyên dựa trên trạng thái thời gian thực của các node.

---
*Báo cáo được tự động tạo bởi `utils/parse_and_evaluate.py` vào lúc 2026-09-24 13:41:58.*