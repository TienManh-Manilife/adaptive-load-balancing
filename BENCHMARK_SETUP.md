# Cloud_AI — Benchmark Basic / Nginx / HAProxy

Bộ mã nguồn này **được chỉnh sửa từ phiên bản thư mục `cloud_ai` trên Google Drive ngày 22/09/2026**. Đây là bản vá để giải nén vào **repository đang có**, không phải một repository độc lập; không tự động sửa tệp trên Drive hoặc chạy chương trình trên máy Windows của bạn.

## Tệp trong bản vá

- `utils/run_benchmark.py`: gửi tải thẳng tới kiến trúc được chọn; giữ 57 cột CSV; reset/đọc metrics từ 3 backend độc lập; hỗ trợ Basic 4 thuật toán, Nginx, HAProxy; AI chỉ được chạy khi cung cấp URL dịch vụ AI thực.
- `utils/load_generator.py`: hỗ trợ `target_url` (tương thích ngược `gateway_url`); tiến trình tải độc lập; tránh warmup bị lẫn vào giai đoạn đo.
- `scripts/run_backends.py`: cho phép đặt `BACKEND_BIND_HOST`; mặc định vẫn là `127.0.0.1`.
- `analysis/analyze.py`, `utils/scenarios.txt`: bản gốc mới nhất từ Drive, không sửa định dạng.
- `tests/integration_smoke.py`: kiểm tra Basic với cổng backend tùy chỉnh.
- `tests/test_multiarch.py` và `tests/proxy_stub.py`: kiểm tra tích hợp Nginx/HAProxy qua HTTP proxy **giả lập để kiểm thử định tuyến**, không dùng làm kết quả hiệu năng hoặc thay thế hai phần mềm thật.

Bản vá **không thay đổi** `gateway/app.py`, `gateway/balancer.py`, `backend_servers/server.py`, hoặc những tệp cấu hình Nginx/HAProxy trên Ubuntu.

## 1. Cài vào repo Windows

Tạo bản sao dự phòng hoặc commit thay đổi local trước. Giải nén `cloud_ai_benchmark_patch.zip` trực tiếp vào `D:\Projects\CVDHDCNTT` và cho phép ghi đè các tệp tương ứng; các tệp khác giữ nguyên. Nếu đang ở một nhánh Git có thay đổi riêng, nên xem `git diff` trước khi ghi đè.

Trong PowerShell, từ thư mục dự án:

```powershell
cd D:\Projects\CVDHDCNTT
python -m pip install httpx fastapi uvicorn psutil
```

## 2. Khởi động hệ thống

**PowerShell 1 — backend A/B/C:**

```powershell
cd D:\Projects\CVDHDCNTT
$env:BACKEND_BIND_HOST = "0.0.0.0"
python scripts/run_backends.py
```

Chỉ mở lắng nghe `0.0.0.0` trên mạng tin cậy, giới hạn firewall các cổng backend 8001–8003 tới VirtualBox; không port-forward chúng ra Internet. Nếu đã có ba backend đang chạy, dừng phiên cũ trước để tránh lỗi cổng bị chiếm dụng.

**PowerShell 2 — Python Gateway cho Basic:**

```powershell
cd D:\Projects\CVDHDCNTT
python scripts/run_gateway.py
```

Giữ máy ảo VirtualBox Ubuntu đang chạy Nginx `:8088` và HAProxy `:8089`, với NAT forwarding hiện đã thiết lập từ Windows `127.0.0.1:18080` và `127.0.0.1:18081`. Không cần Docker.

**Kiểm tra nhanh từ PowerShell Windows:**

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8001/health
Invoke-RestMethod http://127.0.0.1:8002/health
Invoke-RestMethod http://127.0.0.1:8003/health
Invoke-RestMethod http://127.0.0.1:18080/health
Invoke-RestMethod http://127.0.0.1:18081/health
```

Không chạy tải từ dashboard hoặc một benchmark khác đồng thời, vì cùng ba backend sẽ bị nhiễu số liệu. Không sửa algorithm của Basic bằng web khi benchmark đang chạy.

## 3. Chạy benchmark

**Kiểm tra cấu hình mà không phát tải:**

```powershell
python utils/run_benchmark.py -a all --dry-run
```

**Thử nghiệm nhỏ ở cổng thật:**

```powershell
python utils/run_benchmark.py -a nginx -s steady_nginx_light_10 --repeat 1 --duration 5 --warmup 1 --cooldown 0 --output results/nginx_smoke.csv
python utils/run_benchmark.py -a haproxy -s steady_haproxy_light_10 --repeat 1 --duration 5 --warmup 1 --cooldown 0 --output results/haproxy_smoke.csv
python utils/run_benchmark.py -a basic -s steady_basic_light_10 --algorithms round_robin --repeat 1 --duration 5 --warmup 1 --cooldown 0 --output results/basic_smoke.csv
```

**Chạy kịch bản đầy đủ theo kiến trúc:**

```powershell
python utils/run_benchmark.py --architecture basic --output results/basic_20260922.csv
python utils/run_benchmark.py --architecture nginx --output results/nginx_20260922.csv
python utils/run_benchmark.py --architecture haproxy --output results/haproxy_20260922.csv
```

`-a all` sẽ chạy Basic (4 algorithm), Nginx, HAProxy và **bỏ qua AI nếu chưa có `--ai-url`**. Khi AI được triển khai thật, cung cấp `--ai-url http://...` trỏ tới một `/health` và `/work` riêng, không dùng URL Basic làm AI giả.

