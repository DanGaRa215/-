#!/usr/bin/env python3
"""Validate pred.csv or impact.csv before hand-off."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.contracts import validate_csv  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("contract", choices=("pred", "impact"))
    parser.add_argument("csv_path")
    parser.add_argument(
        "--station-master",
        default=str(
            Path(__file__).resolve().parents[1]
            / "data/processed/station_master.csv"
        ),
        help="station master used to reject unknown station IDs",
    )
    args = parser.parse_args()
    row_count = validate_csv(
        args.csv_path, args.contract, station_master=args.station_master
    )
    print(f"{args.csv_path}: valid {args.contract} contract ({row_count} rows)")


if __name__ == "__main__":
    main()
