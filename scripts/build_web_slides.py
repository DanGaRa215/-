#!/usr/bin/env python3
"""Build the web presentation scenes from pipeline artifacts."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PRESENTATION = ROOT / "presentation"
SCENES = PRESENTATION / "scenes"
ASSETS = PRESENTATION / "assets"
FIGURES = ROOT / "artifacts" / "figures"

PROJECT_MARK = "JR東日本管内・駅×基準年度"
FOOTER_NOTE = "乗車人員シェアに基づく利用崩壊予測"
SLIDE_COUNT = 13

SLOT_LABELS = {
    "model0_trend_rule": "モデル0（過去3年トレンド規則）",
    "model1_best_linear": "モデル1（Elastic Net ロジスティック）",
    "model2_best_tree": "モデル2（XGBoost）",
    "model3_best_other": "モデル3（MLP）",
}

MODEL_LABELS = {
    "trend_rule": "過去3年トレンド規則",
    "logreg_elasticnet": "Elastic Net ロジスティック回帰",
    "logreg_l1": "L1 ロジスティック回帰",
    "logreg_l2": "L2 ロジスティック回帰",
    "xgboost": "勾配ブースティング木",
    "extra_trees": "Extra Trees",
    "random_forest": "ランダムフォレスト",
    "lightgbm": "LightGBM",
    "hist_gradient_boosting": "ヒストグラム勾配ブースティング",
    "mlp": "多層パーセプトロン",
    "rbf_svm": "RBF サポートベクター機",
}

FEATURE_LABELS = {
    "distance_to_tokyo_km": "東京までの距離",
    "commute_out_ratio": "他市区町村通勤率",
    "pop_elderly_ratio": "高齢化率",
    "distance_to_centre_km": "県庁所在地までの距離",
    "pop_working_ratio": "生産年齢人口比率",
    "share_t": "シェア（基準年度）",
    "riders_mean3": "過去3年平均乗車人員",
    "riders_t": "乗車人員（基準年度）",
    "riders_cv3": "乗車人員の変動係数",
    "pop_total": "市区町村人口",
    "next_station_m": "次駅までの距離",
    "line_count": "接続路線数",
    "pop_change_rate": "人口変化率",
    "pop_change_rate_missing": "人口変化率（欠損フラグ）",
    "day_night_ratio": "昼夜間人口比率",
    "hospitals": "病院数",
}

WEB_IMAGES = {
    "kanita_station.jpg": (
        "Electric_Train_%26_Diesel_Train_in_Kanita.jpg",
        "1200",
        "津軽線・蟹田駅付近（Wikimedia Commons / CC BY 2.0）",
    ),
    "tsugaru_linemap.svg": (
        "Tsugaru_Line_linemap.svg",
        "",
        "津軽線路線図（Wikimedia Commons / CC BY-SA）",
    ),
    "tsugaru_express.jpg": (
        "JR_East_E751_Tsugaru_side.jpg",
        "1000",
        "特急つがる（Wikimedia Commons / CC BY 2.0）",
    ),
}

PIPELINE_SVG = """
<svg class="pipeline pipeline-hero-svg" viewBox="0 0 1480 460" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="研究の流れ">
  <defs>
    <marker id="arrow" markerWidth="12" markerHeight="12" refX="10" refY="4" orient="auto">
      <path d="M0,0 L10,4 L0,8 Z" fill="#e85d04"/>
    </marker>
    <marker id="arrow-brown" markerWidth="12" markerHeight="12" refX="10" refY="4" orient="auto">
      <path d="M0,0 L10,4 L0,8 Z" fill="#8a3b00"/>
    </marker>
  </defs>
  <rect x="30" y="45" width="290" height="100" rx="16" fill="#fff" stroke="#e85d04" stroke-width="3"/>
  <text x="175" y="88" text-anchor="middle" font-size="28" font-weight="700" fill="#1c1a18">乗車人員・人口</text>
  <text x="175" y="120" text-anchor="middle" font-size="20" fill="#5a524c">需要のデータ</text>
  <line x1="320" y1="95" x2="395" y2="95" stroke="#e85d04" stroke-width="4" marker-end="url(#arrow)"/>
  <rect x="395" y="45" width="250" height="100" rx="16" fill="#fff8f4" stroke="#e85d04" stroke-width="3"/>
  <text x="520" y="88" text-anchor="middle" font-size="28" font-weight="700" fill="#1c1a18">機械学習</text>
  <text x="520" y="120" text-anchor="middle" font-size="20" fill="#5a524c">崩壊リスクを予測</text>
  <line x1="645" y1="95" x2="720" y2="95" stroke="#e85d04" stroke-width="4" marker-end="url(#arrow)"/>
  <rect x="720" y="45" width="220" height="100" rx="16" fill="#fff" stroke="#e85d04" stroke-width="3"/>
  <text x="830" y="100" text-anchor="middle" font-size="26" font-weight="700" fill="#9a3800">崩壊確率</text>

  <rect x="30" y="225" width="290" height="100" rx="16" fill="#fff" stroke="#8a3b00" stroke-width="3"/>
  <text x="175" y="268" text-anchor="middle" font-size="28" font-weight="700" fill="#1c1a18">国土数値情報</text>
  <text x="175" y="300" text-anchor="middle" font-size="20" fill="#5a524c">防災・生活・物流</text>
  <line x1="320" y1="275" x2="395" y2="275" stroke="#8a3b00" stroke-width="4" marker-end="url(#arrow-brown)"/>
  <rect x="395" y="225" width="250" height="100" rx="16" fill="#fff8f4" stroke="#8a3b00" stroke-width="3"/>
  <text x="520" y="268" text-anchor="middle" font-size="28" font-weight="700" fill="#1c1a18">GIS集計</text>
  <text x="520" y="300" text-anchor="middle" font-size="20" fill="#5a524c">社会的影響を測る</text>
  <line x1="645" y1="275" x2="720" y2="275" stroke="#8a3b00" stroke-width="4" marker-end="url(#arrow-brown)"/>
  <rect x="720" y="225" width="220" height="100" rx="16" fill="#fff" stroke="#8a3b00" stroke-width="3"/>
  <text x="830" y="280" text-anchor="middle" font-size="26" font-weight="700" fill="#8a3b00">影響スコア</text>

  <line x1="940" y1="95" x2="1045" y2="175" stroke="#e85d04" stroke-width="4" marker-end="url(#arrow)"/>
  <line x1="940" y1="275" x2="1045" y2="225" stroke="#8a3b00" stroke-width="4" marker-end="url(#arrow-brown)"/>
  <rect x="1045" y="125" width="300" height="130" rx="18" fill="#fff" stroke="#c44d00" stroke-width="4"/>
  <text x="1195" y="175" text-anchor="middle" font-size="32" font-weight="700" fill="#9a3800">2軸散布図</text>
  <text x="1195" y="215" text-anchor="middle" font-size="20" fill="#5a524c">崩壊確率 × 影響スコア</text>

  <line x1="1195" y1="255" x2="1195" y2="365" stroke="#c44d00" stroke-width="4" marker-end="url(#arrow)"/>
  <rect x="30" y="365" width="1420" height="68" rx="14" fill="#fff" stroke="#e85d04" stroke-width="3"/>
  <text x="740" y="408" text-anchor="middle" font-size="26" font-weight="700" fill="#1c1a18">需要統計の死角に置かれた駅を特定する</text>
