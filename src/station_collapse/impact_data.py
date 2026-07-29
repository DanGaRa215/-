"""Build person-B impact indicators from pinned official source data.

The fixed ``impact.csv`` contract intentionally contains only scores.  This
module builds the station-level indicator input and a separate audit table so
that every proxy decision remains inspectable without changing that contract.
Only the Python standard library is used.
"""

from __future__ import annotations

import csv
import hashlib
import heapq
import io
import json
import re
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from html.parser import HTMLParser
from math import atan2, cos, degrees, floor, hypot, isfinite, radians
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from station_collapse.impact import IMPACT_INPUT_COLUMNS
from station_collapse.spatial import EARTH_RADIUS_M, haversine_m, spatial_join


PREFECTURE_CODES = (
    "02",
    "03",
    "04",
    "05",
    "06",
    "07",
    "08",
    "09",
    "10",
    "11",
    "12",
    "13",
    "14",
    "15",
    "19",
    "20",
    "22",
)

PREFECTURE_NAMES = {
    "02": "青森県",
    "03": "岩手県",
    "04": "宮城県",
    "05": "秋田県",
    "06": "山形県",
    "07": "福島県",
    "08": "茨城県",
    "09": "栃木県",
    "10": "群馬県",
    "11": "埼玉県",
    "12": "千葉県",
    "13": "東京都",
    "14": "神奈川県",
    "15": "新潟県",
    "19": "山梨県",
    "20": "長野県",
    "22": "静岡県",
}
PREFECTURE_CODE_BY_NAME = {name: code for code, name in PREFECTURE_NAMES.items()}

JR_EAST_OPERATOR = "東日本旅客鉄道"
POPULATION_RADIUS_M = 1_000.0
FACILITY_RADIUS_M = 1_000.0
BUS_STOP_RADIUS_M = 500.0
PARALLEL_ROAD_SEARCH_RADIUS_M = 2_000.0
PARALLEL_ROAD_MAX_ANGLE_DEGREES = 30.0
PARALLEL_ROAD_MIN_COVERAGE_RATIO = 0.5
EMERGENCY_ROAD_CONNECTION_RADIUS_M = 500.0
FREIGHT_CONNECTION_RADIUS_M = 5_000.0
LOGISTICS_ROAD_ACCESS_RADIUS_M = 2_000.0
HAZARD_GRID_DEGREES = 0.05
N13_ELIGIBLE_WIDTH_CODES = {"3", "4", "5"}  # 5.5m or wider
PARALLEL_ROAD_CACHE_VERSION = 2
VALID_LATITUDE_RANGE = (20.0, 50.0)
VALID_LONGITUDE_RANGE = (120.0, 155.0)

ELDERLY_COLUMNS = tuple(
    f"T001192{number:03d}" for number in (43, 46, 49, 52, 55, 58, 61)
)
STUDENT_COLUMN = "T001144034"

AUDIT_COLUMNS = (
    "station_id",
    "adjacent_station_ids",
    "alternative_bus_route",
    "parallel_road_source_mesh",
    "parallel_road_width_code",
    "parallel_road_angle_degrees",
    "parallel_road_coverage_ratio",
    "emergency_road_distance_m",
    "freight_service_evidence",
    "freight_or_port_distance_m",
    "freight_or_port_connection_evidence",
    "important_logistics_road_distance_m",
)


@dataclass(frozen=True)
class ImpactIndicatorBuildResult:
    indicator_rows: tuple[dict[str, str | int | float], ...]
    audit_rows: tuple[dict[str, str | float], ...]
    metrics: Mapping[str, Any]


@dataclass(frozen=True)
class RailContext:
    next_distance_m: Mapping[str, float]
    adjacent_station_ids: Mapping[str, tuple[str, ...]]
    bearing_degrees: Mapping[str, float]
    station_lines: Mapping[str, tuple[str, ...]]
    line_geometries: Mapping[str, tuple[tuple[tuple[float, float], ...], ...]]
    route_restricted_fallback_station_ids: tuple[str, ...]


@dataclass(frozen=True)
class ParallelRoadMatch:
    distance_m: float
    angle_degrees: float
    coverage_ratio: float
    width_code: str
    source_mesh: str
    coordinates: tuple[tuple[float, float], ...]


@dataclass(frozen=True)
class FreightHub:
    name: str
    category: str
    lat: float
    lon: float
    rail_service: bool
    official_line: str = ""


@dataclass(frozen=True)
class HazardIndex:
    rings_by_cell: Mapping[
        str,
        Mapping[
            tuple[int, int],
            tuple[tuple[tuple[float, float], ...], ...],
        ],
    ]
    ring_count: int
    source_by_prefecture: Mapping[str, str]


@dataclass(frozen=True)
class LineFeature:
    coordinates: tuple[tuple[float, float], ...]
    properties: Mapping[str, Any]
    min_lon: float
    max_lon: float
    min_lat: float
    max_lat: float


def primary_mesh_code(lat: float, lon: float) -> str:
    """Return the four-digit Japanese primary mesh code for a coordinate."""
    if not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError("coordinate is outside the valid latitude/longitude range")
    return f"{int(lat * 1.5):02d}{int(lon) - 100:02d}"


def fourth_mesh_centroid(mesh_code: str) -> tuple[float, float]:
    """Return the centroid of a nine-digit JIS fourth (about 500m) mesh."""
    if not re.fullmatch(r"\d{9}", mesh_code):
        raise ValueError(f"invalid fourth mesh code: {mesh_code}")
    first_lat = int(mesh_code[:2]) * (2.0 / 3.0)
    first_lon = int(mesh_code[2:4]) + 100.0
    second_row = int(mesh_code[4])
    second_column = int(mesh_code[5])
    third_row = int(mesh_code[6])
    third_column = int(mesh_code[7])
    quadrant = int(mesh_code[8])
    if quadrant not in (1, 2, 3, 4):
        raise ValueError(f"invalid fourth mesh quadrant: {mesh_code}")
    second_lat_height = (2.0 / 3.0) / 8.0
    second_lon_width = 1.0 / 8.0
    third_lat_height = second_lat_height / 10.0
    third_lon_width = second_lon_width / 10.0
    south = first_lat + second_row * second_lat_height + third_row * third_lat_height
    west = first_lon + second_column * second_lon_width + third_column * third_lon_width
    if quadrant in (3, 4):
        south += third_lat_height / 2.0
    if quadrant in (2, 4):
        west += third_lon_width / 2.0
    return (
        south + third_lat_height / 4.0,
        west + third_lon_width / 4.0,
    )


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _gml_id(element: ElementTree.Element) -> str:
    for key, value in element.attrib.items():
        if _local_name(key) == "id":
            return value
    return ""


def _href(element: ElementTree.Element) -> str:
    for key, value in element.attrib.items():
        if _local_name(key) == "href":
            return value.removeprefix("#")
    return ""


def _child_text(element: ElementTree.Element, local_name: str) -> str:
    for child in element.iter():
        if _local_name(child.tag) == local_name:
            return (child.text or "").strip()
    return ""


def _parse_pos(text: str) -> tuple[float, float]:
    values = text.split()
    if len(values) < 2:
        raise ValueError("GML coordinate must contain latitude and longitude")
    lat, lon = float(values[0]), float(values[1])
    return lat, lon


def _read_geojson_archive(
    path: Path, *, member_contains: str | None = None
) -> dict[str, Any]:
    with zipfile.ZipFile(path) as archive:
        candidates = [
            name
            for name in archive.namelist()
            if name.endswith(".geojson")
            and (member_contains is None or member_contains in name)
        ]
        if len(candidates) != 1:
            raise ValueError(f"{path}: expected one GeoJSON member, got {candidates}")
        with archive.open(candidates[0]) as source:
            return json.load(io.TextIOWrapper(source, encoding="utf-8-sig"))


def _xml_member(path: Path, *, name_contains: str | None = None) -> bytes:
    with zipfile.ZipFile(path) as archive:
        candidates = [
            name
            for name in archive.namelist()
            if name.endswith(".xml")
            and "KS-META" not in name
            and (name_contains is None or name_contains in name)
        ]
        if len(candidates) != 1:
            raise ValueError(f"{path}: expected one source XML member, got {candidates}")
        return archive.read(candidates[0])


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _read_stations(path: Path) -> list[dict[str, str]]:
    rows = _read_csv(path)
    required = {"station_id", "station_name", "line_name", "pref", "lat", "lon"}
    if not rows or not required.issubset(rows[0]):
        raise ValueError("station master does not contain the required columns")
    ids = [row["station_id"] for row in rows]
    if any(not station_id.strip() for station_id in ids) or len(ids) != len(set(ids)):
        raise ValueError("station master contains an empty or duplicate station_id")
    return rows


