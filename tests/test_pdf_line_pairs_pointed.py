"""Pointed lines on made-up pages (invented words only): every point is placed by this file, so the truth is known."""
import io
import json
import unicodedata

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

from fontTools.pens.boundsPen import BoundsPen
from fontTools.ttLib import TTFont as FontFile
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_line_pairs import build, extract, glyphs, pointed
from tests.test_pdf_line_pairs import FACE, FONTS, SENTENCES

SIZE = 24
SHEVA, HIRIQ, TSERE, SEGOL, PATAH, QAMATS, HOLAM, QUBUTS = (chr(c) for c in
                                                            (0x5B0, 0x5B4, 0x5B5, 0x5B6, 0x5B7, 0x5B8, 0x5B9, 0x5BB))
DAGESH, SHIN_DOT, SIN_DOT, HATAF_PATAH = "ּ", "ׁ", "ׂ", "ֲ"
FILE = FontFile(str(FACE))
CMAP, GLYPHS, UNITS = FILE.getBestCmap(), FILE.getGlyphSet(), FILE["head"].unitsPerEm


def bounds(char):
    pen = BoundsPen(GLYPHS)
    GLYPHS[CMAP[ord(char)]].draw(pen)
    return [v * SIZE / UNITS for v in pen.bounds]


def advance(char):
    return GLYPHS[CMAP[ord(char)]].width * SIZE / UNITS


def mark_origin(sign, letter, x, y):
    """Where to put the sign's glyph origin so that its ink sits where the sign belongs on this letter at (x, y)."""
    left, bottom, right, top = bounds(sign)
    ink_left, ink_bottom, ink_right, ink_top = bounds(letter)
    middle = x + (ink_left + ink_right) / 2
    if sign in pointed.BELOW:
        cx, cy = middle, y - .17 * SIZE
        if letter == "ך":
            cy = y + .25 * SIZE
    elif sign == DAGESH:
        cx, cy = x + ink_left + .35 * (ink_right - ink_left), y + .24 * SIZE
    elif sign == SHIN_DOT:
        cx, cy = x + ink_right - .10 * SIZE, y + .66 * SIZE
    elif sign == SIN_DOT:
        cx, cy = x + ink_left + .10 * SIZE, y + .66 * SIZE
    else:                                                       # holam: high, at the letter's left
        cx, cy = x + ink_left + .06 * SIZE, y + .66 * SIZE
    return cx - (left + right) / 2, cy - (bottom + top) / 2


def draw_line(page, clusters, right=380, y=300, order="after", shift=None, swap=None):
    """`clusters` is the line in reading order: [(letter or space, [signs])]. The page text is written letter by
    letter from the right; `order` puts each point after or before its letter in the file's text order. `shift` moves
    one sign; `swap` draws one sign while the layer names another."""
    x = right
    for at, (letter, signs) in enumerate(clusters):
        x -= advance(letter) if letter != " " else .3 * SIZE
        if letter == " ":
            page.drawString(x, y, " ")
            continue
        placed = []
        for k, sign in enumerate(signs):
            mx, my = mark_origin(sign, letter, x, y)
            if shift and shift[:2] == (at, k):
                mx, my = mx + shift[2], my + shift[3]
            placed.append((mx, my, sign))
        if order == "before":
            for mx, my, sign in placed:
                page.drawString(mx, my, sign)
        page.drawString(x, y, letter)
        if order == "after":
            for mx, my, sign in placed:
                page.drawString(mx, my, sign)


def text_of(clusters):
    return unicodedata.normalize("NFC", "".join(a + "".join(sorted(s, key=unicodedata.combining)) for a, s in clusters))


def cl(*pairs):
    return [(p, []) if isinstance(p, str) else (p[0], list(p[1:])) for p in pairs]


# invented sequences of letters and points; each sign the check knows, on letters of several widths
LINES = [
    cl(("ב", DAGESH, QAMATS), ("ר", PATAH), "ד", " ", ("מ", HIRIQ), ("ק", TSERE), "ם", " ", ("ל", SEGOL), ("ת", SHEVA), "ן"),
    cl(("ש", SHIN_DOT, QAMATS), ("ל", HOLAM), "ם", " ", ("ש", SIN_DOT, PATAH), ("ר", QUBUTS), ("מ", HATAF_PATAH), "ה"),
    cl(("כ", DAGESH, PATAH), ("ד", QAMATS), ("ה", SHEVA), " ", ("מ", PATAH), ("ל", SEGOL), ("ך", SHEVA)),
]


