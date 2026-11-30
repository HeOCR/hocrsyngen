"""The second opinion on a near miss, on made-up fonts and pages (invented sentences only)."""
import io

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as C
from fontTools.pens.transformPen import TransformPen
from fontTools.pens.ttGlyphPen import TTGlyphPen
from fontTools.ttLib import TTFont as FontFile
from PIL import ImageFont

from experiments.pdf_line_pairs import build, glyphs, ownfont
from tests.test_pdf_line_pairs import FACE, FONTS


def _font_bytes(change=None):
    font = FontFile(str(FACE))
    if change:
        change(font)
    data = io.BytesIO()
    font.save(data)
    return data.getvalue()


def _drawn(data, char):
    face = ImageFont.truetype(io.BytesIO(data), glyphs.EM_PX, layout_engine=ImageFont.Layout.BASIC)
    ink, top = glyphs.References._draw(face, char)
    return glyphs.shape(ink, top, 0.0, glyphs.EM_PX)


def _swap(a, b):
    def change(font):
        for cmap in {id(t.cmap): t.cmap for t in font["cmap"].tables}.values():
            if ord(a) in cmap and ord(b) in cmap:
                cmap[ord(a)], cmap[ord(b)] = cmap[ord(b)], cmap[ord(a)]
    return change


def _ask(char, drawn, data, margin=-0.15, score=0.7, closest="s", keys=1):
    programs = ownfont.Programs()
    key = programs.add_data(data) if data else None
    verdict = {"margin": margin, "score": score, "closest": closest}
    return ownfont.confirms(programs, glyphs.references(str(FONTS)), char, verdict, [drawn] * 3, [key] * 3 if keys else [key, key, None])


def test_a_near_miss_is_taken_only_with_the_programs_own_matching_glyph():
    data = _font_bytes()
    five = _drawn(data, "5")
    assert _ask("5", five, data)["own_ink"] > .99
    assert _ask("5", five, data, margin=-ownfont.NEAR_MARGIN - .01) is None      # a clear miss stays failed
    assert _ask("5", five, data, score=glyphs.FLOOR - .01) is None
    assert _ask("5", five, None) is None                                         # not embedded
    assert _ask("5", five, data, keys=0) is None                                 # one sample's program unknown
    assert _ask("5", five, b"not a font at all") is None
    # the layer says 5 but the ink is another character's: the program's glyph for 5 doesn't match
    assert _ask("5", _drawn(data, "ש"), data) is None
    # the same shape at another height doesn't match either
    ink, rise, drop, width = five
    assert _ask("5", (ink, rise - .12, drop, width), data) is None
    # a program with no Unicode map gives no second opinion
    def bare(font):
        del font["cmap"]
    assert _ask("5", five, _font_bytes(bare)) is None


def test_a_map_wrong_together_with_the_layer_cannot_pass_on_its_own_say_so():
    """The worst case: the file's program draws another character under the claimed one, so it always agrees."""
    refs = glyphs.references(str(FONTS))
    for claimed, shown in (("3", "8"), ("6", "0"), ("ם", "פ"), ("ר", "ד")):
        def lie(font, claimed=claimed, shown=shown):
            for table in font["cmap"].tables:
                table.cmap[ord(claimed)] = table.cmap[ord(shown)]
        data = _font_bytes(lie)
        drawn = _drawn(data, claimed)                        # the program's glyph and the ink are the same
        assert ownfont.shape_lead(refs, claimed, [drawn] * 3) < 0, (claimed, shown)
        # even with a verdict inside the bound, and even though the program agrees, it stays failed
        assert _ask(claimed, drawn, data, closest=shown if shown != claimed else "s") is None


def test_the_rival_matching_as_well_keeps_the_pair_failed():
    def same_glyph(font):
        for table in font["cmap"].tables:
            table.cmap[ord("s")] = table.cmap[ord("5")]
    data = _font_bytes(same_glyph)
    assert _ask("5", _drawn(data, "5"), data) is None


SHORT, WIDTH, HEIGHT = "3", 1.08, 0.66


def _short_digits(font):
    """A digit drawn lower, as some Hebrew text faces draw theirs: its height loses it the comparison, not its shape."""
    cmap, glyph_set = font.getBestCmap(), font.getGlyphSet()
    for char in SHORT:
        name = cmap[ord(char)]
        pen = TTGlyphPen(glyph_set)
        glyph_set[name].draw(TransformPen(pen, (WIDTH, 0, 0, HEIGHT, 0, 0)))
        font["glyf"][name] = pen.glyph()


def _embedded_pdf(data, lines):
    """A page whose text uses the whole font program, Unicode map included (pdfium embeds it as given)."""
    doc = pdfium.PdfDocument.new()
    page = doc.new_page(420, 400)
    buffer = (C.c_uint8 * len(data)).from_buffer_copy(data)
    font = C.FPDFText_LoadFont(doc.raw, buffer, len(data), C.FPDF_FONT_TRUETYPE, 1)
    for row, text in enumerate(lines):
        obj = C.FPDFPageObj_CreateTextObj(doc.raw, font, 14.0)
        encoded = (text + "\0").encode("utf-16-le")
        C.FPDFText_SetText(obj, (C.c_ushort * (len(encoded) // 2)).from_buffer_copy(encoded))
        C.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 60, 340 - 30 * row)
        C.FPDFPage_InsertObject(page.raw, obj)
    C.FPDFPage_GenerateContent(page.raw)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _check(pdf):
    refs = glyphs.references(str(FONTS))
    report, document = [], {}
    pages = build.verified_lines(pdf, refs, set(), None, build.Counter(), report, document)
    return [line.text for _, _, kept in pages for line, _ in kept], document


def test_end_to_end_on_a_page_that_embeds_its_whole_font(monkeypatch):
    numbers = ["313233343536", "737839303132", "334353637383"]
    pdf = _embedded_pdf(_font_bytes(_short_digits), numbers)
    with monkeypatch.context() as patch:
        patch.setattr(ownfont, "NEAR_MARGIN", -1.0)          # as before this check existed
        got, document = _check(pdf)
    # the made-up page must reproduce the false rejection, or the rest of this test shows nothing
    assert got == [] and "glyph_disagrees_with_layer" in document["rejected"], document
    margins = [p["margin"] for p in document["pairs_failed"]]
    assert min(margins) >= -ownfont.NEAR_MARGIN, margins
    got, document = _check(pdf)
    assert document["rejected"] == [] and sorted(got) == sorted(numbers), document
    taken = document["pairs_taken_on_own_font"]
    assert [p["char"] for p in taken] == ["3"], taken
    assert all(p["own_ink"] >= ownfont.OWN_INK and p["reference_ink_lead"] >= 0 for p in taken)
    assert build.character_map_report({"d": document})["pairs_taken_on_own_font"] == len(taken)
