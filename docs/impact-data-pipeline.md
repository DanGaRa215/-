# 担当B 実データ生成工程

確認・生成日は2026年7月29日。対象は現在の `station_master.csv` と一致する1,658駅。
生データは `data/raw/impact/`、派生した駅別属性とスコアは `data/processed/` に分離する。
取得時のURL、バイト数、SHA-256は生データ側の `manifest.json` に保存する。今回追加取得した
2026年時刻表テキストだけは `supplemental_manifest.json` に分けて記録している。さらに
`data/reference/impact_source_lock.json` で駅マスタ、両manifestの内容、全生データのSHA-256を固定し、
生成時にも全件を再照合する。病院座標補正、避難所の未掲載自治体一覧・補完表も同じlockで固定する。

## 公式データ

| 用途 | データ・時点 | 取得元 |
|---|---|---|
| 高齢者人口 | 2020年国勢調査、500mメッシュ `T001192` | [e-Stat 統計地理情報システム](https://www.e-stat.go.jp/gis/statmap-search?page=1&type=1&toukeiCode=00200521) |
| 学生人口 | 2020年国勢調査、500mメッシュ `T001144` の在学者総数 | [e-Stat 統計地理情報システム](https://www.e-stat.go.jp/gis/statmap-search?page=1&type=1&toukeiCode=00200521) |
| 鉄道路線・次駅 | 国土数値情報 `N02-19` | [鉄道データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N02-2019.html) |
| 代替バス | 国土数値情報 `P11-22` | [バス停留所データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-P11-2022.html) |
| 避難所 | 指定避難所の公開CSV、および未掲載4町の自治体公表資料 | [国土地理院](https://hinanmap.gsi.go.jp/hinanjocp/hinanbasho/koukaidate.html) |
| 病院 | 医療機能情報提供制度、2025年12月1日版 | [厚生労働省](https://www.mhlw.go.jp/stf/seisakunitsuite/bunya/kenkou_iryou/iryou/newpage_43373.html) |
| 行政施設 | 国土数値情報 `P05-22` | [市区町村役場データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-P05-2022.html) |
| 並行道路 | 国土数値情報 `N13-24` | [道路データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N13-2024.html) |
| 緊急輸送道路 | 国土数値情報 `N10-24` | [緊急輸送道路データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N10-2024.html) |
| 災害区域 | 国土数値情報 `A33-25`、補助的に `A48-21` | [土砂災害警戒区域](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A33-2025.html) / [災害危険区域](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A48-2021.html) |
| 貨物駅 | 国土数値情報 `P31-13` の座標を現行駅名で絞り込み | [物流拠点データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-P31.html) |
| 現行貨物駅・線名 | JR貨物エリア別サービス案内、2026年コンテナ時刻表 | [JR貨物](https://www.jrfreight.co.jp/service/area.html) / [コンテナ時刻表](https://www.jrfreight.co.jp/library/service/book/index.html) |
| 港湾 | 国土数値情報 `C02-14` | [港湾データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-C02.html) |
| 重要物流道路 | 国土数値情報 `N12-21` | [重要物流道路データ](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-N12-2021.html) |

未掲載4町の施設名・住所は各自治体および新潟県の公表一覧を正とし、座標はGSI公共施設検索、
国土数値情報P02/P05、自治体ハザードマップを優先する。それらに点がない施設だけ、
OpenStreetMapまたはYahoo Map/Zenrinの施設点を使い、座標根拠を補完表の各行に残す。

全191ファイルはダウンロード後と生成開始時にサイズとSHA-256を照合する。基準年を無理にそろえるための
推定や0埋めは行わず、人口は2020年、インフラは利用可能な固定版を使う混合スナップショットとする。

## 駅別属性の判定規則

- 人口は500mメッシュ重心が駅から1km以内にあるメッシュを合計する。秘匿・合算処理済みメッシュは
  `HTKSYORI` と `HTKSAKI` に従い、移し替え元を0として再利用しない。
- 次駅距離はJR東日本のN02路線グラフ上で求める。N02区間に接続できない4駅だけ、同じ公式路線名を
  持つ駅への地理距離へフォールバックし、駅IDを品質JSONに残す。
- 代替バスは、対象駅と路線上の隣接駅の双方から500m以内に、同一事業者・同一路線名の停留所が
  ある場合だけ1とする。根拠となる事業者、路線、隣接駅を監査CSVに残す。
- 避難所・病院・行政施設は駅から1km以内の点件数。行政施設は市区町村役場・支所だけを数える。
  国土地理院CSVに自治体データ自体がない阿賀町、津南町、奥多摩町、寒川町は、各自治体の公式一覧から
  駅1km判定に必要な39施設を補完する。補完対象15駅と根拠URLを別CSVで固定し、未掲載を0件と混同しない。
  住所検索が町字代表点しか返す場合は、施設点で置き換えるか、公式縮尺地図でも駅1km内と確認できた
  施設だけを採用する。代表点が1km境界の内外判定を代替することはない。
  自治体の全施設一覧と地図を確認した結果、日出谷駅と津南駅は0件、ほか13駅は1件以上となった。
  全国CSV内の同名・同一座標の重複は1件にまとめる。
- 病院CSVの範囲外座標34件は、ID・名称・住所を照合した固定補正表で置き換える。補正表にない範囲外座標、
  元データと一致しない補正、未使用の補正があれば生成を停止する。
- 並行道路はN13幅員区分3・4・5（5.5m以上）、駅から2km以内、駅―次駅方位との差が30度以内で、
  同一道路フィーチャが駅―次駅区間の50%以上を覆う場合だけ採用する。選択したメッシュ、幅員区分、
  角度、距離、被覆率を監査CSVに残す。
- 災害区域通過は選択した並行道路とA33/A48面の実交差で判定する。対象都県のA33/A48計516,748面を
  読み込み、A48は形状が公開されている都県だけ補助的に加える。
- 緊急輸送道路は `供用中` の区間だけを使い、都県境では隣県側も探索する。駅から500m以内なら1。
  経路独立性は確定計画どおり並行道路距離が
  500mを超える場合に1とする。
- 貨物駅名はJR貨物の現行一覧と正規化後の完全一致だけを採用する。`has_freight_service=1` は、
  現行の鉄道貨物拠点から3km以内で、時刻表に線名がある場合は駅の公式路線名とも一致する駅だけとする。
  1貨物駅の存在を同一路線名の全旅客駅へ伝播させない。第三セクター線・臨海鉄道線もJR東日本線へ
  付け替えない。
- 港湾はC02の港格区分を限定せず全区分を候補にする。貨物運行ありの駅は、駅近傍の現行貨物拠点と
  公式路線名が一致するため貨物駅接続ありとする。それ以外は貨物拠点または港湾が5km以内にあり、
  かつ同一のN12重要物流道路フィーチャが駅と拠点の双方から2km以内の場合だけ物流接続ありとする。物流関連駅で
  重要物流道路が2km以内ならトラック代替可能、物流関連でない駅は「代替対象となる貨物がない」ため
  可能側に置く。

## 生成結果と既知の制約

- `impact_indicators.csv`、監査CSV、単純平均、PCAはすべて1,658行で、駅マスタのID集合と一致する。
- 修正後の実データでは並行道路128駅、駅近傍の貨物運行51駅、貨物・港湾接続164駅となった。
  旧判定の並行道路1,658駅、貨物運行663駅という路線全体への過大な伝播は解消した。
- 並行道路は道路フィーチャ単位の幾何学的な被覆判定であり、道路ネットワーク上の経路探索ではない。
- 貨物運行は公式貨物拠点の駅近傍代理であり、列車ごとの運転区間・旅客駅通過を再現しない。
- 貨物・港湾接続は同一道路フィーチャへの近接で保守的に判定しており、道路ネットワークの連結成分や
  実走行距離までは判定しない。
- 現行規則では物流関連駅がすべて重要物流道路2km以内となり、`truck_substitution_possible` は
  1,658駅すべてで1になった。この項目は今回のスナップショットでは順位を変えない。
- 人口はメッシュ重心方式なので、駅1km円の境界にかかるメッシュを面積按分していない。
- 担当Aの `pred.csv` は未配置のため、単純平均とPCAによる右上象限集合の比較はまだ実行できない。

## 再現コマンド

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

各コマンドは既存出力を上書きしない。再生成時は既存成果物を明示的に退避してから実行する。