def _pdf(draw, name="P"):
    pdfmetrics.registerFont(TTFont(name, str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 400))
    page.setFont(name, SIZE)
    draw(page)
    page.showPage()
    page.save()
    return data.getvalue()


def _check(pdf, on=True):
    refs = glyphs.references(str(FONTS))
    report, document = [], {}
    pages = build.verified_lines(pdf, refs, set(), None, build.Counter(), report, document, pointed=on)
    return [line.text for _, _, kept in pages for line, _ in kept], dict(+report[0]["drops"]), document


def _one(line=LINES[0], **how):
    return _check(_pdf(lambda p: draw_line(p, line, **how)))


@pytest.mark.parametrize("order", ["after", "before"])
@pytest.mark.parametrize("line", LINES)
def test_a_rightly_pointed_line_comes_out_exactly(line, order):
    got, drops, document = _one(line, order=order)
    assert got == [text_of(line)] and not document["rejected"], (got, drops)


def test_without_the_clearance_asking_pointed_lines_are_still_refused():
    got, drops, _ = _check(_pdf(lambda p: draw_line(p, LINES[0])), on=False)
    assert got == [] and set(drops) <= {"pointed", "other_text_in_crop"} and drops.get("pointed"), drops


def test_a_pointed_and_an_unpointed_line_on_one_page():
    def draw(p):
        draw_line(p, LINES[0], y=300)
        from experiments.pdf_line_pairs.order import display
        p.drawRightString(380, 200, display(SENTENCES[0][:24]))
    got, drops, _ = _check(_pdf(draw))
    assert sorted(got) == sorted([text_of(LINES[0]), SENTENCES[0][:24].strip()]), (got, drops)


# (cluster, sign, move in ems): a point moved to where it does not belong
@pytest.mark.parametrize("move", [
    (4, 0, 0, .83),           # a hiriq lifted above the letters: where a holam sits
    (0, 0, 0, .62),           # a dagesh raised above its letter
    (0, 1, 0, .75),           # a qamats raised above the baseline
    (1, 0, 0, -.72),          # a patah too far under its line to belong to it, yet beside it
    (9, 0, 0, -.72),          # a sheva likewise
])
def test_a_misplaced_point_drops_the_line(move):
    got, drops, _ = _one(shift=(move[0], move[1], move[2] * SIZE, move[3] * SIZE))
    assert text_of(LINES[0]) not in got and not got, (got, drops)


def test_a_point_that_two_letters_could_take_drops_the_line():
    """A tsere slid left until its centre sits on the edge between its letter and the next one."""
    qof = [a for a, _ in LINES[0]].index("\u05e7")
    x = 380 - sum(advance(a) if a != " " else .3 * SIZE for a, _ in LINES[0][:qof + 1])       # the qof's left edge
    mx, _ = mark_origin(TSERE, "\u05e7", x, 300)
    left, _, right, _ = bounds(TSERE)
    got, drops, _ = _one(shift=(qof, 0, x - (mx + (left + right) / 2), 0))
    assert got == [] and drops.get("mark_between_letters"), drops


def test_a_point_drawn_well_away_from_the_line_is_no_part_of_it():
    """Moved off the end of the line: the line as drawn has no point on that letter, and its label says so."""
    got, drops, _ = _one(shift=(1, 0, 3.0 * SIZE, 0))
    without = [(a, [] if a == "\u05e8" else s) for a, s in LINES[0]]
    assert got == [text_of(without)] and drops.get("orphan_mark"), (got, drops)


def test_what_is_labelled_is_what_is_drawn():
    """A point drawn under the next letter is, on the page, that letter's point."""
    moved = cl(("\u05d1", DAGESH, QAMATS), "\u05e8", ("\u05d3", PATAH), " ", ("\u05de", HIRIQ), ("\u05e7", TSERE), "\u05dd")
    got, drops, _ = _one(moved)
    assert got == [text_of(moved)], (got, drops)


def _swapped_font(tmp_path, a, b, name):
    font = FontFile(str(FACE))
    for cmap in {id(t.cmap): t.cmap for t in font["cmap"].tables}.values():
        cmap[ord(a)], cmap[ord(b)] = cmap[ord(b)], cmap[ord(a)]
    for record in font["name"].names:
        if record.nameID in (1, 4, 6):
            record.string = name
    path = tmp_path / f"{name}.ttf"
    font.save(path)
    pdfmetrics.registerFont(TTFont(name, str(path)))
    return name


# the layer names the first sign where the page draws the second
@pytest.mark.parametrize("a,b", [(PATAH, QAMATS), (QAMATS, PATAH), (SHEVA, TSERE), (TSERE, SHEVA), (SEGOL, QUBUTS),
                                 (HIRIQ, SHEVA), (SEGOL, TSERE)])
