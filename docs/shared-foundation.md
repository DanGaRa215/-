# 共同基盤（計画 §2・§4）

## 駅マスタ

`data/processed/station_master.csv` は、国土数値情報の次の固定版から作る。

- 鉄道データ N02-19（2019年12月31日時点、分析期間の終端）
- 行政区域データ N03-2025（2025年1月1日時点）
- 運営会社が `東日本旅客鉄道` の駅のみを対象とする

列は `station_id, station_name, line_name, pref, lat, lon` の順とする。

### 同名駅・複数路線の扱い

- N02-19 には駅コードがないため、同名かつ座標が600m以内の駅形状を同一の
  物理駅として1行にまとめる。
- 複数路線は `line_name` に重複なく格納し、`|` で連結する。
- 同名でも600mを超えて離れた駅は別駅とし、別の `station_id` を付ける。
- 座標は、同じグループに属する全駅形状の全頂点の平均とする。
- `pref` は駅座標と N03 行政区域との空間結合で付与する。
- 初回の `station_id` は北から南（同緯度では経度、駅名の順）に `JRE_0001` から
  付ける。再生成時は既存の `station_master.csv` を `--id-registry` に指定し、既存駅の
  IDを維持する。新駅は既存の最大番号の後へ追加し、統合された旧IDは再利用しない。

```bash
python scripts/build_station_master.py \
  --stations path/to/N02-19_Station.geojson \
  --boundaries path/to/N03-2025.geojson \
  --id-registry data/processed/station_master.csv \
  --output path/to/new_station_master.csv
```

JR東日本の乗車人員表との突合では、駅名だけで自動結合しない。同名駅は路線名で
特定する。`阿佐ケ谷` / `阿佐ヶ谷` や `大久保（中央本線）` / `大久保` の表記差は
`data/reference/station_name_aliases.csv` に記録し、駅マスタの名称は N02 の原表記を
維持する。1999〜2018年度の取得時に未知の表記や2019年時点で廃止済みの駅が見つかった
場合は、黙って落とさず `data/reference/historical_station_crosswalk.csv` に記録する。
改称・表記差は現行IDへ結合し、2019年時点でJR東日本マスタ外の廃止・移管駅は
`excluded_not_in_2019_jr_east_master` として明示的に除外する。

## 空間結合

`station_collapse.spatial.spatial_join` は、各 `station_id` について半径内の点件数と、
指定列の合計を返す。距離は緯度経度に対する haversine 距離で判定する。

共通 CLI は 500m と 1km を同時に指定できる。

```bash
python scripts/spatial_join.py \
  --stations data/processed/station_master.csv \
  --points path/to/points.csv \
  --radius-m 500 --radius-m 1000 \
  --value-field population \
  --output path/to/joined.csv
```

入力の `lat` / `lon` / 集計値が欠損または数値でない場合は停止する。施設が実際に
0件だった結果は `count=0` とする。緯度は -90〜90、経度は -180〜180 の範囲外なら
停止する。これは乗車人員の欠損を0埋めする処理ではない。

## 出力契約

列名・順序・型は `contracts/output_contracts.json` を固定値とする。

- `pred.csv`: `station_id:str`, `collapse_prob:float`, `pred_rank:int`
- `impact.csv`: `station_id:str`, `impact_score:float`, `impact_rank:int`,
  `impact_life:float`, `impact_disaster:float`, `impact_logistics:float`

`station_id` は前後空白、空文字、重複、駅マスタにない値を不可とする。データ行は
1行以上必要で、ヘッダーより多い・少ないセルも不可とする。順位は1以上かつデータ
行数以下の整数とし、最上位を1として確率またはスコアの降順と整合させる。順位の同値処理は担当ごとの
実装に委ねる。`collapse_prob`、`impact_score`、`impact_life`、
`impact_disaster`、`impact_logistics` はすべて 0〜1 とする。

受け渡し前に次を実行する。

```bash
python scripts/validate_contract.py pred pred.csv
python scripts/validate_contract.py impact impact.csv
python scripts/validate_handoff.py pred.csv impact.csv
```

最後の検証では、両ファイルの `station_id` 集合が完全に一致することも確認する。

散布図では順位の上位25%を使う。確率やスコアの絶対値では象限を切らない。
