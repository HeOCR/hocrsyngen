"""Does a font file draw Hebrew vowel marks where they belong?

Two files of one family can differ: Tinos Regular draws every mark below the line beside its letter, Tinos Bold draws
them correctly. A font can also cover a mark and still hide it: Open Sans merges the holam dot into the letter's roof,
so a label would hold a dot the picture does not show. Neither case is a missing glyph, so the coverage check passes.

``mark_faults`` draws every letter with every vowel mark in one font file at one weight (Pillow with libraqm, as
render-lines does) and compares the mark's ink with the letter's. A mark is faulty when it is misplaced or hidden on at
least ``FAULT_SHARE`` of the letters it was tried on. The result names the file, never the family.
"""
from __future__ import annotations

from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFont

SIZE = 120
FAULT_SHARE = 0.2
HIDDEN_BELOW = 0.5   # a dot adding less ink than half of the font's own hiriq dot is not visible as a mark
_ORIGIN, _CANVAS = (270, 285), (540, 480)
_LETTERS = "אבגדהוזחטיכלמנסעפצקרשת"
_NARROW = "דוזירך"
_BELOW = {"\u05b0": "sheva", "\u05b1": "hataf segol", "\u05b2": "hataf patah", "\u05b3": "hataf qamats",
          "\u05b4": "hiriq", "\u05b5": "tsere", "\u05b6": "segol", "\u05b7": "patah", "\u05b8": "qamats",
          "\u05bb": "qubuts"}
_HOLAM, _DAGESH, _SHIN, _SIN = "\u05b9", "\u05bc", "\u05c1", "\u05c2"
VOWEL_MARKS = frozenset((*_BELOW, _HOLAM, _DAGESH, _SHIN, _SIN, "\u05c7"))


def has_vowel_marks(text: str) -> bool:
    return not VOWEL_MARKS.isdisjoint(text)


def _ink(font: ImageFont.FreeTypeFont, text: str) -> Image.Image:
    """The text's dark pixels as a 0/255 image."""
    img = Image.new("L", _CANVAS, 0)
    ImageDraw.Draw(img).text(_ORIGIN, text, font=font, fill=255, direction="rtl", language="he", anchor="rs")
    return img.point(lambda v: 255 if v > 127 else 0)


def _area(img: Image.Image) -> int:
    return img.histogram()[255]


def _added(font: ImageFont.FreeTypeFont, letter: str, base: Image.Image, mark: str) -> Image.Image:
    return ImageChops.subtract(_ink(font, letter + mark), base)


def _below_ok(letter: str, base: tuple[int, int, int, int], mark: tuple[int, int, int, int]) -> bool:
    width = max(base[2] - base[0], 0.35 * SIZE)
    offset = ((mark[0] + mark[2]) - (base[0] + base[2])) / 2 / width
    return abs(offset) <= (0.62 if letter in _NARROW else 0.42) and (letter == "ק" or mark[3] > base[3])


@lru_cache(maxsize=256)
def mark_faults(path: str, weight: int | None = None) -> dict[str, float]:
    """{mark name: share of letters on which it is misplaced or hidden}, for the faulty marks only. Empty = sound."""
    from .line_render import _font, _require_raqm  # noqa: PLC0415 - line_render imports this module
    _require_raqm()
    font = _font(path, SIZE, weight)
    bases = {letter: _ink(font, letter) for letter in _LETTERS}
    boxes = {letter: img.getbbox() for letter, img in bases.items()}
    if not all(boxes.values()):
        raise ValueError(f"{path}: the font draws no ink for {[c for c, b in boxes.items() if not b]}")
    dots = sorted(_area(_added(font, letter, bases[letter], "\u05b4")) for letter in "אבהחמת")
    dot = max(1, dots[len(dots) // 2])
    shares: dict[str, float] = {}
    for mark, name in _BELOW.items():
        bad = 0
        for letter in _LETTERS:
            box = _added(font, letter, bases[letter], mark).getbbox()
            bad += box is None or not _below_ok(letter, boxes[letter], box)
        shares[name] = bad / len(_LETTERS)
    for mark, name, letters in ((_HOLAM, "holam", _LETTERS.replace("ו", "")), (_DAGESH, "dagesh", "בגדהוזטיכלמנספצקשת"),
                                (_SHIN, "shin dot", "ש"), (_SIN, "sin dot", "ש")):
        hidden = sum(_area(_added(font, letter, bases[letter], mark)) < HIDDEN_BELOW * dot for letter in letters)
        shares[name] = hidden / len(letters)
    return {name: round(share, 2) for name, share in shares.items() if share >= FAULT_SHARE}


def describe(faults: dict[str, float]) -> str:
    return ", ".join(f"{name} on {share:.0%} of letters" for name, share in faults.items())
