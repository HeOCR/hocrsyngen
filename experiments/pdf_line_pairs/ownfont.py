"""The second opinion on a near miss: is the drawn ink the glyph the PDF's own embedded font gives that character?

The reference faces can't cover every design. A digit drawn at the height of the Hebrew letters, a samekh that is
nearly a Latin o, or an unusual letter form can lose narrowly to another character although the layer is right. Only
such a near miss (glyphs.pair_verdicts) is looked at again, and only against a font program the file really embeds,
through that program's own Unicode character map. It is not independent evidence about the map: a producer could write
the program's map from the same wrong text layer, and then the embedded glyph always agrees. So a clear miss is never
looked at again, and one condition rests on nothing in the file: by ink shape alone, with no size or position terms, the
reference faces must rank the claimed character first among all their characters (shape_lead).
"""
from __future__ import annotations

import ctypes
import hashlib
import io

import numpy as np
import pypdfium2.raw as C
from fontTools.ttLib import TTFont
from PIL import ImageFont

from . import glyphs

# a near miss: the claimed character still looks like itself (glyphs.FLOOR) and its rival wins by no more than this
NEAR_MARGIN = 0.20
# the embedded glyph must match the ink this well, and sit this close (in ems) to where the ink sits
OWN_INK, OWN_SHIFT = 0.90, 0.05


class Programs:
    """The embedded font programs met in one document, and the glyphs drawn from them."""

    def __init__(self):
        self._data, self._glyphs = {}, {}

    def add_data(self, data: bytes) -> str:
        key = hashlib.sha256(data).hexdigest()
        self._data.setdefault(key, data)
        return key

    def add(self, textpage, index: int) -> str | None:
        """A key for the program that draws the character at `index`; None unless the file embeds it."""
        obj = C.FPDFText_GetTextObject(textpage.raw, index)
        font = C.FPDFTextObj_GetFont(obj) if obj else None
        if not font or C.FPDFFont_GetIsEmbedded(font) != 1:      # else pdfium would hand over a substitute
            return None
        size = ctypes.c_size_t(0)
        C.FPDFFont_GetFontData(font, None, 0, ctypes.byref(size))
        if not size.value:
            return None
        data = (ctypes.c_uint8 * size.value)()
        if not C.FPDFFont_GetFontData(font, data, size.value, ctypes.byref(size)):
            return None
        return self.add_data(bytes(data))

    def glyph(self, key: str, char: str):
        """glyphs.shape of the glyph this program's Unicode map gives `char`; None if it has no such map or glyph."""
        if (key, char) not in self._glyphs:
            found = None
            try:
                cmap = TTFont(io.BytesIO(self._data[key]), lazy=True).getBestCmap()
                if cmap and ord(char) in cmap:
                    face = ImageFont.truetype(io.BytesIO(self._data[key]), glyphs.EM_PX,
                                              layout_engine=ImageFont.Layout.BASIC)
                    drawn = glyphs.References._draw(face, char)
                    if drawn is not None:
                        found = glyphs.shape(drawn[0], drawn[1], 0.0, glyphs.EM_PX)
            except Exception:      # a damaged, bare CFF or otherwise unreadable program gives no second opinion
                found = None
            self._glyphs[(key, char)] = found
        return self._glyphs[(key, char)]


def _match(program_glyphs, drawn):
    """Median (ink agreement, rise difference, drop difference) of the samples against their programs' glyphs."""
    rows = [(float(one[0] @ own[0]), abs(one[1] - own[1]), abs(one[2] - own[2]))
            for own, one in zip(program_glyphs, drawn, strict=True)]
    return [round(float(v), 3) for v in np.median(np.array(rows), axis=0)]


def shape_lead(refs, char: str, drawn: list) -> float:
    """Median over the samples of (the claimed character's best ink agreement in any reference face) minus (the best of
    any other character's). Zero or more: by shape alone the claimed character ranks first."""
    leads = []
    for one in drawn:
        ink = {c: float((row[0] @ one[0]).max()) for c, row in refs.table.items()}
        leads.append(ink[char] - max(v for c, v in ink.items() if c != char))
    return float(np.median(leads))


def confirms(programs: Programs, refs, char: str, verdict: dict, drawn: list, keys: list) -> dict | None:
    """The evidence for taking a failed pair after all, or None. `keys[i]` is the program that drew `drawn[i]`."""
    if verdict["score"] < glyphs.FLOOR or verdict["margin"] < -NEAR_MARGIN:
        return None
    if not drawn or len(keys) != len(drawn) or None in keys:
        return None
    lead = shape_lead(refs, char, drawn)
    if lead < 0:
        return None
    own = [programs.glyph(key, char) for key in keys]
    if any(g is None for g in own):
        return None
    ink, rise, drop = _match(own, drawn)
    if ink < OWN_INK or rise > OWN_SHIFT or drop > OWN_SHIFT:
        return None
    rival = [programs.glyph(key, verdict["closest"]) for key in keys]
    rival_ink = _match(rival, drawn)[0] if all(g is not None for g in rival) else None
    if rival_ink is not None and rival_ink >= ink:
        return None
    return {"reference_ink_lead": round(lead, 3), "own_ink": ink, "own_rise_difference": rise, "own_drop_difference": drop, "own_rival_ink": rival_ink}
