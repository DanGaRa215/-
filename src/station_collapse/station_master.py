"""Build the JR East station master from official geospatial sources."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from station_collapse.spatial import haversine_m

JR_EAST_OPERATOR = "東日本旅客鉄道"
LEGACY_STATION_GROUP_RADIUS_M = 600
STATION_COLUMNS = (
    "station_id",
    "station_name",
    "line_name",
    "pref",
    "lat",
    "lon",
)


def _geometry_points(geometry: dict[str, Any]) -> list[tuple[float, float]]:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates", [])
    if geometry_type == "Point":
        return [(float(coordinates[0]), float(coordinates[1]))]
    if geometry_type == "LineString":
        return [(float(lon), float(lat)) for lon, lat, *_ in coordinates]
    raise ValueError(f"unsupported station geometry: {geometry_type}")


def _point_on_segment(
    lon: float,
    lat: float,
    start: Sequence[float],
    end: Sequence[float],
    tolerance: float = 1e-10,
) -> bool:
    x1, y1 = float(start[0]), float(start[1])
    x2, y2 = float(end[0]), float(end[1])
    cross = (lat - y1) * (x2 - x1) - (lon - x1) * (y2 - y1)
    if abs(cross) > tolerance:
        return False
    return (
        min(x1, x2) - tolerance <= lon <= max(x1, x2) + tolerance
        and min(y1, y2) - tolerance <= lat <= max(y1, y2) + tolerance
    )


def _point_in_ring(lon: float, lat: float, ring: Sequence[Sequence[float]]) -> bool:
    inside = False
    previous = ring[-1]
    for current in ring:
        if _point_on_segment(lon, lat, previous, current):
            return True
        x1, y1 = float(previous[0]), float(previous[1])
        x2, y2 = float(current[0]), float(current[1])
        if (y1 > lat) != (y2 > lat):
            intersection_x = (x2 - x1) * (lat - y1) / (y2 - y1) + x1
            if lon < intersection_x:
                inside = not inside
        previous = current
    return inside


def _point_in_polygon(
    lon: float, lat: float, polygon: Sequence[Sequence[Sequence[float]]]
) -> bool:
    if not polygon or not _point_in_ring(lon, lat, polygon[0]):
        return False
    return not any(_point_in_ring(lon, lat, hole) for hole in polygon[1:])


def _polygons(geometry: dict[str, Any]) -> Iterable[list[list[list[float]]]]:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates", [])
    if geometry_type == "Polygon":
        yield coordinates
    elif geometry_type == "MultiPolygon":
        yield from coordinates


def _polygon_bbox(
    polygon: Sequence[Sequence[Sequence[float]]],
) -> tuple[float, float, float, float]:
    outer = polygon[0]
    longitudes = [float(point[0]) for point in outer]
    latitudes = [float(point[1]) for point in outer]
    return min(longitudes), min(latitudes), max(longitudes), max(latitudes)


def _load_json(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as source:
        return json.load(source)


def _property(properties: dict[str, Any], code: str, japanese: str) -> Any:
    return properties.get(code, properties.get(japanese))


def _station_id_number(station_id: str) -> int:
    prefix, separator, number = station_id.partition("_")
    if prefix != "JRE" or separator != "_" or not number.isdigit():
        raise ValueError(f"invalid station_id in registry: {station_id}")
    return int(number)


def _load_id_registry(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        required = {"station_id", "station_name", "pref", "lat", "lon"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(
                "ID registry must contain station_id, station_name, pref, lat and lon"
            )
        rows = list(reader)
    station_ids = [row["station_id"] for row in rows]
    if len(station_ids) != len(set(station_ids)):
        raise ValueError("ID registry contains duplicate station_id values")
    for station_id in station_ids:
        _station_id_number(station_id)
    return rows


def _assign_station_ids(
    rows: list[dict[str, Any]], id_registry: str | Path | None
) -> None:
    if id_registry is None:
        for number, row in enumerate(rows, start=1):
            row["station_id"] = f"JRE_{number:04d}"
        return

    registry_rows = _load_id_registry(id_registry)
    old_by_name_pref: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    new_by_name_pref: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for old_row in registry_rows:
        old_by_name_pref[(old_row["station_name"], old_row["pref"])].append(old_row)
    for row in rows:
        new_by_name_pref[(str(row["station_name"]), str(row["pref"]))].append(row)

    used_ids: set[str] = set()
    for key, new_rows in new_by_name_pref.items():
        old_rows = old_by_name_pref.get(key, [])
        if not old_rows:
            continue
        if len(new_rows) == 1:
            if len(old_rows) == 1:
                old_row = old_rows[0]
            else:
                distances = [
                    (
                        haversine_m(
                            float(new_rows[0]["lat"]),
                            float(new_rows[0]["lon"]),
                            float(candidate["lat"]),
                            float(candidate["lon"]),
                        ),
                        candidate,
                    )
                    for candidate in old_rows
                ]
                nearby = [
                    candidate
                    for distance, candidate in distances
                    if distance <= LEGACY_STATION_GROUP_RADIUS_M
                ]
                if len(nearby) > 1:
                    # A corrected physical-station grouping collapsed several
                    # old rows. Preserve the earliest ID and retire the others.
                    old_row = min(
                        nearby,
                        key=lambda item: _station_id_number(item["station_id"]),
                    )
                elif nearby:
                    old_row = nearby[0]
                else:
                    old_row = min(distances, key=lambda item: item[0])[1]
            new_rows[0]["station_id"] = old_row["station_id"]
            used_ids.add(old_row["station_id"])
            continue

        pairs = sorted(
            (
                haversine_m(
                    float(new_row["lat"]),
                    float(new_row["lon"]),
                    float(old_row["lat"]),
                    float(old_row["lon"]),
                ),
                _station_id_number(old_row["station_id"]),
                new_index,
                old_index,
            )
            for new_index, new_row in enumerate(new_rows)
            for old_index, old_row in enumerate(old_rows)
        )
        assigned_new_rows: set[int] = set()
        for _, _, new_index, old_index in pairs:
            new_row = new_rows[new_index]
            old_row = old_rows[old_index]
            station_id = old_row["station_id"]
            if new_index in assigned_new_rows or station_id in used_ids:
                continue
            new_row["station_id"] = station_id
            assigned_new_rows.add(new_index)
            used_ids.add(station_id)

    next_number = max(
        (_station_id_number(row["station_id"]) for row in registry_rows),
        default=0,
    ) + 1
    for row in rows:
        if "station_id" not in row:
            while f"JRE_{next_number:04d}" in used_ids:
                next_number += 1
            row["station_id"] = f"JRE_{next_number:04d}"
            used_ids.add(str(row["station_id"]))
            next_number += 1


def _assign_prefectures(
    rows: list[dict[str, Any]], boundary_paths: Iterable[str | Path]
) -> None:
    unassigned = set(range(len(rows)))
    for boundary_path in boundary_paths:
        boundary = _load_json(boundary_path)
        indexed_polygons: list[
            tuple[str, tuple[float, float, float, float], list[list[list[float]]]]
        ] = []
        for feature in boundary.get("features", []):
            pref = str(feature.get("properties", {}).get("N03_001", "")).strip()
            if not pref:
                continue
            for polygon in _polygons(feature.get("geometry") or {}):
                indexed_polygons.append((pref, _polygon_bbox(polygon), polygon))

        for index in tuple(unassigned):
            lon = float(rows[index]["lon"])
            lat = float(rows[index]["lat"])
            for pref, (min_lon, min_lat, max_lon, max_lat), polygon in indexed_polygons:
                if (
                    min_lon <= lon <= max_lon
                    and min_lat <= lat <= max_lat
                    and _point_in_polygon(lon, lat, polygon)
                ):
                    rows[index]["pref"] = pref
                    unassigned.remove(index)
                    break

    if unassigned:
        examples = ", ".join(rows[index]["station_name"] for index in sorted(unassigned)[:5])
        raise ValueError(
            f"prefecture boundary did not cover {len(unassigned)} stations: {examples}"
        )


def build_station_master(
    station_geojson: str | Path,
    prefecture_geojsons: Iterable[str | Path],
    id_registry: str | Path | None = None,
) -> list[dict[str, str | float]]:
    """Return one row per physical JR East station.

    Modern features sharing a group code are treated as one physical station.
    For N02-19, which has no station codes, same-name features within 600m are
    grouped. Line names are retained as a pipe-delimited, sorted value. When
    an ID registry is supplied, existing IDs are preserved and new IDs are
    appended instead of renumbering the master.
    """
    source = _load_json(station_geojson)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    legacy_groups: dict[str, list[tuple[float, float, str]]] = defaultdict(list)
    used_legacy_grouping = False
    for feature in source.get("features", []):
        properties = feature.get("properties", {})
        if _property(properties, "N02_004", "運営会社") != JR_EAST_OPERATOR:
            continue
        group_code = str(
            properties.get("N02_005g") or properties.get("N02_005c") or ""
        ).strip()
        if not group_code:
            used_legacy_grouping = True
            name = str(_property(properties, "N02_005", "駅名") or "").strip()
            points = _geometry_points(feature.get("geometry") or {})
            lon = sum(point[0] for point in points) / len(points)
            lat = sum(point[1] for point in points) / len(points)
            for group_lon, group_lat, candidate in legacy_groups[name]:
                if (
                    haversine_m(lat, lon, group_lat, group_lon)
                    <= LEGACY_STATION_GROUP_RADIUS_M
                ):
                    group_code = candidate
                    break
            else:
                group_code = f"legacy:{name}:{len(legacy_groups[name])}"
                legacy_groups[name].append((lon, lat, group_code))
        groups[group_code].append(feature)

    rows: list[dict[str, Any]] = []
    for group_code, features in groups.items():
        names = {
            str(
                _property(feature["properties"], "N02_005", "駅名") or ""
            ).strip()
            for feature in features
        }
        names.discard("")
        if len(names) != 1:
            raise ValueError(f"group {group_code} has inconsistent station names: {names}")
        lines = sorted(
            {
                str(
                    _property(feature["properties"], "N02_003", "路線名") or ""
                ).strip()
                for feature in features
                if str(
                    _property(feature["properties"], "N02_003", "路線名") or ""
                ).strip()
            }
        )
        points = [
            point
            for feature in features
            for point in _geometry_points(feature.get("geometry") or {})
        ]
        rows.append(
            {
                "_group_code": group_code,
                "station_name": names.pop(),
                "line_name": "|".join(lines),
                "pref": "",
                "lat": sum(lat for _, lat in points) / len(points),
                "lon": sum(lon for lon, _ in points) / len(points),
            }
        )

    if not rows:
        raise ValueError("no JR East stations found")
    _assign_prefectures(rows, prefecture_geojsons)
    if used_legacy_grouping:
        rows.sort(
            key=lambda row: (
                -float(row["lat"]),
                float(row["lon"]),
                str(row["station_name"]),
            )
        )
    else:
        rows.sort(key=lambda row: str(row["_group_code"]))
    _assign_station_ids(rows, id_registry)
    for row in rows:
        del row["_group_code"]
    return rows


def write_station_master(
    rows: Iterable[dict[str, str | float]], output_path: str | Path
) -> None:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination, fieldnames=STATION_COLUMNS, lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            writer.writerow(
                {
                    **row,
                    "lat": f"{float(row['lat']):.7f}",
                    "lon": f"{float(row['lon']):.7f}",
                }
            )
