"""Compose seeded, fully labelled pages from gate-approved real train line crops."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import dataclass
import io
import json
from pathlib import Path
import random
import tarfile

import cv2
import numpy as np
from PIL import Image

from shards import encode, put_bytes

KINDS = ("commentary", "two_columns", "footnotes", "side_notes", "verse")
SEED = 20261203


@dataclass(frozen=True)
class Line:
    source: str
    book: str
    role: str
    ink: np.ndarray


def manifest(archive, path="manifest.jsonl"):
    member = archive.extractfile(path)
    if member is None:
        raise ValueError("missing manifest")
    with member:
        return [json.loads(line) for line in member]


def image_from(archive, name):
    member = archive.extractfile(name)
    if member is None:
        raise ValueError("missing image")
    with member, Image.open(io.BytesIO(member.read())) as image:
        return np.asarray(image.convert("L"))


def extract_bank(shards, path, per_book, seed, only_books=None):
    """Use only approved train page boxes. Extract the actual pixels inside each line."""
    candidates = defaultdict(list)
    for shard in sorted(shards):
        with tarfile.open(shard) as archive:
            for page in manifest(archive):
                if (page["kind"] == "real_page" and page["split"] == "train"
                        and (only_books is None or page["book"] in only_books)):
                    candidates[page["book"]].append((shard, page))
    randomizer = random.Random(seed)
    selected = defaultdict(list)
    for book, pages in sorted(candidates.items()):
        for shard, page in randomizer.sample(pages, min(len(pages), per_book)):
            selected[shard].append(page)
    if not selected:
        raise ValueError("no train pages in the line bank inputs")
    entries = []
    with tarfile.open(path, "w") as bank:
        for shard, pages in sorted(selected.items()):
            with tarfile.open(shard) as archive:
                for page in pages:
                    gray = image_from(archive, page["image"])
                    for line in page["lines"]:
                        x0, y0, x1, y1 = line["bbox"]
                        crop = gray[y0:y1, x0:x1]
                        background = cv2.morphologyEx(crop, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
                        alpha = np.clip((background.astype(np.int16) - crop.astype(np.int16) - 12) * 2, 0, 255)
                        alpha = alpha.astype(np.uint8)
                        bounds = cv2.boundingRect((alpha > 55).astype(np.uint8))
                        x, y, w, h = bounds
                        if w < 3 * h or h < 4:
                            continue
                        item = f"line/{len(entries):06d}.png"
                        put_bytes(bank, item, encode(alpha[y:y+h, x:x+w]))
                        entries.append({"image": item, "book": page["book"],
                                        "page": page["id"], "source": line["id"],
                                        "role": line["region"], "page_width": page["width"],
                                        "page_height": page["height"], "bbox": line["bbox"]})
        put_bytes(bank, "manifest.jsonl",
                  "".join(json.dumps(p, sort_keys=True) + "\n" for p in entries).encode())
    return len(entries)


def load_bank(path):
    result = defaultdict(list)
    entries = []
    with tarfile.open(path) as bank:
        for row in manifest(bank):
            line = Line(row["source"], row["book"], row["role"], image_from(bank, row["image"]))
            result[line.role].append(line)
            result["any"].append(line)
            entries.append(row)
    if not result["any"]:
        raise ValueError("empty line bank")
    return result, entries


@dataclass(frozen=True)
class Block:
    region: str
    bounds: tuple[float, float, float, float]
    height: int
    align: str = "right"


def layout(kind, rng, geometry, priors):
    """Ratios are in page coordinates with right-to-left region reading order."""
    if kind == "commentary":
        edge, center = geometry
        upper, lower = rng.uniform(0.20, 0.26), rng.uniform(0.81, 0.88)
        return [
            Block("header", (0.14, 0.045, 0.86, 0.10), 21, "center"),
            Block("gemara", (edge, upper, center, lower), 23),
            Block("rashi", (0.56, 0.115, 0.92, upper - 0.012), 16),
            Block("rashi", (center + 0.023, upper, 0.92, lower), 17),
            Block("rashi", (0.56, lower + 0.012, 0.92, 0.96), 16),
            Block("tosafot", (0.08, 0.115, 0.54, upper - 0.012), 16),
            Block("tosafot", (0.08, upper, edge - 0.023, lower), 17),
            Block("tosafot", (0.08, lower + 0.012, 0.54, 0.96), 16),
        ]
    if kind == "two_columns":
        measured = priors.get("press_gutter_ratio") or 0.063
        gutter = min(0.045, max(0.012, 0.42 * measured)) * rng.uniform(0.8, 1.2)
        return [
            Block("right_column", (0.50 + gutter, 0.09, 0.92, 0.92), 22),
            Block("left_column", (0.08, 0.09, 0.50 - gutter, 0.92), 22),
        ]
    if kind == "footnotes":
        low = rng.uniform(0.65, 0.74)
        return [
            Block("body", (0.12, 0.075, 0.89, low), 25),
            Block("footnotes", (0.13, low + 0.03, 0.88, 0.93), 14),
        ]
    if kind == "side_notes":
        note_on_right = rng.choice([True, False])
        mid = (0.11, 0.08, 0.72, 0.92) if note_on_right else (0.28, 0.08, 0.89, 0.92)
        note = (0.75, 0.17, 0.93, 0.76) if note_on_right else (0.07, 0.17, 0.25, 0.76)
        return [Block("body", mid, 24), Block("side_notes", note, 15)]
    return [
        Block("verse_title", (0.16, 0.08, 0.84, 0.14), 28, "center"),
        Block("verse", (0.19, 0.16, 0.81, 0.88), 23, "center"),
    ]


def measured_geometry(entries):
    mid = [row for row in entries if row["role"] == "gemara"]
    if not mid:
        return 0.29, 0.70
    left = float(np.median([row["bbox"][0] / row["page_width"] for row in mid]))
    right = float(np.median([row["bbox"][2] / row["page_width"] for row in mid]))
    return min(max(left, 0.27), 0.34), min(max(right, 0.66), 0.73)


def old_paper(height, width, seed):
    rng = np.random.default_rng(seed)
    coarse = rng.normal(0, 1.4, (12, 9)).astype(np.float32)
    shade = cv2.resize(coarse, (width, height), interpolation=cv2.INTER_CUBIC)
    y, x = np.ogrid[-1:1:complex(0, height), -1:1:complex(0, width)]
    shade -= rng.uniform(1, 5) * (x*x + y*y)
    neutral = rng.uniform(226, 246)
    texture = shade + neutral
    return np.stack([texture + 5, texture, texture - rng.uniform(9, 19)], axis=-1).clip(0, 255).astype(np.uint8)


def encode_paper(paper):
    """Keep exact pixel positions in a compact, warm 64-tone PNG."""
    tone = np.minimum((paper[:, :, 1].astype(np.uint16) + 2) // 4, 63).astype(np.uint8)
    image = Image.fromarray(tone).convert("P")
    warm = int(paper[0, 0, 1]) - int(paper[0, 0, 2])
    palette = [value for level in range(64)
               for value in (min(255, 4 * level + 5), 4 * level, max(0, 4 * level - warm))]
    image.putpalette(palette + [0, 0, 0] * 192)
    output = io.BytesIO()
    image.save(output, "PNG", compress_level=4)
    return output.getvalue()


def select_line(bank, role, width, height, rng, stretch=True):
    if role in bank:
        pool = bank[role]
    elif role in ("side_notes", "footnotes") and bank.get("rashi"):
        pool = bank["rashi"]
    else:
        pool = bank["any"]
    sample = rng.sample(pool, min(24, len(pool)))
    matches = sorted(sample, key=lambda l: abs(l.ink.shape[1] / l.ink.shape[0] - width / height))
    fit = rng.choice(matches[:max(1, min(6, len(matches)))])
    w = round(fit.ink.shape[1] / fit.ink.shape[0] * height)
    if stretch:
        w = min(width, max(min(round(w * 1.23), round(0.87 * width)), w))
    w = max(1, min(width, w))
    ink = cv2.resize(fit.ink, (w, height), interpolation=cv2.INTER_AREA)
    return fit, ink


def mark_points(ink, rng, below):
    """Render controlled mark pixels in their reserved space outside the letter body."""
    h, w = ink.shape
    accepted = np.flatnonzero((ink > 100).sum(axis=0) >= max(2, h // 4))
    candidates = [int(x) for x in accepted if 4 <= x < w - 4]
    if not candidates:
        return []
    x = rng.choice(candidates)
    y = h + rng.choice([2, 3]) if below else -rng.choice([2, 3])
    if not below:
        offsets = [(0, 0), (1, 0), (0, -1)]
        name = "holam"
    else:
        name, offsets = rng.choice([
            ("hiriq", [(0, 0), (1, 0), (0, 1)]),
            ("patah", [(a, 0) for a in range(-2, 3)]),
            ("qamats", [(a, 0) for a in range(-2, 3)] + [(0, 1), (0, 2)]),
            ("segol", [(-2, 0), (-1, 0), (1, 0), (2, 0), (0, 2), (0, 3)]),
            ("etnahta", [(-2, 2), (-1, 1), (0, 0), (1, 1), (2, 2)]),
        ])
    return [(name, [(x + dx, y + dy) for dx, dy in offsets])]


def draw_line(paper, ink, x, y, marks):
    h, w = ink.shape
    patch = paper[y:y+h, x:x+w]
    strength = ink.astype(np.uint16)[:, :, None]
    patch[:] = ((patch.astype(np.uint16) * (255 - strength) + strength * 25) // 255).astype(np.uint8)
    boxes = [(x, y, x+w, y+h)]
    marks_absolute = []
    for name, points in marks:
        pixels = [(x + dx, y + dy) for dx, dy in points]
        for px, py in pixels:
            paper[py, px] = (34, 30, 23)
        xx, yy = zip(*pixels)
        boxes.append((min(xx), min(yy), max(xx)+1, max(yy)+1))
        marks_absolute.append({"class": name, "points": pixels})
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    return [x0, y0, x1, y1], marks_absolute


def compose(index, seed, bank, geometry, priors):
    rng = random.Random(seed + index)
    height, width = rng.randint(1410, 1580), rng.randint(970, 1150)
    paper = old_paper(height, width, seed + index)
    kind = KINDS[index % len(KINDS)]
    lines = []
    region_order = defaultdict(int)
    for block in layout(kind, rng, geometry, priors):
        x0, y0, x1, y1 = (round(a * b) for a, b in zip(block.bounds, (width, height, width, height)))
        body_height = max(10, block.height + rng.randint(-2, 3))
        step = body_height + (16 if block.region == "verse" else rng.randint(12, 15))
        for number, y in enumerate(range(y0 + 6, y1 - body_height - 6, step)):
            if block.region == "verse" and number % 5 == 4:
                continue
            available = x1 - x0
            if block.region.startswith("verse"):
                short = priors.get("short_centered_width_ratio") or 0.58
                available = round(available * rng.uniform(min(0.65, short), 0.98))
            line, ink = select_line(bank, block.region, available, body_height, rng,
                                    stretch=not block.region.startswith("verse"))
            x = x1 - ink.shape[1] if block.align == "right" else (x0 + x1 - ink.shape[1]) // 2
            marked = rng.random() < (0.42 if kind == "verse" else 0.14)
            marks = mark_points(ink, rng, True) + mark_points(ink, rng, False) if marked else []
            box, exact_marks = draw_line(paper, ink, x, y, marks)
            x0_line, y0_line, x1_line, y1_line = box
            lines.append({
                "id": f"line-{len(lines):03d}", "region": block.region, "reading_order": len(lines),
                "reading_order_in_region": region_order[block.region],
                "source_line": line.source, "source_book": line.book,
                "bbox": box, "polygon": [[x0_line, y0_line], [x1_line, y0_line], [x1_line, y1_line], [x0_line, y1_line]],
                "marks": exact_marks,
            })
            region_order[block.region] += 1
    return paper, {"id": f"made-{index:04d}", "kind": "synthetic_page", "layout": kind,
                   "seed": seed + index, "width": width, "height": height, "lines": lines}


def check_geometry(paper, page):
    known = []
    for expected, line in enumerate(page["lines"]):
        x0, y0, x1, y1 = line["bbox"]
        if (line["reading_order"] != expected
                or not (0 <= x0 < x1 <= page["width"] and 0 <= y0 < y1 <= page["height"])):
            raise ValueError("synthetic line area or reading order is invalid")
        if any(min(x1, b[2]) > max(x0, b[0]) and min(y1, b[3]) > max(y0, b[1]) for b in known):
            raise ValueError("synthetic line rectangles overlap")
        known.append(line["bbox"])
        for mark in line["marks"]:
            if not all(x0 <= x < x1 and y0 <= y < y1 and paper[y, x, 1] == 30
                       for x, y in mark["points"]):
                raise ValueError("synthetic mark does not match its pixels")


def generate(bank_path, out, start, count, seed, priors=None):
    bank, entries = load_bank(bank_path)
    geometry = measured_geometry(entries)
    priors = priors or {}
    with tarfile.open(out, "w") as archive:
        pages = []
        for index in range(start, start + count):
            paper, page = compose(index, seed, bank, geometry, priors)
            check_geometry(paper, page)
            # Every tenth page in each layout is diagnostics-only.
            page["split"] = "dev" if index // len(KINDS) % 10 == 9 else "train"
            page["image"] = f'pages/{page["id"]}.png'
            put_bytes(archive, page["image"], encode_paper(paper))
            pages.append(page)
        put_bytes(archive, "manifest.jsonl",
                  "".join(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in pages).encode())


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    bank = modes.add_parser("bank")
    bank.add_argument("output", type=Path)
    bank.add_argument("shards", nargs="+", type=Path)
    bank.add_argument("--pages-per-book", type=int, default=4)
    bank.add_argument("--seed", type=int, default=SEED)
    synth = modes.add_parser("generate")
    synth.add_argument("bank", type=Path)
    synth.add_argument("output", type=Path)
    synth.add_argument("--start", type=int, default=0)
    synth.add_argument("--count", type=int, default=1000)
    synth.add_argument("--seed", type=int, default=SEED)
    synth.add_argument("--priors", type=Path)
    args = cli.parse_args()
    cv2.setNumThreads(1)
    if args.mode == "bank":
        print("Real train lines in bank:", extract_bank(args.shards, args.output, args.pages_per_book, args.seed))
    else:
        priors = json.loads(args.priors.read_text()) if args.priors else None
        generate(args.bank, args.output, args.start, args.count, args.seed, priors)


if __name__ == "__main__":
    main()
