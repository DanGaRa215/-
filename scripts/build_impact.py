#!/usr/bin/env python3
"""Build the primary impact.csv and the separate PCA sensitivity result."""

from __future__ import annotations

import argparse
import csv
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.contracts import validate_csv  # noqa: E402
from station_collapse.impact import (  # noqa: E402
    IMPACT_INPUT_COLUMNS,
    build_impact_scores,
    write_impact_csv,
)


def _read_csv(path: str | Path) -> tuple[tuple[str, ...], list[dict[str, str]]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        fieldnames = tuple(reader.fieldnames or ())
        return fieldnames, list(reader)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stations", required=True)
    parser.add_argument("--indicators", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--pca-output", required=True)
    args = parser.parse_args()

    output = Path(args.output)
    pca_output = Path(args.pca_output)
    if output.resolve() == pca_output.resolve():
        raise ValueError("--output and --pca-output must be different files")
    for path in (output, pca_output):
        if path.exists():
            raise FileExistsError(
                f"{path} already exists; move it explicitly before regenerating"
            )

    station_fields, station_rows = _read_csv(args.stations)
    if "station_id" not in station_fields:
        raise ValueError("station master must contain station_id")
    station_ids = [row["station_id"] for row in station_rows]

    indicator_fields, indicator_rows = _read_csv(args.indicators)
    if indicator_fields != IMPACT_INPUT_COLUMNS:
        raise ValueError(
            f"indicator columns must be exactly {IMPACT_INPUT_COLUMNS}; "
            f"got {indicator_fields}"
        )

    result = build_impact_scores(indicator_rows, expected_station_ids=station_ids)
    token = uuid.uuid4().hex
    primary_temporary = output.with_name(f".{output.name}.{token}.tmp")
    pca_temporary = pca_output.with_name(f".{pca_output.name}.{token}.tmp")
    try:
        primary_count = write_impact_csv(result.simple_rows, primary_temporary)
        pca_count = write_impact_csv(result.pca_rows, pca_temporary)
        validate_csv(primary_temporary, "impact", station_master=args.stations)
        validate_csv(pca_temporary, "impact", station_master=args.stations)
        os.replace(primary_temporary, output)
        os.replace(pca_temporary, pca_output)
    finally:
        primary_temporary.unlink(missing_ok=True)
        pca_temporary.unlink(missing_ok=True)
    print(
        f"wrote {primary_count} primary rows to {output} and "
        f"{pca_count} non-negative PCA sensitivity rows to {pca_output}; "
        f"loadings(life,disaster,logistics)={result.pca_loadings}; "
        f"explained_variance_ratio={result.pca_explained_variance_ratio:.6f}"
    )


if __name__ == "__main__":
    main()
