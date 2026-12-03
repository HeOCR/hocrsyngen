"""Recover a line's logical (reading) order from its left-to-right glyph order, and refuse when it isn't certain."""
from __future__ import annotations

import re
import unicodedata

from bidi.algorithm import get_display

_CONTROLS = dict.fromkeys(map(ord, "​‌‍‎‏؜﻿­‪‫‬‭‮"
                                    "⁦⁧⁨⁩"))
# characters a right-to-left run mirrors: brackets, and the comparison signs
_BRACKETS = str.maketrans("()[]{}<>≤≥⩽⩾", ")(][}{><≥≤⩾⩽")
# the layer may name a drawn bracket by its mirror (pdfium does so in a right-to-left run); a sign is never re-read this way:
# its shape was set from the ink before the order is taken
_ONLY_BRACKETS = str.maketrans("()[]{}", ")(][}{")
_PAIRS = {")": "(", "]": "[", "}": "{"}
_HEBREW = re.compile("[א-ת]")
_LATIN = re.compile("[A-Za-z]")
# two number groups with only neutral characters between them: the join whose order a page often can't settle
_NUMBER_JOIN = re.compile(r"\d[^\w֐-׿]*[\s–—\-/][^\w֐-׿]*\d")
_LTR_RUN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 .,:;/\\@_%+\-#&=?]*[A-Za-z0-9%])?")


def clean_chars(text: str) -> str:
    """Drop direction and zero-width controls; spell out Hebrew presentation forms."""
    text = text.translate(_CONTROLS)
    return "".join(unicodedata.normalize("NFKC", c) if "יִ" <= c <= "ﭏ" else c for c in text)


def is_pointed(text: str) -> bool:
    return any("֑" <= c <= "ׇ" and unicodedata.combining(c) for c in text)


def collapse(text: str) -> str:
    return " ".join(text.split())


def balanced(text: str) -> bool:
    stack = []
    for c in text:
        if c in "([{":
            stack.append(c)
        elif c in _PAIRS:
            if not stack or stack.pop() != _PAIRS[c]:
                return False
    return not stack


def display(logical: str) -> str:
    return get_display(logical, base_dir="R")


def _reverse_runs(visual: str) -> str:
    """Reverse the whole line, mirror its brackets, then turn each left-to-right run back."""
    flipped = visual[::-1].translate(_BRACKETS)
    return _LTR_RUN.sub(lambda m: m.group()[::-1], flipped)


def _preimages(visual: str, stream: str | None) -> set[str]:
    candidates = [display(visual), _reverse_runs(visual)]
    if stream:
        candidates.append(stream)
    return {c for c in candidates if display(c) == visual}


def to_logical(visual: str, stream: str | None = None, brackets_fixed: bool = False) -> tuple[str | None, str | None]:
    """(logical text, None), or (None, reason).

    `visual` is the line left to right as drawn; `stream` is the same line as the PDF reader orders it, if its letters
    match. A layer may name a drawn bracket by its shape or by its logical character; the reading that gives balanced
    brackets is taken, and a line whose brackets can't settle it is refused.
    """
    visual = collapse(visual)
    stream = collapse(stream) if stream else None
    if stream and sorted(stream.translate(_BRACKETS).replace(" ", "")) != sorted(
            visual.translate(_BRACKETS).replace(" ", "")):
        stream = None
    readings = [visual]
    if any(c in "()[]{}" for c in visual) and not brackets_fixed:
        readings.append(visual.translate(_ONLY_BRACKETS))
    found = set()
    for reading in readings:
        images = _preimages(reading, stream)
        if any(c in "()[]{}" for c in visual) and not brackets_fixed:
            images = {c for c in images if balanced(c)}
        found |= images
    if not found:
        return None, "brackets_unsettled" if any(c in "()[]{}" for c in visual) and not brackets_fixed else "order_unverified"
    if len(found) > 1:
        return None, "order_ambiguous"
    logical = found.pop()
    risky = bool(_NUMBER_JOIN.search(logical)) or bool(_LATIN.search(logical) and re.search(r"\d", logical))
    if risky and (not stream or stream.replace(" ", "") != logical.replace(" ", "")):
        return None, "number_join_unconfirmed"
    return logical, None


def has_text(text: str) -> bool:
    return bool(_HEBREW.search(text)) or sum(c.isdigit() for c in text) >= 3
