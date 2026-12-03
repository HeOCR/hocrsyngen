"""Compare the ordinary detector crop and an ink-valley cut on development pages."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
import hashlib
import io
import json
from pathlib import Path
import tarfile

import cv2
import numpy as np
from PIL import Image

from build import foreground, line_scale
from heocr.ocr import pieces
from ink_padding import InkPadding
from measure import crop_polygons, page_kind, score
from synthesize import manifest


def inputs(shards):
    for shard in shards:
        with tarfile.open(shard) as archive:
            for page in manifest(archive):
                if page["split"] == "dev" and page["kind"] != "complete_region":
                    with archive.extractfile(page["image"]) as image:
                        yield page, image.read()


def init(models, mark_truth):
    global detectors, marks
    cv2.setNumThreads(1)
    detectors = [(path.stem, pieces.Detector(path, digest, threads=1)) for path, digest in models]
    marks = mark_truth


def measure(item):
    page, data = item
    image = Image.open(io.BytesIO(data)).convert("L")
    ink = foreground(np.array(image), line_scale(page["lines"]))
    points = {(page["id"], line["id"]): marks.get((page["id"], line["id"]), ()) or [
        point for mark in line.get("marks", ()) for point in mark["points"]] for line in page["lines"]}
    result = {}
    for group, detector in detectors:
        detections = detector.find(image)
        baseline = list(crop_polygons(detections))
        pad = InkPadding(image, detections)
        padded = [pad.cut(index).polygon for index in range(len(detections))]
        result[group] = {"untouched": score(ink, page, baseline, points),
                         "ink_padding": score(ink, page, padded, points)}
    return page.get("layout", page_kind(page)), result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("out", type=Path)
    cli.add_argument("--onnx", type=Path, nargs="+", required=True)
    cli.add_argument("--shards", type=Path, nargs="+", required=True)
    cli.add_argument("--mark-points", type=Path)
    cli.add_argument("--jobs", type=int, choices=range(1, 4), default=1)
    args = cli.parse_args()
    pins = [(path, hashlib.sha256(path.read_bytes()).hexdigest()) for path in args.onnx]
    mark_truth = {}
    if args.mark_points:
        for row in json.loads(args.mark_points.read_text()):
            mark_truth[(row["page_id"], row["line_id"])] = row["points"]
    if args.jobs == 1:
        init(pins, mark_truth)
    pool = (ProcessPoolExecutor(args.jobs, initializer=init, initargs=(pins, mark_truth))
            if args.jobs > 1 else nullcontext())
    totals = defaultdict(lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(Counter))))
    pages = Counter()
    with pool as workers:
        work = inputs(args.shards)
        results = workers.map(measure, work, chunksize=1) if workers else map(measure, work)
        for kind, result in results:
            pages[kind] += 1
            for model, comparison in result.items():
                for arm, counts in comparison.items():
                    for region, numbers in counts.items():
                        totals[model][arm]["all"][region].update(numbers)
                        totals[model][arm][kind][region].update(numbers)
            if sum(pages.values()) % 25 == 0:
                print(f"Measured {sum(pages.values())} development pages", flush=True)
    args.out.write_text(json.dumps({"pages": pages, "models": dict((p.stem, d) for p, d in pins),
                                    "padding_strategy": "detached_ink_guard", "counts": totals},
                                   indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
