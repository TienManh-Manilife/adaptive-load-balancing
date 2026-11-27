#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Check and repair CSV-derived metrics using utils/run_benchmark.py formulas.


python -m utils.check_metrics



Coordinates are 1-based CSV records (header = row 1), not physical text lines.
Only deterministically reconstructible fields are repaired. CPU/RAM system
means allow the rounding uncertainty of the stored per-backend means.
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import os
import shutil
import statistics
import tempfile
from collections import Counter
from pathlib import Path

DEFAULT_CSV = Path('results/benchmark/results_benchmark.csv')
BACKENDS = ('a', 'b', 'c')
NA = {'', 'n/a', 'na', 'none', 'null', 'nan'}
SECONDARY = (
    'actual_rps', 'throughput_rps', 'total_requests', 'success_requests',
    'failed_requests', 'error_rate_pct',
    *(f'server_{b}_{m}' for b in BACKENDS for m in ('rps', 'request_share_pct')),
    'system_cpu_avg_pct', 'system_ram_avg_pct',
    'request_imbalance_pct', 'load_imbalance_cv',
    'n_completed', 'n_unresolved', 'n_skipped',
    'completion_rate_pct', 'success_rate_pct', 'unresolved_rate_pct',
    'n_sla_evaluated', 'sla_pass_rate_pct', 'sla_pass',
)
PRIMARY_REQUIRED = (
    'window_sec', 'n_backend', 'n_sent', 'n_planned', 'n_success', 'n_failed',
    'n_sla_pass', 'p95_latency_ms', 'sla_p95_limit_ms', 'sla_error_limit_pct',
    *(f'server_{b}_{m}' for b in BACKENDS for m in ('request_count', 'cpu_pct', 'ram_pct')),
)


def missing(value: str) -> bool:
    return value.strip().lower() in NA


def numeric(value: str, name: str, optional: bool = False) -> float | None:
    if optional and missing(value):
        return None
    try:
        x = float(value)
    except ValueError as exc:
        raise ValueError(f'{name}: invalid primary value {value!r}') from exc
    if not math.isfinite(x) or x < 0:
        raise ValueError(f'{name}: invalid primary value {value!r}')
    return x


def count(row: dict[str, str], name: str) -> int:
    x = numeric(row[name], name)
    if not x.is_integer():
        raise ValueError(f'{name}: expected nonnegative integer, got {row[name]!r}')
    return int(x)


def ratio(n: int, d: int, digits: int) -> float | str:
    return round(n / d * 100, digits) if d else 'N/A'


def expected_metrics(row: dict[str, str]) -> dict[str, int | float | str]:
    # Independent observations: slots sent/planned, completed success/failure,
    # SLA-passing request count, backend counts and telemetry, stored P95.
    planned = count(row, 'n_planned')
    sent = count(row, 'n_sent')
    success = count(row, 'n_success')
    failed = count(row, 'n_failed')
    sla_count = count(row, 'n_sla_pass')
    completed = success + failed
    if not (sla_count <= success <= completed <= sent <= planned):
        raise ValueError('contradictory primary counts; cannot safely repair')
    if count(row, 'n_backend') != len(BACKENDS):
        raise ValueError('this benchmark schema requires exactly 3 backends')
    duration = numeric(row['window_sec'], 'window_sec')
    if duration <= 0:
        raise ValueError('window_sec must be positive')
    unresolved = sent - completed
    p95 = numeric(row['p95_latency_ms'], 'p95_latency_ms', optional=True)
    p95_limit = numeric(row['sla_p95_limit_ms'], 'sla_p95_limit_ms')
    error_limit = numeric(row['sla_error_limit_pct'], 'sla_error_limit_pct')
    out = {
        'actual_rps': round(sent / duration, 3),
        'throughput_rps': round(success / duration, 3),
        'total_requests': completed, 'success_requests': success,
        'failed_requests': failed, 'error_rate_pct': ratio(failed, sent, 4),
        'n_completed': completed, 'n_unresolved': unresolved,
        'n_skipped': planned - sent,
        'completion_rate_pct': ratio(completed, sent, 4),
        'success_rate_pct': ratio(success, sent, 4),
        'unresolved_rate_pct': ratio(unresolved, sent, 4),
        'n_sla_evaluated': sent, 'sla_pass_rate_pct': ratio(sla_count, sent, 4),
        'sla_pass': (str(p95 is not None and p95 <= p95_limit and
                         failed / sent * 100 <= error_limit and unresolved == 0).lower()
                     if sent else 'N/A'),
    }
    routed = [count(row, f'server_{b}_request_count') for b in BACKENDS]
    total = sum(routed)
    for b, n in zip(BACKENDS, routed):
        out[f'server_{b}_rps'] = round(n / duration, 3)
        out[f'server_{b}_request_share_pct'] = ratio(n, total, 4)
    out['request_imbalance_pct'] = ratio(max(routed) - min(routed), total, 3)
    out['load_imbalance_cv'] = (round(statistics.pstdev(routed) / statistics.fmean(routed), 6)
                               if total else 'N/A')
    for field in ('cpu_pct', 'ram_pct'):
        values = [numeric(row[f'server_{b}_{field}'], f'server_{b}_{field}', optional=True)
                  for b in BACKENDS]
        valid = [v for v in values if v is not None]
        metric = 'system_' + field.replace('_pct', '_avg_pct')
        out[metric] = round(statistics.fmean(valid), 3) if valid else 'N/A'
    assert set(out) == set(SECONDARY)
    return out


