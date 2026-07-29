#!/usr/bin/env python3
"""Write the static geography features for every station."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.geography import build_geography_features  # noqa: E402
from station_collapse.ridership import write_csv  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--output", default="data/processed/station_geography.csv")
    args = parser.parse_args()

    rows = build_geography_features(args.station_master)
    write_csv(
        args.output,
        [
            {
                "station_id": row["station_id"],
                "is_shinkansen": int(row["is_shinkansen"]),
                "next_station_m": f"{row['next_station_m']:.1f}",
                "next_station_missing": int(row["next_station_missing"]),
                "distance_to_centre_km": f"{row['distance_to_centre_km']:.3f}",
                "distance_to_tokyo_km": f"{row['distance_to_tokyo_km']:.3f}",
            }
            for row in rows
        ],
        [
            "station_id", "is_shinkansen", "next_station_m", "next_station_missing",
            "distance_to_centre_km", "distance_to_tokyo_km",
        ],
    )
    isolated = sum(1 for row in rows if row["next_station_missing"])
    print(f"{len(rows)} stations -> {args.output} ({isolated} without a same-line neighbour)")


if __name__ == "__main__":
    main()
