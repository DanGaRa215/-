"""JR East passenger-count parsing, matching, panels, and labels."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

YEARS = range(1999, 2020)
# The available 1999 source contains only the top 100 stations, so its total is
# not comparable with the full-station totals from 2000 onward. Keep 1999 in the
# panel for lookback features, but never use it as a label base year.
INCOMPLETE_DENOMINATOR_YEARS = (1999,)
BASE_YEARS = range(2000, 2015)
LABEL_WINDOW = 5

# Header words that identify a passenger table and its layout.
TABLE_MARKERS = ("1日平均", "平均乗車人員")
SPLIT_MARKER = "合計"
# 定期外 and 定期 are each rounded to whole passengers, so their sum can differ
# from the published 合計 by a rounding unit. Anything larger is a real mismatch.
ROUNDING_TOLERANCE = 2


@dataclass(frozen=True)
class PassengerRecord:
    fiscal_year: int
    source_name: str
    riders: int
    page_type: str
    source_file: str
    source_url: str


@dataclass(frozen=True)
class ParseIssue:
    fiscal_year: int
    source_file: str
    detail: str
    context: str


class TableParser(HTMLParser):
    """Collect rows per table, keeping nested layout tables separate."""

    def __init__(self) -> None:
        super().__init__()
        self.tables: list[list[list[str]]] = []
        self._open: list[list[list[str]]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._open.append([])
        elif tag == "tr" and self._open:
            self._row = []
        elif tag in {"td", "th"} and self._row is not None:
            self._cell = []

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"td", "th"} and self._cell is not None and self._row is not None:
            self._row.append(" ".join("".join(self._cell).split()))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if self._open and any(cell for cell in self._row):
                self._open[-1].append(self._row)
            self._row = None
        elif tag == "table" and self._open:
            self.tables.append(self._open.pop())

    def close(self) -> None:  # noqa: D102 - flush unclosed tables
        super().close()
        while self._open:
            self.tables.append(self._open.pop())


def normalize_station_name(name: str) -> str:
    normalized = unicodedata.normalize("NFKC", name).strip()
    normalized = normalized.replace("ヶ", "ケ").replace("ヵ", "ケ")
    return re.sub(r"\s+", "", normalized)


def parse_int(text: str) -> int | None:
    cleaned = unicodedata.normalize("NFKC", text).replace(",", "").strip()
    if re.fullmatch(r"\d+", cleaned):
        return int(cleaned)
    return None


def decode_html(raw: bytes) -> str:
    """Decode a page, honouring the declared charset.

    Older pages are CP932 and newer ones UTF-8, so the encoding cannot be
    inferred from the fiscal year.
    """
    head = raw[:2048].decode("ascii", errors="ignore").lower()
    match = re.search(r'charset=["\']?\s*([\w\-]+)', head)
    candidates: list[str] = []
    if match:
        declared = match.group(1)
        candidates.append(
            "cp932" if declared in {"shift_jis", "sjis", "x-sjis"} else declared
        )
    candidates.extend(("utf-8", "cp932"))
    for encoding in candidates:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def _page_type_from_name(path: Path) -> str:
    stem = path.stem.lower()
    if "shinkansen" in stem:
        return "shinkansen"
    if "brt" in stem:
        return "brt"
    return "station"


def _table_layout(table: list[list[str]]) -> str | None:
    """Return 'split', 'single', or None when the table is not a data table.

    The layout is read from the header rather than guessed from the data, so an
    unexpected page shape is reported instead of silently mis-parsed.
    """
    header_text = " ".join(cell for row in table[:3] for cell in row)
    if "駅名" not in header_text:
        return None
    if SPLIT_MARKER in header_text:
        return "split"
    if any(marker in header_text for marker in TABLE_MARKERS):
        return "single"
    return None


def _extract_row(
    cells: list[str], layout: str
) -> tuple[str, int, str | None] | None:
    """Return (name, riders, issue) for one data row, or None if not a data row."""
    cells = [cell for cell in cells if cell]
    if len(cells) < 2:
        return None
    # A leading integer is a rank column; station names are never numeric.
    has_rank = parse_int(cells[0]) is not None and len(cells) >= 3
    name_index = 1 if has_rank else 0
    name = cells[name_index].strip()
    if not name or name in {"駅名", "順位", "定期外", "定期", "合計", "1日平均"}:
        return None

    values = [parse_int(cell) for cell in cells[name_index + 1 :]]
    present = [value for value in values if value is not None]
    if not present:
        return None

    if layout == "split":
        if len(values) < 3 or any(value is None for value in values[:3]):
            return name, present[-1], "split_layout_missing_columns"
        non_commuter, commuter, total = values[0], values[1], values[2]
        if abs(non_commuter + commuter - total) > ROUNDING_TOLERANCE:
            return name, total, "split_total_mismatch"
        return name, total, None

    # Single-total layout: the first number is the published daily average.
    issue = "unexpected_extra_numeric_columns" if len(present) > 1 else None
    return name, present[0], issue


def parse_passenger_html(
    path: str | Path, fiscal_year: int, source_url: str = ""
) -> tuple[list[PassengerRecord], list[ParseIssue]]:
    path = Path(path)
    parser = TableParser()
    parser.feed(decode_html(path.read_bytes()))
    parser.close()

    page_type = _page_type_from_name(path)
    records: list[PassengerRecord] = []
    issues: list[ParseIssue] = []
    data_tables = 0

    for table in parser.tables:
        layout = _table_layout(table)
        if layout is None:
            continue
        data_tables += 1
        for row in table:
            extracted = _extract_row(row, layout)
            if extracted is None:
                continue
            name, riders, issue = extracted
            if issue is not None:
                issues.append(
                    ParseIssue(fiscal_year, str(path), issue, " | ".join(row))
                )
            records.append(
                PassengerRecord(
                    fiscal_year=fiscal_year,
                    source_name=name,
                    riders=riders,
                    page_type=page_type,
                    source_file=str(path),
                    source_url=source_url,
                )
            )

    if data_tables == 0:
        issues.append(
            ParseIssue(fiscal_year, str(path), "no_recognised_passenger_table", "")
        )
    return records, issues


def _load_manifest_url(raw_root: Path, fiscal_year: int, file_name: str) -> str:
    manifest = raw_root / str(fiscal_year) / "manifest.json"
    if not manifest.exists():
        return ""
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return ""
    for page in data.get("pages", []):
        if page.get("file") == file_name:
            return str(page.get("url") or page.get("source_url") or page.get("primary_url") or "")
    return ""


def load_passenger_records(
    raw_root: str | Path,
) -> tuple[list[PassengerRecord], list[ParseIssue]]:
    raw_root = Path(raw_root)
    records: list[PassengerRecord] = []
    issues: list[ParseIssue] = []
    for year_dir in sorted(raw_root.iterdir() if raw_root.exists() else []):
        if not year_dir.is_dir() or not year_dir.name.isdigit():
            continue
        fiscal_year = int(year_dir.name)
        for html_path in sorted(year_dir.glob("*.html")):
            source_url = _load_manifest_url(raw_root, fiscal_year, html_path.name)
            page_records, page_issues = parse_passenger_html(
                html_path, fiscal_year, source_url
            )
            records.extend(page_records)
            issues.extend(page_issues)
    return records, issues


def load_passenger_records_from_csv(
    csv_root: str | Path,
) -> tuple[list[PassengerRecord], list[ParseIssue]]:
    """Load pre-scraped annual CSV files (year.csv with station/total columns)."""
    csv_root = Path(csv_root)
    records: list[PassengerRecord] = []
    issues: list[ParseIssue] = []
    seen: set[tuple[int, str]] = set()
    for csv_path in sorted(csv_root.glob("*.csv")):
        if not csv_path.stem.isdigit():
            continue
        fiscal_year = int(csv_path.stem)
        with csv_path.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                source_name = (row.get("station") or "").strip()
                total = (row.get("total") or "").strip()
                if not source_name or not total:
                    continue
                riders = parse_int(total)
                if riders is None:
                    issues.append(
                        ParseIssue(
                            fiscal_year=fiscal_year,
                            source_file=str(csv_path),
                            detail="invalid_total",
                            context=f"{source_name}={total!r}",
                        )
                    )
                    continue
                normalized = normalize_station_name(source_name)
                key = (fiscal_year, normalized)
                if key in seen:
                    issues.append(
                        ParseIssue(
                            fiscal_year=fiscal_year,
                            source_file=str(csv_path),
                            detail="duplicate_station",
                            context=source_name,
                        )
                    )
                    continue
                seen.add(key)
                records.append(
                    PassengerRecord(
                        fiscal_year=fiscal_year,
                        source_name=source_name,
                        riders=riders,
                        page_type="station",
                        source_file=str(csv_path),
                        source_url=(row.get("source") or "").strip(),
                    )
                )
    return records, issues


def load_station_lookup(
    station_master: str | Path,
    aliases_path: str | Path,
    historical_path: str | Path,
) -> tuple[dict[str, str], dict[str, str], dict[str, dict[str, str]]]:
    exact: dict[str, list[str]] = defaultdict(list)
    canonical_by_id: dict[str, str] = {}
    with Path(station_master).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            canonical_by_id[row["station_id"]] = row["station_name"]
            exact[normalize_station_name(row["station_name"])].append(row["station_id"])

    lookup: dict[str, str] = {}
    ambiguous: dict[str, dict[str, str]] = {}
    for name, station_ids in exact.items():
        if len(station_ids) == 1:
            lookup[name] = station_ids[0]
        else:
            # Same-name stations are only resolvable through the line annotation
            # JR East prints in parentheses, so they stay out of the plain lookup.
            ambiguous[name] = {
                "reason": "duplicate_station_name",
                "ids": "|".join(station_ids),
            }

    for path in (aliases_path, historical_path):
        path = Path(path)
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig", newline="") as source:
            for row in csv.DictReader(source):
                station_id = (row.get("station_id") or "").strip()
                source_name = (row.get("source_name") or "").strip()
                if not source_name or not station_id:
                    continue
                lookup[normalize_station_name(source_name)] = station_id
    return lookup, canonical_by_id, ambiguous


def build_panel(
    records: list[PassengerRecord],
    station_master: str | Path,
    aliases_path: str | Path,
    historical_path: str | Path,
    *,
    include_page_types: set[str] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build the long-format panel.

    Only the ordinary station pages feed the panel. The Shinkansen table repeats
    stations already listed there, and BRT tables cover services that replaced
    rail after the earthquake; folding either in would double count or invent
    continuity that the rail data does not have.
    """
    include_page_types = include_page_types or {"station"}
    lookup, canonical_by_id, ambiguous = load_station_lookup(
        station_master, aliases_path, historical_path
    )

    matched: dict[tuple[str, int], PassengerRecord] = {}
    audit: list[dict[str, Any]] = []
    for record in records:
        if record.page_type not in include_page_types:
            continue
        normalized = normalize_station_name(record.source_name)
        station_id = lookup.get(normalized)
        if station_id is None:
            audit.append(
                {
                    "level": "unmatched",
                    "fiscal_year": record.fiscal_year,
                    "source_name": record.source_name,
                    "normalized_name": normalized,
                    "page_type": record.page_type,
                    "riders": record.riders,
                    "source_file": record.source_file,
                    "source_url": record.source_url,
                    "detail": ambiguous.get(normalized, {}).get(
                        "reason", "not_in_lookup"
                    ),
                }
            )
            continue
        key = (station_id, record.fiscal_year)
        previous = matched.get(key)
        if previous is not None and previous.riders != record.riders:
            audit.append(
                {
                    "level": "conflicting_duplicate",
                    "fiscal_year": record.fiscal_year,
                    "source_name": record.source_name,
                    "normalized_name": normalized,
                    "page_type": record.page_type,
                    "riders": record.riders,
                    "source_file": record.source_file,
                    "source_url": record.source_url,
                    "detail": f"existing={previous.riders}",
                }
            )
            continue
        matched[key] = record

    rows: list[dict[str, Any]] = []
    for station_id in sorted(canonical_by_id):
        for fiscal_year in YEARS:
            record = matched.get((station_id, fiscal_year))
            rows.append(
                {
                    "station_id": station_id,
                    "station_name": canonical_by_id[station_id],
                    "fiscal_year": fiscal_year,
                    # An unpublished year stays empty. Writing 0 here would turn
                    # suspended and transferred stations into collapse cases.
                    "riders": "" if record is None else record.riders,
                    "published": 0 if record is None else 1,
                    "missing_reason": "not_published" if record is None else "",
                    "source_url": "" if record is None else record.source_url,
                }
            )
    return rows, audit


