#!/usr/bin/env python3
"""Build a contract-valid provisional impact.csv for scatter integration.

Uses geography and municipality indicators already in the repo. Replace with
担当B's official impact.csv when available.
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.geography import load_geography_features  # noqa: E402
from station_collapse.population import (  # noqa: E402
    indicator_features,
    load_municipal_indicators,
    load_municipality_history,
    population_features,
    load_municipality_population,
)
from station_collapse.ridership import write_csv  # noqa: E402

BASE_YEAR = 2014


def _min_max(values: dict[str, float]) -> dict[str, float]:
    if not values:
        return {}
    low = min(values.values())
    high = max(values.values())
    if high == low:
        return {key: 0.5 for key in values}
    return {key: (value - low) / (high - low) for key, value in values.items()}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pred", default="data/processed/pred.csv")
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--geography", default="data/processed/station_geography.csv")
    parser.add_argument("--population", default="data/processed/municipality_population.csv")
    parser.add_argument(
        "--municipality-history",
        default="data/processed/station_municipality_history.csv",
    )
    parser.add_argument("--indicators", default="data/processed/municipality_indicators.csv")
    parser.add_argument("--output", default="data/processed/impact_provisional.csv")
    args = parser.parse_args()

    with Path(args.pred).open(encoding="utf-8-sig", newline="") as source:
        station_ids = [row["station_id"] for row in csv.DictReader(source)]

    geography = load_geography_features(args.geography)
    population = load_municipality_population(args.population)
    history = load_municipality_history(args.municipality_history)
    indicators = load_municipal_indicators(args.indicators)

    life_raw: dict[str, float] = {}
    disaster_raw: dict[str, float] = {}
    logistics_raw: dict[str, float] = {}

    for station_id in station_ids:
        geo = geography.get(station_id, {})
        pop = population_features(population, history.get(station_id, {}), BASE_YEAR) or {}
        ind = indicator_features(indicators, history.get(station_id, {}), BASE_YEAR) or {}

        elderly = float(pop.get("pop_elderly_ratio", 0.0))
        schools = float(ind.get("primary_schools", 0.0)) + float(
            ind.get("junior_high_schools", 0.0)
        )
        next_station_m = float(geo.get("next_station_m", 0.0))
        distance_centre = float(geo.get("distance_to_centre_km", 0.0))
        distance_tokyo = float(geo.get("distance_to_tokyo_km", 0.0))
        hospitals = float(ind.get("hospitals", 0.0)) + float(ind.get("clinics", 0.0))

        life_raw[station_id] = elderly + schools * 0.01 + next_station_m * 0.0001
        disaster_raw[station_id] = distance_centre + next_station_m * 0.0002 - hospitals * 0.01
        logistics_raw[station_id] = distance_tokyo + (
            0.0 if float(geo.get("is_shinkansen", 0.0)) else 50.0
        )

    life = _min_max(life_raw)
    disaster = _min_max(disaster_raw)
    logistics = _min_max(logistics_raw)

    rows = []
    for station_id in station_ids:
        impact_life = life[station_id]
        impact_disaster = disaster[station_id]
        impact_logistics = logistics[station_id]
        impact_score = (impact_life + impact_disaster + impact_logistics) / 3.0
        rows.append(
            {
                "station_id": station_id,
                "impact_score": f"{impact_score:.6f}",
                "impact_rank": 0,
                "impact_life": f"{impact_life:.6f}",
                "impact_disaster": f"{impact_disaster:.6f}",
                "impact_logistics": f"{impact_logistics:.6f}",
            }
        )

    ranked = sorted(rows, key=lambda row: float(row["impact_score"]), reverse=True)
    for rank, row in enumerate(ranked, start=1):
        row["impact_rank"] = rank

    write_csv(
        args.output,
        ranked,
        [
            "station_id",
            "impact_score",
            "impact_rank",
            "impact_life",
            "impact_disaster",
            "impact_logistics",
        ],
    )
    print(f"{len(ranked)} stations -> {args.output} (provisional; replace with 担当B)")


if __name__ == "__main__":
    main()
