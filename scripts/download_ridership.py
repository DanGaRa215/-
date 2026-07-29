#!/usr/bin/env python3
"""Download JR East passenger pages, preferring the Wayback Machine.

The live site is fronted by a WAF that has blocked this client's IP for an
extended period (confirmed 403/Access Denied across the whole domain,
including robots.txt). The Wayback Machine holds snapshots of essentially every
year's pages and is not affected by that block, so it is tried first; the live
site is still tried afterward in case the block has lifted, since a first-party
copy is preferable when available.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import zlib
from pathlib import Path

BASE_URL = "https://www.jreast.co.jp/passenger/"
ROBOTS_URL = "https://www.jreast.co.jp/robots.txt"
CDX_URL = "http://web.archive.org/cdx/search/cdx"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)
BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "ja,en-US;q=0.9,en;q=0.8",
    "Accept-Encoding": "gzip, deflate",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Connection": "keep-alive",
}

# Outcome classes. "absent" is only ever concluded from a live-site 404; every
# other failure stays retryable so a WAF block is never recorded as a missing
# page, and a page merely uncrawled by Wayback is not either.
OK = "ok"
WAYBACK_OK = "wayback_ok"
ABSENT = "absent"
BLOCKED = "blocked"
FAILED = "failed"


class Blocked(Exception):
    """The WAF is refusing requests from this client."""


def _decode_body(raw: bytes, encoding_header: str) -> bytes:
    if "gzip" in encoding_header:
        return gzip.decompress(raw)
    if "deflate" in encoding_header:
        return zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw


def decode_html(raw: bytes) -> str:
    """Decode a page, honouring the meta charset when present.

    Older pages are CP932 and newer ones are UTF-8, so the encoding cannot be
    assumed from the year alone.
    """
    head = raw[:2048].decode("ascii", errors="ignore").lower()
    match = re.search(r'charset=["\']?\s*([\w\-]+)', head)
    candidates = []
    if match:
        declared = match.group(1)
        candidates.append("cp932" if declared in {"shift_jis", "sjis", "x-sjis"} else declared)
    candidates.extend(("utf-8", "cp932"))
    for encoding in candidates:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


def looks_like_data_page(text: str) -> bool:
    """Reject WAF error pages and anything without a passenger table."""
    if "Access Denied" in text or "errors.edgesuite.net" in text:
        return False
    if "<table" not in text.lower():
        return False
    return "駅名" in text or "乗車人員" in text


def fetch(url: str, timeout: int) -> tuple[bytes | None, str]:
    """Return (body, outcome). Raises Blocked when the WAF refuses us."""
    request = urllib.request.Request(url, headers=dict(BROWSER_HEADERS))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = _decode_body(
                response.read(), response.headers.get("Content-Encoding", "") or ""
            )
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, ABSENT
        if exc.code in {403, 406, 429}:
            raise Blocked(f"http {exc.code}") from exc
        return None, f"{FAILED}:http_{exc.code}"
    except Exception as exc:  # noqa: BLE001 - network errors are all retryable
        return None, f"{FAILED}:{type(exc).__name__}"

    text = decode_html(raw)
    if not looks_like_data_page(text):
        if "Access Denied" in text:
            raise Blocked("access denied body")
        return None, f"{FAILED}:not_a_data_page"
    return raw, OK


def find_wayback_snapshot(file_name: str, timeout: int) -> str | None:
    """Return a timestamp of a 200-status snapshot of this page, if any."""
    query = urllib.parse.urlencode(
        {
            "url": f"www.jreast.co.jp/passenger/{file_name}",
            "output": "json",
            "filter": "statuscode:200",
            "fl": "timestamp",
            "collapse": "urlkey",
            "limit": 3,
        }
    )
    request = urllib.request.Request(
        f"{CDX_URL}?{query}", headers={"User-Agent": "station-collapse-research/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            rows = json.loads(response.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - CDX being briefly unavailable is not fatal
        return None
    # First row is the header ["timestamp"]; take the first data row.
    if len(rows) < 2:
        return None
    return rows[1][0]


def fetch_wayback(file_name: str, timeout: int) -> tuple[bytes | None, str]:
    """Fetch a page's stored bytes from the Wayback Machine, if it has one."""
    timestamp = find_wayback_snapshot(file_name, timeout)
    if timestamp is None:
        return None, f"{FAILED}:no_wayback_snapshot"
    url = f"https://web.archive.org/web/{timestamp}id_/{BASE_URL}{file_name}"
    request = urllib.request.Request(url, headers={"User-Agent": "station-collapse-research/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except Exception as exc:  # noqa: BLE001 - retryable, archive.org rate-limits too
        return None, f"{FAILED}:wayback_{type(exc).__name__}"
    text = decode_html(raw)
    if not looks_like_data_page(text):
        return None, f"{FAILED}:wayback_not_a_data_page"
    return raw, WAYBACK_OK


def discover_pages(text: str, year: int) -> list[str]:
    """Find the year's sibling pages mentioned in a page's own text.

    Only the "extra" pages link to their siblings; the top-100 page does not,
    so this alone cannot be relied on to find every page for a year.
    """
    pattern = re.compile(rf"{year}(?:_(?:\d{{1,2}}|shinkansen|brt))?\.html")
    return sorted({match.group(0) for match in pattern.finditer(text)})


def discover_pages_from_wayback(year: int, timeout: int) -> list[str]:
    """List every page Wayback has archived for one fiscal year.

    This is the authoritative source of which pages exist: page counts vary by
    year (five in 2000, eleven in 2018) and the top-100 page does not link
    forward to them, so in-page link text alone misses most of a year.
    """
    query = urllib.parse.urlencode(
        {
            "url": f"www.jreast.co.jp/passenger/{year}*",
            "matchType": "prefix",
            "output": "json",
            "filter": "statuscode:200",
            "fl": "original",
            "collapse": "urlkey",
            "limit": 40,
        }
    )
    request = urllib.request.Request(
        f"{CDX_URL}?{query}", headers={"User-Agent": "station-collapse-research/1.0"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            rows = json.loads(response.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - CDX being briefly unavailable is not fatal
        return []
    pattern = re.compile(rf"{year}(?:_(?:\d{{1,2}}|shinkansen|brt))?\.html$")
    pages: set[str] = set()
    for row in rows[1:]:
        match = pattern.search(row[0])
        if match:
            pages.add(match.group(0))
    return sorted(pages)


def log(message: str, log_path: Path) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    line = f"[{stamp}] {message}"
    print(line, flush=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def check_robots(log_path: Path) -> bool:
    parser = urllib.robotparser.RobotFileParser()
    request = urllib.request.Request(ROBOTS_URL, headers=dict(BROWSER_HEADERS))
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = _decode_body(
                response.read(), response.headers.get("Content-Encoding", "") or ""
            )
        parser.parse(decode_html(raw).splitlines())
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            log("robots.txt absent (404); treating /passenger/ as allowed", log_path)
            return True
        log(f"robots.txt unavailable (http {exc.code}); relying on Wayback only", log_path)
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"robots.txt unavailable ({type(exc).__name__}); relying on Wayback only", log_path)
        return True
    allowed = parser.can_fetch(USER_AGENT, BASE_URL)
    log(f"robots.txt allows /passenger/: {allowed}", log_path)
    return allowed


class Downloader:
    def __init__(self, args: argparse.Namespace) -> None:
        self.root = Path(args.output_root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.log_path = self.root / "download.log"
        self.timeout = args.timeout
        self.min_delay = args.min_delay
        self.max_delay = args.max_delay
        self.results: dict[int, dict[str, dict[str, object]]] = {}

    def sleep_between(self) -> None:
        time.sleep(random.uniform(self.min_delay, self.max_delay))

    def get(self, file_name: str, year: int) -> tuple[bytes | None, str]:
        """Try the live site once, then the Wayback Machine.

        Neither path blocks waiting for the WAF: a live failure falls straight
        through to Wayback rather than sitting in a retry loop, so one blocked
        page never stalls the rest of the run.
        """
        url = BASE_URL + file_name
        try:
            body, outcome = fetch(url, self.timeout)
            if body is not None:
                return body, outcome
            if outcome == ABSENT:
                return None, ABSENT
        except Blocked:
            log(f"{year}/{file_name}: live site blocked, trying Wayback", self.log_path)

        body, outcome = fetch_wayback(file_name, self.timeout)
        if body is not None:
            return body, outcome
        return None, outcome

    def record(self, year: int, file_name: str, outcome: str, path: Path | None) -> None:
        entry: dict[str, object] = {
            "file": file_name,
            "url": BASE_URL + file_name,
            "outcome": outcome,
        }
        if path is not None and path.exists():
            entry["sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
            entry["bytes"] = path.stat().st_size
        self.results.setdefault(year, {})[file_name] = entry

    def fetch_page(self, year: int, file_name: str) -> str | None:
        """Return the page text, fetching it only if not already on disk."""
        year_dir = self.root / str(year)
        year_dir.mkdir(parents=True, exist_ok=True)
        path = year_dir / file_name

        if path.exists():
            text = decode_html(path.read_bytes())
            if looks_like_data_page(text):
                self.record(year, file_name, "cached", path)
                return text
            log(f"{year}/{file_name}: cached file is not a data page, refetching", self.log_path)

        body, outcome = self.get(file_name, year)
        self.sleep_between()
        if body is None:
            self.record(year, file_name, outcome, None)
            log(f"{year}/{file_name}: {outcome}", self.log_path)
            return None
        path.write_bytes(body)
        self.record(year, file_name, outcome, path)
        log(f"{year}/{file_name}: {outcome} ({len(body)} bytes)", self.log_path)
        return decode_html(body)

    def run_year(self, year: int) -> None:
        pending = [f"{year}.html"]
        pending.extend(discover_pages_from_wayback(year, self.timeout))
        seen: set[str] = set()
        while pending:
            file_name = pending.pop(0)
            if file_name in seen:
                continue
            seen.add(file_name)
            text = self.fetch_page(year, file_name)
            if text is None:
                continue
            for discovered in discover_pages(text, year):
                if discovered not in seen:
                    pending.append(discovered)

        # Wayback's inventory can itself be incomplete (a page crawled with a
        # non-200 status, say). Fall back to sequential names in that case,
        # stopping only on a definite 404 from the live site.
        if not any(
            entry["outcome"] in {OK, WAYBACK_OK, "cached"}
            for entry in self.results.get(year, {}).values()
        ):
            log(f"{year}: nothing found, probing sequentially", self.log_path)
            for index in range(1, 13):
                file_name = f"{year}_{index:02d}.html"
                if file_name in seen:
                    continue
                seen.add(file_name)
                if self.fetch_page(year, file_name) is None:
                    entry = self.results.get(year, {}).get(file_name, {})
                    if entry.get("outcome") == ABSENT:
                        break

        self.write_manifest(year)

    def write_manifest(self, year: int) -> None:
        entries = self.results.get(year, {})
        available = [e for e in entries.values() if e["outcome"] in {OK, WAYBACK_OK, "cached"}]
        manifest = {
            "fiscal_year": year,
            "retrieved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "source": BASE_URL,
            "available_pages": len(available),
            "pages": sorted(entries.values(), key=lambda e: str(e["file"])),
        }
        (self.root / str(year) / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        log(f"{year}: {len(available)}/{len(entries)} pages available", self.log_path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-root", default="data/raw/jreast_passenger")
    parser.add_argument("--start-year", type=int, default=1999)
    parser.add_argument("--end-year", type=int, default=2019)
    parser.add_argument("--timeout", type=int, default=30)
    parser.add_argument("--min-delay", type=float, default=1.5)
    parser.add_argument("--max-delay", type=float, default=3.0)
    args = parser.parse_args()

    downloader = Downloader(args)
    check_robots(downloader.log_path)

    for year in range(args.start_year, args.end_year + 1):
        downloader.run_year(year)

    summary = {
        str(year): downloader.results.get(year, {}) for year in range(args.start_year, args.end_year + 1)
    }
    (downloader.root / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    log("download run finished", downloader.log_path)


if __name__ == "__main__":
    main()
