"""Compare HeOCR's scan boxes and photo crops on approved development pages."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from statistics import median

import cv2
import numpy as np
from PIL import Image

from heocr.models import PHOTO_DETECTOR
from heocr.ocr import pieces
from heocr.ocr.tesseract import Tesseract

from build import foreground, line_scale, rows


def bounds(polygon):
    x, y = zip(*polygon)
    return min(x), min(y), max(x), max(y)


def rectangle(box):
    x0, y0, x1, y1 = box
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def photo_crops(detector, image):
    return crop_polygons(detector.find(image))


def crop_polygons(found):
    for index, piece in enumerate(found):
        w, h, back = pieces.frame(piece, near=pieces._near(found, index))
        # Use the same sampled edges as pieces.cut for a bent line.
        step = max(4, round(piece.height / 2))
        positions = [*range(0, w, step), w] if piece.bend else [0, w]
        yield [back(x, 0) for x in positions] + [back(x, h) for x in reversed(positions)]


def contained(ink, box, polygon):
    x0, y0, x1, y1 = box
    mask = np.zeros((y1 - y0, x1 - x0), dtype=np.uint8)
    points = np.array([[(x - x0) * 256, (y - y0) * 256] for x, y in polygon]).round().astype(np.int32)
    cv2.fillPoly(mask, [points], color=1, shift=8)
    return int(np.count_nonzero(ink[y0:y1, x0:x1] & mask))


def intersects(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def beside(a, b):
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    shared_y = min(ay1, by1) - max(ay0, by0)
    return min(ax1, bx1) <= max(ax0, bx0) and shared_y >= 0.25 * min(ay1 - ay0, by1 - by0)


def crossing(covers, lines):
    merged = set()
    for position, i in enumerate(covers):
        for j in covers[position + 1:]:
            if beside(lines[i]["bbox"], lines[j]["bbox"]):
                merged.update((i, j))
    return merged


def score(ink, page, polygons, mark_truth):
    lines = page["lines"]
    crops = [(bounds(polygon), polygon) for polygon in polygons]
    best = defaultdict(list)
    merging = []
    for detected_box, polygon in crops:
        covers = []
        for index, line in enumerate(lines):
            box = line["bbox"]
            if not intersects(detected_box, box):
                continue
            x0, y0, x1, y1 = box
            n = int(np.count_nonzero(ink[y0:y1, x0:x1]))
            if n and (share := contained(ink, box, polygon) / n) >= 0.5:
                covers.append(index)
                best[index].append((share, polygon))
        merging.append(crossing(covers, lines))
    merged_lines = set().union(*merging)
    counts = defaultdict(Counter)
    for index, line in enumerate(lines):
        marks = mark_truth.get((page["id"], line["id"]), ())
        chosen = max(best[index], key=lambda pair: pair[0], default=None)
        for group in ("all", line["region"]):
            count = counts[group]
            count["lines"] += 1
            count["found"] += bool(chosen)
            count["cut"] += bool(chosen and chosen[0] < 0.90)
            count["cross_column_merged"] += index in merged_lines
            if marks and chosen:
                count["found_lines_with_verified_marks"] += 1
                points = np.array(chosen[1], dtype=np.float32)
                count["lines_with_verified_marks_cut"] += any(
                    cv2.pointPolygonTest(points, tuple(mark), False) < 0 for mark in marks)
    return counts


def page_kind(page):
    regions = {line["region"] for line in page["lines"]}
    return "three_regions" if {"gemara", "rashi", "tosafot"} <= regions else "other_region_mix"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("onnx", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--tesseract-lang", default="heb")
    parser.add_argument("--tesseract-model", default="heocr_modern_measured")
    parser.add_argument("--stock-tesseract", action="store_true")
    parser.add_argument("--marks", type=Path, help="JSONL of independently verified mark pixel points")
    args = parser.parse_args()
    cv2.setNumThreads(1)
    tesseract = Tesseract.find(lang=args.tesseract_lang, model=None if args.stock_tesseract else args.tesseract_model, psm=3)
    detector = pieces.Detector(args.onnx, PHOTO_DETECTOR.sha256, threads=2)
    marks = {(row["page_id"], row["line_id"]): row["points"] for row in rows(args.marks)} if args.marks else {}
    total = defaultdict(lambda: defaultdict(lambda: defaultdict(Counter)))
    coverage = []
    for page in rows(args.dataset / "pages.jsonl"):
        if page["split"] != "dev":
            continue
        image = Image.open(args.dataset / page["image"]).convert("L")
        ink = foreground(np.array(image), line_scale(page["lines"]))
        coverage.append(page["unassigned_ink_fraction"])
        tess = [rectangle(line.bbox) for line in tesseract.recognize(image).lines]
        for name, polygons in [("tesseract", tess), ("ppocrv5_mobile", list(photo_crops(detector, image)))]:
            for region, result in score(ink, page, polygons, marks).items():
                total[name]["all"][region].update(result)
                total[name][page_kind(page)][region].update(result)
    if not coverage:
        raise ValueError("no development pages")
    result = {
        "scope": "Internal development diagnostics on aligned lines",
        "pages": len(coverage),
        "median_unassigned_ink_fraction": median(coverage),
        "tesseract": tesseract.provenance(),
        "ppocrv5_mobile_sha256": PHOTO_DETECTOR.sha256,
        "verified_mark_annotations": len(marks),
        "counts": total,
    }
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, sort_keys=True, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
