# DANH MỤC VÀ CÔNG THỨC ĐỘ ĐO (METRICS FORMULAS) — TUẦN 6
**Đề tài:** Nghiên cứu và đề xuất kiến trúc cân bằng tải thích nghi (ALB-MTT) cho dịch vụ Web phân tán  
**Nhóm thực hiện:** G17 (Nguyễn Tiến Mạnh, Đào Văn Toàn, Nguyễn Minh Tú)  
**Tài liệu tham chiếu:** Mục 2.6.1 – 2.6.5 trong Tài liệu Kế hoạch nghiên cứu ALB-MTT  

---

## 1. Tổng quan phân loại độ đo
Hệ thống độ đo được chuẩn hóa thành 5 nhóm chỉ số cốt lõi theo đúng đề cương nghiên cứu mục 2.6:
1. **Mục 2.6.1 — Hiệu năng và độ tin cậy dịch vụ (Performance & Service Reliability):** Throughput, Average Latency, P50, P95, P99, Error Rate, SLA Pass Rate.
2. **Mục 2.6.2 — Phân phối tải (Load Distribution):** Request Share per Backend, Load Imbalance (%), Load Imbalance CV, Active Requests per Backend.
3. **Mục 2.6.3 — Khả năng thích nghi (Adaptability):** Adaptation Time (AT), Recovery Time (RT).
4. **Mục 2.6.4 — Chi phí tài nguyên (Resource Overhead):** CPU Usage (Container/Host), RAM Usage (MB), Backend Processing Time, Gateway Overhead.
5. **Mục 2.6.5 — Độ tin cậy của thí nghiệm (Experiment Reliability):** N_planned, N_sent, N_completed, N_failed, N_unresolved, N_skipped, Actual RPS.

---

## 2. Bảng chi tiết công thức và đặc tả kỹ thuật

