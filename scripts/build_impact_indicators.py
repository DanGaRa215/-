#!/usr/bin/env python3
"""Build real station-level impact indicators and audit evidence."""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.impact import IMPACT_INPUT_COLUMNS  # noqa: E402
from station_collapse.impact_data import (  # noqa: E402
    AUDIT_COLUMNS,
    build_impact_indicators,
    write_audit_csv,
    write_indicator_csv,
    write_metrics_json,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stations", required=True)
    parser.add_argument("--raw-directory", required=True)
    parser.add_argument("--reference-directory", default="data/reference")
    parser.add_argument("--cache-directory", default="data/interim/impact")
    parser.add_argument(
        "--source-lock", default="data/reference/impact_source_lock.json"
    )
    parser.add_argument("--output", required=True)
    parser.add_argument("--audit-output", required=True)
    parser.add_argument("--metrics-output", required=True)
    args = parser.parse_args()

    destinations = tuple(
        Path(path) for path in (args.output, args.audit_output, args.metrics_output)
    )
    resolved = [path.resolve() for path in destinations]
    if len(set(resolved)) != len(resolved):
        raise ValueError("output, audit output, and metrics output must be different")
    for path in destinations:
        if path.exists():
            raise FileExistsError(
                f"{path} already exists; move it explicitly before regenerating"
            )
        path.parent.mkdir(parents=True, exist_ok=True)

    result = build_impact_indicators(
        args.stations,
        args.raw_directory,
        reference_directory=args.reference_directory,
        cache_directory=args.cache_directory,
        source_lock_path=args.source_lock,
    )
    token = uuid.uuid4().hex
    temporary_paths = tuple(
        path.with_name(f".{path.name}.{token}.tmp") for path in destinations
    )
    try:
        count = write_indicator_csv(temporary_paths[0], result.indicator_rows)
        write_audit_csv(temporary_paths[1], result.audit_rows)
        write_metrics_json(temporary_paths[2], result.metrics)
        with temporary_paths[0].open(encoding="utf-8", newline="") as source:
            indicator_reader = csv.DictReader(source)
            if tuple(indicator_reader.fieldnames or ()) != IMPACT_INPUT_COLUMNS or len(
                list(indicator_reader)
            ) != count:
                raise ValueError("temporary indicator output failed validation")
        with temporary_paths[1].open(encoding="utf-8", newline="") as source:
            audit_reader = csv.DictReader(source)
            if tuple(audit_reader.fieldnames or ()) != AUDIT_COLUMNS or len(
                list(audit_reader)
            ) != count:
                raise ValueError("temporary audit output failed validation")
        with temporary_paths[2].open(encoding="utf-8") as source:
            metrics = json.load(source)
            if metrics.get("station_count") != count:
                raise ValueError("temporary metrics output failed validation")
        for temporary, destination in zip(temporary_paths, destinations):
            os.replace(temporary, destination)
    finally:
        for path in temporary_paths:
            path.unlink(missing_ok=True)
    print(
        f"wrote {count} complete station indicators to {args.output}; "
        f"audit={args.audit_output}; metrics={args.metrics_output}"
    )


if __name__ == "__main__":
    main()
