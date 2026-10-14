"""Merge compatible benchmark window CSVs without duplicate run/window rows."""
from __future__ import annotations

import argparse
import csv
from pathlib import Path


def merge(inputs: list[Path], output: Path) -> int:
    output_resolved = output.resolve()
    if any(path.resolve() == output_resolved for path in inputs):
        raise ValueError("Output path must differ from every input path")

    fields: list[str] | None = None
    rows: list[dict[str, str]] = []
    seen_windows: set[tuple[str, str]] = set()
    for path in inputs:
        with path.open(newline="", encoding="utf-8-sig") as source:
            reader = csv.DictReader(source)
            if not reader.fieldnames or not {"run_id", "sample_index"}.issubset(reader.fieldnames):
                raise ValueError(f"{path}: missing CSV header, run_id, or sample_index column")
            if fields is None:
                fields = reader.fieldnames
            elif reader.fieldnames != fields:
                raise ValueError(f"{path}: CSV schema does not match earlier inputs")
            for row in reader:
                run_id = (row.get("run_id") or "").strip()
                if not run_id:
                    raise ValueError(f"{path}: found a row with empty run_id")
                window_key = (run_id, (row.get("sample_index") or "").strip())
                if not window_key[1]:
                    raise ValueError(f"{path}: found a row with empty sample_index")
                if window_key in seen_windows:
                    raise ValueError(f"Duplicate run/window row across inputs: {window_key}")
                seen_windows.add(window_key)
                rows.append(row)

    if not fields:
        raise ValueError("No input CSVs provided")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8-sig") as target:
        writer = csv.DictWriter(target, fieldnames=fields, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="Benchmark window CSV files with matching schemas")
    parser.add_argument("--output", "-o", required=True, type=Path, help="Merged CSV output path")
    args = parser.parse_args()
    count = merge(args.inputs, args.output)
    print(f"Merged {count} benchmark windows from {len(args.inputs)} files into {args.output}")


if __name__ == "__main__":
    main()
