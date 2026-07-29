#!/usr/bin/env python3
"""Draw the feature-importance and model-comparison figures.

Importance is read from the fitted model itself (tree impurity gain, or the
absolute standardised coefficient for linear models). SHAP is deliberately not
used; the plan removed it.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.features import build_feature_rows, feature_columns  # noqa: E402
from station_collapse.modeling import (  # noqa: E402
    build_datasets,
    candidate_factories,
    fit_candidate,
    load_labels,
)
from station_collapse.ridership import BASE_YEARS, write_csv  # noqa: E402

JAPANESE_FONTS = ["Hiragino Sans", "Hiragino Maru Gothic Pro", "Yu Gothic", "Meiryo", "IPAexGothic"]

# Feature names as they should read on a slide.
LABELS = {
    "riders_t": "乗車人員（基準年）",
    "riders_mean3": "過去3年平均",
    "riders_trend3": "3年トレンド",
    "riders_cv3": "変動係数",
    "share_t": "シェア（基準年）",
    "share_trend3": "シェアの3年トレンド",
    "change_rate_3y": "3年変化率",
    "share_change_3y": "シェアの3年変化率",
    "decline_streak": "減少連続年数",
    "line_count": "接続路線数",
    "pop_total": "市区町村人口",
    "pop_young_ratio": "年少人口比率",
    "pop_working_ratio": "生産年齢人口比率",
    "pop_elderly_ratio": "高齢化率",
    "pop_change_rate": "人口変化率",
    "pop_change_rate_missing": "人口変化率が欠測",
    "pop_missing": "人口データが欠測",
    "next_station_m": "次駅までの距離",
    "next_station_missing": "次駅が欠測",
    "distance_to_centre_km": "県庁所在地までの距離",
    "distance_to_tokyo_km": "東京までの距離",
    "day_night_ratio": "昼夜間人口比率",
    "commute_out_ratio": "他市区町村への通勤通学率",
    "commute_out_pref_ratio": "他県への通勤通学率",
    "commuting_missing": "通勤データが欠測",
}


def _configure_fonts() -> None:
    import matplotlib
    from matplotlib import font_manager

    available = {font.name for font in font_manager.fontManager.ttflist}
    for name in JAPANESE_FONTS:
        if name in available:
            matplotlib.rcParams["font.family"] = name
            return
    print("warning: no Japanese font found; labels may render as boxes", flush=True)


def importances(model, columns: list[str]) -> list[tuple[str, float]] | None:
    import numpy as np

    estimator = model
    if hasattr(estimator, "named_steps"):
        estimator = estimator.named_steps.get("model", estimator)

    if hasattr(estimator, "feature_importances_"):
        values = np.asarray(estimator.feature_importances_, dtype=float)
    elif hasattr(estimator, "coef_"):
        values = np.abs(np.asarray(estimator.coef_, dtype=float).ravel())
    else:
        return None
    if len(values) != len(columns):
        return None
    total = values.sum()
    if total > 0:
        values = values / total
    return sorted(zip(columns, values), key=lambda item: item[1], reverse=True)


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
    parser.add_argument("--figure-dir", default="artifacts/figures")
    args = parser.parse_args()

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _configure_fonts()

    report_path = Path(args.audit_dir) / "model_report.json"
    if not report_path.exists():
        raise SystemExit(f"{report_path} missing; run train_models.py first")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    best_tree = (report.get("main_table") or {}).get("model2_best_tree")
    if not best_tree:
        raise SystemExit("no tree model in the report; nothing to plot")

    labels = load_labels(args.labels)
    band = float(report.get("early_detection_band", 0.05))
    feature_rows, _ = build_feature_rows(
        args.panel, args.station_master, BASE_YEARS, band,
        args.population if Path(args.population).exists() else None,
        args.municipality_history if Path(args.municipality_history).exists() else None,
        args.geography,
        args.commuting,
        args.indicators,
    )
    columns = feature_columns(feature_rows)
    datasets = build_datasets(feature_rows, labels, columns)

    name = best_tree["name"]
    family, factory = candidate_factories()[name]
    tuned = (report.get("hyperparameters") or {}).get(name) or {}
    model, _ = fit_candidate(
        name, factory, datasets["train"], datasets["tune_select"], tuned.get("params")
    )

    ranked = importances(model, columns)
    if ranked is None:
        raise SystemExit(f"{name} exposes no feature importance")

    figure_dir = Path(args.figure_dir)
    figure_dir.mkdir(parents=True, exist_ok=True)
    write_csv(
        Path(args.audit_dir) / "feature_importance.csv",
        [
            {"rank": index, "feature": feature, "importance": f"{value:.6g}"}
            for index, (feature, value) in enumerate(ranked, start=1)
        ],
        ["rank", "feature", "importance"],
    )

    top = ranked[:15][::-1]
    figure, axis = plt.subplots(figsize=(8, max(3.5, 0.42 * len(top))))
    axis.barh(
        [LABELS.get(feature, feature) for feature, _ in top],
        [value for _, value in top],
        color="#4C78A8",
    )
    axis.set_xlabel("重要度（合計1に正規化）")
    axis.set_title(f"特徴量重要度 — {name}")
    axis.spines[["top", "right"]].set_visible(False)
    figure.tight_layout()
    figure.savefig(figure_dir / "feature_importance.png", dpi=200)
    plt.close(figure)

    _plot_comparison(Path(args.audit_dir), figure_dir, plt)
    print(f"figures written to {figure_dir}", flush=True)
    for feature, value in ranked[:5]:
        print(f"  {feature}: {value:.4f}", flush=True)


def _plot_comparison(audit_dir: Path, figure_dir: Path, plt) -> None:
    path = audit_dir / "model_comparison.csv"
    if not path.exists():
        return
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = [row for row in csv.DictReader(source) if row["pr_auc"]]
    rows.sort(key=lambda row: float(row["pr_auc"]))

    figure, axis = plt.subplots(figsize=(8, max(3.5, 0.42 * len(rows))))
    axis.barh(
        [row["model"] for row in rows],
        [float(row["pr_auc"]) for row in rows],
        color=["#F58518" if row["family"] == "baseline" else "#4C78A8" for row in rows],
    )
    axis.set_xlabel("PR-AUC（評価期間 2012-2014）")
    axis.set_title("モデル比較（橙=ベースライン）")
    axis.spines[["top", "right"]].set_visible(False)
    figure.tight_layout()
    figure.savefig(figure_dir / "model_comparison.png", dpi=200)
    plt.close(figure)


if __name__ == "__main__":
    main()
