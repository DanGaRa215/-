#!/usr/bin/env python3
"""Download pinned official sources without overwriting existing data."""

from __future__ import annotations

import argparse
import shutil
import urllib.request
import zipfile
from pathlib import Path

N02_URL = "https://nlftp.mlit.go.jp/ksj/gml/data/N02/N02-19/N02-19_GML.zip"
JR_EAST_PREFECTURE_CODES = (
    "02",
    "03",
    "04",
    "05",
    "06",
    "07",
    "08",
    "09",
    "10",
    "11",
    "12",
    "13",
    "14",
    "15",
    "19",
    "20",
    "22",
)
N03_URL_TEMPLATE = (
    "https://nlftp.mlit.go.jp/ksj/gml/data/N03/N03-2025/"
    "N03-20250101_{code}_GML.zip"
)


def _download_and_extract(url: str, destination: Path) -> None:
    if destination.exists():
        raise FileExistsError(
            f"{destination} already exists; move it explicitly before re-downloading"
        )
    destination.mkdir(parents=True)
    archive = destination.with_suffix(".zip.part")
    try:
        with urllib.request.urlopen(url) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
        with zipfile.ZipFile(archive) as source:
            source.extractall(destination)
    except Exception:
        shutil.rmtree(destination, ignore_errors=True)
        raise
    finally:
        archive.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--destination",
        default="data/raw/reference",
        help="new directory in which source subdirectories will be created",
    )
    args = parser.parse_args()
    destination = Path(args.destination)
    targets = [destination / "N02-19"] + [
        destination / f"N03-2025-{code}" for code in JR_EAST_PREFECTURE_CODES
    ]
    existing = [target for target in targets if target.exists()]
    if existing:
        raise FileExistsError(
            "refusing a partial download because targets already exist: "
            + ", ".join(map(str, existing))
        )

    _download_and_extract(N02_URL, destination / "N02-19")
    for code in JR_EAST_PREFECTURE_CODES:
        _download_and_extract(
            N03_URL_TEMPLATE.format(code=code),
            destination / f"N03-2025-{code}",
        )
    print(f"downloaded N02 and {len(JR_EAST_PREFECTURE_CODES)} N03 archives")


if __name__ == "__main__":
    main()
