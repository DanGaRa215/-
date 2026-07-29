"""Census population features, sourced from e-Stat.

Vintage rule: a feature for base year t may only use a census that was already
published at t. The 2010 census is published in 2011, so it is available from
base year 2011 onward and never before. Applying a later census to an earlier
base year would leak the future into the prediction.
"""

from __future__ import annotations

import csv
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

API_ROOT = "https://api.e-stat.go.jp/rest/3.0/app/json"

# Census year -> the first base year at which its results were public.
# The national census is taken on 1 October and the fixed tabulations land the
# following year, so a census only becomes usable one year later.
CENSUS_AVAILABLE_FROM = {
    1995: 1996,
    2000: 2001,
    2005: 2006,
    2010: 2011,
    2015: 2016,
}

YOUNG_AGE_MAX = 14
WORKING_AGE_MIN = 15
WORKING_AGE_MAX = 64
ELDERLY_AGE_MIN = 65


class EstatError(RuntimeError):
    pass


def _request(path: str, params: dict[str, Any], app_id: str, timeout: int = 60) -> dict:
    query = urllib.parse.urlencode({**params, "appId": app_id})
    url = f"{API_ROOT}/{path}?{query}"
    request = urllib.request.Request(url, headers={"User-Agent": "station-collapse-research/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    root = next(iter(payload.values()))
    result = root.get("RESULT", {})
    if result.get("STATUS") != 0:
        raise EstatError(f"{result.get('STATUS')}: {result.get('ERROR_MSG')}")
    return root


def search_tables(app_id: str, search_word: str, limit: int = 50) -> list[dict[str, str]]:
    """Find candidate statistical tables so the exact table id can be pinned."""
    root = _request(
        "getStatsList",
        {"searchWord": search_word, "limit": limit, "searchKind": 1},
        app_id,
    )
    tables = root.get("DATALIST_INF", {}).get("TABLE_INF", [])
    if isinstance(tables, dict):
        tables = [tables]
    return [
        {
            "id": str(table.get("@id", "")),
            "title": str(
                (table.get("TITLE") or {}).get("$", table.get("TITLE", ""))
                if isinstance(table.get("TITLE"), dict)
                else table.get("TITLE", "")
            ),
            "survey": str(
                (table.get("STAT_NAME") or {}).get("$", "")
                if isinstance(table.get("STAT_NAME"), dict)
                else ""
            ),
            "year": str(table.get("SURVEY_DATE", "")),
        }
        for table in tables
    ]


def fetch_table(
    app_id: str,
    stats_data_id: str,
    cache_dir: str | Path | None = None,
    filters: dict[str, str] | None = None,
) -> dict:
    """Fetch one table, caching the raw response so runs are reproducible."""
    filters = filters or {}
    cache_key = stats_data_id + ("_" + "_".join(sorted(filters.values())) if filters else "")
    if cache_dir is not None:
        cache = Path(cache_dir) / f"{cache_key}.json"
        if cache.exists():
            return json.loads(cache.read_text(encoding="utf-8"))

    collected: list[dict] = []
    start = 1
    root: dict = {}
    while True:
        root = _request(
            "getStatsData",
            {
                "statsDataId": stats_data_id,
                "limit": 100_000,
                "startPosition": start,
                **filters,
            },
            app_id,
        )
        inf = root.get("STATISTICAL_DATA", {})
        values = inf.get("DATA_INF", {}).get("VALUE", [])
        if isinstance(values, dict):
            values = [values]
        collected.extend(values)
        # NEXT_KEY lives in RESULT_INF, not DATA_INF. Reading the wrong one makes
        # every response look like the last page and silently truncates at the
        # 100k row limit.
        next_position = inf.get("RESULT_INF", {}).get("NEXT_KEY")
        if not next_position:
            break
        start = int(next_position)
        time.sleep(0.5)

    root.setdefault("STATISTICAL_DATA", {}).setdefault("DATA_INF", {})["VALUE"] = collected
    if cache_dir is not None:
        cache = Path(cache_dir)
        cache.mkdir(parents=True, exist_ok=True)
        (cache / f"{cache_key}.json").write_text(
            json.dumps(root, ensure_ascii=False), encoding="utf-8"
        )
    return root


def census_for_base_year(base_year: int, available: dict[int, int] | None = None) -> int | None:
    """The most recent census that was already published at the base year."""
    available = available or CENSUS_AVAILABLE_FROM
    usable = [
        census for census, from_year in available.items() if from_year <= base_year
    ]
    return max(usable) if usable else None


def previous_census(census_year: int, available: dict[int, int] | None = None) -> int | None:
    available = available or CENSUS_AVAILABLE_FROM
    earlier = [year for year in available if year < census_year]
    return max(earlier) if earlier else None


def population_features(
    municipality_population: dict[tuple[str, int], dict[str, float]],
    code_by_census: dict[int, str] | str,
    base_year: int,
) -> dict[str, float] | None:
    """Age structure and decline rate for the census usable at the base year.

    `code_by_census` maps each census year to the municipality that contained the
    station at that time, because mergers changed the codes between 1995 and 2010.
    A single string is accepted for callers whose geography never moved.
    """
    census = census_for_base_year(base_year)
    if census is None:
        return None
    if isinstance(code_by_census, str):
        code_by_census = {year: code_by_census for year in CENSUS_AVAILABLE_FROM}

    code = code_by_census.get(census)
    current = municipality_population.get((code, census)) if code else None
    if not current:
        return None

    total = current.get("total", 0.0)
    if total <= 0:
        return None

    features = {
        "pop_total": total,
        "pop_young_ratio": current.get("young", 0.0) / total,
        "pop_working_ratio": current.get("working", 0.0) / total,
        "pop_elderly_ratio": current.get("elderly", 0.0) / total,
        "pop_change_rate": 0.0,
        "pop_change_rate_missing": 1.0,
    }

    earlier_year = previous_census(census)
    earlier_code = code_by_census.get(earlier_year) if earlier_year is not None else None
    earlier = (
        municipality_population.get((earlier_code, earlier_year))
        if earlier_code
        else None
    )
    # A merger changes what the municipality covers, so a change rate across
    # different codes would measure the merger rather than the population.
    if earlier and earlier.get("total", 0.0) > 0 and earlier_code == code:
        features["pop_change_rate"] = total / earlier["total"] - 1
        features["pop_change_rate_missing"] = 0.0
    return features


INDICATOR_KEYS = (
    "primary_schools",
    "junior_high_schools",
    "hospitals",
    "clinics",
    "establishments",
)
# Annual figures for year y are compiled and published during y+1, so a base year
# may only see up to y = t - 1.
INDICATOR_PUBLICATION_LAG = 1


def load_municipal_indicators(
    path: str | Path,
) -> dict[tuple[str, int], dict[str, float]]:
    table: dict[tuple[str, int], dict[str, float]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            key = (row["municipality_code"], int(row["year"]))
            table.setdefault(key, {})[row["indicator"]] = float(row["value"])
    return table


def code_in_force(code_by_census: dict[int, str], base_year: int) -> str | None:
    """The municipality the station sat in, as of the latest snapshot at or before t.

    Boundaries are only known at census years, so a merger part-way through an
    interval is picked up at the next snapshot rather than on its exact date.
    """
    usable = [year for year in code_by_census if year <= base_year]
    return code_by_census[max(usable)] if usable else None


def indicator_features(
    indicators: dict[tuple[str, int], dict[str, float]],
    code_by_census: dict[int, str],
    base_year: int,
    lookback: int = 6,
) -> dict[str, float] | None:
    """Facility and establishment counts as they stood at the base year.

    Counts are taken from the most recent year the source actually surveyed, so a
    figure is never carried forward more than `lookback` years.
    """
    code = code_in_force(code_by_census, base_year)
    if code is None:
        return None

    latest = base_year - INDICATOR_PUBLICATION_LAG
    features: dict[str, float] = {}
    for field in INDICATOR_KEYS:
        candidates = (
            ("establishments_survey", "establishments_census")
            if field == "establishments"
            else (field,)
        )
        value = None
        for year in range(latest, latest - lookback, -1):
            bucket = indicators.get((code, year))
            if not bucket:
                continue
            for candidate in candidates:
                if candidate in bucket:
                    value = bucket[candidate]
                    break
            if value is not None:
                break
        features[field] = 0.0 if value is None else value
        features[f"{field}_missing"] = 1.0 if value is None else 0.0
    return features


COMMUTING_KEYS = ("day_night_ratio", "commute_out_ratio", "commute_out_pref_ratio")


def load_municipality_commuting(
    path: str | Path,
) -> dict[tuple[str, int], dict[str, float]]:
    table: dict[tuple[str, int], dict[str, float]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            table[(row["municipality_code"], int(row["census_year"]))] = {
                key: float(row[key]) for key in COMMUTING_KEYS
            }
    return table


def commuting_features(
    municipality_commuting: dict[tuple[str, int], dict[str, float]],
    code_by_census: dict[int, str],
    base_year: int,
) -> dict[str, float] | None:
    """Daytime/nighttime ratio and commuting outflow at the usable census.

    A town whose residents overwhelmingly work elsewhere leans on the rail link
    differently from one that draws workers in, which the ridership series alone
    does not distinguish.
    """
    census = census_for_base_year(base_year)
    if census is None:
        return None
    code = code_by_census.get(census)
    if not code:
        return None
    return municipality_commuting.get((code, census))


def load_municipality_history(path: str | Path) -> dict[str, dict[int, str]]:
    """{station_id: {census_year: municipality_code}} from the historical join."""
    history: dict[str, dict[int, str]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            history.setdefault(row["station_id"], {})[int(row["census_year"])] = row[
                "municipality_code"
            ]
    return history


def load_municipality_population(path: str | Path) -> dict[tuple[str, int], dict[str, float]]:
    """Read the tidied census file written by download_population.py."""
    table: dict[tuple[str, int], dict[str, float]] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            key = (row["municipality_code"], int(row["census_year"]))
            table[key] = {
                "total": float(row["total"]),
                "young": float(row["young"]),
                "working": float(row["working"]),
                "elderly": float(row["elderly"]),
            }
    return table
