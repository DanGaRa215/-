#!/usr/bin/env python3
"""Fetch census population by municipality from e-Stat.

Needs a free e-Stat application id, passed with --app-id or in ESTAT_APP_ID.

    python scripts/download_population.py search --word "国勢調査 年齢別 市区町村"
    python scripts/download_population.py inspect --table-id 0003410379
    python scripts/download_population.py fetch --table-id 0003410379 --census-year 2010

`search` and `inspect` exist because the right table id has to be pinned by
looking at the real metadata; guessing it would silently produce the wrong
population series.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.population import (  # noqa: E402
    ELDERLY_AGE_MIN,
    WORKING_AGE_MIN,
    YOUNG_AGE_MAX,
    EstatError,
    fetch_table,
    search_tables,
)

CACHE_DIR = Path("data/raw/estat")
OUTPUT = Path("data/processed/municipality_population.csv")


def _app_id(args: argparse.Namespace) -> str:
    app_id = args.app_id or os.environ.get("ESTAT_APP_ID", "")
    if not app_id:
        raise SystemExit(
            "an e-Stat application id is required: pass --app-id or set ESTAT_APP_ID"
        )
    return app_id


def _class_objects(root: dict) -> list[dict]:
    objects = root.get("STATISTICAL_DATA", {}).get("CLASS_INF", {}).get("CLASS_OBJ", [])
    return [objects] if isinstance(objects, dict) else objects


def _age_bounds(label: str) -> tuple[int, int] | None:
    """Turn an age-band label into numeric bounds.

    Returns None for totals and for labels that are not a plain age band, so
    they are never counted twice into the age ratios.
    """
    import re

    text = label.replace("歳", "").replace("～", "~").replace("〜", "~").strip()
    if "総数" in label or "不詳" in label:
        return None
    match = re.fullmatch(r"(\d+)~(\d+)", text)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = re.fullmatch(r"(\d+)以上", text)
    if match:
        return int(match.group(1)), 200
    match = re.fullmatch(r"(\d+)未満", text)
    if match:
        return 0, int(match.group(1)) - 1
    match = re.fullmatch(r"(\d+)", text)
    if match:
        return int(match.group(1)), int(match.group(1))
    return None


def command_search(args: argparse.Namespace) -> None:
    for table in search_tables(_app_id(args), args.word, args.limit):
        print(f"{table['id']}  {table['year']}  {table['title'][:90]}")


def command_inspect(args: argparse.Namespace) -> None:
    root = fetch_table(_app_id(args), args.table_id, CACHE_DIR)
    for obj in _class_objects(root):
        classes = obj.get("CLASS", [])
        if isinstance(classes, dict):
            classes = [classes]
        print(f"@id={obj.get('@id')}  name={obj.get('@name')}  ({len(classes)} categories)")
        for item in classes[:12]:
            print(f"    {item.get('@code')}  {item.get('@name')}")
        if len(classes) > 12:
            print(f"    ... {len(classes) - 12} more")


def command_fetch(args: argparse.Namespace) -> None:
    """Pull one census year from the 年齢（3区分） municipality table family.

    Category codes are pinned rather than inferred: cat01 carries the three age
    bands, cat02 selects both sexes, and tab selects counts over percentages.
    """
    filters = {"cdTab": args.count_code, "cdCat02": args.both_sexes_code}
    root = fetch_table(_app_id(args), args.table_id, CACHE_DIR, filters)
    class_objects = {obj.get("@id"): obj for obj in _class_objects(root)}

    age_id = args.age_dimension or "cat01"
    area_id = args.area_dimension or "area"
    if age_id not in class_objects or area_id not in class_objects:
        raise SystemExit(
            f"dimensions {age_id}/{area_id} not in this table; run `inspect` first"
        )

    age_labels = {}
    classes = class_objects[age_id].get("CLASS", [])
    if isinstance(classes, dict):
        classes = [classes]
    for item in classes:
        age_labels[str(item.get("@code"))] = str(item.get("@name"))

    def bucket_for(label: str) -> str | None:
        if "総数" in label:
            return "total"
        bounds = _age_bounds(label)
        if bounds is None:
            return None
        low, high = bounds
        if high <= YOUNG_AGE_MAX:
            return "young"
        if low >= ELDERLY_AGE_MIN:
            return "elderly"
        if low >= WORKING_AGE_MIN:
            return "working"
        return None

    unmapped = {
        label for code, label in age_labels.items() if bucket_for(label) is None
    }
    if unmapped:
        raise SystemExit(
            f"unmapped age categories {sorted(unmapped)}; refusing to guess their band"
        )

    totals: dict[str, dict[str, float]] = {}
    values = root.get("STATISTICAL_DATA", {}).get("DATA_INF", {}).get("VALUE", [])
    skipped = 0
    for value in values:
        area = str(value.get(f"@{area_id}", ""))
        label = age_labels.get(str(value.get(f"@{age_id}", "")), "")
        try:
            count = float(str(value.get("$", "")).replace(",", ""))
        except ValueError:
            skipped += 1
            continue
        if len(area) != 5:
            continue
        bucket_name = bucket_for(label)
        if bucket_name is None:
            continue
        bucket = totals.setdefault(
            area, {"total": 0.0, "young": 0.0, "working": 0.0, "elderly": 0.0}
        )
        bucket[bucket_name] = count

    rows = []
    inconsistent = 0
    for area, bucket in sorted(totals.items()):
        banded = bucket["young"] + bucket["working"] + bucket["elderly"]
        if bucket["total"] <= 0:
            bucket["total"] = banded
        elif banded > 0 and abs(banded - bucket["total"]) / bucket["total"] > 0.02:
            # 年齢不詳 is normally a rounding-level share; a bigger gap means the
            # categories were read wrongly.
            inconsistent += 1
        if bucket["total"] <= 0:
            continue
        rows.append(
            {
                "municipality_code": area,
                "census_year": args.census_year,
                "total": int(bucket["total"]),
                "young": int(bucket["young"]),
                "working": int(bucket["working"]),
                "elderly": int(bucket["elderly"]),
                "source_table_id": args.table_id,
            }
        )
    if not rows:
        raise SystemExit("no municipality rows extracted; check the dimension ids")
    if inconsistent:
        print(
            f"warning: {inconsistent} areas where the bands differ from the total by >2%",
            flush=True,
        )

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if OUTPUT.exists():
        with OUTPUT.open(encoding="utf-8-sig", newline="") as source:
            existing = [
                row
                for row in csv.DictReader(source)
                if int(row["census_year"]) != args.census_year
            ]
    with OUTPUT.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination,
            fieldnames=[
                "municipality_code", "census_year", "total",
                "young", "working", "elderly", "source_table_id",
            ],
            lineterminator="\n",
        )
        writer.writeheader()
        writer.writerows(existing + rows)
    print(
        f"{len(rows)} municipalities for {args.census_year} -> {OUTPUT} "
        f"({skipped} unparsable values skipped)",
        flush=True,
    )


COMMUTE_OUTPUT = Path("data/processed/municipality_commuting.csv")
# Matched on label text rather than category code, because the codes are not
# guaranteed to stay put across census vintages.
COMMUTE_SERIES = {
    "night_population": ["常住地による人口_総数(夜間人口)"],
    "day_population": ["従業地・通学地による人口_総数(昼間人口)"],
    # The pre-2010 vintages have no combined "他市区町村" line, so it is summed
    # from its parts, which every vintage carries.
    "commute_out": [
        "常住地による人口_自市内他区で従業・通学",
        "常住地による人口_県内他市区町村で従業・通学",
        "常住地による人口_他県で従業・通学",
    ],
    "commute_out_prefecture": ["常住地による人口_他県で従業・通学"],
}


def command_commute(args: argparse.Namespace) -> None:
    """Daytime/nighttime population and commuting outflow for one census year.

    A town whose residents mostly work elsewhere depends on the rail link in a
    different way from one that draws people in, so the ratio is informative on
    its own terms.
    """
    root = fetch_table(_app_id(args), args.table_id, CACHE_DIR, {"cdTab": args.count_code})
    class_objects = {obj.get("@id"): obj for obj in _class_objects(root)}
    classes = class_objects.get("cat01", {}).get("CLASS", [])
    if isinstance(classes, dict):
        classes = [classes]
    labels = {str(c.get("@code")): str(c.get("@name")) for c in classes}

    wanted: dict[str, list[str]] = {}
    for field, names in COMMUTE_SERIES.items():
        for label in names:
            codes = [code for code, name in labels.items() if name == label]
            if not codes:
                raise SystemExit(
                    f"category '{label}' not in table {args.table_id}; run `inspect` and "
                    "check whether this vintage names it differently"
                )
            wanted.setdefault(codes[0], []).append(field)

    collected: dict[str, dict[str, float]] = {}
    for value in root.get("STATISTICAL_DATA", {}).get("DATA_INF", {}).get("VALUE", []):
        area = str(value.get("@area", ""))
        fields = wanted.get(str(value.get("@cat01", "")))
        if not fields or len(area) != 5:
            continue
        try:
            count = float(str(value.get("$", "")).replace(",", ""))
        except ValueError:
            continue
        bucket = collected.setdefault(area, {})
        for field in fields:
            bucket[field] = bucket.get(field, 0.0) + count

    rows = []
    for area, values in sorted(collected.items()):
        night = values.get("night_population", 0.0)
        if night <= 0:
            continue
        rows.append(
            {
                "municipality_code": area,
                "census_year": args.census_year,
                "day_night_ratio": f"{values.get('day_population', 0.0) / night:.6f}",
                "commute_out_ratio": f"{values.get('commute_out', 0.0) / night:.6f}",
                "commute_out_pref_ratio": (
                    f"{values.get('commute_out_prefecture', 0.0) / night:.6f}"
                ),
                "source_table_id": args.table_id,
            }
        )
    if not rows:
        raise SystemExit("no municipality rows extracted")

    COMMUTE_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    existing = []
    if COMMUTE_OUTPUT.exists():
        with COMMUTE_OUTPUT.open(encoding="utf-8-sig", newline="") as source:
            existing = [
                row
                for row in csv.DictReader(source)
                if int(row["census_year"]) != args.census_year
            ]
    fieldnames = [
        "municipality_code", "census_year", "day_night_ratio",
        "commute_out_ratio", "commute_out_pref_ratio", "source_table_id",
    ]
    with COMMUTE_OUTPUT.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(existing + rows)
    print(f"{len(rows)} municipalities for {args.census_year} -> {COMMUTE_OUTPUT}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", default="")
    sub = parser.add_subparsers(dest="command", required=True)

    search = sub.add_parser("search")
    search.add_argument("--word", required=True)
    search.add_argument("--limit", type=int, default=40)
    search.set_defaults(func=command_search)

    inspect = sub.add_parser("inspect")
    inspect.add_argument("--table-id", required=True)
    inspect.set_defaults(func=command_inspect)

    fetch = sub.add_parser("fetch")
    fetch.add_argument("--table-id", required=True)
    fetch.add_argument("--census-year", type=int, required=True)
    fetch.add_argument("--area-dimension", default="area")
    fetch.add_argument("--age-dimension", default="cat01")
    fetch.add_argument("--count-code", default="020", help="tab code for counts")
    fetch.add_argument("--both-sexes-code", default="100", help="cat02 code for both sexes")
    fetch.set_defaults(func=command_fetch)

    commute = sub.add_parser("commute")
    commute.add_argument("--table-id", required=True)
    commute.add_argument("--census-year", type=int, required=True)
    commute.add_argument("--count-code", default="020")
    commute.set_defaults(func=command_commute)

    args = parser.parse_args()
    try:
        args.func(args)
    except EstatError as exc:
        raise SystemExit(f"e-Stat error: {exc}") from exc


if __name__ == "__main__":
    main()
