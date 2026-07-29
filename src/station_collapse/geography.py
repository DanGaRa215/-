"""Static geography features.

These describe where a station sits in the network and are fixed over the study
period, so unlike population or facility counts they carry no vintage risk: the
distance between two stations in 2014 is the same fact it was in 1999.
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from station_collapse.spatial import haversine_m

# The prefectural centre used for "distance to the regional core". These are the
# main stations of each prefecture inside the JR East area.
PREFECTURE_CENTRES = {
    "青森県": "青森",
    "岩手県": "盛岡",
    "宮城県": "仙台",
    "秋田県": "秋田",
    "山形県": "山形",
    "福島県": "福島",
    "茨城県": "水戸",
    "栃木県": "宇都宮",
    "群馬県": "前橋",
    "埼玉県": "大宮",
    "千葉県": "千葉",
    "東京都": "東京",
    "神奈川県": "横浜",
    "新潟県": "新潟",
    "山梨県": "甲府",
    "長野県": "長野",
    "静岡県": "熱海",
}
TOKYO_STATION = "東京"


def load_stations(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        rows = list(csv.DictReader(source))
    for row in rows:
        row["lat"] = float(row["lat"])
        row["lon"] = float(row["lon"])
        row["lines"] = [part for part in row["line_name"].split("|") if part]
    return rows


def _nearest_on_shared_line(
    station: dict[str, Any], by_line: dict[str, list[dict[str, Any]]]
) -> float | None:
    """Distance to the closest other station sharing one of its lines.

    The rail geometry is not traced; the straight-line distance to the nearest
    same-line neighbour stands in for the gap to the next station, which is what
    matters for whether a station can be skipped.
    """
    best: float | None = None
    for line in station["lines"]:
        for other in by_line.get(line, ()):
            if other["station_id"] == station["station_id"]:
                continue
            distance = haversine_m(
                station["lat"], station["lon"], other["lat"], other["lon"]
            )
            if best is None or distance < best:
                best = distance
    return best


def build_geography_features(station_master: str | Path) -> list[dict[str, Any]]:
    stations = load_stations(station_master)
    by_line: dict[str, list[dict[str, Any]]] = {}
    by_name: dict[str, dict[str, Any]] = {}
    for station in stations:
        for line in station["lines"]:
            by_line.setdefault(line, []).append(station)
        by_name.setdefault(station["station_name"], station)

    tokyo = by_name.get(TOKYO_STATION)
    rows: list[dict[str, Any]] = []
    for station in stations:
        neighbour = _nearest_on_shared_line(station, by_line)
        centre_name = PREFECTURE_CENTRES.get(station["pref"])
        centre = by_name.get(centre_name) if centre_name else None

        rows.append(
            {
                "station_id": station["station_id"],
                # Station type, read off the lines that meet there. A Shinkansen
                # stop is a different kind of place from a local halt even when
                # its local ridership is small.
                "is_shinkansen": float(
                    any("新幹線" in line for line in station["lines"])
                ),
                # An isolated station with no same-line neighbour keeps a flag
                # rather than a fabricated distance.
                "next_station_m": 0.0 if neighbour is None else neighbour,
                "next_station_missing": 1.0 if neighbour is None else 0.0,
                "distance_to_centre_km": (
                    haversine_m(
                        station["lat"], station["lon"], centre["lat"], centre["lon"]
                    )
                    / 1000
                    if centre
                    else 0.0
                ),
                "distance_to_tokyo_km": (
                    haversine_m(station["lat"], station["lon"], tokyo["lat"], tokyo["lon"])
                    / 1000
                    if tokyo
                    else 0.0
                ),
            }
        )
    return rows


def load_geography_features(path: str | Path) -> dict[str, dict[str, float]]:
    features: dict[str, dict[str, float]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            station_id = row.pop("station_id")
            features[station_id] = {key: float(value) for key, value in row.items()}
    return features
