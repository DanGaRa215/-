#!/usr/bin/env python3
"""Build担当A presentation slides 6-9 from pipeline artifacts."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.ridership import write_csv  # noqa: E402

SLIDE_DIR = Path("docs/slides")
FIGURE_DIR = Path("artifacts/figures")
ASSET_DIR = SLIDE_DIR / "assets"


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _fmt(value: float, digits: int = 4) -> str:
    return f"{value:.{digits}f}"


def _model_label(name: str) -> str:
    labels = {
        "trend_rule": "モデル0：過去3年トレンド規則",
        "logreg_l1": "モデル1：L1ロジスティック回帰",
        "logreg_l2": "モデル2：L2ロジスティック回帰",
        "logreg_elasticnet": "モデル1候補：Elastic Net",
        "extra_trees": "モデル2：ExtraTrees",
        "random_forest": "モデル2候補：Random Forest",
        "mlp": "モデル3：小規模NN（MLP）",
        "lightgbm": "付録：LightGBM",
        "xgboost": "付録：XGBoost",
        "catboost": "付録：CatBoost",
    }
    return labels.get(name, name)


def slide_06() -> str:
    return """# スライド6：利用崩壊の定義と除外方針

**担当A** | 計画 §3.A-2 / §3.A-2④

## 指標と目的変数

- 指標は **乗車人員**（1日平均）。乗降客数ではない。
- 基準年度 **t = 1999〜2014**。5年後 **t+5** は 2019年度以内。
- シェア変換：

```
share(i, t) = riders(i, t) / Σ_j riders(j, t)
```

- 目的変数（主）：

```
y_collapse30(i, t) = 1  if  share(i, t+5) / share(i, t) < 0.70
                     0  otherwise
```

補助：20% / 40% / 3年連続減少（感度分析用）

## 欠損処理（0埋め禁止）

- **t 〜 t+5 の6年間に1年でも欠測がある駅×基準年は除外**
- 震災による運休・三セク移管で非掲載になった年は **0にしない**
- 被災路線には `disaster_flag` を立て、感度分析で除外前後を比較

## コロナ期

- 学習・評価は **2020年度以降を使わない**（5年窓がコロナ期に入るため）
- 本分析の判定年度は最大でも 2019年度

## 実データ（今回の実行）

- 乗車人員：外部取得 CSV（1999〜2019、1999年は上位100駅のみ）
- ラベル：**14,324件**（y_collapse30 陽性率 4.5%）
"""


def slide_07(report: dict) -> str:
    main = report["main_table"]
    rows = []
    for key in ("model0_trend_rule", "model1_best_linear", "model2_best_tree", "model3_best_other"):
        model = main[key]
        rows.append(
            (
                _model_label(model["name"]),
                _fmt(model["pr_auc"]),
                _fmt(model["recall_at_k"], 2),
                str(model["hits_at_k"]),
                _fmt(model["roc_auc"]),
            )
        )
    table = "\n".join(
        "| モデル | PR-AUC（主） | Recall@100 | ヒット数 | ROC-AUC（参考） |\n"
        "|---|---:|---:|---:|---:|\n"
        + "\n".join(f"| {name} | {pr} | {rec} | {hits} | {roc} |" for name, pr, rec, hits, roc in rows)
    )
    return f"""# スライド7：モデル比較（評価期間 2012〜2014）

**担当A** | 計画 §3.A-5 / §3.A-6

## 時間分割

| 区分 | 基準年度 |
|---|---|
| 学習 | 2000〜2009 |
| 調整 | 2010〜2011 |
| 評価 | 2012〜2014 |

不均衡対策：`class_weight='balanced'`（SMOTE 不使用）

## 主表（系統ごとの最良）

{table}

- 全11候補の詳細は `artifacts/reports/model_comparison.csv`
- 付録で LightGBM / XGBoost / CatBoost 等も同一条件で比較済み
"""


def slide_08(early_table: list[dict[str, str]]) -> str:
    row_all = next(row for row in early_table if row["sample"] == "全サンプル")
    row_early = next(row for row in early_table if "早期検知" in row["sample"])
    table = (
        "| サンプル | モデル0 | モデル1 | モデル2 | モデル3 |\n"
        "|---|---:|---:|---:|---:|\n"
        f"| 全サンプル | {row_all['model0_trend_rule']} | {row_all['model1_best_linear']} "
        f"| {row_all['model2_best_tree']} | {row_all['model3_best_other']} |\n"
        f"| 早期検知サブサンプル（±5%） | {row_early['model0_trend_rule']} | "
        f"{row_early['model1_best_linear']} | {row_early['model2_best_tree']} "
        f"| {row_early['model3_best_other']} |"
    )
    names = (
        f"- モデル0：{row_early['model0_trend_rule_name']}\n"
        f"- モデル1：{row_early['model1_best_linear_name']}\n"
        f"- モデル2：{row_early['model2_best_tree_name']}\n"
        f"- モデル3：{row_early['model3_best_other_name']}"
    )
    return f"""# スライド8：結果① 精度（全体 vs 早期検知）

**担当A** | 計画 §3.A-7（最重要）

## 早期検知サブサンプル

基準年 t で **過去3年の乗車人員変化率が ±5% 以内** の駅。
この集合では過去トレンドが情報を持たない → 人口・地域特徴が効けばここで差が出る。

## PR-AUC 比較表

{table}

（値は PR-AUC。評価期間 2012〜2014）

## 採用モデル名（早期検知行）

{names}

## 解釈メモ

