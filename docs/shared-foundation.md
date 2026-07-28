# 共同基盤（計画 §2・§4）

## 駅マスタ

`data/processed/station_master.csv` は、国土数値情報の次の固定版から作る。

- 鉄道データ N02-19（2019年12月31日時点、分析期間の終端）
- 行政区域データ N03-2025（2025年1月1日時点）
- 運営会社が `東日本旅客鉄道` の駅のみを対象とする

列は `station_id, station_name, line_name, pref, lat, lon` の順とする。

### 同名駅・複数路線の扱い

- N02-19 には駅コードがないため、同名かつ座標が300m以内の駅形状を同一の
  物理駅として1行にまとめる。
- 複数路線は `line_name` に重複なく格納し、`|` で連結する。
- 同名でも300mを超えて離れた駅は別駅とし、別の `station_id` を付ける。
- 座標は、同じグループに属する全駅形状の全頂点の平均とする。
- `pref` は駅座標と N03 行政区域との空間結合で付与する。
- `station_id` は北から南（同緯度では経度、駅名の順）に `JRE_0001` から付ける。
  固定した N02-19 を更新すると再採番され得るため、分析中に版を変更しない。

JR東日本の乗車人員表との突合では、駅名だけで自動結合しない。同名駅は路線名で
特定する。`阿佐ケ谷` / `阿佐ヶ谷` や `大久保（中央本線）` / `大久保` の表記差は
`data/reference/station_name_aliases.csv` に記録し、駅マスタの名称は N02 の原表記を
維持する。1999〜2018年度の取得時に未知の表記や2019年時点で廃止済みの駅が見つかった
場合は、黙って落とさずクロスウォークまたは駅マスタへ追加する。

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
0件だった結果は `count=0` とする。これは乗車人員の欠損を0埋めする処理ではない。

## 出力契約

列名・順序・型は `contracts/output_contracts.json` を固定値とする。

- `pred.csv`: `station_id:str`, `collapse_prob:float`, `pred_rank:int`
- `impact.csv`: `station_id:str`, `impact_score:float`, `impact_rank:int`,
  `impact_life:float`, `impact_disaster:float`, `impact_logistics:float`

`station_id` は重複不可。順位は正の整数とする。順位の同値処理は担当ごとの実装に
委ねる。`collapse_prob` と `impact_score` は 0〜1 とする。

受け渡し前に次を実行する。

```bash
python scripts/validate_contract.py pred pred.csv
python scripts/validate_contract.py impact impact.csv
```

散布図では順位の上位25%を使う。確率やスコアの絶対値では象限を切らない。
