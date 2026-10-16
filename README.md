# NGHIÊN CỨU VÀ XÂY DỰNG HỆ THỐNG TÍCH HỢP CÂN BẰNG TẢI VÀ ĐIỀU PHỐI TÀI NGUYÊN TỰ ĐỘNG CHO DỊCH VỤ WEB PHÂN TÁN

## Thành viên

```
Nguyễn Tiến Mạnh
Đào Văn Toàn
Nguyễn Minh Tú
```

## Mục tiêu chủ đề:

```
Thiết kế một kiến trúc tự động cân bằng tải và điều phối tài nguyên tự động. Cụ thể hóa trường hợp cho một dịch vụ web phân tán.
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
│   ├── policy.py                 # Chính sách heuristic RR/LCS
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
│   └── run_local.py              # Khởi chạy môi trường local - Web dashboard
└── utils/
    ├── load_generator.py         # Tạo tải HTTP cho benchmark
    ├── merge_benchmarks.py       # Gộp CSV benchmark cùng schema, phát hiện cửa sổ trùng
    ├── parse_and_evaluate.py     # Phân tích và xuất báo cáo benchmark
    ├── prepare_training_data.py  # Lọc dữ liệu benchmark và tạo nhãn run-level
    ├── run_benchmark.py          # Chạy benchmark mới
    ├── run_benchmark_resume.py   # File benchmark đã chạy nhưng bị dừng, thì tiếp tục chạy file này.
    └── scenarios.txt             # Cấu hình kịch bản benchmark
```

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

###### Last update: 16/10/2026
