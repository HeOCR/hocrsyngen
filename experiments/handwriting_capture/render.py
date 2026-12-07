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

import cv2
import numpy as np
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from experiments.handwriting_capture import capture_media

PAGE = (1748, 2480)  # A5 at 300 dpi
ID = re.compile(r"[a-zA-Z0-9_-]{1,80}")
PAPERS = {"ruled", "plain", "squared"}
PENS = {"blue": (28, 45, 112), "black": (34, 31, 36), "pencil": (70, 66, 66)}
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
        if page["capture"] not in {"office_scan", "phone_photo"} or page["paper"] not in PAPERS:
            raise ValueError(f"Unsupported capture or paper for {ident}")
        if not 1 <= len(page["lines"]) <= 21:
            raise ValueError(f"Page {ident} needs one to 21 lines")
        if not 0.45 <= page.get("fill", .77) <= 1:
            raise ValueError(f"Fill is outside the supported range for {ident}")
        if page.get("pen", "blue") not in PENS or page.get("scan_profile", "standard") not in {"standard", "low_dpi", "fax"}:
            raise ValueError(f"Unknown pen or scanner profile for {ident}")
        if page.get("surface", "wood") not in {"wood", "cloth", "grey", "dark", "white"}:
            raise ValueError(f"Unknown phone surface for {ident}")
        if page.get("prop", "none") not in {"none", "second_page", "finger"} or page.get("shadow") not in {None, "hand", "phone"}:
            raise ValueError(f"Unknown phone prop or shadow for {ident}")
        if page.get("strength", "mild") not in {"mild", "strong"}:
            raise ValueError(f"Unknown phone damage strength for {ident}")
        cmap = writers[page["writer"]][2]
        for index, row in enumerate(page["lines"], 1):
            text = row["text"]
            if (text != unicodedata.normalize("NFC", " ".join(text.split()))
                    or not LABEL.fullmatch(text) or not re.search("[א-ת]", text)):
                raise ValueError(f"Noncanonical label at {ident}:{index}")
            correction = row.get("crossed_out", "")
            if correction and not re.fullmatch("[א-ת]{2,12}", correction):
                raise ValueError(f"Invalid crossed-out word at {ident}:{index}")
            if any(ord(char) not in cmap for char in text + correction):
                raise ValueError(f"Font lacks label characters at {ident}:{index}")
            if row.get("insert") and (index in (1, len(page["lines"])) or page["lines"][index - 2].get("insert")
                                      or correction):
                raise ValueError(f"An interlinear note must sit between regular lines at {ident}:{index}")


@lru_cache(maxsize=64)
def load_font(path, size):
    return ImageFont.truetype(str(path), size, layout_engine=ImageFont.Layout.RAQM)


def line_mask(text, path, size, slant, spacing, bend, rng, spread):
    """Shape the full logical line once, then perturb its raster around the baseline."""
    font = load_font(path, size)
    left, top, right, bottom = font.getbbox(text, anchor="ls", direction="rtl", language="he")
    pad = 36
    width, height = right - left + 2 * pad, bottom - top + 2 * pad
    baseline = pad - top
    ink = Image.new("L", (width, height))
    ImageDraw.Draw(ink).text((pad - left, baseline), text, font=font, fill=255,
                             anchor="ls", direction="rtl", language="he")
    if spread:
        ink = Image.blend(ink, ink.filter(ImageFilter.MaxFilter(3)), .38)

    # Short strips share corner coordinates. Width changes perturb spacing while
    # keeping the order, shaping and orientation of mixed-direction runs intact.
    x_in = list(range(0, width, 38)) + [width]
    x_out = [0]
    for start, stop in zip(x_in, x_in[1:]):
        x_out.append(x_out[-1] + max(1, round((stop - start) * (spacing + rng.uniform(-0.094, 0.098)))))
    shifts = [bend * math.sin(math.pi * x / width) + rng.uniform(-1.8, 1.8) for x in x_in]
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
    visible_baseline = min(round(ink.height * 0.95), max(round(ink.height * 0.80), baseline - box[1]))
    return ink, visible_baseline


