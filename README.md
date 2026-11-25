# Adaptive Orchestrator — ALB-MTT

**Chủ đề:** Nghiên cứu kiến trúc tích hợp cân bằng tải tự thích nghi cho dịch vụ Web phân tán

**Repository:** [TienManh-Manilife/adaptive-orchestrator](https://github.com/TienManh-Manilife/adaptive-orchestrator).

## Thành viên

- Nguyễn Tiến Mạnh
- Đào Văn Toàn
- Nguyễn Minh Tú

## 1. Tổng quan

ALB-MTT là kiến trúc điều phối thích nghi cho ba backend cố định. Policy thu thập CPU, RAM, active requests, latency và error rate để cập nhật trọng số động. Router dự đoán chi phí theo workload, dùng tín dụng trọng số có giới hạn, học tốc độ hoàn thành và điều chỉnh concurrency theo phản hồi nghẽn. Khi backend khỏe nhưng đã đạt giới hạn đồng thời, FIFO admission giữ request tại Gateway; thời gian đợi vẫn được tính vào latency đầu cuối. Queue đầy hoặc hết hạn dẫn tới lỗi HTTP, không phải thành công giả.

```mermaid
flowchart TD
    C[Client / load generator] --> G[Gateway FastAPI]
    G --> Q[Health filter + FIFO admission]
    Q --> P[Capacity-aware predictive routing]
    P --> A[Backend A]
    P --> B[Backend B]
    P --> D[Backend C]
    A -. telemetry .-> T[Multi-metric controller]
    B -. telemetry .-> T
    D -. telemetry .-> T
    T -. dynamic weights .-> P
    P -. completion feedback .-> Q
```

Các baseline Python RR, Random, LC, LRT và WRR dùng đối tượng router riêng; NginX và HAProxy là đối chứng proxy độc lập.

## 2. Cấu trúc dự án

```text
adaptive-orchestrator/
├── Dockerfile
├── compose.yaml
├── requirements.txt
├── backend_servers/server.py
├── gateway/
│   ├── app.py
│   ├── balancer.py
│   ├── policy.py
│   ├── alb_mtt/
│   │   ├── balancer.py
│   │   └── policy.py
│   └── static/index.html
├── nginx/nginx.conf
├── haproxy/haproxy.cfg
├── scripts/
│   ├── run_backends.py
│   ├── run_gateway.py
│   └── run_web_dashboard.py
├── utils/
│   ├── load_generator.py
│   ├── run_benchmark.py
│   ├── scenarios.txt
│   └── parse_and_evaluate.py
└── results/
    └── evaluation/
```

## 3. Cài đặt

Yêu cầu: Git, Docker Desktop với Linux containers, Docker Compose v2, Python 3.12 (khuyến nghị tương ứng Dockerfile).

```powershell
# Cần quyền đọc repository private
git clone https://github.com/TienManh-Manilife/adaptive-orchestrator.git
cd adaptive-orchestrator
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## 4. Khởi động và kiểm tra

```powershell
docker compose up --build -d
docker compose ps
(Invoke-RestMethod http://localhost:8000/policy/auto).policy_version
```

Nhãn policy phải là `alb_mtt_predictive_v6`. Nếu khác, kiểm tra branch và source rồi rebuild; không benchmark image cũ.

| Dịch vụ             | Địa chỉ host          | Chức năng                              |
| ------------------- | --------------------- | -------------------------------------- |
| Gateway / dashboard | http://localhost:8000 | Baseline Python và ALB-MTT             |
| Backend A           | http://localhost:8001 | Workload và metrics                    |
| Backend B           | http://localhost:8002 | Workload và metrics                    |
| Backend C           | http://localhost:8003 | Workload và metrics                    |
| NginX               | http://localhost:8080 | RR reverse proxy                       |
| HAProxy             | http://localhost:8081 | RR reverse proxy + active health check |

```powershell
8000,8001,8002,8003,8080,8081 | ForEach-Object {
    Invoke-RestMethod "http://localhost:$_/health"
}
```

Ba backend mặc định mỗi container 1 vCPU, 512 MiB RAM. Giữ cùng hạn mức trong mọi phương pháp. Mở dashboard ở `http://localhost:8000/`; **không bật generator của dashboard trong lúc chạy benchmark**. Khi dùng Docker không chạy thêm `scripts/run_gateway.py` trên host, vì trùng cổng.

Chế độ local để phát triển (hai terminal riêng, không chạy Docker cùng lúc):

```powershell
# Terminal 1
python scripts/run_backends.py
# Terminal 2
python scripts/run_gateway.py
```

Chế độ local không cung cấp đủ đối chứng NginX/HAProxy và số tài nguyên không tương đương cgroup Docker.

## 5. Benchmark

48 kịch bản = 8 phương pháp × 6 kịch bản. Mỗi kịch bản lặp 3 lần, seed mặc định 42, warmup 5s, cooldown 3s, payload 100, max pending 250. SLA: latency 300 ms, error limit 1% ở cấp cửa sổ.

| Workload | RPS               | Công việc | Thời lượng đo           |
| -------- | ----------------- | --------- | ----------------------- |
| Low      | 10                | light     | 30 s                    |
| Medium   | 30                | medium    | 30 s                    |
| High     | 60                | heavy     | 30 s                    |
| Burst    | 10 → 100 → 10     | medium    | 10 + 10 + 10 s          |
| Ramp-up  | 10 → 100, bước 10 | medium    | 10 × 5 s                |
| Failure  | 30                | light     | 30 s; backend A lỗi 8 s |

Failure được kích hoạt ở giây 10 tính từ đầu toàn lịch (bao gồm warmup). Tất cả cấu hình trong `utils/scenarios.txt`.

```powershell
# Xác minh kế hoạch và smoke test riêng (không trộn vào dữ liệu chính)
python -m utils.run_benchmark --dry-run
python -m utils.run_benchmark --scenario alb_mtt_high --repeat 1 --output results/smoke_v6.csv

# Tái lập toàn bộ ma trận, không ghi đè CSV đã công bố
python -m utils.run_benchmark --output results/benchmark_reproduction.csv

# Sinh ảnh từ kết quả mới, giữ riêng với kết quả đã công bố
python -m utils.parse_and_evaluate results/benchmark_reproduction.csv -o results/evaluation_reproduction --batch first --strict-csv --dpi 300
```

Thời gian danh nghĩa cho 144 lượt: 99 phút 12 giây; thực tế phụ thuộc reset, drain, hệ thống và Docker. Không đổi duration nếu cần cùng ma trận. Nếu file output đã tồn tại, chọn tên mới. `--resume` chỉ dành cho đúng kế hoạch và phiên bản trước đó, không dùng để chuyển kết quả v5 thành v6.

### Chỉ chạy ALB-MTT

```powershell
python -m utils.run_benchmark --scenario alb_mtt_low,alb_mtt_medium,alb_mtt_high,alb_mtt_burst,alb_mtt_ramp_up,alb_mtt_failure --repeat 3 --output results/alb_mtt_v6_reproduction.csv
```

Nếu cần so sánh chính thức, ưu tiên chạy lại cả tám phương pháp trong cùng điều kiện. Các batch khác ngày không tự động có tính tương đương môi trường.

## 6. Tái sinh đúng ảnh từ CSV đã có

Không cần khởi động Docker để thực hiện phân tích dữ liệu.

```powershell
python -m utils.parse_and_evaluate results/results_benchmark.csv -o results/evaluation --batch first --strict-csv --dpi 300
```

### Các ảnh đánh giá

| File                                                                | Nội dung                                                                       |
| ------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| [01_Service.png](results/evaluation/01_Service.png)                 | TP, latency, P95, P99, ER, SPR                                                 |
| [02_Load.png](results/evaluation/02_Load.png)                       | RSpB A–B–C, RSpB deviation, LI CV, ARpB                                        |
| [04_Resources.png](results/evaluation/04_Resources.png)             | CPU, RAM và RAM peak trung bình/backend                                        |
| [05_Experiment.png](results/evaluation/05_Experiment.png)           | Sent, Success, Failed, Completed, Unresolved, Skipped, SLA Evaluated, SLA Pass |
| [06_Metric_Ranks.png](results/evaluation/06_Metric_Ranks.png)       | 14 metric ranks                                                                |
| [07_High_Comparison.png](results/evaluation/07_High_Comparison.png) | Đối chứng High, từng lần lặp                                                   |
| [08_Group_Ranks.png](results/evaluation/08_Group_Ranks.png)         | Hạng 4 nhóm và tổng thể                                                        |

### Kết quả chính

| Phương pháp    |   Dịch vụ | Phân phối | Tài nguyên | Thực nghiệm |   Hạng TB |
| -------------- | --------: | --------: | ---------: | ----------: | --------: |
| **ALB-MTT v6** | **3.931** | **4.333** |  **2.833** |   **3.972** | **3.767** |
| NginX          |     3.500 |     3.639 |      4.750 |       4.500 |     4.097 |
| HAProxy        |     2.917 |     3.250 |      6.167 |       4.056 |     4.097 |
| LC             |     3.917 |     4.167 |      4.250 |       4.222 |     4.139 |
| WRR            |     4.528 |     3.389 |      5.583 |       4.333 |     4.458 |
| RR             |     6.167 |     3.639 |      4.750 |       5.333 |     4.972 |
| R              |     5.417 |     6.528 |      4.000 |       4.667 |     5.153 |
| LRT            |     5.625 |     7.056 |      3.667 |       4.917 |     5.316 |

Hạng càng nhỏ càng tốt. Mỗi nhóm có trọng số 25%; trong nhóm lấy trung bình hạng các metric, mỗi workload có trọng số bằng nhau. Hạng được tính trước khi làm tròn, đồng hạng dùng hạng trung bình. Đây là xếp hạng mô tả.

## 7. Tài liệu tham khảo

- Little, J. D. C. (1961). A Proof for the Queuing Formula: L = λW. [DOI](https://doi.org/10.1287/opre.9.3.383).
- Dean, J., Barroso, L. A. (2013). [The Tail at Scale](https://research.google/pubs/the-tail-at-scale/).
- [NginX HTTP load balancing](https://nginx.org/en/docs/http/load_balancing.html).
- [HAProxy backends](https://www.haproxy.com/documentation/haproxy-configuration-tutorials/proxying-essentials/configuration-basics/backends/).
- [Docker Compose file reference](https://docs.docker.com/reference/compose-file/), [FastAPI](https://fastapi.tiangolo.com/), [HTTPX timeouts](https://www.python-httpx.org/advanced/timeouts/).

---

Bản cập nhật: 25/11/2026.