def test_a_font_that_draws_another_point_than_the_layer_names_drops_the_line(tmp_path, a, b):
    name = _swapped_font(tmp_path, a, b, f"Swap{ord(a):x}{ord(b):x}")
    line = cl(("ב", a), ("ר", a), "ד", " ", ("מ", a), ("ל", a), "ם")
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 400))
    page.setFont(name, SIZE)
    draw_line(page, line)                       # positions are those of the named sign; the ink is the other's
    page.showPage()
    page.save()
    got, drops, _ = _check(data.getvalue())
    assert got == [] and drops.get("mark_shape"), (got, drops)


def test_illegal_combinations_and_unsure_shin_dots_drop_the_line():
    for line, reason in ((cl(("ב", PATAH, QAMATS), "ר", "ד"), "mark_combination"),
                         (cl(("ב", SHIN_DOT), "ר", "ד"), "mark_combination"),
                         (cl(("ש", HOLAM), "ר", "ד"), "shin_dot_unsure"),
                         (cl("ב", "ר", ("ם", QAMATS)), "mark_combination")):
        got, drops, _ = _one(line)
        assert got == [] and drops.get(reason), (reason, drops)
    # an accent: this face has no glyph for it, so the extracted characters are made by hand
    char = extract.Char(chr(0x591), (0, 0, 1, 1), (0, 0, 1, 1), (0, 0), "T", 0, False, 10)
    assert extract._judge_pointed(extract.Line([char], ink=[char])) == "unsupported_mark"


def test_a_piece_cut_off_beside_a_refused_pointed_piece_goes_too():
    def draw(p):
        draw_line(p, cl(("\u05d1", PATAH, QAMATS), "\u05e8", "\u05d3"), right=300, y=300)     # refused: two vowels
        p.drawRightString(340, 300, "\u05de")                                 # a lone letter close beside it
        from experiments.pdf_line_pairs.order import display
        p.drawRightString(380, 150, display(SENTENCES[0][:24]))                # another row stays
    got, drops, _ = _check(_pdf(draw))
    assert got == [SENTENCES[0][:24].strip()] and drops.get("beside_refused_pointed"), (got, drops)


def test_points_without_boxes_of_their_own_are_refused():
    """As when a letter and its points are one cluster and its box is dealt out among them (made-up characters)."""
    def char(text, left, right, bottom=700.0, top=708.0, index=0):
        return extract.Char(text, (left, bottom, right, top), (534.0, 696.0, 543.0, 712.0), (534.0, 700.0),
                            "DavidLibre-Regular", index, False, 14.0)
    letter, sliced = char("\u05d3", 537, 540), char(DAGESH, 534, 537, index=1)
    assert pointed.has_no_own_box([sliced], [letter])
    assert extract._judge_pointed(extract.Line([letter, sliced], ink=[letter, sliced])) == "mark_has_no_own_box"
    assert not pointed.has_no_own_box([char(DAGESH, 535, 537, 702, 704)], [letter])


def test_held_out_and_unnamed_fonts_are_refused_for_pointed_lines():
    assert pointed.font_refusal({"ABCDEF+DrugulinCLM-Bold"}) == "held_out_font"
    assert pointed.font_refusal({"SimpleCLM-Medium", "DavidLibre-Regular"}) == "held_out_font"
    for name in ("CIDFont+F1", "F4", "ABCDEF+F2", ""):
        assert pointed.font_refusal({name}) == "font_unnamed", name
    assert pointed.font_refusal({"DavidLibre-Regular"}) is None


def test_final_letter_check_reads_pointed_words_without_their_points():
    assert pointed.strip_marks(text_of(LINES[0])) == "".join(a for a, _ in LINES[0])


def test_a_clearance_turns_it_on_and_nothing_else_does(tmp_path):
    entry = {"file": "a.pdf", "sha256": "0" * 64, "source_id": "a", "url": "https://example.org/a",
             "image_licence_basis": "cc0", "text_licence": "CC0"}
    path = tmp_path / "clearance.json"
    for value, wanted in ((None, False), (True, True), (False, False)):
        path.write_text(json.dumps({"schema": build.CLEARANCE, "receipt": "made-up", "files": [entry],
                                    **({} if value is None else {"pointed_lines": value})}))
        assert build.asks_pointed(build.load_clearance(path)) is wanted
    path.write_text(json.dumps({"schema": build.CLEARANCE, "receipt": "made-up", "files": [entry],
                                "pointed_lines": "yes"}))
    with pytest.raises(ValueError, match="pointed_lines"):
        build.load_clearance(path)