</svg>
"""


def _read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _slot_label(slot: str) -> str:
    return SLOT_LABELS[slot]


def _slide_header(section: str, title: str, subtitle: str = "", section_class: str = "") -> str:
    css_class = f"slide-section {section_class}".strip()
    subtitle_html = (
        f'<p class="slide-subtitle in" style="--d:.15s">{escape(subtitle)}</p>'
        if subtitle
        else ""
    )
    return f"""
<header class="slide-header">
  <div class="{css_class} in">{escape(section)}</div>
  <h1 class="slide-title in" style="--d:.08s">{escape(title)}</h1>
  {subtitle_html}
</header>"""


def _slide_footer(slide_no: int) -> str:
    return (
        f'<footer class="slide-footer"><span class="mark">{FOOTER_NOTE}</span>'
        f"<span>{slide_no} / {SLIDE_COUNT}</span></footer>"
    )


def _oral(*lines: str) -> str:
    return "\n".join(f"<!-- 口頭: {escape(line)} -->" for line in lines)


def _fmt(value: float, digits: int = 4) -> str:
    return f"{value:.{digits}f}"


def _scatter_meta() -> dict:
    path = PRESENTATION / "data" / "scatter.json"
    if not path.exists():
        return {"blind_spot_count": 43, "station_count": 1658, "rank_cutoff": 414}
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("meta", {})


MAIN_SLOTS = (
    "model0_trend_rule",
    "model1_best_linear",
    "model2_best_tree",
    "model3_best_other",
)

SLOT_SHORT = {
    "model0_trend_rule": "M0",
    "model1_best_linear": "M1",
    "model2_best_tree": "M2",
    "model3_best_other": "M3",
}

SLOT_FAMILY = {
    "model0_trend_rule": "単純ルール",
    "model1_best_linear": "線形",
    "model2_best_tree": "木構造",
    "model3_best_other": "その他",
}


def _comparison_index(rows: list[dict[str, str]]) -> dict[str, dict[str, str]]:
    return {row["model"]: row for row in rows}


def validate_main_table_scores(report: dict, comparison_rows: list[dict[str, str]]) -> list[str]:
    """主表4枠のスコアが model_comparison.csv（11候補）と一致するか確認する。"""
    warnings: list[str] = []
    index = _comparison_index(comparison_rows)
    for slot in MAIN_SLOTS:
        entry = report["main_table"][slot]
        name = entry["name"]
        csv_row = index.get(name)
        if csv_row is None:
            warnings.append(f"{slot}: {name} が model_comparison.csv にない")
            continue
        for attr in ("pr_auc", "early_pr_auc"):
            csv_val = float(csv_row[attr])
            report_val = float(entry[attr])
            if abs(csv_val - report_val) > 1e-6:
                warnings.append(
                    f"{slot}/{name}: {attr} が不一致 "
                    f"(csv={csv_val:.6f}, report={report_val:.6f})"
                )
    return warnings


def _slot_model_name(report: dict, slot: str) -> str:
    return report["main_table"][slot]["name"]


def _model_label(technical_name: str) -> str:
    return MODEL_LABELS.get(technical_name, technical_name)


def _slot_model_label(report: dict, slot: str) -> str:
    return _model_label(_slot_model_name(report, slot))


def _slot_chart_label(report: dict, slot: str) -> str:
    return f"{SLOT_SHORT[slot]}  {_slot_model_name(report, slot)}"


def _img(path: str, alt: str, credit: str = "", wrap_class: str = "") -> str:
    credit_html = f'<div class="credit">{escape(credit)}</div>' if credit else ""
    css_class = f"figure-wrap {wrap_class}".strip()
    return (
        f'<div class="{css_class}">'
        f'<img class="figure" src="../assets/web/{escape(path)}" alt="{escape(alt)}">'
        f"{credit_html}</div>"
    )


def fetch_web_assets() -> None:
    import urllib.request

    web_dir = ASSETS / "web"
    web_dir.mkdir(parents=True, exist_ok=True)
    for filename, (commons_name, width, _credit) in WEB_IMAGES.items():
        target = web_dir / filename
        if target.exists() and target.stat().st_size > 0:
            continue
        if width:
            url = (
                "https://commons.wikimedia.org/wiki/Special:FilePath/"
                f"{commons_name}?width={width}"
            )
        else:
            url = f"https://commons.wikimedia.org/wiki/Special:FilePath/{commons_name}"
        request = urllib.request.Request(url, headers={"User-Agent": "station-collapse-slides/1.0"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                target.write_bytes(response.read())
            print(f"downloaded: {filename}", flush=True)
        except Exception as error:
            print(f"warning: could not download {filename}: {error}", flush=True)


def wrap_scene(
    title: str,
    body: str,
    *,
    steps: int = 0,
    slide_no: int | None = None,
    extra_css: tuple[str, ...] = (),
    extra_scripts: tuple[str, ...] = (),
    body_attrs: str = "",
) -> str:
    css_links = "\n".join(
        f'<link rel="stylesheet" href="../css/{name}">' for name in ("theme.css", *extra_css)
    )
    scripts = "\n".join(
        f'<script src="../js/{name}"></script>' for name in extra_scripts
    )
    footer = _slide_footer(slide_no) if slide_no is not None else ""
    step_attr = f' data-steps="{steps}"' if steps else ""
    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<title>{escape(title)}</title>
{css_links}
</head>
<body{step_attr}{body_attrs}>
<div class="stage" id="stage">
{body}
{footer}
</div>
<script src="../js/step-reveal.js"></script>
{scripts}
</body>
</html>
"""


