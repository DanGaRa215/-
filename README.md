# 地方鉄道の利用崩壊予測

JR東日本管内の駅について、乗車人員シェアの5年後30%減を予測し、社会的影響と
組み合わせて「需要統計の死角に置かれた駅」を特定する分析リポジトリ。

共同作業の駅マスタ、空間結合、固定した出力契約は
[`docs/shared-foundation.md`](docs/shared-foundation.md) を参照。
担当A（予測）の出典・時点規則・既知の限界は
[`docs/prediction-pipeline.md`](docs/prediction-pipeline.md) を参照。

担当Bの影響スコア算出とPCA感度分析は
[`docs/impact-score.md`](docs/impact-score.md)、一次資料の検証結果は
[`docs/primary-source-verification.md`](docs/primary-source-verification.md) を参照。
実データの取得元、駅別属性の判定規則、既知の制約は
[`docs/impact-data-pipeline.md`](docs/impact-data-pipeline.md) に記録している。

担当Bの生成済み成果物は次の5ファイル。

- `data/processed/impact_indicators.csv`
- `data/processed/impact_indicator_audit.csv`
- `data/processed/impact_data_quality.json`
- `data/processed/impact.csv`（単純平均・主成果物）
- `data/processed/impact_pca.csv`（PCA感度分析）

## 検証

データ取得・整形・契約検証は Python 標準ライブラリだけで動く。

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```

## 予測パイプライン（担当A）

学習だけは外部ライブラリを使うため、既存環境を再利用する venv を作る。

```bash
python -m venv --system-site-packages .venv
.venv/bin/pip install lightgbm xgboost catboost pyshp
```

e-Stat から人口を取る場合は、無料のアプリケーションIDを `.env` に置く（gitignore 済み）。

```bash
echo 'ESTAT_APP_ID=<your id>' > .env
```

```bash
python scripts/download_ridership.py            # 取得（低速・再開可能）
python scripts/build_ridership_labels.py        # パネルとラベル
# または外部CSVから:
python scripts/build_ridership_labels.py --csv-root /path/to/passenger_by_year
python scripts/build_geography.py               # 静的な地理特徴量
python scripts/assign_municipality_history.py   # 国調時点の市区町村コード
.venv/bin/python scripts/train_models.py        # 11候補の比較と pred.csv
.venv/bin/python scripts/make_figures.py        # 重要度・比較の図
python scripts/validate_contract.py pred data/processed/pred.csv
# 散布図（担当Bの impact.csv 到着後）:
.venv/bin/python scripts/make_scatter.py --impact data/processed/impact.csv
python3 scripts/validate_handoff.py data/processed/pred.csv data/processed/impact.csv
python3 scripts/build_web_slides.py           # Web発表スライド（13枚）
```

出力は `artifacts/reports/`（モデル比較、早期検知の2段表、感度分析、監査表）と
`artifacts/figures/`。Webスライドは [`presentation/`](presentation/)（`index.html` をブラウザで開くか `python3 -m http.server`）。**Render へのデプロイ手順**は [`presentation/README.md`](presentation/README.md#render-デプロイ) を参照。
