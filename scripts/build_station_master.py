#!/usr/bin/env python3
"""Build station_master.csv from extracted N02 and N03 GeoJSON files."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.station_master import (  # noqa: E402
    build_station_master,
    write_station_master,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stations", required=True, help="N02 Station GeoJSON")
    parser.add_argument(
        "--boundaries",
        required=True,
        nargs="+",
        help="N03 administrative-area GeoJSON files",
    )
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--id-registry",
        help=(
            "existing station_master.csv whose IDs must be preserved; "
            "new stations receive IDs after its maximum"
        ),
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    rows = build_station_master(args.stations, args.boundaries, args.id_registry)
    write_station_master(rows, args.output)
    print(f"wrote {len(rows)} stations to {args.output}")


if __name__ == "__main__":
    main()
