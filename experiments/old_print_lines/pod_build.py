"""Stage gate-approved public-domain leaves and composites for detached R2 return."""

from __future__ import annotations

import argparse
from collections import Counter
import io
import json
from pathlib import Path
import shutil
import tarfile
import time

import cv2
from PIL import Image, ImageDraw

from acquire import ArchiveSource
from build import rows, select
from metadata import native_page
from shards import batches, make_shard, sha_file, write_index
from synthesize import SEED, extract_bank, generate, manifest


def descriptor(path, root):
    return {"path": path.relative_to(root).as_posix(), "sha256": sha_file(path),
            "bytes": path.stat().st_size}


def build_real(args):
    approved = select(list(rows(args.approved)), 300)
    if len({page["id"] for page in approved}) != len(approved) or not all(
        native_page({"scan_url": page["scan_url"], "scan_digest": page["scan_sha256"]})
        and page["image_licence_basis"] == "pd_il" and len(page["gate_input_sha256"]) == 64
        for page in approved
    ):
        raise ValueError("expected unique, gated, public-domain native leaves")
    train_books = {page["book"] for page in approved if page["split"] == "train"}
    dev = [page for page in approved if page["split"] == "dev"]
    if len(dev) != 300 or train_books.intersection(page["book"] for page in dev):
        raise ValueError("development must contain 300 book-disjoint pages")

    source = ArchiveSource(delay=0.25)
    directory = args.output / "real"
    directory.mkdir(parents=True)
    args.scratch.mkdir(parents=True)
    counts, records = Counter(), []
    state = "complete"
    deadline = time.monotonic() + args.acquire_minutes * 60
    train_order = json.loads(args.training_order.read_text())
    for split, number, batch in batches(approved, 96, True, train_order):
        if time.monotonic() >= deadline:
            state = "time_limit"
            break
        stem = f"{split}-{number:04d}"
        raw = args.scratch / stem
        outcomes = source.acquire(batch, raw, workers=2, zip_ranges=True)
        path = directory / f"{stem}.tar"
        summary = make_shard(batch, raw, path, outcomes, jobs=args.jobs)
        shutil.rmtree(raw)
        counts.update(summary["counts"])
        if summary["page_ids"]:
            records.append({**descriptor(path, args.output), **summary})
        else:
            path.unlink()
        print(stem, len(summary["page_ids"]), "total", counts["pages"], flush=True)
        if source.stopped.is_set() or any(key.startswith("source_http_") for key in summary["counts"]):
            state = "source_refused"
            break
    if state == "complete" and counts["pages"] != len(approved):
        state = "incomplete_sources"
    write_index(directory / "index.json", counts, records, state)


def draw_gallery(shards, output):
    chosen = Counter()
    gallery = Image.new("RGB", (1600, 1120), "white")
    labels = ImageDraw.Draw(gallery)
    index = 0
    for shard in shards:
        with tarfile.open(shard) as archive:
            for page in manifest(archive):
                layout = page["layout"]
                if chosen[layout] == 4:
                    continue
                with Image.open(io.BytesIO(archive.extractfile(page["image"]).read())) as image:
                    image.thumbnail((307, 253))
                    x, y = index % 5 * 320, index // 5 * 280
                    gallery.paste(image, (x + (320 - image.width) // 2, y))
                    labels.text((x + 6, y + 255), f'{layout}  {page["id"]}', fill="black")
                chosen[layout] += 1
                index += 1
    if sorted(chosen.values()) != [4] * 5:
        raise ValueError("expected four review pages per layout")
    gallery.save(output, quality=94)


def build_synthetic(args):
    origin = args.output / "real/train-0000.tar"
    if not origin.exists():
        return
    directory = args.output / "synthetic"
    directory.mkdir()
    bank = directory / "line-bank.tar"
    lines = extract_bank([origin], bank, 5, SEED)
    if lines < 120:
        raise ValueError("too few approved training lines for synthesis")
    priors = json.loads(args.priors.read_text())
    entries = []
    paths = []
    for start in range(0, 1000, 50):
        path = directory / f"pages-{start:04d}.tar"
        generate(bank, path, start, 50, SEED, priors)
        paths.append(path)
        entries.append({**descriptor(path, args.output), "start": start, "pages": 50})
    index = {"root_seed": SEED, "layout_priors": priors, "source": descriptor(origin, args.output),
             "line_bank": {**descriptor(bank, args.output), "lines": lines}, "shards": entries}
    (directory / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    draw_gallery(paths, args.output / "synthetic-review.jpg")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approved", type=Path)
    parser.add_argument("training_order", type=Path)
    parser.add_argument("priors", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("scratch", type=Path)
    parser.add_argument("--jobs", type=int, choices=range(1, 17), default=1)
    parser.add_argument("--acquire-minutes", type=float, default=300)
    args = parser.parse_args()
    cv2.setNumThreads(1)
    build_real(args)
    build_synthetic(args)


if __name__ == "__main__":
    main()
