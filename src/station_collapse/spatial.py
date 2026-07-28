"""Dependency-free radius joins for station and point records."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from math import asin, ceil, cos, isfinite, radians, sin, sqrt
from typing import Any

EARTH_RADIUS_M = 6_371_008.8
METERS_PER_LATITUDE_DEGREE = 111_320.0


def _coordinate(record: Mapping[str, Any], field: str) -> float:
    try:
        value = float(record[field])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a finite number") from exc
    if not isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    if field == "lat" and not -90 <= value <= 90:
        raise ValueError("lat must be between -90 and 90")
    if field == "lon" and not -180 <= value <= 180:
        raise ValueError("lon must be between -180 and 180")
    return value


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle distance in metres."""
    lat1_r, lon1_r, lat2_r, lon2_r = map(radians, (lat1, lon1, lat2, lon2))
    delta_lat = lat2_r - lat1_r
    delta_lon = lon2_r - lon1_r
    a = sin(delta_lat / 2) ** 2 + cos(lat1_r) * cos(lat2_r) * sin(
        delta_lon / 2
    ) ** 2
    return 2 * EARTH_RADIUS_M * asin(sqrt(min(1.0, a)))


def spatial_join(
    stations: Iterable[Mapping[str, Any]],
    points: Iterable[Mapping[str, Any]],
    radius_m: float,
    *,
    value_field: str | None = None,
) -> list[dict[str, int | float | str]]:
    """Count and optionally sum point values within a station radius.

    Missing coordinates and non-numeric values are rejected instead of being
    silently treated as zero. A result row is emitted for every station.
    """
    if not isfinite(radius_m) or radius_m <= 0:
        raise ValueError("radius_m must be a positive finite number")

    cell_degrees = radius_m / METERS_PER_LATITUDE_DEGREE
    buckets: dict[tuple[int, int], list[tuple[float, float, float]]] = defaultdict(
        list
    )
    for point in points:
        lat = _coordinate(point, "lat")
        lon = _coordinate(point, "lon")
        value = 0.0
        if value_field is not None:
            value = _coordinate(point, value_field)
        buckets[(int(lat // cell_degrees), int(lon // cell_degrees))].append(
            (lat, lon, value)
        )

    results: list[dict[str, int | float | str]] = []
    seen_station_ids: set[str] = set()
    for station in stations:
        station_id = str(station.get("station_id", "")).strip()
        if not station_id:
            raise ValueError("station_id must be a non-empty string")
        if station_id in seen_station_ids:
            raise ValueError(f"duplicate station_id: {station_id}")
        seen_station_ids.add(station_id)

        lat = _coordinate(station, "lat")
        lon = _coordinate(station, "lon")
        lat_cell = int(lat // cell_degrees)
        lon_cell = int(lon // cell_degrees)
        longitude_span = ceil(1 / max(cos(radians(lat)), 0.01)) + 1

        count = 0
        value_sum = 0.0
        # A degree of latitude is slightly shorter than the conservative
        # indexing constant at Japan's latitude. Search two neighbouring
        # latitude cells so a point just inside the haversine radius cannot be
        # omitted at a cell boundary.
        for lat_offset in range(-2, 3):
            for lon_offset in range(-longitude_span, longitude_span + 1):
                candidates = buckets.get(
                    (lat_cell + lat_offset, lon_cell + lon_offset), ()
                )
                for point_lat, point_lon, value in candidates:
                    if haversine_m(lat, lon, point_lat, point_lon) <= radius_m:
                        count += 1
                        value_sum += value

        row: dict[str, int | float | str] = {
            "station_id": station_id,
            "count": count,
        }
        if value_field is not None:
            row["value_sum"] = value_sum
        results.append(row)

    return results
