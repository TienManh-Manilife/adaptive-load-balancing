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
