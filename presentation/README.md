# Web 発表スライド

7分・全13枚のブラウザ発表デッキ。プロジェクト専用のデザインと用語で構成している。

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

公開先は **Render の静的サイト**（`runtime: static`）。設定はリポジトリ直下の [`render.yaml`](../render.yaml) に定義している。

```yaml
services:
  - type: web
    name: station-collapse-slides
    runtime: static
    staticPublishPath: presentation
    buildCommand: python3 scripts/build_web_slides.py
```

| 項目 | 値 |
|------|-----|
| サービス名 | `station-collapse-slides` |
| 公開ディレクトリ | `presentation` |
| ビルドコマンド | `python3 scripts/build_web_slides.py` |
| エントリ | `presentation/index.html`（ルート URL で表示） |

### 初回セットアップ（Blueprint）

1. [Render Dashboard](https://dashboard.render.com/) にログインする
2. **New** → **Blueprint** を選ぶ
3. GitHub リポジトリ `DanGaRa215/-` を接続する（未連携なら GitHub 連携を先に行う）
4. `render.yaml` の内容を確認し **Apply** する
5. デプロイ完了後、表示された URL（例: `https://station-collapse-slides.onrender.com`）でスライドを開く

### 更新の反映

`main` ブランチへマージすると、Render が自動で再ビルド・再デプロイする。

```bash
# 例: ブランチで作業したあと
git push origin stage/slides-web
gh pr create --base main ...
gh pr merge ...
# → main 更新後、Render の Events でビルド状況を確認
```

手動で再デプロイする場合は、Render ダッシュボードの該当サービス → **Manual Deploy** → **Deploy latest commit**。

### ビルド時に行われること

`build_web_slides.py` はリポジトリ**ルート**で実行される想定。

1. `export_scatter_data.py` で `presentation/data/scatter.json` を生成
2. 図表・Web画像（Wikimedia）を取得・配置
3. `presentation/scenes/*.html` を再生成

ビルドには **インターネット接続**（画像取得）が必要。`data/processed/pred.csv` と `impact.csv`、および `artifacts/reports/` のモデル成果物がリポジトリに含まれていること。

### 手動で Static Site を作る場合（Blueprint を使わない）

1. **New** → **Static Site**
2. 同じ GitHub リポジトリを選択、ブランチは `main`
3. 設定を次のとおりにする
   - **Build Command**: `python3 scripts/build_web_slides.py`
   - **Publish Directory**: `presentation`
4. **Create Static Site**

### うまくいかないとき

- **Build failed**: Render の **Logs** で `build_web_slides.py` のエラーを確認。ローカルで同じコマンドが通るか試す
- **404**: Publish Directory が `presentation` になっているか確認（`presentation/index.html` が存在すること）
- **散布図が動かない**: ビルドログで `scatter.json` 生成の成否を確認。CDN（D3）がブロックされる環境では静止画にフォールバックする
