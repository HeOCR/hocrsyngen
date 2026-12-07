"""Render private handwriting pages and exact-label crops from a supplied plan."""

import argparse
import hashlib
from functools import lru_cache
import json
import math
from pathlib import Path
import random
import re
import unicodedata

from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from hocrsyngen import office_pages as capture

PAGE = (1748, 2480)  # A5 at 300 dpi
ID = re.compile(r"[a-zA-Z0-9_-]{1,80}")
LABEL = re.compile(r"[א-ת0-9 .,;:!?/()\-\"'־׳״–—]+")


def rng_for(seed, label):
    return random.Random(int.from_bytes(hashlib.sha256(f"{seed}:{label}".encode()).digest()[:8]))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def id_of(row):
    value = row["id"]
    if not ID.fullmatch(value):
        raise ValueError(f"Invalid identifier {value!r}")
    return value


def load_writers(root, rows):
    writers = {}
    for row in rows:
        ident = id_of(row)
        path = (root / row["file"]).resolve(strict=True)
        if ident in writers or not path.is_relative_to(root) or path.suffix.lower() not in {".ttf", ".otf"}:
            raise ValueError(f"Invalid or duplicate writer {ident}")
        if digest(path) != row["sha256"]:
            raise ValueError(f"Font hash mismatch for {ident}")
        with TTFont(path, lazy=True) as font:
            cmap = {char for char, glyph in font.getBestCmap().items() if glyph != ".notdef"}
        writers[ident] = (path, row["sha256"], cmap)
    return writers


def validate_plan(pages, writers):
    seen = set()
    for page in pages:
        ident = id_of(page)
        if ident in seen:
            raise ValueError(f"Duplicate page {ident}")
        seen.add(ident)
        if page["capture"] not in {"office_scan", "phone_photo"} or page["paper"] not in {"ruled", "plain"}:
            raise ValueError(f"Unsupported capture or paper for {ident}")
        if not 1 <= len(page["lines"]) <= 21:
            raise ValueError(f"Page {ident} needs one to 21 lines")
        cmap = writers[page["writer"]][2]
        for index, row in enumerate(page["lines"], 1):
            text = row["text"]
            if (text != unicodedata.normalize("NFC", " ".join(text.split()))
                    or not LABEL.fullmatch(text) or not re.search("[א-ת]", text)):
                raise ValueError(f"Noncanonical label at {ident}:{index}")
            if any(ord(char) not in cmap for char in text):
                raise ValueError(f"Font lacks label characters at {ident}:{index}")


@lru_cache(maxsize=64)
def load_font(path, size):
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.RAQM)


def line_mask(text, path, size, slant, spacing, bend, rng, spread):
    """Shape the full logical line once, then perturb its raster around the baseline."""
    font = load_font(path, size)
    left, top, right, bottom = font.getbbox(text, anchor="ls", direction="rtl", language="he")
    pad = 20
    width, height = right - left + 2 * pad, bottom - top + 2 * pad
    baseline = pad - top
    ink = Image.new("L", (width, height))
    ImageDraw.Draw(ink).text((pad - left, baseline), text, font=font, fill=255,
                             anchor="ls", direction="rtl", language="he")
    if spread:
        ink = ink.filter(ImageFilter.MaxFilter(3))

    # Short strips share corner coordinates. Width changes perturb spacing while
    # keeping the order, shaping and orientation of mixed-direction runs intact.
    x_in = list(range(0, width, 45)) + [width]
    x_out = [0]
    for start, stop in zip(x_in, x_in[1:]):
        x_out.append(x_out[-1] + max(1, round((stop - start) * (spacing + rng.uniform(-0.025, 0.025)))))
    shifts = [bend * math.sin(math.pi * x / width) + rng.uniform(-1.2, 1.2) for x in x_in]
    mesh = []
    for i, (start, stop) in enumerate(zip(x_out, x_out[1:])):
        l, r = x_in[i:i + 2]
        dy_l, dy_r = shifts[i:i + 2]
        dx_t, dx_b = slant * -baseline, slant * (height - baseline)
        mesh.append(((start, 0, stop, height), (l + dx_t, -dy_l, l + dx_b, height - dy_l,
                                              r + dx_b, height - dy_r, r + dx_t, -dy_r)))
    ink = ink.transform((x_out[-1], height), Image.Transform.MESH, mesh, Image.Resampling.BICUBIC)
    box = ink.getbbox()
    if box is None or box[0] == 0 or box[1] == 0 or box[2] == ink.width or box[3] == ink.height:
        raise ValueError("Empty or clipped handwriting mask")
    ink = ink.crop(box)
    # Some fonts have an em baseline far from their visible pen strokes.
    # Normalize those outliers before placing handwriting on ruled paper.
    visible_baseline = min(round(ink.height * 0.88), max(round(ink.height * 0.68), baseline - box[1]))
    return ink, visible_baseline


