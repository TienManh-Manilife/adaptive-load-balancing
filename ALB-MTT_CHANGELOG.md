# ALB-MTT: Multi-Metric Adaptive Policy

Policy version: `multi_metric_adaptive_wrr_v1`

## Runtime inputs

Per backend:

- `cpu_ba`: cgroup CPU utilization percentage.
- `ram_usage_pct`: cgroup RAM utilization percentage when a finite cgroup memory limit is available.
- `arpb`: active requests reported by the backend.
- `l_avg`: Gateway-observed average end-to-end latency for requests routed to that backend.
- `er`: error percentage for requests routed to that backend.
- `online` and `metrics_age_s`: health and telemetry freshness.

Global signals:

- `l_95`: global P95 latency.
- `er`: global error percentage.

Missing metrics are excluded from the backend score and the remaining metric weights are renormalized. If an online backend has no usable score, the policy falls back to Least Connections for that sample. Backends that are offline or have stale metrics receive WRR weight 0.

## Backend load score

Each component is normalized to `[0, 1]`:

- CPU: `cpu_ba / 100`
- RAM: `ram_usage_pct / 100`
- Active requests: `arpb / max(5, maximum_active_requests_across_backends)`
- Latency: `l_avg / latency_target_ms`
- Error: `er / error_target_pct`

Each component is capped at 1. The weighted score uses the following default weights, renormalized over available components:

| Component       | Weight |
| --------------- | -----: |
| CPU             |   0.30 |
| RAM             |   0.15 |
| Active requests |   0.25 |
| Latency         |   0.20 |
| Error rate      |   0.10 |

Higher score means a more loaded or degraded backend.

## Routing decision

- `round_robin`: average backend score below `0.25`, score spread below `0.15`, and global P95/error do not exceed their targets.
- `weighted_round_robin`: backend score spread is at least `0.15`; healthier backends receive larger weights.
- `least_connections`: backend scores are relatively similar but the system is not in the low-load/healthy state, or usable telemetry is incomplete.

WRR weights range from 1 to 10 for eligible backends and 0 for offline/stale backends. Weight updates use smoothing (`alpha=0.30`). Algorithm changes require three consecutive samples and a 10-second cooldown. The sampler evaluates the policy once per second.

## Changed files

- `gateway/policy.py`: multi-metric score, algorithm decision, dynamic weights, smoothing, freshness checks, reset.
- `gateway/app.py`: passes per-backend and global metrics to the policy from the one-second sampler; applies decisions and records policy events.
- `gateway/balancer.py`: preserves Smooth-WRR phase when identical weights are repeatedly applied.
- `backend_servers/server.py`: exposes cgroup RAM limit and RAM utilization percentage where available.
- `utils/run_benchmark.py`: records policy version, selected actions/target algorithms, and RAM utilization percentages.
- `tests/test_adaptive_policy.py`: five unit tests for policy decisions and WRR weight handling.

## Validation

From the project root:

```bash
python -m compileall -q gateway backend_servers utils
python -m unittest discover -s tests -v
```

The benchmark CSV still has 91 columns. `adaptation_time_ms` and `recovery_time_ms` intentionally remain `N/A`: the existing benchmark has no configured convergence criterion for AT and no controlled failure-injection/recovery protocol for RT.

RAM utilization percentage is available only when the backend runs in cgroup v2 with a finite `memory.max`. Otherwise it is `None`/`N/A`; the policy excludes that component rather than treating RAM MB as a percentage.
