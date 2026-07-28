# 地方鉄道の利用崩壊予測

JR東日本管内の駅について、乗車人員シェアの5年後30%減を予測し、社会的影響と
組み合わせて「需要統計の死角に置かれた駅」を特定する分析リポジトリ。

共同作業の駅マスタ、空間結合、固定した出力契約は
[`docs/shared-foundation.md`](docs/shared-foundation.md) を参照。

## 検証

外部パッケージを追加せず、Python 標準ライブラリで実行できる。

```bash
PYTHONPATH=src python -m unittest discover -s tests -v
```
