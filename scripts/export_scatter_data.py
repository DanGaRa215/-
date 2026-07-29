#!/usr/bin/env python3
"""Export scatter plot data for the interactive web slide."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from station_collapse.contracts import validate_handoff  # noqa: E402

TOP_QUARTILE = 0.25
DEFAULT_OUTPUT = ROOT / "presentation" / "data" / "scatter.json"


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def build_scatter_payload(
    pred_path: Path,
    impact_path: Path,
    station_master_path: Path,
    *,
    base_year: int = 2014,
) -> dict:
    validate_handoff(pred_path, impact_path, station_master=station_master_path)

    names = {
        row["station_id"]: row["station_name"] for row in _read_csv(station_master_path)
    }
    prefs = {row["station_id"]: row["pref"] for row in _read_csv(station_master_path)}
    coords = {
        row["station_id"]: (float(row["lat"]), float(row["lon"]))
        for row in _read_csv(station_master_path)
    }
    predictions = {row["station_id"]: row for row in _read_csv(pred_path)}
    impacts = {row["station_id"]: row for row in _read_csv(impact_path)}

    shared = sorted(set(predictions) & set(impacts))
    by_prob = sorted(
        shared, key=lambda station: float(predictions[station]["collapse_prob"]), reverse=True
    )
    by_impact = sorted(
        shared, key=lambda station: float(impacts[station]["impact_score"]), reverse=True
    )
    pred_rank = {station: index for index, station in enumerate(by_prob, start=1)}
    impact_rank = {station: index for index, station in enumerate(by_impact, start=1)}
    cutoff = max(1, int(len(shared) * TOP_QUARTILE))

    prob_cutoff = float(predictions[by_prob[cutoff - 1]]["collapse_prob"])
    impact_cutoff = float(impacts[by_impact[cutoff - 1]]["impact_score"])

    points = []
    blind_spots = []
    for station_id in shared:
        collapse_prob = float(predictions[station_id]["collapse_prob"])
        impact_score = float(impacts[station_id]["impact_score"])
        in_right = pred_rank[station_id] <= cutoff
        in_top = impact_rank[station_id] <= cutoff
        is_blind_spot = in_right and in_top
        lat, lon = coords.get(station_id, (None, None))
        point = {
            "station_id": station_id,
            "name": names.get(station_id, ""),
            "pref": prefs.get(station_id, ""),
            "lat": lat,
            "lon": lon,
            "collapse_prob": collapse_prob,
            "impact_score": impact_score,
            "pred_rank": pred_rank[station_id],
            "impact_rank": impact_rank[station_id],
            "is_blind_spot": is_blind_spot,
        }
        points.append(point)
        if is_blind_spot:
            blind_spots.append(point)

    blind_spots.sort(key=lambda row: row["pred_rank"])
    return {
        "meta": {
            "base_year": base_year,
            "station_count": len(shared),
            "rank_cutoff": cutoff,
            "prob_cutoff": prob_cutoff,
            "impact_cutoff": impact_cutoff,
            "blind_spot_count": len(blind_spots),
        },
        "points": points,
        "blind_spots": blind_spots,
    }


def export_scatter_data(
    pred_path: Path,
    impact_path: Path,
    station_master_path: Path,
    output_path: Path,
    *,
    base_year: int = 2014,
) -> dict:
    payload = build_scatter_payload(
        pred_path,
        impact_path,
        station_master_path,
        base_year=base_year,
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return payload


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pred", default="data/processed/pred.csv")
    parser.add_argument("--impact", default="data/processed/impact.csv")
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--base-year", type=int, default=2014)
    args = parser.parse_args()

    payload = export_scatter_data(
        ROOT / args.pred,
        ROOT / args.impact,
        ROOT / args.station_master,
        ROOT / args.output,
        base_year=args.base_year,
    )
    print(
        f"scatter.json: {payload['meta']['station_count']} stations, "
        f"{payload['meta']['blind_spot_count']} blind spots, "
        f"cutoff rank {payload['meta']['rank_cutoff']}",
        flush=True,
    )


if __name__ == "__main__":
    main()
