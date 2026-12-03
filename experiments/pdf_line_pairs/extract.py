"""Lines of a born-digital PDF page as its text layer places them. Nothing here is trusted until verify.py agrees."""
from __future__ import annotations

import ctypes
import hashlib
import math
import re
import unicodedata
from dataclasses import dataclass, field, replace

import pypdfium2 as pdfium
import pypdfium2.raw as C

from .order import clean_chars, collapse, has_text, is_pointed, to_logical

SPLIT_EM = 1.0          # a wider gap ends the line: a column, a table cell, a margin heading
SPACE_EM = 0.14         # a wider gap between advance boxes is a word space
READER_GAP = 4          # generated characters leave small holes in a line's reader positions
IMAGE_PAGE_SHARE = 0.8  # one image over this share of a page: a scan, not a born-digital page


_LEADER = re.compile(r"[._\u2026]{5}|\u2026{2}")


@dataclass
class Char:
    text: str
    box: tuple[float, float, float, float]      # tight, PDF points: left, bottom, right, top
    loose: tuple[float, float, float, float]    # advance box
    origin: tuple[float, float]
    font: str
    index: int                                  # reader order
    map_error: bool
    em: float = 0.0                             # the type size on the page, in points
    program: str = ""                           # sha256 of the embedded font program; "" if the reader gives none
    face: int = 0                               # the reader's font object, comparable only within one page


@dataclass
class Line:
    chars: list[Char]                           # left to right, spaces included
    text: str | None = None
    reason: str | None = None
    ink: list[Char] = field(default_factory=list)
    brackets_turned: int = 0                    # brackets whose layer code was the other one than the ink
    brackets_from_ink: bool = False             # every bracket of the line was set from the ink
    signs_turned: int = 0                       # comparison signs whose layer code was the other one than the ink on the page

    @property
    def box(self):
        return (min(c.box[0] for c in self.ink), min(c.box[1] for c in self.ink),
                max(c.box[2] for c in self.ink), max(c.box[3] for c in self.ink))


def page_refusal(page) -> str | None:
    """Why a whole page is not taken, if so."""
    if page.get_rotation():
        return "rotated_page"
    width, height = page.get_size()
    has_text_object = False
    for obj in page.get_objects(max_depth=15):
        if obj.type == C.FPDF_PAGEOBJ_TEXT:
            has_text_object = True
        elif obj.type == C.FPDF_PAGEOBJ_IMAGE:
            left, bottom, right, top = obj.get_bounds()
            if (right - left) * (top - bottom) >= IMAGE_PAGE_SHARE * width * height:
                return "page_image"
    return None if has_text_object else "no_text_objects"


def _font_of(textpage, index, programs) -> tuple[int, str]:
    """(the font object's address, the sha256 of its program) for one character. A font's name doesn't identify it:
    one file can hold several fonts of one name."""
    text_object = C.FPDFText_GetTextObject(textpage.raw, index)
    font = C.FPDFTextObj_GetFont(text_object) if text_object else None
    if not font:
        return 0, ""
    face = ctypes.cast(font, ctypes.c_void_p).value
    if face not in programs:
        size, digest = ctypes.c_size_t(), ""
        if C.FPDFFont_GetFontData(font, None, 0, ctypes.byref(size)) and size.value:
            data = (ctypes.c_uint8 * size.value)()
            if C.FPDFFont_GetFontData(font, data, size.value, ctypes.byref(size)):
                digest = hashlib.sha256(bytes(data)).hexdigest()
        programs[face] = digest
    return face, programs[face]