- 全体：ベースライン 0.17 → 最良ツリー **0.28**
- 早期検知：ベースライン 0.08 → 最良線形 **0.22**（差が開く）
- サンプル数：早期検知 1,441件（陽性29件）
"""


def slide_09(importance: list[dict[str, str]]) -> str:
    label_map = {
        "distance_to_tokyo_km": "東京までの距離",
        "commute_out_ratio": "他市区町村通勤率",
        "pop_elderly_ratio": "高齢化率",
        "distance_to_centre_km": "県庁所在地までの距離",
        "pop_working_ratio": "生産年齢人口比率",
        "share_t": "シェア（基準年）",
        "riders_mean3": "過去3年平均乗車人員",
        "riders_t": "乗車人員（基準年）",
        "riders_cv3": "乗車人員の変動係数",
        "pop_total": "市区町村人口",
    }
    top = importance[:10]
    table = "\n".join(
        "| 順位 | 特徴量 | 重要度 |\n|---|---|---:|\n"
        + "\n".join(
            f"| {row['rank']} | {label_map.get(row['feature'], row['feature'])} | {row['importance']} |"
            for row in top
        )
    )
    return f"""# スライド9：結果② 特徴量重要度

**担当A** | 計画 §3.A-5（ExtraTrees 主表）

## 上位10特徴量

{table}

## 図

![特徴量重要度](../artifacts/figures/feature_importance.png)

（スライド用コピー：`docs/slides/assets/feature_importance.png`）

## 読み取り

- 1位は **東京までの距離**（地理的遠隔性）
- 人口構成（高齢化・生産年齢）と通勤流出も上位
- 利用系（シェア・乗車人員）も寄与するが、早期検知サブサンプルでは人口系が相対的に効く
"""


def slide_10(blind_spots: list[dict[str, str]], provisional: bool) -> str:
    note = (
        "**暫定版**：`impact_provisional.csv`（担当B正式版到着後に差し替え）"
        if provisional
        else "**正式版**：`impact.csv`（担当B）"
    )
    if blind_spots:
        station_lines = "\n".join(
            f"- {row['station_name']}（prob={row['collapse_prob']}, impact={row['impact_score']}）"
            for row in blind_spots[:12]
        )
    else:
        station_lines = "- （impact.csv 到着後に `make_scatter.py` で生成）"
    return f"""# スライド10：結果③ 2軸散布図

**担当A+B** | 計画 §5

{note}

## 象限の切り方

- 絶対値ではなく **順位の上位25% × 上位25%**
- 右上＝**需要統計の死角に置かれた駅**

## 図

![2軸散布図](../artifacts/figures/scatter_quadrants.png)

## 右上象限の駅（上位）

{station_lines}

## 差し替え手順

```bash
python scripts/validate_contract.py impact data/processed/impact.csv
.venv/bin/python scripts/make_scatter.py --impact data/processed/impact.csv
python scripts/make_slides_a.py
```
"""


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", default="artifacts/reports/model_report.json")
    parser.add_argument("--early-table", default="artifacts/reports/early_detection_table.csv")
    parser.add_argument("--importance", default="artifacts/reports/feature_importance.csv")
    parser.add_argument("--blind-spots", default="artifacts/reports/blind_spot_stations.csv")
    parser.add_argument("--provisional-impact", action="store_true")
    parser.add_argument("--output-dir", default=str(SLIDE_DIR))
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    asset_dir = output_dir / "assets"
    output_dir.mkdir(parents=True, exist_ok=True)
    asset_dir.mkdir(parents=True, exist_ok=True)

    report = _read_json(Path(args.report))
    early_table = _read_csv(Path(args.early_table))
    importance = _read_csv(Path(args.importance))

    blind_path = Path(args.blind_spots)
    blind_spots = _read_csv(blind_path) if blind_path.exists() else []

    for name, figure in (
        ("feature_importance.png", FIGURE_DIR / "feature_importance.png"),
        ("model_comparison.png", FIGURE_DIR / "model_comparison.png"),
        ("scatter_quadrants.png", FIGURE_DIR / "scatter_quadrants.png"),
    ):
        if figure.exists():
            shutil.copy2(figure, asset_dir / name)

    slides = {
        "06-collapse-definition.md": slide_06(),
        "07-model-comparison.md": slide_07(report),
        "08-early-detection.md": slide_08(early_table),
        "09-feature-importance.md": slide_09(importance),
        "10-scatter.md": slide_10(blind_spots, args.provisional_impact),
    }
    for filename, content in slides.items():
        (output_dir / filename).write_text(content + "\n", encoding="utf-8")

    index = """# 担当A 発表スライド（6〜10）

計画 §7 に対応する Markdown 原稿。PowerPoint / Keynote へ転記する。

| ファイル | スライド | 状態 |
|---|---|---|
| [06-collapse-definition.md](06-collapse-definition.md) | 崩壊定義・除外方針 | 完成 |
| [07-model-comparison.md](07-model-comparison.md) | モデル0〜3比較 | 完成 |
| [08-early-detection.md](08-early-detection.md) | 全体 vs 早期検知 | 完成 |
| [09-feature-importance.md](09-feature-importance.md) | 特徴量重要度 | 完成 |
| [10-scatter.md](10-scatter.md) | 2軸散布図 | impact.csv 差し替え可 |

再生成：

```bash
python scripts/make_slides_a.py
```
"""
    (output_dir / "README.md").write_text(index + "\n", encoding="utf-8")
    print(f"slides written to {output_dir}")


if __name__ == "__main__":
    main()
