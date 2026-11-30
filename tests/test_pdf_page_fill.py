"""Two-way page fill on made-up pages (invented sentences only): what fills the text box and what must not."""
import hashlib
import io
import json

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "numpy"):
    pytest.importorskip(name)

import pypdfium2 as pdfium
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_page_structure import fill
from tests.test_pdf_line_pairs import FACE, SENTENCES
from tests.test_pdf_page_structure import H, W, WORDS, say

LEFT, RIGHT = .10 * W, .90 * W
BOTTOM, TOP = .08 * H, .92 * H


def _bytes(draw):
    pdfmetrics.registerFont(TTFont("S", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(W, H))
    page.setFont("S", 11)
    draw(page)
    page.showPage()
    page.save()
    return data.getvalue()


def _page(draw):
    return fill.page_fill(pdfium.PdfDocument(_bytes(draw))[0])


def _line(page, right, left, y, size=11):
    """A line of text filling left..right."""
    from experiments.pdf_line_pairs.order import display
    text = display(" ".join(SENTENCES[:4]))
    page.setFont("S", size)
    while pdfmetrics.stringWidth(text, "S", size) > right - left:
        text = text[1:]
    page.drawRightString(right, y, text.strip())


def _block(page, right=RIGHT, left=LEFT, top=TOP - 9, bottom=BOTTOM + 3, step=15):
    y = top
    while y >= bottom:
        _line(page, right, left, y)
        y -= step


def test_a_full_page_of_ordinary_prose_is_nearly_full_both_ways():
    got = _page(_block)
    assert got["vertical"] > .95 and got["horizontal"] > .95 and got["combined"] > .9, got


def test_a_half_empty_page_is_half_full():
    got = _page(lambda p: _block(p, bottom=(TOP + BOTTOM) / 2))
    assert .45 < got["vertical"] < .55 and got["horizontal"] > .95, got


def test_wide_line_spacing_does_not_fill_a_short_page():
    got = _page(lambda p: _block(p, step=44))
    assert got["vertical"] < .35, got
    assert _page(lambda p: _block(p, step=19))["vertical"] > .9               # ordinary spacing still counts


def test_one_full_column_and_one_empty_is_half_full_across():
    got = _page(lambda p: _block(p, left=W / 2 + 6))
    assert got["vertical"] > .95 and .4 < got["horizontal"] < .5 and got["combined"] < .5, got
    two = _page(lambda p: (_block(p, left=W / 2 + 6), _block(p, right=W / 2 - 6)))
    assert two["horizontal"] > .9, two


def test_frames_long_rules_shading_empty_boxes_and_cells_fill_nothing():
    base = _page(lambda p: _block(p, bottom=TOP - 100))

    def draw(p):
        _block(p, bottom=TOP - 100)
        p.rect(20, 20, W - 40, H - 40)
        p.line(60, 40, 60, 480)
        for y in range(60, 460, 40):
            p.line(LEFT, y, RIGHT, y)                            # long rules with nothing beside them
        p.setFillColorRGB(.8, .8, .8)
        p.rect(LEFT, 60, RIGHT - LEFT, 200, fill=1, stroke=0)
        p.setFillColorRGB(0, 0, 0)
        for r in range(4):
            for c in range(3):
                p.rect(LEFT + 100 * c, 280 + 40 * r, 100, 40)   # an empty grid
        say(p, RIGHT, 45, "______ ______ ______")
    assert _page(draw) == base


def test_cells_with_text_and_labelled_blanks_count_but_tall_cells_only_for_their_text():
    def table(p, high):
        xs = [LEFT, LEFT + 110, LEFT + 220, RIGHT]
        ys = [TOP - high * i for i in range(int((TOP - BOTTOM) // high) + 1)]
        for y in ys:
            p.line(xs[0], y, xs[-1], y)
        for x in xs:
            p.line(x, ys[-1], x, ys[0])
        for y in ys[1:]:
            for x in xs[1:]:
                say(p, x - 4, y + high / 2 - 4, WORDS[int(x + y) % len(WORDS)])
    short, tall = _page(lambda p: table(p, 30)), _page(lambda p: table(p, 120))
    assert short["vertical"] > .9 and short["horizontal"] > .95, short
    assert tall["vertical"] < .25, tall

    def blanks(p):
        for i in range(10):
            y = TOP - 20 - 18 * i
            say(p, RIGHT, y, "שם")
            p.line(LEFT, y - 2, RIGHT - 24, y - 2)
    got = _page(blanks)
    assert got["horizontal"] > .95, got


def test_text_outside_the_box_does_not_count():
    got = _page(lambda p: (_block(p, bottom=(TOP + BOTTOM) / 2), say(p, W / 2, 20, SENTENCES[0])))
    assert .45 < got["vertical"] < .55, got


def test_a_pool_run_gives_numbers_only(tmp_path):
    (tmp_path / "a.pdf").write_bytes(_bytes(_block))
    sha = hashlib.sha256((tmp_path / "a.pdf").read_bytes()).hexdigest()
    pool = tmp_path / "pool.json"
    pool.write_text(json.dumps({"receipt": "made-up", "documents": [
        {"source_id": "a", "file": "a.pdf", "sha256": sha, "pages": [1]}]}))
    fill.main(["--pool", str(pool), "--pdf-dir", str(tmp_path), "--out", str(tmp_path / "fill.json")])
    got = json.loads((tmp_path / "fill.json").read_text())
    assert got["errors"] == [] and set(got["pages"][0]) == {"sha256", "page", "vertical", "horizontal", "combined"}
    assert not any("֐" <= ch <= "׿" for ch in json.dumps(got, ensure_ascii=False))
    assert "pdf_page_structure/fill.py" in got["code"] and got["constants"] == fill.CONSTANTS
