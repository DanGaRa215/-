#!/usr/bin/env python3
"""Fetch annual municipality indicators from e-Stat's 社会・人口統計体系.

These are yearly, so unlike the census they can be matched to a base year almost
directly. Facility counts taken from a present-day snapshot would be a leak —
which schools are still open in 2023 reflects the very decline being predicted —
whereas this source records the count as it stood in each year.

    python scripts/download_municipal_indicators.py --start-year 1994 --end-year 2014
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

API = "https://api.e-stat.go.jp/rest/3.0/app/json/getStatsData"
CACHE_DIR = Path("data/raw/estat")
OUTPUT = Path("data/processed/municipality_indicators.csv")

# table id -> {e-Stat indicator code: our field name}
INDICATORS: dict[str, dict[str, str]] = {
    "0000020105": {  # E 教育
        "E2101": "primary_schools",
        "E3101": "junior_high_schools",
    },
    "0000020109": {  # I 健康・医療
        "I5101": "hospitals",
        "I5102": "clinics",
    },
    "0000020103": {  # C 経済基盤
        # The establishment survey was replaced by the economic census in 2009,
        # so both series are pulled and merged per year.
        "C2101": "establishments_survey",
        "C2107": "establishments_census",
    },
}


def _app_id(explicit: str) -> str:
    app_id = explicit or os.environ.get("ESTAT_APP_ID", "")
    if not app_id:
        raise SystemExit("set ESTAT_APP_ID or pass --app-id")
    return app_id


def _get(url: str, tries: int = 4) -> dict:
    """e-Stat truncates large chunked responses now and then; retry."""
    last = None
    for attempt in range(tries):
        try:
            request = urllib.request.Request(
                url, headers={"Accept-Encoding": "identity", "User-Agent": "station-collapse/1.0"}
            )
            with urllib.request.urlopen(request, timeout=180) as response:
                return json.loads(response.read().decode("utf-8"))
        except Exception as exc:  # noqa: BLE001 - all of these are retryable
            last = exc
            time.sleep(2 * (attempt + 1))
    raise SystemExit(f"e-Stat request failed after {tries} tries: {last}")


def fetch_indicators(
    app_id: str, table_id: str, codes: dict[str, str], start: int, end: int
) -> list[dict[str, object]]:
    cache = CACHE_DIR / f"indicators_{table_id}_{start}_{end}.json"
    if cache.exists():
        payload = json.loads(cache.read_text(encoding="utf-8"))
    else:
        collected: list[dict] = []
        position = 1
        while True:
            query = urllib.parse.urlencode(
                {
                    "appId": app_id,
                    "statsDataId": table_id,
                    "cdCat01": ",".join(sorted(codes)),
                    "limit": 100_000,
                    "startPosition": position,
                }
            )
            root = next(iter(_get(f"{API}?{query}").values()))
            status = root.get("RESULT", {})
            if status.get("STATUS") != 0:
                raise SystemExit(f"{table_id}: {status.get('ERROR_MSG')}")
            statistical = root.get("STATISTICAL_DATA", {})
            values = statistical.get("DATA_INF", {}).get("VALUE", [])
            if isinstance(values, dict):
                values = [values]
            collected.extend(values)
            # NEXT_KEY sits in RESULT_INF. Reading it from DATA_INF makes every
            # page look like the last one and truncates at the 100k row limit.
            nxt = statistical.get("RESULT_INF", {}).get("NEXT_KEY")
            if not nxt:
                break
            position = int(nxt)
            time.sleep(0.5)
        payload = collected
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    rows: list[dict[str, object]] = []
    for value in payload:
        area = str(value.get("@area", ""))
        if len(area) != 5:
            continue
        # Time codes look like 2010100000; the first four digits are the year.
        year_text = str(value.get("@time", ""))[:4]
        if not year_text.isdigit():
            continue
        year = int(year_text)
        if not start <= year <= end:
            continue
        field = codes.get(str(value.get("@cat01", "")))
        if field is None:
            continue
        try:
            number = float(str(value.get("$", "")).replace(",", ""))
        except ValueError:
            continue  # "-" and "…" mean not surveyed that year; leave the gap
        rows.append(
            {
                "municipality_code": area,
                "year": year,
                "indicator": field,
                "value": number,
            }
        )
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", default="")
    parser.add_argument("--start-year", type=int, default=1994)
    parser.add_argument("--end-year", type=int, default=2014)
    args = parser.parse_args()

    app_id = _app_id(args.app_id)
    rows: list[dict[str, object]] = []
    for table_id, codes in INDICATORS.items():
        fetched = fetch_indicators(
            app_id, table_id, codes, args.start_year, args.end_year
        )
        print(f"{table_id}: {len(fetched)} values", flush=True)
        rows.extend(fetched)

    if not rows:
        raise SystemExit("no indicator values fetched")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination,
            fieldnames=["municipality_code", "year", "indicator", "value"],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: (r["municipality_code"], r["year"], r["indicator"])))

    years = sorted({int(row["year"]) for row in rows})
    print(f"{len(rows)} rows -> {OUTPUT}", flush=True)
    print(f"years {years[0]}-{years[-1]}, {len({r['municipality_code'] for r in rows})} municipalities", flush=True)


if __name__ == "__main__":
    main()
