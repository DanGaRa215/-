# 担当B 影響スコア（計画 B-1・B-2）

## 対象範囲

担当Bの主成果物 `impact.csv` を、計画どおり次の順で算出する。

1. 各項目を「大きいほど社会的影響が大きい」向きの0〜1にそろえる。
2. 生活アクセス、防災、物流の分類内で平均する。
3. 3分類を等重みで平均し、`impact_score` とする。
4. 非負制約付きPCA第1主成分による感度分析を別ファイルへ出す。

スライドと発表原稿は対象外とする。施設・道路・貨物を含む公式データの取得、
駅別属性の生成、単純平均、PCA、固定契約の検証までを実装対象に含める。
取得元と代理変数の定義は [`impact-data-pipeline.md`](impact-data-pipeline.md) を参照。

## 入力契約

入力は1駅1行で、列名と順序を次に固定する。

| 列 | 内容 | 値が大きいときの向き |
|---|---|---|
| `station_id` | `station_master.csv` の結合キー | ― |
| `elderly_population_1km` | 駅1km圏の高齢者人口 | 影響大 |
| `student_population_1km` | 駅1km圏の学生人口 | 影響大 |
| `next_station_distance_m` | 路線上の隣接駅までの距離 | 影響大 |
| `has_alternative_bus` | 代替バスあり=1、なし=0 | 反転する |
| `evacuation_shelter_count_1km` | 駅1km圏の避難所数 | 3施設の合計へ使用 |
| `hospital_count_1km` | 駅1km圏の病院数 | 3施設の合計へ使用 |
| `administrative_facility_count_1km` | 駅1km圏の行政施設数 | 3施設の合計へ使用 |
| `has_parallel_road` | 並行道路あり=1、なし=0 | 反転する |
| `parallel_road_crosses_hazard_zone` | 災害危険区域を通る=1 | 影響大 |
| `has_emergency_transport_road_connection` | 緊急輸送道路との接続あり=1 | 影響大 |
| `distance_to_parallel_road_m` | 並行道路との距離。並行道路なしでは空欄 | 500m超なら経路独立性=1 |
| `has_freight_service` | 貨物列車の運行あり=1 | 影響大 |
| `has_freight_or_port_connection` | 貨物駅・港湾との接続あり=1 | 影響大 |
| `truck_substitution_possible` | トラック代替可能=1、不可能=0 | 反転する |

`station_id` の集合は駅マスタと完全一致させる。欠落駅、余分な駅、重複駅は停止する。
数値列は有限かつ0以上、二値列は厳密に0か1とする。空欄や非数値を0として扱わない。
0は、調査または空間結合で「存在しない／0件」と確認できた場合だけ記録する。
ただし `has_parallel_road=0` の駅だけは `distance_to_parallel_road_m` を空欄（非適用）とし、
経路独立性を1にする。`has_parallel_road=1` では有限かつ0以上の距離を必須とする。

`station_master.csv` には路線上の駅順序がないため、単純な座標最近傍を
`next_station_distance_m` としてはならない。路線順序を持つ鉄道データから事前計算する。
また、共通の `spatial_join` は点データ専用である。道路・危険区域の線／面判定を
同APIへ流用せず、根拠を確認した駅別属性として入力する。

## 単純平均

人口、距離、重要施設数は駅間のmin-maxで0〜1にする。最大値と最小値が同じ場合は
恣意的な値を置かず停止する。

避難所・病院・行政施設は、先に3件数を合計して `critical_facility_count_1km` 相当の
1項目として正規化する。3列を防災平均へ直接入れて施設だけを3倍に重くしない。

分類別の項目は次のとおり。

- 生活アクセス（4項目）：高齢者人口、学生人口、次駅距離、代替バスなし
- 防災（5項目）：重要施設数、並行道路なし、危険区域通過、緊急輸送道路接続、経路独立性
- 物流（3項目）：貨物運行、貨物駅・港湾接続、トラック代替不可

同点は `station_id` の昇順で決定的に分け、`impact_rank` を1からの連番にする。
これにより上位25%の境界と実行結果が入力行順に依存しない。

## PCA感度分析

PCAは項目数の多い分類を暗黙に重くしないよう、0〜1になった3つの分類スコアを入力にする。
通常の第1主成分で分類の一部に負の負荷量が出ると、「分類スコアが高いほど影響大」という入力契約を
逆転させるため、単位長かつ全要素0以上の重みの中で分散を最大化する非負制約付き第1主成分を使う。
得点は0〜1へmin-max変換し、負荷量と説明分散比をCLI出力へ残す。分散がない場合は任意の順位を
作らず停止する。

修正後の実データでは負荷量（生活、防災、物流）は
`(0.197865, 0.132077, 0.971290)`、説明分散比は `0.428961` となり、3分類すべて非負である。

主成果物 `impact.csv` の `impact_score` は単純平均のまま固定する。PCA結果は同じ6列契約の
別ファイルへ出し、固定契約へPCA列を追加しない。「大きく変わらない」の合格閾値は
計画で未確定なので、比較処理は件数とJaccard係数を出すだけで合否判定しない。

## 実行方法

```bash
PYTHONPATH=src python scripts/download_impact_sources.py \
  --stations data/processed/station_master.csv \
  --destination data/raw/impact

PYTHONPATH=src python scripts/build_impact_indicators.py \
  --stations data/processed/station_master.csv \
  --raw-directory data/raw/impact \
  --reference-directory data/reference \
  --cache-directory data/interim/impact \
  --source-lock data/reference/impact_source_lock.json \
  --output data/processed/impact_indicators.csv \
  --audit-output data/processed/impact_indicator_audit.csv \
  --metrics-output data/processed/impact_data_quality.json

PYTHONPATH=src python scripts/build_impact.py \
  --stations data/processed/station_master.csv \
  --indicators data/processed/impact_indicators.csv \
  --output data/processed/impact.csv \
  --pca-output data/processed/impact_pca.csv
```

取得・生成処理はいずれも既存ファイルを上書きしない。生成後、スコアCLI内で固定契約を検証する。

担当Aの `pred.csv` が完成した後、右上象限の集合を比較する。

```bash
PYTHONPATH=src python scripts/compare_impact_methods.py \
  --predictions path/to/pred.csv \
  --simple-impact path/to/impact.csv \
  --pca-impact path/to/impact_pca.csv \
  --output path/to/impact_method_comparison.csv
```

上位25%の順位閾値は `ceil(駅数 × 0.25)`。3入力の `station_id` 集合が一致しない場合や、
順位がスコア降順・同点時の `station_id` 順と矛盾する場合、重複・欠番・駅数超過がある場合は停止する。
