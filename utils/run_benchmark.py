"""Independent, multi-architecture benchmark for the Cloud_AI project.

The current 92-column CSV schema and scenarios.txt are validated explicitly.
Traffic is sent by utils.load_generator in another process directly to the
selected architecture; backend metrics are sampled directly from A/B/C, never
inferred from Basic Gateway's request counters for Nginx/HAProxy.
"""
from __future__ import annotations

import argparse
import csv
import datetime
import json
import math
import os
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCENARIOS_PATH = ROOT / "utils" / "scenarios.txt"
DEFAULT_OUTPUT_PATH = ROOT / "results" / "results_benchmark.csv"
# Canonical execution order is controlled by scenarios.txt.
BASELINE_ORDER = ["RR", "R", "LC", "LRT", "WRR", "NginX", "HAProxy", "ALB-MTT"]
BASELINE_ARCH = {
    "RR": "basic", "R": "basic", "LC": "basic", "LRT": "basic",
    "WRR": "basic", "NginX": "nginx", "HAProxy": "haproxy", "ALB-MTT": "basic",
}
BASELINE_ALGORITHM = {
    "RR": "round_robin",
    "R": "random",
    "LC": "least_connections",
    "LRT": "least_response_time",
    "WRR": "weighted_round_robin",
    # ALB-MTT is controlled by the Gateway's multi-metric adaptive policy.
    "ALB-MTT": "alb_mtt",
}
BASELINE_VARIANT = {
    "RR": "RR", "R": "R", "LC": "LC", "LRT": "LRT", "WRR": "WRR",
    "NginX": "NginX", "HAProxy": "HAProxy", "ALB-MTT": "ALB-MTT",
}
WORKLOAD_ORDER = ["Low", "Medium", "High", "Burst", "Ramp-up"]
BASIC_ALGORITHMS = ["round_robin", "random", "least_connections", "least_response_time", "weighted_round_robin", "alb_mtt", "hybrid_rr_lcs"]
CSV_COLUMNS = """benchmark_id scenario_id run_id repeat_index seed timestamp_utc sample_index window_sec architecture architecture_variant n_backend controller_policy model_name model_version workload pattern phase target_rps actual_rps throughput_rps total_requests success_requests failed_requests error_rate_pct avg_latency_ms p50_latency_ms p95_latency_ms p99_latency_ms gateway_overhead_ms server_a_rps server_a_cpu_pct server_a_ram_pct server_a_ram_mb server_a_ram_avg_mb server_a_ram_max_mb server_a_active_requests server_a_active_requests_avg server_a_active_requests_max server_a_avg_processing_ms server_a_request_count server_a_error_count server_a_request_share_pct server_b_rps server_b_cpu_pct server_b_ram_pct server_b_ram_mb server_b_ram_avg_mb server_b_ram_max_mb server_b_active_requests server_b_active_requests_avg server_b_active_requests_max server_b_avg_processing_ms server_b_request_count server_b_error_count server_b_request_share_pct server_c_rps server_c_cpu_pct server_c_ram_pct server_c_ram_mb server_c_ram_avg_mb server_c_ram_max_mb server_c_active_requests server_c_active_requests_avg server_c_active_requests_max server_c_avg_processing_ms server_c_request_count server_c_error_count server_c_request_share_pct system_cpu_avg_pct system_ram_avg_pct request_imbalance_pct load_imbalance_cv n_sent n_planned n_success n_failed n_completed n_unresolved n_skipped completion_rate_pct success_rate_pct unresolved_rate_pct n_sla_evaluated n_sla_pass sla_pass_rate_pct adaptation_time_ms recovery_time_ms sla_p95_limit_ms sla_error_limit_pct sla_pass selected_action notes""".split()
assert len(CSV_COLUMNS) == 92

DEFAULT_URLS = {
    "basic": "http://127.0.0.1:8000",
    "nginx": "http://127.0.0.1:8080",
    "haproxy": "http://127.0.0.1:8081",
}


def parse_scenarios(path):
    defaults = {"warmup": 5., "duration": 30., "repeat": 3, "cooldown": 3., "seed": 42}
    scenarios, current = [], None
    for lineno, raw in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line == "[scenario]":
            if current is not None:
                scenarios.append(current)
            current = dict(defaults)
            continue
        if "=" not in line:
            raise ValueError(f"Invalid scenario syntax at {path}:{lineno}: {line}")
        key, value = (v.strip() for v in line.split("=", 1))
        if not key or not value:
            raise ValueError(f"Empty key/value at {path}:{lineno}")
        if key in ("repeat", "seed", "payload_size"):
            value = int(value)
        elif key in ("warmup", "duration", "cooldown", "rps", "rps_start", "rps_end", "rps_step",
                     "step_duration", "base_rps", "burst_rps", "base_duration", "burst_duration",
                     "recovery_duration", "sla_p95_limit_ms", "sla_error_limit_pct",
                     "failure_after_seconds", "failure_duration_seconds"):
            value = float(value)
        if current is None:
            defaults[key] = value
        else:
            current[key] = value
    if current is not None:
        scenarios.append(current)
    return defaults, scenarios


def phases_for(s, override=None):
    def phase(name, rps, dur):
        rps, dur = float(rps), float(override if override is not None else dur)
        if not (0 < rps <= 2000 and 0 < dur <= 3600 and math.isfinite(rps) and math.isfinite(dur)):
            raise ValueError(f"Invalid phase {name}: RPS {rps}, duration {dur}")
        return {"name": name, "rps": rps, "duration": dur}
    pattern = s["pattern"]
    if pattern == "steady":
        return [phase("steady", s["rps"], s["duration"])]
    if pattern == "ramp":
        start, end, step = float(s["rps_start"]), float(s["rps_end"]), float(s["rps_step"])
        if not all(map(math.isfinite, (start, end, step))) or start <= 0 or end < start or step <= 0 or (end-start)/step > 1000:
            raise ValueError("Invalid ramp range/step")
        return [phase(f"ramp_step_{v:g}", v, s["step_duration"])
                for v in (start + i*step for i in range(math.floor((end-start)/step + 1e-9) + 1))]
    if pattern == "burst":
        return [phase("base", s["base_rps"], s["base_duration"]),
                phase("burst", s["burst_rps"], s["burst_duration"]),
                phase("recovery", s["base_rps"], s["recovery_duration"])]
    if pattern == "wave":
        vals = [float(v.strip()) for v in str(s["rps_values"]).split(",")]
        if not vals or len(vals) > 1000:
            raise ValueError("Invalid wave values")
        return [phase(f"wave_{i+1}_{v:g}", v, s["step_duration"]) for i, v in enumerate(vals)]
    raise ValueError(f"Unknown pattern: {pattern}")


