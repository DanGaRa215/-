#!/usr/bin/env python3
"""Join point counts or values to stations at one or more radii."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.spatial import spatial_join  # noqa: E402


def _read_csv(path: str) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stations", required=True)
    parser.add_argument("--points", required=True)
    parser.add_argument("--radius-m", type=float, action="append", required=True)
    parser.add_argument("--value-field")
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    output = Path(args.output)
    if output.exists():
        raise FileExistsError(
            f"{output} already exists; move it explicitly before regenerating"
        )
    radii = list(dict.fromkeys(args.radius_m))
    stations = _read_csv(args.stations)
    points = _read_csv(args.points)
    by_station = {row["station_id"]: {"station_id": row["station_id"]} for row in stations}

    fieldnames = ["station_id"]
    for radius in radii:
        radius_label = f"{radius:g}m"
        count_column = f"count_{radius_label}"
        fieldnames.append(count_column)
        if args.value_field:
            sum_column = f"{args.value_field}_sum_{radius_label}"
            fieldnames.append(sum_column)
        for result in spatial_join(
            stations, points, radius, value_field=args.value_field
        ):
            row = by_station[str(result["station_id"])]
            row[count_column] = result["count"]
            if args.value_field:
                row[sum_column] = result["value_sum"]

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(by_station.values())
    print(f"wrote {len(stations)} stations to {output}")


if __name__ == "__main__":
    main()
