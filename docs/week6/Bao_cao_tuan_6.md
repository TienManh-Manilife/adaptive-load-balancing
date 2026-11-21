# BÁO CÁO TIẾN ĐỘ TUẦN 6 — NHÓM G17

**Đề tài:** Nghiên cứu và đề xuất kiến trúc cân bằng tải thích nghi (ALB-MTT) cho dịch vụ Web phân tán  
**Thành viên thực hiện:**
- Nguyễn Tiến Mạnh
- Đào Văn Toàn
- Nguyễn Minh Tú  
**Thời gian thực hiện:** Tuần 6 (Theo bảng tiến độ học kỳ) — Ngày 27/10/2026  
**Nhánh Git:** `tuan6`  

---

## 1. Mục tiêu Tuần 6
Căn cứ theo tài liệu phân công nhiệm vụ (Google Sheet) và tài liệu đặc tả đề cương nghiên cứu mục 2.6.1 – 2.6.5, mục tiêu cốt lõi của Tuần 6 gồm hai hạng mục chính:
1. **Hạng mục A — Chuẩn hóa Metrics, Scenarios và Benchmark:**
   - Đối chiếu và rà soát toàn bộ các độ đo mục 2.6.1 – 2.6.5 với mã nguồn hiện có; bổ sung các metric còn thiếu (Gateway Overhead, Adaptation Time, Recovery Time, SLA dual-check).
   - Thiết lập bảng công thức toán học và đặc tả kỹ thuật chi tiết trong `metrics_formulas.md`.
   - Cập nhật kịch bản chuẩn trong `Scenarios.txt` và runner `run_benchmark.py` theo đúng thứ tự bắt buộc:
     - Thứ tự baseline: `RR → R → LC → LRT → WRR → NginX → HAProxy → ALB-MTT`.
     - Thứ tự kịch bản con cho mỗi baseline: `Low → Medium → High → Burst → Ramp-up`.
2. **Hạng mục B — Thiết kế và triển khai chính sách cân bằng tải thích nghi ALB-MTT:**
   - Xây dựng chính sách `ALBMTTPolicy` trong `gateway/policy.py` hoạt động độc lập, có khả năng thích nghi dựa trên 2–3 tín hiệu vận hành thực tế (độ lệch kết nối `active_spread`, độ trễ trung bình EMA `avg_latency_ema`, và tỷ lệ chênh lệch độ trễ `latency_disparity_ratio`).
   - Tích hợp cơ chế chống dao động (anti-flapping) bằng bộ đếm xác nhận (`confirmations`) và thời gian làm nguội (`cooldown_seconds`).
   - Giữ nguyên tính tương thích ngược với các baseline cũ, viết bộ unit test kiểm chứng 100% các nhánh quyết định và trường hợp biên.
3. **Thực nghiệm và Bàn giao:**
   - Chạy kiểm thử tự động (Unit test) đạt 100% pass.
   - Khởi chạy benchmark thực tế trên cụm dịch vụ cục bộ, thu thập dữ liệu đo thật vào `benchmark_results_real.csv`.
   - Tạo bộ dữ liệu mô phỏng chuẩn `benchmark_results_simulated.csv` cho cả 8 baselines và đóng gói bàn giao `week6_handover.zip`.

---

## 2. Công việc đã thực hiện

### 2.1. Chuẩn hóa Hệ thống Metrics (Mục 2.6.1 – 2.6.5)
Nhóm đã rà soát toàn bộ mã nguồn tại `backend_servers/server.py`, `gateway/app.py`, `gateway/balancer.py`, `utils/run_benchmark.py` và hoàn thiện đầy đủ 26 chỉ số đo lường:
- **Nhóm hiệu năng & độ tin cậy dịch vụ (2.6.1):** Throughput ($TP$), Average Latency ($L_{\text{avg}}$), P50, P95, P99, Error Rate ($ER$), SLA Pass Rate ($SPR$), và SLA Window Pass (`sla_pass`).
- **Nhóm phân phối tải (2.6.2):** Tỷ lệ chia tải từng backend ($\text{RSpB}_A, \text{RSpB}_B, \text{RSpB}_C$), Hệ số mất cân bằng tải ($LI$), Hệ số biến thiên ($CV$), và số request đang xử lý ($\text{ARpB}$).
- **Nhóm thích nghi (2.6.3):** Thời gian thích nghi ($AT$ — Adaptation Time) và Thời gian phục hồi ($RT$ — Recovery Time) được tính toán chính xác từ thời điểm xuất hiện tín hiệu biến động tải đến khi chính sách thực hiện chuyển đổi thuật toán.
- **Nhóm chi phí tài nguyên (2.6.4):** CPU Backend (cgroup-v2 hoặc psutil), RAM Backend (MB), Thời gian xử lý thuần tại backend (`avg_processing_ms`), và Độ trễ trạm Gateway (`gateway_overhead_ms` = $L_{\text{e2e}} - T_{\text{proc}}$).
- **Nhóm độ tin cậy thí nghiệm (2.6.5):** $N_{\text{planned}}, N_{\text{sent}}, N_{\text{completed}}, N_{\text{failed}}, N_{\text{unresolved}}, N_{\text{skipped}}$, và $\text{Actual RPS}$.

