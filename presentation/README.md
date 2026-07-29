# Web 発表スライド

7分・全12枚のブラウザ発表デッキ。プロジェクト専用のデザインと用語で構成している。

## デザイン

- テーマカラー: オレンジ（`#e85d04`）
- 余白を詰め、大きな見出し・中央配置を多用
- 写真は `presentation/assets/web/`（Wikimedia Commons、ビルド時に自動取得）

## 用語（表記統一）

| 使う表現 | 使わない表現 |
|----------|--------------|
| 乗車人員 | 乗降客数、利用者数 |
| 利用崩壊 | 崩壊（単独） |
| 崩壊確率 | prob、collapse_prob（画面表示） |
| 影響スコア | impact |
| 早期検知サブサンプル | 早期検知（単独、初出以外） |
| 需要統計の死角に置かれた駅 | 盲点駅 |
| 基準年度 | 基準年（混在させない） |

## ビルド

リポジトリのルートで実行する（`presentation/` の中ではない）。

```bash
cd /path/to/repo
python3 scripts/build_web_slides.py
```

## ローカル確認

```bash
cd presentation
python3 -m http.server 8080
```

http://localhost:8080/ を開く。操作は `Space` / `←` `→` / `F`（全画面）。

## 編集のしかた

- 文言・レイアウト: [`scripts/build_web_slides.py`](../scripts/build_web_slides.py) 内の `scene_XX()` を編集して再ビルド
- 見た目: [`css/theme.css`](css/theme.css)
- 散布図: [`js/scatter-slide.js`](js/scatter-slide.js)

## Render デプロイ

- Publish directory: `presentation`
- Build command: `python3 scripts/build_web_slides.py`
