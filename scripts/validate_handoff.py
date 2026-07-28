#!/usr/bin/env python3
"""Validate pred.csv and impact.csv as one hand-off pair."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.contracts import validate_handoff  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("pred_csv")
    parser.add_argument("impact_csv")
    parser.add_argument(
        "--station-master",
        default=str(
            Path(__file__).resolve().parents[1]
            / "data/processed/station_master.csv"
        ),
        help="station master used to reject unknown station IDs",
    )
    args = parser.parse_args()
    row_count = validate_handoff(
        args.pred_csv,
        args.impact_csv,
        station_master=args.station_master,
    )
    print(f"handoff pair is valid ({row_count} shared stations)")


if __name__ == "__main__":
    main()
