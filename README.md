<div align="center">

# ALB-MTT · Adaptive Load Balancing - Mạnh Toàn Tú

**Adaptive Load Balancing for Distributed Web Services**

_Kiến trúc cân bằng tải thích nghi kết hợp quan sát đa chỉ số, định tuyến dự đoán và điều tiết đồng thời._

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-HTTP%20Gateway-009688?logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![ALB-MTT](https://img.shields.io/badge/ALB--MTT-Predictive%20v6-8B5CF6)
![Benchmark](https://img.shields.io/badge/Benchmark-144%20runs-C95D76)

[Kiến trúc](#kien-truc) · [Kết quả](#ket-qua) · [Cài đặt](#cai-dat) · [Benchmark](#benchmark) · [Dashboard](#dashboard) · [Tài liệu](#tai-lieu)

</div>

---

## Nhóm thực hiện

| Thành viên       | Phân công chính                                                             |
| :--------------- | :-------------------------------------------------------------------------- |
| Nguyễn Tiến Mạnh | Gateway, Web Dashboard, công nghệ proxy, metrics, benchmark và ALB-MTT      |
| Đào Văn Toàn     | Router đối chứng, chuyển đổi thuật toán, kịch bản, benchmark và ALB-MTT     |
| Nguyễn Minh Tú   | Backend, bộ tạo tải, metrics cơ sở, benchmark, phân tích kết quả và ALB-MTT |

## 1. Tổng quan

Trong hệ thống Web phân tán, chia đều số lượng yêu cầu không đồng nghĩa với chia đều khối lượng công việc. Các yêu cầu có chi phí xử lý khác nhau, trạng thái tài nguyên biến đổi liên tục và máy chủ có thể gặp sự cố trong quá trình phục vụ. Một chính sách chỉ dựa trên vòng quay, số kết nối hoặc độ trễ quá khứ có thể không phản ánh đầy đủ trạng thái này.

**ALB-MTT (Adaptive Load Balancing – Mạnh Toàn Tú)** là kiến trúc cân bằng tải tầng ứng dụng (Layer 7), được xây dựng nhằm phối hợp ba cơ chế trong cùng một vòng điều khiển phản hồi:

| Cơ chế                       | Điểm khác biệt                                                                      | Mục tiêu                                          |
| :--------------------------- | :---------------------------------------------------------------------------------- | :------------------------------------------------ |
| **Multi-metric observation** | Tổng hợp CPU, RAM, yêu cầu đồng thời, latency và error rate; cập nhật trọng số động | Nhận biết trạng thái tải thay đổi                 |
| **Predictive routing**       | Ước lượng chi phí theo lớp tác vụ, khối lượng tồn đọng và tín dụng trọng số         | Chọn backend phù hợp thay vì chỉ chia đều request |
| **Adaptive concurrency**     | Học năng suất, điều chỉnh giới hạn đồng thời và điều tiết tiếp nhận FIFO            | Hạn chế nghẽn cục bộ và kiểm soát quá tải         |
| **Failure-aware recovery**   | Phân biệt nghẽn với lỗi backend, tạm cô lập, thăm dò và tái gia nhập                | Duy trì dịch vụ khi backend gặp sự cố             |

> [!NOTE]
> ALB-MTT sử dụng các cơ chế điều khiển thích nghi dựa trên heuristic và phản hồi trực tuyến, không phải mô hình học sâu. Đóng góp của đề tài nằm ở cách tích hợp và kiểm chứng các cơ chế trong một kiến trúc thống nhất, không phải tuyên bố từng kỹ thuật thành phần là mới hoặc tối ưu toàn cục.

<a id="kien-truc"></a>

## 2. Kiến trúc

```mermaid
flowchart LR
    C["Web Client / Load Generator"] -->|HTTP / JSON| G
    subgraph GW["FastAPI Gateway — ALB-MTT"]
        direction TB
        G["Tiếp nhận yêu cầu"] --> H["Health filter + FIFO admission"]
        H --> P["Predictive routing + weighted credit"]
        T["Multi-metric controller"] -.->|Trọng số động| P
        K["Adaptive concurrency"] -.->|Giới hạn đồng thời| H
        F["Completion / error feedback"] -.-> T
        F -.-> K
        F -.-> P
    end
    P --> A["Backend A"]
    P --> B["Backend B"]
    P --> D["Backend C"]
    A -.->|Telemetry / response| F
    B -.-> F
    D -.-> F
    classDef gateway fill:#f1e9ff,stroke:#8b5cf6,color:#30243e
    classDef backend fill:#fce7ed,stroke:#c95d76,color:#30243e
    classDef client fill:#fff1cf,stroke:#c49a4a,color:#30243e
    class G,H,P,T,K,F gateway
    class A,B,D backend
    class C client
```

Hệ thống gồm một Web Gateway và ba backend FastAPI đồng nhất. Gateway tiếp nhận HTTP, xác định lớp tác vụ, điều phối yêu cầu và ghi nhận phản hồi. Nginx và HAProxy được triển khai như hai bộ cân bằng tải đối chứng độc lập, kết nối trực tiếp tới cùng cụm backend trong benchmark.

### 2.1. Quan sát đa chỉ số và trọng số động

| Tín hiệu              | Trọng số |
| :-------------------- | -------: |
| Độ trễ                |      40% |
| Số yêu cầu đang xử lý |      20% |
| Tỷ lệ lỗi             |      20% |
| CPU                   |      10% |
| RAM                   |      10% |

Các tín hiệu được chuẩn hóa về cùng thang đo. Điểm tải của backend `i` được tính trên các thành phần có dữ liệu hợp lệ:

$$
S_i=\frac{\sum_{k\in K}\beta_k\tilde{x}_{ik}}{\sum_{k\in K}\beta_k},\qquad
q_i=\frac{1}{1+2S_i},\qquad
w_i^*=10\frac{q_i}{\max_j q_j}
$$

- Quan sát trạng thái với khoảng nghỉ danh nghĩa 1 giây; sử dụng độ trễ và lỗi trong cửa sổ phản hồi gần đây.
- Xử lý dữ liệu thiếu bằng thông tin từ các backend có mẫu hợp lệ, thay vì xem thiếu dữ liệu là không tải.
- Làm mượt trọng số bất đối xứng: giảm nhanh khi tải tăng, tăng thận trọng khi tải giảm; kết hợp deadband để hạn chế dao động.
- Trọng số của máy đủ điều kiện nằm trong khoảng 1–10; máy không khả dụng bị loại khỏi định tuyến thông thường.

### 2.2. Dự đoán chi phí theo lớp tác vụ

ALB-MTT duy trì ước lượng thời gian xử lý nền riêng cho từng cặp backend và lớp tác vụ. Chi phí cơ sở kết hợp thời gian xử lý của yêu cầu mới với công việc đang tồn đọng:

$$
B_i=\sum_j N_{ij}F_{ij}+D_iF_{ik},\qquad Q_{ik}=F_{ik}+0.65B_i
$$

Trong đó `F` là thời gian nền ước lượng, `N` là số yêu cầu đang xử lý theo lớp, còn `D` biểu thị số yêu cầu chưa phân loại. Chi phí tiếp tục được hiệu chỉnh bằng năng suất đã học, thời gian quan sát và trạng thái nghẽn. Bộ điều phối lựa chọn theo tín dụng trọng số trong tập ứng viên có chi phí gần tốt nhất, thay vì chỉ chọn backend có chi phí nhỏ nhất tuyệt đối.

### 2.3. Điều tiết đồng thời và Backpressure

Lấy cảm hứng từ định luật Little, giới hạn mục tiêu theo backend và lớp tác vụ được ước lượng như sau:

$$
K_{ik}^{*}=\mathrm{clip}\left(\left\lceil1.5\hat{\mu}_{ik}F_{ik}\right\rceil,2,64\right)
$$

| Tham số v6                              | Giá trị       |
| :-------------------------------------- | :------------ |
| Giới hạn ban đầu Light / Medium / Heavy | 16 / 16 / 8   |
| Miền giới hạn thích nghi                | 2–64          |
| Sức chứa FIFO                           | 1.024 yêu cầu |
| Thời hạn chờ tối đa                     | 15 giây       |

Khi tất cả máy khả dụng đều đạt giới hạn tiếp nhận, yêu cầu có thể chờ tại Gateway. Hàng đợi đầy, hết hạn hoặc không còn máy khả dụng có thể dẫn đến HTTP 503. Thời gian chờ vẫn thuộc latency đầu cuối; lỗi không được chuyển thành kết quả thành công giả.

### 2.4. Chịu lỗi và phục hồi

```mermaid
flowchart LR
    A["Backend khả dụng"] -->|Lỗi backend| B["Tạm ngừng định tuyến"]
    B -->|Hết backoff| C["Thăm dò phục hồi"]
    C -->|Thành công| D["Tái gia nhập thận trọng"]
    C -->|Thất bại| B
    D --> A
    A -->|Nghẽn tài nguyên| E["Giảm concurrency"]
    E --> A
```

Nghẽn được xử lý bằng giảm mức đồng thời và phạt chi phí; lỗi backend dẫn tới tạm ngừng định tuyến và thăm dò phục hồi. Lỗi phía ứng dụng không mặc nhiên làm backend bị loại. Cơ chế tái gia nhập tránh đưa ngay toàn bộ tải trở lại máy vừa phục hồi.

## 3. Phương pháp đối chứng

| Phương pháp | Chính sách                                                     | Cấp độ đối chứng      |
| :---------- | :------------------------------------------------------------- | :-------------------- |
| RR          | Round Robin                                                    | Router Python         |
| R           | Random                                                         | Router Python         |
| LC          | Least Connections                                              | Router Python         |
| LRT         | Least Response Time                                            | Router Python         |
| WRR         | Weighted Round Robin                                           | Router Python         |
| Nginx       | RR reverse proxy và cơ chế chuyển tiếp lại theo cấu hình       | Hệ thống proxy        |
| HAProxy     | RR reverse proxy và active health check                        | Hệ thống proxy        |
| **ALB-MTT** | **Quan sát đa chỉ số + dự đoán chi phí + điều tiết đồng thời** | **Kiến trúc đề xuất** |

Nginx và HAProxy là hai công nghệ đối chứng cấp hệ thống, không phải tên hai thuật toán riêng. Hybrid RR–LC có trong bản Dashboard mở rộng nhưng không thuộc ma trận benchmark tám phương pháp.

<a id="ket-qua"></a>

## 4. Kết quả thực nghiệm nổi bật

<div align="center">

|          Quy mô đánh giá           |  Xếp hạng tổng hợp   |   High: tỷ lệ lỗi    |         Failure: tỷ lệ lỗi          |
| :--------------------------------: | :------------------: | :------------------: | :---------------------------------: |
|            **144 lượt**            |   **1/8 · 3,729**    |      **0,000%**      |             **0,037%**              |
| 8 phương pháp × 6 kịch bản × 3 lần | 4 nhóm đồng trọng số | Trên yêu cầu đã phát | Kịch bản backend A gián đoạn 8 giây |

</div>

Các giá trị bên dưới được trích từ **báo cáo cuối kỳ G17, Bảng 5.1–5.14 và Hình 5.6** (bản PDF 43 trang). Đây là số liệu công bố trong báo cáo, không phải kết quả benchmark mới chạy khi viết README.

### 4.1. Duy trì thông lượng ở tải thường và tải biến thiên

| Kịch bản | Tải mục tiêu trung bình (req/s) | Goodput ALB-MTT (req/s) | SLA pass rate |
| :------- | ------------------------------: | ----------------------: | ------------: |
| Low      |                              10 |                   10,00 |          100% |
| Medium   |                              30 |                   30,00 |          100% |
| Burst    |                              40 |                   40,00 |          100% |
| Ramp-up  |                              55 |                   55,00 |          100% |

ALB-MTT đạt thông lượng tương đương nhóm dẫn đầu ở cả bốn kịch bản. Kết quả cho thấy cơ chế thích nghi không làm suy giảm rõ rệt năng lực phục vụ trong các điều kiện tải được khảo sát; Nginx và HAProxy vẫn có ưu thế về độ trễ ở nhiều trường hợp.

### 4.2. High — kiểm soát lỗi và phân phối tải dưới áp lực cao

| Độ đo                        |          ALB-MTT | Đối chứng tốt nhất trên độ đo | Nhận xét                           |
| :--------------------------- | ---------------: | :---------------------------- | :--------------------------------- |
| Thông lượng thành công ↑     |      46,43 req/s | Nginx: 50,59                  | Chưa dẫn đầu                       |
| Độ trễ trung bình ↓          |      4.711,79 ms | LC: 3.961,91                  | Cần cải thiện                      |
| P95 trung bình theo cửa sổ ↓ |      5.536,07 ms | LC: 5.202,05                  | Hạng 2                             |
| P99 trung bình theo cửa sổ ↓ |      5.652,26 ms | LC: 5.409,29                  | Hạng 2                             |
| Tỷ lệ lỗi ↓                  |       **0,000%** | WRR: 0,105%                   | Thấp nhất trong 8 phương pháp      |
| SLA pass rate ↑              |           0,383% | WRR: 1,434%                   | Tất cả phương pháp đều có SPR thấp |
| Độ lệch tỷ trọng yêu cầu ↓   | **0,369 điểm %** | Nginx: 0,477                  | Thấp nhất                          |
| Hệ số biến thiên LI ↓        |            0,145 | HAProxy: 0,119                | Hạng 3                             |
| CPU trung bình/backend ↓     |           71,56% | LRT: 52,04%                   | Thấp hơn phần lớn đối chứng        |
| RAM trung bình/backend ↓     |    **39,67 MiB** | LC: 46,65 MiB                 | Thấp nhất                          |

**Điểm mạnh:** không ghi nhận lỗi trên các yêu cầu đã phát, phân phối tổng số yêu cầu đồng đều và sử dụng ít RAM backend hơn các đối chứng. RAM trung bình của ALB-MTT thấp nhất trong cả sáu kịch bản được báo cáo.

> [!IMPORTANT]
> High có 1.800 thời điểm phát dự kiến mỗi lượt, nhưng ALB-MTT chỉ phát trung bình 1.393 yêu cầu và bỏ lịch 407 thời điểm (22,61%). Tỷ lệ lỗi 0% không đồng nghĩa toàn bộ tải dự kiến được phục vụ, cũng không đồng nghĩa đáp ứng SLA. Đây là sự đánh đổi cần được giải quyết ở phiên bản tiếp theo.

### 4.3. Failure — duy trì dịch vụ khi backend gặp sự cố

| Phương pháp | Goodput (req/s) ↑ | Tỷ lệ lỗi (%) ↓ | SLA pass rate (%) ↑ |
| :---------- | ----------------: | --------------: | ------------------: |
| RR          |             29,80 |           0,667 |              99,333 |
| R           |             29,70 |           0,890 |              99,110 |
| LC          |             29,87 |           0,444 |              99,556 |
| LRT         |         **29,98** |           0,074 |          **99,926** |
| WRR         |             29,79 |           0,704 |              99,296 |
| Nginx       |             27,32 |           8,926 |              91,074 |
| HAProxy     |             28,40 |           5,333 |              94,667 |
| **ALB-MTT** |         **29,98** |       **0,037** |          **99,926** |

ALB-MTT duy trì đủ 900 yêu cầu đã phát mỗi lượt và không bỏ lịch trong Failure. Kết quả ủng hộ khả năng duy trì dịch vụ khi một backend gián đoạn; chưa đủ để khẳng định tốc độ phát hiện lỗi hoặc phục hồi nhanh nhất.

### 4.4. Xếp hạng tổng hợp

|  Hạng | Phương pháp |   Dịch vụ |  Cân bằng | Tài nguyên |   Tin cậy |      Tổng |
| ----: | :---------- | --------: | --------: | ---------: | --------: | --------: |
| **1** | **ALB-MTT** |     3,833 |     4,306 |  **2,833** | **3,944** | **3,729** |
|     2 | Nginx       |     3,500 |     3,556 |      4,792 |     4,500 |     4,087 |
|     3 | HAProxy     | **2,972** | **3,333** |      6,167 |     4,056 |     4,132 |
|     4 | LC          |     3,958 |     4,111 |      4,250 |     4,222 |     4,135 |
|     5 | WRR         |     4,514 |     3,472 |      5,583 |     4,333 |     4,476 |
|     6 | RR          |     6,167 |     3,639 |      4,708 |     5,333 |     4,962 |
|     7 | R           |     5,417 |     6,500 |      4,000 |     4,667 |     5,146 |
|     8 | LRT         |     5,639 |     7,083 |      3,667 |     4,944 |     5,333 |

Điểm nhỏ hơn tương ứng thứ hạng tốt hơn. Mỗi nhóm có trọng số 25%; đồng hạng nhận trung bình vị trí. Bảng trên dùng số liệu ở độ chính xác công bố trong báo cáo. ALB-MTT dẫn đầu tổng hợp, trong khi HAProxy dẫn đầu nhóm dịch vụ và cân bằng tải.

**Lưu ý phiên bản:** README v6 trước đây ghi điểm 3,767 tính từ dữ liệu chưa làm tròn. Báo cáo cuối kỳ công bố 3,729 và có một số giá trị khác với CSV v6 cũ, gồm latency và ARpB của High. Không nên đồng nhất hai bảng hoặc quy toàn bộ khác biệt cho làm tròn khi chưa kiểm toán CSV cuối cùng. Phép xếp hạng là mô tả, phụ thuộc lựa chọn độ đo và trọng số, không phải kiểm định ý nghĩa thống kê.

<a id="dashboard"></a>

## 5. Web Dashboard

<div align="center">
<img src="results/assets/dashboard.jpg" alt="Giao diện Web Dashboard của hệ thống ALB-MTT trong báo cáo cuối kỳ" width="100%" />
<br/>
<sub>Minh chứng nguyên mẫu Web — ảnh chụp từ Hình 7.1 của báo cáo cuối kỳ.</sub>
</div>

Truy cập **[http://localhost:8000](http://localhost:8000)** khi Gateway đang hoạt động. Dashboard hỗ trợ cấu hình tải, lớp tác vụ, thời lượng, khởi động/dừng/đặt lại thực nghiệm và giám sát trạng thái backend.

**Bản cập nhật Routing Dashboard (27/11/2026):** sau khi áp dụng patch tương ứng, menu hỗ trợ chín chế độ (RR, R, LC, LRT, WRR, Hybrid RR–LC, ALB-MTT, Nginx, HAProxy), thay đổi trọng số WRR và chuyển đổi chính sách không cần khởi động lại Gateway. Nginx/HAProxy yêu cầu proxy thật đang hoạt động. Bản cập nhật không thay đổi thuật toán v6 hoặc benchmark; nhánh HAProxy chưa được kiểm thử với proxy thật trong lần kiểm thử patch.

### Các API chính

| Method     | Endpoint            | Chức năng                              |
| :--------- | :------------------ | :------------------------------------- |
| GET        | `/`                 | Dashboard                              |
| POST       | `/work`             | Tiếp nhận và xử lý tác vụ HTTP         |
| GET        | `/health`           | Kiểm tra khả dụng                      |
| GET        | `/metrics`          | Telemetry tại backend                  |
| GET        | `/metrics-json`     | Metrics tổng hợp tại Gateway           |
| GET / POST | `/policy/auto`      | Đọc hoặc bật/tắt chính sách thích nghi |
| POST       | `/algorithm/{name}` | Chọn thuật toán                        |
| POST       | `/experiment/start` | Khởi động tải thử nghiệm               |
| POST       | `/experiment/stop`  | Dừng tải                               |
| POST       | `/experiment/reset` | Đặt lại trạng thái thực nghiệm         |

Ví dụ bật ALB-MTT và gửi một yêu cầu HTTP bằng Windows PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri 'http://localhost:8000/policy/auto' `
  -ContentType 'application/json' -Body '{"enabled":true}'

Invoke-RestMethod -Method Post -Uri 'http://localhost:8000/work' `
  -ContentType 'application/json' -Body '{"workload":"medium","payload_size":100}'
```

Phản hồi cho phép quan sát định danh backend, thông tin tác vụ và thời gian xử lý. Swagger UI: [http://localhost:8000/docs](http://localhost:8000/docs).

## 6. Công nghệ và cấu trúc dự án

| Thành phần            | Công nghệ                                     |
| :-------------------- | :-------------------------------------------- |
| Web Gateway / Backend | Python, FastAPI, Uvicorn                      |
| HTTP client           | HTTPX bất đồng bộ                             |
| Web UI                | HTML, CSS, JavaScript                         |
| Hạ tầng               | Docker Compose, giới hạn tài nguyên container |
| Proxy đối chứng       | Nginx, HAProxy                                |
| Thực nghiệm           | Bộ tạo tải open-loop, CSV, Python             |
| Báo cáo               | LaTeX                                         |

```text
adaptive-load-balancing/
├── Dockerfile
├── compose.yaml
├── requirements.txt
├── backend_servers/
│   └── server.py                   # HTTP service, telemetry, failure injection
├── gateway/
│   ├── app.py                      # Gateway và API
│   ├── balancer.py                 # Các router đối chứng
│   ├── policy.py                   # Policy cơ sở
│   ├── alb_mtt/
│   │   ├── balancer.py             # Predictive routing, FIFO, concurrency
│   │   └── policy.py               # Multi-metric controller v6
│   └── static/index.html           # Web Dashboard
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
├── results/
│   ├── results_benchmark.csv
│   └── evaluation/
├── reports/baocaocuoiky/
```

Cây trên lược bỏ các file phụ và cache. Các công cụ `check_metrics.py` và `export_primary_metrics.py` là tiện ích bổ sung nếu đã tích hợp vào `utils/`.

<a id="cai-dat"></a>

## 7. Cài đặt và khởi chạy

### 7.1. Yêu cầu

- Git và quyền đọc repository nếu repository còn ở chế độ private.
- Docker Desktop với Linux containers, Docker Compose v2.
- Python 3.12 (khuyến nghị, đồng nhất với môi trường Docker).

```powershell
git clone https://github.com/TienManh-Manilife/adaptive-load-balancing.git
cd adaptive-load-balancing
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Nếu PowerShell chặn script kích hoạt, có thể gọi trực tiếp `.\venv\Scripts\python.exe` thay cho `python`. Không cần thay đổi chính sách bảo mật toàn hệ thống.

### 7.2. Chạy toàn bộ bằng Docker Compose (khuyến nghị)

```powershell
docker compose up --build -d
docker compose ps
```

| Dịch vụ             | Host                  | Vai trò                       |
| :------------------ | :-------------------- | :---------------------------- |
| Gateway / Dashboard | http://localhost:8000 | API, ALB-MTT và router Python |
| Backend A           | http://localhost:8001 | Xử lý tác vụ                  |
| Backend B           | http://localhost:8002 | Xử lý tác vụ                  |
| Backend C           | http://localhost:8003 | Xử lý tác vụ                  |
| Nginx               | http://localhost:8080 | Reverse proxy đối chứng       |
| HAProxy             | http://localhost:8081 | Reverse proxy đối chứng       |

Kiểm tra sức khỏe và phiên bản chính sách:

```powershell
8000,8001,8002,8003,8080,8081 | ForEach-Object {
    Invoke-RestMethod "http://localhost:$_/health"
}
(Invoke-RestMethod http://localhost:8000/policy/auto).policy_version
```

Nhãn mong đợi: `alb_mtt_predictive_v6`. Nếu khác, kiểm tra branch/source và rebuild Gateway trước khi benchmark:

```powershell
docker compose up -d --build --force-recreate gateway
```

Mỗi backend mặc định 1 vCPU và 512 MiB RAM. Không thay đổi hạn mức giữa các phương pháp. Không chạy thêm Gateway local khi container đã chiếm cổng 8000.

### 7.3. Chạy local để phát triển (không dùng đồng thời với Docker)

```powershell
# Terminal 1 — ba backend
python scripts/run_backends.py

# Terminal 2 — Gateway
python scripts/run_gateway.py
```

Nếu đã tích hợp bản launcher Dashboard cập nhật, có thể thay lệnh ở Terminal 2 bằng:

```powershell
python scripts/run_web_dashboard.py
```

Launcher chỉ chạy Gateway, không tạo backend hay proxy. Chế độ local không mặc nhiên có Nginx/HAProxy và không tương đương môi trường cgroup Docker; không dùng để thay thế benchmark chính thức.

<a id="benchmark"></a>

## 8. Benchmark và tái lập thực nghiệm

### 8.1. Thiết kế thực nghiệm

**8 phương pháp × 6 kịch bản × 3 lần lặp = 144 lượt chạy.**

| Kịch bản | Tốc độ mục tiêu (RPS) | Lớp tác vụ | Thời gian đo                  |
| :------- | :-------------------- | :--------- | :---------------------------- |
| Low      | 10                    | Light      | 30 s                          |
| Medium   | 30                    | Medium     | 30 s                          |
| High     | 60                    | Heavy      | 30 s                          |
| Burst    | 10 → 100 → 10         | Medium     | 3 × 10 s                      |
| Ramp-up  | 10 → 100, bước 10     | Medium     | 10 × 5 s                      |
| Failure  | 30                    | Light      | 30 s; backend A gián đoạn 8 s |

Light mô phỏng chờ 20 ms; Medium chờ 100 ms và công việc CPU; Heavy chờ 200 ms và công việc CPU nặng hơn. Các tham số mặc định gồm seed 42, warmup 5 s, cooldown 3 s, payload 100, max pending 250. Failure bắt đầu ở giây 10 tính từ đầu toàn lịch, bao gồm warmup. Cấu hình chi tiết nằm tại `utils/scenarios.txt`.

### 8.2. Chạy kiểm tra và toàn bộ ma trận

```powershell
# Xem kế hoạch
python -m utils.run_benchmark --dry-run

# Smoke test riêng — không trộn vào dữ liệu chính
python -m utils.run_benchmark --scenario alb_mtt_high --repeat 1 --output results/smoke_v6.csv

# Benchmark đầy đủ — giữ nguyên CSV đã công bố
python -m utils.run_benchmark --repeat 3 --output results/benchmark_reproduction.csv
```

Chỉ chạy ALB-MTT:

```powershell
python -m utils.run_benchmark --scenario alb_mtt_low,alb_mtt_medium,alb_mtt_high,alb_mtt_burst,alb_mtt_ramp_up,alb_mtt_failure --repeat 3 --output results/alb_mtt_v6_reproduction.csv
```

> [!WARNING]
> Không chạy bộ tạo tải của Dashboard song song với benchmark. Dùng cùng cấu hình, cùng tài nguyên, cùng phiên bản và cùng điều kiện host cho mọi đối chứng. Benchmark kết nối trực tiếp Nginx/HAProxy, không đi qua Gateway trung gian của Dashboard. Chọn tên output mới nếu file đã tồn tại; `--resume` chỉ dùng cho kế hoạch và phiên bản tương thích, không trộn v5 với v6.

### 8.3. Hệ thống độ đo

| Nhóm                   | Độ đo xếp hạng                                             | Số lượng |
| :--------------------- | :--------------------------------------------------------- | -------: |
| Chất lượng dịch vụ     | Goodput ↑, latency trung bình ↓, P95 ↓, P99 ↓, ER ↓, SPR ↑ |        6 |
| Cân bằng tải           | Độ lệch tỷ trọng ↓, LI CV ↓, ARpB ↓                        |        3 |
| Tài nguyên             | CPU trung bình ↓, RAM trung bình ↓                         |        2 |
| Độ tin cậy thực nghiệm | Sent ↑, Failed ↓, Skipped ↓                                |        3 |
| **Tổng**               | **4 nhóm đồng trọng số trong báo cáo**                     |   **14** |

- Goodput = số yêu cầu thành công thuộc lịch đo / thời gian quan sát, kể cả yêu cầu hoàn tất sau cửa sổ đo.
- ER = số thất bại / số đã phát; SPR = số yêu cầu thành công có latency ≤ 300 ms / số đã phát.
- SLA cấp cửa sổ: P95 ≤ 300 ms, ER ≤ 1% và không có yêu cầu chưa hoàn tất. P95/P99 công bố là trung bình các phân vị theo cửa sổ, không phải phân vị gộp toàn bộ lượt.
- ARpB và mức sử dụng CPU thấp không mặc nhiên biểu thị chất lượng tốt hơn; cần xét cùng Goodput và SLA. CPU/RAM chỉ đo tại backend, chưa bao gồm toàn bộ Gateway.
- Dữ liệu thiếu không tự động gán bằng 0. Các độ đo tương quan như Sent/Skipped và ER/Failed có thể làm thay đổi ảnh hưởng thực tế của tiêu chí lên điểm tổng hợp.

## 9. Kiểm tra và phân tích CSV

Không cần khởi động Docker để phân tích kết quả đã có. Nên lưu nguyên CSV gốc và phân tích trên bản sao riêng.

### 9.1. Kiểm tra tính nhất quán (tiện ích bổ sung)

Sau khi đã chép các script kiểm tra mới vào `utils/`:

```powershell
python -m utils.check_metrics results/results_benchmark.csv --dry-run
python -m utils.export_primary_metrics results/results_benchmark.csv -o results/primary.csv
```

`check_metrics.py` đối chiếu các cột có thể tính lại và ràng buộc sơ cấp; chế độ `--dry-run` không ghi file. Nếu cần sửa sai lệch công thức, chỉ sửa bản sao sau khi xem xét báo cáo lỗi; không sửa tùy ý dữ liệu đo trực tiếp. Tính nhất quán nội tại không chứng minh phép đo ban đầu chính xác.

### 9.2. Xuất bảng báo cáo LaTeX (parser cập nhật)

Với phiên bản `parse_and_evaluate.py` mới xuất bảng TXT, đã bỏ tham số `--dpi`:

```powershell
python -m utils.parse_and_evaluate results/results_benchmark.csv -o results/evaluation --batch first --strict-csv
```

Hoặc phân tích kết quả tái lập:

```powershell
python -m utils.parse_and_evaluate results/benchmark_reproduction.csv -o results/evaluation_reproduction --batch first --strict-csv
```

| File xuất           | Nội dung                       |
| :------------------ | :----------------------------- |
| `01_Service.txt`    | 6 độ đo chất lượng dịch vụ     |
| `02_Load.txt`       | 3 độ đo phân phối tải          |
| `03_Resources.txt`  | 2 độ đo tài nguyên             |
| `04_Experiment.txt` | 3 độ đo độ tin cậy thực nghiệm |

Mỗi file chứa bảng `longtable` dùng trực tiếp trong LaTeX, có caption, header lặp khi ngắt trang. Bản sửa gần nhất đánh dấu tốt nhất bằng chữ đậm, kém nhất bằng màu đỏ theo từng kịch bản và độ chính xác hiển thị; nếu mọi giá trị hợp lệ bằng nhau thì không đánh dấu. ALB-MTT được đặt ở cuối bảng để dễ so sánh.

```latex
% Preamble
\usepackage{longtable,booktabs,xcolor}

% Nội dung báo cáo — chỉnh đường dẫn theo vị trí tệp TeX
\input{results/evaluation/01_Service.txt}
\input{results/evaluation/02_Load.txt}
\input{results/evaluation/03_Resources.txt}
\input{results/evaluation/04_Experiment.txt}
```

Parser TXT không tự xuất PNG hay bảng xếp hạng tổng hợp. Nếu vẫn dùng parser ảnh cũ, xem `python -m utils.parse_and_evaluate --help` để xác định CLI tương ứng; không áp dụng `--dpi` cho bản TXT. `--batch first` chọn bộ lượt chạy đầu tiên theo kịch bản; kiểm tra đúng batch và nhãn policy trước khi công bố kết quả.

### 9.3. Dừng hệ thống

```powershell
docker compose down
```

## 10. Hạn chế và hướng phát triển

| Hạn chế hiện tại                                        | Hướng phát triển                                                                       |
| :------------------------------------------------------ | :------------------------------------------------------------------------------------- |
| SLA rất thấp trong High                                 | Điều tiết theo mục tiêu latency, tối ưu FIFO và chính sách tiếp nhận                   |
| Chưa đo đầy đủ độ dài và thời gian chờ hàng đợi Gateway | Instrumentation theo từng yêu cầu, tích lũy active-request time, đo tài nguyên Gateway |
| Ba backend đồng nhất, tác vụ tổng hợp                   | Thử nghiệm backend không đồng nhất, tải hỗn hợp, DB/I/O và nhiều node                  |
| Chưa tách tác động của từng thành phần                  | Ablation study, thêm lượt lặp, độ phân tán và khoảng tin cậy                           |
| Chưa đo đầy đủ thời gian phát hiện và phục hồi          | Đo riêng phát hiện, cô lập, chuyển hướng và tái gia nhập                               |
| Chưa có autoscaling thực                                | Nghiên cứu phối hợp ALB-MTT với mở rộng tài nguyên động                                |

Đây là nguyên mẫu nghiên cứu HTTP stateless, không phải hệ thống production đã được kiểm chứng về bảo mật, HA của Gateway hoặc khả năng mở rộng ở mọi quy mô. Kết quả tích cực nhất nằm ở kiểm soát lỗi, duy trì dịch vụ trong Failure và mức sử dụng bộ nhớ backend; ưu tiên tiếp theo là cải thiện chất lượng phục vụ đầu cuối dưới tải nặng.

<a id="tai-lieu"></a>

## 11. Tài liệu và cơ sở khoa học

| Tài liệu                                                                                                                                                                         | Liên hệ với nghiên cứu                                     |
| :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :--------------------------------------------------------- |
| J. D. C. Little (1961), [A Proof for the Queuing Formula: L = λW](https://doi.org/10.1287/opre.9.3.383)                                                                          | Cơ sở lý thuyết hàng đợi và tham chiếu điều tiết đồng thời |
| J. Dean & L. A. Barroso (2013), [The Tail at Scale](https://research.google/pubs/the-tail-at-scale/)                                                                             | Tầm quan trọng của độ trễ đuôi                             |
| Y. Azar et al. (1999), [Balanced Allocations](https://research.ibm.com/publications/balanced-allocations)                                                                        | Nguyên lý nhiều lựa chọn trong phân bổ tải                 |
| M. Mitzenmacher, [The Power of Two Random Choices](https://www.eecs.harvard.edu/~michaelm/postscripts/handbook2001.pdf)                                                          | Cơ sở tham khảo về lựa chọn đích phân bổ                   |
| [Nginx HTTP Load Balancing](https://nginx.org/en/docs/http/load_balancing.html) · [Proxy Module](https://nginx.org/en/docs/http/ngx_http_proxy_module.html)                      | Cấu hình đối chứng Nginx                                   |
| [HAProxy Backends](https://www.haproxy.com/documentation/haproxy-configuration-tutorials/proxying-essentials/configuration-basics/backends/)                                     | Cấu hình đối chứng HAProxy                                 |
| [FastAPI](https://fastapi.tiangolo.com/) · [Docker Compose](https://docs.docker.com/reference/compose-file/) · [HTTPX Timeouts](https://www.python-httpx.org/advanced/timeouts/) | Hiện thực và triển khai hệ thống                           |

Các lý thuyết trên cung cấp định hướng thiết kế; không trực tiếp chứng minh các hệ số heuristic của ALB-MTT tối ưu.

---

<div align="center">

<sub>Cập nhật 29/11/2026</sub>

</div>
