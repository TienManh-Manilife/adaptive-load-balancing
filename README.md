# NGHIÊN CỨU VÀ XÂY DỰNG HỆ THỐNG ĐIỀU PHỐI TÀI NGUYÊN CLOUD VÀ CÂN BẰNG TẢI TỰ THÍCH NGHI DỰA TRÊN AI CHO DỊCH VỤ WEB PHÂN TÁN

## Thành viên

```
Nguyễn Tiến Mạnh
Đào Văn Toàn
Nguyễn Minh Tú
```

## Mục tiêu chủ đề:

```
Thiết kế một kiến trúc điều phối tài nguyên đám may và cân bằng tải cho server dựa trên AI. Cụ thể hóa trường hợp cho một dịch vụ web phân tán.
```

## Cấu trúc thư mục

```text
CVDHDCNTT/
├── README.md
├── .gitignore
├── requirements.txt
├── check_benchmark.txt
├── task.txt
├── backend_servers/
│   └── server.py                 # Dịch vụ backend
├── gateway/
│   ├── app.py                    # API gateway và dashboard
│   ├── balancer.py               # Thuật toán cân bằng tải
│   ├── policy.py                 # Chính sách thay đổi thuật toán
│   └── static/
│       └── index.html            # Giao diện dashboard
├── results/
│   ├── benchmark_all_no_ai.csv   # Dữ liệu benchmark đầu vào
│   └── evaluation_v2/            # Báo cáo phân tích V2
│       ├── benchmark_summary.csv
│       ├── benchmark_scenario_summary.csv
│       ├── benchmark_run_summary.csv
│       ├── benchmark_phase_summary.csv
│       ├── benchmark_architecture_summary.csv
│       ├── benchmark_evaluation.json
│       ├── benchmark_evaluation_report.md
│       └── benchmark_evaluation_report.html
├── scripts/
│   ├── run_backends.py           # Khởi chạy các backend
│   ├── run_gateway.py            # Khởi chạy gateway
│   └── run_local.py              # Khởi chạy môi trường local
└── utils/
    ├── load_generator.py         # Tạo tải HTTP cho benchmark
    ├── merge_benchmarks.py       # Gộp CSV benchmark cùng schema, phát hiện cửa sổ trùng
    ├── parse_and_evaluate.py     # Phân tích và xuất báo cáo benchmark
    ├── prepare_training_data.py  # Lọc dữ liệu benchmark và tạo nhãn run-level
    ├── run_benchmark.py          # Chạy benchmark mới
    ├── run_benchmark_resume.py   # Tiếp tục benchmark đã bắt đầu
    └── scenarios.txt             # Cấu hình kịch bản benchmark
```

Thư mục `venv/` là môi trường Python cục bộ và thường không được đưa vào kho mã nguồn.

## Chạy chương trình

Đảm bảo đã cài thư viện từ requirements.txt

```
Bước 1: Chạy 2 file run_backends.py và run_gateway.py
Bước 2: Tùy mục tiêu mà chạy tiếp:
    - Nếu muốn vào web dashboard thì chạy file run_local.py
    - Nếu muốn thực hiện benchmark thì run_benchmark.py hoặc run_benchmark_resume.py
    Chạy 5 baseline + heuristic + hybrid RR/LCS: python utils/run_benchmark.py --architecture basic --output results/basic_routing_comparison.csv
    Chỉ so sánh heuristic và chia tải: python utils/run_benchmark.py --architecture basic --algorithms adaptive_rr_lcs,hybrid_rr_lcs --scenario steady_basic_light_30 --output results/routing_smoke.csv
    Gộp benchmark cũ và mới: python utils/merge_benchmarks.py results/benchmark_all_no_ai.csv results/week5_routing_benchmark.csv --output results/week5_benchmark_combined.csv
    Tạo dataset run-level: python utils/prepare_training_data.py results/week5_benchmark_combined.csv results/training_data_week5.csv
    Đang chạy dở thì tiếp tục: python utils/run_benchmark_resume.py --architecture all --output results/benchmark_all_no_ai.csv --resume
    <Chú ý tên file output>
    - Chạy bộ phân tích: python utils/parse_and_evaluate.py --input results/basic_routing_comparison.csv --output-dir results/evaluation_routing
```