def scene_01() -> str:
    body = f"""
<div class="title-screen">
  <div class="copy">
    <div class="eyebrow rise" style="--d:.2s">{PROJECT_MARK}</div>
    <h1 class="main in" style="--d:.45s">地方鉄道の利用崩壊予測と<br>運営インフラの再設計</h1>
    <p class="sub fade" style="--d:.9s">崩壊リスクと社会的影響の2軸で、<br>需要統計の死角に置かれた駅を探す</p>
  </div>
</div>
"""
    return wrap_scene("表紙", body, slide_no=1)


def scene_02() -> str:
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-impact in">影響・提案</div>
  <h1 class="slide-title in" style="--d:.08s">問題提起</h1>
</header>
<div class="slide-body two-col media-left problem-slide">
  {_img("kanita_station.jpg", "津軽線の列車", WEB_IMAGES["kanita_station.jpg"][2], "problem-figure in")}
  <div class="copy-col">
    <p class="in" style="--d:.15s;font-size:31px;font-weight:700;line-height:1.42">
      津軽線のような地方路線は、<span class="highlight">「1kmあたり何人乗っているか」</span>だけを見ると、存続が問われやすい。
    </p>
    <div class="card in" style="--d:.2s;padding:14px 18px">
      <p style="font-size:21px;line-height:1.48;color:var(--ink-soft)">
        これを鉄道の用語では <strong style="color:var(--accent-deep)">輸送密度</strong> と呼ぶ。
        乗客が少なく路線が長いほど数字は小さくなり、「経営効率が悪いのでは」と議論されやすい。
      </p>
    </div>
    <ul class="bullets fade" data-stepgroup="1" style="animation-play-state:paused;font-size:27px;gap:12px">
      <li>現場では <strong>乗車人員</strong>（1日何人乗るか）で判断することも多い</li>
      <li>しかしそれも <span class="highlight">「需要」だけ</span> の話 — 防災・生活・物流は見えない</li>
    </ul>
    <p class="fade" data-stepgroup="2" style="animation-play-state:paused;font-size:29px;font-weight:700;line-height:1.38">
      研究の問い：需要の統計では拾えない、社会的に重要な駅はどこか。
    </p>
  </div>
