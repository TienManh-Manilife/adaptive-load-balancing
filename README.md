# NGHIÊN CỨU VÀ XÂY DỰNG HỆ THỐNG ĐIỀU PHỐI TÀI NGUYÊN CLOUD TỰ THÍCH NGHI DỰA TRÊN AI CHO DỊCH VỤ WEB PHÂN TÁN

### Thành viên

### Tổng quan

### Chạy chương trình

- git pull
- Tạo và Kích hoạt môi trường ảo
- pip install -r requirements.txt (nên dùng python 3.14)
- python Scripts/run_local.py

Chú ý: Bản này mới là 1 server, giao diện web mới hiện thông tin của 1 server.

# Bổ sung thêm

This branch/package intentionally implements only the responsibilities of the Gateway/Web/Load Generator member.

## Implemented

- One FastAPI Gateway on port 8000.
- Load generator presets: Low, Medium, High, Burst.
- Custom RPS, duration and payload size.
- Global request metrics: RPS, throughput, average latency, P50, P95, P99, error rate.
- Dashboard showing global metrics and separate cards for Server A/B/C.
- Start / Stop / Reset experiment.
- Backend health polling and optional `/metrics` polling.

## Integration contract with Server/Performance member

Each backend should provide:

- `GET /health`
- `POST /work`
- `GET /metrics`

Recommended `/metrics` fields:

- `cpu_percent`
- `ram_percent` or `memory_percent`
- `active_requests`

Gateway-side RPS/throughput/latency/error metrics are calculated from requests observed by the Gateway.

Default local backend addresses:

- A: `http://127.0.0.1:8001`
- B: `http://127.0.0.1:8002`
- C: `http://127.0.0.1:8003`

Override with `BACKEND_A_URL`, `BACKEND_B_URL`, `BACKEND_C_URL`.

## Integration contract with Routing member

Routing algorithms are intentionally NOT implemented here.
The only integration point is `select_backend()` in `gateway/app.py`.
It currently returns Server A by default. The routing member can replace that function or call their routing module from it.
