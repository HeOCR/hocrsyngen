"""Paced, single-leaf acquisition for approved Internet Archive scans."""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
from pathlib import Path
import threading
import time
from urllib.parse import parse_qs, quote, unquote, urljoin, urlsplit

import requests

MAX_SCAN_BYTES = 20_000_000


class ArchiveSource:
    """Two persistent connections at most, with a global pause between GETs."""

    def __init__(self, delay=0.25):
        if delay <= 0:
            raise ValueError("a positive pause is required")
        self.delay = delay
        self.stopped = threading.Event()
        self.refusal = None
        self.guard = threading.Lock()
        self.next_request = 0.0
        self.sessions = threading.local()
        self.archive_routes = {}

    def session(self):
        if not hasattr(self.sessions, "http"):
            self.sessions.http = requests.Session()
            self.sessions.http.headers["User-Agent"] = (
                "HeOCR research dataset builder (https://github.com/HeOCR/hocrsyngen)")
        return self.sessions.http

    def reserve_request(self):
        with self.guard:
            now = time.monotonic()
            wait = max(0, self.next_request - now)
            self.next_request = max(now, self.next_request) + self.delay
        return not self.stopped.wait(wait)

    @staticmethod
    def member(address):
        path = urlsplit(address).path
        archive, delimiter, leaf = path.partition(".zip/")
        return (archive + ".zip", unquote(leaf)) if delimiter else (None, None)

    def remember_route(self, address, redirect):
        archive, leaf = self.member(address)
        parsed = urlsplit(redirect)
        query = parse_qs(parsed.query)
        if (archive and parsed.path == "/view_archive.php" and query.get("file") == [leaf]
                and len(query.get("archive", [])) == 1
                and query["archive"][0].rsplit("/", 1)[-1] == archive.rsplit("/", 1)[-1]
                and (parsed.hostname or "").endswith(".archive.org")):
            with self.guard:
                self.archive_routes[archive] = (parsed.netloc, query["archive"][0])

    def resolved_address(self, address):
        archive, leaf = self.member(address)
        with self.guard:
            route = self.archive_routes.get(archive)
        if route:
            host, archive_path = route
            return (f"https://{host}/view_archive.php?archive={quote(archive_path, safe='/')}"
                    f"&file={quote(leaf, safe='')}")
        return address

    def fetch(self, page, output):
        original = page["scan_url"]
        address = self.resolved_address(original)
        digest = page["scan_sha256"]
        target = output / f'{page["id"]}.jp2'
        if target.is_file():
            with target.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() == digest:
                    return "cached"
            raise ValueError("unverified bytes in the current shard")
        temporary = target.with_suffix(".partial")
        try:
            for _ in range(4):
                parsed = urlsplit(address)
                host = parsed.hostname or ""
                if (parsed.scheme != "https" or not (host == "archive.org" or host.endswith(".archive.org"))
                        or parsed.username is not None or parsed.port not in (None, 443)):
                    return "redirect_refused"
                if not self.reserve_request():
                    return "source_stopped"
                with self.session().get(address, stream=True, allow_redirects=False, timeout=(12, 30)) as response:
                    if response.status_code in (403, 429):
                        self.refusal = f"source_http_{response.status_code}"
                        self.stopped.set()
                        return self.refusal
                    if response.is_redirect:
                        redirected = urljoin(address, response.headers["Location"])
                        if address == original:
                            self.remember_route(original, redirected)
                        address = redirected
                        continue
                    if response.status_code != 200:
                        return f"http_{response.status_code}"
                    size = 0
                    sha = hashlib.sha256()
                    with temporary.open("wb") as sink:
                        for block in response.iter_content(128 * 1024):
                            size += len(block)
                            if size > MAX_SCAN_BYTES:
                                return "oversize"
                            sha.update(block)
                            sink.write(block)
                    if sha.hexdigest() != digest:
                        return "hash_mismatch"
                    temporary.replace(target)
                    return "downloaded"
            return "redirect_limit"
        except requests.RequestException:
            return "request_failed"
        finally:
            temporary.unlink(missing_ok=True)

    def acquire(self, approved, output, workers=2, zip_ranges=False):
        if not 1 <= workers <= 2:
            raise ValueError("the Archive source allows at most two connections")
        output = Path(output)
        output.mkdir(exist_ok=True)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            if zip_ranges:
                from archive_ranges import acquire_group

                groups = defaultdict(list)
                for index, page in enumerate(approved):
                    archive, _ = self.member(page["scan_url"])
                    groups[archive].append((index, page))
                group_lists = list(groups.values())
                if len(group_lists) == 1 and len(approved) >= 16:
                    midpoint = len(approved) // 2
                    group_lists = [group_lists[0][:midpoint], group_lists[0][midpoint:]]
                unordered = pool.map(
                    lambda group: acquire_group(self, [page for _, page in group], output),
                    group_lists,
                )
                result = [None] * len(approved)
                for group, outcomes in zip(group_lists, unordered, strict=True):
                    for (index, _), outcome in zip(group, outcomes, strict=True):
                        result[index] = outcome
                return result
            return list(pool.map(lambda page: self.fetch(page, output), approved))
