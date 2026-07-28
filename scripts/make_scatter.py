#!/usr/bin/env python3
"""Join pred.csv and impact.csv into the two-axis scatter (plan §5, slide 10).

Quadrants are cut on rank, never on the absolute probability or score. If the
model's probabilities all came out low, an absolute cut would leave the top-right
empty and the proposal would have nothing to point at; a rank cut always yields
stations.

    right-hand quadrant = pred_rank in the top 25%
    upper quadrant      = impact_rank in the top 25%

Stations in both are the "需要統計の死角に置かれた駅".
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.contracts import validate_csv  # noqa: E402
from station_collapse.ridership import write_csv  # noqa: E402

TOP_QUARTILE = 0.25
JAPANESE_FONTS = [
    "Hiragino Sans", "Hiragino Maru Gothic Pro", "Yu Gothic", "Meiryo", "IPAexGothic",
]


def _configure_fonts() -> None:
    import matplotlib
    from matplotlib import font_manager

    available = {font.name for font in font_manager.fontManager.ttflist}
    for name in JAPANESE_FONTS:
        if name in available:
            matplotlib.rcParams["font.family"] = name
            return
    print("warning: no Japanese font found; labels may render as boxes", flush=True)


def _read(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def _label_without_overlap(axis, blind: list[dict], limit: int) -> None:
    """Label the most affected stations, skipping any that would collide.

    Overlapping station names are worse than fewer names: an unreadable pile
    tells the audience nothing about which station it points at.
    """
    if not blind:
        return
    axis.figure.canvas.draw()
    x_span = axis.get_xlim()[1] - axis.get_xlim()[0]
    y_span = axis.get_ylim()[1] - axis.get_ylim()[0]
    min_x, min_y = x_span * 0.055, y_span * 0.035

    placed: list[tuple[float, float]] = []
    for row in sorted(blind, key=lambda r: -float(r["impact_score"])):
        if len(placed) >= limit:
            break
        x, y = float(row["collapse_prob"]), float(row["impact_score"])
        if any(abs(x - px) < min_x and abs(y - py) < min_y for px, py in placed):
            continue
        axis.annotate(
            row["station_name"], (x, y),
            textcoords="offset points", xytext=(7, 5),
            fontsize=8.5, color="#3F3A36", zorder=5,
        )
        placed.append((x, y))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pred", default="data/processed/pred.csv")
    parser.add_argument("--impact", default="data/processed/impact.csv")
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--audit-dir", default="artifacts/reports")
    parser.add_argument("--figure-dir", default="artifacts/figures")
    parser.add_argument("--label-count", type=int, default=12)
    args = parser.parse_args()

    for path, contract in ((args.pred, "pred"), (args.impact, "impact")):
        if not Path(path).exists():
            raise SystemExit(f"{path} not found; {contract}.csv is required")
        validate_csv(path, contract, station_master=args.station_master)
        print(f"{path}: valid {contract} contract", flush=True)

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _configure_fonts()

    names = {
        row["station_id"]: row["station_name"] for row in _read(args.station_master)
    }
    predictions = {row["station_id"]: row for row in _read(args.pred)}
    impacts = {row["station_id"]: row for row in _read(args.impact)}

    shared = sorted(set(predictions) & set(impacts))
    if not shared:
        raise SystemExit("pred.csv and impact.csv share no station_id")
    only_pred = sorted(set(predictions) - set(impacts))
    only_impact = sorted(set(impacts) - set(predictions))
    if only_pred or only_impact:
        print(
            f"note: {len(only_pred)} stations only in pred.csv, "
            f"{len(only_impact)} only in impact.csv; the plot uses the {len(shared)} shared",
            flush=True,
        )

    # Ranks are recomputed over the shared stations so both cuts refer to the
    # same population; the source ranks were computed over different sets.
    by_prob = sorted(
        shared, key=lambda s: float(predictions[s]["collapse_prob"]), reverse=True
    )
    by_impact = sorted(
        shared, key=lambda s: float(impacts[s]["impact_score"]), reverse=True
    )
    pred_rank = {station: index for index, station in enumerate(by_prob, start=1)}
    impact_rank = {station: index for index, station in enumerate(by_impact, start=1)}
    cutoff = max(1, int(len(shared) * TOP_QUARTILE))

    rows = []
    for station in shared:
        in_right = pred_rank[station] <= cutoff
        in_top = impact_rank[station] <= cutoff
        rows.append(
            {
                "station_id": station,
                "station_name": names.get(station, ""),
                "collapse_prob": predictions[station]["collapse_prob"],
                "impact_score": impacts[station]["impact_score"],
                "pred_rank_shared": pred_rank[station],
                "impact_rank_shared": impact_rank[station],
                "quadrant": (
                    "blind_spot" if in_right and in_top
                    else "high_risk_only" if in_right
                    else "high_impact_only" if in_top
                    else "other"
                ),
            }
        )

    audit_dir = Path(args.audit_dir)
    write_csv(
        audit_dir / "scatter_quadrants.csv",
        rows,
        [
            "station_id", "station_name", "collapse_prob", "impact_score",
            "pred_rank_shared", "impact_rank_shared", "quadrant",
        ],
    )
    blind = [row for row in rows if row["quadrant"] == "blind_spot"]
    write_csv(
        audit_dir / "blind_spot_stations.csv",
        sorted(blind, key=lambda row: row["pred_rank_shared"]),
        [
            "station_id", "station_name", "collapse_prob", "impact_score",
            "pred_rank_shared", "impact_rank_shared", "quadrant",
        ],
    )

    figure, axis = plt.subplots(figsize=(9.5, 7))
    # Two marks only: the highlighted stations and everything else. The partial
    # quadrants were tried as a third colour and could not be told apart from the
    # context grey even with full colour vision; the guide lines and
    # scatter_quadrants.csv already carry which side of each cut a station is on.
    context = [row for row in rows if row["quadrant"] != "blind_spot"]
    axis.scatter(
        [float(row["collapse_prob"]) for row in context],
        [float(row["impact_score"]) for row in context],
        s=16, c="#7C8798", alpha=0.55, edgecolors="none", zorder=2,
        label="その他の駅",
    )
    axis.scatter(
        [float(row["collapse_prob"]) for row in blind],
        [float(row["impact_score"]) for row in blind],
        s=54, c="#E4572E", alpha=0.95, zorder=4,
        linewidths=1.6, edgecolors="#FCFCFB",  # ring keeps overlapping marks apart
        label="需要統計の死角に置かれた駅",
    )

    probability_cut = float(predictions[by_prob[cutoff - 1]]["collapse_prob"])
    impact_cut = float(impacts[by_impact[cutoff - 1]]["impact_score"])
    axis.axvline(probability_cut, color="#A8AEB8", lw=0.9, ls="--", zorder=1)
    axis.axhline(impact_cut, color="#A8AEB8", lw=0.9, ls="--", zorder=1)

    _label_without_overlap(axis, blind, args.label_count)

    axis.set_xlabel("崩壊確率（担当A）")
    axis.set_ylabel("影響スコア（担当B）")
    axis.set_title(
        f"2軸散布図 — 右上は順位で上位25%×上位25%（{len(blind)}駅）", pad=14
    )
    axis.spines[["top", "right"]].set_visible(False)
    axis.grid(True, color="#E8EAEE", lw=0.7, zorder=0)
    axis.set_axisbelow(True)
    axis.legend(frameon=False, loc="lower right", fontsize=9)
    figure.tight_layout()

    figure_dir = Path(args.figure_dir)
    figure_dir.mkdir(parents=True, exist_ok=True)
    figure.savefig(figure_dir / "scatter_quadrants.png", dpi=200)
    plt.close(figure)

    print(
        f"{len(shared)} stations plotted, cutoff at rank {cutoff}; "
        f"{len(blind)} in the top-right quadrant",
        flush=True,
    )
    for row in sorted(blind, key=lambda r: -float(r["impact_score"]))[:10]:
        print(
            f"  {row['station_name']} "
            f"(prob={row['collapse_prob']}, impact={row['impact_score']})",
            flush=True,
        )


if __name__ == "__main__":
    main()
