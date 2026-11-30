"""Page structure classes on made-up pages (invented sentences only): each class, and what must not count as it."""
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
from experiments.pdf_page_structure import page_tags, structure
from tests.test_pdf_line_pairs import FACE, SENTENCES

W, H = 420, 595
WORDS = "כלב חתול ספר שולחן עץ מים אור בית דרך גן ים הר".split()


def _page(draw):
    pdfmetrics.registerFont(TTFont("S", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(W, H))
    page.setFont("S", 11)
    draw(page)
    page.showPage()
    page.save()
    return structure.page_structure(pdfium.PdfDocument(data.getvalue())[0])


def say(page, x, y, text, size=11):
    """Right-aligned at x."""
    page.setFont("S", size)
    page.drawRightString(x, y, display(text))


def prose(page, right=390, top=540, count=14, size=11, text=None, step=18):
    for i in range(count):
        say(page, right, top - step * i, text or SENTENCES[i % 4], size)


def classes(result):
    return {k for k in structure.FLAGS + ("plain_prose",) if result.get(k)}


def test_plain_prose_is_nothing_else():
    got = _page(prose)
    assert classes(got) == {"plain_prose"} and got["columns"] == 1 and got["body_pt"] == 11, got


def _grid(page, filled=False):
    xs, ys = [60, 160, 260, 360], [300, 330, 360, 390, 420]
    for y in ys:
        page.rect(xs[0], y, xs[-1] - xs[0], .7, fill=1, stroke=0) if filled else page.line(xs[0], y, xs[-1], y)
    for x in xs:
        page.rect(x, ys[0], .7, ys[-1] - ys[0], fill=1, stroke=0) if filled else page.line(x, ys[0], x, ys[-1])
    for r, y in enumerate(ys[:-1]):
        for c, x in enumerate(xs[1:]):
            say(page, x - 8, y + 9, WORDS[(r * 3 + c) % len(WORDS)])


@pytest.mark.parametrize("filled", [False, True])
def test_a_ruled_grid_with_text_in_its_cells_is_a_table(filled):
    got = _page(lambda p: (prose(p, count=5), _grid(p, filled)))
    assert got["table"] and got["ruled_tables"] == 1 and not got["form"] and not got["plain_prose"], got


def test_cells_drawn_one_by_one_are_one_table():
    def draw(page):
        for r in range(3):
            for c in range(3):
                page.rect(60 + 100 * c, 300 + 30 * r, 100, 30, fill=0, stroke=1)
                say(page, 150 + 100 * c, 310 + 30 * r, WORDS[r * 3 + c])
    got = _page(draw)
    assert got["table"] and got["ruled_tables"] == 1 and got["form_fields"] == 0, got


def test_a_page_frame_a_boxed_paragraph_and_an_empty_grid_are_not_tables():
    def draw(page):
        page.rect(20, 20, W - 40, H - 40)
        page.line(20, 560, W - 20, 560)              # a header rule inside the frame
        page.rect(40, 330, 365, 230)                 # a box around the text
        prose(page, count=10)
        for y in (60, 80, 100):                      # an empty grid: no text in it
            page.line(60, y, 360, y)
        for x in (60, 210, 360):
            page.line(x, 60, x, 100)
    got = _page(draw)
    assert not got["table"], got


def test_short_cells_that_line_up_are_a_table_without_rules():
    def draw(page):
        prose(page, count=4)
        for r in range(6):
            for c in range(4):
                say(page, 100 + 90 * c, 400 - 18 * r, WORDS[(r + 2 * c) % len(WORDS)])
    got = _page(draw)
    assert got["table"] and got["aligned_tables"] == 1 and got["ruled_tables"] == 0, got


def test_a_form_has_labelled_blanks_and_tick_boxes():
    def draw(page):
        prose(page, count=3)
        for i, label in enumerate(["שם מלא:", "כתובת:", "תאריך לידה:", "טלפון:"]):
            y = 420 - 30 * i
            say(page, 390, y, label)
            page.line(150, y - 2, 390 - pdfmetrics.stringWidth(display(label), "S", 11) - 8, y - 2)
        for i in range(2):
            page.rect(370, 250 - 24 * i, 9, 9)
            say(page, 362, 251 - 24 * i, "אני מאשר את הפרטים")
    got = _page(draw)
    assert got["form"] and got["form_fields"] >= 5 and not got["table"], got


def test_underscore_blanks_make_a_form():
    def draw(page):
        for i, label in enumerate(["חתימה", "מספר זהות", "מקום", "הערות"]):
            say(page, 390, 480 - 30 * i, label + " ______________")
    got = _page(draw)
    assert got["form"] and got["form_fields"] >= 3, got


def test_underlined_headings_and_a_footnote_rule_are_not_a_form():
    def draw(page):
        for i in range(4):
            y = 520 - 110 * i
            say(page, 390, y, "כותרת משנה של הפרק", 12)
            width = pdfmetrics.stringWidth(display("כותרת משנה של הפרק"), "S", 12)
            page.line(390 - width, y - 2, 390, y - 2)
            prose(page, top=y - 22, count=4)
        page.line(290, 70, 390, 70)                   # a short rule with nothing on its baseline
    got = _page(draw)
    assert not got["form"] and got["form_fields"] == 0, got


@pytest.mark.parametrize("count", [2, 3])
def test_side_by_side_prose_is_columns_not_a_table(count):
    def draw(page):
        width = 380 / count
        for c in range(count):
            right = 400 - width * c
            for i in range(20):
                say(page, right, 540 - 16 * i, SENTENCES[i % 4][:30] if count == 3 else SENTENCES[i % 4],
                    7 if count == 3 else 9.5)
    got = _page(draw)
    assert got["columns"] == count and got["multi_column"] and not got["table"] and not got["plain_prose"], got


def test_known_limit_very_narrow_columns_read_as_a_table():
    def draw(page):
        for right in (400, 270, 140):
            for i in range(20):
                say(page, right, 540 - 16 * i, "הספרן סידר את הכרכים", 7)
    got = _page(draw)
    assert got["table"] and not got["multi_column"], got


def test_a_wide_heading_over_two_columns_still_leaves_two():
    def draw(page):
        say(page, 390, 565, SENTENCES[0] + " " + SENTENCES[1][:12], 12)
        for right in (400, 200):
            for i in range(18):
                say(page, right, 530 - 17 * i, SENTENCES[i % 4], 9.5)
    assert _page(draw)["columns"] == 2


@pytest.mark.parametrize("marks", [["•"] * 4, ["1.", "2.", "3.", "4."], ["א.", "ב.", "ג.", "ד."],
                                   ["(א)", "(ב)", "(ג)", "(ד)"], ["1)", "2)", "3)", "4)"]])
def test_marked_line_starts_make_a_list(marks):
    def draw(page):
        prose(page, count=4)
        for i, mark in enumerate(marks):
            say(page, 370, 420 - 20 * i, f"{mark} " + SENTENCES[i % 4])
    got = _page(draw)
    assert got["list"] and got["list_items"] >= 4, got


def test_years_two_marks_and_short_words_are_not_a_list():
    def draw(page):
        for i in range(5):
            say(page, 390, 540 - 20 * i, f"19{80 + i} " + SENTENCES[i % 4])
        for i, mark in enumerate(["1.", "2."]):
            say(page, 390, 420 - 20 * i, f"{mark} " + SENTENCES[i])
        for i in range(4):
            say(page, 390, 360 - 20 * i, "כן. " + SENTENCES[i])
    got = _page(draw)
    assert not got["list"], got


def _foot(page, superscript=True, foot=True):
    prose(page, count=14)
    if superscript:
        say(page, 390, 250, "הערה קצרה בגוף")
        width = pdfmetrics.stringWidth(display("הערה קצרה בגוף"), "S", 11)
        say(page, 390 - width - .5, 254.5, "1", 7)
    if foot:
        say(page, 390, 60, "1. " + SENTENCES[2], 8)


def test_footnotes_need_a_raised_mark_and_a_small_marked_line_at_the_foot():
    assert _page(_foot)["footnotes"]
    assert not _page(lambda p: _foot(p, superscript=False))["footnotes"]
    assert not _page(lambda p: _foot(p, foot=False))["footnotes"]
    got = _page(lambda p: (prose(p), say(p, 230, 30, "12", 8)))          # a page number only
    assert not got["footnotes"], got


def test_small_text_is_a_body_under_nine_points():
    assert _page(lambda p: prose(p, size=8.4))["small_text"]
    assert not _page(lambda p: prose(p, size=9))["small_text"]
    assert not _page(lambda p: (prose(p), say(p, 390, 50, SENTENCES[0], 7)))["small_text"]    # a small footer


def test_digit_heavy_pages_and_mixed_direction_lines():
    got = _page(lambda p: prose(p, text="סכום 48,213.50 מתוך 91,774 בשנת 2024"))
    assert got["digit_heavy"] and got["digit_share"] > .3 and not got["mixed_direction"], got
    assert got["rows_hebrew_with_digits"] == 14
    got = _page(lambda p: prose(p, text="המערכת נבנתה בעזרת Python לצורך הבדיקה"))
    assert got["mixed_direction"] and got["rows_hebrew_with_latin"] == 14 and not got["digit_heavy"], got
    got = _page(lambda p: (prose(p), say(p, 390, 100, "ראו את The Report המלא")))        # one such line is not enough
    assert not got["mixed_direction"], got


def test_unreadable_pages_say_why():
    assert _page(lambda p: p.line(10, 10, 100, 10))["unreadable"] == "no_text_objects"


def test_a_pool_run_gives_counts_and_never_text(tmp_path):
    pdfmetrics.registerFont(TTFont("S", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(W, H))
    for draw in (prose, _foot, _grid):
        draw(page)
        page.showPage()
    page.save()
    (tmp_path / "a.pdf").write_bytes(data.getvalue())
    (tmp_path / "bad.pdf").write_bytes(b"not a pdf")
    entry = lambda name, pages: {"source_id": name, "file": f"{name}.pdf", "pages": pages,
                                 "sha256": hashlib.sha256((tmp_path / f"{name}.pdf").read_bytes()).hexdigest()}
    pool = tmp_path / "pool.json"
    pool.write_text(json.dumps({"receipt": "made-up", "documents": [entry("a", [1, 2]), entry("bad", [1])]}))
    structure.main(["--pool", str(pool), "--pdf-dir", str(tmp_path), "--out", str(tmp_path / "out.json")])
    got = json.loads((tmp_path / "out.json").read_text())
    assert got["pages"] == 2 and got["documents_with_errors"] == 1           # only the listed pages are measured
    assert got["pages_by_class"]["plain_prose"] == 1 and got["pages_by_class"]["footnotes"] == 1
    assert not any("֐" <= ch <= "׿" for ch in json.dumps(got, ensure_ascii=False))
    with pytest.raises(FileExistsError):
        structure.main(["--pool", str(pool), "--pdf-dir", str(tmp_path), "--out", str(tmp_path / "out.json")])
    pool.write_text(json.dumps({"documents": [entry("a", [1])]}))
    with pytest.raises(ValueError, match="receipt"):
        structure.measure(pool, tmp_path)
    pool.write_text(json.dumps({"receipt": "made-up", "documents": [{**entry("a", [1]), "sha256": "0" * 64}]}))
    with pytest.raises(ValueError, match="differs"):
        structure.measure(pool, tmp_path)


def _measured(**flags):
    return {"page": 1, **{k: False for k in structure.FLAGS + ("plain_prose",)}, **flags}


def test_page_tags_rename_the_classes_and_refuse_to_guess(tmp_path):
    a, b = "a" * 64, "b" * 64
    result = {"code": {"pdf_page_structure/structure.py": "c" * 64},
              "per_document": [{"sha256": a, "pages": [_measured(multi_column=True, digit_heavy=True),
                                                       {**_measured(plain_prose=True), "page": 2},
                                                       {**_measured(table=True), "page": 3}]},
                               {"sha256": b, "pages": [{"page": 1, "unreadable": "page_image"}]}]}
    amounts = {"code": {**result["code"], "pdf_page_structure/fill.py": "d" * 64}, "pages": [{"sha256": s, "page": n, "V": .9, "H": .6, "F": .5}
                                                 for s, n in ((a, 1), (a, 2), (a, 3), (a, 4), (b, 1))]}
    got = page_tags.page_tags(result, amounts, {"documents": [{"sha256": a, "pages": [2, 1]}]})
    assert got == {"schema": "pctrain1.page_tags.v1", "tagger_sha256": "c" * 64,
                   "fill_sha256": "d" * 64,
                   "pages": [{"sha256": a, "page": 1, "tags": ["columns", "digits"], "V": .9, "H": .6, "F": .5},
                             {"sha256": a, "page": 2, "tags": [], "V": .9, "H": .6, "F": .5}]}                 # page 3 isn't in the frame
    assert set(page_tags.NAMES) == set(structure.FLAGS)
    for frame in ([{"sha256": b, "pages": [1]}], [{"sha256": a, "pages": [4]}], [{"sha256": a, "pages": [1, 1]}], []):
        with pytest.raises(ValueError):
            page_tags.page_tags(result, amounts, {"documents": frame})
    result["per_document"][0]["pages"][0] = _measured()                             # neither a class nor plain
    with pytest.raises(ValueError, match="disagree"):
        page_tags.page_tags(result, amounts, {"documents": [{"sha256": a, "pages": [1]}]})