###### Last update: 14/10/2026

## Heuristic RR/LCS

Policy tự động mặc định tắt để không ảnh hưởng baseline. Bật/tắt qua `POST /policy/auto` với JSON `{"enabled": true}` hoặc `false`; xem trạng thái qua `GET /policy/auto`. Policy dùng độ lệch số kết nối đang hoạt động, yêu cầu 3 mẫu liên tiếp và cooldown 10 giây. Lịch sử lý do nằm trong `GET /metrics-json` ở `policy_events`.

Benchmark runner nhận năm thuật toán baseline (RR, Random, LCS, Least Response Time, WRR) cùng `adaptive_rr_lcs` và `hybrid_rr_lcs` trong `--algorithms`, ghi lần lượt variant `basic_adaptive_rr_lcs` và `basic_hybrid_rr_lcs` cùng policy/action/nhánh routing vào schema CSV hiện tại. Hybrid chia request luân phiên 50/50; đây là phép thử phân luồng, không phải hai thuật toán cùng chọn backend cho một request. Bộ tạo dữ liệu huấn luyện tổng hợp theo run, ưu tiên SLA compliance rồi error/P95/load/imbalance và chia train/test theo scenario family. Đây là nhãn chọn thuật toán theo scenario; chưa phải dữ liệu trạng thái tức thời để học controller.


## Objective và SLA mặc định

Các scenario kế thừa `sla_p95_limit_ms=300` và `sla_error_limit_pct=1` trong `utils/scenarios.txt`; có thể ghi đè theo từng scenario. Khi so sánh/xếp hạng bằng `utils/scoring.py`, kết quả có bằng chứng SLA đạt được xếp trước kết quả vi phạm; trong cùng nhóm SLA mới so điểm tổng hợp. Mức tuân thủ tối thiểu ban đầu là 95% cửa sổ đo. Đây là objective thí nghiệm, cần được xác nhận theo yêu cầu dịch vụ thực tế.


## AI actions

`POST /actions/execute` nhận một trong các action `SET_ALGORITHM`, `SET_WEIGHTS`, `SCALE_OUT`, hoặc `SCALE_IN`. Ví dụ: `{"action":"SET_ALGORITHM","algorithm":"least_connections"}` hoặc `{"action":"SET_WEIGHTS","weights":{"A":5,"B":3,"C":2}}`. Scale nhận `count` tùy chọn từ 1 đến 3 và hiện chỉ mô phỏng, giới hạn desired instances trong khoảng 1..6 cùng cooldown 30 giây; action không tạo/xóa backend thật và không đổi routing. Dùng `GET /actions` để xem trạng thái và lịch sử action.


## Kết quả thực nghiệm tuần 5

`results/week5_routing_benchmark.csv` ghi lại 7 thuật toán qua 3 kịch bản steady, 2 lần lặp mỗi tổ hợp. Báo cáo tổng hợp nằm trong `results/evaluation_week5_routing/`; bảng so sánh gọn ở `results/routing_comparison_summary.csv` và ghi chú ở `results/week5_routing_findings.md`. Đây là lượt đo thăm dò, chưa đại diện cho toàn bộ workload. Dataset `results/training_data_week5.csv` gộp benchmark cũ và mới, được lọc/gắn nhãn run-level; đây là dữ liệu chuẩn bị, chưa huấn luyện AI.

Benchmark runner thường và runner tiếp tục ghi nhớ rồi khôi phục thuật toán cùng trạng thái auto-policy của gateway khi kết thúc.