| STT | Tên Metric | Ý nghĩa | Công thức chính xác | Đơn vị | Nguồn dữ liệu | File / Hàm triển khai | Trạng thái | Cách kiểm chứng |
|:---:|:---|:---|:---|:---:|:---|:---|:---:|:---|
| **I** | **Mục 2.6.1: Hiệu năng & độ tin cậy** | | | | | | | |
| 1 | **Throughput (TP)** | Số lượng request được xử lý và phản hồi thành công trên mỗi giây trong cửa sổ đo | $$TP = \frac{N_{\text{success}}}{\Delta t}$$ | req/s | Client response logs | `utils/run_benchmark.py`<br>`row["throughput_rps"]`<br>`gateway/app.py`: `_event_metrics` | Đã có sẵn | Kiểm tra $TP \le \text{Actual RPS}$, kiểm tra khớp số request thành công chia cho độ dài cửa sổ thời gian (`window_sec`) |
| 2 | **Average Latency (L_avg)** | Thời gian phản hồi end-to-end trung bình của các request thành công | $$L_{\text{avg}} = \frac{1}{\|S\|} \sum_{i \in S} \text{latency}_i$$ với $S = \{i \mid \text{ok}_i = \text{True}\}$ | ms | Timer HTTP client (`completed_at - sent_at`) | `utils/run_benchmark.py`<br>`row["avg_latency_ms"]`<br>`statistics.fmean` | Đã có sẵn | So sánh giá trị trung bình số học giữa thời gian nhận và gửi của tập request thành công |
| 3 | **P50 Latency (L_50)** | Trung vị độ trễ (50% số request có độ trễ nhỏ hơn hoặc bằng giá trị này) | Nearest-rank percentile $P_{50}$ trên mảng latency đã sắp xếp của $S$:<br>$$\text{rank} = \lceil 0.50 \times \|S\| \rceil$$ | ms | Timer HTTP client | `utils/run_benchmark.py`<br>`row["p50_latency_ms"]` | Đã có sẵn | Kiểm tra với mảng mẫu cố định qua unit test |
| 4 | **P95 Latency (L_95)** | Phân vị 95 độ trễ (chỉ số quan trọng đánh giá cam kết SLA cho người dùng) | Nearest-rank percentile $P_{95}$ trên mảng latency đã sắp xếp của $S$:<br>$$\text{rank} = \lceil 0.95 \times \|S\| \rceil$$ | ms | Timer HTTP client | `utils/run_benchmark.py`<br>`row["p95_latency_ms"]`<br>`gateway/app.py`: `percentile` | Đã có sẵn | Kiểm tra phân vị 95 trên tập dữ liệu chuẩn đã biết trước kết quả |
| 5 | **P99 Latency (L_99)** | Phân vị 99 độ trễ (đánh giá tail latency, hiện tượng đuôi trễ khi quá tải) | Nearest-rank percentile $P_{99}$ trên mảng latency đã sắp xếp của $S$:<br>$$\text{rank} = \lceil 0.99 \times \|S\| \rceil$$ | ms | Timer HTTP client | `utils/run_benchmark.py`<br>`row["p99_latency_ms"]`<br>`gateway/app.py`: `percentile` | Đã có sẵn | Kiểm tra phân vị 99 trên tập dữ liệu chuẩn, $L_{99} \ge L_{95} \ge L_{\text{avg}}$ |
| 6 | **Error Rate (ER)** | Tỷ lệ request kết thúc bằng lỗi trên tổng số request được gửi đi trong cửa sổ đo | $$ER = \frac{N_{\text{failed}}}{N_{\text{sent}}} \times 100\%$$ | % | HTTP status code $\ge 400$ hoặc exception timeout | `utils/run_benchmark.py`<br>`row["error_rate_pct"]`<br>`gateway/app.py`: `_event_metrics` | Đã có sẵn | Giả lập request lỗi (status 500, timeout), kiểm tra $ER$ tăng tương ứng với số lỗi |
| 7 | **SLA Pass Rate (SPR)** | Tỷ lệ request thành công đồng thời thỏa mãn ngưỡng độ trễ quy định ($L_i \le L_{\text{SLA}}$) | $$SPR = \frac{\|\{i \in S \mid \text{latency}_i \le L_{\text{SLA}}\}\|}{N_{\text{completed}}} \times 100\%$$ | % | Client latency & response code | `utils/run_benchmark.py`<br>`row["sla_pass_rate_pct"]` | Đã có sẵn | Đặt ngưỡng SLA limit (vd 300ms), test mẫu request 200ms (pass) và 400ms (fail SLA) |
| 8 | **SLA Pass Window (sla_pass)** | Đánh giá tổng thể cửa sổ đo có đạt chuẩn SLA kép (P95 $\le$ Limit VÀ Error Rate $\le$ Limit) hay không | $$\text{sla\_pass} = (L_{95} \le L_{\text{SLA\_limit}}) \land (ER \le ER_{\text{limit}})$$ | Boolean | Tổng hợp $L_{95}$ và $ER$ | `utils/run_benchmark.py`<br>`row["sla_pass"]` | Đã có sẵn | Kiểm tra các trường hợp biên: $L_{95}$ vượt ngưỡng $\to$ False; $ER$ vượt ngưỡng $\to$ False; thỏa cả hai $\to$ True |
| **II** | **Mục 2.6.2: Phân phối tải** | | | | | | | |
| 9 | **Request Share per Backend (RSpB)** | Tỷ lệ phần trăm request được tiếp nhận và xử lý bởi từng backend ($k \in \{A, B, C\}$) | $$\text{RSpB}_k = \frac{\text{Requests}_k}{\sum_{j \in \{A,B,C\}} \text{Requests}_j} \times 100\%$$ | % | Header `X-Backend-ID` và response JSON body | `utils/run_benchmark.py`<br>`row["server_a/b/c_request_share_pct"]` | Đã có sẵn | Kiểm tra $\sum_{k} \text{RSpB}_k = 100\%$; thuật toán RR cho tỷ lệ xấp xỉ 33.33% mỗi server |
| 10 | **Load Imbalance (LI / request_imbalance_pct)** | Mức độ chênh lệch tải cực đại giữa backend nhận nhiều nhất và ít nhất so với mức tải trung bình | $$LI = \frac{\max(R_k) - \min(R_k)}{\bar{R}} \times 100\%$$ với $\bar{R} = \frac{1}{3}\sum_{k} R_k$ | % | Đếm request theo server | `utils/run_benchmark.py`<br>`row["request_imbalance_pct"]` | Đã có sẵn | Khi 3 server nhận request bằng nhau $\to LI = 0\%$; khi dồn hết vào 1 server $\to LI = 300\%$ |
| 11 | **Load Imbalance CV (load_imbalance_cv)** | Hệ số biến thiên (Coefficient of Variation) của số request giữa các backend | $$CV = \frac{\sigma(R)}{\bar{R}} = \frac{\sqrt{\frac{1}{3}\sum (R_k - \bar{R})^2}}{\bar{R}}$$ | Vô thứ nguyên | Đếm request theo server | `utils/run_benchmark.py`<br>`row["load_imbalance_cv"]`<br>`statistics.pstdev` | Đã có sẵn | $CV = 0$ khi phân phối hoàn hảo, $CV > 0$ khi có độ lệch chuẩn |
| 12 | **Active Requests per Backend (ARpB)** | Số lượng request đang được xử lý đồng thời tại mỗi backend tại thời điểm quan sát | Đếm số request đã vào hàm xử lý nhưng chưa gửi phản hồi: `active_requests` | req | Backend endpoint `/metrics` key `arpb` | `backend_servers/server.py`<br>`utils/run_benchmark.py`<br>`row["server_x_active_requests"]` | Đã có sẵn | Gửi request sleep dài, gọi `/metrics` kiểm tra `arpb` tăng, sau khi xong kiểm tra `arpb` giảm về 0 |
| **III** | **Mục 2.6.3: Khả năng thích nghi** | | | | | | | |
| 13 | **Adaptation Time (AT)** | Thời gian từ khi xuất hiện sự kiện biến động tải/mất cân bằng đến khi hệ thống phát hiện và thực hiện chuyển đổi chính sách | $$AT = T_{\text{switch}} - T_{\text{event\_start}}$$ (tính bằng ms) | ms / s | Log quyết định của Policy (`gateway/policy.py`) | `gateway/policy.py`<br>`utils/run_benchmark.py`<br>`row["adaptation_time_ms"]` | Mới cải tiến | Tạo tải burst/mất cân bằng tại $T_0$, policy tích lũy đủ $N$ confirmations tại $T_1$, tính $AT = T_1 - T_0$. Đã test qua unit test `test_alb_mtt_policy.py` |
| 14 | **Recovery Time (RT)** | Thời gian từ khi tải đột biến chấm dứt (hoặc backend phục hồi) đến khi hệ thống ổn định và chuyển lại trạng thái nền (RR) | $$RT = T_{\text{recover\_switch}} - T_{\text{event\_end}}$$ (tính bằng ms) | ms / s | Log quyết định của Policy sau cooldown | `gateway/policy.py`<br>`utils/run_benchmark.py`<br>`row["recovery_time_ms"]` | Mới cải tiến | Giảm tải về mức nền sau pha burst, theo dõi policy hết cooldown và chuyển về round_robin |
| **IV** | **Mục 2.6.4: Chi phí tài nguyên** | | | | | | | |
| 15 | **Backend CPU Usage (CPU_BA)** | Tỷ lệ sử dụng CPU của từng backend container hoặc tiến trình | Container cgroup-v2: $\frac{\Delta \text{usage\_usec}}{\Delta t \times \text{CPUs}} \times 100\%$ hoặc tiến trình psutil | % | Backend `/metrics` key `cpu_ba` | `backend_servers/server.py`: `_container_metrics`<br>`row["server_x_cpu_pct"]` | Đã có sẵn | Kiểm tra giá trị nằm trong đoạn $[0, 100]\%$, tăng khi chạy workload medium/heavy |
| 16 | **Backend RAM Usage (RAM_BA)** | Lượng bộ nhớ RAM đang được sử dụng bởi backend | Container cgroup-v2: $\frac{\text{memory.current}}{1024^2}$ (MB) hoặc RSS psutil | MB | Backend `/metrics` key `ram_ba_mb` | `backend_servers/server.py`: `_container_metrics`<br>`row["server_x_ram_mb"]` | Đã có sẵn | Kiểm tra giá trị RAM dương, phản ánh bộ nhớ cấp phát thực tế |
| 17 | **System Average CPU** | Tỷ lệ sử dụng CPU trung bình của cụm 3 server backend | $$\text{CPU}_{\text{sys}} = \frac{1}{3}\sum_{k \in \{A, B, C\}} \text{CPU}_k$$ | % | Trung bình CPU của 3 server | `utils/run_benchmark.py`<br>`row["system_cpu_avg_pct"]` | Đã có sẵn | Kiểm tra bằng trung bình cộng của 3 cột `server_a/b/c_cpu_pct` |
| 18 | **Backend Processing Time** | Thời gian thực thi logic nghiệp vụ thuần túy tại backend server (không tính network overhead) | $$T_{\text{proc}} = T_{\text{backend\_finish}} - T_{\text{backend\_start}}$$ | ms | Trả về trong payload JSON của `/work` | `backend_servers/server.py`<br>`utils/run_benchmark.py`<br>`row["server_x_avg_processing_ms"]` | Đã có sẵn | Kiểm tra với synthetic workload: light $\approx 20$ms, medium $\approx 100$ms + CPU work |
| 19 | **Gateway Overhead** | Thời gian trễ phát sinh do Gateway định tuyến, proxy và xử lý mạng trung gian | $$\text{Overhead} = L_{\text{e2e}} - T_{\text{proc}}$$ | ms | Hiệu số giữa latency e2e và processing time backend | `utils/run_benchmark.py`<br>`row["gateway_overhead_ms"]` | Mới cải tiến | Tính trung bình $\text{latency} - \text{processing\_time}$ của các request thành công; xác thực qua benchmark thật đạt $\approx 4-6$ms |
| **V** | **Mục 2.6.5: Độ tin cậy thí nghiệm** | | | | | | | |
| 20 | **Sent Requests (N_sent)** | Số lượng request thực sự được bộ tạo tải gửi đi | $$N_{\text{sent}} = \sum \text{slots}_{\text{sent=True}}$$ | req | Bộ đếm slot gửi của `load_generator.py` | `utils/run_benchmark.py`<br>`row["n_sent"]` | Đã có sẵn | Kiểm tra đẳng thức: $N_{\text{sent}} = N_{\text{success}} + N_{\text{failed}} + N_{\text{unresolved}}$ |
| 21 | **Completed Requests (N_completed)** | Số request đã nhận được phản hồi kết thúc (thành công hoặc thất bại) | $$N_{\text{completed}} = N_{\text{success}} + N_{\text{failed}}$$ | req | Sự kiện hoàn thành request | `utils/run_benchmark.py`<br>`row["n_completed"]` | Đã có sẵn | Kiểm tra đẳng thức: $N_{\text{completed}} \le N_{\text{sent}}$ |
| 22 | **Failed Requests (N_failed)** | Số request bị lỗi mạng, timeout hoặc mã trạng thái HTTP $\ge 400$ | Đếm số request có `ok == False` | req | HTTP status code & exceptions | `utils/run_benchmark.py`<br>`row["n_failed"]` | Đã có sẵn | Bơm request lỗi hoặc kill 1 server, đếm số fail tăng chính xác |
| 23 | **Skipped Requests (N_skipped)** | Số slot request theo kế hoạch nhưng không thể phát tải do bộ tạo tải bị nghẽn | $$N_{\text{skipped}} = N_{\text{planned}} - N_{\text{sent}}$$ | req | Đếm slot có `sent == False` | `utils/run_benchmark.py`<br>`row["n_skipped"]` | Đã có sẵn | Kiểm tra $N_{\text{planned}} = N_{\text{sent}} + N_{\text{skipped}}$ qua `test_request_count_identities_and_sla` |
| 24 | **Planned Requests (N_planned)** | Tổng số request dự kiến phải phát ra theo cấu hình Target RPS và duration | $$N_{\text{planned}} = \text{Target RPS} \times \text{Duration}$$ | req | Cấu hình phase | `utils/run_benchmark.py`<br>`row["n_planned"]` | Đã có sẵn | Ví dụ phase 30 RPS trong 2s $\to N_{\text{planned}} = 60$ slots |
| 25 | **Unresolved Requests (N_unresolved)** | Số request đã gửi nhưng chưa kịp nhận phản hồi khi kết thúc cửa sổ đo | $$N_{\text{unresolved}} = N_{\text{sent}} - N_{\text{completed}}$$ | req | Đếm request pending | `utils/run_benchmark.py`<br>`row["n_unresolved"]` | Đã có sẵn | Kiểm tra $N_{\text{unresolved}} \ge 0$, về 0 khi drain xong |
| 26 | **Actual RPS** | Tốc độ gửi request thực tế của bộ tạo tải trong cửa sổ đo | $$\text{Actual RPS} = \frac{N_{\text{sent}}}{\Delta t}$$ | req/s | Bộ đếm slot gửi | `utils/run_benchmark.py`<br>`row["actual_rps"]` | Đã có sẵn | So sánh $\text{Actual RPS}$ với $\text{Target RPS}$ để phát hiện bộ tạo tải có bị chậm hay không |

---

## 3. Các quy tắc đẳng thức kế toán (Accounting Invariants)
Để đảm bảo dữ liệu benchmark không bao giờ bị sai lệch hoặc mất mát, hệ số kiểm toán sau đây bắt buộc phải thỏa mãn trên mọi dòng CSV:
1. **Bảo toàn Slot phát tải:**
   $$N_{\text{planned}} = N_{\text{sent}} + N_{\text{skipped}}$$
2. **Bảo toàn Trạng thái Request:**
   $$N_{\text{sent}} = N_{\text{success}} + N_{\text{failed}} + N_{\text{unresolved}}$$
3. **Bảo toàn Request hoàn thành:**
   $$N_{\text{completed}} = N_{\text{success}} + N_{\text{failed}}$$
4. **Bảo toàn Phân phối Server:**
   $$\sum_{k \in \{A, B, C\}} N_{\text{requests}, k} = N_{\text{routed\_total}}$$
   $$\sum_{k \in \{A, B, C\}} \text{RSpB}_k = 100.0\% \quad (\text{khi } N_{\text{routed\_total}} > 0)$$

---
*Ngày cập nhật:* 27/10/2026  
*Người lập:* Nhóm nghiên cứu G17
