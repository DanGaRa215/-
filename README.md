# 地方鉄道の利用崩壊予測

JR東日本管内の駅について、乗車人員シェアの5年後30%減を予測し、社会的影響と
組み合わせて「需要統計の死角に置かれた駅」を特定する分析リポジトリ。

共同作業の駅マスタ、空間結合、固定した出力契約は
[`docs/shared-foundation.md`](docs/shared-foundation.md) を参照。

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

外部パッケージを追加せず、Python 標準ライブラリで実行できる。

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
