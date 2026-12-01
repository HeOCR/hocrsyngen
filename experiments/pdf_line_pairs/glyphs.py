"""Does each drawn glyph look like the character the text layer says it is?

For every (font, character) pair a document uses, the drawn ink is compared with that character and every other in a
set of pinned reference faces: the shape, and where it sits against the baseline and the type size. It is a template
comparison of single glyphs, a simple classifier used to accept the PDF's character map as truth. It sees only the
source PDF's own render, never a capture, and reads no line. Only letters and digits are compared; punctuation isn't.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HEBREW = "אבגדהוזחטיךכלםמןנסעףפץצקרשת"
DIGITS = "0123456789"
LATIN = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
ALPHABET = HEBREW + DIGITS + LATIN
SIDE, EM_PX, SAMPLES = 32, 96, 12
SCORE_CACHE = 20_000    # shapes whose scores are remembered, about 150 MB at most
# The reference faces, pinned: printed text faces only (a handwriting or display face would let almost any shape pass).
PINS = json.loads((Path(__file__).parent / "reference_faces.json").read_text())
# a pair fails when another character explains its ink better by more than MARGIN, or nothing like the claimed
# character looks like it (below FLOOR). Set on made-up pages; fixed before any real batch.
MARGIN, FLOOR = 0.10, 0.45
SURE_USES = 3       # a failing pair used this often rejects the document; a rarer one only drops its lines


def _normalise(mask: np.ndarray) -> np.ndarray:
    h, w = mask.shape
    scale = (SIDE - 4) / max(h, w)
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    small = Image.fromarray((mask * 255).astype(np.uint8)).resize(size, Image.Resampling.BILINEAR)
    canvas = Image.new("L", (SIDE, SIDE))
    canvas.paste(small, ((SIDE - size[0]) // 2, (SIDE - size[1]) // 2))
    v = np.asarray(canvas, np.float32)
    v = v + np.roll(v, 1, 0) + np.roll(v, -1, 0) + np.roll(v, 1, 1) + np.roll(v, -1, 1)
    v -= v.mean()
    return (v / (np.linalg.norm(v) or 1.0)).ravel()


def shape(mask: np.ndarray, top: float, baseline: float, em: float):
    """(normalised ink, rise above the baseline, drop below it, width) with sizes in ems; None for no ink."""
    ys, xs = np.nonzero(mask)
    if len(ys) < 4:
        return None
    cut = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    return (_normalise(cut), (baseline - (top + ys.min())) / em, ((top + ys.max() + 1) - baseline) / em,
            cut.shape[1] / em)


class References:
    def __init__(self, font_paths):
        self.table = {}                      # character -> (ink matrix, rise, drop, width) over the faces
        self._scored = {}                    # a bounded memory of scores(), by shape
        rows = defaultdict(list)
        for path in sorted(map(Path, font_paths)):
            font = ImageFont.truetype(str(path), EM_PX, layout_engine=ImageFont.Layout.BASIC)
            missing = self._draw(font, "\U000f0000")
            for char in ALPHABET:
                drawn = self._draw(font, char)
                if drawn is None or (missing is not None and drawn[0].shape == missing[0].shape
                                     and np.array_equal(drawn[0], missing[0])):
                    continue
                found = shape(drawn[0], drawn[1], 0.0, EM_PX)
                if found:
                    rows[char].append(found)
        for char, found in rows.items():
            self.table[char] = (np.stack([f[0] for f in found]), np.array([f[1] for f in found]),
                                np.array([f[2] for f in found]), np.array([f[3] for f in found]))
        if not set(HEBREW + DIGITS) <= set(self.table):
            raise ValueError("The reference faces must cover the Hebrew letters and the digits")

    @staticmethod
    def _draw(font, char):
        """(ink mask, its top relative to the baseline in pixels)."""
        left, top, right, bottom = font.getbbox(char, anchor="ls")
        if right <= left or bottom <= top:
            return None
        image = Image.new("L", (int(right - left) + 2, int(bottom - top) + 2))
        ImageDraw.Draw(image).text((1 - left, 1 - top), char, font=font, fill=255, anchor="ls")
        return np.asarray(image) > 110, top - 1

    def scores(self, found) -> dict[str, float]:
        ink, rise, drop, width = found
        # the same drawn glyph recurs page after page; the score depends on these values alone
        key = (ink.tobytes(), float(rise), float(drop), float(width))
        if key in self._scored:
            return self._scored[key]
        if len(self._scored) >= SCORE_CACHE:
            self._scored.clear()
        out = self._scored[key] = {}
        for char, (inks, rises, drops, widths) in self.table.items():
            s = inks @ ink - .8 * np.abs(rises - rise) - .8 * np.abs(drops - drop) - .3 * np.abs(widths - width)
            out[char] = float(s.max())
        return out


@lru_cache(maxsize=4)
def references(font_dir: str) -> References:
    return References(reference_files(font_dir))


def reference_files(font_dir) -> list[Path]:
    """Exactly the pinned faces, each matching its pin; anything missing or different stops."""
    found = {p.name: p for p in Path(font_dir).rglob("*") if p.name in PINS}
    wrong = [n for n in PINS if n not in found or hashlib.sha256(found[n].read_bytes()).hexdigest() != PINS[n]]
    if wrong:
        raise ValueError(f"reference faces missing or different from their pins: {sorted(wrong)}")
    return [found[n] for n in sorted(PINS)]


def instance_fails(refs, char, shape) -> bool:
    """Whether one drawn glyph fails the comparison on its own, by pair_verdicts' margin and floor. A pair's verdict is
    the median of a few sampled shapes, so a wrong glyph inside a passing pair is outvoted; this looks at every one.
    A character the references can't compare doesn't fail here, as in pair_verdicts; a glyph with too little ink to
    compare does."""
    if char not in refs.table:
        return False
    if shape is None:
        return True
    scores = refs.scores(shape)
    rival = max(v for c, v in scores.items() if c != char)
    return scores[char] - rival < -MARGIN or scores[char] < FLOOR


class Samples:
    """The shapes the verdicts need, in bounded memory: the first SAMPLES per (font, character), and how often each
    pair was used. A long document has millions of glyphs."""

    def __init__(self):
        self.shapes, self.uses = {}, Counter()

    def add(self, pair, found) -> None:
        self.uses[pair] += 1
        kept = self.shapes.setdefault(pair, [])
        if len(kept) < SAMPLES:
            kept.append(found)


def pair_verdicts(samples: Samples, refs: References) -> dict:
    """Returns {(font, character): {uses, margin, score, fails, closest}}."""
    out = {}
    for (font, char), found in samples.shapes.items():
        if char not in refs.table:
            continue
        margins, own, rivals = [], [], defaultdict(int)
        for one in found:
            scores = refs.scores(one)
            rival = max((c for c in scores if c != char), key=scores.get)
            margins.append(scores[char] - scores[rival])
            own.append(scores[char])
            rivals[rival] += 1
        margin, score = float(np.median(margins)), float(np.median(own))
        out[(font, char)] = {"uses": samples.uses[(font, char)], "margin": round(margin, 3), "score": round(score, 3),
                             "closest": max(rivals, key=rivals.get), "fails": margin < -MARGIN or score < FLOOR}
    return out


# style words, and the foundry's "MT" and "PS" marks, which one name of a family carries and another doesn't
# (ArialMT and Arial-BoldMT; TimesNewRomanPSMT and TimesNewRomanPS-BoldMT)
_STYLE = re.compile(r"(regular|bold|italic|oblique|medium|light|book|mt|ps)$")


def family(font_name: str) -> str:
    """A font name without its subset prefix and style words: coarser than the name, so distrust spreads further."""
    base = re.sub(r"[^a-z0-9]", "", re.split(r"[-,]", re.sub(r"^[A-Z]{6}\+", "", font_name))[0].lower())
    while _STYLE.search(base) and _STYLE.sub("", base):
        base = _STYLE.sub("", base)
    return base or font_name


class FontChecks:
    """The same verdicts for finer units than a font's name, on top of the by-name ones: one file can hold several fonts
    of one name, and only the first SAMPLES shapes of a pair are looked at, so by name alone a faulty font can hide
    behind a sound one. Two units, each with its own samples: the embedded font program across the whole check, and
    each font object on each page (one program can come with two different Unicode maps). These only ever add
    refusals."""

    def __init__(self, refs, pages_alone=False):
        self.refs, self.pages_alone = refs, pages_alone
        self._programs, self._page = Samples(), Samples()
        self._page_names, self._page_programs = Samples(), Samples()
        self._failed = {"program": {}, "font_object": {}}      # unit -> {key: verdict}
        if pages_alone:                                        # also each page judged by itself, by name and program
            self._failed |= {"page_name": {}, "page_program": {}}

    def add(self, number, char, shape) -> None:
        self._programs.add(((char.font, char.program), char.text), shape)
        self._page.add(((char.font, char.program, char.face), char.text), shape)
        if self.pages_alone:
            self._page_names.add(((char.font,), char.text), shape)
            self._page_programs.add(((char.font, char.program), char.text), shape)

    def _judge(self, unit, samples, where) -> None:
        for (key, char), verdict in pair_verdicts(samples, self.refs).items():
            if verdict["fails"]:
                self._failed[unit][where, key, char] = verdict

    def end_page(self, number) -> None:
        """A page's font objects are judged, and their samples dropped, when the page ends."""
        self._judge("font_object", self._page, number)
        self._page = Samples()
        if self.pages_alone:
            self._judge("page_name", self._page_names, number)
            self._judge("page_program", self._page_programs, number)
            self._page_names, self._page_programs = Samples(), Samples()

    def finish(self) -> None:
        self._judge("program", self._programs, None)

    def failed(self, number, char) -> bool:
        return ((None, (char.font, char.program), char.text) in self._failed["program"]
                or (number, (char.font, char.program, char.face), char.text) in self._failed["font_object"])

    def sure(self) -> bool:
        """Whether the failing units of one kind add up to SURE_USES for one character of one font name: splitting a
        font into copies mustn't keep its uses apart."""
        for failures in self._failed.values():
            uses = Counter()
            for (_, key, char), verdict in failures.items():
                uses[key[0], char] += verdict["uses"]
            if any(total >= SURE_USES for total in uses.values()):
                return True
        return False

    def failing_names(self) -> set:
        return {key[0] for failures in self._failed.values() for _, key, _ in failures}

    def report(self) -> list:
        return [{"unit": unit, "font": key[0], "program_sha256": key[1] if len(key) > 1 else None, "page": where,
                 "char": char, **verdict}
                for unit, failures in self._failed.items() for (where, key, char), verdict in failures.items()]
