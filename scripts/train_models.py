#!/usr/bin/env python3
"""Train every candidate on the time-ordered splits and emit pred.csv."""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.features import (  # noqa: E402
    EARLY_DETECTION_BAND,
    build_feature_rows,
    feature_columns,
)
from station_collapse.modeling import (  # noqa: E402
    TARGET,
    Dataset,
    build_datasets,
    candidate_factories,
    evaluate_scores,
    fit_candidate,
    load_labels,
    search_hyperparameters,
    select_main_table,
    trend_rule_scores,
)
from station_collapse.contracts import rank_by_descending_score  # noqa: E402
from station_collapse.ridership import BASE_YEARS, write_csv  # noqa: E402

EXPECTED_CANDIDATES = (
    "logreg_l1",
    "logreg_l2",
    "logreg_elasticnet",
    "random_forest",
    "extra_trees",
    "hist_gradient_boosting",
    "lightgbm",
    "xgboost",
    "catboost",
    "rbf_svm",
    "mlp",
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--panel", default="data/processed/ridership_panel.csv")
    parser.add_argument("--labels", default="data/processed/labels.csv")
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--population", default="data/processed/municipality_population.csv")
    parser.add_argument(
        "--municipality-history",
        default="data/processed/station_municipality_history.csv",
    )
    parser.add_argument("--output-dir", default="data/processed")
    parser.add_argument("--geography", default="data/processed/station_geography.csv")
    parser.add_argument("--commuting", default="data/processed/municipality_commuting.csv")
    parser.add_argument("--indicators", default="data/processed/municipality_indicators.csv")
    parser.add_argument("--audit-dir", default="artifacts/reports")
    parser.add_argument("--pred-base-year", type=int, default=2014)
    parser.add_argument(
        "--min-early-positives",
        type=int,
        default=10,
        help="below this, the early-detection band is widened as the plan allows",
    )
    args = parser.parse_args()

    import numpy as np

    labels = load_labels(args.labels)
    if not labels:
        raise SystemExit(f"{args.labels} has no rows; run build_ridership_labels.py first")

    band = EARLY_DETECTION_BAND
    population = args.population if Path(args.population).exists() else None
    history = (
        args.municipality_history
        if Path(args.municipality_history).exists()
        else None
    )
    if population is None or history is None:
        print("population features unavailable; using utilisation features only", flush=True)
    feature_rows, skipped = build_feature_rows(
        args.panel, args.station_master, BASE_YEARS, band, population, history, args.geography, args.commuting,
        args.indicators,
    )
    early_positives = _count_early_positives(feature_rows, labels)
    if early_positives < args.min_early_positives:
        # The plan allows relaxing +-5% to +-10% only when the subsample is too
        # small to say anything, and the band used must be reported.
        band = 0.10
        feature_rows, skipped = build_feature_rows(
            args.panel, args.station_master, BASE_YEARS, band, population, history, args.geography, args.commuting,
        args.indicators,
        )
        print(
            f"early-detection band widened to +-{band:.0%} "
            f"({early_positives} positives at +-{EARLY_DETECTION_BAND:.0%})",
            flush=True,
        )
    columns = feature_columns(feature_rows)
    datasets = build_datasets(feature_rows, labels, columns)
    train, tune_search, tune_select, evaluation = (
        datasets["train"],
        datasets["tune_search"],
        datasets["tune_select"],
        datasets["eval"],
    )

    for name, dataset in datasets.items():
        print(
            f"{name}: {len(dataset.y)} samples, {int(dataset.y.sum())} positives, "
            f"{int(dataset.early_detection.sum())} early-detection",
            flush=True,
        )
    if len(train.y) == 0 or len(evaluation.y) == 0:
        raise SystemExit("train or eval split is empty; not enough fiscal years yet")

    results = []
    missing_libraries = []
    best_params: dict = {}

    selection_scores = trend_rule_scores(tune_select)
    selection_result = evaluate_scores(
        "trend_rule", "baseline", tune_select.y, selection_scores,
        tune_select.early_detection, 0.0, 0.0, [],
    )
    started = time.perf_counter()
    scores = trend_rule_scores(evaluation)
    result = evaluate_scores(
        "trend_rule", "baseline", evaluation.y, scores,
        evaluation.early_detection, 0.0, time.perf_counter() - started, [],
    )
    result.selection_pr_auc = selection_result.pr_auc
    results.append(result)

    factories = candidate_factories()
    for name in EXPECTED_CANDIDATES:
        if name not in factories:
            missing_libraries.append(name)
            continue
        family, factory = factories[name]
        try:
            fit_started = time.perf_counter()
            # Hyper-parameters come from the 2010 split; the evaluation years are
            # never consulted for any choice.
            params, search_score = search_hyperparameters(
                name, factory, train, tune_search
            )
            best_params[name] = {"params": params, "tune_search_pr_auc": search_score}

            # Choose the representative of each model family on 2011 only.
            # SVM uses its raw decision function here; calibrating and scoring on
            # the same tune-select rows would make its selection score optimistic.
            selection_model, _ = fit_candidate(
                name, factory, train, tune_select, params, calibrate=False
            )
            selection_scores = (
                selection_model.predict_proba(tune_select.X)[:, 1]
                if hasattr(selection_model, "predict_proba")
                else selection_model.decision_function(tune_select.X)
            )
            selection_result = evaluate_scores(
                name, family, tune_select.y,
                np.asarray(selection_scores, dtype=float),
                tune_select.early_detection, 0.0, 0.0, [],
            )

            # Only after the 2011 selection score is fixed do we touch eval.
            # SVM probability calibration is also confined to 2011.
            model, notes = fit_candidate(name, factory, train, tune_select, params)
            fit_seconds = time.perf_counter() - fit_started

            predict_started = time.perf_counter()
            if hasattr(model, "predict_proba"):
                scores = model.predict_proba(evaluation.X)[:, 1]
            else:
                scores = model.decision_function(evaluation.X)
            predict_seconds = time.perf_counter() - predict_started
        except Exception as exc:  # noqa: BLE001 - report, never silently drop
            results.append(
                evaluate_scores(
                    name, family, evaluation.y, np.zeros(len(evaluation.y)),
                    evaluation.early_detection, 0.0, 0.0,
                    [f"failed: {type(exc).__name__}: {exc}"],
                )
            )
            continue

        result = evaluate_scores(
            name, family, evaluation.y, np.asarray(scores, dtype=float),
            evaluation.early_detection, fit_seconds, predict_seconds, notes,
        )
        result.selection_pr_auc = selection_result.pr_auc
        results.append(result)

    audit_dir = Path(args.audit_dir)
    write_csv(
        audit_dir / "model_comparison.csv",
        [
            {
                "model": r.name,
                "family": r.family,
                "tune_select_pr_auc": (
                    ""
                    if r.selection_pr_auc is None
                    else f"{r.selection_pr_auc:.6g}"
                ),
                "pr_auc": f"{r.pr_auc:.6g}",
                "recall_at_100": f"{r.recall_at_k:.6g}",
                "hits_at_100": r.hits_at_k,
                "roc_auc": f"{r.roc_auc:.6g}",
                "accuracy": f"{r.accuracy:.6g}",
                "early_pr_auc": "" if r.early_pr_auc is None else f"{r.early_pr_auc:.6g}",
                "early_samples": r.early_samples,
                "early_positives": r.early_positives,
                "fit_seconds": f"{r.fit_seconds:.3f}",
                "predict_seconds": f"{r.predict_seconds:.3f}",
                "notes": ";".join(r.notes),
            }
            for r in results
        ],
        [
            "model", "family", "tune_select_pr_auc", "pr_auc", "recall_at_100",
            "hits_at_100", "roc_auc", "accuracy", "early_pr_auc",
            "early_samples", "early_positives",
            "fit_seconds", "predict_seconds", "notes",
        ],
    )

    main_table = select_main_table(results)
    _write_early_detection_table(audit_dir, main_table, band)
    _write_disaster_sensitivity(audit_dir, labels, results, evaluation, main_table)
    report = {
        "target": TARGET,
        "early_detection_band": band,
        "feature_columns": columns,
        "split_sizes": {
            name: {"samples": len(d.y), "positives": int(d.y.sum())}
            for name, d in datasets.items()
        },
        "feature_rows_skipped": len(skipped),
        "missing_libraries": missing_libraries,
        "model_selection_basis": "2011 tune_select PR-AUC",
        "hyperparameters": best_params,
        "main_table": {
            slot: (None if result is None else asdict(result))
            for slot, result in main_table.items()
        },
    }
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "model_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, default=float) + "\n",
        encoding="utf-8",
    )

    _write_predictions(
        args, columns, train, tune_select, main_table, best_params, band,
    )
    print(json.dumps(report["main_table"], ensure_ascii=False, indent=2, default=float))


