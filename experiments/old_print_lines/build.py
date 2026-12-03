"""Build gated page annotations from public-domain, hash-pinned native scans."""

from __future__ import annotations

import argparse
from collections import defaultdict, Counter
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

import cv2
import numpy as np

from metadata import native_page, region, REVISION

REGION_ORDER = ("gemara", "rashi", "rashbam", "tosafot")


def rows(path):
    with path.open(encoding="utf-8") as source:
        for line in source:
            yield json.loads(line)


def write_row(sink, value):
    sink.write(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n")


def order_number(row):
    return int(row["id"].rsplit("/l", 1)[1])


def ordinal_aliases(book, leaf):
    return [
        {"id": f"locator-{index}", "text": "", "source": {
            "source_id": book, "leaf_1based": ordinal,
            "page_id": f"{book}{separator}p{ordinal:04d}",
        }}
        for index, (ordinal, separator) in enumerate(
            (n, s) for n in (leaf, leaf + 1) for s in ("__", ":") if n > 0)
    ]


def candidate_files(metadata):
    for path in sorted(metadata.glob("*.jsonl")):
        yield from rows(path)


def prepare(metadata, work):
    pages = defaultdict(list)
    for row in candidate_files(metadata):
        if row.get("image_licence_basis") == "pd_il" and native_page(row):
            pages[row["scan_url"]].append(row)
    with (work / "candidates.jsonl").open("x", encoding="utf-8") as out, \
            (work / "units.jsonl").open("x", encoding="utf-8") as gate:
        for address, lines in sorted(pages.items()):
            pins = {(row["scan_digest"], row["scan_page"]) for row in lines}
            if len(pins) != 1:
                raise ValueError("inconsistent scan digest or leaf")
            sha256, leaf = pins.pop()
            book = urlsplit(address).path.split("/")[2]
            page_id = f"oldprint-{hashlib.sha256(address.encode()).hexdigest()[:24]}"
            exact = {}
            for row in sorted(lines, key=lambda r: (r["part"] != "p6", r["id"])):
                bbox = row["bbox"]
                if len(bbox) != 4 or not (0 <= bbox[0] < bbox[2] and 0 <= bbox[1] < bbox[3]):
                    raise ValueError("invalid source box")
                exact.setdefault(tuple(bbox), row)
            def reading_key(row):
                role = region(row, row["part"])
                priority = REGION_ORDER.index(role) if role in REGION_ORDER else len(REGION_ORDER)
                return priority, role, row["source_id"], order_number(row), row["id"]

            ordered = sorted(exact.values(), key=reading_key)
            page = {
                "id": page_id, "book": book, "leaf": leaf, "scan_url": address,
                "scan_sha256": sha256, "image_licence_basis": "pd_il",
                "parts": sorted({row["part"] for row in lines}),
                "lines": [{"id": row["id"], "bbox": row["bbox"], "region": region(row, row["part"]),
                           "reading_order": index,
                           "marked_text": bool(re.search(r"[\u0591-\u05bd\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7]", row["text"]))}
                          for index, row in enumerate(ordered)],
            }
            # The overall order groups independent streams in a documented convention.
            seen = Counter()
            for line in page["lines"]:
                line["reading_order_in_region"] = seen[line["region"]]
                seen[line["region"]] += 1
            write_row(out, page)
            write_row(gate, {
                "id": page_id,
                "source": {"source_id": book, "ia_identifier": book, "scan_url": address,
                           "leaf_1based": leaf + 1},
                "pins": {"source_image_sha256": sha256},
                "lines": ordinal_aliases(book, leaf) + [
                    {"id": row["id"], "text": row["text"], "item_id": row["id"],
                     "source": {"source_id": row["source_id"], "transcription_id": row["transcription_id"]},
                     "pins": {"crop_sha256": row["image_sha256"]}}
                    for row in lines],
            })
    print(f"{len(pages)} native page candidates")


def run_gate(work, script, limit=None):
    """Consume only the gate's ID decisions, and require a decision for every unit."""
    gate_output = work / "gate"
    ids = {row["id"] for row in rows(work / "units.jsonl")}
    command = [sys.executable, "-I", "-B", str(script.resolve()), "lines",
               str((work / "units.jsonl").resolve()), str(gate_output.resolve())]
    subprocess.run(command, check=True, stdout=subprocess.DEVNULL, timeout=limit)
    keep = {row["id"] for row in rows(gate_output / "train/keep.jsonl")}
    drop = {row["id"] for row in rows(gate_output / "train/drop.jsonl")}
    if keep & drop or keep | drop != ids:
        raise ValueError("gate decision does not partition candidates")
    revision = subprocess.check_output(
        ["git", "-C", str(script.resolve().parent), "rev-parse", "HEAD"], text=True).strip()
    with (work / "units.jsonl").open("rb") as units:
        units_sha256 = hashlib.file_digest(units, "sha256").hexdigest()
    with (work / "approved.jsonl").open("x", encoding="utf-8") as output:
        for row in rows(work / "candidates.jsonl"):
            if row["id"] in keep:
                write_row(output, {**row, "gate_revision": revision, "gate_input_sha256": units_sha256})
    print(f"Gate kept {len(keep)} and dropped {len(drop)} candidates")


def foreground(gray, height):
    width = max(15, round(height * 2) // 2 * 2 + 1)
    foreground = 1 - cv2.adaptiveThreshold(
        gray, 1, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, width, 15)
    return foreground


def line_scale(lines):
    return float(np.median([line["bbox"][3] - line["bbox"][1] for line in lines]))


def select(approved, dev_pages):
    by_book = defaultdict(list)
    for page in approved:
        by_book[page["book"]].append(page)
    # Prefer the smallest combination of whole books closest to the development target.
    state = {0: ()}
    for book, pages in sorted(by_book.items()):
        for count, books in list(state.items()):
            state.setdefault(count + len(pages), books + (book,))
    eligible = [n for n in state if 0 < n < len(approved)]
    count = min(eligible, key=lambda n: (abs(n - dev_pages), n))
    dev = set(state[count])
    for page in approved:
        page["split"] = "dev" if page["book"] in dev else "train"
    return approved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("prepare")
    scan.add_argument("metadata", type=Path)
    scan.add_argument("work", type=Path)
    gate = commands.add_parser("gate")
    gate.add_argument("work", type=Path)
    gate.add_argument("script", type=Path)
    gate.add_argument("--timeout", type=int, default=590)
    args = parser.parse_args()
    if args.command == "prepare":
        args.work.mkdir(parents=True, exist_ok=True)
        prepare(args.metadata, args.work)
    else:
        run_gate(args.work, args.script, args.timeout)


if __name__ == "__main__":
    main()