</div>
"""
    return wrap_scene("問題提起", body, steps=2, slide_no=2)


def scene_03() -> str:
    body = f"""
{_oral(
    "乗車人員＝その駅で1日に何人電車に乗るか。",
    "2,000人/日・1,000人/日は法律の基準ではなく、現場でよく出るざっくりした目安。",
    "国交省資料：1日100人以下の駅の96%が無人駅。",
)}
<header class="slide-header compact">
  <div class="slide-section section-impact in">影響・提案</div>
  <h1 class="slide-title in" style="--d:.08s">いまの判断基準</h1>
</header>
<div class="slide-body lean-slide centered tight-top">
  <p class="lead in" style="--d:.12s">見ているのは <span class="highlight">乗車人員</span></p>
  <p class="lead-sub in" style="--d:.16s">＝ その駅で、1日に何人が乗るか</p>
  <div class="criteria-thresholds in" style="--d:.22s;max-width:1100px;width:100%">
    <div class="threshold-card">
      <div class="threshold-num">2,000<span>人/日</span></div>
      <p>維持しやすい、という目安</p>
    </div>
    <div class="threshold-card">
      <div class="threshold-num">1,000<span>人/日</span></div>
      <p>見直しが出やすい、という目安</p>
    </div>
  </div>
  <p class="lean-note fade" data-stepgroup="1" style="animation-play-state:paused">
    ※現場の目安（法律の基準ではない）
  </p>
</div>
"""
    return wrap_scene("判断基準", body, steps=1, slide_no=3)


def scene_04() -> str:
    body = f"""
{_oral(
    "需要だけ見ると「いま乗客が少ない駅」しか分からない。",
    "崩壊リスク＝5年後に、その駅の利用者（乗車人員）がさらに減るかを機械学習で予測。",
    "社会的影響＝利用者が少なくても、防災・生活・物流の面で地域にとって重要かをGISで測る。",
    "両方とも高い駅が、需要統計では見落とす重要駅。",
)}
<header class="slide-header compact">
  <div class="slide-section section-joint in">全体</div>
  <h1 class="slide-title in" style="--d:.08s">2軸で駅を評価する</h1>
</header>
<div class="slide-body lean-slide centered tight-top">
  <div class="axis-cards in" style="--d:.12s">
    <div class="axis-card axis-pred">
      <div class="axis-label">① 崩壊リスク</div>
      <p class="axis-q">5年後、<br>乗車人員はさらに減る？</p>
      <p class="axis-sub">その駅の利用者が減り続けるリスク</p>
      <p class="axis-how">機械学習で予測</p>
    </div>
    <div class="axis-card axis-impact">
      <div class="axis-label">② 社会的影響</div>
      <p class="axis-q">利用者が少なくても<br>地域に必要？</p>
      <p class="axis-sub">防災・生活・物流での役割</p>
      <p class="axis-how">GISで集計</p>
    </div>
  </div>
  <p class="lead fade" data-stepgroup="1" style="--d:.1s;animation-play-state:paused;margin-top:20px;font-size:34px;line-height:1.4">
    利用者は減る見込みなのに、地域では重要<br>
    → <span class="highlight">需要統計では見落とす駅</span>
  </p>
</div>
"""
    return wrap_scene("2軸評価", body, steps=1, slide_no=4)


def scene_05() -> str:
    body = f"""
{_oral(
    "上段：乗車人員などから崩壊リスクを機械学習で予測。",
    "下段：国土数値情報から社会的影響をGISで集計。",
    "2つを散布図に載せ、需要統計では見落とす駅を探す。",
)}
<header class="slide-header compact">
  <div class="slide-section section-joint in">全体</div>
  <h1 class="slide-title in" style="--d:.08s">研究の流れ</h1>
</header>
<div class="slide-body pipeline-hero in" style="--d:.12s">
  {PIPELINE_SVG}