def matches(old: str, new: int | float | str, name: str, row: dict[str, str]) -> bool:
    if isinstance(new, str):
        return missing(old) if new == 'N/A' else old.strip().lower() == new
    try:
        actual = float(old)
    except ValueError:
        return False
    if not math.isfinite(actual):
        return False
    # Source stores each backend mean and the overall mean to 3 decimals.
    # Differences <= .001 can be due solely to loss of precision.
    if name in ('system_cpu_avg_pct', 'system_ram_avg_pct'):
        tolerance = 0.001 + 1e-10
    elif name == 'actual_rps' or name == 'throughput_rps' or name.endswith('_rps'):
        # window_sec is saved to 6 decimals, rates to 3. Account for possible
        # rounding of the source window duration for fractional windows.
        # The original benchmark has exact 1-second windows.
        t = float(row['window_sec'])
        if t == 1.0:
            tolerance = 1e-9
        else:
            if t <= 0.0000005:
                raise ValueError('window duration too short to reconstruct rate safely')
            n = (count(row, 'n_sent') if name == 'actual_rps' else
                 count(row, 'n_success') if name == 'throughput_rps' else
                 count(row, name.removesuffix('_rps') + '_request_count'))
            low = round(n / (t + 0.0000005), 3)
            high = round(n / (t - 0.0000005), 3)
            return low - 1e-9 <= actual <= high + 1e-9
    else:
        tolerance = 1e-9
    return math.isclose(actual, new, rel_tol=0.0, abs_tol=tolerance)


def load_csv(path: Path) -> tuple[list[str], list[list[str]], str, str]:
    raw = path.read_bytes()
    encoding = 'utf-8-sig' if raw.startswith(b'\xef\xbb\xbf') else 'utf-8'
    newline = '\r\n' if b'\r\n' in raw else '\n'
    reader = csv.reader(io.StringIO(raw.decode(encoding), newline=''), strict=True)
    header = next(reader, [])
    if not header or len(set(header)) != len(header):
        raise ValueError('empty CSV header or duplicate column names')
    missing_columns = (set(SECONDARY) | set(PRIMARY_REQUIRED)) - set(header)
    if missing_columns:
        raise ValueError(f'missing columns: {sorted(missing_columns)}')
    rows = list(reader)
    for i, row in enumerate(rows, 2):
        if len(row) != len(header):
            raise ValueError(f'CSV record {i}: {len(row)} columns, expected {len(header)}')
    return header, rows, encoding, newline


def audit(header: list[str], rows: list[list[str]]) -> list[tuple[int, int, str, str, str]]:
    positions = {name: i for i, name in enumerate(header)}
    changes = []
    for r, cells in enumerate(rows, 2):
        row = dict(zip(header, cells))
        try:
            expected = expected_metrics(row)
            for name in sorted(SECONDARY, key=positions.get):
                c = positions[name]
                if not matches(cells[c], expected[name], name, row):
                    changes.append((r, c + 1, name, cells[c], str(expected[name])))
        except ValueError as exc:
            raise ValueError(f'CSV record {r}: {exc}') from exc
    return changes


def save_atomic(path: Path, header, rows, encoding, newline) -> Path:
    # Never overwrite an earlier backup. Replace the CSV only after successful
    # validation and writing; the backup contains the original bytes.
    backup = path.with_name(path.name + '.bak')
    i = 1
    while backup.exists():
        backup = path.with_name(path.name + f'.bak.{i}')
        i += 1
    shutil.copy2(path, backup)
    fd, temp = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding=encoding, newline='') as f:
            writer = csv.writer(f, lineterminator=newline)
            writer.writerow(header)
            writer.writerows(rows)
        shutil.copymode(path, temp)
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return backup


def main() -> None:
    parser = argparse.ArgumentParser(description='Audit and repair derived benchmark CSV metrics.')
    parser.add_argument('csv', nargs='?', type=Path, default=DEFAULT_CSV)
    parser.add_argument('--dry-run', action='store_true', help='check only; do not modify CSV')
    args = parser.parse_args()
    try:
        header, rows, encoding, newline = load_csv(args.csv)
        print(f'Secondary metrics ({len(SECONDARY)}):')
        for name in sorted(SECONDARY, key=header.index):
            print(f'  [{header.index(name) + 1}] {name}')
        changes = audit(header, rows)
        if not changes:
            print(f'PASS: {len(rows)} records, {len(rows)*len(SECONDARY)} secondary cells checked. CSV unchanged.')
            return
        print('\nDifferences (record, column):')
        for r, c, name, old, new in changes:
            print(f'({r}, {c}): {old or "<empty>"} -> {new} [{name}]')
        print(f'\n{len(changes)} inconsistent cells in {len({r for r, *_ in changes})} records.')
        for name, n in Counter(ch[2] for ch in changes).items():
            print(f'  {name}: {n}')
        if args.dry_run:
            print('DRY RUN: CSV unchanged.')
            return
        for r, c, name, old, new in changes:
            rows[r - 2][c - 1] = new
        if audit(header, rows):
            raise ValueError('post-repair validation failed; CSV unchanged')
        backup = save_atomic(args.csv, header, rows, encoding, newline)
        print(f'Backup: {backup}\nRepaired: {args.csv}')
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(1, f'ERROR: {exc}\n')


if __name__ == '__main__':
    main()
