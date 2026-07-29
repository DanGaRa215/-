"""Feature construction for the collapse model.

Every feature for base year t is built from data published up to and including
t. Nothing from t+1 onward may enter a feature, because the label is defined on
t+5 and any later input would leak the answer.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from math import isfinite, sqrt
from pathlib import Path
from typing import Any

# Utilisation features look three years back, so a sample needs t-3 .. t.
FEATURE_LOOKBACK = 3
# A station is "flat" — and therefore in the early-detection subsample — when its
# three-year change stays inside this band. Past trend carries no signal there.
EARLY_DETECTION_BAND = 0.05


def _slope(values: list[float]) -> float:
    """Least-squares slope over equally spaced points, scaled by the mean.

    Dividing by the mean makes the trend comparable between a 200-rider station
    and a 200,000-rider one.
    """
    n = len(values)
    mean_x = (n - 1) / 2
    mean_y = sum(values) / n
    denominator = sum((index - mean_x) ** 2 for index in range(n))
    if denominator == 0 or mean_y == 0:
        return 0.0
    numerator = sum((index - mean_x) * (value - mean_y) for index, value in enumerate(values))
    return (numerator / denominator) / mean_y


def _coefficient_of_variation(values: list[float]) -> float:
    n = len(values)
    mean = sum(values) / n
    if mean == 0:
        return 0.0
    variance = sum((value - mean) ** 2 for value in values) / n
    return sqrt(variance) / mean


def _decline_streak(series: dict[int, float], base_year: int) -> int:
    """Consecutive years of decline ending at the base year."""
    streak = 0
    year = base_year
    while year - 1 in series and year in series:
        if series[year] < series[year - 1]:
            streak += 1
            year -= 1
        else:
            break
    return streak


def load_panel(path: str | Path) -> dict[str, dict[int, int]]:
    """Load ridership_panel.csv into {station_id: {year: riders}}.

    Unpublished years are absent from the mapping rather than present as zero.
    """
    series: dict[str, dict[int, int]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            if row["riders"] == "":
                continue
            series.setdefault(row["station_id"], {})[int(row["fiscal_year"])] = int(
                row["riders"]
            )
    return series


def load_line_counts(station_master: str | Path) -> dict[str, int]:
    """Number of lines meeting at each station, from the pipe-joined line_name."""
    counts: dict[str, int] = {}
    with Path(station_master).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            lines = [part for part in row["line_name"].split("|") if part]
            counts[row["station_id"]] = len(lines)
    return counts


def yearly_totals_from_panel(series: dict[str, dict[int, int]]) -> dict[int, int]:
    totals: dict[int, int] = {}
    for by_year in series.values():
        for year, riders in by_year.items():
            totals[year] = totals.get(year, 0) + riders
    return totals


def utilisation_features(
    by_year: dict[int, int],
    totals: dict[int, int],
    base_year: int,
    band: float = EARLY_DETECTION_BAND,
) -> dict[str, float] | None:
    """Features for one station at one base year, or None when history is short."""
    window = list(range(base_year - FEATURE_LOOKBACK, base_year + 1))
    if any(year not in by_year for year in window):
        return None
    if any(totals.get(year, 0) <= 0 for year in window):
        return None

    riders = [float(by_year[year]) for year in window]
    shares = [by_year[year] / totals[year] for year in window]
    recent = riders[1:]  # t-2 .. t, the three-year block used by the plan
    recent_shares = shares[1:]

    riders_t = riders[-1]
    change_rate_3y = riders[-1] / riders[0] - 1 if riders[0] else 0.0
    share_change_3y = shares[-1] / shares[0] - 1 if shares[0] else 0.0

    return {
        "riders_t": riders_t,
        "riders_mean3": sum(recent) / len(recent),
        "riders_trend3": _slope(recent),
        "riders_cv3": _coefficient_of_variation(recent),
        "share_t": shares[-1],
        "share_trend3": _slope(recent_shares),
        "change_rate_3y": change_rate_3y,
        "share_change_3y": share_change_3y,
        "decline_streak": float(_decline_streak(by_year, base_year)),
        "is_early_detection": float(abs(change_rate_3y) <= band),
    }


UTILISATION_KEYS = (
    "riders_t",
    "riders_mean3",
    "riders_trend3",
    "riders_cv3",
    "share_t",
    "share_trend3",
    "change_rate_3y",
    "share_change_3y",
    "decline_streak",
    "is_early_detection",
)
UTILISATION_ABSENT = {key: 0.0 for key in UTILISATION_KEYS}


def load_station_ids(station_master: str | Path) -> list[str]:
    with Path(station_master).open(encoding="utf-8-sig", newline="") as source:
        return [row["station_id"] for row in csv.DictReader(source)]


POPULATION_KEYS = (
    "pop_total",
    "pop_young_ratio",
    "pop_working_ratio",
    "pop_elderly_ratio",
    "pop_change_rate",
    "pop_change_rate_missing",
)
# Feature-side missingness is filled with zero and flagged, so a station is not
# dropped for it. This is not the forbidden zero-filling of ridership: that would
# fabricate the quantity the label is computed from, whereas here the model is
# told the value is absent.
POPULATION_ABSENT = {key: 0.0 for key in POPULATION_KEYS} | {"pop_missing": 1.0}

COMMUTING_KEYS = ("day_night_ratio", "commute_out_ratio", "commute_out_pref_ratio")
COMMUTING_ABSENT = {key: 0.0 for key in COMMUTING_KEYS} | {"commuting_missing": 1.0}

INDICATOR_KEYS = (
    "primary_schools",
    "junior_high_schools",
    "hospitals",
    "clinics",
    "establishments",
)
INDICATOR_ABSENT = {key: 0.0 for key in INDICATOR_KEYS} | {
    f"{key}_missing": 1.0 for key in INDICATOR_KEYS
}


def build_feature_rows(
    panel_path: str | Path,
    station_master: str | Path,
    base_years: Iterable[int],
    band: float = EARLY_DETECTION_BAND,
    population_path: str | Path | None = None,
    municipality_history_path: str | Path | None = None,
    geography_path: str | Path | None = None,
    commuting_path: str | Path | None = None,
    indicators_path: str | Path | None = None,
    *,
    include_all_stations: bool = False,
    allow_missing_utilisation: bool = False,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build one feature row per station and base year that has enough history."""
    series = load_panel(panel_path)
    totals = yearly_totals_from_panel(series)
    line_counts = load_line_counts(station_master)
    base_years = list(base_years)

    geography: dict[str, dict[str, float]] = {}
    if geography_path and Path(geography_path).exists():
        from station_collapse.geography import load_geography_features

        geography = load_geography_features(geography_path)
    geography_keys = sorted(next(iter(geography.values())).keys()) if geography else []

    population: dict | None = None
    history: dict | None = None
    if population_path and municipality_history_path:
        from station_collapse.population import (
            load_municipality_history,
            load_municipality_population,
        )

        population = load_municipality_population(population_path)
        history = load_municipality_history(municipality_history_path)

    commuting: dict | None = None
    if commuting_path and Path(commuting_path).exists() and history is not None:
        from station_collapse.population import load_municipality_commuting

        commuting = load_municipality_commuting(commuting_path)

    indicators: dict | None = None
    if indicators_path and Path(indicators_path).exists() and history is not None:
        from station_collapse.population import load_municipal_indicators

        indicators = load_municipal_indicators(indicators_path)

    rows: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    station_ids = (
        load_station_ids(station_master)
        if include_all_stations
        else sorted(series)
    )
    for station_id in station_ids:
        by_year = series.get(station_id, {})
        for base_year in base_years:
            features = utilisation_features(by_year, totals, base_year, band)
            if features is None:
                if allow_missing_utilisation:
                    row = {"station_id": station_id, "base_year": base_year}
                    row.update(UTILISATION_ABSENT)
                else:
                    skipped.append(
                        {
                            "station_id": station_id,
                            "base_year": base_year,
                            "reason": "insufficient_history",
                        }
                    )
                    continue
            else:
                row = {"station_id": station_id, "base_year": base_year}
                row.update(features)
            row["line_count"] = float(line_counts.get(station_id, 0))
            if geography_keys:
                station_geography = geography.get(station_id)
                for key in geography_keys:
                    row[key] = (
                        station_geography[key] if station_geography else 0.0
                    )

            if population is not None and history is not None:
                from station_collapse.population import population_features

                extra = population_features(
                    population, history.get(station_id, {}), base_year
                )
                if extra is None:
                    # Dropping these would remove exactly the merged rural
                    # municipalities this study is about, so flag instead.
                    row.update(POPULATION_ABSENT)
                    skipped.append(
                        {
                            "station_id": station_id,
                            "base_year": base_year,
                            "reason": "population_flagged_missing",
                        }
                    )
                else:
                    row.update({key: extra[key] for key in POPULATION_KEYS})
                    row["pop_missing"] = 0.0

            if commuting is not None and history is not None:
                from station_collapse.population import commuting_features

                flows = commuting_features(
                    commuting, history.get(station_id, {}), base_year
                )
                if flows is None:
                    row.update(COMMUTING_ABSENT)
                else:
                    row.update({key: flows[key] for key in COMMUTING_KEYS})
                    row["commuting_missing"] = 0.0

            if indicators is not None and history is not None:
                from station_collapse.population import indicator_features

                counts = indicator_features(
                    indicators, history.get(station_id, {}), base_year
                )
                row.update(INDICATOR_ABSENT if counts is None else counts)
            rows.append(row)

    for row in rows:
        for key, value in row.items():
            if isinstance(value, float) and not isfinite(value):
                raise ValueError(f"non-finite feature {key} for {row['station_id']}")
    return rows, skipped


def feature_columns(rows: list[dict[str, Any]]) -> list[str]:
    """Model input column names, in a stable order."""
    if not rows:
        return []
    excluded = {"station_id", "base_year", "is_early_detection"}
    return sorted(key for key in rows[0] if key not in excluded)