def percentile(values, p):
    if not values:
        return ""
    ordered = sorted(values)
    return round(ordered[math.ceil(p * len(ordered)) - 1], 2)


def iso(epoch):
    return datetime.datetime.fromtimestamp(epoch, datetime.timezone.utc).isoformat()


class Runner:
    def __init__(self, args):
        self.args = args
        self.urls = {
            "basic": args.gateway_url.rstrip("/"),
            "nginx": args.nginx_url.rstrip("/"),
            "haproxy": args.haproxy_url.rstrip("/"),
            "ai": (args.ai_url or "").rstrip("/"),
        }
        self.backend_urls = {
            sid: getattr(args, f"backend_{sid.lower()}_url").rstrip("/") for sid in "ABC"
        }
        self.client = httpx.Client(timeout=httpx.Timeout(5.0), trust_env=False)
        self._initial_gateway_state = None
        self.batch_id = "bench_" + datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
        self.out = args.output
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self._init_csv()

    def _init_csv(self):
        if self.out.exists() and self.out.stat().st_size:
            with self.out.open(newline="", encoding="utf-8-sig") as file:
                header = next(csv.reader(file))
            if header != CSV_COLUMNS:
                raise ValueError("Existing CSV has incompatible schema; select another --output path. No data modified.")
            if not self.args.resume:
                raise ValueError("Output CSV already exists; use --resume for an identical run plan, "
                                 "or choose a fresh --output path. Existing data was not modified.")
        else:
            with self.out.open("w", newline="", encoding="utf-8-sig") as file:
                csv.writer(file).writerow(CSV_COLUMNS)

    def post_gateway(self, path, **kwargs):
        response = self.client.post(self.urls["basic"] + path, **kwargs)
        response.raise_for_status()
        return response.json()

    def gateway_snapshot(self):
        response = self.client.get(self.urls["basic"] + "/benchmark/metrics")
        response.raise_for_status()
        return response.json()

    def backend_snapshot(self):
        """Collect container CPU/RAM and backend active-request telemetry."""
        out = {}
        for sid, base in self.backend_urls.items():
            response = self.client.get(base + "/metrics")
            response.raise_for_status()
            data = response.json()
            if data.get("server_id") != sid:
                raise RuntimeError(f"Backend metrics identity mismatch: {base}: expected {sid}")
            out[sid] = data
        return out

    def ready(self, arch):
        target = self.urls[arch]
        if not target:
            raise RuntimeError("AI architecture is not deployed. Provide --ai-url only when a real AI /work endpoint exists.")
        # Validate target routing, NOT a Gateway metrics endpoint for proxy modes.
        health = self.client.get(target + "/health")
        health.raise_for_status()
        payload = health.json()
        if arch in ("nginx", "haproxy") and payload.get("server_id") not in ("A", "B", "C"):
            raise RuntimeError(f"{arch} /health did not return a backend identity: {payload}")
        for sid, base in self.backend_urls.items():
            res = self.client.get(base + "/health")
            res.raise_for_status()
            if res.json().get("server_id") != sid:
                raise RuntimeError(f"Backend {sid} identity mismatch at {base}")
        self.backend_snapshot()
        if arch == "basic":
            if self._initial_gateway_state is None:
                algorithm_response = self.client.get(self.urls["basic"] + "/algorithm")
                algorithm_response.raise_for_status()
                policy_response = self.client.get(self.urls["basic"] + "/policy/auto")
                policy_response.raise_for_status()
                self._initial_gateway_state = {
                    "algorithm": algorithm_response.json().get("current_algorithm"),
                    "policy_enabled": policy_response.json().get("enabled"),
                }
            snapshot = self.gateway_snapshot()
            if snapshot.get("load", {}).get("running"):
                raise RuntimeError("Gateway web load generator is running: stop it before benchmarking")
            if not all(snapshot.get("servers", {}).get(sid, {}).get("online") for sid in "ABC"):
                raise RuntimeError("Gateway has not detected all three backends online")
        print(f"[READY] {arch}: {target} -> backends A/B/C")

    def prepare(self, arch, algo, seed):
        # Only Basic can reconfigure routing on the Python Gateway.
        if arch == "basic":
            self.post_gateway("/experiment/stop")
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                snapshot = self.gateway_snapshot()
                if not snapshot.get("load", {}).get("running") and int(snapshot.get("active_requests", 0)) == 0:
                    break
                time.sleep(.1)
            else:
                raise RuntimeError("Gateway did not drain before benchmark")
            self.post_gateway("/experiment/reset")
            if algo == "alb_mtt":
                actual = self.post_gateway("/algorithm/round_robin")
                if actual.get("current_algorithm") != "round_robin":
                    raise RuntimeError(f"Could not set adaptive starting algorithm: {actual}")
                actual = self.post_gateway("/policy/auto", json={"enabled": True})
                if not actual.get("enabled"):
                    raise RuntimeError(f"Adaptive policy did not enable: {actual}")
                self.controller_policy = actual.get("policy_version")
                if not self.controller_policy:
                    raise RuntimeError("Gateway did not identify the active ALB-MTT policy")
            else:
                # Always disable the adaptive controller for fixed baselines.
                self.post_gateway("/policy/auto", json={"enabled": False})
                actual = self.post_gateway("/algorithm/" + algo)
                if actual.get("current_algorithm") != algo:
                    raise RuntimeError(f"Algorithm mismatch {algo}: {actual}")
            self.post_gateway(f"/benchmark/seed/{seed}")
        else:
            # Proxy benchmarks do not route control traffic through the Basic Gateway.
            for sid, base in self.backend_urls.items():
                metrics = self.client.get(base + "/metrics").json()
                if int(metrics.get("arpb", metrics.get("active_requests", 0))):
                    raise RuntimeError(f"Backend {sid} has active requests: stop other traffic first")
            for sid, base in self.backend_urls.items():
                res = self.client.post(base + "/reset")
                res.raise_for_status()
                if res.json().get("server_id") != sid:
                    raise RuntimeError(f"Backend {sid} reset identity mismatch")
        self.ready(arch)

    def metric_at(self, samples, end):
        candidates = [snap for ts, snap in samples if ts <= end + .05]
        return candidates[-1] if candidates else (samples[0][1] if samples else {})

    @staticmethod
    def measured_recovery_events(events, backend_id):
        """RT: injected outage start -> fifth consecutive post-restore success on failed backend.

        Use traffic events instead of Gateway telemetry so Basic, Nginx and
        HAProxy are measured with identical semantics. No proof => no RT.
        """
        starts = [e for e in events if e.get("type") == "failure_started"
                  and e.get("backend") == backend_id]
        restores = [e for e in events if e.get("type") == "failure_restored"
                    and e.get("backend") == backend_id]
        if len(starts) != 1 or len(restores) != 1:
            return []
        start, restored = float(starts[0]["at"]), float(restores[0]["at"])
        if restored <= start:
            return []
        attempts = sorted(
            (e for e in events if e.get("type") == "request"
             and e.get("server_id") == backend_id
             and e.get("sent_at") is not None
             and float(e["sent_at"]) >= restored
             and e.get("completed_at") is not None),
            key=lambda e: (float(e["completed_at"]), float(e["sent_at"])),
        )
        streak = 0
        for event in attempts:
            streak = streak + 1 if event.get("ok") is True else 0
            if streak == 5:
                finished = float(event["completed_at"])
                return [{"backend": backend_id, "started_at": start,
                         "recovery_started_at": restored,
                         "completed_at": finished,
                         "duration_ms": round((finished - start) * 1000, 3),
                         "stable_successes": 5}]
        return []

    def row(self, s, arch, variant, run_id, repeat_idx, seed, idx, phase, a, b, events, samples, skipped):
        """One-second record. Requests are assigned to the window in which they were sent."""
        duration = max(0.0, b - a)
        if duration <= 0:
            raise ValueError(f"Invalid measurement window: {a}..{b}")
        # The load generator emits one slot record for every planned request,
        # whether sent or skipped. Assign both slots and completions by the
        # scheduled slot time so window boundaries cannot break count identities.
        slots = [
            e for e in events if e.get("type") == "slot"
            and e.get("phase_sent") == phase["name"]
            and e.get("scheduled_at") is not None
            and a <= float(e["scheduled_at"]) < b
        ]
        sent_slots = [e for e in slots if bool(e.get("sent"))]
        requests = [
            e for e in events if e.get("type") == "request"
            and e.get("phase_sent") == phase["name"]
            and e.get("scheduled_at") is not None
            and a <= float(e["scheduled_at"]) < b
        ]
        success = [e for e in requests if e.get("completed_at") is not None and bool(e.get("ok"))]
        failed = [e for e in requests if e.get("completed_at") is not None and not bool(e.get("ok"))]
        completed = success + failed
        n_sent = len(sent_slots)
        n_planned = len(slots)
        n_skipped = n_planned - n_sent
        n_completed = len(completed)
        n_unresolved = max(0, n_sent - n_completed)
        lat = [float(e["latency_ms"]) for e in success if e.get("latency_ms") is not None]
        in_window_samples = [(ts, snap) for ts, snap in samples if a <= ts < b]
        snap = self.metric_at(samples, b)
        backend_snap = snap.get("backends", snap) if isinstance(snap, dict) else {}
        run_phase_starts = [float(e["started_at"]) for e in events
                            if e.get("type") == "phase" and e.get("started_at") is not None]
        run_started_at = min(run_phase_starts) if run_phase_starts else a
        at_events = []
        for _, sample in samples:
            gateway = sample.get("gateway", {}) if isinstance(sample, dict) else {}
            for event in gateway.get("adaptation_events", []):
                if event not in at_events:
                    at_events.append(event)
        if s.get("baseline") != "ALB-MTT":
            at_events = []  # Fixed baselines have no adaptive controller.
        at_values = [float(e["duration_ms"]) for e in at_events
                     if e.get("started_at") is not None
                     and float(e["started_at"]) >= run_started_at
                     and e.get("completed_at") is not None
                     and a <= float(e["completed_at"]) < b]
        # All architectures use identical failure-injection and recovery
        # evidence. Count only successful responses from the restored backend.
        rt_events = self.measured_recovery_events(
            events, str(s.get("failure_backend", "A")).upper()
        ) if s.get("failure_after_seconds") is not None else []
        rt_values = [float(e["duration_ms"]) for e in rt_events
                     if e.get("started_at") is not None
                     and float(e["started_at"]) >= run_started_at
                     and e.get("completed_at") is not None
                     and a <= float(e["completed_at"]) < b]
        row = {key: "" for key in CSV_COLUMNS}
        p95_limit = float(s.get("sla_p95_limit_ms", 300))
        error_limit = float(s.get("sla_error_limit_pct", 1))
        n_success, n_failed = len(success), len(failed)
        # Evaluate SLA against ALL sent requests, including failures and
        # unresolved requests. Otherwise timeouts could artificially boost SPR.
        sla_pass_events = [e for e in success if e.get("latency_ms") is not None and float(e["latency_ms"]) <= p95_limit]
        n_sla_pass = len(sla_pass_events)
        row.update(
            benchmark_id=self.batch_id,
            scenario_id=s["id"],
            run_id=run_id,
            repeat_index=repeat_idx,
            seed=seed,
            timestamp_utc=iso(b),
            sample_index=idx,
            window_sec=round(duration, 6),
            architecture=arch,
            architecture_variant=variant,
            n_backend=len(self.backend_urls),
            workload=s["workload"], pattern=s["pattern"], phase=phase["name"],
            target_rps=phase.get("target_rps", 0), actual_rps=round(n_sent / duration, 3),
            throughput_rps=round(n_success / duration, 3), total_requests=n_completed,
            success_requests=n_success, failed_requests=n_failed,
            error_rate_pct=round(n_failed / n_sent * 100, 4) if n_sent else "N/A",
            avg_latency_ms=round(statistics.fmean(lat), 2) if lat else "N/A",
            p50_latency_ms=percentile(lat, .50) if lat else "N/A",
            p95_latency_ms=percentile(lat, .95) if lat else "N/A",
            p99_latency_ms=percentile(lat, .99) if lat else "N/A",
            gateway_overhead_ms="N/A",
            n_sent=n_sent, n_planned=n_planned, n_success=n_success, n_failed=n_failed,
            n_completed=n_completed, n_unresolved=n_unresolved, n_skipped=n_skipped,
            completion_rate_pct=round(n_completed / n_sent * 100, 4) if n_sent else "N/A",
            success_rate_pct=round(n_success / n_sent * 100, 4) if n_sent else "N/A",
            unresolved_rate_pct=round(n_unresolved / n_sent * 100, 4) if n_sent else "N/A",
            n_sla_evaluated=n_sent, n_sla_pass=n_sla_pass,
            sla_pass_rate_pct=round(n_sla_pass / n_sent * 100, 4) if n_sent else "N/A",
            adaptation_time_ms=round(statistics.fmean(at_values), 3) if at_values else "N/A",
            recovery_time_ms=round(statistics.fmean(rt_values), 3) if rt_values else "N/A",
            sla_p95_limit_ms=p95_limit, sla_error_limit_pct=error_limit,
            controller_policy=self.controller_policy if s.get("baseline") == "ALB-MTT" else "",
            selected_action="", notes=""
        )
        if s.get("baseline") == "ALB-MTT":
            actions, algorithms, targets = [], [], []
            for event in completed:
                action = event.get("policy_action")
                if isinstance(action, dict):
                    action_name = action.get("action")
                    if action_name and action_name not in actions:
                        actions.append(action_name)
                    target = action.get("target_algorithm")
                    if target and target not in targets:
                        targets.append(target)
                selected = event.get("routing_algorithm", "")
                if selected and selected not in algorithms:
                    algorithms.append(selected)
            row["selected_action"] = ";".join(actions)
            note_parts = []
            if algorithms:
                note_parts.append("algorithms=" + ",".join(algorithms))
            if targets:
                note_parts.append("target_algorithms=" + ",".join(targets))
            if note_parts:
                row["notes"] = ";".join(note_parts)
        elif s.get("baseline") == "HYBRID":
            counts = {}
            for event in completed:
                strategy = event.get("routing_strategy", "")
                if strategy:
                    counts[strategy] = counts.get(strategy, 0) + 1
            row["selected_action"] = ";".join(f"{k}={v}" for k, v in sorted(counts.items()))

        identified_routed_total = sum(1 for e in requests if e.get("server_id") in ("A", "B", "C"))
        routed_counts, cpu_values, ram_values, ram_pct_values = [], [], [], []
        for sid in "ABC":
            prefix = f"server_{sid.lower()}_"
            info = backend_snap.get(sid, {}) if isinstance(backend_snap, dict) else {}
            routed = sum(1 for e in requests if e.get("server_id") == sid)
            routed_counts.append(routed)
            row[prefix + "rps"] = round(routed / duration, 3)
            row[prefix + "request_count"] = routed
            row[prefix + "error_count"] = sum(1 for e in failed if e.get("server_id") == sid)
            row[prefix + "request_share_pct"] = round(routed / identified_routed_total * 100, 4) if identified_routed_total else "N/A"
            cpu_samples, ram_samples, ram_pct_samples, active_samples, proc_samples = [], [], [], [], []
            for _, sample in in_window_samples:
                backend_sample = sample.get("backends", sample) if isinstance(sample, dict) else {}
                metric = backend_sample.get(sid, {}) if isinstance(backend_sample, dict) else {}
                if metric.get("cpu_ba") is not None: cpu_samples.append(float(metric["cpu_ba"]))
                if metric.get("ram_ba_mb") is not None: ram_samples.append(float(metric["ram_ba_mb"]))
                if metric.get("ram_usage_pct") is not None: ram_pct_samples.append(float(metric["ram_usage_pct"]))
                if metric.get("arpb") is not None: active_samples.append(float(metric["arpb"]))
            # Processing time is collected from actual completed responses, not
            # from a non-existent /metrics field.
            proc_samples = [float(e["processing_time_ms"]) for e in requests
                            if e.get("server_id") == sid and e.get("processing_time_ms") is not None]
            if not cpu_samples and info.get("cpu_ba") is not None: cpu_samples = [float(info["cpu_ba"])]
            if not ram_samples and info.get("ram_ba_mb") is not None: ram_samples = [float(info["ram_ba_mb"])]
            if not ram_pct_samples and info.get("ram_usage_pct") is not None: ram_pct_samples = [float(info["ram_usage_pct"])]
            if not active_samples and info.get("arpb") is not None: active_samples = [float(info["arpb"])]
            cpu = statistics.fmean(cpu_samples) if cpu_samples else None
            ram_avg = statistics.fmean(ram_samples) if ram_samples else None
            row[prefix + "cpu_pct"] = round(cpu, 3) if cpu is not None else "N/A"
            ram_pct = statistics.fmean(ram_pct_samples) if ram_pct_samples else None
            row[prefix + "ram_pct"] = round(ram_pct, 3) if ram_pct is not None else "N/A"
            row[prefix + "ram_mb"] = round(float(info["ram_ba_mb"]), 3) if info.get("ram_ba_mb") is not None else "N/A"
            row[prefix + "ram_avg_mb"] = round(ram_avg, 3) if ram_avg is not None else "N/A"
            row[prefix + "ram_max_mb"] = round(max(ram_samples), 3) if ram_samples else "N/A"
            row[prefix + "active_requests"] = info.get("arpb", "N/A")
            row[prefix + "active_requests_avg"] = round(statistics.fmean(active_samples), 3) if active_samples else "N/A"
            row[prefix + "active_requests_max"] = round(max(active_samples), 3) if active_samples else "N/A"
            row[prefix + "avg_processing_ms"] = round(statistics.fmean(proc_samples), 3) if proc_samples else "N/A"
            if cpu is not None: cpu_values.append(cpu)
            if ram_avg is not None: ram_values.append(ram_avg)
            if ram_pct is not None: ram_pct_values.append(ram_pct)

        row["system_cpu_avg_pct"] = round(statistics.fmean(cpu_values), 3) if cpu_values else "N/A"
        row["system_ram_avg_pct"] = round(statistics.fmean(ram_pct_values), 3) if ram_pct_values else "N/A"
        row["request_imbalance_pct"] = round(
            (max(routed_counts) - min(routed_counts)) / sum(routed_counts) * 100, 3
        ) if sum(routed_counts) else "N/A"
        mean_routed = statistics.fmean(routed_counts) if routed_counts else 0
        row["load_imbalance_cv"] = round(statistics.pstdev(routed_counts)/mean_routed, 6) if mean_routed else "N/A"
        row["sla_pass"] = (
            str(bool(lat) and row["p95_latency_ms"] != "N/A"
                and float(row["p95_latency_ms"]) <= p95_limit
                and (n_failed / n_sent * 100) <= error_limit
                and n_unresolved == 0).lower()
            if n_sent else "N/A"
        )
        notes = [row["notes"]] if row["notes"] else []
        if skipped: notes.append(f"generator_skipped_slots={skipped}")
        if not backend_snap or any(sid not in backend_snap for sid in "ABC"):
            notes.append("N/A: missing backend telemetry sample")
        if any(e.get("server_id") not in ("A", "B", "C") for e in requests):
            notes.append("RSpB denominator includes only requests with observed backend identity; pre-routing failures have no backend")
        if n_completed > n_sent:
            notes.append("COUNT_INCONSISTENCY: completed requests exceed sent slots")
        if n_planned != n_sent + n_skipped:
            notes.append("COUNT_INCONSISTENCY: n_planned != n_sent + n_skipped")
        if n_sent != n_success + n_failed + n_unresolved:
            notes.append("COUNT_INCONSISTENCY: n_sent != n_success + n_failed + n_unresolved")
        if row["adaptation_time_ms"] == "N/A":
            notes.append("AT=N/A: no completed adaptive-policy convergence event in this window (3 identical algorithm/weight samples required)")
        if row["recovery_time_ms"] == "N/A":
            notes.append("RT=N/A: no confirmed 5-success recovery event on injected backend in this window")
        notes.append("SPR evaluates all sent requests; failed and unresolved requests never pass SLA; sla_pass additionally checks the window error-rate limit and unresolved count")
        notes.append("gateway_overhead_ms=N/A: end-to-end latency cannot isolate gateway overhead")
        row["notes"] = "; ".join(notes)
        return row

    def execute(self, s, arch, algo, rep, seed, phase_list):
        self.prepare(arch, algo, seed)
        variant = BASELINE_VARIANT[s["baseline"]]
        run_id = f"{self.batch_id}_{s['id']}_{variant}_run{rep:02d}"
        warmup = float(self.args.warmup if self.args.warmup is not None else s["warmup"])
        if not math.isfinite(warmup) or warmup < 0 or warmup > 3600:
            raise ValueError("warmup must be between 0 and 3600 seconds")
        schedule = ([{"name": "warmup", "rps": phase_list[0]["rps"], "duration": warmup}] if warmup else []) + phase_list
        with tempfile.TemporaryDirectory(prefix="cloud_bench_") as tmp:
            folder = Path(tmp)
            config = {"target_url": self.urls[arch],
                      "workload": s.get("backend_workload", "medium"),
                      "payload_size": int(s.get("payload_size", 100)), "phases": schedule,
                      "max_pending": self.args.max_pending,
                      "control_url": self.urls["basic"] if algo == "alb_mtt" and arch == "basic" else "",
                      "failure_backend_url": (self.backend_urls.get(str(s.get("failure_backend", "A")).upper())
                                               if s.get("failure_after_seconds") is not None else None),
                      "failure_backend_id": str(s.get("failure_backend", "A")).upper(),
                      "failure_after_seconds": s.get("failure_after_seconds"),
                      "failure_duration_seconds": s.get("failure_duration_seconds", 5.0)}
            config_file, events_file = folder / "config.json", folder / "events.jsonl"
            config_file.write_text(json.dumps(config), encoding="utf-8")
            cmd = [sys.executable, "-m", "utils.load_generator", "--config", str(config_file), "--events", str(events_file)]
            proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            samples = []
            deadline = (time.monotonic() + sum(p["duration"] for p in schedule)
                        + float(s.get("failure_duration_seconds", 0) or 0) + 90.)
            try:
                while proc.poll() is None:
                    if time.monotonic() > deadline:
                        proc.kill()
                        raise RuntimeError("Load generator exceeded deadline")
                    try:
                        backend_data = self.backend_snapshot()
                        try:
                            gateway_data = self.gateway_snapshot()
                        except Exception:
                            gateway_data = {}
                        samples.append((time.time(), {"backends": backend_data, "gateway": gateway_data}))
                    except Exception as exc:
                        print(f"[WARN] Backend metrics sampling failed: {exc}")
                    time.sleep(.35)
                stdout, stderr = proc.communicate(timeout=10)
                if proc.returncode:
                    raise RuntimeError(f"Load generator exited {proc.returncode}: {stderr[-1200:]}")
                print(f"[LOAD] {stdout.strip()}")
                events = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines() if line.strip()]
                phases = [e for e in events if e["type"] == "phase" and e["name"] != "warmup"]
                measured_requests = [e for e in events if e["type"] == "request" and e["phase_sent"] != "warmup"]
                finish = next((e for e in events if e["type"] == "finish"), None)
                if finish is None or len(phases) != len(phase_list):
                    raise RuntimeError("Missing phase/finish records: incomplete benchmark")
                if int(finish["sent"]) != int(finish["successful"]) + int(finish["failed"]):
                    raise RuntimeError("Producer count mismatch")
                all_slots = [e for e in events if e.get("type") == "slot"]
                all_requests = [e for e in events if e.get("type") == "request"]
                if (len(all_requests) != int(finish["sent"])
                        or sum(bool(e.get("sent")) for e in all_slots) != int(finish["sent"])
                        or sum(not bool(e.get("sent")) for e in all_slots) != int(finish["skipped"])):
                    raise RuntimeError("Producer event/slot accounting mismatch")
                if s.get("failure_after_seconds") is not None:
                    backend_id = str(s.get("failure_backend", "A")).upper()
                    if (any(e.get("type") == "failure_injection_error" for e in events)
                            or len([e for e in events if e.get("type") == "failure_started"
                                    and e.get("backend") == backend_id]) != 1
                            or len([e for e in events if e.get("type") == "failure_restored"
                                    and e.get("backend") == backend_id]) != 1):
                        raise RuntimeError("Failure injection/restoration not verified; refusing invalid benchmark")
                if any(e.get("server_id") not in ("A", "B", "C") for e in measured_requests if e["ok"]):
                    raise RuntimeError("Successful responses missing backend identity")
                if not samples:
                    raise RuntimeError("No backend metric samples")
                rows, idx = [], 1

                # Use configured phase durations for deterministic window counts.
                # Requests are assigned by their scheduled slot, so a scheduling
                # gap between phases cannot lose request accounting.
                for ph in phases:
                    start = ph["started_at"]
                    end = ph["started_at"] + ph["duration"]

                    if end <= start:
                        raise RuntimeError(
                            f"Invalid phase timing: {ph.get('name')} end={end} <= start={start}"
                        )

                    actual_phase_duration = end - start
                    for w in range(math.ceil(actual_phase_duration)):
                        a = start + w
                        b = min(a + 1, end)
                        if b <= a:
                            continue
                        rows.append(
                            self.row(
                                s, arch, variant, run_id, rep, seed, idx,
                                ph, a, b, events, samples, finish["skipped"]
                            )
                        )
                        idx += 1

                accounted_sent = sum(int(r["n_sent"]) for r in rows)
                measured_slots = [e for e in all_slots if e.get("phase_sent") != "warmup"]
                if sum(int(r["n_planned"]) for r in rows) != len(measured_slots):
                    raise RuntimeError("Lost planned-slot accounting across measurement windows")
                if accounted_sent != len(measured_requests):
                    raise RuntimeError(
                        f"Lost sent-request accounting: window cohorts={accounted_sent}, "
                        f"generator events={len(measured_requests)}"
                    )
                if finish["skipped"]:
                    print(f"[WARN] {finish['skipped']} missed scheduling slots; actual load below target")
                if any("invalid experiment window" in r["notes"] for r in rows):
                    print("[WARN] Some metric windows invalid; inspect notes column")
                with self.out.open("a", newline="", encoding="utf-8") as file:
                    csv.DictWriter(file, fieldnames=CSV_COLUMNS).writerows(rows)
                print(f"[RUN] {run_id}: {len(rows)} windows, {len(measured_requests)} completed, {finish['skipped']} skipped")
                return len(rows)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=10)
                # A timed-out/aborted benchmark must never leave an injected
                # backend outage active for subsequent experiments.
                failure_url = config.get("failure_backend_url")
                if failure_url:
                    try:
                        self.client.post(failure_url.rstrip("/") + "/benchmark/failure",
                                         json={"enabled": False}, timeout=3.0)
                    except Exception as exc:
                        print(f"[WARN] Could not clear injected backend failure: {exc}")

    def _is_complete_run_group(self, rows, scenario):
        """Return True when a previously written run contains every expected measurement window.

        Drain windows are intentionally ignored because their count depends on how long
        outstanding requests take to finish. A run is considered complete only when
        every configured measurement phase has exactly the expected number of windows.
        """
        if not rows:
            return False

        expected = {}
        for phase in phases_for(scenario, self.args.duration):
            expected[phase["name"]] = expected.get(phase["name"], 0) + math.ceil(phase["duration"])

        observed = {}
        for row in rows:
            phase = row.get("phase", "")
            if phase == "drain":
                continue
            observed[phase] = observed.get(phase, 0) + 1
        if observed != expected:
            return False

        # Count and window integrity matter as much as window count. A partially
        # written CSV can have every phase represented but contain duplicate,
        # missing, or truncated records and must not be skipped by --resume.
        try:
            indices = [int(row["sample_index"]) for row in rows]
            if sorted(indices) != list(range(1, len(rows) + 1)):
                return False
            expected_phases = {phase["name"]: phase for phase in phases_for(scenario, self.args.duration)}
            for phase_name, phase in expected_phases.items():
                phase_rows = [r for r in rows if r.get("phase") == phase_name]
                if not math.isclose(sum(float(r["window_sec"]) for r in phase_rows),
                                    phase["duration"], rel_tol=0, abs_tol=1e-3):
                    return False
                if any(not math.isclose(float(r["target_rps"]), phase["rps"], rel_tol=0, abs_tol=1e-3)
                       for r in phase_rows):
                    return False
            for row in rows:
                if (int(row["n_planned"]) != int(row["n_sent"]) + int(row["n_skipped"])
                        or int(row["n_sent"]) != int(row["n_success"]) + int(row["n_failed"]) + int(row["n_unresolved"])
                        or int(row["n_completed"]) != int(row["n_success"]) + int(row["n_failed"])):
                    return False
        except (KeyError, ValueError, TypeError):
            return False
        return True

    def completed_run_keys(self, scenarios):
        """Read the existing CSV and return completed logical run keys.

        Key format:
            (scenario_id, architecture, architecture_variant, repeat_index)

        A different benchmark_id after restarting is fine: --resume treats the output
        CSV itself as the checkpoint.
        """
        if not self.args.resume or not self.out.exists() or self.out.stat().st_size == 0:
            return set()

        scenario_map = {s["id"]: s for s in scenarios}
        by_run_id = {}

        with self.out.open(newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)
            if reader.fieldnames != CSV_COLUMNS:
                raise ValueError("Cannot resume: existing CSV schema is incompatible.")
            for row in reader:
                run_id = (row.get("run_id") or "").lstrip("\ufeff")
                if run_id:
                    by_run_id.setdefault(run_id, []).append(row)

        complete = set()
        incomplete = []

        for run_id, run_rows in by_run_id.items():
            first = run_rows[0]
            scenario_id = first.get("scenario_id", "")
            scenario = scenario_map.get(scenario_id)
            if scenario is None:
                # Rows belonging to scenarios not selected in this invocation are left untouched.
                continue

            try:
                repeat_index = int(first.get("repeat_index", ""))
            except (TypeError, ValueError):
                incomplete.append(run_id)
                continue

            key = (
                scenario_id,
                first.get("architecture", ""),
                first.get("architecture_variant", ""),
                repeat_index,
            )

            if self._is_complete_run_group(run_rows, scenario):
                complete.add(key)
            else:
                incomplete.append(run_id)

        print(f"[RESUME] Existing CSV: {len(by_run_id)} run_id(s), "
              f"{len(complete)} complete logical run(s).")
        if incomplete:
            raise RuntimeError(
                f"Cannot safely --resume: {len(incomplete)} incomplete run_id(s) "
                f"({', '.join(incomplete[:5])}). Append-only reruns would double-count "
                "these runs in evaluation. Keep the CSV intact and choose a fresh "
                "--output, or manually repair the incomplete runs before resuming."
            )
        return complete

    def close(self):
        try:
            state = self._initial_gateway_state
            if state and state.get("algorithm"):
                try:
                    self.post_gateway("/algorithm/" + state["algorithm"])
                except Exception as exc:
                    print(f"[WARN] Could not restore gateway algorithm: {exc}")
                if state.get("policy_enabled") is not None:
                    try:
                        self.post_gateway("/policy/auto", json={"enabled": bool(state["policy_enabled"])})
                    except Exception as exc:
                        print(f"[WARN] Could not restore gateway auto policy: {exc}")
        finally:
            self.client.close()