def _count_early_positives(feature_rows, labels) -> int:
    return sum(
        1
        for row in feature_rows
        if row.get("is_early_detection", 0.0)
        and labels.get((row["station_id"], row["base_year"]), {}).get(TARGET) == "1"
    )


def _write_early_detection_table(audit_dir: Path, main_table, band: float) -> None:
    """The two-row table the presentation needs: all samples vs early detection.

    Even when the models tie overall, a gap in the lower row is the result the
    plan is built around.
    """
    slots = [
        "model0_trend_rule",
        "model1_best_linear",
        "model2_best_tree",
        "model3_best_other",
    ]
    rows = []
    for sample, attribute in (
        ("全サンプル", "pr_auc"),
        (f"早期検知サブサンプル(±{band:.0%})", "early_pr_auc"),
    ):
        row = {"sample": sample}
        for slot in slots:
            result = main_table.get(slot)
            value = getattr(result, attribute, None) if result else None
            row[slot] = "" if value is None or value != value else f"{value:.4f}"
            if result is not None:
                row[f"{slot}_name"] = result.name
        rows.append(row)

    write_csv(
        audit_dir / "early_detection_table.csv",
        rows,
        ["sample"] + [item for slot in slots for item in (slot, f"{slot}_name")],
    )


def _write_disaster_sensitivity(audit_dir: Path, labels, results, evaluation, main_table) -> None:
    """Positive rates with and without earthquake-affected lines.

    The exclusion rule already drops suspended years; this shows whether the
    remaining disaster-line stations still move the label balance.
    """
    counts = {"all": [0, 0], "disaster": [0, 0], "non_disaster": [0, 0]}
    for row in labels.values():
        flag = "disaster" if row.get("disaster_flag") == "1" else "non_disaster"
        for key in ("all", flag):
            counts[key][0] += 1
            counts[key][1] += int(row[TARGET])

    write_csv(
        audit_dir / "disaster_sensitivity.csv",
        [
            {
                "subset": subset,
                "samples": total,
                "positives": positives,
                "positive_rate": f"{positives / total:.6g}" if total else "",
            }
            for subset, (total, positives) in counts.items()
        ],
        ["subset", "samples", "positives", "positive_rate"],
    )