def _numeric_census_value(value: str, *, mesh_code: str, column: str) -> float:
    if value in ("", "*"):
        raise ValueError(f"unresolved census suppression at {mesh_code} in {column}")
    number = float(value)
    if not isfinite(number) or number < 0:
        raise ValueError(f"invalid census value at {mesh_code} in {column}")
    return number


def _load_census_points(
    raw_directory: Path,
    *,
    archive_prefix: str,
    columns: Sequence[str],
) -> tuple[list[dict[str, float]], int]:
    points: list[dict[str, float]] = []
    aggregated_meshes = 0
    for pref_code in PREFECTURE_CODES:
        archive_path = raw_directory / f"{archive_prefix}_{pref_code}.zip"
        with zipfile.ZipFile(archive_path) as archive:
            members = [name for name in archive.namelist() if name.endswith(".txt")]
            if len(members) != 1:
                raise ValueError(f"{archive_path}: expected one census text member")
            with archive.open(members[0]) as binary:
                source = io.TextIOWrapper(binary, encoding="cp932", newline="")
                reader = csv.DictReader(source)
                next(reader, None)  # official Japanese label row
                for row in reader:
                    handling = row["HTKSYORI"].strip()
                    if handling == "2":
                        # The values are represented in the destination mesh
                        # named by HTKSAKI.  Keeping the destination only
                        # preserves the published total without a zero fill.
                        aggregated_meshes += 1
                        continue
                    mesh_code = row["KEY_CODE"].strip()
                    lat, lon = fourth_mesh_centroid(mesh_code)
                    value = sum(
                        _numeric_census_value(
                            row[column], mesh_code=mesh_code, column=column
                        )
                        for column in columns
                    )
                    points.append({"lat": lat, "lon": lon, "value": value})
    if not points:
        raise ValueError(f"no census points loaded for {archive_prefix}")
    return points, aggregated_meshes


def _station_value_map(
    stations: Sequence[Mapping[str, Any]],
    points: Sequence[Mapping[str, Any]],
    *,
    radius_m: float,
    value_field: str | None = None,
) -> dict[str, float]:
    rows = spatial_join(stations, points, radius_m, value_field=value_field)
    field = "value_sum" if value_field is not None else "count"
    return {str(row["station_id"]): float(row[field]) for row in rows}


def _valid_coordinate(lat: float, lon: float) -> bool:
    return (
        VALID_LATITUDE_RANGE[0] <= lat <= VALID_LATITUDE_RANGE[1]
        and VALID_LONGITUDE_RANGE[0] <= lon <= VALID_LONGITUDE_RANGE[1]
    )


def _load_shelters(
    raw_directory: Path, reference_directory: Path
) -> tuple[list[dict[str, float]], dict[str, Any]]:
    rows = _read_csv(raw_directory / "shelters.csv")
    points: list[dict[str, float]] = []
    allowed_prefectures = set(PREFECTURE_NAMES.values())
    seen: set[tuple[str, float, float]] = set()
    duplicate_count = 0
    base_municipalities: set[str] = set()
    for row in rows:
        municipality = row.get("都道府県名及び市町村名", "")
        if not any(municipality.startswith(pref) for pref in allowed_prefectures):
            continue
        try:
            lat, lon = float(row["緯度"]), float(row["経度"])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("designated shelter has a missing coordinate") from exc
        if not _valid_coordinate(lat, lon):
            raise ValueError("designated shelter has an invalid coordinate")
        base_municipalities.add(municipality)
        name = re.sub(r"\s+", "", row.get("施設・場所名", ""))
        key = (name, round(lat, 6), round(lon, 6))
        if key in seen:
            duplicate_count += 1
            continue
        seen.add(key)
        points.append({"lat": lat, "lon": lon})

    supplement_path = reference_directory / "impact_shelter_supplement.csv"
    supplement_rows = _read_csv(supplement_path)
    required_columns = {
        "municipality",
        "facility_name",
        "address",
        "lat",
        "lon",
        "source_url",
        "coordinate_source",
    }
    if not supplement_rows or set(supplement_rows[0]) != required_columns:
        raise ValueError(f"{supplement_path} does not match the shelter supplement schema")
    supplemented_municipalities: set[str] = set()
    supplement_count = 0
    for row_number, row in enumerate(supplement_rows, start=2):
        municipality = row["municipality"].strip()
        if municipality in base_municipalities:
            raise ValueError(
                f"{supplement_path}:{row_number}: municipality is already present "
                "in the nationwide shelter CSV"
            )
        try:
            lat, lon = float(row["lat"]), float(row["lon"])
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"{supplement_path}:{row_number}: invalid coordinate"
            ) from exc
        if (
            not _valid_coordinate(lat, lon)
            or not row["source_url"].strip()
            or not row["coordinate_source"].strip()
        ):
            raise ValueError(
                f"{supplement_path}:{row_number}: invalid coordinate or source URL"
            )
        key = (
            re.sub(r"\s+", "", row["facility_name"]),
            round(lat, 6),
            round(lon, 6),
        )
        if key in seen:
            duplicate_count += 1
            continue
        seen.add(key)
        points.append({"lat": lat, "lon": lon})
        supplement_count += 1
        supplemented_municipalities.add(municipality)

    coverage_path = reference_directory / "impact_shelter_missing_municipalities.csv"
    coverage_rows = _read_csv(coverage_path)
    if not coverage_rows or set(coverage_rows[0]) != {
        "municipality",
        "station_ids",
        "source_url",
    }:
        raise ValueError(f"{coverage_path} does not match the shelter coverage schema")
    required_municipalities = {row["municipality"].strip() for row in coverage_rows}
    supplemented_station_ids = sorted(
        {
            station_id
            for row in coverage_rows
            for station_id in row["station_ids"].split("|")
            if station_id
        }
    )
    if any(not row["station_ids"].strip() or not row["source_url"].strip() for row in coverage_rows):
        raise ValueError(f"{coverage_path} contains incomplete coverage evidence")
    missing_supplements = sorted(required_municipalities - supplemented_municipalities)
    unexpectedly_published = sorted(required_municipalities & base_municipalities)
    if missing_supplements or unexpectedly_published:
        raise ValueError(
            "shelter municipality coverage is inconsistent; "
            f"missing_supplements={missing_supplements}, "
            f"unexpectedly_published={unexpectedly_published}"
        )
    return points, {
        "shelter_nationwide_deduplicated_count": len(points) - supplement_count,
        "shelter_supplement_count": supplement_count,
        "shelter_duplicate_rows_removed": duplicate_count,
        "shelter_supplemented_municipalities": sorted(supplemented_municipalities),
        "shelter_supplemented_station_ids": supplemented_station_ids,
        "shelter_coordinate_methods": sorted(
            {row["coordinate_source"] for row in supplement_rows}
        ),
    }


def _load_hospitals(
    raw_directory: Path, reference_directory: Path
) -> tuple[list[dict[str, float]], int]:
    correction_path = reference_directory / "impact_hospital_coordinate_corrections.csv"
    correction_rows = _read_csv(correction_path)
    if not correction_rows or set(correction_rows[0]) != {
        "id",
        "name",
        "address",
        "lat",
        "lon",
        "source_url",
    }:
        raise ValueError(f"{correction_path} does not match the hospital correction schema")
    corrections = {row["id"]: row for row in correction_rows}
    if len(corrections) != len(correction_rows):
        raise ValueError(f"{correction_path} contains duplicate hospital IDs")
    archive_path = raw_directory / "hospitals.zip"
    with zipfile.ZipFile(archive_path) as archive:
        members = [name for name in archive.namelist() if name.endswith(".csv")]
        if len(members) != 1:
            raise ValueError("hospital archive must contain one CSV")
        with archive.open(members[0]) as binary:
            reader = csv.DictReader(
                io.TextIOWrapper(binary, encoding="utf-8-sig", newline="")
            )
            points: list[dict[str, float]] = []
            corrected_ids: set[str] = set()
            for row in reader:
                if row.get("都道府県コード", "").zfill(2) not in PREFECTURE_CODES:
                    continue
                try:
                    lat = float(row["所在地座標（緯度）"])
                    lon = float(row["所在地座標（経度）"])
                except (KeyError, TypeError, ValueError) as exc:
                    raise ValueError("hospital has a missing coordinate") from exc
                if not _valid_coordinate(lat, lon):
                    correction = corrections.get(row.get("ID", ""))
                    if correction is None:
                        raise ValueError(
                            "hospital has an out-of-range coordinate without a "
                            f"pinned correction: {row.get('ID', '')}"
                        )
                    if (
                        correction["name"] != row.get("正式名称", "")
                        or correction["address"] != row.get("所在地", "")
                        or not correction["source_url"].strip()
                    ):
                        raise ValueError(
                            f"hospital correction metadata does not match {row.get('ID', '')}"
                        )
                    lat, lon = float(correction["lat"]), float(correction["lon"])
                    corrected_ids.add(row["ID"])
                if not _valid_coordinate(lat, lon):
                    raise ValueError("hospital correction is outside Japan")
                points.append({"lat": lat, "lon": lon})
    unused = sorted(set(corrections) - corrected_ids)
    if unused:
        raise ValueError(f"unused hospital coordinate corrections: {unused[:10]}")
    return points, len(corrected_ids)


