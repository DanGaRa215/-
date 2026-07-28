"""Validation for the fixed hand-off CSV contracts."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from math import isfinite
from pathlib import Path


@dataclass(frozen=True)
class Contract:
    columns: tuple[str, ...]
    float_columns: tuple[str, ...]
    rank_column: str
    bounded_columns: tuple[str, ...]


CONTRACTS = {
    "pred": Contract(
        columns=("station_id", "collapse_prob", "pred_rank"),
        float_columns=("collapse_prob",),
        rank_column="pred_rank",
        bounded_columns=("collapse_prob",),
    ),
    "impact": Contract(
        columns=(
            "station_id",
            "impact_score",
            "impact_rank",
            "impact_life",
            "impact_disaster",
            "impact_logistics",
        ),
        float_columns=(
            "impact_score",
            "impact_life",
            "impact_disaster",
            "impact_logistics",
        ),
        rank_column="impact_rank",
        bounded_columns=("impact_score",),
    ),
}


def validate_csv(path: str | Path, contract_name: str) -> int:
    """Validate an output CSV and return its number of data rows."""
    try:
        contract = CONTRACTS[contract_name]
    except KeyError as exc:
        raise ValueError(f"unknown contract: {contract_name}") from exc

    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if tuple(reader.fieldnames or ()) != contract.columns:
            raise ValueError(
                f"columns must be exactly {contract.columns}; got {reader.fieldnames}"
            )

        station_ids: set[str] = set()
        row_count = 0
        for line_number, row in enumerate(reader, start=2):
            station_id = row["station_id"].strip()
            if not station_id:
                raise ValueError(f"line {line_number}: station_id is empty")
            if station_id in station_ids:
                raise ValueError(
                    f"line {line_number}: duplicate station_id {station_id}"
                )
            station_ids.add(station_id)

            for column in contract.float_columns:
                try:
                    value = float(row[column])
                except ValueError as exc:
                    raise ValueError(
                        f"line {line_number}: {column} is not a float"
                    ) from exc
                if not isfinite(value):
                    raise ValueError(f"line {line_number}: {column} is not finite")
                if column in contract.bounded_columns and not 0 <= value <= 1:
                    raise ValueError(
                        f"line {line_number}: {column} must be between 0 and 1"
                    )

            rank_text = row[contract.rank_column]
            try:
                rank = int(rank_text)
            except ValueError as exc:
                raise ValueError(
                    f"line {line_number}: {contract.rank_column} is not an int"
                ) from exc
            if rank <= 0:
                raise ValueError(
                    f"line {line_number}: {contract.rank_column} must be positive"
                )
            row_count += 1

    return row_count
