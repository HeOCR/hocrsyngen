"""Two-way page fill on made-up pages (invented sentences only): what fills the text area and what must not."""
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

from experiments.pdf_line_pairs.order import display
from experiments.pdf_page_structure import fill, page_tags, structure
from tests.test_pdf_line_pairs import FACE, SENTENCES
from tests.test_pdf_page_structure import H, W, WORDS, say

LEFT, RIGHT = .08 * W, .92 * W
BOTTOM, TOP = .08 * H, .92 * H
WIDE = RIGHT - LEFT


def _bytes(draw, crop=None):
    pdfmetrics.registerFont(TTFont("S", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(W, H), **({"cropBox": crop} if crop else {}))
    page.setFont("S", 11)
    draw(page)
    page.showPage()
    page.save()
    return data.getvalue()


def _page(draw, area=None, crop=None):
    return fill.page_fill(pdfium.PdfDocument(_bytes(draw, crop))[0], area)


def _line(page, right, left, y, size=11):
    """A line of text filling left..right."""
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


def _passes(got):
    """The made-page line the amendment states; the measure itself sets none."""
    return got["V"] >= .80 and got["H"] >= .80


def test_a_full_page_and_a_full_two_column_page_pass():
    got = _page(_block)
    assert _passes(got) and got["V"] > .95 and got["H"] > .95 and abs(got["F"] - got["V"] * got["H"]) < 1e-5, got
    two = _page(lambda p: (_block(p, left=W / 2 + 9), _block(p, right=W / 2 - 9)))
    assert _passes(two) and two["H"] > .95, two                       # an ordinary gutter is bridged


def test_a_half_empty_or_spread_out_page_fails():
    got = _page(lambda p: _block(p, bottom=(TOP + BOTTOM) / 2))
    assert not _passes(got) and .45 < got["V"] < .55 and got["H"] > .95, got
    got = _page(lambda p: _block(p, step=44))
    assert not _passes(got) and got["V"] < .35, got
    assert _page(lambda p: _block(p, step=19))["V"] > .9              # ordinary spacing still counts


def test_one_column_beside_an_empty_one_a_narrow_column_and_two_far_edges_fail():
    one = _page(lambda p: _block(p, left=W / 2 + 6))
    assert not _passes(one) and one["V"] > .95 and .4 < one["H"] < .5, one
    centred = _page(lambda p: _block(p, left=W / 2 - 70, right=W / 2 + 70))
    assert not _passes(centred) and centred["H"] < .45, centred
    edges = _page(lambda p: (_block(p, right=LEFT + 90, left=LEFT), _block(p, left=RIGHT - 90)))
    assert not _passes(edges) and edges["H"] < .62, edges             # the empty middle is too wide to bridge


def test_no_gap_is_bridged_to_the_edge_of_the_area():
    got = _page(lambda p: _block(p, top=TOP - 60, bottom=BOTTOM + 60, left=LEFT + 20, right=RIGHT - 20))
    assert got["V"] < .85 and got["H"] < .9, got


def test_a_full_width_one_column_table_with_a_word_in_each_wide_cell_fails():
    def draw(p):
        ys = [TOP - 30 * i for i in range(int((TOP - BOTTOM) // 30) + 1)]
        for y in ys:
            p.line(LEFT, y, RIGHT, y)
        for x in (LEFT, RIGHT):
            p.line(x, ys[-1], x, ys[0])
        p.line(LEFT + 3, ys[-1], LEFT + 3, ys[0])                     # a third rule, so that it is a grid
        for y in ys[1:]:
            say(p, RIGHT - 4, y + 11, WORDS[int(y) % len(WORDS)])
    got = _page(draw)
    assert not _passes(got) and got["H"] < .2, got


def test_a_sparse_wide_table_fails():
    """Two half-width columns with one short word at the right of every cell."""
    def draw(p):
        ys = [TOP - 30 * i for i in range(int((TOP - BOTTOM) // 30) + 1)]
        for y in ys:
            p.line(LEFT, y, RIGHT, y)
        for x in (LEFT, LEFT + WIDE / 2, RIGHT):
            p.line(x, ys[-1], x, ys[0])
        for y in ys[1:]:
            for x in (LEFT + WIDE / 2 - 4, RIGHT - 4):
                say(p, x, y + 11, WORDS[int(y) % len(WORDS)])
    got = _page(draw)
    assert structure.page_structure(pdfium.PdfDocument(_bytes(draw))[0])["ruled_tables"] == 1    # it is a table
    assert not _passes(got) and got["H"] < .3, got


def test_a_height_covered_only_by_a_bridge_takes_the_lower_neighbour():
    """Short lines set closely, alternately at the left and the right edge: never both widths at one height."""
    def draw(p):
        y, i = TOP - 9, 0
        while y >= BOTTOM + 3:
            _line(p, *((RIGHT, RIGHT - .45 * WIDE) if i % 2 else (LEFT + .45 * WIDE, LEFT)), y)
            y, i = y - 15, i + 1
    got = _page(draw)
    assert not _passes(got) and got["H"] < .47, got
    boxes = [(0, 60, 40, 70), (55, 45, 100, 55)]
    assert fill.measure_boxes(boxes, (0, 0, 100, 100), 5, 0)["H"] == pytest.approx((10 * .4 + 10 * .45 + 5 * .4) / 25)


def _words(page, extra=None):
    """A column of one short word a row at the right, with whatever `extra(page, y, x_right_of_the_blank)` adds."""
    y = TOP - 12
    while y > BOTTOM + 4:
        word = WORDS[int(y) % len(WORDS)]
        say(page, RIGHT, y, word)
        if extra:
            extra(page, y, RIGHT - pdfmetrics.stringWidth(display(word), "S", 11) - 6)
        y -= 15


@pytest.mark.parametrize("shape", [
    lambda p, y, x: p.rect(LEFT + 1, y - 2, x - LEFT - 1, 12),                  # a wide empty box beside each word
    lambda p, y, x: p.rect(LEFT + 1, y - 2, x - LEFT - 1, 4),                   # one too shallow to show its sides
    lambda p, y, x: [p.rect(a, b, c, d, fill=1, stroke=0) for a, b, c, d in     # a box drawn as thin filled shapes
                     ((LEFT + 1, y - 2, x - LEFT - 1, .6), (LEFT + 1, y + 10, x - LEFT - 1, .6),
                      (LEFT + 1, y - 2, .6, 12), (x - .6, y - 2, .6, 12))],
    lambda p, y, x: (p.line(LEFT + 1, y - 2, x, y - 2), p.line(LEFT + 1, y - 2, LEFT + 1, y + 9)),     # one side
    lambda p, y, x: (p.line(LEFT + 1, y - 2, x, y - 2), p.line(x - 90, y - 6, x - 90, y + 9)),   # crossed mid-way
])
def test_a_boxs_edge_or_a_crossed_rule_is_not_a_blank(shape):
    alone = _page(_words)
    assert alone["H"] < .1 and _page(lambda p: _words(p, shape)) == alone


def test_an_empty_grid_with_labels_beside_its_lines_measures_as_the_labels_alone():
    def grid(p):
        _words(p)
        ys = [TOP - 14 - 30 * i for i in range(20)]
        for y in ys:
            p.line(LEFT, y, RIGHT - 60, y)
        for x in (LEFT, LEFT + 100, LEFT + 200, RIGHT - 60):
            p.line(x, ys[-1], x, ys[0])
    assert _page(grid) == _page(_words)


def test_the_gate_reports_how_much_of_what_it_covers_comes_from_blanks():
    area = (LEFT, BOTTOM, RIGHT, TOP)
    lines = lambda p, y, x: p.line(LEFT + 1, y - 2, x, y - 2)                    # real writing lines: content
    got = fill.gate_document(_document(lambda p: _words(p, lines), _block), area)
    first, second = got["pages"]
    assert not got["rejected"] and first["blank_share"] > .85 and second["blank_share"] == 0, got
    assert .4 < got["blank_share"] < .55, got
    boxes = lambda p, y, x: p.rect(LEFT + 1, y - 2, x - LEFT - 1, 12)
    got = fill.gate_document(_document(lambda p: _words(p, boxes)), area)
    assert got["rejected"] and got["blank_share"] == 0, got
    assert "blank_share" not in _page(_block)                                    # the ranking figures are unchanged


def _document(*draws, crop=None):
    pdfmetrics.registerFont(TTFont("S", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(W, H))
    for draw in draws:
        page.setFont("S", 11)
        draw(page)
        page.showPage()
    page.save()
    return data.getvalue()


def test_the_gate_rejects_a_whole_document_for_one_low_page():
    area = (LEFT, BOTTOM, RIGHT, TOP)
    good = fill.gate_document(_document(_block, _block), area)
    assert not good["rejected"] and all(p["passes"] for p in good["pages"]) and good["gate"] == .80, good
    for low in (lambda p: _block(p, bottom=(TOP + BOTTOM) / 2),          # half empty: V
                lambda p: _block(p, left=W / 2 + 6),                      # one column of two: H
                lambda p: p.line(LEFT, 100, RIGHT, 100)):                 # unreadable
        got = fill.gate_document(_document(_block, low, _block), area)
        assert got["rejected"] and [p["passes"] for p in got["pages"]] == [True, False, True], got
    assert got["lowest_V"] > .95                                           # lowest figures come from readable pages
    # the declared margins decide, not the content: the same pages held to a wider declared area fail
    narrow = lambda p: _block(p, left=LEFT + 60, right=RIGHT - 60)
    assert fill.gate_document(_document(narrow), area)["rejected"]
    assert not fill.gate_document(_document(narrow), [(LEFT + 60, BOTTOM, RIGHT - 60, TOP)])["rejected"]
    for areas in (None, [], [area, area], (RIGHT, BOTTOM, LEFT, TOP)):
        with pytest.raises(ValueError):
            fill.gate_document(_document(_block), areas)


def _table(p, high, columns=4):
    xs = [LEFT + WIDE * i / columns for i in range(columns + 1)]
    ys = [TOP - high * i for i in range(int((TOP - BOTTOM) // high) + 1)]
    for y in ys:
        p.line(xs[0], y, xs[-1], y)
    for x in xs:
        p.line(x, ys[-1], x, ys[0])
    for y in ys[1:]:
        for x in xs[1:]:
            say(p, x - 4, y + high / 2 - 4, WORDS[int(x + y) % len(WORDS)])


def test_narrow_cells_with_text_count_in_full_and_tall_cells_only_through_their_text():
    short = _page(lambda p: _table(p, 30))                            # each cell a quarter of the width
    assert short["V"] > .9 and short["H"] > .95, short
    tall = _page(lambda p: _table(p, 120))
    assert tall["V"] < .25, tall
    wide = _page(lambda p: _table(p, 30, columns=2))                  # each cell half the width: text only
    assert wide["H"] < .4, wide


def test_labelled_blanks_count_over_their_length_and_boxed_fields_like_cells():
    def blanks(p):
        for i in range(24):
            y = TOP - 20 - 18 * i
            say(p, RIGHT, y, "שם")
            p.line(LEFT, y - 2, RIGHT - 24, y - 2)
    got = _page(blanks)
    assert got["H"] > .95, got

    def boxed(p):
        for i in range(10):
            p.rect(RIGHT - 100, TOP - 30 * (i + 1), 100, 24)          # under 35% of the width, with a word inside
            say(p, RIGHT - 6, TOP - 30 * (i + 1) + 8, WORDS[i])
    got = _page(boxed)
    assert abs(got["H"] - 100 / WIDE) < .02, got


def test_frames_long_rules_shading_empty_boxes_and_cells_fill_nothing():
    base = _page(lambda p: _block(p, bottom=TOP - 100))

    def draw(p):
        _block(p, bottom=TOP - 100)
        p.rect(20, 20, W - 40, H - 40)
        p.line(60, 40, 60, 480)
        for y in range(60, 460, 40):
            p.line(LEFT, y, RIGHT, y)
        p.setFillColorRGB(.8, .8, .8)
        p.rect(LEFT, 60, RIGHT - LEFT, 200, fill=1, stroke=0)
        p.setFillColorRGB(0, 0, 0)
        for r in range(4):
            for c in range(3):
                p.rect(LEFT + 100 * c, 280 + 40 * r, 100, 40)
        say(p, RIGHT, 70, "______ ______ ______")
    assert _page(draw) == base


def test_the_area_is_the_visible_box_inset_or_the_declared_one_never_the_content():
    got = _page(lambda p: (_block(p, bottom=(TOP + BOTTOM) / 2), say(p, W / 2, 20, SENTENCES[0])))
    assert .45 < got["V"] < .55, got                                   # text outside the area doesn't count
    half = lambda p: _block(p, bottom=(TOP + BOTTOM) / 2)
    assert _page(half, area=(LEFT, (TOP + BOTTOM) / 2, RIGHT, TOP))["V"] > .95
    cropped = (0, H / 2, W, H)
    assert fill.text_area(pdfium.PdfDocument(_bytes(half, cropped))[0]) == pytest.approx(
        (.08 * W, H / 2 + .04 * H, .92 * W, H - .04 * H), abs=.01)


def test_the_figures_are_exact_on_boxes_and_never_rounded_up():
    area = (0, 0, 100, 100)
    got = fill.measure_boxes([(0, 60, 40, 70), (50, 60, 100, 70), (0, 45, 30, 55)], area, 5, 12)
    # two rows of 10, a bridge of 5 between them at the lower width (.3); the gap of 10 across is bridged to 100
    assert got == {"V": .25, "H": pytest.approx((10 * 1.0 + 10 * .3 + 5 * .3) / 25), "F": pytest.approx(.145)}
    assert fill.measure_boxes([(0, 0, 100, 69.99999)], area, 0, 0)["F"] < .7
    assert fill.measure_boxes([], area, 5, 5) == {"V": 0.0, "H": 0.0, "F": 0.0}
    assert fill.measure_boxes([(0, 0, 40, 100), (55, 0, 100, 100)], area, 0, 40)["H"] == pytest.approx(.85)   # 10% cap


def test_a_pool_run_gives_numbers_only_and_the_tag_list_carries_f(tmp_path):
    (tmp_path / "a.pdf").write_bytes(_bytes(_block))
    sha = hashlib.sha256((tmp_path / "a.pdf").read_bytes()).hexdigest()
    pool = tmp_path / "pool.json"
    pool.write_text(json.dumps({"receipt": "made-up", "documents": [
        {"source_id": "a", "file": "a.pdf", "sha256": sha, "pages": [1]}]}))
    args = ["--pool", str(pool), "--pdf-dir", str(tmp_path)]
    fill.main(args + ["--out", str(tmp_path / "fill.json")])
    structure.main(args + ["--out", str(tmp_path / "structure.json")])
    got = json.loads((tmp_path / "fill.json").read_text())
    assert got["errors"] == [] and set(got["pages"][0]) == {"sha256", "page", "V", "H", "F"}
    assert not any("֐" <= ch <= "׿" for ch in json.dumps(got, ensure_ascii=False))
    assert "pdf_page_structure/fill.py" in got["code"] and got["constants"] == fill.CONSTANTS
    (tmp_path / "frame.json").write_text(json.dumps({"documents": [{"sha256": sha, "pages": [1]}]}))
    page_tags.main(["--structure", str(tmp_path / "structure.json"), "--fill", str(tmp_path / "fill.json"),
                    "--frame", str(tmp_path / "frame.json"), "--out", str(tmp_path / "tags.json")])
    tags = json.loads((tmp_path / "tags.json").read_text())
    figures = {k: got["pages"][0][k] for k in ("V", "H", "F")}
    assert tags["pages"] == [{"sha256": sha, "page": 1, "tags": [], **figures}]
    assert tags["fill_sha256"] == got["code"]["pdf_page_structure/fill.py"]
    classes = json.loads((tmp_path / "structure.json").read_text())
    frame = {"documents": [{"sha256": sha, "pages": [1]}]}
    for bad in ({**got, "pages": []}, {**got, "pages": [{"sha256": sha, "page": 1, "unreadable": "no_text"}]},
                {**got, "code": {**got["code"], "pdf_page_structure/structure.py": "0" * 64}}):
        with pytest.raises(ValueError):
            page_tags.page_tags(classes, bad, frame)
