#!/usr/bin/env python3
"""Assign each station the municipality code in force at each census year.

Municipalities merged heavily between 1995 and 2010, so a station's present-day
code often did not exist at earlier censuses. Matching a station against the
boundaries of the census year itself avoids that mismatch entirely, instead of
dropping the merged (largely rural) municipalities that this study is about.

Reads the census-dated N03 shapefiles under data/raw/reference/n03_history.
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

CELL_DEGREES = 0.1


def _point_in_ring(lon: float, lat: float, ring) -> bool:
    inside = False
    previous = ring[-1]
    for current in ring:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > lat) != (y2 > lat):
            crossing = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lon < crossing:
                inside = not inside
        previous = current
    return inside


def _rings(shape) -> list[list[tuple[float, float]]]:
    points = shape.points
    parts = list(shape.parts) + [len(points)]
    return [points[parts[i] : parts[i + 1]] for i in range(len(parts) - 1)]


def _inside(lon: float, lat: float, rings) -> bool:
    """Even-odd test across every ring.

    A municipality can be several disjoint parts (islands, exclaves) and can have
    holes, so testing only the first ring loses stations on the extra parts.
    """
    crossings = 0
    for ring in rings:
        if _point_in_ring(lon, lat, ring):
            crossings += 1
    return crossings % 2 == 1


def _code_field(fields: list[str]) -> str | None:
    for candidate in ("N03_007", "AdministrativeAreaCode", "N03_007"):
        if candidate in fields:
            return candidate
    return None


def load_year(year_dir: Path) -> tuple[dict, list]:
    """Index every municipality polygon of one census year on a coarse grid."""
    import shapefile

    grid: dict[tuple[int, int], list[int]] = defaultdict(list)
    entries: list[tuple[str, str, list]] = []
    # Some archives extract flat and others into a nested folder, so search deep.
    for shp in sorted(year_dir.rglob("*.shp")):
        reader = shapefile.Reader(str(shp), encoding="cp932", encodingErrors="replace")
        fields = [f[0] for f in reader.fields[1:]]
        code_field = _code_field(fields)
        if code_field is None:
            print(f"  {shp.name}: no municipality code field ({fields})", flush=True)
            continue
        code_index = fields.index(code_field)
        name_indices = [fields.index(f) for f in ("N03_003", "N03_004") if f in fields]

        for record, shape in zip(reader.records(), reader.shapes()):
            code = str(record[code_index] or "").strip()
            if not code or len(code) != 5:
                continue
            name = "".join(str(record[i] or "") for i in name_indices)
            rings = _rings(shape)
            if not rings:
                continue
            index = len(entries)
            entries.append((code, name, rings))
            min_lon, min_lat, max_lon, max_lat = shape.bbox
            for cell_lat in range(int(min_lat / CELL_DEGREES), int(max_lat / CELL_DEGREES) + 1):
                for cell_lon in range(int(min_lon / CELL_DEGREES), int(max_lon / CELL_DEGREES) + 1):
                    grid[(cell_lat, cell_lon)].append(index)
    return grid, entries


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--history-root", default="data/raw/reference/n03_history")
    parser.add_argument("--output", default="data/processed/station_municipality_history.csv")
    args = parser.parse_args()

    with Path(args.station_master).open(encoding="utf-8-sig", newline="") as source:
        stations = list(csv.DictReader(source))

    rows = []
    for year_dir in sorted(Path(args.history_root).iterdir()):
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        year = int(year_dir.name)
        print(f"census {year}: indexing", flush=True)
        grid, entries = load_year(year_dir)
        print(f"census {year}: {len(entries)} polygons", flush=True)

        matched = 0
        for station in stations:
            lon, lat = float(station["lon"]), float(station["lat"])
            cell = (int(lat / CELL_DEGREES), int(lon / CELL_DEGREES))
            found = None
            for index in grid.get(cell, ()):
                code, name, rings = entries[index]
                if _inside(lon, lat, rings):
                    found = (code, name)
                    break
            if found is None:
                continue
            matched += 1
            rows.append(
                {
                    "station_id": station["station_id"],
                    "census_year": year,
                    "municipality_code": found[0],
                    "municipality_name": found[1],
                }
            )
        print(f"census {year}: {matched}/{len(stations)} stations matched", flush=True)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination,
            fieldnames=["station_id", "census_year", "municipality_code", "municipality_name"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} rows -> {output}", flush=True)


if __name__ == "__main__":
    main()