def draw_handwriting(page, writer, seed):
    path, _, _ = writer
    style = rng_for(seed, page["writer"])
    rng = rng_for(seed, page.get("ink_id", page["id"]) + ":ink")
    size = style.randint(51, 66)
    slant = style.uniform(-0.12, 0.12)
    spacing = style.uniform(0.95, 1.11)
    ink = style.randint(12, 70)
    spread = style.random() < 0.3
    paper = rng.randint(238, 255)
    img = Image.new("L", PAGE, paper)
    draw = ImageDraw.Draw(img)
    top = rng.randint(180, 226)
    max_pitch = (PAGE[1] - top - 130) // max(1, len(page["lines"]) - 1)
    pitch = min(max_pitch, rng.randint(100, 113))
    right = PAGE[0] - rng.randint(155, 205)
    if page["paper"] == "ruled":
        rule = paper - rng.randint(16, 33)
        for y in range(top + 8, PAGE[1] - 105, pitch):
            draw.line((58, y, PAGE[0] - 52, y), fill=rule, width=2)
        if rng.random() < 0.6:
            draw.line((PAGE[0] - 121, 75, PAGE[0] - 121, PAGE[1] - 70), fill=rule - 5, width=2)
    lines = []
    for index, row in enumerate(page["lines"]):
        line_right = right + rng.randint(-19, 22)
        line_size = size + rng.randint(-4, 4)
        line_slant = slant + rng.uniform(-0.035, 0.035)
        line_spacing = spacing + rng.uniform(-0.035, 0.035)
        bend = rng.uniform(-3.5, 4.5)
        pen_seed = rng.getrandbits(64)
        while True:
            mask, baseline = line_mask(row["text"], path, line_size, line_slant,
                                       line_spacing, bend, random.Random(pen_seed), spread)
            if (mask.width <= line_right - 105 and baseline <= pitch * 0.62
                    and mask.height - baseline <= pitch * 0.25):
                break
            line_size -= 2
            if line_size < 32:
                raise ValueError(f"Label does not fit at {page['id']}:{index + 1}")
        x = line_right - mask.width
        y = top + index * pitch + rng.randint(-7, 8) - baseline
        img.paste(ink + rng.randint(-8, 12), (x, y), mask)
        box = (x - 12, y - 9, x + mask.width + 12, y + mask.height + 9)
        if lines and box[1] < lines[-1]["box"][3]:
            previous = lines[-1]["box"]
            # Trim only padding where two boxes meet. The ink must remain disjoint.
            previous_ink_bottom = previous[3] - 9
            if previous_ink_bottom > y:
                raise ValueError(f"Adjacent ink overlaps at {page['id']}:{index + 1}")
            seam = (previous_ink_bottom + y) // 2
            lines[-1]["box"] = (*previous[:3], seam)
            box = (box[0], seam, *box[2:])
        lines.append({**row, "box": box})
    return img, lines


def capture_page(page, img, seed):
    mode = page["capture"]
    rng = rng_for(seed, page["id"] + ":capture")
    transform, size, geometry = capture.geometry(mode, img.size, rng)
    fill = 255
    if mode == "phone_photo":
        # Leave enough background to see the paper edges after the existing warp.
        fill = rng.randint(80, 135)
        margin = round(min(size) * rng.uniform(0.045, 0.085))
        a, b, c, d, e, f, g, h, k = transform
        transform = [a + margin * g, b + margin * h, c + margin * k,
                     d + margin * g, e + margin * h, f + margin * k, g, h, k]
        size = (size[0] + 2 * margin, size[1] + 2 * margin)
        geometry["frame_px"] = margin
    img = capture.warp(img, transform, size, fill)
    img, photometry = capture.photometric(img, mode, rng, fill, overscan_lighting=True)
    return img, transform, {**geometry, **photometry}


def render(pages, writers, output, seed):
    validate_plan(pages, writers)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    (output / "pages").mkdir()
    (output / "lines").mkdir()
    with (output / "manifest.jsonl").open("w", encoding="utf-8") as manifest:
        for page in pages:
            ident = page["id"]
            writer = writers[page["writer"]]
            clean, lines = draw_handwriting(page, writer, seed)
            image, transform, params = capture_page(page, clean, seed)
            page_path = f"pages/{ident}.png"
            image.save(output / page_path)
            for index, line in enumerate(lines, 1):
                line_id = f"{ident}-{index:02d}"
                quad = capture.quad(transform, line["box"])
                if not all(0 <= x < image.width and 0 <= y < image.height for x, y in quad):
                    raise ValueError(f"Crop outside captured page at {line_id}")
                crop = capture.rectified_crop(image, quad, params["dpi"] / capture.DPI, line["box"])
                crop_path = f"lines/{line_id}.png"
                label_path = f"lines/{line_id}.gt.txt"
                crop.save(output / crop_path)
                (output / label_path).write_text(line["text"] + "\n", encoding="utf-8")
                record = {"id": line_id, "page": page_path, "image": crop_path, "label": label_path,
                          "font_sha256": writer[1], "writer": page["writer"], "seed": seed,
                          "paper": page["paper"], "capture": page["capture"], "params": params,
                          "quad": quad, "source": line["source"], "text": line["text"],
                          "language": "he", "direction": "rtl", "label_order": "logical"}
                manifest.write(json.dumps(record, ensure_ascii=False) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, required=True, help="JSONL page plan")
    parser.add_argument("--writers", type=Path, required=True, help="JSONL writer/font inventory")
    parser.add_argument("--font-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, required=True)
    args = parser.parse_args()
    if not features.check_feature("raqm"):
        parser.error("Pillow with libraqm is required")
    writers = load_writers(args.font_root.resolve(strict=True), read_jsonl(args.writers))
    render(read_jsonl(args.plan), writers, args.output, args.seed)


if __name__ == "__main__":
    main()