def page_chars(page) -> list[Char]:
    textpage = page.get_textpage()
    out, programs = [], {}
    for i in range(textpage.count_chars()):
        code = C.FPDFText_GetUnicode(textpage.raw, i)
        if C.FPDFText_IsGenerated(textpage.raw, i) == 1 or code in (10, 13):
            continue
        text = chr(code) if code else "�"
        rect = C.FS_RECTF()
        C.FPDFText_GetLooseCharBox(textpage.raw, i, rect)
        x, y = ctypes.c_double(), ctypes.c_double()
        C.FPDFText_GetCharOrigin(textpage.raw, i, x, y)
        buffer, flags = ctypes.create_string_buffer(256), ctypes.c_int()
        C.FPDFText_GetFontInfo(textpage.raw, i, buffer, len(buffer), flags)
        matrix = C.FS_MATRIX()
        size = C.FPDFText_GetFontSize(textpage.raw, i)
        if C.FPDFText_GetMatrix(textpage.raw, i, matrix):
            size *= math.hypot(matrix.c, matrix.d)
        loose, tight = (rect.left, rect.bottom, rect.right, rect.top), tuple(textpage.get_charbox(i))
        if abs(loose[0] - tight[0]) < .01 and abs(loose[2] - tight[2]) < .01 and -.3 * size < tight[0] - x.value < .6 * size:
            # no advance width for this glyph (seen on mirrored brackets): take it as symmetric about its ink
            bearing = max(0.0, tight[0] - x.value)
            loose = (tight[0] - bearing, loose[1], tight[2] + bearing, loose[3])
        em = size if size > 1.5 else (rect.top - rect.bottom) / 1.2     # some producers report no usable size
        face, program = _font_of(textpage, i, programs)
        out.append(Char(text, tight, loose, (x.value, y.value),
                        buffer.value.decode("utf-8", "replace"), i,
                        C.FPDFText_HasUnicodeMapError(textpage.raw, i) == 1, max(1.0, em), program, face))
    return out


def _em(char: Char) -> float:
    return char.em or max(1.0, (char.loose[3] - char.loose[1]) / 1.2)


def _dedupe(chars):
    """Fake bold draws a glyph twice in nearly one place."""
    kept = []
    for c in chars:
        if any(c.text == k.text and abs(c.origin[0] - k.origin[0]) < .6 and abs(c.origin[1] - k.origin[1]) < .6
               for k in kept[-6:]):
            continue
        kept.append(c)
    return kept


def _baselines(chars):
    rows = []
    for c in sorted(chars, key=lambda c: -c.origin[1]):
        if rows and abs(rows[-1][0].origin[1] - c.origin[1]) <= .2 * _em(rows[-1][0]):
            rows[-1].append(c)
        else:
            rows.append([c])
    return rows


def _segments(row):
    row = sorted(row, key=lambda c: (c.loose[0] + c.loose[2]) / 2)
    segment, right = [], None
    for c in row:
        if c.text.isspace():
            segment.append(c)
            continue
        if right is not None and c.loose[0] - right > SPLIT_EM * _em(c):
            yield segment
            segment = []
        segment.append(c)
        right = c.loose[2] if right is None or not segment[:-1] else max(right, c.loose[2])
    if segment:
        yield segment


def _visual(segment) -> str:
    """Left to right, with a word space wherever the glyphs leave one. The layer's own space characters are not used:
    producers place some of them on the wrong side of a neighbouring bracket, or leave them out."""
    parts, right = [], None
    for c in segment:
        if c.text.isspace():
            continue
        if right is not None and c.loose[0] - right > SPACE_EM * _em(c):
            parts.append(" ")
        parts.append(c.text)
        right = c.loose[2]
    return collapse("".join(parts))


def letter_spaced(text: str) -> bool:
    tokens = text.split()
    return len(tokens) >= 4 and sum(len(t) == 1 and t.isalpha() for t in tokens) >= .7 * len(tokens)


def _overlap_share(a, b):
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return w * h / small if w > 0 and h > 0 and small > 0 else 0.0


SIGN_PAIRS = {"<": ">", ">": "<", "≤": "≥", "≥": "≤", "⩽": "⩾", "⩾": "⩽"}
SIGN_SCALE = 6          # render scale (px per point) for reading a sign's shape
SIGN_RATIO = 1.35       # an angle's open side is this much taller than its apex side, or the shape is called unclear
_HEBREW_LETTER = re.compile("[א-ת]")


