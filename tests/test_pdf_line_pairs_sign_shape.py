"""A comparison sign's shape on the page decides, not the layer's character code (invented sentences only)."""
import io
from pathlib import Path

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "numpy"):
    pytest.importorskip(name)

import pypdfium2 as pdfium
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_line_pairs import extract
from experiments.pdf_line_pairs.order import display

FACE = Path(__file__).parents[1] / "src/hocrsyngen/data/synthetic/fonts/DavidLibre-Regular.ttf"
LOGICAL = "המשקל של התיק קטן מ- 50 קילוגרם בלבד"      # the page shows "... < 50 ..." in logical order, so a ">" shape is drawn


def _page(code: str):
    """One line drawn left to right as the page shows it, with the sign `code` between the Hebrew and the number.
    pdfium names a sign in a right-to-left run by its mirror, so the layer holds the other one than the ink."""
    pdfmetrics.registerFont(TTFont("T", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 200))
    page.setFont("T", 14)
    left, right = "קילוגרם בלבד קטן", "50 "
    x = 40
    page.drawString(x, 120, left)
    x += pdfmetrics.stringWidth(left, "T", 14) + 6
    page.drawString(x, 120, code)
    page.drawString(x + pdfmetrics.stringWidth(code, "T", 14) + 6, 120, right)
    page.showPage()
    page.save()
    return pdfium.PdfDocument(data.getvalue())[0]


def _signs(page):
    chars = [c for c in extract.page_chars(page) if c.text in "<>"]
    ink = extract._Ink(page)
    return [(c.text, ink.open_side(c)) for c in chars]


def test_ink_side_is_read_from_the_page():
    assert [side for _, side in _signs(_page("<"))] == ["right"]      # a "<" shape opens to the right
    assert [side for _, side in _signs(_page(">"))] == ["left"]


def test_layer_code_is_the_mirror_of_the_ink_and_the_ink_wins():
    for drawn in "<>":
        page = _page(drawn)
        fixed, reason, turned = extract.drawn_signs(extract.page_chars(page), extract._Ink(page))
        assert reason is None
        assert [c.text for c in fixed if c.text in "<>"] == [drawn]
        assert turned == (1 if [c.text for c in extract.page_chars(page) if c.text in "<>"] != [drawn] else 0)


def test_page_lines_logical_text_matches_the_drawn_sign():
    for drawn in "<>":
        lines = [l for l in extract.page_lines(_page(drawn)) if l.text]
        assert len(lines) == 1
        assert drawn in display(lines[0].text)


def test_unreadable_sign_in_hebrew_line_is_refused():
    page = _page("<")
    chars = extract.page_chars(page)

    class Blind(extract._Ink):
        def open_side(self, char):
            return None

    _, reason, _ = extract.drawn_signs(chars, Blind(page))
    assert reason == "sign_shape_unclear"


def _parts(parts, crop=None):
    pdfmetrics.registerFont(TTFont("T", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 200))
    if crop:
        page.setCropBox(crop)
    page.setFont("T", 14)
    x = 60
    for part in parts:
        page.drawString(x, 120, part)
        x += pdfmetrics.stringWidth(part, "T", 14) + 5
    page.showPage()
    page.save()
    return pdfium.PdfDocument(data.getvalue())[0]


def _text(page):
    lines = [l for l in extract.page_lines(page) if l.text]
    assert len(lines) == 1
    return lines[0].text


def _r(text):
    return text[::-1]


# drawn left to right as the page shows it: a "<" shape in a right-to-left line is a ">" in the logical text
@pytest.mark.parametrize("drawn,logical", [("<", ">"), (">", "<"), ("≤", "≥"), ("≥", "≤")])
def test_sign_beside_hebrew_keeps_its_shape(drawn, logical):
    assert _text(_parts(["50", drawn, _r("משקל התיק קטן")])) == f"משקל התיק קטן {logical} 50"


@pytest.mark.parametrize("drawn,logical", [("<", ">"), (">", "<"), ("≤", "≥"), ("≥", "≤")])
def test_sign_inside_brackets_keeps_its_shape(drawn, logical):
    page = _parts([_r("בלבד"), "(50", drawn, _r("קטן") + ")", _r("המשקל")])
    assert _text(page) == f"המשקל (קטן {logical} 50) בלבד"


def test_page_with_a_crop_box_reads_the_same():
    page = _parts(["50", "<", _r("משקל התיק קטן")], crop=(30, 20, 420, 200))
    assert _text(page) == "משקל התיק קטן > 50"


@pytest.mark.parametrize("logical", ["(המשקל של התיק קטן", "המשקל של התיק קטן)", "המשקל [של התיק קטן", "משקל (50 > קטן מ-100) בלבד"])
def test_brackets_are_set_from_the_ink_even_when_a_line_is_unbalanced(logical):
    # the line as the page draws it, left to right; pdfium names a bracket of a right-to-left run by its mirror
    assert _text(_parts([display(logical)])) == logical
