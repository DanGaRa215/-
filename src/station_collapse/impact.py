"""Impact scoring for the person-B analysis track.

The primary score follows plan B-1: orient every item so that a larger value
means a larger social impact, average items within each category, then average
the three category scores.  PCA is kept as a separate sensitivity result and
never changes the fixed ``impact.csv`` columns.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import ceil, isfinite, sqrt
from pathlib import Path
from statistics import fmean
from typing import Any


IMPACT_INPUT_COLUMNS = (
    "station_id",
    "elderly_population_1km",
    "student_population_1km",
    "next_station_distance_m",
    "has_alternative_bus",
    "evacuation_shelter_count_1km",
    "hospital_count_1km",
    "administrative_facility_count_1km",
    "has_parallel_road",
    "parallel_road_crosses_hazard_zone",
    "has_emergency_transport_road_connection",
    "distance_to_parallel_road_m",
    "has_freight_service",
    "has_freight_or_port_connection",
    "truck_substitution_possible",
)

IMPACT_OUTPUT_COLUMNS = (
    "station_id",
    "impact_score",
    "impact_rank",
    "impact_life",
    "impact_disaster",
    "impact_logistics",
)

CONTINUOUS_COLUMNS = (
    "elderly_population_1km",
    "student_population_1km",
    "next_station_distance_m",
    "evacuation_shelter_count_1km",
    "hospital_count_1km",
    "administrative_facility_count_1km",
)

BINARY_COLUMNS = (
    "has_alternative_bus",
    "has_parallel_road",
    "parallel_road_crosses_hazard_zone",
    "has_emergency_transport_road_connection",
    "has_freight_service",
    "has_freight_or_port_connection",
    "truck_substitution_possible",
)

_PCA_TOLERANCE = 1e-12


@dataclass(frozen=True)
class ImpactBuildResult:
    """Primary simple-average rows and PCA sensitivity rows."""

    simple_rows: tuple[dict[str, str | int | float], ...]
    pca_rows: tuple[dict[str, str | int | float], ...]
    pca_loadings: tuple[float, float, float]
    pca_explained_variance_ratio: float


@dataclass(frozen=True)
class QuadrantComparison:
    """Agreement between the two upper-right-quadrant station sets."""

    station_count: int
    rank_cutoff: int
    simple_count: int
    pca_count: int
    overlap_count: int
    union_count: int
    jaccard: float
    simple_station_ids: tuple[str, ...]
    pca_station_ids: tuple[str, ...]


def _station_id(row: Mapping[str, Any], row_number: int) -> str:
    value = row.get("station_id")
    if not isinstance(value, str) or not value.strip():
        raise ValueError(
            f"row {row_number}: station_id must be a non-empty string"
        )
    station_id = value.strip()
    return station_id


def _nonnegative_number(row: Mapping[str, Any], column: str, row_number: int) -> float:
    value = row.get(column)
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"row {row_number}: {column} must be a finite non-negative number"
        ) from exc
    if not isfinite(number) or number < 0:
        raise ValueError(
            f"row {row_number}: {column} must be a finite non-negative number"
        )
    return number


def _binary(row: Mapping[str, Any], column: str, row_number: int) -> int:
    value = row.get(column)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)) and isfinite(float(value)) and value in (0, 1):
        return int(value)
    if isinstance(value, str) and value.strip() in ("0", "1"):
        return int(value.strip())
    raise ValueError(f"row {row_number}: {column} must be exactly 0 or 1")


def _expected_ids(station_ids: Iterable[str] | None) -> tuple[str, ...] | None:
    if station_ids is None:
        return None
    expected: list[str] = []
    seen: set[str] = set()
    for position, raw_station_id in enumerate(station_ids, start=1):
        if not isinstance(raw_station_id, str) or not raw_station_id.strip():
            raise ValueError(
                f"expected station_id {position} must be a non-empty string"
            )
        station_id = raw_station_id.strip()
        if station_id in seen:
            raise ValueError(f"duplicate expected station_id: {station_id}")
        seen.add(station_id)
        expected.append(station_id)
    if not expected:
        raise ValueError("expected station_id list must not be empty")
    return tuple(expected)


def _parse_rows(
    rows: Iterable[Mapping[str, Any]], expected_station_ids: Iterable[str] | None
) -> list[dict[str, str | int | float | None]]:
    expected = _expected_ids(expected_station_ids)
    parsed: list[dict[str, str | int | float | None]] = []
    seen: set[str] = set()
    expected_columns = set(IMPACT_INPUT_COLUMNS)

    for row_number, row in enumerate(rows, start=2):
        actual_columns = set(row)
        if actual_columns != expected_columns:
            missing = sorted(expected_columns - actual_columns)
            extra = sorted(actual_columns - expected_columns)
            raise ValueError(
                f"row {row_number}: indicator columns do not match; "
                f"missing={missing}, extra={extra}"
            )
        station_id = _station_id(row, row_number)
        if station_id in seen:
            raise ValueError(f"row {row_number}: duplicate station_id {station_id}")
        seen.add(station_id)

        parsed_row: dict[str, str | int | float | None] = {"station_id": station_id}
        for column in CONTINUOUS_COLUMNS:
            parsed_row[column] = _nonnegative_number(row, column, row_number)
        for column in BINARY_COLUMNS:
            parsed_row[column] = _binary(row, column, row_number)
        distance = row["distance_to_parallel_road_m"]
        if parsed_row["has_parallel_road"] == 0:
            if distance is not None and not (
                isinstance(distance, str) and not distance.strip()
            ):
                raise ValueError(
                    f"row {row_number}: distance_to_parallel_road_m must be empty "
                    "when has_parallel_road is 0"
                )
            parsed_row["distance_to_parallel_road_m"] = None
        else:
            parsed_row["distance_to_parallel_road_m"] = _nonnegative_number(
                row, "distance_to_parallel_road_m", row_number
            )
        parsed.append(parsed_row)

    if not parsed:
        raise ValueError("impact indicator input must contain at least two stations")
    if len(parsed) < 2:
        raise ValueError("impact scoring requires at least two stations")

    if expected is not None:
        expected_set = set(expected)
        missing_ids = sorted(expected_set - seen)
        extra_ids = sorted(seen - expected_set)
        if missing_ids or extra_ids:
            raise ValueError(
                "indicator station_ids must exactly match station master; "
                f"missing={missing_ids[:10]}, extra={extra_ids[:10]}"
            )

    return sorted(parsed, key=lambda row: str(row["station_id"]))


def _minmax(values: Sequence[float], item_name: str) -> list[float]:
    minimum = min(values)
    maximum = max(values)
    span = maximum - minimum
    if span <= _PCA_TOLERANCE:
        raise ValueError(
            f"{item_name} is constant; min-max normalization is undefined"
        )
    return [(value - minimum) / span for value in values]


def _category_scores(
    rows: Sequence[Mapping[str, str | int | float | None]],
) -> tuple[list[float], list[float], list[float]]:
    elderly = _minmax(
        [float(row["elderly_population_1km"]) for row in rows],
        "elderly_population_1km",
    )
    students = _minmax(
        [float(row["student_population_1km"]) for row in rows],
        "student_population_1km",
    )
    next_station = _minmax(
        [float(row["next_station_distance_m"]) for row in rows],
        "next_station_distance_m",
    )
    critical_facilities = _minmax(
        [
            float(row["evacuation_shelter_count_1km"])
            + float(row["hospital_count_1km"])
            + float(row["administrative_facility_count_1km"])
            for row in rows
        ],
        "critical_facility_count_1km",
    )

    life: list[float] = []
    disaster: list[float] = []
    logistics: list[float] = []
    for index, row in enumerate(rows):
        no_alternative_bus = 1 - int(row["has_alternative_bus"])
        life.append(
            fmean(
                (
                    elderly[index],
                    students[index],
                    next_station[index],
                    no_alternative_bus,
                )
            )
        )

        has_parallel_road = int(row["has_parallel_road"])
        no_parallel_road = 1 - has_parallel_road
        if has_parallel_road:
            distance_to_parallel_road = row["distance_to_parallel_road_m"]
            if distance_to_parallel_road is None:
                raise ValueError(
                    "distance_to_parallel_road_m is required when "
                    "has_parallel_road is 1"
                )
            route_independence = int(float(distance_to_parallel_road) > 500)
        else:
            route_independence = 1
        disaster.append(
            fmean(
                (
                    critical_facilities[index],
                    no_parallel_road,
                    int(row["parallel_road_crosses_hazard_zone"]),
                    int(row["has_emergency_transport_road_connection"]),
                    route_independence,
                )
            )
        )

        logistics.append(
            fmean(
                (
                    int(row["has_freight_service"]),
                    int(row["has_freight_or_port_connection"]),
                    1 - int(row["truck_substitution_possible"]),
                )
            )
        )

    return life, disaster, logistics


def _ranks(station_ids: Sequence[str], scores: Sequence[float]) -> dict[str, int]:
    ordered = sorted(zip(station_ids, scores), key=lambda item: (-item[1], item[0]))
    return {station_id: rank for rank, (station_id, _) in enumerate(ordered, start=1)}


def _largest_eigenvector(
    matrix: Sequence[Sequence[float]],
) -> tuple[float, list[float]]:
    """Return the unique largest eigenpair of a real symmetric matrix."""
    size = len(matrix)
    work = [list(row) for row in matrix]
    vectors = [[float(i == j) for j in range(size)] for i in range(size)]

    for _ in range(100):
        p, q = max(
            ((i, j) for i in range(size) for j in range(i + 1, size)),
            key=lambda pair: abs(work[pair[0]][pair[1]]),
        )
        if abs(work[p][q]) <= _PCA_TOLERANCE:
            break

        app = work[p][p]
        aqq = work[q][q]
        apq = work[p][q]
        tau = (aqq - app) / (2 * apq)
        if tau >= 0:
            tangent = 1 / (tau + sqrt(1 + tau * tau))
        else:
            tangent = -1 / (-tau + sqrt(1 + tau * tau))
        cosine = 1 / sqrt(1 + tangent * tangent)
        sine = tangent * cosine

        for index in range(size):
            if index in (p, q):
                continue
            aip = work[index][p]
            aiq = work[index][q]
            work[index][p] = work[p][index] = cosine * aip - sine * aiq
            work[index][q] = work[q][index] = sine * aip + cosine * aiq

        work[p][p] = (
            cosine * cosine * app
            - 2 * sine * cosine * apq
            + sine * sine * aqq
        )
        work[q][q] = (
            sine * sine * app
            + 2 * sine * cosine * apq
            + cosine * cosine * aqq
        )
        work[p][q] = work[q][p] = 0.0

        for index in range(size):
            vip = vectors[index][p]
            viq = vectors[index][q]
            vectors[index][p] = cosine * vip - sine * viq
            vectors[index][q] = sine * vip + cosine * viq
    else:
        raise ValueError("PCA eigensolver did not converge")

    eigenvalues = [work[index][index] for index in range(size)]
    order = sorted(range(size), key=lambda index: eigenvalues[index], reverse=True)
    largest_index = order[0]
    largest = eigenvalues[largest_index]
    second = eigenvalues[order[1]]
    if largest <= _PCA_TOLERANCE:
        raise ValueError("PCA requires variation in the category scores")
    if abs(largest - second) <= _PCA_TOLERANCE * max(1.0, abs(largest)):
        raise ValueError("PCA first component is not unique")
    return largest, [vectors[index][largest_index] for index in range(size)]


def _nonnegative_first_component(
    covariance: Sequence[Sequence[float]],
) -> tuple[float, list[float]]:
    """Return the maximum-variance unit vector in the non-negative orthant.

    The three category scores are already oriented so that larger always means
    greater social impact.  An unconstrained PCA loading may reverse one of
    those meanings.  Projected power iteration from every axis and the equal
    weight vector keeps that semantic contract while retaining PCA's
    variance-maximising purpose.
    """
    size = len(covariance)
    if size == 0 or any(len(row) != size for row in covariance):
        raise ValueError("PCA covariance matrix must be non-empty and square")

    spectral_bound = max(
        (sum(abs(value) for value in row) for row in covariance), default=0.0
    )
    if spectral_bound <= _PCA_TOLERANCE:
        raise ValueError("PCA requires variation in the category scores")
    step = 1.0 / spectral_bound
    starts = [
        [float(index == axis) for index in range(size)] for axis in range(size)
    ]
    starts.append([1.0 / sqrt(size)] * size)

    candidates: list[tuple[float, list[float]]] = []
    for start in starts:
        loading = start
        for _ in range(10_000):
            gradient = [
                sum(covariance[row][column] * loading[column] for column in range(size))
                for row in range(size)
            ]
            projected = [
                max(0.0, loading[index] + step * gradient[index])
                for index in range(size)
            ]
            norm = sqrt(sum(value * value for value in projected))
            if norm <= _PCA_TOLERANCE:
                break
            updated = [value / norm for value in projected]
            if max(abs(left - right) for left, right in zip(updated, loading)) <= 1e-14:
                loading = updated
                break
            loading = updated
        variance = sum(
            loading[row] * covariance[row][column] * loading[column]
            for row in range(size)
            for column in range(size)
        )
        candidates.append((variance, loading))

    variance, loading = max(candidates, key=lambda item: item[0])
    if variance <= _PCA_TOLERANCE:
        raise ValueError("PCA requires variation in the category scores")
    return variance, loading


def _pca_scores(
    life: Sequence[float],
    disaster: Sequence[float],
    logistics: Sequence[float],
    simple_scores: Sequence[float],
) -> tuple[list[float], tuple[float, float, float], float]:
    if len(simple_scores) < 2:
        raise ValueError("PCA requires at least two stations")
    columns = (life, disaster, logistics)
    means = [fmean(column) for column in columns]
    centered = [
        [columns[column][row] - means[column] for column in range(3)]
        for row in range(len(simple_scores))
    ]
    divisor = len(simple_scores) - 1
    covariance = [
        [
            sum(row[left] * row[right] for row in centered) / divisor
            for right in range(3)
        ]
        for left in range(3)
    ]
    variance, loading = _nonnegative_first_component(covariance)
    component = [
        sum(value * weight for value, weight in zip(row, loading))
        for row in centered
    ]
    total_variance = sum(covariance[index][index] for index in range(3))
    explained_ratio = variance / total_variance
    return (
        _minmax(component, "non-negative PCA first-component score"),
        (loading[0], loading[1], loading[2]),
        explained_ratio,
    )


def build_impact_scores(
    rows: Iterable[Mapping[str, Any]],
    *,
    expected_station_ids: Iterable[str] | None = None,
) -> ImpactBuildResult:
    """Build simple-average and PCA sensitivity scores from station indicators."""
    parsed = _parse_rows(rows, expected_station_ids)
    life, disaster, logistics = _category_scores(parsed)
    simple_scores = [
        fmean((life[index], disaster[index], logistics[index]))
        for index in range(len(parsed))
    ]
    pca_scores, pca_loadings, pca_explained_variance_ratio = _pca_scores(
        life, disaster, logistics, simple_scores
    )
    station_ids = [str(row["station_id"]) for row in parsed]
    simple_ranks = _ranks(station_ids, simple_scores)
    pca_ranks = _ranks(station_ids, pca_scores)

    def output_rows(scores: Sequence[float], ranks: Mapping[str, int]):
        return tuple(
            {
                "station_id": station_id,
                "impact_score": scores[index],
                "impact_rank": ranks[station_id],
                "impact_life": life[index],
                "impact_disaster": disaster[index],
                "impact_logistics": logistics[index],
            }
            for index, station_id in enumerate(station_ids)
        )

    return ImpactBuildResult(
        simple_rows=output_rows(simple_scores, simple_ranks),
        pca_rows=output_rows(pca_scores, pca_ranks),
        pca_loadings=pca_loadings,
        pca_explained_variance_ratio=pca_explained_variance_ratio,
    )


def write_impact_csv(
    rows: Iterable[Mapping[str, str | int | float]], path: str | Path
) -> int:
    """Write a fixed-contract impact CSV without replacing an existing file."""
    output_rows = list(rows)
    if not output_rows:
        raise ValueError("impact output must not be empty")
    seen_station_ids: set[str] = set()
    station_ids: list[str] = []
    scores: list[float] = []
    ranks: dict[str, int] = {}
    score_columns = (
        "impact_score",
        "impact_life",
        "impact_disaster",
        "impact_logistics",
    )
    for row_number, row in enumerate(output_rows, start=2):
        if set(row) != set(IMPACT_OUTPUT_COLUMNS):
            raise ValueError(
                f"line {row_number}: impact output row does not match the fixed contract"
            )
        station_id = _station_id(row, row_number)
        if station_id in seen_station_ids:
            raise ValueError(f"line {row_number}: duplicate station_id {station_id}")
        seen_station_ids.add(station_id)
        station_ids.append(station_id)
        for column in score_columns:
            try:
                value = float(row[column])
            except (TypeError, ValueError) as exc:
                raise ValueError(
                    f"line {row_number}: {column} must be between 0 and 1"
                ) from exc
            if not isfinite(value) or not 0 <= value <= 1:
                raise ValueError(
                    f"line {row_number}: {column} must be between 0 and 1"
                )
        scores.append(float(row["impact_score"]))
        rank_value = row["impact_rank"]
        if isinstance(rank_value, bool):
            raise ValueError(f"line {row_number}: impact_rank must be an integer")
        try:
            rank = int(rank_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"line {row_number}: impact_rank must be an integer"
            ) from exc
        if isinstance(rank_value, float) and not rank_value.is_integer():
            raise ValueError(f"line {row_number}: impact_rank must be an integer")
        if isinstance(rank_value, str) and rank_value.strip() != str(rank):
            raise ValueError(f"line {row_number}: impact_rank must be an integer")
        ranks[station_id] = rank

    expected_ranks = _ranks(station_ids, scores)
    if ranks != expected_ranks:
        raise ValueError(
            "impact_rank must be a consecutive score-descending rank with "
            "station_id as the tie-breaker"
        )

    destination_path = Path(path)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    with destination_path.open("x", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(
            destination, fieldnames=IMPACT_OUTPUT_COLUMNS, lineterminator="\n"
        )
        writer.writeheader()
        for row in output_rows:
            writer.writerow(
                {
                    "station_id": row["station_id"],
                    "impact_score": f"{float(row['impact_score']):.12g}",
                    "impact_rank": int(row["impact_rank"]),
                    "impact_life": f"{float(row['impact_life']):.12g}",
                    "impact_disaster": f"{float(row['impact_disaster']):.12g}",
                    "impact_logistics": f"{float(row['impact_logistics']):.12g}",
                }
            )
    return len(output_rows)


def _validated_rank_by_station(
    rows: Iterable[Mapping[str, Any]],
    *,
    score_column: str,
    rank_column: str,
    label: str,
) -> dict[str, int]:
    ranks: dict[str, int] = {}
    scored_ranks: list[tuple[str, float, int]] = []
    for row_number, row in enumerate(rows, start=2):
        station_id = _station_id(row, row_number)
        if station_id in ranks:
            raise ValueError(f"{label}: duplicate station_id {station_id}")
        try:
            score = float(row[score_column])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(
                f"{label}: {score_column} must be a number between 0 and 1"
            ) from exc
        if not isfinite(score) or not 0 <= score <= 1:
            raise ValueError(
                f"{label}: {score_column} must be a number between 0 and 1"
            )
        rank_value = row.get(rank_column)
        if isinstance(rank_value, bool):
            raise ValueError(f"{label}: {rank_column} must be a positive integer")
        try:
            rank = int(rank_value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label}: {rank_column} must be a positive integer") from exc
        if isinstance(rank_value, float) and not rank_value.is_integer():
            raise ValueError(f"{label}: {rank_column} must be a positive integer")
        if isinstance(rank_value, str) and rank_value.strip() != str(rank):
            raise ValueError(f"{label}: {rank_column} must be a positive integer")
        if rank <= 0:
            raise ValueError(f"{label}: {rank_column} must be a positive integer")
        ranks[station_id] = rank
        scored_ranks.append((station_id, score, rank))
    if not ranks:
        raise ValueError(f"{label} must not be empty")
    row_count = len(scored_ranks)
    if any(rank > row_count for _, _, rank in scored_ranks):
        raise ValueError(f"{label}: {rank_column} must not exceed the row count")
    if min(rank for _, _, rank in scored_ranks) != 1:
        raise ValueError(f"{label}: {rank_column} must start at 1")

    expected = {
        station_id: rank
        for rank, (station_id, _, _) in enumerate(
            sorted(scored_ranks, key=lambda item: (-item[1], item[0])), start=1
        )
    }
    if ranks != expected:
        raise ValueError(
            f"{label}: {rank_column} is inconsistent with descending "
            f"{score_column}; ranks must be consecutive with station_id "
            "as the tie-breaker"
        )
    return ranks


def compare_upper_right_quadrants(
    prediction_rows: Iterable[Mapping[str, Any]],
    simple_rows: Iterable[Mapping[str, Any]],
    pca_rows: Iterable[Mapping[str, Any]],
) -> QuadrantComparison:
    """Compare rank-based upper-right sets for simple and PCA impact scores."""
    prediction_ranks = _validated_rank_by_station(
        prediction_rows,
        score_column="collapse_prob",
        rank_column="pred_rank",
        label="predictions",
    )
    simple_ranks = _validated_rank_by_station(
        simple_rows,
        score_column="impact_score",
        rank_column="impact_rank",
        label="simple impact",
    )
    pca_ranks = _validated_rank_by_station(
        pca_rows,
        score_column="impact_score",
        rank_column="impact_rank",
        label="PCA impact",
    )
    station_ids = set(prediction_ranks)
    if set(simple_ranks) != station_ids or set(pca_ranks) != station_ids:
        raise ValueError("prediction, simple impact, and PCA station_ids must match exactly")

    rank_cutoff = ceil(len(station_ids) * 0.25)
    simple_upper_right = {
        station_id
        for station_id in station_ids
        if prediction_ranks[station_id] <= rank_cutoff
        and simple_ranks[station_id] <= rank_cutoff
    }
    pca_upper_right = {
        station_id
        for station_id in station_ids
        if prediction_ranks[station_id] <= rank_cutoff
        and pca_ranks[station_id] <= rank_cutoff
    }
    overlap = simple_upper_right & pca_upper_right
    union = simple_upper_right | pca_upper_right
    jaccard = len(overlap) / len(union) if union else 1.0
    return QuadrantComparison(
        station_count=len(station_ids),
        rank_cutoff=rank_cutoff,
        simple_count=len(simple_upper_right),
        pca_count=len(pca_upper_right),
        overlap_count=len(overlap),
        union_count=len(union),
        jaccard=jaccard,
        simple_station_ids=tuple(sorted(simple_upper_right)),
        pca_station_ids=tuple(sorted(pca_upper_right)),
    )
