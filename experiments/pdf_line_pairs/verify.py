"""The render check: a line is kept only if the page, as drawn, shows its text layer and nothing else in its box.

1. Every glyph must change the rendered page: the page is drawn with and without its text. Invisible, transparent,
   background-coloured and covered text changes nothing.
2. Glyphs must lie on the page, and the line's crop must hold no other ink (a picture, a rule, text drawn as
   outlines) and no other line's glyphs.
3. The drawn glyphs must match the layer (glyphs.py: shape and baseline placement of each (font, character) pair
   against reference faces), and Hebrew word-final letters must stand at word ends, which a reversed or wrongly
   mapped layer breaks. Both judge the document. No recognizer reads any line.
"""
from __future__ import annotations

import ctypes
import re

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as C

from . import glyphs

DPI = 300
CHANGE = 32                 # a channel difference that counts as a visible change
OTHER_INK = 70              # distance from the crop's background that counts as ink
OTHER_INK_PX = 20           # with the text hidden, the crop should be bare: a drawn letter or mark is far more than this
MIN_HEIGHT_PX = 14


def _array(bitmap):
    return np.array(bitmap.to_pil().convert("RGB"), np.int16)


def render_pair(pdf_bytes: bytes, number: int, dpi: int = DPI):
    """(page as drawn, the same page with its text hidden, point -> pixel function)."""
    scale = dpi / 72
    with pdfium.PdfDocument(pdf_bytes) as doc:
        full = _array(doc[number].render(scale=scale))
    with pdfium.PdfDocument(pdf_bytes) as doc:
        page = doc[number]
        for obj in page.get_objects(max_depth=15):
            if obj.type == C.FPDF_PAGEOBJ_TEXT:
                if not C.FPDFPageObj_SetIsActive(obj.raw, False):
                    raise ValueError("could not hide a text object")
        bare = _array(page.render(scale=scale))
        height, width = full.shape[:2]

        def to_pixel(x, y):
            dx, dy = ctypes.c_int(), ctypes.c_int()
            C.FPDF_PageToDevice(page.raw, 0, 0, width * 4, height * 4, 0, x, y, dx, dy)
            return dx.value / 4, dy.value / 4

        corners = {}
        for x in (0.0, 1000.0):
            corners[x] = to_pixel(x, x)
    ax = (corners[1000.0][0] - corners[0.0][0]) / 1000
    ay = (corners[1000.0][1] - corners[0.0][1]) / 1000
    x0, y0 = corners[0.0]
    return full, bare, lambda x, y: (x0 + ax * x, y0 + ay * y)


def pixel_box(box, to_pixel):
    (x0, y0), (x1, y1) = to_pixel(box[0], box[3]), to_pixel(box[2], box[1])
    return [x0, y0, x1, y1]


def crop_box(box):
    """The Rivok crop: 6 px at the sides and 15% of the height, shared above and below."""
    pad = max(3.0, .075 * (box[3] - box[1]))
    return [box[0] - 6, box[1] - pad, box[2] + 6, box[3] + pad]


def touches(line, glyph) -> bool:
    """Whether another line's glyph reaches into the crop or sits right beside the line, as a raised note number
    does: its ink would be in the picture, or its letter would be missing from the label."""
    height = line[3] - line[1]
    beside = max(glyph[0] - line[2], line[0] - glyph[2])          # horizontal gap; negative when they overlap
    shared = min(line[3], glyph[3]) - max(line[1], glyph[1])      # shared height
    if shared >= .25 * max(1.0, glyph[3] - glyph[1]) and beside < .25 * height:
        return True
    crop = crop_box(line)
    area = max(0.0, min(glyph[2], crop[2]) - max(glyph[0], crop[0])) * max(0.0, min(glyph[3], crop[3]) - max(glyph[1], crop[1]))
    return area > .25 * max(1.0, (glyph[2] - glyph[0]) * (glyph[3] - glyph[1]))


def _slice(box, shape):
    h, w = shape[:2]
    x0, y0 = max(0, int(np.floor(box[0]))), max(0, int(np.floor(box[1])))
    x1, y1 = min(w, int(np.ceil(box[2]))), min(h, int(np.ceil(box[3])))
    return slice(y0, max(y0, y1)), slice(x0, max(x0, x1))


def geometry_check(line, others, full, bare, to_pixel) -> tuple[list | None, str | None]:
    """(line box in pixels, None) or (None, reason)."""
    height, width = full.shape[:2]
    changed = (np.abs(full - bare).max(axis=2) > CHANGE)
    for char in line.ink:
        x0, y0, x1, y1 = pixel_box(char.box, to_pixel)
        if x0 < -1 or y0 < -1 or x1 > width + 1 or y1 > height + 1:
            return None, "off_page"
        seen = changed[_slice([x0 - 1, y0 - 1, x1 + 1, y1 + 1], full.shape)]
        if seen.sum() < max(2, .04 * max(0, (x1 - x0) * (y1 - y0))):
            return None, "invisible_or_covered"
    box = pixel_box(line.box, to_pixel)
    if box[3] - box[1] < MIN_HEIGHT_PX / 2:
        return None, "too_small"
    crop = crop_box(box)
    for other in others:
        for char in other.ink:
            if touches(box, pixel_box(char.box, to_pixel)):
                return None, "other_text_in_crop"
    window = _slice(crop, full.shape)
    under = bare[window]
    if not under.size:
        return None, "off_page"
    background = np.median(under.reshape(-1, 3), axis=0)
    if (np.abs(under - background).max(axis=2) > OTHER_INK).sum() > OTHER_INK_PX:
        return None, "other_ink_in_crop"
    return box, None


def glyph_shape(char, changed, to_pixel):
    """The drawn ink of one glyph, cut from the text-on / text-off difference, for glyphs.pair_verdicts."""
    x0, y0, x1, y1 = pixel_box(char.box, to_pixel)
    rows, cols = _slice([x0 - .5, y0 - .5, x1 + .5, y1 + .5], changed.shape)
    mask = changed[rows, cols]
    baseline = to_pixel(char.origin[0], char.origin[1])[1]
    em = abs(to_pixel(0, char.em)[1] - to_pixel(0, 0)[1])
    if not mask.size or em <= 0:
        return None
    return glyphs.shape(mask, rows.start, baseline, em)


_WORD = re.compile("[\u05d0-\u05ea]{2,}")
_FINALS, _MEDIALS = set("ךםןףץ"), set("כמנפצ")
FINAL_ERROR_SHARE = 0.01        # of Hebrew words of two letters or more
FINAL_MIN_WORDS = 20


def final_letter_errors(texts) -> tuple[int, int]:
    """(words with a final form inside them or an ordinary כמנפצ at their end, words).

    Abbreviations and borrowed words break the rule now and then; a reversed or wrongly mapped layer breaks it often.
    """
    wrong = total = 0
    for text in texts:
        for match in _WORD.finditer(text):
            word, end = match.group(), match.end()
            if end < len(text) and text[end] in "\u05f3\u05f4'\"":
                continue                # an abbreviation mark: the letters need not take their final forms
            total += 1
            wrong += bool(set(word[:-1]) & _FINALS) or word[-1] in _MEDIALS
    return wrong, total


def finals_fail(wrong: int, total: int) -> bool:
    return wrong > max(2, FINAL_ERROR_SHARE * total) if total >= FINAL_MIN_WORDS else wrong > 2
