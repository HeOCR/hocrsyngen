"""Measure the same pinned line reader behind four development crop routes."""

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
import unicodedata

import cv2
import numpy as np
from PIL import Image
from rapidfuzz.distance import Levenshtein

from build import foreground, line_scale
from heocr.models import PHOTO_DETECTOR
from heocr.ocr import pieces
from heocr.ocr.crnn import CrnnReader
from heocr.ocr.tesseract import Tesseract
from ink_padding import InkPadding
from leaf_catalog import parquet_rows
from measure import bounds, contained, crop_polygons, intersects, rectangle
from synthesize import manifest


def letters_and_points(text):
    letters, points = [], []
    unattached = 0
    for char in unicodedata.normalize("NFD", text):
        if "\u05d0" <= char <= "\u05ea":
            letters.append(char)
            points.append(Counter())
        elif char in "\u05bf\u05c1\u05c2\u05c4\u05c5\u05c7" or "\u05b0" <= char <= "\u05bd":
            if points:
                points[-1][char] += 1
            else:
                unattached += 1
    return letters, points, unattached


def errors(truth, hypothesis):
    ref, wanted, dangling_ref = letters_and_points(truth)
    hyp, got, dangling_hyp = letters_and_points(hypothesis)
    edits = Levenshtein.editops(ref, hyp)
    ref_points = sum(group.total() for group in wanted) + dangling_ref
    point_errors = dangling_ref + dangling_hyp
    for operation in edits.as_opcodes():
        kind, start_a, end_a, start_b, end_b = operation
        if kind == "equal":
            for a, b in zip(wanted[start_a:end_a], got[start_b:end_b], strict=True):
                point_errors += (a - b).total() + (b - a).total()
        else:
            point_errors += sum(group.total() for group in wanted[start_a:end_a])
            point_errors += sum(group.total() for group in got[start_b:end_b])
    return Counter(ref_letters=len(ref), letter_errors=len(edits), ref_points=ref_points,
                   point_errors=point_errors)


def associate(ink, lines, polygons):
    labelled = []
    for line in lines:
        left, top, right, bottom = line["bbox"]
        labelled.append(int(np.count_nonzero(ink[top:bottom, left:right])))
    candidates = []
    for crop_index, polygon in enumerate(polygons):
        crop_box = bounds(polygon)
        for line_index, line in enumerate(lines):
            box = line["bbox"]
            if labelled[line_index] and intersects(crop_box, box):
                hit = contained(ink, box, polygon) / labelled[line_index]
                if hit >= 0.5:
                    candidates.append((-hit, crop_index, line_index))
    found, seen = {}, set()
    for _, crop, line in sorted(candidates):
        if crop not in seen and line not in found:
            found[line] = crop
            seen.add(crop)
    return found


def process_arm(image, ink, lines, polygons, render):
    matches = associate(ink, lines, polygons)
    outputs = reader.recognize_many([render(i) for i in matches.values()])
    results = dict(zip(matches, outputs, strict=True))
    counts = Counter(reference_lines=len(lines), assigned_lines=len(matches),
                     reader_rejections=sum(output is None for output in outputs))
    for index, line in enumerate(lines):
        counts.update(errors(references[line["id"]], results.get(index) or ""))
    return counts


def init(refs, reader_pin, models):
    global references, reader, tesseract, detectors
    cv2.setNumThreads(1)
    references = refs
    reader = CrnnReader(*reader_pin)
    tesseract = Tesseract.find(model="heocr_modern_measured", psm=3)
    detectors = [(path.stem, pieces.Detector(path, digest, threads=1)) for path, digest in models]