class _Ink:
    """The page rendered once; says which way a comparison sign is drawn. The layer's character code is not evidence:
    producers store the sign that is meant or the one that is drawn, and a right-to-left run draws "<" as ">"."""

    def __init__(self, page):
        self.page, self._ink = page, None

    def _grid(self):
        if self._ink is None:
            import numpy as np
            self._ink = np.asarray(self.page.render(scale=SIGN_SCALE, grayscale=True).to_numpy()) < 128
        return self._ink

    def _device(self, x: float, y: float) -> tuple[float, float]:
        """A point of the page in the rendered grid (the page's own origin, crop box and rotation are the reader's)."""
        width, height = self.page.get_size()
        dx, dy = ctypes.c_int(), ctypes.c_int()
        C.FPDF_PageToDevice(self.page.raw, 0, 0, round(width * SIGN_SCALE), round(height * SIGN_SCALE), 0, x, y, dx, dy)
        return dx.value, dy.value

    def open_side(self, char: Char) -> str | None:
        """"left" if the drawn mark opens to the left (a ">" shape), "right" for a "<" shape, None if the ink doesn't say."""
        ink = self._grid()
        height = ink.shape[0]
        left, bottom, right, top = char.box
        (xa, ya), (xb, yb) = self._device(left, top), self._device(right, bottom)
        x0, x1, y0, y1 = min(xa, xb) - 1, max(xa, xb) + 2, min(ya, yb) - 1, max(ya, yb) + 2
        if x0 < 0 or y0 < 0 or x1 > ink.shape[1] or y1 > height or x1 - x0 < 6 or y1 - y0 < 6:
            return None
        box = ink[y0:y1, x0:x1]
        rows, cols = box.any(axis=1), box.any(axis=0)
        if not rows.any():
            return None
        r0, r1 = rows.argmax(), len(rows) - rows[::-1].argmax()
        c0, c1 = cols.argmax(), len(cols) - cols[::-1].argmax()
        box = box[r0:r1, c0:c1]
        if char.text in "≤≥⩽⩾":
            box = box[: max(4, int(box.shape[0] * .7))]      # the bar under the angle is not part of the shape
        third = box.shape[1] // 3
        if third < 2:
            return None

        def extent(part):
            hit = part.any(axis=1)
            return 0 if not hit.any() else len(hit) - hit[::-1].argmax() - hit.argmax()

        a, b = extent(box[:, :third]), extent(box[:, -third:])
        if b > SIGN_RATIO * max(a, 1):
            return "right"
        if a > SIGN_RATIO * max(b, 1):
            return "left"
        return None


