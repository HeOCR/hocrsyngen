"""Order remaining already-approved training pages by actual ZIP member adjacency."""

from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import struct

import requests

from acquire import ArchiveSource
from archive_ranges import RemoteZip, RangeUnavailable
from build import rows, select
from shards import across_books


def ordered(approved, initial, source):
    train = list(across_books(p for p in approved if p["split"] == "train"))[initial:]
    grouped = defaultdict(list)
    for page in train:
        address, name = source.member(page["scan_url"])
        grouped[address or ""].append((page, name))

    def group(items):
        archive, pages = items
        if not archive:
            return [page["id"] for page, _ in pages]
        try:
            entries = RemoteZip(source, f"https://archive.org{archive}").directory()
        except (RangeUnavailable, requests.RequestException, UnicodeError, struct.error):
            return [page["id"] for page, _ in pages]
        positions = {item.name: item.offset for item in entries}
        return [page["id"] for page, _ in sorted(
            pages, key=lambda pair: (positions.get(pair[1], float("inf")), pair[0]["id"]))]

    with ThreadPoolExecutor(max_workers=2) as pool:
        return [ident for archive in pool.map(group, sorted(grouped.items())) for ident in archive]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("approved", type=Path)
    cli.add_argument("output", type=Path)
    cli.add_argument("--initial-pages", type=int, default=96)
    cli.add_argument("--stop-file", type=Path, required=True)
    args = cli.parse_args()
    source = ArchiveSource()
    approved = select(list(rows(args.approved)), 300)
    order = ordered(approved, args.initial_pages, source)
    if source.refusal:
        args.stop_file.write_text(source.refusal)
        raise SystemExit("Archive declined a request; acquisition stays stopped")
    args.output.write_text(json.dumps(order) + "\n")
    print(f"Ordered {len(order)} already-approved train leaves")


if __name__ == "__main__":
    main()