</div>
"""
    return wrap_scene("研究目的", body, slide_no=5)


def scene_06() -> str:
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-joint in">全体</div>
  <h1 class="slide-title in" style="--d:.08s">データと出典</h1>
  <p class="slide-subtitle in" style="--d:.12s">予測用と影響スコア用でデータ源が異なる</p>
</header>
<div class="slide-body data-dual tight-top">
  <div class="panel panel-pred in" style="--d:.12s">
    <div class="panel-head">予測用｜機械学習の入力</div>
    <table class="data compact">
      <thead><tr><th>データ</th><th>用途</th><th>出典</th></tr></thead>
      <tbody>
        <tr><td>乗車人員</td><td>教師ラベル・利用特徴量</td><td>JR東日本</td></tr>
        <tr><td>駅マスタ</td><td>空間結合の起点</td><td>国土数値情報 N02</td></tr>
        <tr><td>国勢調査・通勤</td><td>人口・年齢構成・通勤流動</td><td>e-Stat</td></tr>
        <tr><td>学校・医療・事業所</td><td>地域の施設特徴量</td><td>e-Stat 社会・人口統計体系</td></tr>
      </tbody>
    </table>
  </div>
  <div class="panel panel-impact fade" data-stepgroup="1" style="animation-play-state:paused">
    <div class="panel-head">影響スコア用｜GIS空間結合</div>
    <table class="data compact">
      <thead><tr><th>データ</th><th>用途</th><th>出典</th></tr></thead>
      <tbody>
        <tr><td>避難所・病院・行政施設</td><td>防災・生活アクセス</td><td>国土地理院／厚労省／国土数値情報</td></tr>
        <tr><td>道路・危険区域・港湾</td><td>防災・物流</td><td>国土数値情報</td></tr>
        <tr><td>貨物駅・時刻表</td><td>物流接続</td><td>国土数値情報／JR貨物</td></tr>
      </tbody>
    </table>
  </div>
</div>
"""
    return wrap_scene("データ一覧", body, steps=1, slide_no=6)


def scene_07(label_count: int, positive_rate: float) -> str:
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-prediction in">予測</div>
  <h1 class="slide-title in" style="--d:.08s">利用崩壊の定義</h1>
  <p class="slide-subtitle in" style="--d:.12s">乗車人員だけで「5年後に利用が大きく落ちるか」を決める</p>
</header>
<div class="slide-body collapse-slide">
  <div class="collapse-explain in" style="--d:.1s">
    <p class="formula-plain">
      各駅の <strong>利用状況</strong> ＝ その駅の乗車人員が、<br>
      JR東日本管内全体のうち <strong>どれくらいの割合</strong> を占めるか
    </p>
    <p class="formula-example">
      例：いまの割合を 100 とすると、5年後が 70 なら <strong>30%減</strong><br>
      （単に人数が減っただけでなく、他駅と比べて相対的に落ちたかを見る）
    </p>
  </div>
  <ul class="bullets collapse-bullets fade" data-stepgroup="1" style="animation-play-state:paused">
    <li>基準年度 <strong>2000〜2014</strong>（各年の乗車人員を使用）</li>
    <li>6年間に欠測があれば除外（<span class="highlight">0埋めしない</span>）</li>
    <li>教師ラベル <strong>{label_count:,} 件</strong>＝駅×基準年度（崩壊 {positive_rate:.1%}）</li>
    <li>基準年度で 学習／調整／評価 に分割（ランダム分割はしない）</li>
  </ul>
  <div class="collapse-define fade" data-stepgroup="1" style="animation-play-state:paused">
    <span class="define-label">利用崩壊とは</span>
    <p>5年後の利用状況が、いまの <strong>70%未満</strong> に下がること</p>
  </div>
