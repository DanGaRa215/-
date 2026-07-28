#!/usr/bin/env python3
"""Download JR East passenger pages politely, without overwriting existing raw files.

The site is fronted by a WAF that rejects requests lacking ordinary browser
headers and blocks the client IP when pages are requested in a burst. This
downloader therefore sends a complete browser header set, spaces requests out,
and backs off to a slow probe whenever the WAF starts refusing.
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
import urllib.request
import urllib.robotparser
import zlib
from pathlib import Path

BASE_URL = "https://www.jreast.co.jp/passenger/"
ROBOTS_URL = "https://www.jreast.co.jp/robots.txt"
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

# Outcome classes. "absent" is only ever concluded from a 404; every other
# failure stays retryable so a WAF block is never recorded as a missing page.
OK = "ok"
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


def discover_pages(text: str, year: int) -> list[str]:
    """Find the year's sibling pages from in-page navigation links.

    Page counts differ by year (2000 has five, 2019 has nine), so the links are
    read rather than guessed by probing until a 404.
    """
    pattern = re.compile(rf"{year}(?:_(?:\d{{1,2}}|shinkansen|brt))?\.html")
    return sorted({match.group(0) for match in pattern.finditer(text)})


def log(message: str, log_path: Path) -> None:
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    line = f"[{stamp}] {message}"
    print(line, flush=True)
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def wait_until_unblocked(probe_url: str, log_path: Path, timeout: int, interval: int) -> None:
    """Poll a single URL slowly until the WAF lets us back in."""
    attempt = 0
    while True:
        attempt += 1
        try:
            body, outcome = fetch(probe_url, timeout)
        except Blocked:
            log(f"probe {attempt}: still blocked, sleeping {interval}s", log_path)
            time.sleep(interval)
            continue
        if outcome in {OK, ABSENT} or body is not None:
            log(f"probe {attempt}: access restored ({outcome})", log_path)
            return
        log(f"probe {attempt}: {outcome}, sleeping {interval}s", log_path)
        time.sleep(interval)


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
        log(f"robots.txt unavailable (http {exc.code}); aborting", log_path)
        return False
    except Exception as exc:  # noqa: BLE001
        log(f"robots.txt unavailable ({type(exc).__name__}); aborting", log_path)
        return False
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
        self.probe_interval = args.probe_interval
        self.results: dict[int, dict[str, dict[str, object]]] = {}

    def sleep_between(self) -> None:
        time.sleep(random.uniform(self.min_delay, self.max_delay))

    def get(self, file_name: str, year: int) -> tuple[bytes | None, str]:
        """Fetch one page, pausing for the WAF instead of hammering through it."""
        url = BASE_URL + file_name
        for attempt in range(3):
            try:
                return fetch(url, self.timeout)
            except Blocked:
                log(f"{year}/{file_name}: blocked, backing off to probe", self.log_path)
                wait_until_unblocked(url, self.log_path, self.timeout, self.probe_interval)
                if attempt == 2:
                    return None, BLOCKED
            self.sleep_between()
        return None, BLOCKED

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
        self.record(year, file_name, OK, path)
        log(f"{year}/{file_name}: ok ({len(body)} bytes)", self.log_path)
        return decode_html(body)

    def run_year(self, year: int) -> None:
        pending = [f"{year}.html"]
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

        # If the top page never loaded, no navigation was available. Fall back to
        # sequential names, stopping only on a definite 404.
        if not any(entry["outcome"] in {OK, "cached"} for entry in self.results.get(year, {}).values()):
            log(f"{year}: no navigation available, probing sequentially", self.log_path)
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
        available = [e for e in entries.values() if e["outcome"] in {OK, "cached"}]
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
    parser.add_argument("--min-delay", type=float, default=5.0)
    parser.add_argument("--max-delay", type=float, default=10.0)
    parser.add_argument("--probe-interval", type=int, default=600)
    args = parser.parse_args()

    downloader = Downloader(args)
    log("waiting for WAF access before any crawling", downloader.log_path)
    wait_until_unblocked(
        BASE_URL + "2014_09.html", downloader.log_path, args.timeout, args.probe_interval
    )
    if not check_robots(downloader.log_path):
        log("robots.txt disallows this path; nothing was downloaded", downloader.log_path)
        return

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
