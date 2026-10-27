# NGHIÊN CỨU KIẾN TRÚC TÍCH HỢP CÂN BẰNG TẢI TỰ THÍCH NGHI CHO DỊCH VỤ WEB PHÂN TÁN

## Thành viên

```
Nguyễn Tiến Mạnh
Đào Văn Toàn
Nguyễn Minh Tú
```

## Mục tiêu chủ đề:

```
Thiết kế một kiến trúc tự động cân bằng tải tự thích nghi. Cụ thể hóa trường hợp cho một dịch vụ web phân tán.
```

## Baselines:

```
1. Baseline nhóm thuật toán load balancing
    - Round Robin (RR)
    - Random (R)
    - Least Connections (LC)
    - Least Response Time (LRT)
    - Weighted Round Robin (WRR) trọng số cố định
2. Baseline công nghệ
    - NginX
    - HAProxy
4. Phương pháp của nhóm:
    - Adaptive Load Balancing
```

## Độ đo:

**1. Năng lực xử lý**: Target RPS, Actual RPS, Throughput (RPS)
**2. Chất lượng dịch vụ**: Average Latency (ms), P95 Latency (ms), P99 Latency (ms), Error Rate (%), SLA Pass (%)
**3. Cân bằng tải**: RPS (each server), Active Requests (each server), Request Imbalance (%)
**4. Tài nguyên**: CPU Utilization (all & each server) (%), RAM Usage (all & each server) (MiB)
**5. Độ tin cậy thí nghiệm**: Sent, Failed, Skipped, Peak Pending

## Kết quả

#### Năng lực xử lý

#### Chất lượng dịch vụ

#### Cân bằng tải

#### Tài nguyên

#### Độ tin cậy thí nghiệm

## Cấu trúc thư mục (Chưa cập nhật)

```text
CVDHDCNTT/
├── README.md
├── .gitignore
├── .dockerignore
├── compose.yaml
├── Dockerfile
├── requirements.txt
├── backend_servers/
│   └── server.py                 # Dịch vụ backend
├── haproxy/
│   └── haproxy.conf              #
├── nginx/
│   └── nginx.conf                #
├── gateway/
│   ├── app.py                    # API gateway và dashboard
│   ├── balancer.py               # Thuật toán cân bằng tải
│   ├── policy.py                 # Chính sách heuristic RR/LCS
│   └── static/
│       └── index.html            # Giao diện dashboard
├── results/                      # Folder kết quả
├── scripts/
│   ├── run_backends.py           # Khởi chạy các backend
│   ├── run_gateway.py            # Khởi chạy gateway
│   └── run_web_dashboard.py      # Khởi chạy Web dashboard
└── utils/
    ├── load_generator.py         # Tạo tải HTTP cho benchmark
    ├── parse_and_evaluate.py     # Phân tích và xuất báo cáo benchmark
    ├── run_benchmark.py          # Chạy benchmark
    ├── scoring.py                #
    ├── scenarios.txt             #
    └── scenarios.txt             # Cấu hình kịch bản benchmark
```

## Chạy chương trình (Chưa cập nhật)

Đảm bảo đã cài thư viện từ requirements.txt

```
Máy đã cài docker desktop.

Bước 1: docker compose up -d --build
    Đảm bảo đã chạy hết. Có thể kiểm tra bằng lệnh: docker compose ps.
    Chạy đủ sẽ hiện 4 Image: cvdhdcntt-backends, cvdhdcntt-gateway, haproxy:3.2, nginx:stable

Bước 2:
    - Nếu muốn mở web dashboard:    python scripts/run_web_dashboard.py
    - Nếu muốn chạy benchmark:      python scripts/run_benchmark.py
```

###### Last update: 17/10/2026
