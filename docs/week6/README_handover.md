# HƯỚNG DẪN BÀN GIAO VÀ TÁI TẠO KẾT QUẢ — TUẦN 6 (WEEK 6 HANDOVER)
**Đề tài:** Nghiên cứu và đề xuất kiến trúc cân bằng tải thích nghi (ALB-MTT) cho dịch vụ Web phân tán  
**Nhóm:** G17 (Nguyễn Tiến Mạnh, Đào Văn Toàn, Nguyễn Minh Tú)  
**Nhánh Git:** `tuan6`  

---

## 1. Cấu trúc các file bàn giao Tuần 6
Tất cả các tài liệu, cấu hình và kết quả của Tuần 6 được lưu trữ tập trung tại thư mục `reports/week6/` và các đường dẫn chuẩn của dự án:

```text
adaptive-orchestrator/
├── reports/
│   └── week6/
│       ├── Bao_cao_tuan_6.md                 # Báo cáo tổng kết Tuần 6 chi tiết (văn phong sinh viên, đầy đủ minh chứng)
│       ├── metrics_formulas.md               # Danh mục và công thức 26 metrics chuẩn hóa theo mục 2.6.1–2.6.5
│       ├── Scenarios.txt                     # Cấu hình 40 kịch bản benchmark chuẩn (8 baselines x 5 workloads)
│       ├── README_handover.md                # Hướng dẫn bàn giao, môi trường, và lệnh tái tạo kết quả
│       ├── benchmark_results_real.csv        # Dữ liệu benchmark đo lường thực tế trên local services
│       └── benchmark_results_simulated.csv   # Dữ liệu benchmark mô phỏng [SIMULATED / DEMO ONLY]
├── week6_handover.zip                        # File ZIP đóng gói toàn bộ tài liệu và kết quả để nộp nhóm
├── gateway/
│   ├── policy.py                             # Chính sách thích nghi ALB-MTT đa tín hiệu (Active Spread + Latency EMA + Disparity)
│   └── app.py                                # Tích hợp ALB-MTT vào Gateway, truyền metric và đo lường thời gian thích nghi
├── utils/
│   ├── run_benchmark.py                      # Runner benchmark tuần tự 91 cột, tính toán Gateway Overhead & Adaptation Time
│   ├── scenarios.txt                         # File kịch bản gốc
│   ├── generate_simulated_benchmark.py       # Script sinh dữ liệu mô phỏng nhất quán cho pipeline & demo
│   └── scoring.py                            # Module chấm điểm và xếp hạng từ Tuần 5
├── scripts/
│   └── run_real_benchmark.py                 # Tự động khởi chạy cụm Backend A/B/C + Gateway và đo lường benchmark thật
└── tests/
    ├── test_alb_mtt_policy.py                # 11 unit tests kiểm tra toàn diện quyết định, ngưỡng, chống dao động của ALB-MTT
    ├── test_benchmark_metrics.py             # Unit tests kiểm tra tính đúng đắn kế toán các metrics
    ├── test_scoring.py                       # Unit tests chấm điểm và rerank
    └── test_wrr.py                           # Unit tests Weighted Round Robin
```

---

## 2. Yêu cầu môi trường & Cài đặt Dependencies
- **Hệ điều hành:** Windows 10/11 hoặc Linux (Ubuntu 22.04+).
- **Python:** Phiên bản Python 3.10 trở lên (khuyến nghị Python 3.12).
- **Cài đặt thư viện cần thiết:**
  ```bash
  pip install -r requirements.txt
  pip install pytest
  ```
  *(Các gói chính gồm: `fastapi`, `uvicorn`, `httpx`, `psutil`, `pydantic`, `pandas`, `numpy`, `pytest`)*

---

## 3. Hướng dẫn chạy kiểm thử (Unit Tests)
Chạy toàn bộ 53 bài unit test đã được kiểm chứng 100% pass:
```bash
python -m pytest tests/
```
Chạy riêng các bài test cho chính sách ALB-MTT:
```bash
python -m pytest tests/test_alb_mtt_policy.py -v
```

---

## 4. Hướng dẫn chạy Benchmark thực tế (Real Local Benchmark)
Dự án cung cấp script tự động hóa hoàn toàn `scripts/run_real_benchmark.py`:
- Tự động bật 3 server backend A (port 8001), B (port 8002), C (port 8003).
- Tự động bật Gateway (port 8000).
- Chờ kiểm tra sức khỏe (`/health`) và xác nhận Gateway đã phát hiện đủ 3 server online.
- Thực hiện đo tuần tự các baseline cục bộ (`RR`, `R`, `LC`, `LRT`, `WRR`, `ALB-MTT`) qua đủ 5 kịch bản (`Low`, `Medium`, `High`, `Burst`, `Ramp-up`).
- Tự động dọn dẹp và dừng sạch các tiến trình sau khi hoàn thành.

**Lệnh chạy:**
```bash
python scripts/run_real_benchmark.py --architecture basic --output results/benchmark_results_real.csv
```
Các tham số mở rộng:
- `--duration <giây>`: Độ dài mỗi phase (mặc định 2.0s để chạy nhanh, hoặc 10.0s - 30.0s cho chạy đầy đủ).
- `--repeat <số lần>`: Số lần lặp lại mỗi kịch bản (mặc định 1).
- `--warmup <giây>`: Thời gian làm nóng hệ thống (mặc định 0.5s).
- `--cooldown <giây>`: Thời gian nghỉ giữa các run (mặc định 0.5s).

---

## 5. Hướng dẫn sinh dữ liệu mô phỏng (Simulated Benchmark)
Trong trường hợp môi trường chưa có máy ảo độc lập cho NginX và HAProxy, nhóm cung cấp script sinh dữ liệu mô phỏng nhất quán cho cả 8 baseline x 5 kịch bản:
```bash
python utils/generate_simulated_benchmark.py
```
Kết quả được xuất ra `results/benchmark_results_simulated.csv` với nhãn rõ ràng `[SIMULATED / DEMO ONLY]` trên từng dòng, tuân thủ nghiêm ngặt các đẳng thức bảo toàn số lượng request.

---

## 6. Hướng dẫn chạy Gateway và Dashboard thủ công
Nếu muốn mở giao diện Web Dashboard để theo dõi trực quan:
- **Bước 1:** Khởi chạy 3 backend:
  ```bash
  python scripts/run_backends.py
  ```
- **Bước 2 (mở terminal mới):** Khởi chạy Gateway & Dashboard:
  ```bash
  python scripts/run_gateway.py
  ```
- **Bước 3:** Truy cập trình duyệt tại địa chỉ: `http://127.0.0.1:8000`