BRACKET_PAIRS = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{"}
BRACKET_SHIFT = .08     # the ends of a bracket lie this share of its width off its middle, or the shape is called unclear


def _bracket_side(ink: "_Ink", char: Char) -> str | None:
    """"right" if the drawn bracket opens to the right (a "(" "[" "{" shape), "left" for ")" "]" "}", None if the ink doesn't say:
    the strokes at the top and bottom of an opening bracket lie to the right of its middle."""
    grid = ink._grid()
    left, bottom, right, top = char.box
    (xa, ya), (xb, yb) = ink._device(left, top), ink._device(right, bottom)
    x0, x1, y0, y1 = min(xa, xb) - 1, max(xa, xb) + 2, min(ya, yb) - 1, max(ya, yb) + 2
    if x0 < 0 or y0 < 0 or x1 > grid.shape[1] or y1 > grid.shape[0] or x1 - x0 < 4 or y1 - y0 < 8:
        return None
    box = grid[y0:y1, x0:x1]
    rows, cols = box.any(axis=1), box.any(axis=0)
    if not rows.any():
        return None
    box = box[rows.argmax():len(rows) - rows[::-1].argmax(), cols.argmax():len(cols) - cols[::-1].argmax()]
    h, w = box.shape
    if h < 8 or w < 3:
        return None

    def centre(band):
        xs = band.sum(axis=0)
        return None if not xs.sum() else float((xs * range(len(xs))).sum() / xs.sum())

    top_c, mid_c, low_c = centre(box[: max(1, h // 5)]), centre(box[2 * h // 5: 3 * h // 5 + 1]), centre(box[-max(1, h // 5):])
    if None in (top_c, mid_c, low_c):
        return None
    shift = ((top_c + low_c) / 2 - mid_c) / w
    return "right" if shift > BRACKET_SHIFT else "left" if shift < -BRACKET_SHIFT else None


def drawn_brackets(chars: list[Char], ink: _Ink) -> tuple[list[Char], bool, int]:
    """The line's characters with each ( ) [ ] { } set to the one the page draws: (chars, every bracket read, count turned)."""
    out, turned, read = [], 0, True
    for c in chars:
        if c.text not in BRACKET_PAIRS:
            out.append(c)
            continue
        side = _bracket_side(ink, c)
        if side is None:
            read = False
            out.append(c)
            continue
        drawn = c.text if (side == "right") == (c.text in "([{") else BRACKET_PAIRS[c.text]
        turned += drawn != c.text
        out.append(replace(c, text=drawn))
    return out, read, turned


def drawn_signs(chars: list[Char], ink: _Ink) -> tuple[list[Char], str | None, int]:
    """The line's characters with each comparison sign set to the one the page draws: (chars, reason, count turned).
    A line with Hebrew letters whose sign can't be read from the ink is refused."""
    out, turned, hebrew = [], 0, bool(_HEBREW_LETTER.search("".join(c.text for c in chars)))
    for c in chars:
        if c.text not in SIGN_PAIRS:
            out.append(c)
            continue
        side = ink.open_side(c)
        if side is None:
            if hebrew:
                return chars, "sign_shape_unclear", 0
            out.append(c)
            continue
        drawn = c.text if (side == "right") == (c.text in "<≤⩽") else SIGN_PAIRS[c.text]
        turned += drawn != c.text
        out.append(replace(c, text=drawn))
    return out, None, turned


def _judge(line: Line, shape: _Ink | None = None):
    ink = line.ink
    if any(c.map_error or unicodedata.category(c.text) in ("Co", "Cn", "Cc", "Cs") or c.text == "�" for c in ink):
        return "unmapped_glyph"
    if is_pointed(clean_chars("".join(c.text for c in ink))):
        return "pointed"
    for i, a in enumerate(ink):
        for b in ink[i + 1:i + 3]:
            if _overlap_share(a.box, b.box) > .6:
                return "overlapping_glyphs"
    order = sorted(c.index for c in line.chars)
    if any(b - a > READER_GAP for a, b in zip(order, order[1:])):
        return "reader_order_gap"      # characters from far apart in the reader's order: likely two lines side by side
    chars = line.chars
    if shape is not None and any(c.text in SIGN_PAIRS for c in chars):
        chars, reason, line.signs_turned = drawn_signs(chars, shape)
        if reason:
            return reason
    if shape is not None and any(c.text in BRACKET_PAIRS for c in chars):
        fixed, read, line.brackets_turned = drawn_brackets(chars, shape)
        if read:
            chars, line.brackets_from_ink = fixed, True
        else:
            line.brackets_turned = 0
    visual = clean_chars(_visual(chars))
    if _LEADER.search(visual.replace(" ", "")):
        return "leader_run"
    by_reader = sorted((c for c in chars), key=lambda c: c.index)
    stream = clean_chars(collapse("".join(c.text for c in by_reader)))
    logical, reason = to_logical(visual, stream, brackets_fixed=line.brackets_from_ink)
    if reason:
        return reason
    logical = unicodedata.normalize("NFC", logical)
    if letter_spaced(logical):
        return "letter_spaced"
    if not has_text(logical):
        return "no_letters_or_digits"
    line.text = logical
    return None


def page_lines(page) -> list[Line]:
    chars = _dedupe(page_chars(page))
    lines, shape = [], _Ink(page)
    for row in _baselines(chars):
        for segment in _segments(row):
            ink = [c for c in segment if not c.text.isspace() and clean_chars(c.text)]
            if not ink:
                continue
            line = Line(segment, ink=ink)
            line.reason = _judge(line, shape)
            lines.append(line)
    return sorted(lines, key=lambda l: (-l.box[3], -l.box[2]))
