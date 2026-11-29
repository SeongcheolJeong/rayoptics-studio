"""Cache the specific public Optical Bench prescriptions already indexed by Studio."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlparse
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser

AGENT = "RayOpticsStudio"
HOST = "www.photonstophotos.net"
DIRECTORY = "/GeneralTopics/Lenses/OpticalBench/Data/"


def write_file(path, payload):
    temporary = path.with_name(path.name + ".part")
    temporary.write_bytes(payload)
    os.replace(temporary, path)


def collect(catalog, cache):
    cache.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(catalog.resolve().as_uri() + "?mode=ro", uri=True) as db:
        urls = {
            s["sourceUrl"]
            for row in db.execute("SELECT data FROM refs")
            for s in json.loads(row[0])
            if s["sourceKind"] == "p2p-index"
        }
    robots = RobotFileParser(f"https://{HOST}/robots.txt")
    robots.read()
    interval = max(0.6, robots.crawl_delay(AGENT) or 0)
    rate = robots.request_rate(AGENT)
    if rate:
        interval = max(interval, rate.seconds / rate.requests)
    lock = threading.Lock()
    next_start = 0.0

    def wait_slot():
        nonlocal next_start
        with lock:
            time.sleep(max(0.0, next_start - time.monotonic()))
            next_start = time.monotonic() + interval

    def fetch(url):
        nonlocal next_start
        p = urlparse(url)
        name = unquote(p.path.rsplit("/", 1)[-1])
        if (
            p.scheme != "https"
            or p.netloc != HOST
            or p.path != DIRECTORY + name
            or not name.lower().endswith(".txt")
            or Path(name).name != name
            or not robots.can_fetch(AGENT, url)
        ):
            return {"url": url, "status": "outside-fetch-scope"}
        target = cache / name
        receipt = target.with_suffix(".source.json")
        if target.is_file() and receipt.is_file():
            old = json.loads(receipt.read_text())
            if (
                old.get("url") == url
                and old["sha256"] == hashlib.sha256(target.read_bytes()).hexdigest()
            ):
                return old
        for attempt in range(3):
            wait_slot()
            try:
                with urlopen(Request(url, headers={"User-Agent": AGENT}), timeout=25) as r:
                    if r.status != 200 or urlparse(r.url).netloc != HOST:
                        raise ValueError("Unexpected source response")
                    content = r.read(1_000_001)
                if len(content) > 1_000_000 or b"[lens data]" not in content.lower():
                    raise ValueError("Response lacks a bounded Optical Bench prescription")
                info = dict(
                    url=url,
                    status="cached",
                    file=name,
                    sha256=hashlib.sha256(content).hexdigest(),
                    retrievedAt=datetime.now(UTC).isoformat(),
                    bytes=len(content),
                )
                write_file(target, content)
                write_file(receipt, json.dumps(info).encode())
                return info
            except HTTPError as exc:
                error = f"HTTP {exc.code}"
                if exc.code not in (408, 429, 500, 502, 503, 504):
                    break
                with lock:
                    retry = exc.headers.get("Retry-After", "")
                    delay = int(retry) if retry.isdigit() else 5 * (attempt + 1)
                    next_start = max(next_start, time.monotonic() + delay)
            except (OSError, URLError, ValueError) as exc:
                error = str(exc)
                if isinstance(exc, ValueError):
                    break
        return dict(url=url, status="unavailable", reason=error)

    with ThreadPoolExecutor(max_workers=3) as pool:
        entries = []
        for index, item in enumerate(pool.map(fetch, sorted(urls)), 1):
            entries.append(item)
            if index % 100 == 0:
                print(f"{index}/{len(urls)} indexed sources checked", flush=True)
    write_file(cache / "manifest.json", json.dumps(entries, indent=2, ensure_ascii=False).encode())
    print(
        "Indexed sources",
        len(entries),
        "ready",
        sum(e["status"] == "cached" for e in entries),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--catalog",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "backend/app/data/patents.sqlite3",
    )
    parser.add_argument(
        "--cache", type=Path, default=Path.home() / ".rayoptics-studio/patent-source-cache"
    )
    args = parser.parse_args()
    collect(args.catalog, args.cache)
