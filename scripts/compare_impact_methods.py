#!/usr/bin/env python3
"""Compare simple-average and PCA upper-right quadrant membership."""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.contracts import validate_csv  # noqa: E402
from station_collapse.impact import compare_upper_right_quadrants  # noqa: E402


def _rows(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--predictions", required=True)
    parser.add_argument("--simple-impact", required=True)
    parser.add_argument("--pca-impact", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    validate_csv(args.predictions, "pred")
    validate_csv(args.simple_impact, "impact")
    validate_csv(args.pca_impact, "impact")
    comparison = compare_upper_right_quadrants(
        _rows(args.predictions),
        _rows(args.simple_impact),
        _rows(args.pca_impact),
    )

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="") as destination:
        fieldnames = (
            "station_count",
            "rank_cutoff",
            "simple_upper_right_count",
            "pca_upper_right_count",
            "overlap_count",
            "union_count",
            "jaccard",
            "simple_station_ids",
            "pca_station_ids",
        )
        writer = csv.DictWriter(
            destination, fieldnames=fieldnames, lineterminator="\n"
        )
        writer.writeheader()
        writer.writerow(
            {
                "station_count": comparison.station_count,
                "rank_cutoff": comparison.rank_cutoff,
                "simple_upper_right_count": comparison.simple_count,
                "pca_upper_right_count": comparison.pca_count,
                "overlap_count": comparison.overlap_count,
                "union_count": comparison.union_count,
                "jaccard": f"{comparison.jaccard:.12g}",
                "simple_station_ids": "|".join(comparison.simple_station_ids),
                "pca_station_ids": "|".join(comparison.pca_station_ids),
            }
        )
    print(f"wrote impact-method comparison to {output}")


if __name__ == "__main__":
    main()
