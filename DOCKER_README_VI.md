# Chạy benchmark bằng Docker Compose

## 1. Yêu cầu
- Docker Desktop đã cài và đang chạy.
- Mở PowerShell tại thư mục gốc dự án (nơi có `docker-compose.yml`).
- Docker Compose phải nhận được lệnh `docker compose version`.

## 2. Khởi chạy backend rồi gateway
```powershell
docker compose up --build -d backends gateway
```

Compose tự chờ 3 backend healthy trước khi khởi động gateway.

Kiểm tra:
```powershell
docker compose ps
Invoke-RestMethod http://localhost:8000/algorithm
Invoke-RestMethod http://localhost:8000/docs
```

## 3. Chạy benchmark smoke test
```powershell
docker compose --profile benchmark run --rm benchmark
```

Mặc định chỉ chạy `rr_low` và `alb_mtt_low` (mỗi scenario 1 lần, thời lượng ngắn) để kiểm tra luồng end-to-end. CSV được ghi vào `.esultsesults_benchmark.csv`.

## 4. Chạy toàn bộ ma trận benchmark cho các thuật toán Basic Gateway
Lệnh dưới đây chạy các baseline basic (RR, Random, Least Connections, Least Response Time, WRR, ALB-MTT) với 5 workload theo `utils/scenarios.txt`, mỗi scenario 1 lần, thời lượng pha 10 giây:
```powershell
docker compose --profile benchmark run --rm benchmark python utils/run_benchmark.py --architecture basic --gateway-url http://gateway:8000 --backend-a-url http://backends:8001 --backend-b-url http://backends:8002 --backend-c-url http://backends:8003 --duration 10 --warmup 2 --cooldown 1 --repeat 1 --output /results/results_benchmark.csv
```

Muốn chạy cấu hình đầy đủ theo `scenarios.txt` (bao gồm số lần lặp mặc định), bỏ các tham số `--duration`, `--warmup`, `--cooldown`, `--repeat` ở lệnh trên. Thời gian chạy sẽ dài hơn đáng kể.

Lưu ý: `--architecture basic` không chạy Nginx/HAProxy. Để benchmark toàn bộ ma trận có Nginx/HAProxy, cần bổ sung service và cấu hình tương ứng trong Docker Compose trước.

## 5. Dừng dịch vụ
```powershell
docker compose down
```

## Ghi chú kỹ thuật
- Trong Docker, `127.0.0.1` trỏ về chính container đó, không phải container khác. Vì vậy backend URLs dùng DNS service names `backends`, còn benchmark gọi `gateway`.
- `BACKEND_BIND_HOST=0.0.0.0` là bắt buộc khi chạy script `scripts/run_backends.py` trong container; mặc định script chỉ bind `127.0.0.1`.
- Không cần cài Python/venv trên Windows để chạy các thành phần trong container.