def measure(item):
    page, data = item
    image = Image.open(io.BytesIO(data)).convert("L")
    lines = [line for line in page["lines"] if line["id"] in references]
    ink = foreground(np.array(image), line_scale(lines))
    boxes = [line.bbox for line in tesseract.recognize(image).lines]
    results = {"tesseract_lines": process_arm(image, ink, lines, [rectangle(box) for box in boxes],
                                               lambda index: image.crop(boxes[index]))}
    for name, detector in detectors:
        detections = detector.find(image)
        if name == PHOTO_DETECTOR.name:
            results["untouched_detector"] = process_arm(
                image, ink, lines, list(crop_polygons(detections)),
                lambda index: pieces.cut(image, detections[index], near=pieces._near(detections, index))[0])
            name = "detector_with_padding"
        ink_cut = InkPadding(image, detections)
        padded = [ink_cut.cut(i, render=True) for i in range(len(detections))]
        results[name] = process_arm(image, ink, lines, [cut.polygon for cut in padded],
                                    lambda index: padded[index].image)
    return page["book"], page.get("layout", "vilna"), results


def eligible(shards, books, include_image=False):
    for shard in shards:
        with tarfile.open(shard) as archive:
            for page in manifest(archive):
                if page["split"] != "dev" or page["kind"] != "real_page" or page["book"] not in books:
                    continue
                if include_image:
                    with archive.extractfile(page["image"]) as image:
                        yield page, image.read()
                else:
                    yield page


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--shards", nargs="+", type=Path, required=True)
    parser.add_argument("--books", nargs="+", required=True)
    parser.add_argument("--parts", nargs="+", default=["p2", "p6"])
    parser.add_argument("--references", type=Path, help="additional exact line references for the admitted pages")
    parser.add_argument("--reader", type=Path, required=True)
    parser.add_argument("--reader-sha", required=True)
    parser.add_argument("--detectors", nargs="+", type=Path, required=True)
    parser.add_argument("--jobs", type=int, choices=range(1, 4), default=1)
    args = parser.parse_args()
    pages = list(eligible(args.shards, args.books))
    wanted = {line["id"] for page in pages for line in page["lines"]}
    if not wanted:
        raise ValueError("no lines belong to an independently admitted development book")
    refs = json.loads(args.references.read_text()) if args.references else {}
    refs = {key: value for key, value in refs.items() if key in wanted}
    missing = wanted - refs.keys()
    if missing:
        refs.update((row["id"], row["text"]) for _, row in parquet_rows(args.parts, {"id", "text"}) if row["id"] in missing)
    if set(refs) != wanted:
        raise ValueError(f"missing pinned text for {len(wanted - set(refs))} development lines")
    models = [(path, hashlib.sha256(path.read_bytes()).hexdigest()) for path in args.detectors]
    if [d for p, d in models if p.stem == PHOTO_DETECTOR.name] != [PHOTO_DETECTOR.sha256]:
        raise ValueError("expected exactly one untouched, pinned detector")
    provenance = (refs, (args.reader, args.reader_sha), models)
    if args.jobs == 1:
        init(*provenance)
    pool = (ProcessPoolExecutor(args.jobs, initializer=init, initargs=provenance)
            if args.jobs > 1 else nullcontext())
    totals = defaultdict(Counter)
    cohorts = defaultdict(lambda: defaultdict(Counter))
    dev_pages = Counter()
    with pool as workers:
        work = eligible(args.shards, args.books, include_image=True)
        scored = workers.map(measure, work, chunksize=1) if workers else map(measure, work)
        for book, kind, page in scored:
            dev_pages[book] += 1
            for arm, counts in page.items():
                totals[arm].update(counts)
                cohorts[kind][arm].update(counts)
            if sum(dev_pages.values()) % 10 == 0:
                print(f"Read {sum(dev_pages.values())} eligible development pages", flush=True)
    args.output.write_text(json.dumps({"dev_pages_by_book": dev_pages, "reader_sha256": args.reader_sha,
                                       "models": {path.stem: digest for path, digest in models},
                                       "padding_strategy": "detached_ink_guard",
                                       "counts": totals, "cohorts": cohorts}, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
