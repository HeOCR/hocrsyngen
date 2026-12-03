"""Export inspected page shards to PaddleOCR detection images, labels and loss masks."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import tarfile
import json
import io

import cv2
import numpy as np
from PIL import Image

from areas import BACKGROUND, IGNORE
from synthesize import manifest


def rectangles(mask):
    """Cover ignored pixels with disjoint scanline rectangles."""
    active = {}
    for y, row in enumerate(mask):
        edges = np.flatnonzero(np.diff(row, prepend=0, append=0))
        spans = set(zip(edges[::2].tolist(), edges[1::2].tolist()))
        for left, right in sorted(active.keys() - spans):
            top = active.pop((left, right))
            yield [[left, top], [right - 1, top], [right - 1, y - 1], [left, y - 1]]
        for span in sorted(spans):
            active.setdefault(span, y)
    for (left, right), top in sorted(active.items()):
        bottom = len(mask) - 1
        yield [[left, top], [right - 1, top], [right - 1, bottom], [left, bottom]]


def read_image(archive, member, mode=None):
    with archive.extractfile(member) as raw, Image.open(io.BytesIO(raw.read())) as image:
        return np.array(image.convert(mode) if mode else image)


def convert(archive, page, size, destination):
    image = read_image(archive, page["image"], "RGB")
    h, w = image.shape[:2]
    scale = min(1.0, size / max(w, h))
    width, height = max(1, round(w * scale)), max(1, round(h * scale))
    left, top = (size - width) // 2, (size - height) // 2
    canvas = np.full((size, size, 3), 255, dtype=np.uint8)
    canvas[top:top + height, left:left + width] = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    areas = np.full((size, size), BACKGROUND, dtype=np.uint8)
    if "area_mask" in page:
        mask = read_image(archive, page["area_mask"])
        if mask.shape != (h, w) or not np.isin(mask, (0, 1, 2)).all():
            raise ValueError("invalid pixel class map")
        areas[top:top + height, left:left + width] = cv2.resize(mask, (width, height), interpolation=cv2.INTER_NEAREST)
    truth = []
    for line in page["lines"]:
        points = [[left + min(width - 1, round(x * width / w)),
                   top + min(height - 1, round(y * height / h))] for x, y in line["polygon"]]
        truth.append({"transcription": "line", "points": points})
    truth.extend({"transcription": "###", "points": rect} for rect in rectangles(areas == IGNORE))
    areas_name = destination.with_suffix(".areas.png")
    Image.fromarray(canvas).save(destination, quality=96)
    Image.fromarray(areas).save(areas_name)
    return truth


def export(shards, out, size):
    out.mkdir()
    (out / "images").mkdir()
    counts = Counter()
    seen = set()
    with (out / "train.txt").open("x") as train, (out / "dev-full-regions.txt").open("x") as dev, \
            (out / "dev-synthetic.txt").open("x") as synthetic:
        for path in shards:
            with tarfile.open(path) as archive:
                for page in manifest(archive):
                    if page["split"] == "dev" and page["kind"] == "real_page":
                        continue
                    if page["id"] in seen:
                        raise ValueError("duplicate page ID in training export")
                    seen.add(page["id"])
                    image = f'images/{page["id"]}.jpg'
                    annotations = convert(archive, page, size, out / image)
                    if page["split"] == "train":
                        sink = train
                    elif page["kind"] == "complete_region":
                        sink = dev
                    else:
                        sink = synthetic
                    sink.write(f"{image}\t{json.dumps(annotations, separators=(',', ':'))}\n")
                    counts[Path(sink.name).stem] += 1
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("shards", nargs="+", type=Path)
    parser.add_argument("--size", type=int, default=1536)
    args = parser.parse_args()
    if args.size < 640 or args.size % 32:
        raise ValueError("size must be a multiple of 32 and at least 640")
    print(dict(export(args.shards, args.out, args.size)))


if __name__ == "__main__":
    main()