def load_disaster_lines(path: str | Path) -> set[str]:
    path = Path(path)
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        return {row["line_name"] for row in csv.DictReader(source) if row.get("line_name")}


def yearly_totals(panel_rows: list[dict[str, Any]]) -> dict[int, dict[str, int]]:
    """Published station count and rider total per year.

    The denominator of the share is only comparable across years if the set of
    published stations is stable, so both are reported for inspection.
    """
    summary: dict[int, dict[str, int]] = {
        year: {"published_stations": 0, "total_riders": 0} for year in YEARS
    }
    for row in panel_rows:
        if row["riders"] == "":
            continue
        year = int(row["fiscal_year"])
        summary[year]["published_stations"] += 1
        summary[year]["total_riders"] += int(row["riders"])
    return summary


def build_labels(
    panel_rows: list[dict[str, Any]],
    station_master: str | Path,
    disaster_lines: str | Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    riders: dict[tuple[str, int], int] = {}
    for row in panel_rows:
        if row["riders"] != "":
            riders[(row["station_id"], int(row["fiscal_year"]))] = int(row["riders"])

    totals = {
        year: values["total_riders"] for year, values in yearly_totals(panel_rows).items()
    }

    station_lines: dict[str, str] = {}
    with Path(station_master).open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            station_lines[row["station_id"]] = row["line_name"]
    disaster = load_disaster_lines(disaster_lines)

    label_rows: list[dict[str, Any]] = []
    exclusions: list[dict[str, Any]] = []
    station_ids = sorted({row["station_id"] for row in panel_rows})
    for station_id in station_ids:
        for base_year in INCOMPLETE_DENOMINATOR_YEARS:
            exclusions.append(
                {
                    "station_id": station_id,
                    "base_year": base_year,
                    "reason": "incomplete_share_denominator",
                    "missing_years": "",
                }
            )
        for base_year in BASE_YEARS:
            window_years = list(range(base_year, base_year + LABEL_WINDOW + 1))
            # Any gap in the six-year window disqualifies the sample. This is what
            # keeps suspended (earthquake) and transferred (third-sector) stations
            # from being read as collapses.
            missing = [year for year in window_years if (station_id, year) not in riders]
            if missing:
                exclusions.append(
                    {
                        "station_id": station_id,
                        "base_year": base_year,
                        "reason": "missing_riders_in_label_window",
                        "missing_years": "|".join(map(str, missing)),
                    }
                )
                continue
            if totals[base_year] <= 0 or totals[base_year + LABEL_WINDOW] <= 0:
                exclusions.append(
                    {
                        "station_id": station_id,
                        "base_year": base_year,
                        "reason": "empty_denominator",
                        "missing_years": "",
                    }
                )
                continue
            share_t = riders[(station_id, base_year)] / totals[base_year]
            share_t5 = (
                riders[(station_id, base_year + LABEL_WINDOW)]
                / totals[base_year + LABEL_WINDOW]
            )
            ratio = share_t5 / share_t if share_t else 0.0
            shares = [
                riders[(station_id, year)] / totals[year]
                for year in range(base_year, base_year + 4)
                if totals[year] > 0
            ]
            y_3yr = int(
                len(shares) == 4
                and shares[1] < shares[0]
                and shares[2] < shares[1]
                and shares[3] < shares[2]
            )
            line_name = station_lines.get(station_id, "")
            label_rows.append(
                {
                    "station_id": station_id,
                    "base_year": base_year,
                    "riders_t": riders[(station_id, base_year)],
                    "riders_t5": riders[(station_id, base_year + LABEL_WINDOW)],
                    "share_t": f"{share_t:.12g}",
                    "share_t5": f"{share_t5:.12g}",
                    "share_ratio_t5_t": f"{ratio:.12g}",
                    "y_collapse20": int(ratio < 0.80),
                    "y_collapse30": int(ratio < 0.70),
                    "y_collapse40": int(ratio < 0.60),
                    "y_3yr_decline": y_3yr,
                    # Line-level flag: it marks every station on an affected line,
                    # not only the suspended section. Used for sensitivity only.
                    "disaster_flag": int(any(line in line_name for line in disaster)),
                    "split": split_for_year(base_year),
                }
            )
    return label_rows, exclusions


def split_for_year(base_year: int) -> str:
    if 1999 <= base_year <= 2009:
        return "train"
    if base_year == 2010:
        return "tune_search"
    if base_year == 2011:
        return "tune_select"
    if 2012 <= base_year <= 2014:
        return "eval"
    return "unused"


def write_csv(path: str | Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as destination:
        writer = csv.DictWriter(destination, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
