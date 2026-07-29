#!/usr/bin/env python3
"""Download pinned official sources for person-B without overwriting files."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import shutil
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from station_collapse.impact_data import (  # noqa: E402
    PREFECTURE_CODES,
    _n13_meshes_for_station,
    verify_source_lock,
)


USER_AGENT = "station-collapse-research/1.0 (official-data downloader)"

STATIC_SOURCES = {
    "n02.zip": "https://nlftp.mlit.go.jp/ksj/gml/data/N02/N02-19/N02-19_GML.zip",
    "shelters.csv": "https://hinanmap.gsi.go.jp/hinanjocp/defaultFtpData/csv/mergeFromCity_1.csv",
    "hospitals.zip": "https://www.mhlw.go.jp/content/11121000/01-1_hospital_facility_info_20251201.zip",
    "c02.zip": "https://nlftp.mlit.go.jp/ksj/gml/data/C02/C02-14/C02-14_GML.zip",
    "jrfreight_area.html": "https://www.jrfreight.co.jp/service/area.html",
}

SUPPLEMENTAL_SOURCES = {
    "jrfreight_timetable_text.txt": (
        "https://www.jrfreight.co.jp/library/service/book/data/txtsearch.txt"
    )
}

A48_AVAILABLE_PREFECTURES = {
    "02",
    "03",
    "04",
    "05",
    "06",
    "07",
    "08",
    "09",
    "10",
    "12",
    "13",
    "14",
    "15",
    "20",
    "22",
}


def _sources(station_master: Path) -> dict[str, str]:
    sources = dict(STATIC_SOURCES)
    for code in PREFECTURE_CODES:
        sources[f"census_student_{code}.zip"] = (
            "https://www.e-stat.go.jp/gis/statmap-search/data?"
            f"statsId=T001144&code={code}&downloadType=2"
        )
        sources[f"census_age_{code}.zip"] = (
            "https://www.e-stat.go.jp/gis/statmap-search/data?"
            f"statsId=T001192&code={code}&downloadType=2"
        )
        sources[f"p05_{code}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/P05/P05-22/"
            f"P05-22_{code}_GML.zip"
        )
        sources[f"p11_{code}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/P11/P11-22/"
            f"P11-22_{code}_GML.zip"
        )
        sources[f"n10_{code}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/N10/N10-24/"
            f"N10-24_{code}_GML.zip"
        )
        sources[f"n12_{code}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/N12/N12-21/"
            f"N12-21_{code}_GML.zip"
        )
        sources[f"p31_{code}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/P31/P31-13/"
            f"P31-13_{code}.zip"
        )
        sources[f"a33_{code}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/A33/A33-25/"
            f"A33-25_{code}_GML.zip"
        )
        if code in A48_AVAILABLE_PREFECTURES:
            sources[f"a48_{code}.zip"] = (
                "https://nlftp.mlit.go.jp/ksj/gml/data/A48/A48-21/"
                f"A48-21_{code}_GML.zip"
            )

    meshes: set[str] = set()
    with station_master.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        for row in reader:
            meshes.update(_n13_meshes_for_station(float(row["lat"]), float(row["lon"])))
    for mesh in sorted(meshes):
        sources[f"n13_{mesh}.zip"] = (
            "https://nlftp.mlit.go.jp/ksj/gml/data/N13/N13-24/"
            f"N13-24_{mesh}_GEOJSON.zip"
        )
    return sources


def _download(url: str, destination: Path) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=120) as response, destination.open(
        "xb"
    ) as output:
        while chunk := response.read(1024 * 1024):
            output.write(chunk)
            digest.update(chunk)
            size += len(chunk)
    if size == 0:
        raise ValueError(f"empty response from {url}")
    return digest.hexdigest(), size


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--stations", default="data/processed/station_master.csv"
    )
    parser.add_argument("--destination", default="data/raw/impact")
    parser.add_argument(
        "--source-lock", default="data/reference/impact_source_lock.json"
    )
    args = parser.parse_args()

    station_master = Path(args.stations)
    destination = Path(args.destination)
    if destination.exists():
        raise FileExistsError(
            f"{destination} already exists; move it explicitly before re-downloading"
        )
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(
        tempfile.mkdtemp(prefix="impact-download-", dir=destination.parent)
    )
    source_groups = (
        ("manifest.json", _sources(station_master)),
        ("supplemental_manifest.json", SUPPLEMENTAL_SOURCES),
    )
    try:
        total = sum(len(sources) for _, sources in source_groups)
        index = 0
        for manifest_name, sources in source_groups:
            manifest: list[dict[str, str | int]] = []
            for filename, url in sorted(sources.items()):
                index += 1
                print(f"[{index}/{total}] {filename}", flush=True)
                sha256, size = _download(url, temporary / filename)
                manifest.append(
                    {
                        "filename": filename,
                        "url": url,
                        "sha256": sha256,
                        "size_bytes": size,
                    }
                )
            payload: dict[str, object] = {
                "downloaded_at": datetime.now(timezone.utc).isoformat(),
                "sources": manifest,
            }
            if manifest_name == "manifest.json":
                payload["station_master"] = str(station_master)
            with (temporary / manifest_name).open("x", encoding="utf-8") as output:
                json.dump(payload, output, ensure_ascii=False, indent=2)
                output.write("\n")
        verify_source_lock(station_master, temporary, Path(args.source_lock))
        temporary.rename(destination)
    except Exception:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    print(f"downloaded and verified {total} official source files to {destination}")


if __name__ == "__main__":
    main()