@lru_cache(maxsize=64)
def font_size_for(path, body_height):
    font = load_font(path, 86)
    _, top, _, bottom = font.getbbox("אבגדה וזחטי כלמנס עפצקר שתךםןףץ", anchor="ls", direction="rtl", language="he")
    return round(86 * body_height / max(25, bottom - top))


def paste_ink(sheet, mask, x, y, color, pen, rng):
    grain_rng = np.random.default_rng(rng.getrandbits(64))
    alpha = np.array(mask, dtype=np.float32)
    # Pencil has the intermittent grain picked up from the paper. Ballpoint has
    # a smaller pressure variation, independent of the geometric jitter.
    lo, hi = (.50, .91) if pen == "pencil" else (.88, 1.0)
    pressure = grain_rng.uniform(lo, hi, alpha.shape)
    if pen == "pencil":
        pressure *= np.where(grain_rng.random(alpha.shape) < .10, .40, 1)
    sheet.paste(color, (x, y, x + mask.width, y + mask.height), Image.fromarray((alpha * pressure).astype(np.uint8)))


def stationery(page, pitch, top, rng):
    width, height = PAGE
    stock = rng.choice([(250, 247, 237), (246, 241, 226), (250, 250, 246), (247, 245, 239), (242, 246, 249)])
    sheet = Image.new("RGB", PAGE, stock)
    alpha = Image.new("L", PAGE, 255)
    draw = ImageDraw.Draw(sheet)
    rule = tuple(round(v * .78 + c * .22) for v, c in zip(stock, (120, 160, 186)))
    if page["paper"] == "squared":
        grid_step = pitch // max(2, round(pitch / 42))
        pitch = grid_step * max(2, round(pitch / 42))
        offset = top % grid_step
        for y in range(offset, height - 32, grid_step):
            if y >= 45:
                draw.line((44, y, width - 42, y), fill=rule, width=2)
        for x in range(68, width - 45, grid_step):
            draw.line((x, 47, x, height - 38), fill=rule, width=2)
    elif page["paper"] == "ruled":
        for y in range(top, height - 56, pitch):
            draw.line((45, y, width - 40, y), fill=rule, width=2)
    if page.get("margin"):
        x = width - rng.randint(102, 138)
        draw.line((x, 54, x, height - 46), fill=(216, 150, 153), width=2)
    if page.get("holes"):
        punch = ImageDraw.Draw(alpha)
        centers = (height * .34, height * .65) if rng.random() < .65 else (height * .19, height * .50, height * .81)
        for center in centers:
            x, y, radius = rng.randint(44, 63), round(center), rng.randint(20, 29)
            draw.ellipse((x - radius - 3, y - radius - 2, x + radius + 4, y + radius + 5), fill=(204, 198, 182))
            punch.ellipse((x - radius, y - radius, x + radius, y + radius), fill=0)
    return sheet, alpha, pitch, stock


