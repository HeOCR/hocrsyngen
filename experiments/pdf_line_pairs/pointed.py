"""Pointed lines: where each vowel point belongs, and whether its drawn shape is the one the text layer names.

Off unless a clearance asks for it (`pointed_lines`). A pointed line is kept only if all of this holds, from the PDF's
text layer and the source render alone (no model or recognizer):

1. **Order.** The letters, with the points taken off, pass the same logical-order check as any line.
2. **Placement, by position.** First, each point must have a box of its own: where a producer writes a letter and its
   points as one cluster (Chrome's PDF output does), nothing says where a point is, and the line is refused
   (`mark_has_no_own_box`). Then: A point belongs to the one letter whose advance holds the point's centre (a holam may
   also sit just past its letter's left edge). If no letter or more than one could take it, the line is dropped. This
   rests on position alone: the PDF library orders this text by where it lies, so its order says nothing independent.
   What is labelled is what is drawn: a point drawn under another letter is that letter's point on the page.
3. **Legal.** One vowel, one dagesh, one meteg or rafe a letter at most; shin and sin dots only on shin, never both;
   no vowels on final mem, nun, pe or tsadi; a shin whose only dot is a left holam is refused (its dot can't be told
   from a sin dot).
4. **Where the ink is.** Vowels just below the baseline (inside final kaf), holam, shin, sin and rafe just above, dagesh within
   the letter's height; the shin dot on shin's right, the sin dot on its left.
5. **What the ink looks like.** The point's drawn parts must have the named sign's arrangement: how many pieces, how
   they stand to each other, and a bar against a bar with a stem. A wrong character map between two signs that look
   and sit alike would pass; the signs that do are listed in the README.

A mark that no line can take is kept as a piece of its own, so that a line beside it is refused for the ink in its crop
rather than labelled without it.
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

import cv2
import numpy as np

HEBREW = re.compile("[א-ת]")
SHEVA, HATAF_SEGOL, HATAF_PATAH, HATAF_QAMATS, HIRIQ, TSERE, SEGOL, PATAH, QAMATS = (chr(c) for c in range(0x5B0, 0x5B9))
HOLAM, HOLAM_VAV, QUBUTS, DAGESH, METEG, RAFE = "ֹ", "ֺ", "ֻ", "ּ", "ֽ", "ֿ"
SHIN_DOT, SIN_DOT, QAMATS_QATAN = "ׁ", "ׂ", "ׇ"
BELOW = {SHEVA, HATAF_SEGOL, HATAF_PATAH, HATAF_QAMATS, HIRIQ, TSERE, SEGOL, PATAH, QAMATS, QUBUTS, QAMATS_QATAN, METEG}
HOLAMS = {HOLAM, HOLAM_VAV}
HIGH = HOLAMS | {SHIN_DOT, SIN_DOT, RAFE}
MARKS = BELOW | HIGH | {DAGESH}
VOWELS = (BELOW - {METEG}) | HOLAMS
NO_VOWEL = set("םןףץ")
FINAL_KAF, SHIN, VAV = "ך", "ש", "ו"
# in ems, set on made-up pages
LIMITS = {"edge_slack": .02, "holam_slack": .22, "row_reach": .75, "below_top": .06, "below_bottom": .55, "high_bottom": .42,
          "high_top": 1.1,
          "fragment_gap": 2.0, "dagesh_low": .03, "dagesh_high": .62, "dot_size": .24, "part_px": 3}


def is_mark(text: str) -> bool:
    return len(text) == 1 and "֑" <= text <= "ׇ" and unicodedata.combining(text) > 0


def strip_marks(text: str) -> str:
    return "".join(c for c in text if not is_mark(c))


def held_out_families() -> list[str]:
    path = Path(__file__).parents[2] / "src/hocrsyngen/data/fonts_excluded.json"
    return [re.sub("[^a-z0-9]", "", f["family"].lower()) for f in json.loads(path.read_text(encoding="utf-8"))["families"]]


def font_refusal(fonts) -> str | None:
    """A pointed line must be in fonts that can be named, none of them held out for evaluation."""
    held = held_out_families()
    for name in fonts:
        bare = re.sub("[^a-z0-9]", "", name.split("+", 1)[-1].lower())
        if len(bare) < 3 or re.fullmatch("(cidfont)?f?\\d+", bare):
            return "font_unnamed"
        if any(family in bare for family in held):
            return "held_out_font"
    return None


# ---------------------------------------------------------------- placement

def has_no_own_box(marks, letters) -> bool:
    """Some producers write a letter and its points as one cluster, and the PDF library then deals the cluster's box out
    among its characters: a "point" as tall as its letter, top and bottom alike. Such a box places nothing."""
    return any(abs(m.box[1] - c.box[1]) < .2 and abs(m.box[3] - c.box[3]) < .2
               and abs((m.box[0] + m.box[2]) - (c.box[0] + c.box[2])) / 2 < 1.2 * c.em for m in marks for c in letters)

def _centre(char):
    return (char.box[0] + char.box[2]) / 2, (char.box[1] + char.box[3]) / 2


def _reach(mark, letter) -> bool:
    """May this point belong to this letter, by position alone?"""
    em = letter.em
    x, y = _centre(mark)
    if abs(y - letter.origin[1]) > 1.2 * em:
        return False
    left, right = letter.loose[0] - LIMITS["edge_slack"] * em, letter.loose[2] + LIMITS["edge_slack"] * em
    if mark.text in HOLAMS:
        left -= LIMITS["holam_slack"] * em
    return left <= x <= right


def attach(letters, marks) -> tuple[dict | None, str | None]:
    """({letter position in `letters`: [mark chars]}, None) or (None, reason). `letters` are Hebrew letter chars."""
    taken = {}
    for mark in marks:
        homes = [i for i, letter in enumerate(letters) if _reach(mark, letter)]
        if not homes:
            return None, "mark_without_letter"
        if len(homes) > 1:
            return None, "mark_between_letters"
        taken.setdefault(homes[0], []).append(mark)
    return taken, None


def legal(letter: str, signs: list[str]) -> str | None:
    if sum(s in VOWELS for s in signs) > 1 or len(signs) != len(set(signs)) or sum(s in (METEG, RAFE) for s in signs) > 1:
        return "mark_combination"
    if {SHIN_DOT, SIN_DOT} <= set(signs) or (set(signs) & {SHIN_DOT, SIN_DOT} and letter != SHIN):
        return "mark_combination"
    if letter in NO_VOWEL and set(signs) & VOWELS:
        return "mark_combination"
    if set(signs) & HOLAMS and letter == SHIN and not set(signs) & {SHIN_DOT, SIN_DOT}:
        return "shin_dot_unsure"
    return None


def place_refusal(letter, mark) -> str | None:
    """Does the mark's ink sit where its sign sits on this letter? PDF points, y upward."""
    em, base = letter.em, letter.origin[1]
    x, y = _centre(mark)
    sign = mark.text
    if sign in BELOW:
        top = base + (.62 * em if letter.text == FINAL_KAF else LIMITS["below_top"] * em)
        ok = base - LIMITS["below_bottom"] * em <= y <= top
    elif sign in HIGH:
        ok = base + LIMITS["high_bottom"] * em <= y <= base + LIMITS["high_top"] * em
        middle = (letter.box[0] + letter.box[2]) / 2
        if sign == SHIN_DOT:
            ok = ok and x > middle
        if sign == SIN_DOT:
            ok = ok and x < middle
    else:                                                      # dagesh
        ok = base + LIMITS["dagesh_low"] * em <= y <= base + LIMITS["dagesh_high"] * em
    return None if ok else "mark_position"


