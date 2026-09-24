# Distributed Cloud Performance Lab

Kiến trúc local:

- Gateway/Web/Load Generator: `http://127.0.0.1:8000`
- Backend A: `http://127.0.0.1:8001`
- Backend B: `http://127.0.0.1:8002`
- Backend C: `http://127.0.0.1:8003`

## Cài đặt

```bash
pip install -r requirements.txt
```

## Chạy

Terminal 1:

```bash
python scripts/run_backends.py
```

Terminal 2:

```bash
python scripts/run_gateway.py
```

Mở `http://127.0.0.1:8000`.

## Routing runtime

Dashboard cho phép đổi trực tiếp giữa:

- Round Robin
- Random
- Least Connections
- Least Response Time

Việc đổi policy có hiệu lực ngay, không cần restart Gateway.

## Workload

Hai chiều tải được tách độc lập:

- `Low / Medium / High / Burst / Custom RPS`: số request mỗi giây do Load Generator tạo.
- `Light / Medium / Heavy`: độ nặng xử lý của từng request ở backend.

Nhờ vậy có thể benchmark, ví dụ, `15 RPS + Heavy` hoặc `40 RPS + Light`.

## Backend contract

Mỗi backend cung cấp:

- `GET /health`
- `POST /work`
- `GET /metrics`
- `POST /reset`

`POST /work` nhận JSON:

```json
{
  "workload": "light",
  "payload_size": 100
}
```

## Phân tích & Trực quan hóa Benchmark (`utils/parse_and_evaluate.py`)

Công cụ phân tích và trực quan hóa kết quả benchmark với đầy đủ biểu đồ, đồ thị:

### Chạy phân tích mặc định (tự động đọc `results/results_benchmark.csv`):

```bash
python utils/parse_and_evaluate.py
```

### Chạy phân tích với file tùy chỉnh:

```bash
python utils/parse_and_evaluate.py -i results/results_benchmark.csv -o results/evaluation
```

### Các tệp đầu ra được sinh tự động trong `results/evaluation/`:
- **`benchmark_evaluation_report.html`**: Báo cáo trực quan hóa Dashboard tương tác đa tab, hỗ trợ chuyển đổi giao diện Sáng/Tối (Light/Dark mode), tích hợp đầy đủ biểu đồ đồ thị trực quan (Chart.js + SVG fallback ngoại tuyến):
  - Phổ độ trễ P50, P95, P99 và Avg Latency.
  - Tiến trình độ trễ theo thời gian (Timeline).
  - So sánh Thông lượng thực tế (Throughput) vs Tải gửi (Offered RPS).
  - Tỉ lệ phân chia lưu lượng máy chủ Backend (% Share Server A, B, C).
  - Mức độ lệch tải hệ thống (Request Imbalance %).
  - Sử dụng tài nguyên máy chủ (CPU% & RAM%).
  - Tỉ lệ tuân thủ tiêu chuẩn cam kết dịch vụ (SLA Pass Rate).
- **`benchmark_evaluation_report.md`**: Báo cáo học thuật định dạng Markdown chuẩn, sẵn sàng trích xuất bảng biểu số liệu vào báo cáo tuần của nhóm G17.
- **`benchmark_summary.csv`**: Bảng dữ liệu thống kê tổng hợp rút gọn.
- **`benchmark_evaluation.json`**: Dữ liệu JSON chi tiết phục vụ tích hợp hệ thống.

