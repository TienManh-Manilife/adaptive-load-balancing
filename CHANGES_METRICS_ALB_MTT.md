# Kiểm tra metrics và tách ALB-MTT

## Mã nguồn và nghiệp vụ

- `gateway/alb_mtt/balancer.py`: bản sao độc lập của toàn bộ các thuật toán chọn backend từ `gateway/balancer.py`, gồm Round Robin, Random, Least Connections, Least Response Time, Smooth Weighted Round Robin, hybrid RR/LC. Không import balancer khác.
- `gateway/alb_mtt/policy.py`: bản sao độc lập chính sách adaptive `AdaptivePolicy` được đổi thành `ALBMTTPolicy`; **các ngưỡng, hệ số, cooldown, confirmations và thuật toán ra quyết định không thay đổi**.
- `gateway/alb_mtt/__init__.py`: exports `ALBMTTBalancer`, `ALBMTTPolicy`.
- `gateway/app.py`: Gateway có router cố định `lb` và router ALB-MTT `alb_lb` với trạng thái độc lập. Khi auto policy bật, request, bộ đếm active, EMA latency, weights và adaptation dùng `alb_lb`. Khi tắt auto, các baseline vẫn dùng `lb`. API hiện hữu không đổi.

## Luồng metrics

1. `backend_servers/server.py`: nguồn CPU_BA và RAM_BA từ cgroup (không giả lập từ process); ARpB và thời gian xử lý.
2. `gateway/app.py`: thu thập request, telemetry, adaptation và backend recovery events.
3. `utils/load_generator.py`: ghi sự kiện slot/sent/completion/failure và latency đầu-cuối.
4. `utils/run_benchmark.py`: CSV 92 cột; TP, L_avg/P50/P95/P99, ER, SPR, SLA gate, RSpB, LI/CV, ARpB, CPU_BA/RAM_BA, AT/RT, counts/rates, N_backend. RT được ưu tiên lấy từ **sự kiện gateway xác nhận** thay vì 5 request thành công hệ thống bất kể backend bị lỗi. Gateway overhead vẫn N/A vì chưa có thiết kế đo tách bạch; không giả mạo metric.
5. `utils/parse_and_evaluate.py`: bảng Markdown cho mọi metric số của CSV, gồm cột đã đặt tên và tự bổ sung cột số còn lại; tổng counts theo lượng thực tế, tỷ lệ ER/SPR từ tổng mẫu số và throughput từ tổng request thành công/tổng thời gian. Các latency percentile theo trung bình window như mô hình hiện hành (không phải percentile toàn bộ request).
6. `utils/scoring.py`: giữ nguyên trọng số/chính sách chấm điểm, tăng xử lý alias và N/A.
7. `utils/score_benchmark.py`: **mới**; gom theo từng run/phase, giữ cùng điều kiện tải khi xếp hạng, tính score, score coverage và SLA status; xuất `scores.csv`. `parse_and_evaluate.py` gọi tự động.

## Lệnh kiểm tra

Từ thư mục gốc chứa `gateway/`, `utils/`:

```powershell
python -m compileall -q gateway utils backend_servers scripts
python -m utils.run_benchmark --dry-run
python -m utils.parse_and_evaluate -i results/results_benchmark.csv -o results/evaluation
# Có thể chấm điểm riêng:
python -m utils.score_benchmark -i results/results_benchmark.csv -o results/evaluation/scores.csv
```

## Giới hạn cần lưu ý

- Không có một lần chạy thực tế toàn hệ thống trong môi trường này (không có các dịch vụ A/B/C, Nginx, HAProxy đang chạy). Đã kiểm tra cú pháp, dry-run và dữ liệu tổng hợp giả lập.
- CPU/RAM cgroup thiếu hoặc không chạy dưới container phù hợp sẽ là `N/A`; không thay bằng CPU/RSS tiến trình.
- `gateway_overhead_ms` chưa thể đo độc lập với instrumentation hiện có; tiếp tục là `N/A`, tránh ghi số không có chứng cứ.
- `AT` không áp dụng cho baseline không adaptive, `RT` chỉ có khi recovery event được xác nhận. Chấm điểm giữ nguyên cơ chế bỏ metric N/A và xuất thêm `score_coverage_pct`; **không nên so sánh composite score có coverage khác nhau mà không xem xét độ đầy đủ dữ liệu**.
- `scores.csv` chấm theo nhóm phase cùng RPS, không gộp phase ramp khác tốc độ vào cùng phép so sánh.