</div>
"""
    return wrap_scene("利用崩壊の定義", body, steps=1, slide_no=7)


def scene_08(report: dict, label_count: int) -> str:
    main = report["main_table"]
    m2_name = _slot_model_label(report, "model2_best_tree")
    m1_name = _slot_model_label(report, "model1_best_linear")
    m1_early = float(main["model1_best_linear"]["early_pr_auc"])
    early_samples = int(main["model1_best_linear"]["early_samples"])
    eval_samples = int(report["split_sizes"]["eval"]["samples"])
    spread = [float(main[slot]["pr_auc"]) for slot in main if main[slot]]
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-prediction in">予測</div>
  <h1 class="slide-title in" style="--d:.08s">モデル比較と採用</h1>
  <p class="slide-subtitle in" style="--d:.12s">4手法の比較と、予測出力に M1（{escape(m1_name)}）を採用した理由</p>
</header>
<div class="slide-body two-col model-compare-slide">
  <div class="copy-col">
    <p class="model-copy-text">
      11種類を探索し、<strong>4枠で手法を比較</strong>した。
    </p>
    <p class="model-copy-text">
      採用の決め手は精度ではなく<span class="highlight">解釈可能性</span>。
      本研究の問いは「人口や立地に、利用者数だけでは分からない情報があるか」であり、
      <strong>どの要因が、どちら向きに効くか</strong>を示す必要がある。
    </p>
    <p class="model-copy-text">
      M1（{escape(m1_name)}）は係数に符号があり「人口が減る町ほど崩壊しやすい」と言える。
      M2（{escape(m2_name)}）など木構造モデルは重要度の大きさのみで向きが出ない。
      よって<strong>M1 を採用</strong>し、以降の分析（係数・2軸散布図）はすべて M1 の予測値を使う。
    </p>
    <div class="model-adopt-box in" style="--d:.16s">
      <span class="define-label">採用モデル</span>
      <p>M1 {escape(m1_name)} → 駅ごとの崩壊確率を出力（2軸散布図の横軸）</p>
    </div>
    <p class="model-copy-text fade" data-stepgroup="1" style="animation-play-state:paused">
      <strong>評価期間（2012〜2014年・{eval_samples:,} 件）</strong>では、
      4手法は {_fmt(min(spread))}〜{_fmt(max(spread))} の範囲で大きな差はない。
      早期検知（乗車人員がほとんど変わらない {early_samples:,} 件）でも M1 は {_fmt(m1_early)} で、
      単純ルール（{_fmt(float(main["model0_trend_rule"]["early_pr_auc"]))}）を大きく上回る。
    </p>
  </div>
  <div class="model-chart-side">
    <img class="figure" src="../assets/model_comparison_main.png" alt="代表4手法のPR-AUC比較">
    <p class="model-eval-note in" style="--d:.2s">
      ※右の図は<strong>採用後</strong>の評価期間（2012〜2014年）の成績。
      選定は調整期間（2010〜2011年）の解釈可能性で一度だけ行い、評価期間は使っていない。
    </p>
    <p class="model-metric-note in" style="--d:.24s">
      <strong>PR-AUC</strong>（Precision-Recall 曲線下面積）…
      崩壊は全体の約4%と少ないため、見逃しにくく当てられるかを比較する指標。高いほど良い。
    </p>
  </div>
</div>
"""
    return wrap_scene("モデル比較", body, steps=1, slide_no=8)


def scene_10(importance: list[dict[str, str]], report: dict) -> str:
    m1_name = _slot_model_label(report, "model1_best_linear")
    top_labels = [
        FEATURE_LABELS.get(row["feature"], row["feature"]) for row in importance[:3]
    ]
    top_text = "、".join(top_labels)
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-prediction in">予測</div>
  <h1 class="slide-title in" style="--d:.08s">結果① 係数の解釈</h1>
  <p class="slide-subtitle in" style="--d:.12s">採用モデル（{escape(m1_name)}）で効いている特徴</p>
</header>
<div class="slide-body two-col importance-slide">
  <div class="copy-col">
    <p class="importance-copy in" style="--d:.1s">
      線形モデルでは、係数の大きさで各特徴が崩壊予測にどれだけ効くかを比較できる。
    </p>
    <p class="importance-copy in" style="--d:.14s">
      上位は <strong>{escape(top_text)}</strong> など。
      乗車人員の水準・変動に加え、駅の立地や周辺人口も崩壊予測に効いている。
    </p>
    <ul class="bullets importance-bullets in" style="--d:.18s">
      <li>乗車人員系 … 過去の水準・変動</li>
      <li>立地系 … 東京・県庁所在地までの距離</li>
      <li>人口・通勤 … 周辺の人口構成と流出</li>
    </ul>
  </div>
  <div class="importance-chart-side in" style="--d:.12s">
    <img class="figure" src="../assets/feature_importance.png" alt="係数の大きさ（正規化）の棒グラフ">
  </div>
</div>
"""
    return wrap_scene("係数の解釈", body, slide_no=9)


def scene_11() -> str:
    meta = _scatter_meta()
    blind_count = int(meta.get("blind_spot_count", 43))
    station_count = int(meta.get("station_count", 1658))
    # The side panel lists only the first few; saying "上位10件" alone reads as the
    # size of the quadrant and contradicts the count on the next slide.
    panel_size = 10
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-joint in">予測 × 影響</div>
  <h1 class="slide-title in" style="--d:.08s">結果② 2軸散布図</h1>
  <p class="slide-subtitle in" style="--d:.12s">JR東日本管内 {station_count:,}駅（2014年時点の分析対象駅）</p>
</header>
<div class="slide-body scatter-layout tight-top">
  <div class="scatter-explainer in" id="scatter-explainer" style="--d:.1s">
    横軸＝崩壊確率、縦軸＝影響スコア。Spaceで段階的に説明を表示する。
  </div>
  <div class="scatter-chart-wrap" id="scatter-chart" style="height:620px">
    <div class="scatter-tooltip" id="scatter-tooltip"></div>
  </div>
  <div class="scatter-side hidden">
    <h3>需要統計の死角に置かれた駅　{blind_count}駅</h3>
    <p class="note">崩壊確率と影響スコアが、ともに順位で上位25%<br>（該当{blind_count}駅のうち影響スコア上位{panel_size}件を表示）</p>
    <ul class="scatter-list" id="scatter-list"></ul>
  </div>
  <img class="scatter-fallback" id="scatter-fallback"
       src="../assets/scatter_quadrants.png" alt="2軸散布図（静止画）">
</div>
"""
    return wrap_scene(
        "2軸散布図",
        body,
        steps=4,
        slide_no=10,
        extra_css=("scatter.css",),
        extra_scripts=(),
        body_attrs=' data-scatter="true"',
    ).replace(
        '<script src="../js/step-reveal.js"></script>',
        '<script src="https://cdn.jsdelivr.net/npm/d3@7"></script>\n'
        '<script src="../js/scatter-slide.js"></script>',
    )