def _geometry_points(geometry: Mapping[str, Any]) -> list[tuple[float, float]]:
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates")
    if geometry_type == "Point":
        return [(float(coordinates[0]), float(coordinates[1]))]
    if geometry_type == "LineString":
        return [(float(point[0]), float(point[1])) for point in coordinates]
    raise ValueError(f"unsupported geometry type: {geometry_type}")


def _load_administrative_facilities(raw_directory: Path) -> list[dict[str, float]]:
    points: list[dict[str, float]] = []
    for pref_code in PREFECTURE_CODES:
        data = _read_geojson_archive(raw_directory / f"p05_{pref_code}.zip")
        for feature in data.get("features", []):
            properties = feature.get("properties") or {}
            # P05 codes 1 and 2 are the municipal main office and branch.
            # Public halls/meeting facilities are not counted as an
            # administrative facility for this indicator.
            if str(properties.get("P05_002")) not in {"1", "2"}:
                continue
            lon, lat = _geometry_points(feature.get("geometry") or {})[0]
            points.append({"lat": lat, "lon": lon})
    return points


def _rounded_node(lon: float, lat: float) -> tuple[float, float]:
    return round(lon, 5), round(lat, 5)


def _nearest_node(
    lat: float,
    lon: float,
    nodes: Sequence[tuple[float, float]],
) -> tuple[tuple[float, float], float]:
    if not nodes:
        raise ValueError("rail line has no graph nodes")
    node = min(nodes, key=lambda item: (item[1] - lat) ** 2 + (item[0] - lon) ** 2)
    return node, haversine_m(lat, lon, node[1], node[0])


