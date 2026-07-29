#!/usr/bin/env python3
"""Attach an N03 municipality code to every station in the station master.

The census tables published through e-Stat are keyed by municipality, so this
crosswalk is what lets population features reach a station. Stations that fall
outside every boundary are reported rather than dropped.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.station_master import (  # noqa: E402
    _load_json,
    _point_in_polygon,
    _polygon_bbox,
    _polygons,
)


def _index_boundaries(paths: list[Path]):
    indexed = []
    for path in paths:
        boundary = _load_json(path)
        for feature in boundary.get("features", []):
            properties = feature.get("properties", {})
            code = str(properties.get("N03_007") or "").strip()
            if not code:
                continue
            name = "".join(
                str(properties.get(key) or "")
                for key in ("N03_002", "N03_003", "N03_004")
            )
            for polygon in _polygons(feature.get("geometry") or {}):
                indexed.append((code, name, _polygon_bbox(polygon), polygon))
    return indexed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--boundary-root", default="data/raw/reference")
    parser.add_argument("--output", default="data/processed/station_municipality.csv")
    args = parser.parse_args()

    paths = sorted(Path(args.boundary_root).glob("N03-2025-*/*.geojson"))
    if not paths:
        raise SystemExit(f"no N03 geojson under {args.boundary_root}")
    print(f"indexing {len(paths)} boundary files", flush=True)
    indexed = _index_boundaries(paths)
    print(f"{len(indexed)} polygons indexed", flush=True)

    with Path(args.station_master).open(encoding="utf-8-sig", newline="") as source:
        stations = list(csv.DictReader(source))

    rows = []
    unmatched = []
    for station in stations:
        lon, lat = float(station["lon"]), float(station["lat"])
        found = None
        for code, name, (min_lon, min_lat, max_lon, max_lat), polygon in indexed:
            if not (min_lon <= lon <= max_lon and min_lat <= lat <= max_lat):
                continue
            if _point_in_polygon(lon, lat, polygon):
                found = (code, name)
                break
        if found is None:
            unmatched.append(station["station_id"])
            continue
        rows.append(
            {
                "station_id": station["station_id"],
                "municipality_code": found[0],
                "municipality_name": found[1],
            }
        )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination,
            fieldnames=["station_id", "municipality_code", "municipality_name"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)

    print(f"{len(rows)}/{len(stations)} stations matched -> {output}", flush=True)
    if unmatched:
        print(f"unmatched: {len(unmatched)} ({', '.join(unmatched[:10])})", flush=True)


if __name__ == "__main__":
    main()