Mặc định ghi vào `results/results_benchmark.csv`. Nếu tệp mặc định đã tồn tại, runner sẽ không nối dữ liệu mới vào bản cũ vì nguồn đo của các phiên bản có thể khác nhau: hãy truyền `--output` tới một tệp CSV mới. Tệp CSV hiện có với header không tương thích cũng sẽ không bị ghi đè.

Đổi cổng khi cần: `--gateway-url`, `--nginx-url`, `--haproxy-url`, `--backend-a-url`, `--backend-b-url`, `--backend-c-url`.

**Phân tích CSV & Trực quan hóa Biểu đồ (Mới):**

```powershell
# Phân tích file mặc định results/results_benchmark.csv và sinh báo cáo HTML trực quan hóa kèm biểu đồ:
python utils/parse_and_evaluate.py

# Hoặc phân tích tệp CSV cụ thể:
python utils/parse_and_evaluate.py -i results/results_benchmark.csv -o results/evaluation
```

Đầu ra:
- `results/evaluation/benchmark_evaluation_report.html`: Báo cáo Dashboard trực quan hóa tương tác đa tab, chứa biểu đồ Chart.js so sánh P50/P95/P99, thông lượng, phân bổ server A/B/C, độ lệch tải imbalance %, CPU, RAM, SLA.
- `results/evaluation/benchmark_evaluation_report.md`: Báo cáo Markdown chi tiết kèm bảng tổng kết số liệu để đưa vào báo cáo tuần của nhóm.
- `results/evaluation/benchmark_summary.csv`: Tệp CSV tổng hợp rút gọn.
- `results/evaluation/benchmark_evaluation.json`: Dữ liệu phân tích dạng JSON.

Ngoài ra, công cụ phân tích số học ban đầu vẫn khả dụng:

```powershell
python analysis/analyze.py results/basic_20260922.csv results/nginx_20260922.csv results/haproxy_20260922.csv --output-dir results/analysis_20260922
```


## 4. Giải thích dữ liệu và hạn chế

- `actual_rps`: số request **thực sự được gửi** trong cửa sổ / thời gian cửa sổ.
- `throughput_rps`: số HTTP response thành công **hoàn thành** trong cửa sổ / thời gian cửa sổ.
- `total_requests` = `success_requests` + `failed_requests`: số request **hoàn thành** trong cửa sổ; có thể khác số gửi vì các request kéo dài sang cửa sổ tiếp theo. Response hoàn thành muộn sau pha cuối được ghi vào pha `drain`.
- `avg_latency_ms`, `p50/p95/p99_latency_ms`: thời gian phía client (gồm networking, proxy/gateway và xử lý backend), không phải latency nội bộ độc lập của riêng Nginx hoặc HAProxy.
- `gateway_overhead_ms`: để trống vì không thể cô lập chỉ từ số đo end-to-end và số xử lý backend trung bình.
- `server_{a,b,c}_rps`: số HTTP response **thành công và biết server_id** trong cửa sổ; không bao gồm request lỗi không xác định được backend; `server_{a,b,c}_request_count` là counter backend tích lũy kể từ reset, không phải số request của riêng cửa sổ.
- `system_cpu_avg_pct` / `system_ram_avg_pct`: trung bình mức dùng CPU/RAM **của 3 tiến trình Backend** (theo API hiện tại), KHÔNG đo tài nguyên Nginx, HAProxy, Python Gateway, load generator hoặc toàn bộ máy/VM.
- `selected_action`, `controller_policy`, `model_name`, `model_version` chỉ điền khi có nguồn dữ liệu xác thực. Để trống thay vì tạo giả quyết định AI.
- `notes` đánh dấu khi generator không đạt được số request dự kiến hoặc thiếu metrics. Nên loại các cửa sổ không hợp lệ khỏi kết luận.

**Giới hạn so sánh hiện tại:** Basic trên Windows nối trực tiếp tới backend Windows; Nginx/HAProxy nằm trong Ubuntu VirtualBox và đi qua NAT hai chiều. Số đo end-to-end có thể chịu ảnh hưởng của việc bố trí hệ thống và lớp mạng bổ sung. Cấu hình này hữu ích để kiểm tra tích hợp và thử nghiệm sơ bộ, nhưng **không nên quy toàn bộ chênh lệch latency/throughput cho chất lượng thuật toán**. Khi benchmark chính thức, nên đặt tất cả kiến trúc trong môi trường và điều kiện mạng tương đương, cùng các server, workload và cấu hình kết nối.

## 5. Chạy kiểm thử offline trên cùng máy có Python + dependencies

```powershell
python tests/integration_smoke.py
python tests/test_multiarch.py
```

`tests/test_multiarch.py` dùng test-only proxy stub HTTP để chứng minh runner không phụ thuộc Basic Gateway cho Nginx/HAProxy; nó **không** kiểm tra hiệu năng hai proxy thật trên VirtualBox. Để kiểm tra môi trường thật, chạy các lệnh `nginx_smoke.csv` và `haproxy_smoke.csv` ở mục 3.