def _build_rail_context(
    stations: Sequence[Mapping[str, str]], raw_directory: Path
) -> RailContext:
    data = _read_geojson_archive(
        raw_directory / "n02.zip", member_contains="RailroadSection"
    )
    graphs: dict[
        str, dict[tuple[float, float], dict[tuple[float, float], float]]
    ] = defaultdict(lambda: defaultdict(dict))
    line_geometries: dict[str, list[tuple[tuple[float, float], ...]]] = defaultdict(list)
    for feature in data.get("features", []):
        properties = feature.get("properties") or {}
        if properties.get("運営会社") != JR_EAST_OPERATOR:
            continue
        line_name = str(properties.get("路線名", "")).strip()
        geometry = feature.get("geometry") or {}
        if not line_name or geometry.get("type") != "LineString":
            continue
        coordinates = tuple(_geometry_points(geometry))
        if len(coordinates) < 2:
            continue
        line_geometries[line_name].append(coordinates)
        for start, end in zip(coordinates, coordinates[1:]):
            start_node = _rounded_node(*start)
            end_node = _rounded_node(*end)
            if start_node == end_node:
                continue
            weight = haversine_m(start_node[1], start_node[0], end_node[1], end_node[0])
            previous = graphs[line_name][start_node].get(end_node)
            if previous is None or weight < previous:
                graphs[line_name][start_node][end_node] = weight
                graphs[line_name][end_node][start_node] = weight

    station_by_id = {row["station_id"]: row for row in stations}
    station_lines = {
        row["station_id"]: tuple(
            line.strip() for line in row["line_name"].split("|") if line.strip()
        )
        for row in stations
    }
    snapped: dict[str, dict[str, tuple[tuple[float, float], float]]] = defaultdict(dict)
    station_nodes: dict[str, dict[tuple[float, float], list[str]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for station in stations:
        station_id = station["station_id"]
        lat, lon = float(station["lat"]), float(station["lon"])
        for line in station_lines[station_id]:
            graph = graphs.get(line)
            if not graph:
                continue
            node, snap_distance = _nearest_node(lat, lon, tuple(graph))
            if snap_distance > 1_000:
                continue
            snapped[station_id][line] = (node, snap_distance)
            station_nodes[line][node].append(station_id)

    next_distance: dict[str, float] = {}
    adjacent_ids: dict[str, tuple[str, ...]] = {}
    bearing_by_station: dict[str, float] = {}
    failures: list[str] = []
    route_restricted_fallbacks: list[str] = []
    for station in stations:
        station_id = station["station_id"]
        candidates: dict[str, float] = {}
        for line, (source_node, source_snap) in snapped.get(station_id, {}).items():
            graph = graphs[line]
            queue: list[tuple[float, tuple[float, float]]] = [(0.0, source_node)]
            best = {source_node: 0.0}
            found_on_line = 0
            while queue and found_on_line < 3:
                distance, node = heapq.heappop(queue)
                if distance != best.get(node):
                    continue
                for other_id in station_nodes[line].get(node, ()):
                    if other_id == station_id:
                        continue
                    other_snap = snapped[other_id][line][1]
                    total = source_snap + distance + other_snap
                    if total < candidates.get(other_id, float("inf")):
                        candidates[other_id] = total
                    found_on_line += 1
                for neighbour, weight in graph[node].items():
                    new_distance = distance + weight
                    if new_distance < best.get(neighbour, float("inf")):
                        best[neighbour] = new_distance
                        heapq.heappush(queue, (new_distance, neighbour))
        if not candidates:
            # Some official N02 station features are not connected to an N02
            # railroad section (notably BRT stops and the Gala-Yuzawa branch).
            # Restrict the fallback to stations carrying the same official
            # route name; never use an unrestricted geographic nearest station.
            shared_route_candidates: list[tuple[float, str]] = []
            own_lines = set(station_lines[station_id])
            for other in stations:
                other_id = other["station_id"]
                if other_id == station_id or not own_lines.intersection(
                    station_lines[other_id]
                ):
                    continue
                distance = haversine_m(
                    float(station["lat"]),
                    float(station["lon"]),
                    float(other["lat"]),
                    float(other["lon"]),
                )
                shared_route_candidates.append((distance, other_id))
            if not shared_route_candidates:
                failures.append(station_id)
                continue
            for distance, other_id in sorted(shared_route_candidates)[:2]:
                candidates[other_id] = distance
            route_restricted_fallbacks.append(station_id)
        ordered = sorted(candidates, key=lambda item: (candidates[item], item))
        adjacent_ids[station_id] = tuple(ordered[:2])
        next_distance[station_id] = candidates[ordered[0]]
        neighbour = station_by_id[ordered[0]]
        bearing_by_station[station_id] = _bearing_degrees(
            float(station["lat"]),
            float(station["lon"]),
            float(neighbour["lat"]),
            float(neighbour["lon"]),
        )
    if failures:
        raise ValueError(
            "N02 rail graph could not identify an adjacent station for: "
            + ", ".join(failures[:20])
        )
    return RailContext(
        next_distance_m=next_distance,
        adjacent_station_ids=adjacent_ids,
        bearing_degrees=bearing_by_station,
        station_lines=station_lines,
        line_geometries={
            line: tuple(geometries) for line, geometries in line_geometries.items()
        },
        route_restricted_fallback_station_ids=tuple(route_restricted_fallbacks),
    )


def _bearing_degrees(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    mean_lat = radians((lat1 + lat2) / 2.0)
    x = radians(lon2 - lon1) * cos(mean_lat)
    y = radians(lat2 - lat1)
    return degrees(atan2(x, y)) % 180.0


def _angle_difference(first: float, second: float) -> float:
    difference = abs(first - second) % 180.0
    return min(difference, 180.0 - difference)


def _project_xy(lat: float, lon: float, origin_lat: float, origin_lon: float):
    x = EARTH_RADIUS_M * radians(lon - origin_lon) * cos(radians(origin_lat))
    y = EARTH_RADIUS_M * radians(lat - origin_lat)
    return x, y


def point_to_segment_distance_m(
    lat: float,
    lon: float,
    start: tuple[float, float],
    end: tuple[float, float],
) -> float:
    """Distance from a point to a short lon/lat segment in metres."""
    start_x, start_y = _project_xy(start[1], start[0], lat, lon)
    end_x, end_y = _project_xy(end[1], end[0], lat, lon)
    delta_x, delta_y = end_x - start_x, end_y - start_y
    denominator = delta_x * delta_x + delta_y * delta_y
    if denominator == 0:
        return hypot(start_x, start_y)
    fraction = max(
        0.0,
        min(1.0, -(start_x * delta_x + start_y * delta_y) / denominator),
    )
    return hypot(start_x + fraction * delta_x, start_y + fraction * delta_y)


def _distance_to_coordinates(
    lat: float, lon: float, coordinates: Sequence[tuple[float, float]]
) -> float:
    return min(
        point_to_segment_distance_m(lat, lon, start, end)
        for start, end in zip(coordinates, coordinates[1:])
    )


def _load_bus_stops(raw_directory: Path) -> list[dict[str, Any]]:
    stops: list[dict[str, Any]] = []
    for pref_code in PREFECTURE_CODES:
        root = ElementTree.fromstring(_xml_member(raw_directory / f"p11_{pref_code}.zip"))
        points: dict[str, tuple[float, float]] = {}
        for element in root.iter():
            if _local_name(element.tag) != "Point":
                continue
            position = next(
                (child for child in element.iter() if _local_name(child.tag) == "pos"),
                None,
            )
            if position is not None and position.text:
                points[_gml_id(element)] = _parse_pos(position.text)
        for element in root.iter():
            if _local_name(element.tag) != "BusStop":
                continue
            location = next(
                (child for child in element if _local_name(child.tag) == "loc"),
                None,
            )
            point_id = _href(location) if location is not None else ""
            if point_id not in points:
                raise ValueError(f"P11 bus stop references an unknown point {point_id}")
            operator = _child_text(element, "boc")
            routes = {
                (operator, (child.text or "").strip())
                for child in element.iter()
                if _local_name(child.tag) == "brn" and (child.text or "").strip()
            }
            lat, lon = points[point_id]
            if routes:
                stops.append({"lat": lat, "lon": lon, "routes": routes})
    return stops


def _bus_route_sets(
    stations: Sequence[Mapping[str, str]], bus_stops: Sequence[Mapping[str, Any]]
) -> dict[str, set[tuple[str, str]]]:
    # The nationwide list remains small enough for the shared bucketed join
    # idea, but route sets (rather than just counts) are required here.
    cell_degrees = BUS_STOP_RADIUS_M / 111_320.0
    buckets: dict[tuple[int, int], list[Mapping[str, Any]]] = defaultdict(list)
    for stop in bus_stops:
        buckets[(int(float(stop["lat"]) // cell_degrees), int(float(stop["lon"]) // cell_degrees))].append(stop)
    result: dict[str, set[tuple[str, str]]] = {}
    for station in stations:
        lat, lon = float(station["lat"]), float(station["lon"])
        lat_cell, lon_cell = int(lat // cell_degrees), int(lon // cell_degrees)
        routes: set[tuple[str, str]] = set()
        for lat_offset in range(-2, 3):
            for lon_offset in range(-3, 4):
                for stop in buckets.get((lat_cell + lat_offset, lon_cell + lon_offset), ()):
                    if haversine_m(lat, lon, float(stop["lat"]), float(stop["lon"])) <= BUS_STOP_RADIUS_M:
                        routes.update(stop["routes"])
        result[station["station_id"]] = routes
    return result


def _alternative_bus(
    station_id: str,
    route_sets: Mapping[str, set[tuple[str, str]]],
    adjacent_station_ids: Mapping[str, Sequence[str]],
) -> tuple[int, str]:
    for adjacent_id in adjacent_station_ids[station_id]:
        common = sorted(route_sets[station_id] & route_sets[adjacent_id])
        if common:
            operator, route = common[0]
            return 1, f"{operator}/{route}/{adjacent_id}"
    return 0, ""


def _n13_meshes_for_station(lat: float, lon: float) -> set[str]:
    # Add a margin larger than the parallel-road radius so roads across a
    # primary-mesh boundary are not omitted.
    return {
        primary_mesh_code(lat + lat_offset, lon + lon_offset)
        for lat_offset in (-0.03, 0.0, 0.03)
        for lon_offset in (-0.04, 0.0, 0.04)
    }


def _parallel_coverage_ratio(
    station_lat: float,
    station_lon: float,
    adjacent_lat: float,
    adjacent_lon: float,
    coordinates: Sequence[tuple[float, float]],
) -> float:
    """Projected share of the station interval covered by one road feature."""
    adjacent_x, adjacent_y = _project_xy(
        adjacent_lat, adjacent_lon, station_lat, station_lon
    )
    interval_length = hypot(adjacent_x, adjacent_y)
    if interval_length <= 1e-12:
        return 0.0
    projections: list[float] = []
    for lon, lat in coordinates:
        x, y = _project_xy(lat, lon, station_lat, station_lon)
        along = (x * adjacent_x + y * adjacent_y) / interval_length
        perpendicular = abs(x * adjacent_y - y * adjacent_x) / interval_length
        if perpendicular <= PARALLEL_ROAD_SEARCH_RADIUS_M:
            projections.append(max(0.0, min(interval_length, along)))
    if len(projections) < 2:
        return 0.0
    return (max(projections) - min(projections)) / interval_length


def _parallel_road_matches(
    stations: Sequence[Mapping[str, str]],
    rail_context: RailContext,
    raw_directory: Path,
    cache_directory: Path,
    source_hashes: Mapping[str, str],
) -> dict[str, ParallelRoadMatch]:
    cache_path = cache_directory / "parallel_road_matches_v2.json"
    digest = hashlib.sha256()
    digest.update(
        json.dumps(
            {
                "version": PARALLEL_ROAD_CACHE_VERSION,
                "eligible_width_codes": sorted(N13_ELIGIBLE_WIDTH_CODES),
                "search_radius_m": PARALLEL_ROAD_SEARCH_RADIUS_M,
                "maximum_angle_degrees": PARALLEL_ROAD_MAX_ANGLE_DEGREES,
                "minimum_coverage_ratio": PARALLEL_ROAD_MIN_COVERAGE_RATIO,
            },
            sort_keys=True,
        ).encode()
    )
    for station in stations:
        digest.update(
            (
                f"{station['station_id']},{station['lat']},{station['lon']},"
                f"{rail_context.bearing_degrees[station['station_id']]}\n"
            ).encode()
        )
    for archive_path in sorted(raw_directory.glob("n13_*.zip")):
        try:
            source_hash = source_hashes[archive_path.name]
        except KeyError as exc:
            raise ValueError(
                f"{archive_path.name} is not covered by the verified source lock"
            ) from exc
        digest.update(f"{archive_path.name},{source_hash}\n".encode())
    cache_key = digest.hexdigest()
    if cache_path.exists():
        cached = json.loads(cache_path.read_text(encoding="utf-8"))
        if cached.get("cache_key") != cache_key:
            raise ValueError(
                f"{cache_path} does not match the current station/road inputs; "
                "move it explicitly before rebuilding"
            )
        return {
            station_id: ParallelRoadMatch(
                distance_m=float(value["distance_m"]),
                angle_degrees=float(value["angle_degrees"]),
                coverage_ratio=float(value["coverage_ratio"]),
                width_code=str(value["width_code"]),
                source_mesh=str(value["source_mesh"]),
                coordinates=tuple(
                    (float(point[0]), float(point[1]))
                    for point in value["coordinates"]
                ),
            )
            for station_id, value in cached["matches"].items()
        }

    stations_by_mesh: dict[str, list[Mapping[str, str]]] = defaultdict(list)
    for station in stations:
        for mesh in _n13_meshes_for_station(float(station["lat"]), float(station["lon"])):
            if (raw_directory / f"n13_{mesh}.zip").exists():
                stations_by_mesh[mesh].append(station)
    matches: dict[str, ParallelRoadMatch] = {}
    station_by_id = {station["station_id"]: station for station in stations}
    for archive_path in sorted(raw_directory.glob("n13_*.zip")):
        mesh = archive_path.stem.removeprefix("n13_")
        candidates = stations_by_mesh.get(mesh, ())
        if not candidates:
            continue
        data = _read_geojson_archive(archive_path)
        for feature in data.get("features", []):
            properties = feature.get("properties") or {}
            width_code = str(properties.get("N13_006", ""))
            if width_code not in N13_ELIGIBLE_WIDTH_CODES:
                continue
            geometry = feature.get("geometry") or {}
            if geometry.get("type") != "LineString":
                continue
            coordinates = tuple(_geometry_points(geometry))
            if len(coordinates) < 2:
                continue
            min_lon = min(point[0] for point in coordinates)
            max_lon = max(point[0] for point in coordinates)
            min_lat = min(point[1] for point in coordinates)
            max_lat = max(point[1] for point in coordinates)
            for station in candidates:
                lat, lon = float(station["lat"]), float(station["lon"])
                if not (
                    min_lat - 0.03 <= lat <= max_lat + 0.03
                    and min_lon - 0.04 <= lon <= max_lon + 0.04
                ):
                    continue
                best_segment: tuple[float, float] | None = None
                best_distance = float("inf")
                for start, end in zip(coordinates, coordinates[1:]):
                    distance = point_to_segment_distance_m(lat, lon, start, end)
                    if distance < best_distance:
                        best_distance = distance
                        best_segment = (
                            _bearing_degrees(start[1], start[0], end[1], end[0]),
                            distance,
                        )
                if best_segment is None or best_distance > PARALLEL_ROAD_SEARCH_RADIUS_M:
                    continue
                angle = _angle_difference(
                    rail_context.bearing_degrees[station["station_id"]], best_segment[0]
                )
                if angle > PARALLEL_ROAD_MAX_ANGLE_DEGREES:
                    continue
                adjacent_id = rail_context.adjacent_station_ids[station["station_id"]][0]
                adjacent = station_by_id[adjacent_id]
                coverage_ratio = _parallel_coverage_ratio(
                    lat,
                    lon,
                    float(adjacent["lat"]),
                    float(adjacent["lon"]),
                    coordinates,
                )
                if coverage_ratio < PARALLEL_ROAD_MIN_COVERAGE_RATIO:
                    continue
                current = matches.get(station["station_id"])
                if current is None or best_distance < current.distance_m:
                    matches[station["station_id"]] = ParallelRoadMatch(
                        distance_m=best_distance,
                        angle_degrees=angle,
                        coverage_ratio=coverage_ratio,
                        width_code=width_code,
                        source_mesh=mesh,
                        coordinates=coordinates,
                    )
    cache_directory.mkdir(parents=True, exist_ok=True)
    with cache_path.open("x", encoding="utf-8") as output:
        json.dump(
            {
                "cache_key": cache_key,
                "matches": {
                    station_id: {
                        "distance_m": match.distance_m,
                        "angle_degrees": match.angle_degrees,
                        "coverage_ratio": match.coverage_ratio,
                        "width_code": match.width_code,
                        "source_mesh": match.source_mesh,
                        "coordinates": match.coordinates,
                    }
                    for station_id, match in matches.items()
                },
            },
            output,
            ensure_ascii=False,
        )
    return matches


def _line_features_from_geojson_archives(
    raw_directory: Path, prefix: str
) -> dict[str, list[LineFeature]]:
    result: dict[str, list[LineFeature]] = defaultdict(list)
    for pref_code in PREFECTURE_CODES:
        data = _read_geojson_archive(raw_directory / f"{prefix}_{pref_code}.zip")
        for feature in data.get("features", []):
            properties = feature.get("properties") or {}
            if prefix == "n10" and properties.get("N01_009") != "供用中":
                continue
            geometry = feature.get("geometry") or {}
            if geometry.get("type") == "LineString":
                coordinates = tuple(_geometry_points(geometry))
                if len(coordinates) >= 2:
                    result[pref_code].append(
                        LineFeature(
                            coordinates=coordinates,
                            properties=properties,
                            min_lon=min(point[0] for point in coordinates),
                            max_lon=max(point[0] for point in coordinates),
                            min_lat=min(point[1] for point in coordinates),
                            max_lat=max(point[1] for point in coordinates),
                        )
                    )
    return result


def _minimum_line_distance(
    station: Mapping[str, str],
    lines_by_pref: Mapping[str, Sequence[LineFeature]],
) -> float:
    lat, lon = float(station["lat"]), float(station["lon"])
    pref_code = PREFECTURE_CODE_BY_NAME[station["pref"]]
    own_prefecture_lines = lines_by_pref.get(pref_code, ())
    all_lines = [line for pref_lines in lines_by_pref.values() for line in pref_lines]
    if not all_lines:
        return float("inf")
    best = min(
        (
            _distance_to_coordinates(lat, lon, line.coordinates)
            for line in own_prefecture_lines
        ),
        default=float("inf"),
    )
    for line in all_lines:
        nearest_lat = min(max(lat, line.min_lat), line.max_lat)
        nearest_lon = min(max(lon, line.min_lon), line.max_lon)
        if haversine_m(lat, lon, nearest_lat, nearest_lon) >= best:
            continue
        best = min(best, _distance_to_coordinates(lat, lon, line.coordinates))
    return best


def _rings_from_geojson(geometry: Mapping[str, Any]):
    geometry_type = geometry.get("type")
    coordinates = geometry.get("coordinates") or []
    polygons = [coordinates] if geometry_type == "Polygon" else coordinates if geometry_type == "MultiPolygon" else []
    for polygon in polygons:
        if polygon:
            yield tuple((float(point[0]), float(point[1])) for point in polygon[0])


def _a33_rings(path: Path) -> list[tuple[tuple[float, float], ...]]:
    rings: list[tuple[tuple[float, float], ...]] = []
    curves: dict[str, tuple[tuple[float, float], ...]] = {}
    with zipfile.ZipFile(path) as archive:
        members = [name for name in archive.namelist() if name.endswith(".xml") and "KS-META" not in name]
        if len(members) != 1:
            raise ValueError(f"{path}: expected one A33 XML")
        with archive.open(members[0]) as source:
            for _, element in ElementTree.iterparse(source, events=("end",)):
                name = _local_name(element.tag)
                if name == "Curve":
                    position = next(
                        (child for child in element.iter() if _local_name(child.tag) == "posList"),
                        None,
                    )
                    if position is not None and position.text:
                        values = [float(value) for value in position.text.split()]
                        if len(values) % 2:
                            raise ValueError(f"{path}: GML posList has an odd value count")
                        curves[_gml_id(element)] = tuple(
                            (values[index + 1], values[index])
                            for index in range(0, len(values), 2)
                        )
                    # The posList must remain attached until this Curve end
                    # event.  Clearing every child end event earlier makes all
                    # A33 geometries silently disappear.
                    element.clear()
                elif name == "Surface":
                    references = [
                        _href(child)
                        for child in element.iter()
                        if _local_name(child.tag) == "curveMember"
                    ]
                    coordinates: list[tuple[float, float]] = []
                    for reference in references:
                        curve = curves.pop(reference, ())
                        if coordinates and curve and coordinates[-1] == curve[0]:
                            coordinates.extend(curve[1:])
                        else:
                            coordinates.extend(curve)
                    if len(coordinates) >= 3:
                        rings.append(tuple(coordinates))
                    element.clear()
    return rings


def _load_hazard_rings(raw_directory: Path) -> HazardIndex:
    result: dict[str, list[tuple[tuple[float, float], ...]]] = defaultdict(list)
    source_by_prefecture: dict[str, str] = {}
    for pref_code in PREFECTURE_CODES:
        result[pref_code].extend(_a33_rings(raw_directory / f"a33_{pref_code}.zip"))
        a33_count = len(result[pref_code])
        a48_path = raw_directory / f"a48_{pref_code}.zip"
        if a48_path.exists():
            with zipfile.ZipFile(a48_path) as archive:
                has_geojson = any(
                    name.endswith(".geojson") for name in archive.namelist()
                )
            if has_geojson:
                data = _read_geojson_archive(a48_path)
                for feature in data.get("features", []):
                    result[pref_code].extend(
                        _rings_from_geojson(feature.get("geometry") or {})
                    )
            else:
                # A48 packaging is not uniform across prefectures.  Some
                # archives contain only the equivalent JPGIS/GML geometry;
                # others contain a no-feature notice only.  A33 remains the
                # complete nationwide hazard baseline in the latter case.
                with zipfile.ZipFile(a48_path) as archive:
                    has_source_xml = any(
                        name.endswith(".xml") and "KS-META" not in name
                        for name in archive.namelist()
                    )
                if has_source_xml:
                    result[pref_code].extend(_a33_rings(a48_path))
        source_by_prefecture[pref_code] = (
            "A33+A48" if len(result[pref_code]) > a33_count else "A33-only"
        )
    cells: dict[
        str,
        dict[tuple[int, int], list[tuple[tuple[float, float], ...]]],
    ] = defaultdict(lambda: defaultdict(list))
    for pref_code, rings in result.items():
        for ring in rings:
            min_lon = min(point[0] for point in ring)
            max_lon = max(point[0] for point in ring)
            min_lat = min(point[1] for point in ring)
            max_lat = max(point[1] for point in ring)
            for lon_cell in range(
                floor(min_lon / HAZARD_GRID_DEGREES),
                floor(max_lon / HAZARD_GRID_DEGREES) + 1,
            ):
                for lat_cell in range(
                    floor(min_lat / HAZARD_GRID_DEGREES),
                    floor(max_lat / HAZARD_GRID_DEGREES) + 1,
                ):
                    cells[pref_code][(lon_cell, lat_cell)].append(ring)
    return HazardIndex(
        rings_by_cell={
            pref_code: {
                cell: tuple(rings) for cell, rings in pref_cells.items()
            }
            for pref_code, pref_cells in cells.items()
        },
        ring_count=sum(len(rings) for rings in result.values()),
        source_by_prefecture=source_by_prefecture,
    )


def _orientation(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(a, b, c, d) -> bool:
    o1, o2, o3, o4 = (_orientation(a, b, c), _orientation(a, b, d), _orientation(c, d, a), _orientation(c, d, b))
    epsilon = 1e-12

    def has_opposite_signs(first: float, second: float) -> bool:
        return (first < -epsilon and second > epsilon) or (
            first > epsilon and second < -epsilon
        )

    def is_on_segment(start, end, point) -> bool:
        return (
            min(start[0], end[0]) - epsilon
            <= point[0]
            <= max(start[0], end[0]) + epsilon
            and min(start[1], end[1]) - epsilon
            <= point[1]
            <= max(start[1], end[1]) + epsilon
        )

    if has_opposite_signs(o1, o2) and has_opposite_signs(o3, o4):
        return True
    return (
        (abs(o1) <= epsilon and is_on_segment(a, b, c))
        or (abs(o2) <= epsilon and is_on_segment(a, b, d))
        or (abs(o3) <= epsilon and is_on_segment(c, d, a))
        or (abs(o4) <= epsilon and is_on_segment(c, d, b))
    )


def _point_in_ring(point: tuple[float, float], ring: Sequence[tuple[float, float]]) -> bool:
    x, y = point
    inside = False
    previous = ring[-1]
    for current in ring:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > y) != (y2 > y):
            intersection = (x2 - x1) * (y - y1) / (y2 - y1) + x1
            if x < intersection:
                inside = not inside
        previous = current
    return inside


def _line_crosses_ring(
    coordinates: Sequence[tuple[float, float]], ring: Sequence[tuple[float, float]]
) -> bool:
    if not coordinates or not ring:
        return False
    if any(_point_in_ring(point, ring) for point in coordinates):
        return True
    return any(
        _segments_intersect(start, end, boundary_start, boundary_end)
        for start, end in zip(coordinates, coordinates[1:])
        for boundary_start, boundary_end in zip(ring, ring[1:])
    )


def _parallel_road_crosses_hazard(
    station: Mapping[str, str],
    match: ParallelRoadMatch | None,
    hazard_index: HazardIndex,
) -> int:
    if match is None:
        # No parallel route means there is no route to classify as crossing;
        # route independence is handled separately by the scorer.
        return 0
    pref_code = PREFECTURE_CODE_BY_NAME[station["pref"]]
    min_lon = min(point[0] for point in match.coordinates)
    max_lon = max(point[0] for point in match.coordinates)
    min_lat = min(point[1] for point in match.coordinates)
    max_lat = max(point[1] for point in match.coordinates)
    candidate_rings: list[tuple[tuple[float, float], ...]] = []
    seen: set[int] = set()
    pref_cells = hazard_index.rings_by_cell.get(pref_code, {})
    for lon_cell in range(
        floor(min_lon / HAZARD_GRID_DEGREES),
        floor(max_lon / HAZARD_GRID_DEGREES) + 1,
    ):
        for lat_cell in range(
            floor(min_lat / HAZARD_GRID_DEGREES),
            floor(max_lat / HAZARD_GRID_DEGREES) + 1,
        ):
            for ring in pref_cells.get((lon_cell, lat_cell), ()):
                identity = id(ring)
                if identity not in seen:
                    seen.add(identity)
                    candidate_rings.append(ring)
    for ring in candidate_rings:
        if not ring:
            continue
        ring_min_lon = min(point[0] for point in ring)
        ring_max_lon = max(point[0] for point in ring)
        ring_min_lat = min(point[1] for point in ring)
        ring_max_lat = max(point[1] for point in ring)
        if max_lon < ring_min_lon or ring_max_lon < min_lon or max_lat < ring_min_lat or ring_max_lat < min_lat:
            continue
        if _line_crosses_ring(match.coordinates, ring):
            return 1
    return 0


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.table_depth = 0
        self.in_cell = False
        self.cell_text: list[str] = []
        self.row: list[str] = []
        self.rows: list[list[str]] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "table":
            self.table_depth += 1
        elif self.table_depth and tag == "tr":
            self.row = []
        elif self.table_depth and tag in ("td", "th"):
            self.in_cell = True
            self.cell_text = []

    def handle_endtag(self, tag: str) -> None:
        if self.table_depth and tag in ("td", "th") and self.in_cell:
            self.row.append("".join(self.cell_text).strip())
            self.in_cell = False
        elif self.table_depth and tag == "tr" and self.row:
            self.rows.append(self.row)
        elif tag == "table" and self.table_depth:
            self.table_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_cell:
            self.cell_text.append(data)


def _normalize_freight_name(value: str) -> str:
    value = re.sub(r"\s+", "", value)
    value = value.replace("ターミナル", "").replace("駅", "")
    return value


def _official_timetable_line(document: str, station_name: str) -> str:
    flexible_name = r"\s*".join(re.escape(character) for character in station_name)
    match = re.search(
        flexible_name + r"\s*\(\s*([^()\n]*?線)\s*\)", document
    )
    return "" if match is None else re.sub(r"\s+", "", match.group(1))


def _parse_current_freight_names(document: str) -> dict[str, bool]:
    parser = _TableParser()
    parser.feed(document)
    current_prefecture = ""
    result: dict[str, bool] = {}
    for row in parser.rows:
        cells = [re.sub(r"\s+", "", cell) for cell in row]
        if not cells or "駅名" in cells:
            continue
        if re.fullmatch(r".+[都道府県]", cells[0]):
            if cells[0] not in PREFECTURE_CODE_BY_NAME:
                current_prefecture = ""
                continue
            current_prefecture = cells[0]
            station_name = cells[1] if len(cells) > 1 else ""
        elif current_prefecture and len(cells) >= 8:
            station_name = cells[0]
        else:
            continue
        if not station_name or station_name.startswith("〒"):
            continue
        normalized = _normalize_freight_name(station_name)
        if normalized:
            result[normalized] = "ORS" not in station_name and "営業所" not in station_name
    return result


def _current_freight_names(raw_directory: Path) -> dict[str, bool]:
    result = _parse_current_freight_names(
        (raw_directory / "jrfreight_area.html").read_text(encoding="utf-8")
    )
    if len(result) < 20:
        raise ValueError("JR Freight station table could not be parsed reliably")
    return result


def _load_freight_hubs(raw_directory: Path) -> list[FreightHub]:
    current_names = _current_freight_names(raw_directory)
    timetable = (raw_directory / "jrfreight_timetable_text.txt").read_text(
        encoding="utf-8"
    )
    hubs: list[FreightHub] = []
    for pref_code in PREFECTURE_CODES:
        root = ElementTree.fromstring(_xml_member(raw_directory / f"p31_{pref_code}.zip", name_contains="_e.xml"))
        points: dict[str, tuple[float, float]] = {}
        for element in root.iter():
            if _local_name(element.tag) != "Point":
                continue
            position = next((child for child in element.iter() if _local_name(child.tag) == "pos"), None)
            if position is not None and position.text:
                points[_gml_id(element)] = _parse_pos(position.text)
        for element in root.iter():
            if _local_name(element.tag) != "LogisticsHub" or _child_text(element, "lht") != "3":
                continue
            location = next((child for child in element if _local_name(child.tag) == "loc"), None)
            point_id = _href(location) if location is not None else ""
            name = _child_text(element, "nlh")
            category = _child_text(element, "lhc")
            normalized = _normalize_freight_name(name)
            if normalized not in current_names or point_id not in points:
                continue
            lat, lon = points[point_id]
            hubs.append(
                FreightHub(
                    name=name,
                    category=category,
                    lat=lat,
                    lon=lon,
                    rail_service=current_names[normalized] and category == "31",
                    official_line=_official_timetable_line(timetable, name),
                )
            )
    if not hubs or not any(hub.rail_service for hub in hubs):
        raise ValueError("no current freight hubs matched the official P31 points")
    return hubs


def _load_ports(raw_directory: Path) -> list[dict[str, float | str]]:
    root = ElementTree.fromstring(_xml_member(raw_directory / "c02.zip", name_contains="C02-14-g.xml"))
    points: dict[str, tuple[float, float]] = {}
    for element in root.iter():
        if _local_name(element.tag) != "Point":
            continue
        position = next((child for child in element.iter() if _local_name(child.tag) == "pos"), None)
        if position is not None and position.text:
            points[_gml_id(element)] = _parse_pos(position.text)
    ports: list[dict[str, float | str]] = []
    for element in root.iter():
        if _local_name(element.tag) != "PortAndHarbor":
            continue
        location = next((child for child in element if _local_name(child.tag) == "position"), None)
        point_id = _href(location) if location is not None else ""
        if point_id in points:
            lat, lon = points[point_id]
            ports.append({"name": _child_text(element, "portName"), "lat": lat, "lon": lon})
    return ports


def _nearest_point_distance(
    station: Mapping[str, str], points: Sequence[Mapping[str, Any] | FreightHub]
) -> float:
    lat, lon = float(station["lat"]), float(station["lon"])

    return min(
        (
            haversine_m(lat, lon, *_point_coordinates(point))
            for point in points
        ),
        default=float("inf"),
    )


def _point_coordinates(
    point: Mapping[str, Any] | FreightHub,
) -> tuple[float, float]:
    if isinstance(point, FreightHub):
        return point.lat, point.lon
    return float(point["lat"]), float(point["lon"])


def _point_name(point: Mapping[str, Any] | FreightHub) -> str:
    if isinstance(point, FreightHub):
        return point.name
    return str(point.get("name", ""))


def _freight_service_evidence(
    station: Mapping[str, str],
    hubs: Sequence[FreightHub],
    rail_context: RailContext,
) -> tuple[int, str, float]:
    """Match only station-local, current rail-freight evidence.

    A freight terminal name on one route is not evidence that every passenger
    station carrying the same broad route name has freight service.  The
    station must instead be within 3km of an active rail freight hub and, when
    the timetable states a line, carry that same line.
    """
    station_id = station["station_id"]
    station_lines = set(rail_context.station_lines[station_id])
    candidates: list[tuple[float, FreightHub]] = []
    for hub in hubs:
        if not hub.rail_service:
            continue
        if hub.official_line and hub.official_line not in station_lines:
            continue
        distance = haversine_m(
            float(station["lat"]), float(station["lon"]), hub.lat, hub.lon
        )
        if distance <= 3_000:
            candidates.append((distance, hub))
    if not candidates:
        return 0, "", float("inf")
    distance, hub = min(candidates, key=lambda item: (item[0], item[1].name))
    line = hub.official_line or "line-not-printed"
    return 1, f"{hub.name}/{line}/{distance:.1f}m", distance


def _facility_road_connection(
    station: Mapping[str, str],
    facilities: Sequence[Mapping[str, Any] | FreightHub],
    logistics_roads: Mapping[str, Sequence[LineFeature]],
) -> tuple[float, str]:
    """Return a conservative same-road-feature connection to a nearby hub."""
    station_lat, station_lon = float(station["lat"]), float(station["lon"])
    nearby = []
    for facility in facilities:
        facility_lat, facility_lon = _point_coordinates(facility)
        direct_distance = haversine_m(
            station_lat, station_lon, facility_lat, facility_lon
        )
        if direct_distance <= FREIGHT_CONNECTION_RADIUS_M:
            nearby.append((direct_distance, facility, facility_lat, facility_lon))
    if not nearby:
        return float("inf"), ""

    candidates: list[tuple[float, str]] = []
    for pref_lines in logistics_roads.values():
        for line in pref_lines:
            nearest_station_lat = min(max(station_lat, line.min_lat), line.max_lat)
            nearest_station_lon = min(max(station_lon, line.min_lon), line.max_lon)
            if (
                haversine_m(
                    station_lat,
                    station_lon,
                    nearest_station_lat,
                    nearest_station_lon,
                )
                > LOGISTICS_ROAD_ACCESS_RADIUS_M
            ):
                continue
            station_road_distance = _distance_to_coordinates(
                station_lat, station_lon, line.coordinates
            )
            if station_road_distance > LOGISTICS_ROAD_ACCESS_RADIUS_M:
                continue
            for direct_distance, facility, facility_lat, facility_lon in nearby:
                nearest_facility_lat = min(
                    max(facility_lat, line.min_lat), line.max_lat
                )
                nearest_facility_lon = min(
                    max(facility_lon, line.min_lon), line.max_lon
                )
                if (
                    haversine_m(
                        facility_lat,
                        facility_lon,
                        nearest_facility_lat,
                        nearest_facility_lon,
                    )
                    > LOGISTICS_ROAD_ACCESS_RADIUS_M
                ):
                    continue
                facility_road_distance = _distance_to_coordinates(
                    facility_lat, facility_lon, line.coordinates
                )
                if facility_road_distance <= LOGISTICS_ROAD_ACCESS_RADIUS_M:
                    candidates.append(
                        (
                            direct_distance,
                            f"{_point_name(facility)}/same-important-logistics-road",
                        )
                    )
    if not candidates:
        return float("inf"), ""
    return min(candidates, key=lambda item: (item[0], item[1]))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_source_digest(sources: Sequence[Mapping[str, Any]]) -> str:
    normalized = [
        {
            "filename": str(source["filename"]),
            "url": str(source["url"]),
            "sha256": str(source["sha256"]),
            "size_bytes": int(source["size_bytes"]),
        }
        for source in sources
    ]
    normalized.sort(key=lambda source: source["filename"])
    return hashlib.sha256(
        json.dumps(
            normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def verify_source_lock(
    station_master_path: Path,
    raw_directory: Path,
    source_lock_path: Path,
    *,
    reference_directory: Path | None = None,
) -> dict[str, str]:
    """Verify the tracked snapshot lock, manifests, and every raw source file."""
    lock = json.loads(source_lock_path.read_text(encoding="utf-8"))
    expected_station_hash = str(lock.get("station_master_sha256", ""))
    if _sha256(station_master_path) != expected_station_hash:
        raise ValueError("station master does not match the pinned impact source lock")
    manifests = lock.get("manifests")
    if not isinstance(manifests, dict) or not manifests:
        raise ValueError("impact source lock does not contain manifests")
    reference_files = lock.get("reference_files")
    if not isinstance(reference_files, dict) or not reference_files:
        raise ValueError("impact source lock does not contain reference files")
    reference_root = (
        source_lock_path.parent
        if reference_directory is None
        else reference_directory
    )
    for filename, expected_hash in reference_files.items():
        path = reference_root / filename
        if _sha256(path) != str(expected_hash):
            raise ValueError(f"{path} SHA-256 does not match the source lock")

    verified_files: dict[str, str] = {}
    for manifest_name, expectation in manifests.items():
        manifest_path = raw_directory / manifest_name
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        sources = manifest.get("sources")
        if not isinstance(sources, list):
            raise ValueError(f"{manifest_path} does not contain a source list")
        if len(sources) != int(expectation["source_count"]):
            raise ValueError(f"{manifest_path} source count does not match the lock")
        if _canonical_source_digest(sources) != expectation["sources_sha256"]:
            raise ValueError(f"{manifest_path} source entries do not match the lock")
        for source in sources:
            filename = str(source["filename"])
            expected_hash = str(source["sha256"])
            if filename in verified_files:
                if verified_files[filename] != expected_hash:
                    raise ValueError(
                        f"{filename} has conflicting hashes across manifests"
                    )
                continue
            path = raw_directory / filename
            if path.stat().st_size != int(source["size_bytes"]):
                raise ValueError(f"{path} size does not match its manifest")
            if _sha256(path) != expected_hash:
                raise ValueError(f"{path} SHA-256 does not match its manifest")
            verified_files[filename] = expected_hash
    return verified_files


def build_impact_indicators(
    station_master_path: str | Path,
    raw_directory: str | Path,
    *,
    reference_directory: str | Path,
    cache_directory: str | Path,
    source_lock_path: str | Path,
) -> ImpactIndicatorBuildResult:
    """Build complete station indicators and their station-level audit evidence."""
    station_path = Path(station_master_path)
    raw_path = Path(raw_directory)
    reference_path = Path(reference_directory)
    cache_path = Path(cache_directory)
    source_lock = Path(source_lock_path)
    verified_sources = verify_source_lock(
        station_path,
        raw_path,
        source_lock,
        reference_directory=reference_path,
    )
    stations = _read_stations(station_path)
    station_ids = [row["station_id"] for row in stations]

    elderly_points, age_aggregated = _load_census_points(
        raw_path, archive_prefix="census_age", columns=ELDERLY_COLUMNS
    )
    student_points, student_aggregated = _load_census_points(
        raw_path, archive_prefix="census_student", columns=(STUDENT_COLUMN,)
    )
    elderly = _station_value_map(
        stations, elderly_points, radius_m=POPULATION_RADIUS_M, value_field="value"
    )
    students = _station_value_map(
        stations, student_points, radius_m=POPULATION_RADIUS_M, value_field="value"
    )

    shelter_points, shelter_metrics = _load_shelters(raw_path, reference_path)
    unknown_shelter_station_ids = sorted(
        set(shelter_metrics["shelter_supplemented_station_ids"]) - set(station_ids)
    )
    if unknown_shelter_station_ids:
        raise ValueError(
            "shelter coverage references unknown station IDs: "
            f"{unknown_shelter_station_ids}"
        )
    hospital_points, corrected_hospital_count = _load_hospitals(
        raw_path, reference_path
    )
    shelters = _station_value_map(
        stations, shelter_points, radius_m=FACILITY_RADIUS_M
    )
    hospitals = _station_value_map(
        stations, hospital_points, radius_m=FACILITY_RADIUS_M
    )
    administrative = _station_value_map(
        stations,
        _load_administrative_facilities(raw_path),
        radius_m=FACILITY_RADIUS_M,
    )

    rail = _build_rail_context(stations, raw_path)
    bus_stops = _load_bus_stops(raw_path)
    bus_routes = _bus_route_sets(stations, bus_stops)
    parallel_roads = _parallel_road_matches(
        stations, rail, raw_path, cache_path, verified_sources
    )
    emergency_roads = _line_features_from_geojson_archives(raw_path, "n10")
    logistics_roads = _line_features_from_geojson_archives(raw_path, "n12")
    hazards = _load_hazard_rings(raw_path)
    freight_hubs = _load_freight_hubs(raw_path)
    ports = _load_ports(raw_path)

    indicator_rows: list[dict[str, str | int | float]] = []
    audit_rows: list[dict[str, str | float]] = []
    for station in stations:
        station_id = station["station_id"]
        has_bus, bus_evidence = _alternative_bus(
            station_id, bus_routes, rail.adjacent_station_ids
        )
        parallel = parallel_roads.get(station_id)
        emergency_distance = _minimum_line_distance(station, emergency_roads)
        logistics_distance = _minimum_line_distance(station, logistics_roads)
        has_freight, freight_evidence, service_hub_distance = (
            _freight_service_evidence(station, freight_hubs, rail)
        )
        freight_distance = _nearest_point_distance(station, freight_hubs)
        port_distance = _nearest_point_distance(station, ports)
        road_connection_distance, connection_evidence = _facility_road_connection(
            station, (*freight_hubs, *ports), logistics_roads
        )
        if has_freight:
            freight_or_port_distance = service_hub_distance
            has_connection = 1
            connection_evidence = freight_evidence
        else:
            freight_or_port_distance = road_connection_distance
            has_connection = int(road_connection_distance <= FREIGHT_CONNECTION_RADIUS_M)
        # For stations with no freight role there is no rail freight to
        # substitute, so the impact-oriented "substitution impossible" item
        # must remain zero.  Freight-relevant stations require access to an
        # official important logistics road within 2km.
        truck_possible = int(
            not (has_freight or has_connection)
            or logistics_distance <= LOGISTICS_ROAD_ACCESS_RADIUS_M
        )
        indicator_rows.append(
            {
                "station_id": station_id,
                "elderly_population_1km": elderly[station_id],
                "student_population_1km": students[station_id],
                "next_station_distance_m": rail.next_distance_m[station_id],
                "has_alternative_bus": has_bus,
                "evacuation_shelter_count_1km": shelters[station_id],
                "hospital_count_1km": hospitals[station_id],
                "administrative_facility_count_1km": administrative[station_id],
                "has_parallel_road": int(parallel is not None),
                "parallel_road_crosses_hazard_zone": _parallel_road_crosses_hazard(
                    station, parallel, hazards
                ),
                "has_emergency_transport_road_connection": int(
                    emergency_distance <= EMERGENCY_ROAD_CONNECTION_RADIUS_M
                ),
                "distance_to_parallel_road_m": ""
                if parallel is None
                else parallel.distance_m,
                "has_freight_service": has_freight,
                "has_freight_or_port_connection": has_connection,
                "truck_substitution_possible": truck_possible,
            }
        )
        audit_rows.append(
            {
                "station_id": station_id,
                "adjacent_station_ids": "|".join(rail.adjacent_station_ids[station_id]),
                "alternative_bus_route": bus_evidence,
                "parallel_road_source_mesh": "" if parallel is None else parallel.source_mesh,
                "parallel_road_width_code": "" if parallel is None else parallel.width_code,
                "parallel_road_angle_degrees": "" if parallel is None else parallel.angle_degrees,
                "parallel_road_coverage_ratio": ""
                if parallel is None
                else parallel.coverage_ratio,
                "emergency_road_distance_m": emergency_distance,
                "freight_service_evidence": freight_evidence,
                "freight_or_port_distance_m": ""
                if not isfinite(freight_or_port_distance)
                else freight_or_port_distance,
                "freight_or_port_connection_evidence": connection_evidence,
                "important_logistics_road_distance_m": logistics_distance,
            }
        )

    if [row["station_id"] for row in indicator_rows] != station_ids:
        raise ValueError("indicator rows are not in station-master order")
    if any(set(row) != set(IMPACT_INPUT_COLUMNS) for row in indicator_rows):
        raise ValueError("indicator output does not match the fixed input contract")
    metrics: dict[str, int | float | str] = {
        "station_count": len(stations),
        "census_age_aggregated_meshes": age_aggregated,
        "census_student_aggregated_meshes": student_aggregated,
        "bus_stop_count": len(bus_stops),
        "verified_raw_source_count": len(verified_sources),
        "parallel_road_station_count": len(parallel_roads),
        "active_freight_hub_count": len(freight_hubs),
        "freight_service_station_count": sum(
            int(row["has_freight_service"]) for row in indicator_rows
        ),
        "freight_or_port_connected_station_count": sum(
            int(row["has_freight_or_port_connection"]) for row in indicator_rows
        ),
        "truck_substitution_possible_station_count": sum(
            int(row["truck_substitution_possible"]) for row in indicator_rows
        ),
        "port_count_all_official_classes": len(ports),
        "hospital_coordinate_correction_count": corrected_hospital_count,
        "hazard_ring_count": hazards.ring_count,
        "hazard_baseline": "A33-2025 landslide warning zones; A48-2021 disaster hazard areas where geometry is published; flood and tsunami inundation are excluded",
        "hazard_source_by_prefecture": {
            PREFECTURE_NAMES[code]: source
            for code, source in hazards.source_by_prefecture.items()
        },
        "rail_route_restricted_fallback_count": len(
            rail.route_restricted_fallback_station_ids
        ),
        "rail_route_restricted_fallback_station_ids": "|".join(
            rail.route_restricted_fallback_station_ids
        ),
        "population_method": "500m mesh centroid within 1km",
        "snapshot_policy": "2020 census plus latest pinned official infrastructure sources",
        **shelter_metrics,
    }
    return ImpactIndicatorBuildResult(
        indicator_rows=tuple(indicator_rows),
        audit_rows=tuple(audit_rows),
        metrics=metrics,
    )


def _write_csv_exclusive(
    path: str | Path,
    rows: Iterable[Mapping[str, Any]],
    columns: Sequence[str],
) -> int:
    output_rows = list(rows)
    if not output_rows:
        raise ValueError("refusing to write an empty CSV")
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(output_rows)
    return len(output_rows)


def write_indicator_csv(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> int:
    return _write_csv_exclusive(path, rows, IMPACT_INPUT_COLUMNS)


def write_audit_csv(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> int:
    return _write_csv_exclusive(path, rows, AUDIT_COLUMNS)


def write_metrics_json(path: str | Path, metrics: Mapping[str, Any]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as output:
        json.dump(dict(metrics), output, ensure_ascii=False, indent=2, sort_keys=True)
        output.write("\n")