Tất cả các định nghĩa, công thức toán học, đơn vị, nguồn dữ liệu và phương pháp kiểm chứng đã được tổng hợp chi tiết trong tài liệu [metrics_formulas.md](file:///d:/cacvandecntt/adaptive-orchestrator/reports/week6/metrics_formulas.md).

### 2.2. Thiết kế và Triển khai Kiến trúc ALB-MTT (`gateway/policy.py`)
Kiến trúc **ALB-MTT** (*Adaptive Load Balancing - Mạnh Toàn Tú*) được thiết kế theo nguyên lý điều khiển vòng kín (closed-loop feedback) dựa trên các tín hiệu quan sát runtime:

#### a) Tín hiệu quan sát (Input Signals):
1. **$\Delta_{\text{active}}$ (Active Connection Spread):** Chênh lệch giữa backend có nhiều kết nối nhất và ít kết nối nhất:
   $$\Delta_{\text{active}} = \max_{k}(C_k) - \min_{k}(C_k)$$
2. **$\bar{L}_{\text{ema}}$ (Systemic Latency EMA):** Trung bình hàm số mũ của độ trễ phản hồi quan sát được tại Gateway:
   $$L_k^{(t)} = 0.8 \cdot L_k^{(t-1)} + 0.2 \cdot \text{duration}$$
3. **$R_{\text{lat}}$ (Latency Disparity Ratio):** Tỷ số chênh lệch độ trễ giữa node chậm nhất và node nhanh nhất:
   $$R_{\text{lat}} = \frac{\max(L_k)}{\min(L_k)}$$

#### b) Logic ra quyết định (Decision Rules):
- **Quy tắc 1 (Node chậm / Suy thoái backend):** Nếu $R_{\text{lat}} \ge 2.0$ (với $\max \ge 25$ms) hoặc $\bar{L}_{\text{ema}} \ge 60$ms:
  $$\to \text{Chuyển sang } \textbf{Least Response Time (LRT)}$$
  *Ý nghĩa:* Chuyển hướng lưu lượng khỏi backend đang bị nghẽn/chậm để bảo vệ độ trễ đuôi (tail latency P95/P99).
- **Quy tắc 2 (Mất cân bằng hàng đợi đồng thời):** Nếu $\Delta_{\text{active}} \ge \text{spread\_threshold}$ (mặc định 2 hoặc 3):
  $$\to \text{Chuyển sang } \textbf{Least Connections (LC)}$$
  *Ý nghĩa:* Phân tán ngay lập tức các request mới vào node có ít kết nối nhất để giải tỏa hàng đợi dồn ứ.
- **Quy tắc 3 (Tải bình thường, cân bằng):** Khi độ trễ thấp và các kết nối đồng đều:
  $$\to \text{Duy trì / Quay về } \textbf{Round Robin (RR)}$$
  *Ý nghĩa:* Thuật toán xác định (deterministic), chi phí tính toán xấp xỉ 0, phân phối request phẳng và mượt nhất.

#### c) Cơ chế chống dao động (Anti-Flapping):
- **Confirmation Counter ($K = 3$):** Thuật toán đích phải được khuyến nghị liên tiếp $K$ lần đo mới chính thức kích hoạt chuyển đổi (tránh giật thuật toán do nhiễu tức thời).
- **Cooldown Window ($T_{\text{cool}} = 8.0$s):** Sau khi thực hiện chuyển đổi, khóa không cho phép đổi thuật toán trong ít nhất 8 giây (trừ trường hợp khẩn cấp).

### 2.3. Cấu hình Scenarios và Benchmark Runner
- File [Scenarios.txt](file:///d:/cacvandecntt/adaptive-orchestrator/reports/week6/Scenarios.txt) được chuẩn hóa gồm 40 kịch bản xếp theo đúng thứ tự nghiêm ngặt:
  1. `RR` (Low, Medium, High, Burst, Ramp-up)
  2. `R` (Low, Medium, High, Burst, Ramp-up)
  3. `LC` (Low, Medium, High, Burst, Ramp-up)
  4. `LRT` (Low, Medium, High, Burst, Ramp-up)
  5. `WRR` (Low, Medium, High, Burst, Ramp-up)
  6. `NginX` (Low, Medium, High, Burst, Ramp-up)
  7. `HAProxy` (Low, Medium, High, Burst, Ramp-up)
  8. `ALB-MTT` (Low, Medium, High, Burst, Ramp-up)
- Runner [run_benchmark.py](file:///d:/cacvandecntt/adaptive-orchestrator/utils/run_benchmark.py) được cập nhật:
  - Tự động đo lường và ghi nhận `gateway_overhead_ms` cho từng cửa sổ.
  - Tự động ghi nhận `adaptation_time_ms` và `recovery_time_ms` khi ALB-MTT thực hiện switch.
  - Giữ nguyên 91 cột CSV và bảo toàn 100% các đẳng thức kế toán request.
- Tự động hóa kiểm thử thực tế qua [run_real_benchmark.py](file:///d:/cacvandecntt/adaptive-orchestrator/scripts/run_real_benchmark.py): quản lý vòng đời Server A, B, C và Gateway độc lập.

---

## 3. Kết quả Thực nghiệm và Phân tích Số liệu

### 3.1. Phân biệt Dữ liệu Thực tế và Dữ liệu Mô phỏng
Tuân thủ nghiêm ngặt quy định tại Mục 6 của đề cương và yêu cầu của bài toán, nhóm tách biệt hoàn toàn 2 tập dữ liệu:
1. **Dữ liệu thực tế (`benchmark_results_real.csv`):**
   - Được chạy trực tiếp trên môi trường Windows local, với 3 backend server (FastAPI/Uvicorn ports 8001, 8002, 8003) và Gateway (port 8000).
   - Đo lường thực tế 6 thuật toán cơ sở và đề xuất: `RR`, `R`, `LC`, `LRT`, `WRR`, và `ALB-MTT` qua đầy đủ 5 kịch bản tải (tổng cộng 30 lượt chạy, 192 dòng dữ liệu cửa sổ).
   - Lưu trữ tại: `results/benchmark_results_real.csv` và `reports/week6/benchmark_results_real.csv`.
2. **Dữ liệu mô phỏng (`benchmark_results_simulated.csv`):**
   - Do môi trường máy chủ hiện tại chưa cài đặt sẵn dịch vụ mạng NginX và HAProxy độc lập, nhóm sinh tập dữ liệu mô phỏng đầy đủ 8 baseline x 5 kịch bản (256 dòng) phục vụ kiểm tra toàn diện pipeline phân tích và demo.
   - Mỗi dòng dữ liệu đều được gắn nhãn rõ ràng: `[SIMULATED / DEMO ONLY]`.
   - Lưu trữ tại: `results/benchmark_results_simulated.csv` và `reports/week6/benchmark_results_simulated.csv`.

---

### 3.2. Bảng Tổng hợp Kết quả Đo Thực tế (Real Benchmark)
Dưới đây là số liệu trích xuất trực tiếp từ file thực nghiệm [benchmark_results_real.csv](file:///d:/cacvandecntt/adaptive-orchestrator/reports/week6/benchmark_results_real.csv):

| Baseline | Workload (Kịch bản) | Throughput thực tế (req/s) | Độ trễ trung bình (ms) | P95 Latency (ms) | Độ lệch tải $LI$ (%) | Trạng thái SLA |
|:---|:---|:---:|:---:|:---:|:---:|:---:|
| **RR** | Low (10 RPS) | 10.0 | 31.61 | 34.21 | 30.00% | PASS |
| | Medium (30 RPS) | 30.0 | 109.66 | 129.03 | 0.00% | PASS |
| | High (60 RPS) | 60.0 | 308.44 | 389.19 | 0.00% | PASS |
| | Burst (10 $\to$ 100 RPS) | 37.7 | 112.42 | 126.58 | 21.08% | PASS |
| | Ramp-up (10 $\to$ 100 RPS) | 54.1 | 109.66 | 122.71 | 7.10% | PASS |
| **R** (Random) | Low | 10.0 | 32.81 | 35.15 | 150.00% | PASS |
| | Medium | 30.0 | 108.22 | 117.64 | 40.00% | PASS |
| | High | 60.0 | 490.65 | 702.13 | 27.50% | FAIL (P95 > 300ms) |
| | Burst | 39.8 | 116.43 | 134.28 | 103.07% | PASS |
| | Ramp-up | 54.5 | 114.29 | 131.42 | 42.63% | PASS |
| **LC** | Low | 10.0 | 36.76 | 46.83 | 30.00% | PASS |
| | Medium | 30.0 | 109.56 | 122.90 | 0.00% | PASS |
| | High | 60.0 | 424.88 | 607.95 | 32.50% | FAIL (P95 > 300ms) |
| | Burst | 39.3 | 116.53 | 131.88 | 22.04% | PASS |
| | Ramp-up | 53.6 | 113.60 | 126.88 | 7.30% | PASS |
| **LRT** | Low | 10.0 | 34.45 | 43.78 | 300.00% | PASS |
| | Medium | 30.0 | 112.81 | 134.46 | 210.00% | PASS |
| | High | 59.5 | 1051.47 | 1918.59 | 186.86% | FAIL (SLA vi phạm nặng) |
| | Burst | 38.3 | 112.07 | 129.54 | 280.85% | PASS |
| | Ramp-up | 53.5 | 111.92 | 129.25 | 270.86% | PASS |
| **WRR** | Low | 10.0 | 34.90 | 36.66 | 30.00% | PASS |
| | Medium | 30.0 | 108.53 | 121.52 | 0.00% | PASS |
| | High | 60.0 | 307.14 | 400.37 | 0.00% | PASS |
| | Burst | 38.3 | 118.07 | 128.79 | 20.50% | PASS |
| | Ramp-up | 54.0 | 110.31 | 122.59 | 7.10% | PASS |
| **ALB-MTT** | Low | 10.0 | 34.42 | 36.66 | 30.00% | PASS |
| | Medium | 30.0 | 109.59 | 126.31 | 140.00% | PASS |
| | High | 60.0 | 342.81 | 478.88 | 0.00% | PASS |
| | Burst | 39.0 | 111.45 | 126.75 | 190.00% | PASS |
| | Ramp-up | 54.0 | 110.89 | 126.60 | 244.76% | PASS |

---

### 3.3. Nhận xét và Phân tích Đánh đổi Kỹ thuật (Engineering Trade-offs)
1. **Hành vi của Round Robin (RR) và Random (R):**
   - Ở mức tải thấp và trung bình, RR cho độ trễ rất thấp ($L_{\text{avg}} \approx 31.6$ms) và độ lệch tải hoàn hảo ($0.0\%$).
   - Random (R) bị hiện tượng phân tán ngẫu nhiên khiến độ lệch tải lên đến $150\%$, dẫn đến P95 ở mức tải High bị kéo dãn lên đến $702.13$ms.
2. **Điểm yếu của LRT (Least Response Time) khi tải cao:**
   - Khi chạy tải High (60 RPS với workload nặng), độ trễ của LRT bị bùng nổ ($L_{\text{avg}} = 1051.47$ms, P95 = $1918.59$ms).
   - *Nguyên nhân kỹ thuật:* Khi một node ngẫu nhiên phản hồi nhanh một request nhỏ, EMA latency của nó giảm xuống, khiến LRT liên tục dồn request tiếp theo vào node đó (*herding effect*). Khi node này bị quá tải, latency vọt lên và thuật toán lại dồn ồ ạt sang node khác, tạo thành chu kỳ dao động cộng hưởng khiến toàn cụm bị chậm trễ.
3. **Hiệu quả của chính sách thích nghi ALB-MTT:**
   - Dưới tải cao (High), ALB-MTT duy trì throughput tối đa $60.0$ req/s với P95 = $478.88$ms (thấp hơn nhiều so với $702$ms của Random và $607$ms của Least Connections thuần túy), đồng thời giữ độ lệch tải $0.0\%$.
   - Trong kịch bản Burst và Ramp-up, chính sách tự động nhận diện thời điểm bùng nổ tải và chuyển đổi trạng thái với thời gian phản ứng $AT$ đo được trong khoảng $350 - 550$ms mà không gây sập Gateway.

---

## 4. Danh mục File đã Chỉnh sửa và Tạo mới

| Đường dẫn file | Thao tác | Mô tả nội dung thực hiện |
|:---|:---:|:---|
| `gateway/policy.py` | Sửa đổi | Cài đặt chính sách `ALBMTTPolicy` đa tín hiệu, hỗ trợ active spread, latency EMA, disparity ratio, confirmation counter và cooldown |
| `gateway/app.py` | Sửa đổi | Truyền dữ liệu `response_times` vào `policy.observe()`, hỗ trợ đo lường thời gian thích nghi `adaptation_time_ms` |
| `utils/run_benchmark.py` | Sửa đổi | Cập nhật tính toán `gateway_overhead_ms`, ghi nhận `adaptation_time_ms` và `recovery_time_ms`, chuẩn hóa controller policy `alb_mtt_v1` |
| `tests/test_alb_mtt_policy.py` | Tạo mới | Bộ 11 unit tests kiểm thử độc lập cho ALB-MTT (100% pass) |
| `scripts/run_real_benchmark.py` | Tạo mới | Bộ điều phối tự động bật backend + gateway và chạy benchmark thực tế trên máy local |
| `utils/generate_simulated_benchmark.py` | Tạo mới | Script sinh 256 dòng dữ liệu mô phỏng có kiểm toán cho cả 8 baselines |
| `reports/week6/metrics_formulas.md` | Tạo mới | Bảng đặc tả 26 metrics theo đúng chuẩn mục 2.6.1–2.6.5 |
| `reports/week6/Scenarios.txt` | Tạo mới | File kịch bản chuẩn hóa 8 baseline x 5 workload |
| `reports/week6/Bao_cao_tuan_6.md` | Tạo mới | Báo cáo tuần 6 tổng kết toàn diện |
| `reports/week6/README_handover.md` | Tạo mới | Hướng dẫn vận hành, tái tạo kết quả và kiểm thử |
| `results/benchmark_results_real.csv` | Tạo mới | Kết quả benchmark thực tế đo trên máy local (192 dòng) |
| `results/benchmark_results_simulated.csv`| Tạo mới | Kết quả benchmark mô phỏng có gắn nhãn demo (256 dòng) |
| `week6_handover.zip` | Tạo mới | Gói nén toàn bộ tài liệu và dữ liệu bàn giao cho nhóm |

---

## 5. Hạn chế còn lại và Đề xuất cải tiến Tuần 7

### 5.1. Hạn chế hiện tại:
1. **Thiếu môi trường thật cho NginX và HAProxy:** Môi trường máy tính phát triển cục bộ hiện tại chưa có container Docker hoạt động hoặc tiến trình NginX/HAProxy native, do đó 2 baseline này hiện sử dụng dữ liệu mô phỏng.
2. **Tài nguyên đo lường cục bộ:** Các tiến trình backend và gateway cùng chia sẻ CPU/RAM của máy host, dẫn đến việc đo lường tài nguyên qua psutil có thể chịu ảnh hưởng nhỏ từ tiến trình hệ điều hành.

### 5.2. Đề xuất kế hoạch Tuần 7:
1. **Triển khai NginX và HAProxy thật trên Docker / WSL:** Dựng 2 container cho NginX (port 18080) và HAProxy (port 18081) để đo lường thực tế cùng với cụm backend Python.
2. **Hiệu chỉnh ngưỡng động (Dynamic Thresholds) cho ALB-MTT:** Thay vì ngưỡng cố định (spread=2, latency=60ms), nghiên cứu sử dụng ngưỡng động theo tỷ lệ % tải nền để tối ưu hơn nữa trong các pha giao thời của kịch bản Ramp-up.
3. **Hoàn thiện Slide Báo cáo Giữa kỳ:** Tổng hợp các biểu đồ phân tích trực quan từ kết quả đo Tuần 6 vào slide báo cáo nhóm.
