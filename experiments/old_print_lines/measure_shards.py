"""Measure the normal HeOCR line geometry on published or local development shards."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
from statistics import median
import tarfile
import threading
import time

import cv2
import numpy as np
from PIL import Image

from build import foreground, line_scale
from heocr.models import PHOTO_DETECTOR
from heocr.ocr import pieces
from heocr.ocr.tesseract import Tesseract
from measure import page_kind, photo_crops, rectangle, score
from shards import PrivateHub
from synthesize import manifest


def process(shard, detect, jobs):
    def unpack(archive):
        for page in manifest(archive):
            if page["split"] != "dev" or page["kind"] == "complete_region":
                continue
            with archive.extractfile(page["image"]) as image:
                yield page, image.read()

    with tarfile.open(shard) as archive:
        if jobs == 1:
            yield from map(detect, unpack(archive))
        else:
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                yield from pool.map(detect, unpack(archive))


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--onnx", type=Path, required=True)
    cli.add_argument("--onnx-sha256", default=PHOTO_DETECTOR.sha256,
                     help="verify this exact detector pin when comparing a new checkpoint")
    cli.add_argument("--output", type=Path, required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--local", nargs="+", type=Path)
    mode.add_argument("--real-index", type=Path)
    mode.add_argument("--synthetic-index", type=Path)
    cli.add_argument("--repo")
    cli.add_argument("--expected-dev-shards", type=int)
    cli.add_argument("--jobs", type=int, choices=range(1, 4), default=1,
                     help="parallel detector workers, each with one Tesseract child")
    args = cli.parse_args()
    cv2.setNumThreads(1)
    tess = Tesseract.find(model="heocr_modern_measured", psm=3)
    local = threading.local()

    def detect(item):
        page, data = item
        if not hasattr(local, "photo"):
            local.photo = pieces.Detector(args.onnx, args.onnx_sha256, threads=1)
        image = Image.open(io.BytesIO(data)).convert("L")
        ink = foreground(np.asarray(image), line_scale(page["lines"]))
        predictions = {
            "tesseract": [rectangle(line.bbox) for line in tess.recognize(image).lines],
            "ppocrv5_mobile": list(photo_crops(local.photo, image)),
        }
        marks = {(page["id"], line["id"]): [
            point for mark in line.get("marks", []) for point in mark["points"]]
            for line in page["lines"]}
        return page, {engine: score(ink, page, polygons, marks) for engine, polygons in predictions.items()}

    counts = defaultdict(lambda: defaultdict(lambda: defaultdict(Counter)))
    coverage = []
    page_counts = Counter()
    measured = set()
    verified_shards = []

    def fold(path):
        for page, totals in process(path, detect, args.jobs):
            if page["id"] in measured:
                raise ValueError("development page measured twice")
            measured.add(page["id"])
            layout = page["layout"] if page["kind"] == "synthetic_page" else page_kind(page)
            page_counts[layout] += 1
            if page.get("unassigned_ink_fraction") is not None:
                coverage.append(page["unassigned_ink_fraction"])
            for engine, by_region in totals.items():
                for region, count in by_region.items():
                    counts[engine][layout][region].update(count)
                    counts[engine]["all"][region].update(count)

    if args.local:
        for path in args.local:
            fold(path)
    else:
        hub = PrivateHub(args.repo, os.environ["HF_TOKEN"])
        synthetic = args.synthetic_index is not None
        index_path = args.synthetic_index if synthetic else args.real_index
        target_count = args.expected_dev_shards or (20 if synthetic else 4)
        while len(verified_shards) < target_count:
            if not index_path.exists():
                time.sleep(8)
                continue
            index = json.loads(index_path.read_text())
            for shard in index["shards"]:
                known = "/pages-" if synthetic else "/dev-"
                if known not in shard["path"] or shard["path"] in verified_shards:
                    continue
                path = args.output.parent / Path(shard["path"]).name
                with path.open("wb") as destination:
                    digest = hub.download(shard["path"], shard["revision"], destination)
                if digest != shard["sha256"]:
                    raise ValueError("development shard changed")
                fold(path)
                path.unlink()
                verified_shards.append(shard["path"])
                print(f"Measured {len(measured)} development pages", flush=True)
            if not synthetic and index.get("state") in ("complete", "source_refused"):
                break
            if len(verified_shards) < target_count:
                time.sleep(8)

    if not measured:
        raise ValueError("no development pages")
    result = {"scope": "internal development only",
              "pages": len(measured), "pages_by_layout": dict(page_counts),
              "measured_shards": verified_shards,
              "median_unassigned_ink_fraction": median(coverage) if coverage else None,
              "tesseract": tess.provenance(), "ppocrv5_mobile_sha256": args.onnx_sha256,
              "counts": counts}
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