def main():
    parser = argparse.ArgumentParser(
        description="Sequential load-balancer benchmark: RR -> R -> LC -> LRT -> WRR -> NginX -> HAProxy -> ALB-MTT"
    )
    parser.add_argument("--scenarios-file", "-f", type=Path, default=DEFAULT_SCENARIOS_PATH)
    parser.add_argument("--output", "-o", type=Path, default=DEFAULT_OUTPUT_PATH)
    parser.add_argument("--gateway-url", "-g", default=os.getenv("BASIC_URL", DEFAULT_URLS["basic"]))
    parser.add_argument("--nginx-url", default=os.getenv("NGINX_URL", DEFAULT_URLS["nginx"]))
    parser.add_argument("--haproxy-url", default=os.getenv("HAPROXY_URL", DEFAULT_URLS["haproxy"]))
    parser.add_argument("--ai-url", default=os.getenv("AI_URL", ""), help=argparse.SUPPRESS)
    for sid, port in zip("abc", (8001, 8002, 8003)):
        parser.add_argument(f"--backend-{sid}-url", default=os.getenv(f"BACKEND_{sid.upper()}_URL", f"http://127.0.0.1:{port}"))
    parser.add_argument("--scenario", "-s", help="Comma-separated scenario IDs")
    parser.add_argument("--architecture", "-a", default="all", choices=["basic", "nginx", "haproxy", "all"],
                        help="Optional filter; default runs all eight baselines in scenario-file order")
    parser.add_argument("--limit", "-n", type=int, help="Run only the first N selected scenarios")
    parser.add_argument("--repeat", "-r", type=int)
    parser.add_argument("--duration", "-d", type=float,
                        help="Override duration per steady/burst/ramp phase (ramp step duration too)")
    parser.add_argument("--warmup", "-w", type=float)
    parser.add_argument("--cooldown", "-c", type=float)
    parser.add_argument("--max-pending", type=int, default=250)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true",
                        help="Skip completed scenario/baseline/repeat groups in an existing CSV")
    args = parser.parse_args()

    defaults, scenarios = parse_scenarios(args.scenarios_file)
    if not scenarios:
        raise ValueError(f"No scenarios found in {args.scenarios_file}")

    # Enforce canonical ordering rather than trusting arbitrary file ordering.
    # Within each baseline, enforce Low -> Medium -> High -> Burst -> Ramp-up.
    baseline_rank = {name: i for i, name in enumerate(BASELINE_ORDER)}
    workload_rank = {name: i for i, name in enumerate(WORKLOAD_ORDER)}
    seen_ids = set()
    for s in scenarios:
        sid = s.get("id", "")
        if not sid or sid in seen_ids:
            raise ValueError(f"Missing or duplicate scenario id: {sid!r}")
        seen_ids.add(sid)
        if s.get("failure_after_seconds") is not None:
            if float(s["failure_after_seconds"]) < 0:
                raise ValueError(f"Scenario {sid}: failure_after_seconds must be >= 0")
            failure_duration = float(s.get("failure_duration_seconds", 5.0))
            if not 0 < failure_duration <= 3600:
                raise ValueError(f"Scenario {sid}: failure_duration_seconds must be in (0, 3600]")
            backend_id = str(s.get("failure_backend", "A")).upper()
            if backend_id not in {"A", "B", "C"}:
                raise ValueError(f"Scenario {sid}: failure_backend must be A, B, or C")
        baseline = s.get("baseline")
        workload = s.get("workload")
        if baseline not in BASELINE_ARCH:
            raise ValueError(f"Unknown baseline {baseline!r} in scenario {sid}")
        if workload not in workload_rank:
            raise ValueError(f"Unknown workload {workload!r} in scenario {sid}; expected {WORKLOAD_ORDER}")
        expected_arch = BASELINE_ARCH[baseline]
        if s.get("architecture") != expected_arch:
            raise ValueError(f"Scenario {sid}: baseline {baseline} requires architecture={expected_arch}")
        if baseline in ("NginX", "HAProxy") and s.get("pattern") not in ("steady", "burst", "ramp"):
            raise ValueError(f"Unsupported pattern for {baseline}: {s.get('pattern')}")
        if int(args.repeat if args.repeat is not None else s.get("repeat", defaults.get("repeat", 1))) < 1:
            raise ValueError(f"Repeat must be >=1 for scenario {sid}")
        for k in ("warmup", "cooldown"):
            v = float(getattr(args, k) if getattr(args, k) is not None else s.get(k, defaults.get(k, 0)))
            if not math.isfinite(v) or v < 0 or v > 3600:
                raise ValueError(f"Invalid {k} in {sid}: {v}")
        phases_for(s, args.duration)

    # Tách ma trận benchmark thông thường và các scenario failure injection.
    failure_scenarios = [
        s for s in scenarios
        if str(s.get("failure_injection", "false")).lower() == "true"
    ]

    normal_scenarios = [
        s for s in scenarios
        if str(s.get("failure_injection", "false")).lower() != "true"
    ]

    # Ma trận thông thường vẫn phải có đúng 8 baseline x 5 workload.
    expected_order = sorted(
        normal_scenarios,
        key=lambda s: (
            baseline_rank[s["baseline"]],
            workload_rank[s["workload"]],
        ),
    )

    actual_keys = [
        (s["baseline"], s["workload"])
        for s in normal_scenarios
    ]

    expected_keys = [
        (s["baseline"], s["workload"])
        for s in expected_order
    ]

    if actual_keys != expected_keys:
        raise ValueError(
            "Scenario order is incorrect. Required order is each baseline in "
            f"{BASELINE_ORDER}, each with {WORKLOAD_ORDER}. "
            "Reorder scenarios.txt."
        )

    expected_count = len(BASELINE_ORDER) * len(WORKLOAD_ORDER)

    if len(normal_scenarios) != expected_count:
        raise ValueError(
            f"Expected {expected_count} normal scenarios "
            f"(8 baselines x 5 workloads), "
            f"found {len(normal_scenarios)}"
        )

    for baseline in BASELINE_ORDER:
        got = [
            s["workload"]
            for s in normal_scenarios
            if s["baseline"] == baseline
        ]

        if got != WORKLOAD_ORDER:
            raise ValueError(
                f"{baseline} workload order is {got}; expected {WORKLOAD_ORDER}"
            )

    # Kiểm tra riêng các scenario failure injection.
    for scenario in failure_scenarios:
        sid = scenario["id"]

        if scenario.get("failure_after_seconds") is None:
            raise ValueError(
                f"Failure scenario {sid} requires failure_after_seconds"
            )

        if scenario.get("failure_duration_seconds") is None:
            raise ValueError(
                f"Failure scenario {sid} requires failure_duration_seconds"
            )

        if str(scenario.get("failure_backend", "A")).upper() not in {"A", "B", "C"}:
            raise ValueError(
                f"Failure scenario {sid}: failure_backend must be A, B, or C"
            )

        if scenario.get("pattern") not in {"steady", "burst", "ramp"}:
            raise ValueError(
                f"Failure scenario {sid}: unsupported pattern"
            )

    print(
        f"[VALIDATION] {len(normal_scenarios)} normal scenarios, "
        f"{len(failure_scenarios)} failure scenarios"
    )

    selected_ids = {v.strip() for v in args.scenario.split(",")} if args.scenario else None
    candidates = [s for s in scenarios
                  if (selected_ids is None or s["id"] in selected_ids)
                  and (args.architecture == "all" or s["architecture"] == args.architecture)]
    if selected_ids is not None:
        unknown = selected_ids - seen_ids
        if unknown:
            raise ValueError(f"Unknown scenario IDs: {sorted(unknown)}")
    if args.limit is not None:
        if args.limit < 1:
            raise ValueError("--limit must be positive")
        candidates = candidates[:args.limit]
    if not candidates:
        print("No matching scenarios")
        return
    if args.max_pending < 1 or args.max_pending > 5000:
        raise ValueError("--max-pending must be 1..5000")
    if args.ai_url:
        raise ValueError("AI architecture is outside this benchmark matrix; do not pass --ai-url")

    print(f"[PLAN] {len(candidates)} scenario(s); canonical baseline/workload order:")
    for s in candidates:
        print(f"  {s['baseline']:8s} -> {s['workload']:7s} | {s['id']} | "
              f"{s['pattern']} | {len(phases_for(s, args.duration))} phase(s)")
    if args.dry_run:
        return

    runner = Runner(args)
    total_rows = 0
    try:
        completed = runner.completed_run_keys(candidates)
        jobs = []
        for s in candidates:
            arch = s["architecture"]
            variant = BASELINE_VARIANT[s["baseline"]]
            repeats = int(args.repeat if args.repeat is not None else s.get("repeat", defaults.get("repeat", 1)))
            algo = BASELINE_ALGORITHM.get(s["baseline"])
            for rep in range(1, repeats + 1):
                key = (s["id"], arch, variant, rep)
                jobs.append((s, arch, algo, rep, key))
        if args.resume:
            remaining = sum(job[4] not in completed for job in jobs)
            print(f"[RESUME] {len(jobs)} planned run(s), {len(jobs)-remaining} complete, {remaining} remaining")

        current_arch = None
        for s, arch, algo, rep, key in jobs:
            if args.resume and key in completed:
                print(f"[RESUME][SKIP] {s['baseline']} -> {s['workload']} repeat {rep}")
                continue
            if current_arch != arch:
                runner.ready(arch)
                current_arch = arch
            print(f"[ORDER] {s['baseline']} -> {s['workload']} -> repeat {rep}")
            phase_list = phases_for(s, args.duration)
            rows = runner.execute(
                s, arch, algo, rep,
                int(s.get("seed", defaults.get("seed", 42))),
                phase_list
            )
            total_rows += rows
            cooldown = float(args.cooldown if args.cooldown is not None
                             else s.get("cooldown", defaults.get("cooldown", 0)))
            if cooldown:
                time.sleep(cooldown)
        print(f"[COMPLETE] {total_rows} CSV row(s) appended to {args.output}")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
