"""Build gated page annotations from public-domain, hash-pinned native scans."""

from __future__ import annotations

import argparse
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

import cv2
import numpy as np
from PIL import Image
import requests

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


def annotate(gray, lines):
    height = line_scale(lines)
    ink = foreground(gray, height)
    known = np.zeros_like(gray)
    for line in lines:
        x0, y0, x1, y1 = line["bbox"]
        if not (0 <= x0 < x1 <= gray.shape[1] and 0 <= y0 < y1 <= gray.shape[0]):
            raise ValueError("source box falls outside the pinned page")
        if not ink[y0:y1, x0:x1].any():
            raise ValueError("source box contains no detectable ink")
        known[y0:y1, x0:x1] = 1
        line["polygon"] = [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]
    # Mark a neighborhood around all unassigned ink. Preserve known interiors.
    # An omitted line or note is therefore not treated as background by the loss.
    unassigned = ink & (1 - known)
    kernel = cv2.getStructuringElement(
        cv2.MORPH_RECT, (max(3, round(2 * height)), max(3, round(height))))
    invalid = cv2.dilate(unassigned, kernel) & (1 - known)
    coverage = 1 - int(unassigned.sum()) / int(ink.sum())
    return invalid * 255, coverage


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


def fetch(approved, out, workers, limit_dev, limit_train):
    cv2.setNumThreads(1)
    out.mkdir()
    pages = select(list(rows(approved)), dev_pages=300)
    if limit_dev is not None or limit_train is not None:
        for split, limit in (("dev", limit_dev), ("train", limit_train)):
            bucket = [page for page in pages if page["split"] == split]
            bucket.sort(key=lambda page: hashlib.sha256(page["id"].encode()).digest())
            if limit is not None:
                representatives = {}
                for page in bucket:
                    representatives.setdefault(tuple(page["parts"]), page["id"])
                priority = list(dict.fromkeys([*representatives.values(), *(page["id"] for page in bucket)]))
                keep = set(priority[:limit])
            else:
                keep = {page["id"] for page in bucket}
            pages = [page for page in pages if page["split"] != split or page["id"] in keep]
    for split in ("train", "dev"):
        (out / split / "pages").mkdir(parents=True)
        (out / split / "ignore").mkdir()
    counts = Counter()
    with ThreadPoolExecutor(max_workers=workers) as pool, \
            (out / "pages.jsonl").open("x", encoding="utf-8") as manifest:
        for page, problem in pool.map(lambda p: materialize(p, out), pages):
            if problem:
                counts[problem] += 1
                continue
            counts[page["split"]] += 1
            write_row(manifest, page)
    print(json.dumps(counts, sort_keys=True))


def materialize(page, out):
    path = page["scan_url"]
    if not native_page({"scan_url": path, "scan_digest": page["scan_sha256"]}):
        raise ValueError("expected hash-pinned native JP2")
    try:
        with requests.get(path, stream=True, timeout=(15, 45)) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_content(1024 * 128):
                data.extend(chunk)
                if len(data) > 20_000_000:
                    return None, "oversize"
        if hashlib.sha256(data).hexdigest() != page["scan_sha256"]:
            return None, "scan_hash_mismatch"
        gray = np.array(Image.open(io.BytesIO(data)).convert("L"))
    except (requests.RequestException, OSError):
        return None, "scan_unavailable"
    try:
        invalid, coverage = annotate(gray, page["lines"])
    except ValueError:
        return None, "annotation_invalid"
    if coverage < 0.12 or len(page["lines"]) < 5:
        return None, "insufficient_coverage"
    split, page_id = page["split"], page["id"]
    page["image"] = f"{split}/pages/{page_id}.jp2"
    page["ignore_mask"] = f"{split}/ignore/{page_id}.png"
    (out / page["image"]).write_bytes(data)
    Image.fromarray(invalid).convert("1").save(out / page["ignore_mask"])
    page["width"], page["height"] = gray.shape[1], gray.shape[0]
    page["unassigned_ink_fraction"] = round(1 - coverage, 6)
    page["source_revision"] = REVISION
    page["polygon_kind"] = "source_box"
    return page, None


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
    build = commands.add_parser("fetch")
    build.add_argument("approved", type=Path)
    build.add_argument("out", type=Path)
    build.add_argument("--workers", type=int, default=6)
    build.add_argument("--limit-dev", type=int)
    build.add_argument("--limit-train", type=int)
    args = parser.parse_args()
    if args.command == "prepare":
        args.work.mkdir(parents=True, exist_ok=True)
        prepare(args.metadata, args.work)
    elif args.command == "gate":
        run_gate(args.work, args.script, args.timeout)
    else:
        fetch(args.approved, args.out, args.workers, args.limit_dev, args.limit_train)


if __name__ == "__main__":
    main()
