#!/usr/bin/env python3
"""Build ridership_panel.csv and collapse labels from raw passenger pages."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.ridership import (  # noqa: E402
    build_labels,
    build_panel,
    load_passenger_records,
    load_passenger_records_from_csv,
    sha256_file,
    write_csv,
    yearly_totals,
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--raw-root", default="data/raw/jreast_passenger")
    parser.add_argument(
        "--csv-root",
        help="use pre-scraped annual CSV files (YYYY.csv) instead of raw HTML",
    )
    parser.add_argument("--station-master", default="data/processed/station_master.csv")
    parser.add_argument("--aliases", default="data/reference/station_name_aliases.csv")
    parser.add_argument(
        "--historical-crosswalk",
        default="data/reference/historical_station_crosswalk.csv",
    )
    parser.add_argument("--disaster-lines", default="data/reference/disaster_lines.csv")
    parser.add_argument("--output-dir", default="data/processed")
    parser.add_argument("--audit-dir", default="artifacts/reports")
    args = parser.parse_args()

    if args.csv_root:
        records, parse_issues = load_passenger_records_from_csv(args.csv_root)
        if not records:
            raise SystemExit(f"no passenger CSV records found under {args.csv_root}")
    else:
        records, parse_issues = load_passenger_records(args.raw_root)
        if not records:
            raise SystemExit(f"no passenger HTML records found under {args.raw_root}")

    output_dir = Path(args.output_dir)
    audit_dir = Path(args.audit_dir)
    panel_rows, match_audit = build_panel(
        records,
        args.station_master,
        args.aliases,
        args.historical_crosswalk,
    )
    label_rows, exclusions = build_labels(
        panel_rows, args.station_master, args.disaster_lines
    )

    write_csv(
        output_dir / "ridership_panel.csv",
        panel_rows,
        [
            "station_id",
            "station_name",
            "fiscal_year",
            "riders",
            "published",
            "missing_reason",
            "source_url",
        ],
    )
    write_csv(
        output_dir / "labels.csv",
        label_rows,
        [
            "station_id",
            "base_year",
            "riders_t",
            "riders_t5",
            "share_t",
            "share_t5",
            "share_ratio_t5_t",
            "y_collapse20",
            "y_collapse30",
            "y_collapse40",
            "y_3yr_decline",
            "disaster_flag",
            "split",
        ],
    )
    write_csv(
        audit_dir / "ridership_match_audit.csv",
        match_audit,
        [
            "level",
            "fiscal_year",
            "source_name",
            "normalized_name",
            "page_type",
            "riders",
            "source_file",
            "source_url",
            "detail",
        ],
    )
    write_csv(
        audit_dir / "label_exclusions.csv",
        exclusions,
        ["station_id", "base_year", "reason", "missing_years"],
    )
    write_csv(
        audit_dir / "ridership_parse_issues.csv",
        [
            {
                "fiscal_year": issue.fiscal_year,
                "source_file": issue.source_file,
                "detail": issue.detail,
                "context": issue.context,
            }
            for issue in parse_issues
        ],
        ["fiscal_year", "source_file", "detail", "context"],
    )
    totals = yearly_totals(panel_rows)
    write_csv(
        audit_dir / "ridership_yearly_totals.csv",
        [
            {
                "fiscal_year": year,
                "published_stations": values["published_stations"],
                "total_riders": values["total_riders"],
            }
            for year, values in sorted(totals.items())
        ],
        ["fiscal_year", "published_stations", "total_riders"],
    )

    positives = sum(int(row["y_collapse30"]) for row in label_rows)
    disaster_rows = [row for row in label_rows if int(row["disaster_flag"]) == 1]
    nondisaster_rows = [row for row in label_rows if int(row["disaster_flag"]) == 0]
    report = {
        "records": len(records),
        "panel_rows": len(panel_rows),
        "labels": len(label_rows),
        "label_exclusions": len(exclusions),
        "match_audit_rows": len(match_audit),
        "parse_issues": len(parse_issues),
        "years_with_data": sorted(
            year for year, values in totals.items() if values["published_stations"]
        ),
        "base_years_present": sorted({int(row["base_year"]) for row in label_rows}),
        "y_collapse30_positive_rate": positives / len(label_rows) if label_rows else None,
        "disaster_rows": len(disaster_rows),
        "nondisaster_rows": len(nondisaster_rows),
        "disaster_y_collapse30_positive_rate": (
            sum(int(row["y_collapse30"]) for row in disaster_rows) / len(disaster_rows)
            if disaster_rows
            else None
        ),
        "nondisaster_y_collapse30_positive_rate": (
            sum(int(row["y_collapse30"]) for row in nondisaster_rows)
            / len(nondisaster_rows)
            if nondisaster_rows
            else None
        ),
        "inputs": {
            "station_master_sha256": sha256_file(args.station_master),
            "aliases_sha256": sha256_file(args.aliases),
            "historical_crosswalk_sha256": sha256_file(args.historical_crosswalk),
        },
    }
    audit_dir.mkdir(parents=True, exist_ok=True)
    (audit_dir / "ridership_label_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

