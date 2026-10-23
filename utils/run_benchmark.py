"""Independent, multi-architecture benchmark for the Cloud_AI project.

Original 57-column CSV schema and scenarios.txt are preserved. Traffic is
sent by utils.load_generator in another process directly to the selected
architecture; backend metrics are sampled directly from A/B/C, never inferred
from Basic Gateway's request counters for Nginx/HAProxy.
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
    # Uses the project's existing adaptive RR/LCS policy. This does not invent
    # a separate algorithm implementation; it labels that implemented baseline ALB-MTT.
    "ALB-MTT": "adaptive_rr_lcs",
}
BASELINE_VARIANT = {
    "RR": "RR", "R": "R", "LC": "LC", "LRT": "LRT", "WRR": "WRR",
    "NginX": "NginX", "HAProxy": "HAProxy", "ALB-MTT": "ALB-MTT",
}
WORKLOAD_ORDER = ["Low", "Medium", "High", "Burst", "Ramp-up"]
BASIC_ALGORITHMS = ["round_robin", "random", "least_connections", "least_response_time", "weighted_round_robin", "adaptive_rr_lcs", "hybrid_rr_lcs"]
CSV_COLUMNS = """benchmark_id scenario_id run_id repeat_index seed timestamp_utc sample_index window_sec architecture architecture_variant controller_policy model_name model_version workload pattern phase target_rps actual_rps throughput_rps total_requests success_requests failed_requests error_rate_pct avg_latency_ms p50_latency_ms p95_latency_ms p99_latency_ms gateway_overhead_ms server_a_rps server_a_cpu_pct server_a_ram_pct server_a_active_requests server_a_avg_processing_ms server_a_request_count server_a_error_count server_b_rps server_b_cpu_pct server_b_ram_pct server_b_active_requests server_b_avg_processing_ms server_b_request_count server_b_error_count server_c_rps server_c_cpu_pct server_c_ram_pct server_c_active_requests server_c_avg_processing_ms server_c_request_count server_c_error_count system_cpu_avg_pct system_ram_avg_pct request_imbalance_pct sla_p95_limit_ms sla_error_limit_pct sla_pass selected_action notes""".split()
assert len(CSV_COLUMNS) == 57

DEFAULT_URLS = {
    "basic": "http://127.0.0.1:8000",
    "nginx": "http://127.0.0.1:18080",
    "haproxy": "http://127.0.0.1:18081",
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
                     "recovery_duration", "sla_p95_limit_ms", "sla_error_limit_pct"):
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
            if self.out.resolve() == DEFAULT_OUTPUT_PATH.resolve() and not self.args.resume:
                raise ValueError("Default CSV already exists; use --resume to continue it, or choose another --output path.")
        else:
            with self.out.open("w", newline="", encoding="utf-8-sig") as file:
                csv.writer(file).writerow(CSV_COLUMNS)

    def post_gateway(self, path, **kwargs):
        response = self.client.post(self.urls["basic"] + path, **kwargs)
        response.raise_for_status()
        return response.json()

    def gateway_snapshot(self):
        response = self.client.get(self.urls["basic"] + "/metrics-json")
        response.raise_for_status()
        return response.json()

    def backend_snapshot(self):
        """Uniform source: process CPU/RAM/active counters of each backend."""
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
            if algo == "adaptive_rr_lcs":
                actual = self.post_gateway("/algorithm/round_robin")
                if actual.get("current_algorithm") != "round_robin":
                    raise RuntimeError(f"Could not set adaptive starting algorithm: {actual}")
                actual = self.post_gateway("/policy/auto", json={"enabled": True})
                if not actual.get("enabled"):
                    raise RuntimeError(f"Adaptive policy did not enable: {actual}")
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
                if int(metrics.get("active_requests", 0)):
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

    def row(self, s, arch, variant, run_id, repeat_idx, seed, idx, phase, a, b, events, samples, skipped):
        duration = b - a
        sent = [e for e in events if e["type"] == "request" and a <= e["sent_at"] < b and e["phase_sent"] != "warmup"]
        done = [e for e in events if e["type"] == "request" and a <= e["completed_at"] < b and e["phase_sent"] != "warmup"]
        success = [e for e in done if e["ok"]]
        failed = len(done) - len(success)
        # Latency percentiles are calculated only from successful requests.
        lat = [e["latency_ms"] for e in success]
        snap = self.metric_at(samples, b)
        row = {key: "" for key in CSV_COLUMNS}
        row.update(benchmark_id=self.batch_id, scenario_id=s["id"], run_id=run_id,
                   repeat_index=repeat_idx, seed=seed, timestamp_utc=iso(b), sample_index=idx,
                   window_sec=round(duration, 6), architecture=arch, architecture_variant=variant,
                   workload=s["workload"], pattern=s["pattern"], phase=phase["name"],
                   target_rps=phase["target_rps"], actual_rps=round(len(sent)/duration, 3),
                   throughput_rps=round(len(success)/duration, 3), total_requests=len(done),
                   success_requests=len(success), failed_requests=failed,
                   error_rate_pct=round(failed/len(done)*100, 4) if done else "",
                   avg_latency_ms=round(statistics.fmean(lat), 2) if lat else "",
                   p50_latency_ms=percentile(lat, .5), p95_latency_ms=percentile(lat, .95),
                   p99_latency_ms=percentile(lat, .99),
                   sla_p95_limit_ms=float(s.get("sla_p95_limit_ms", 300)),
                   sla_error_limit_pct=float(s.get("sla_error_limit_pct", 1)),
                   controller_policy=(
                       "active_connections_spread_v1" if s.get("baseline") == "ALB-MTT"
                       else "" 
                   ),
                   selected_action="", notes="")
        if s.get("baseline") == "ALB-MTT":
            actions = []
            algorithms = []
            for event in done:
                action = event.get("policy_action")
                if isinstance(action, dict):
                    label = action.get("action", "")
                    if label and label not in actions:
                        actions.append(label)
                selected = event.get("routing_algorithm", "")
                if selected and selected not in algorithms:
                    algorithms.append(selected)
            row["selected_action"] = ";".join(actions)
            if algorithms:
                row["notes"] = "algorithms=" + ",".join(algorithms)
        elif s.get("baseline") == "HYBRID":
            counts_by_strategy = {}
            for event in done:
                strategy = event.get("routing_strategy", "")
                if strategy:
                    counts_by_strategy[strategy] = counts_by_strategy.get(strategy, 0) + 1
            row["selected_action"] = ";".join(
                f"{name}={count}" for name, count in sorted(counts_by_strategy.items())
            )
            row["notes"] = "routing_strategy_counts=" + row["selected_action"]
        # Measured client-end-to-end latency cannot isolate proxy/gateway overhead.
        # Per-backend RPS is based on successfully identified completed responses.
        counts = []
        cpu, ram = [], []
        for sid in "ABC":
            info = snap.get(sid, {})
            prefix = f"server_{sid.lower()}_"
            count = sum(e.get("server_id") == sid for e in success)
            counts.append(count)
            row[prefix + "rps"] = round(count / duration, 3)
            mapping = {"cpu_pct": "cpu_percent", "ram_pct": "ram_percent",
                       "active_requests": "active_requests", "avg_processing_ms": "avg_processing_time_ms",
                       "request_count": "request_count", "error_count": "error_count"}
            for key, source in mapping.items():
                value = info.get(source)
                row[prefix + key] = value if value is not None else ""
            if row[prefix + "cpu_pct"] != "":
                cpu.append(float(row[prefix + "cpu_pct"]))
            if row[prefix + "ram_pct"] != "":
                ram.append(float(row[prefix + "ram_pct"]))
        row["system_cpu_avg_pct"] = round(statistics.fmean(cpu), 3) if len(cpu) == 3 else ""
        row["system_ram_avg_pct"] = round(statistics.fmean(ram), 3) if len(ram) == 3 else ""
        row["request_imbalance_pct"] = round((max(counts)-min(counts))/(sum(counts)/3)*100, 2) if sum(counts) else ""
        if done and lat:
            row["sla_pass"] = str(row["p95_latency_ms"] <= row["sla_p95_limit_ms"] and
                                  row["error_rate_pct"] <= row["sla_error_limit_pct"]).lower()
        else:
            row["sla_pass"] = "false" if sent else ""
        notes = []
        if skipped:
            notes.append(f"generator_skipped_slots={skipped} (see run log)")
        if not snap or any(sid not in snap for sid in "ABC"):
            notes.append("invalid experiment window: missing backend metrics")
            row["sla_pass"] = "false"
        if any(e.get("server_id") not in ("A", "B", "C") for e in success):
            notes.append("invalid experiment window: success without backend ID")
            row["sla_pass"] = "false"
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
                      "max_pending": self.args.max_pending}
            config_file, events_file = folder / "config.json", folder / "events.jsonl"
            config_file.write_text(json.dumps(config), encoding="utf-8")
            cmd = [sys.executable, "-m", "utils.load_generator", "--config", str(config_file), "--events", str(events_file)]
            proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            samples = []
            deadline = time.monotonic() + sum(p["duration"] for p in schedule) + 90.
            try:
                while proc.poll() is None:
                    if time.monotonic() > deadline:
                        proc.kill()
                        raise RuntimeError("Load generator exceeded deadline")
                    try:
                        samples.append((time.time(), self.backend_snapshot()))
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
                if any(not e.get("server_id") in "ABC" for e in measured_requests if e["ok"]):
                    raise RuntimeError("Successful responses missing backend identity")
                if not samples:
                    raise RuntimeError("No backend metric samples")
                rows, idx = [], 1

                # Build a contiguous measurement timeline.
                #
                # The load generator may introduce a tiny scheduling gap between two
                # consecutive phases (especially in long ramp/wave scenarios).  The
                # old code used started_at + configured duration for every phase, so
                # requests completing inside such inter-phase gaps were not assigned
                # to any CSV window and triggered "Lost request accounting".
                #
                # For every phase except the last one, use the next phase's actual
                # started_at as the current phase's effective end. This makes adjacent
                # measurement windows contiguous without overlapping them.
                for phase_idx, ph in enumerate(phases):
                    start = ph["started_at"]
                    if phase_idx + 1 < len(phases):
                        end = phases[phase_idx + 1]["started_at"]
                    else:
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

                last_end = phases[-1]["started_at"] + phases[-1]["duration"]
                latest = max((e["completed_at"] for e in measured_requests), default=last_end)
                for w in range(math.ceil(max(0, latest-last_end))):
                    a = last_end + w
                    rows.append(self.row(s, arch, variant, run_id, rep, seed, idx,
                                         {"name": "drain", "target_rps": 0}, a, a+1, events, samples, finish["skipped"]))
                    idx += 1
                accounted = sum(int(r["total_requests"]) for r in rows)
                if accounted != len(measured_requests):
                    # Give enough timing information to diagnose any genuinely
                    # unaccounted request instead of failing with only two counts.
                    first_start = phases[0]["started_at"]
                    covered_last_end = max(
                        last_end,
                        max(
                            (e["completed_at"] for e in measured_requests),
                            default=last_end
                        )
                    )
                    outside = [
                        e for e in measured_requests
                        if e.get("completed_at") is None
                        or e["completed_at"] < first_start
                        or e["completed_at"] >= covered_last_end + 1e-9
                    ]
                    raise RuntimeError(
                        "Lost request accounting after contiguous-window repair: "
                        f"completed {accounted}/{len(measured_requests)}; "
                        f"outside_timeline={len(outside)}"
                    )
                if finish["skipped"]:
                    print(f"[WARN] {finish['skipped']} missed scheduling slots; actual load below target")
                if any("invalid experiment window" in r["notes"] for r in rows):
                    print("[WARN] Some metric windows invalid; inspect notes column")
                with self.out.open("a", newline="", encoding="utf-8-sig") as file:
                    csv.DictWriter(file, fieldnames=CSV_COLUMNS).writerows(rows)
                print(f"[RUN] {run_id}: {len(rows)} windows, {len(measured_requests)} completed, {finish['skipped']} skipped")
                return len(rows)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.communicate(timeout=10)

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

        return observed == expected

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
                run_id = row.get("run_id", "")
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
            print(f"[RESUME][WARN] {len(incomplete)} incomplete run_id(s) detected. "
                  "They are NOT considered complete and will be rerun.")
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

    expected_order = sorted(
        scenarios,
        key=lambda s: (baseline_rank[s["baseline"]], workload_rank[s["workload"]])
    )
    # File order must match the requested experiment order, so the plan is explicit.
    actual_keys = [(s["baseline"], s["workload"]) for s in scenarios]
    expected_keys = [(s["baseline"], s["workload"]) for s in expected_order]
    if actual_keys != expected_keys:
        raise ValueError(
            "Scenario order is incorrect. Required order is each baseline in "
            f"{BASELINE_ORDER}, each with {WORKLOAD_ORDER}. Reorder scenarios.txt."
        )
    if len(scenarios) != len(BASELINE_ORDER) * len(WORKLOAD_ORDER):
        raise ValueError(
            f"Expected {len(BASELINE_ORDER) * len(WORKLOAD_ORDER)} scenarios "
            f"(8 baselines x 5 workloads), found {len(scenarios)}"
        )
    for baseline in BASELINE_ORDER:
        got = [s["workload"] for s in scenarios if s["baseline"] == baseline]
        if got != WORKLOAD_ORDER:
            raise ValueError(f"{baseline} workload order is {got}; expected {WORKLOAD_ORDER}")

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