def scene_12() -> str:
    blind_count = int(_scatter_meta().get("blind_spot_count", 43))
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-joint in">考察</div>
  <h1 class="slide-title in" style="--d:.08s">結果から何が言えるか</h1>
</header>
<div class="slide-body centered findings-slide tight-top">
  <ul class="bullets big in" style="--d:.1s;max-width:1500px;text-align:left">
    <li>散布図で <strong>{blind_count}駅</strong> が「需要統計の死角」に該当</li>
    <li>乗車人員だけでは、優先して守るべき駅が見えない</li>
    <li>崩壊リスクと社会的影響の<strong>両方</strong>が高い駅が存在する</li>
  </ul>
  <p class="lead fade" data-stepgroup="1" style="animation-play-state:paused;margin-top:28px;font-size:36px;line-height:1.4">
    → そこで、IOWN APNを活用した<span class="highlight">遠隔集約型鉄道</span>を提案する
  </p>
</div>
"""
    return wrap_scene("考察", body, steps=1, slide_no=11)


def scene_13() -> str:
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-impact in">影響・提案</div>
  <h1 class="slide-title in" style="--d:.08s">遠隔集約型鉄道</h1>
  <p class="slide-subtitle in" style="--d:.12s">IOWN構想の中核技術 APN を活用した運営インフラの再設計</p>
</header>
<div class="slide-body centered proposal-narrative-slide tight-top">
  <p class="lead in" style="--d:.1s;max-width:1500px;text-align:left">
    そこで私たちは、IOWN構想の中核技術である <span class="highlight">APN</span> を活用した
    「<strong>遠隔集約型鉄道</strong>」を提案します。
  </p>
  <p class="fade proposal-para" data-stepgroup="1" style="animation-play-state:paused;max-width:1500px;text-align:left">
    2025年には、青森県内の2病院を約30kmにわたってAPNで接続し、
    手術支援ロボットを遠隔操作する実証が行われました。
  </p>
  <div class="proposal-stat fade" data-stepgroup="2" style="animation-play-state:paused">
    片道の伝送遅延は <strong>0.28ミリ秒</strong> に抑えられ、
    離れた拠点間でも安定した遠隔操作が可能であることが確認されています。
  </div>
</div>
"""
    return wrap_scene("遠隔集約型鉄道", body, steps=2, slide_no=12)


def scene_14() -> str:
    body = f"""
<header class="slide-header compact">
  <div class="slide-section section-impact in">影響・提案</div>
  <h1 class="slide-title in" style="--d:.08s">鉄道への応用</h1>
  <p class="slide-subtitle in" style="--d:.12s">地方路線と都市部運行支援センターをAPNで接続する</p>
</header>
<div class="slide-body centered proposal-narrative-slide tight-top">
  <p class="proposal-para in" style="--d:.1s;max-width:1500px;text-align:left">
    この仕組みを鉄道に応用し、地方路線の駅や沿線設備と都市部の運行支援センターをAPNで接続します。
    車両や踏切、線路に設置したカメラやセンサーの情報を集約し、
    専門人材が複数路線の異常検知、運行判断、乗務員への指示、自動運転システムの監督を支援します。
  </p>
  <p class="proposal-para fade" data-stepgroup="1" style="animation-play-state:paused;max-width:1500px;text-align:left">
    JR九州の <strong>Smart Support Station</strong> では、既に遠隔拠点から複数駅の案内や監視を行っています。
  </p>
  <p class="proposal-para fade" data-stepgroup="2" style="animation-play-state:paused;max-width:1500px;text-align:left">
    本提案は、この仕組みを <span class="highlight">設備監視、防災、保守、運行管理</span> へ段階的に拡張する。
  </p>
</div>
"""
    return wrap_scene("鉄道への応用", body, steps=2, slide_no=13)