def _write_predictions(
    args, columns, train: Dataset, tune_select: Dataset, main_table, best_params, band: float,
) -> None:
    """Score every station in the master at the latest base year with the adopted linear model."""
    import numpy as np

    best = main_table.get("model1_best_linear") or main_table.get("model2_best_tree")
    if best is None or best.pr_auc != best.pr_auc:
        print("no usable model for pred.csv", flush=True)
        return

    family, factory = candidate_factories()[best.name]
    model, _ = fit_candidate(
        best.name, factory, train, tune_select,
        (best_params.get(best.name) or {}).get("params"),
    )

    population = args.population if Path(args.population).exists() else None
    history = (
        args.municipality_history
        if Path(args.municipality_history).exists()
        else None
    )
    scoring_rows, _ = build_feature_rows(
        args.panel,
        args.station_master,
        [args.pred_base_year],
        band,
        population,
        history,
        args.geography,
        args.commuting,
        args.indicators,
        include_all_stations=True,
        allow_missing_utilisation=True,
    )
    if not scoring_rows:
        print(f"no scoring rows at base year {args.pred_base_year}", flush=True)
        return

    X = np.asarray([[float(row[c]) for c in columns] for row in scoring_rows], dtype=float)
    probabilities = (
        model.predict_proba(X)[:, 1]
        if hasattr(model, "predict_proba")
        else model.decision_function(X)
    )
    probabilities = np.clip(probabilities, 0.0, 1.0)

    station_scores = [
        (row["station_id"], round(float(probability), 6))
        for row, probability in zip(scoring_rows, probabilities)
    ]
    ranks = rank_by_descending_score(station_scores)
    score_by_station = dict(station_scores)

    write_csv(
        Path(args.output_dir) / "pred.csv",
        [
            {
                "station_id": station_id,
                "collapse_prob": f"{score_by_station[station_id]:.6f}",
                "pred_rank": ranks[station_id],
            }
            for station_id in sorted(score_by_station)
        ],
        ["station_id", "collapse_prob", "pred_rank"],
    )
    print(
        f"pred.csv: {len(scoring_rows)} stations scored with {best.name}",
        flush=True,
    )


if __name__ == "__main__":
    main()
