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
    ├── parse_and_evaluate.py     # Phân tích và xuất báo cáo benchmark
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
    Chạy từ đầu: python utils/run_benchmark.py --architecture all  --output results/benchmark_all_no_ai.csv
    Đang chạy dở thì tiếp tục: python utils/run_benchmark_resume.py --architecture all --output results/benchmark_all_no_ai.csv --resume
    <Chú ý tên file output>
    - Chạy bộ phân tích: python utils/parse_and_evaluate_v2.py --input results/benchmark_all_no_ai.csv --output-dir results/evaluation_v2
```

###### Last update: 13/10/2026
