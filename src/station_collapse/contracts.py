"""Validation for the fixed hand-off CSV contracts."""

from __future__ import annotations

import csv
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from pathlib import Path

DEFAULT_STATION_MASTER = (
    Path(__file__).resolve().parents[2] / "data/processed/station_master.csv"
)


@dataclass(frozen=True)
class Contract:
    columns: tuple[str, ...]
    float_columns: tuple[str, ...]
    score_column: str
    rank_column: str
    bounded_columns: tuple[str, ...]


CONTRACTS = {
    "pred": Contract(
        columns=("station_id", "collapse_prob", "pred_rank"),
        float_columns=("collapse_prob",),
        score_column="collapse_prob",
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
        score_column="impact_score",
        rank_column="impact_rank",
        bounded_columns=(
            "impact_score",
            "impact_life",
            "impact_disaster",
            "impact_logistics",
        ),
    ),
}


def load_station_ids(path: str | Path) -> set[str]:
    """Load non-empty, unique station IDs from a station master."""
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        if "station_id" not in (reader.fieldnames or ()):
            raise ValueError("station master must contain station_id")
        station_ids: set[str] = set()
        for line_number, row in enumerate(reader, start=2):
            station_id = row["station_id"]
            if station_id is None or not station_id or station_id != station_id.strip():
                raise ValueError(
                    f"station master line {line_number}: invalid station_id"
                )
            if station_id in station_ids:
                raise ValueError(
                    f"station master line {line_number}: duplicate station_id "
                    f"{station_id}"
                )
            station_ids.add(station_id)
    if not station_ids:
        raise ValueError("station master must contain at least one station")
    return station_ids


def _validate_csv(
    path: str | Path,
    contract_name: str,
    valid_station_ids: set[str],
) -> set[str]:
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
        scored_ranks: list[tuple[str, float, int, int]] = []
        for line_number, row in enumerate(reader, start=2):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(
                    f"line {line_number}: row has more or fewer fields than the header"
                )
            station_id = row["station_id"]
            if not station_id:
                raise ValueError(f"line {line_number}: station_id is empty")
            if station_id != station_id.strip():
                raise ValueError(
                    f"line {line_number}: station_id has leading or trailing whitespace"
                )
            if station_id in station_ids:
                raise ValueError(
                    f"line {line_number}: duplicate station_id {station_id}"
                )
            station_ids.add(station_id)
            if station_id not in valid_station_ids:
                raise ValueError(
                    f"line {line_number}: unknown station_id {station_id}"
                )

            float_values: dict[str, float] = {}
            for column in contract.float_columns:
                try:
                    value = float(row[column])
                except (TypeError, ValueError) as exc:
                    raise ValueError(
                        f"line {line_number}: {column} is not a float"
                    ) from exc
                if not isfinite(value):
                    raise ValueError(f"line {line_number}: {column} is not finite")
                if column in contract.bounded_columns and not 0 <= value <= 1:
                    raise ValueError(
                        f"line {line_number}: {column} must be between 0 and 1"
                    )
                float_values[column] = value

            rank_text = row[contract.rank_column]
            try:
                rank = int(rank_text)
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"line {line_number}: {contract.rank_column} is not an int"
                ) from exc
            if rank <= 0:
                raise ValueError(
                    f"line {line_number}: {contract.rank_column} must be positive"
                )
            scored_ranks.append(
                (station_id, float_values[contract.score_column], rank, line_number)
            )

    row_count = len(scored_ranks)
    if row_count == 0:
        raise ValueError("contract CSV must contain at least one data row")
    if any(rank > row_count for _, _, rank, _ in scored_ranks):
        raise ValueError(
            f"{contract.rank_column} must not exceed the CSV row count"
        )
    if min(rank for _, _, rank, _ in scored_ranks) != 1:
        raise ValueError(f"{contract.rank_column} must start at 1")
    expected_ranks = {
        station_id: rank
        for rank, (station_id, _, _, _) in enumerate(
            sorted(scored_ranks, key=lambda item: (-item[1], item[0])), start=1
        )
    }
    for station_id, _, actual_rank, line_number in scored_ranks:
        if actual_rank != expected_ranks[station_id]:
            raise ValueError(
                f"line {line_number}: {contract.rank_column} must be a "
                f"consecutive descending {contract.score_column} rank with "
                "station_id as the tie-breaker"
            )

    return station_ids


def rank_by_descending_score(
    station_scores: Sequence[tuple[str, float]],
) -> dict[str, int]:
    """Assign consecutive ranks for descending scores with station_id tie-breaks."""
    ordered = sorted(station_scores, key=lambda item: (-item[1], item[0]))
    return {
        station_id: rank for rank, (station_id, _) in enumerate(ordered, start=1)
    }


def validate_csv(
    path: str | Path,
    contract_name: str,
    *,
    station_master: str | Path = DEFAULT_STATION_MASTER,
) -> int:
    """Validate an output CSV and return its number of data rows."""
    valid_station_ids = load_station_ids(station_master)
    station_ids = _validate_csv(path, contract_name, valid_station_ids)
    if station_ids != valid_station_ids:
        missing = sorted(valid_station_ids - station_ids)
        raise ValueError(
            "contract CSV must contain every station in the station master; "
            f"missing={missing[:10]}"
        )
    return len(station_ids)


def validate_handoff(
    pred_path: str | Path,
    impact_path: str | Path,
    *,
    station_master: str | Path = DEFAULT_STATION_MASTER,
) -> int:
    """Validate both hand-off files and require identical station sets."""
    valid_station_ids = load_station_ids(station_master)
    pred_station_ids = _validate_csv(pred_path, "pred", valid_station_ids)
    impact_station_ids = _validate_csv(impact_path, "impact", valid_station_ids)
    if pred_station_ids != impact_station_ids:
        pred_only = sorted(pred_station_ids - impact_station_ids)
        impact_only = sorted(impact_station_ids - pred_station_ids)
        details: list[str] = []
        if pred_only:
            details.append(f"pred only: {', '.join(pred_only[:5])}")
        if impact_only:
            details.append(f"impact only: {', '.join(impact_only[:5])}")
        raise ValueError("pred and impact station sets differ (" + "; ".join(details) + ")")
    if pred_station_ids != valid_station_ids:
        missing = sorted(valid_station_ids - pred_station_ids)
        raise ValueError(
            "pred.csv must contain every station in the station master; "
            f"missing={missing[:10]}"
        )
    if impact_station_ids != valid_station_ids:
        missing = sorted(valid_station_ids - impact_station_ids)
        raise ValueError(
            "impact.csv must contain every station in the station master; "
            f"missing={missing[:10]}"
        )
    return len(pred_station_ids)
