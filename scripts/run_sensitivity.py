#!/usr/bin/env python3
"""Sensitivity checks the plan requires before the results can be trusted.

Two questions:

1. Do the earthquake-affected lines drive the result? The missing-year rule
   already drops suspended station-years, but stations on those lines remain.
   Re-running without them entirely should not move the numbers.
2. Does the answer depend on where the collapse threshold sits? The 30% share
   drop is the headline; 20%, 40% and "three years of decline" are re-run to
   show the ranking of models is not an artefact of that one cut.

Hyper-parameters are reused from the main run, so nothing new is selected here
and the evaluation years are still only read once per configuration.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.features import build_feature_rows, feature_columns  # noqa: E402
from station_collapse.modeling import (  # noqa: E402
    build_datasets,
    candidate_factories,
    evaluate_scores,
    fit_candidate,
    load_labels,
    trend_rule_scores,
)
from station_collapse.ridership import BASE_YEARS, write_csv  # noqa: E402

TARGETS = ("y_collapse30", "y_collapse20", "y_collapse40", "y_3yr_decline")


def _slot_models(report: dict) -> dict[str, str]:
    """The four presentation slots chosen by the main run."""
    slots = {}
    for slot, result in (report.get("main_table") or {}).items():
        if result and result.get("name") and result["name"] != "trend_rule":
            slots[slot] = result["name"]
    return slots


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
    parser.add_argument("--geography", default="data/processed/station_geography.csv")
    parser.add_argument("--commuting", default="data/processed/municipality_commuting.csv")
    parser.add_argument("--indicators", default="data/processed/municipality_indicators.csv")
    parser.add_argument("--audit-dir", default="artifacts/reports")
    args = parser.parse_args()

    import numpy as np

    audit_dir = Path(args.audit_dir)
    report_path = audit_dir / "model_report.json"
    if not report_path.exists():
        raise SystemExit(f"{report_path} missing; run train_models.py first")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    band = float(report.get("early_detection_band", 0.05))
    tuned = report.get("hyperparameters") or {}
    slots = _slot_models(report)

    labels = load_labels(args.labels)
    feature_rows, _ = build_feature_rows(
        args.panel, args.station_master, BASE_YEARS, band,
        args.population if Path(args.population).exists() else None,
        args.municipality_history if Path(args.municipality_history).exists() else None,
        args.geography,
        args.commuting,
        args.indicators,
    )
    columns = feature_columns(feature_rows)
    factories = candidate_factories()

    configurations = [
        ("all_stations", None),
        # Drop every station on an affected line, not just the suspended years.
        ("disaster_lines_excluded", lambda row: row.get("disaster_flag") != "1"),
    ]

    rows = []
    for target in TARGETS:
        for config_name, keep in configurations:
            datasets = build_datasets(feature_rows, labels, columns, target, keep)
            train, tune_select, evaluation = (
                datasets["train"], datasets["tune_select"], datasets["eval"]
            )
            if len(evaluation.y) == 0 or int(evaluation.y.sum()) == 0:
                rows.append(
                    {
                        "target": target, "configuration": config_name,
                        "model": "-", "pr_auc": "", "recall_at_100": "",
                        "eval_samples": len(evaluation.y),
                        "eval_positives": int(evaluation.y.sum()),
                        "note": "no positives in the evaluation years",
                    }
                )
                print(
                    f"{target} / {config_name}: skipped, "
                    f"{len(evaluation.y)} eval samples but no positives",
                    flush=True,
                )
                continue

            scored = [("trend_rule", trend_rule_scores(evaluation), [])]
            for slot, name in sorted(slots.items()):
                if name not in factories:
                    continue
                _, factory = factories[name]
                try:
                    model, notes = fit_candidate(
                        name, factory, train, tune_select,
                        (tuned.get(name) or {}).get("params"),
                    )
                    if hasattr(model, "predict_proba"):
                        scores = model.predict_proba(evaluation.X)[:, 1]
                    else:
                        scores = model.decision_function(evaluation.X)
                except Exception as exc:  # noqa: BLE001 - report, never hide
                    rows.append(
                        {
                            "target": target, "configuration": config_name,
                            "model": name, "pr_auc": "", "recall_at_100": "",
                            "eval_samples": len(evaluation.y),
                            "eval_positives": int(evaluation.y.sum()),
                            "note": f"failed: {type(exc).__name__}",
                        }
                    )
                    continue
                scored.append((name, np.asarray(scores, dtype=float), notes))

            for name, scores, notes in scored:
                result = evaluate_scores(
                    name, "-", evaluation.y, scores, evaluation.early_detection,
                    0.0, 0.0, notes,
                )
                rows.append(
                    {
                        "target": target,
                        "configuration": config_name,
                        "model": name,
                        "pr_auc": f"{result.pr_auc:.4f}",
                        "recall_at_100": f"{result.recall_at_k:.4f}",
                        "eval_samples": len(evaluation.y),
                        "eval_positives": int(evaluation.y.sum()),
                        "note": "",
                    }
                )
            print(
                f"{target} / {config_name}: {len(evaluation.y)} eval samples, "
                f"{int(evaluation.y.sum())} positives",
                flush=True,
            )

    write_csv(
        audit_dir / "sensitivity.csv",
        rows,
        [
            "target", "configuration", "model", "pr_auc", "recall_at_100",
            "eval_samples", "eval_positives", "note",
        ],
    )
    _write_summary(audit_dir, rows)
    print(f"sensitivity table -> {audit_dir / 'sensitivity.csv'}", flush=True)


def _write_summary(audit_dir: Path, rows: list[dict]) -> None:
    """Difference in PR-AUC caused by dropping the disaster lines."""
    lookup = {
        (row["target"], row["configuration"], row["model"]): row["pr_auc"]
        for row in rows
        if row["pr_auc"]
    }
    summary = []
    for (target, configuration, model), value in sorted(lookup.items()):
        if configuration != "all_stations":
            continue
        without = lookup.get((target, "disaster_lines_excluded", model))
        if not without:
            continue
        summary.append(
            {
                "target": target,
                "model": model,
                "pr_auc_all": value,
                "pr_auc_without_disaster_lines": without,
                "difference": f"{float(without) - float(value):+.4f}",
            }
        )
    write_csv(
        audit_dir / "sensitivity_summary.csv",
        summary,
        ["target", "model", "pr_auc_all", "pr_auc_without_disaster_lines", "difference"],
    )


if __name__ == "__main__":
    main()
