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

from station_collapse.features import build_feature_rows, feature_columns  # noqa: E402
from station_collapse.modeling import (  # noqa: E402
    TARGET,
    Dataset,
    build_datasets,
    candidate_factories,
    evaluate_scores,
    fit_candidate,
    load_labels,
    select_main_table,
    trend_rule_scores,
)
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
    parser.add_argument("--output-dir", default="data/processed")
    parser.add_argument("--audit-dir", default="artifacts/reports")
    parser.add_argument("--pred-base-year", type=int, default=2014)
    args = parser.parse_args()

    import numpy as np

    labels = load_labels(args.labels)
    if not labels:
        raise SystemExit(f"{args.labels} has no rows; run build_ridership_labels.py first")

    feature_rows, skipped = build_feature_rows(
        args.panel, args.station_master, BASE_YEARS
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

    started = time.perf_counter()
    scores = trend_rule_scores(evaluation)
    results.append(
        evaluate_scores(
            "trend_rule", "baseline", evaluation.y, scores,
            evaluation.early_detection, 0.0, time.perf_counter() - started, [],
        )
    )

    factories = candidate_factories()
    for name in EXPECTED_CANDIDATES:
        if name not in factories:
            missing_libraries.append(name)
            continue
        family, factory = factories[name]
        try:
            fit_started = time.perf_counter()
            model, notes = fit_candidate(name, factory, train, tune_select)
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

        results.append(
            evaluate_scores(
                name, family, evaluation.y, np.asarray(scores, dtype=float),
                evaluation.early_detection, fit_seconds, predict_seconds, notes,
            )
        )

    audit_dir = Path(args.audit_dir)
    write_csv(
        audit_dir / "model_comparison.csv",
        [
            {
                "model": r.name,
                "family": r.family,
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
            "model", "family", "pr_auc", "recall_at_100", "hits_at_100", "roc_auc",
            "accuracy", "early_pr_auc", "early_samples", "early_positives",
            "fit_seconds", "predict_seconds", "notes",
        ],
    )

    main_table = select_main_table(results)
    report = {
        "target": TARGET,
        "feature_columns": columns,
        "split_sizes": {
            name: {"samples": len(d.y), "positives": int(d.y.sum())}
            for name, d in datasets.items()
        },
        "feature_rows_skipped": len(skipped),
        "missing_libraries": missing_libraries,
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
        args, feature_rows, columns, labels, train, tune_select, main_table, results
    )
    print(json.dumps(report["main_table"], ensure_ascii=False, indent=2, default=float))


def _write_predictions(
    args, feature_rows, columns, labels, train: Dataset, tune_select: Dataset,
    main_table, results,
) -> None:
    """Score every station at the latest base year with the best tree model."""
    import numpy as np

    best = main_table.get("model2_best_tree") or main_table.get("model1_best_linear")
    if best is None or best.pr_auc != best.pr_auc:
        print("no usable model for pred.csv", flush=True)
        return

    family, factory = candidate_factories()[best.name]
    model, _ = fit_candidate(best.name, factory, train, tune_select)

    rows = [row for row in feature_rows if row["base_year"] == args.pred_base_year]
    if not rows:
        print(f"no feature rows at base year {args.pred_base_year}", flush=True)
        return
    X = np.asarray([[float(row[c]) for c in columns] for row in rows], dtype=float)
    probabilities = (
        model.predict_proba(X)[:, 1]
        if hasattr(model, "predict_proba")
        else model.decision_function(X)
    )
    probabilities = np.clip(probabilities, 0.0, 1.0)

    order = np.argsort(-probabilities, kind="stable")
    ranks = np.empty(len(order), dtype=int)
    ranks[order] = np.arange(1, len(order) + 1)

    write_csv(
        Path(args.output_dir) / "pred.csv",
        [
            {
                "station_id": row["station_id"],
                "collapse_prob": f"{float(probability):.6f}",
                "pred_rank": int(rank),
            }
            for row, probability, rank in zip(rows, probabilities, ranks)
        ],
        ["station_id", "collapse_prob", "pred_rank"],
    )
    print(f"pred.csv: {len(rows)} stations scored with {best.name}", flush=True)


if __name__ == "__main__":
    main()