def draw_handwriting(page, writer, seed):
    path, _, _ = writer
    style = rng_for(seed, page["writer"] + ":style")
    rng = rng_for(seed, page.get("ink_id", page["id"]) + ":ink")
    pen = page.get("pen", style.choices(tuple(PENS), (6, 4, 1))[0])
    slant = style.uniform(-.15, .15)
    spacing = style.uniform(.90, 1.10)
    needs = sum(not row.get("insert") for row in page["lines"])
    top = rng.randint(182, 246)
    stop = PAGE[1] - rng.randint(96, 131)
    pitch = min(190, round((stop - top) * page.get("fill", .77) / max(1, needs - 1)))
    base_size = font_size_for(path, min(round(pitch * .64), style.randint(66, 91)))
    sheet, alpha, pitch, stock = stationery(page, pitch, top, rng)
    right = PAGE[0] - rng.randint(151, 226)
    walk = 0.
    size_drift = rng.choice((-1, 1)) * rng.uniform(.09, .24)
    slant_drift = rng.choice((-1, 1)) * rng.uniform(.07, .20)
    captured = []
    regular_index = 0
    for index, row in enumerate(page["lines"]):
        if row.get("insert"):
            captured.append(None)
            continue
        progress = regular_index / max(1, needs - 1)
        guide = top + regular_index * pitch
        regular_index += 1
        walk = max(-13, min(13, walk + rng.uniform(-3, 3)))
        wobble = rng.randint(-5, 5) + (round(walk) if page["paper"] == "plain" else -2)
        line_baseline = guide + wobble
        line_right = right + rng.randint(-19, 22) + round(walk * 1.4)
        if row.get("indent"):
            line_right -= rng.randint(60, 128)
        font_size = max(28, round(base_size * (1 + progress * size_drift + rng.uniform(-.10, .10))))
        line_slant = slant + progress * slant_drift + rng.uniform(-.035, .035)
        line_spacing = spacing + rng.uniform(-.075, .075)
        bend = rng.uniform(-5., 6.)
        pen_seed = rng.getrandbits(64)
        spread = pen != "pencil" and rng.random() < .30
        color = tuple(min(255, max(0, chan + rng.randint(-8, 14))) for chan in PENS[pen])
        crossed = None
        if row.get("crossed_out"):
            old, old_baseline = line_mask(row["crossed_out"], path, round(font_size * .79), line_slant,
                                          line_spacing, bend / 2, random.Random(pen_seed), spread)
            old_x, old_y = line_right - old.width, line_baseline - old_baseline
            paste_ink(sheet, old, old_x, old_y, color, pen, rng)
            strike_y = old_y + round(old.height * .55)
            d = ImageDraw.Draw(sheet)
            d.line([(old_x - 3, strike_y + rng.randint(-3, 5)), (old_x + old.width // 2, strike_y - 3),
                    (line_right + 6, strike_y - 6)], fill=color, width=rng.randint(4, 6))
            if rng.random() < .48:
                d.line([(old_x - 2, strike_y + 8), (line_right + 3, strike_y + 1)], fill=color, width=3)
            crossed = (old_x - 4, old_y, line_right + 7, old_y + old.height)
            line_right = old_x - rng.randint(35, 57)
        while True:
            mask, baseline = line_mask(row["text"], path, font_size, line_slant, line_spacing, bend,
                                       random.Random(pen_seed), spread)
            if mask.width <= line_right - 100 and baseline <= pitch * .72 and mask.height - baseline <= pitch * .24:
                break
            font_size -= 2
            if font_size < 26:
                raise ValueError(f"Label does not fit at {page['id']}:{index + 1}")
        x, y = line_right - mask.width, line_baseline - baseline
        paste_ink(sheet, mask, x, y, color, pen, rng)
        captured.append({**row, "ink_box": (x, y, line_right, y + mask.height),
                         "baseline": line_baseline, "guide": guide if page["paper"] != "plain" else None,
                         "slant": round(line_slant, 3), "font_px": font_size, "crossed_box": crossed})

    for index, row in enumerate(page["lines"]):
        if not row.get("insert"):
            continue
        prior, after = captured[index - 1], captured[index + 1]
        lo = max(prior["ink_box"][3], prior["crossed_box"][3] if prior["crossed_box"] else 0) + 7
        hi = min(after["ink_box"][1], after["crossed_box"][1] if after["crossed_box"] else PAGE[1]) - 6
        line_right = right - rng.randint(130, 290)
        font_size = max(22, round(base_size * .61))
        while True:
            mask, baseline = line_mask(row["text"], path, font_size, slant, spacing, 3, rng, False)
            if mask.height <= hi - lo and mask.width <= line_right - 100:
                break
            font_size -= 2
            if font_size < 19:
                raise ValueError(f"Interlinear note does not fit at {page['id']}:{index + 1}")
        x = line_right - mask.width
        y = (lo + hi - mask.height) // 2
        paste_ink(sheet, mask, x, y, PENS[pen], pen, rng)
        captured[index] = {**row, "ink_box": (x, y, line_right, y + mask.height), "baseline": y + baseline,
                           "guide": None, "slant": round(slant, 3), "font_px": font_size, "crossed_box": None}

    for i, line in enumerate(captured):
        x0, y0, x1, y1 = line["ink_box"]
        crop_top, crop_bottom = y0 - 10, y1 + 10
        if i:
            prev_bottom = captured[i - 1]["ink_box"][3]
            if prev_bottom > y0:
                raise ValueError(f"Adjacent ink overlaps at {page['id']}:{i + 1}")
            crop_top = max(crop_top, (prev_bottom + y0) // 2)
        if i + 1 < len(captured):
            next_top = captured[i + 1]["ink_box"][1]
            crop_bottom = min(crop_bottom, (y1 + next_top) // 2)
        line["box"] = (x0 - 12, crop_top, x1 + 12, crop_bottom)
    metadata = {"pen": pen, "paper_rgb": stock, "pitch": pitch, "size_drift": round(size_drift, 3),
                "slant_drift": round(slant_drift, 3), "margin": bool(page.get("margin")),
                "holes": bool(page.get("holes")), "writing_fill": (captured[-1]["ink_box"][3] - captured[0]["ink_box"][1]) / PAGE[1]}
    return sheet, alpha, captured, metadata


def capture_page(page, sheet, alpha, lines, seed):
    rng = rng_for(seed, page["id"] + ":capture")
    if page["capture"] == "office_scan":
        return capture_media.scan(sheet, alpha, rng, page.get("scan_profile", "standard"))
    line_height = sorted(line["ink_box"][3] - line["ink_box"][1] for line in lines)[len(lines) // 2]
    return capture_media.photo(sheet, alpha, rng, page.get("surface", "wood"), page.get("prop", "none"),
                               page.get("shadow"), page.get("strength", "mild"), line_height)


def render(pages, writers, output, seed):
    validate_plan(pages, writers)
    cv2.setNumThreads(1)
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    (output / "pages").mkdir()
    (output / "lines").mkdir()
    with ((output / "manifest.jsonl").open("w", encoding="utf-8") as manifest,
          (output / "pages.jsonl").open("w", encoding="utf-8") as page_manifest):
        for page in pages:
            ident = page["id"]
            writer = writers[page["writer"]]
            clean, alpha, lines, layout = draw_handwriting(page, writer, seed)
            result = capture_page(page, clean, alpha, lines, seed)
            page_path = f"pages/{ident}.{'jpg' if result.jpeg else 'png'}"
            if result.jpeg:
                (output / page_path).write_bytes(result.jpeg)
            else:
                result.image.save(output / page_path)
            page_manifest.write(json.dumps({"id": ident, "image": page_path, "capture": page["capture"],
                                            "paper": page["paper"], "flat_size": PAGE, "layout": layout,
                                            "params": result.params, "lines": lines}, ensure_ascii=False) + "\n")
            for index, line in enumerate(lines, 1):
                line_id = f"{ident}-{index:02d}"
                x0, y0, x1, y1 = line["box"]
                xs, ys = result.map_xy(np.array([x0, x0, x1, x1]), np.array([y0, y1, y1, y0]))
                crop = result.crop(line["box"])
                crop_path = f"lines/{line_id}.png"
                label_path = f"lines/{line_id}.gt.txt"
                crop.save(output / crop_path)
                (output / label_path).write_text(line["text"] + "\n", encoding="utf-8")
                record = {"id": line_id, "page": page_path, "image": crop_path, "label": label_path,
                          "font_sha256": writer[1], "writer": page["writer"], "seed": seed,
                          "paper": page["paper"], "capture": page["capture"], "params": result.params,
                          "quad": list(zip(xs.tolist(), ys.tolist())), "source": line["source"], "text": line["text"],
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