# ---------------------------------------------------------------- shape

def _parts(mask):
    count, labels, stats, middles = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    return [{"x": float(middles[i][0]), "y": float(middles[i][1]), "w": int(stats[i][2]), "h": int(stats[i][3]),
             "mask": labels[stats[i][1]:stats[i][1] + stats[i][3], stats[i][0]:stats[i][0] + stats[i][2]] == i}
            for i in range(1, count) if stats[i][4] >= LIMITS["part_px"]]


def _dot(part) -> bool:
    return .5 <= part["w"] / part["h"] <= 2.0


def _stem(part) -> bool | None:
    """True for a bar with a stem under it (qamats), False for a plain bar (patah), None if it is neither."""
    mask = part["mask"]
    if part["w"] / part["h"] < .6 or part["h"] < 2:
        return None
    widths = np.array([(np.flatnonzero(row)[-1] - np.flatnonzero(row)[0] + 1) if row.any() else 0 for row in mask])
    top, low = widths[:max(1, len(widths) // 3)].max(), np.median(widths[-max(1, len(widths) // 3):])
    if low <= .6 * top:
        return True
    return False if low >= .8 * top and part["w"] / part["h"] >= 1.8 else None


def _vertical(a, b) -> bool:
    return abs(a["y"] - b["y"]) > 1.5 * abs(a["x"] - b["x"])


def _level(a, b) -> bool:
    return abs(a["x"] - b["x"]) > 1.5 * abs(a["y"] - b["y"])


def _segol(parts) -> bool:
    if len(parts) != 3 or not all(map(_dot, parts)):
        return False
    a, b, low = sorted(parts, key=lambda p: p["y"])
    return _level(a, b) and min(a["x"], b["x"]) < low["x"] < max(a["x"], b["x"]) and low["y"] - max(a["y"], b["y"]) > 1


def shape_ok(sign: str, mask, em_px: float) -> bool:
    parts = _parts(mask)
    if sign in HOLAMS | {HIRIQ, DAGESH, SHIN_DOT, SIN_DOT}:
        return len(parts) == 1 and _dot(parts[0]) and max(parts[0]["w"], parts[0]["h"]) <= LIMITS["dot_size"] * em_px
    if sign == SHEVA:
        return len(parts) == 2 and all(map(_dot, parts)) and _vertical(*parts)
    if sign == TSERE:
        return len(parts) == 2 and all(map(_dot, parts)) and _level(*parts)
    if sign == SEGOL:
        return _segol(parts)
    if sign == QUBUTS:
        if len(parts) != 3 or not all(map(_dot, parts)):
            return False
        a, b, c = sorted(parts, key=lambda p: p["x"])
        return a["y"] + 1 < b["y"] < c["y"] - 1                # falling from left to right
    if sign in (PATAH, RAFE):
        return len(parts) == 1 and _stem(parts[0]) is False
    if sign in (QAMATS, QAMATS_QATAN):
        return len(parts) == 1 and _stem(parts[0]) is True
    if sign == METEG:
        return len(parts) == 1 and parts[0]["h"] / parts[0]["w"] >= 1.8
    if sign in (HATAF_PATAH, HATAF_QAMATS, HATAF_SEGOL):       # a sheva at the right, the vowel at its left
        if len(parts) < 3:
            return False
        ordered = sorted(parts, key=lambda p: p["x"])
        sheva, vowel = ordered[-2:], ordered[:-2]
        if not (all(map(_dot, sheva)) and _vertical(*sheva)):
            return False
        if sign == HATAF_SEGOL:
            return _segol(vowel)
        return len(vowel) == 1 and _stem(vowel[0]) is (sign == HATAF_QAMATS)
    return False


def ink_refusal(line, changed, to_pixel) -> str | None:
    """The shape check, on the text-on / text-off difference of the source render."""
    for mark in line.ink:
        if not is_mark(mark.text):
            continue
        (x0, y0), (x1, y1) = to_pixel(mark.box[0], mark.box[3]), to_pixel(mark.box[2], mark.box[1])
        window = changed[max(0, int(np.floor(y0))):int(np.ceil(y1)), max(0, int(np.floor(x0))):int(np.ceil(x1))]
        em_px = abs(to_pixel(0, mark.em)[1] - to_pixel(0, 0)[1])
        if not window.size or not shape_ok(mark.text, window, em_px):
            return "mark_shape"
    return None


# ---------------------------------------------------------------- the label

def label(skeleton: str, letters, taken) -> str | None:
    """The logical text: `skeleton` is the line's checked logical text without points; `letters` its Hebrew letter chars.
    Hebrew letters keep right-to-left order on the page, so the k-th letter read is the k-th from the right."""
    from_right = sorted(range(len(letters)), key=lambda i: -(letters[i].loose[0] + letters[i].loose[2]))
    out, k = [], 0
    for char in skeleton:
        out.append(char)
        if HEBREW.match(char):
            if k >= len(from_right) or letters[from_right[k]].text != char:
                return None
            signs = [m.text for m in taken.get(from_right[k], [])]
            out.extend(sorted(signs, key=unicodedata.combining))
            k += 1
    return unicodedata.normalize("NFC", "".join(out)) if k == len(letters) else None