def generate_main_model_chart(report: dict, output: Path) -> bool:
    """4手法（主表）だけの棒グラフ。スライド左の表と対応させる。"""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError:
        return False

    for name in ("Hiragino Sans", "Yu Gothic", "Meiryo", "IPAexGothic"):
        if name in {font.name for font in matplotlib.font_manager.fontManager.ttflist}:
            matplotlib.rcParams["font.family"] = name
            break

    # The adopted model is marked, but not coloured as a "winner": adoption was
    # decided on interpretability before these scores were measured, and a
    # highlight on the tallest bar would tell the audience the opposite.
    adopted_slot = "model1_best_linear"
    main = report["main_table"]
    slots = (
        "model0_trend_rule",
        "model1_best_linear",
        "model2_best_tree",
        "model3_best_other",
    )
    # "採用" rides on the axis label rather than beside the bar, so it cannot be
    # mistaken for a callout on the tallest value.
    labels = [
        _slot_chart_label(report, slot) + ("\n（採用）" if slot == adopted_slot else "")
        for slot in slots
    ]
    values = [float(main[slot]["pr_auc"]) for slot in slots]
    colors = ["#4a6a8a" if slot == adopted_slot else "#9aa8b8" for slot in slots]

    figure, axis = plt.subplots(figsize=(7.2, 4.4))
    bars = axis.barh(labels, values, color=colors, height=0.62)
    axis.set_xlabel("PR-AUC（採用後に測定した評価期間 2012〜2014）", fontsize=11)
    axis.set_xlim(0, max(values) * 1.18)
    axis.invert_yaxis()
    for bar, value in zip(bars, values):
        axis.text(
            value + 0.004,
            bar.get_y() + bar.get_height() / 2,
            f"{value:.4f}",
            va="center",
            fontsize=11,
        )
    axis.spines[["top", "right"]].set_visible(False)
    figure.tight_layout()
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=200)
    plt.close(figure)
    return True


def copy_assets(report: dict | None = None) -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name in (
        "feature_importance.png",
        "model_comparison.png",
        "scatter_quadrants.png",
    ):
        source = FIGURES / name
        if source.exists():
            shutil.copy2(source, ASSETS / name)
    if report is not None:
        generate_main_model_chart(report, ASSETS / "model_comparison_main.png")


def write_scenes(
    report: dict,
    importance: list[dict[str, str]],
    label_report: dict,
) -> None:
    SCENES.mkdir(parents=True, exist_ok=True)
    labels = label_report.get("labels", 0)
    positive_rate = float(label_report.get("y_collapse30_positive_rate", 0.0))

    scenes = {
        "01-title.html": scene_01(),
        "02-problem.html": scene_02(),
        "03-criteria.html": scene_03(),
        "04-two-axes.html": scene_04(),
        "05-objectives.html": scene_05(),
        "06-data.html": scene_06(),
        "07-collapse.html": scene_07(labels, positive_rate),
        "08-models.html": scene_08(report, labels),
        "09-importance.html": scene_10(importance, report),
        "10-scatter.html": scene_11(),
        "11-findings.html": scene_12(),
        "12-proposal.html": scene_13(),
        "13-conclusion.html": scene_14(),
    }
    for filename, content in scenes.items():
        (SCENES / filename).write_text(content, encoding="utf-8")
    for path in SCENES.glob("*.html"):
        if path.name != "_template.html" and path.name not in scenes:
            path.unlink()


def validate_deck() -> list[str]:
    missing = []
    for entry in (
        "index.html",
        "css/theme.css",
        "js/step-reveal.js",
        "js/scatter-slide.js",
        "data/scatter.json",
    ):
        if not (PRESENTATION / entry).exists():
            missing.append(entry)
    for index in range(1, SLIDE_COUNT + 1):
        filename = SCENES / f"{index:02d}-*.html"
        if not list(SCENES.glob(f"{index:02d}-*.html")):
            missing.append(f"scenes/{index:02d}-*.html")
    return missing


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", default="artifacts/reports/model_report.json")
    parser.add_argument("--early-table", default="artifacts/reports/early_detection_table.csv")
    parser.add_argument("--importance", default="artifacts/reports/feature_importance.csv")
    parser.add_argument("--label-report", default="artifacts/reports/ridership_label_report.json")
    parser.add_argument("--skip-scatter-export", action="store_true")
    args = parser.parse_args()

    if not args.skip_scatter_export:
        subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "export_scatter_data.py")],
            check=True,
            cwd=ROOT,
        )

    report = _read_json(ROOT / args.report)
    comparison_rows = _read_csv(ROOT / "artifacts/reports/model_comparison.csv")
    importance = _read_csv(ROOT / args.importance)
    label_report = _read_json(ROOT / args.label_report)

    score_warnings = validate_main_table_scores(report, comparison_rows)
    for message in score_warnings:
        print(f"warning: score check: {message}", flush=True)

    copy_assets(report)
    fetch_web_assets()
    write_scenes(report, importance, label_report)

    missing = validate_deck()
    if missing:
        print("warning: deck incomplete:", ", ".join(missing), flush=True)
    else:
        print(f"deck complete: {SLIDE_COUNT} scenes + scatter.json", flush=True)
    print(f"output: {PRESENTATION}", flush=True)


if __name__ == "__main__":
    main()
