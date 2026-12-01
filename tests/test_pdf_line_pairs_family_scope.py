"""The family glyph scope on made-up pages: a failing font's family is dropped instead of the whole file.

A "wrong" kept line is one drawn with a faulty font whose text holds a character that font draws as another."""
import io
import uuid

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

import numpy as np
import pypdfium2 as pdfium
from fontTools.ttLib import TTFont as FontFile
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_line_pairs import build, glyphs
from experiments.pdf_line_pairs.order import display
from tests.test_pdf_line_pairs import FACE, FONTS, SENTENCES
from tests.test_pdf_line_pairs_same_name import (LOW, MORE, OTHERS, SOUND, SWAPS, _appended, _other_unicode_map,
                                                 _overlaid, _page_pdf, _preamble, faulty_face)  # noqa: F401

SECOND = FONTS / "Tinos-Regular.ttf"
TEXT = SENTENCES + MORE[:2]
YEARS = ["בשנת 1947 נבנה הגשר הישן מעל הנחל", "בשנת 1774 נסללה הדרך אל הכפר", "נמסרו 4471 ספרים לבית הספר"]
SPREAD = ["נמצאו שם 47 ספרים", "הוזמנו אז 74 כיסאות", "נותרו שם 47 מפות"]
LOOKALIKE = ["שלום לכולם בבוקר טוב ונעים", "הסוס הסתובב מסביב לספסל הישן", "הם סיפרו סיפורים עם סוף טוב"]
POINTS = ["אחר כך, בבוקר, יצאנו לדרך", "הגענו אל הנהר, ושם נחנו.", "בערב חזרנו הביתה, עייפים."]
FAULTS = {"many": SWAPS, "digits": [("4", "7")], "alike": [("ם", "ס")], "points": [(".", ",")],
          "digits-and-points": [("4", "7"), (".", ",")]}


@pytest.fixture(scope="module")
def faces(tmp_path_factory):
    """{fault: (font path, the characters it draws as another)}: Tinos with glyphs swapped, each under its own name."""
    folder, made = tmp_path_factory.mktemp("faces"), {}
    for fault, swaps in FAULTS.items():
        font = FontFile(SECOND)
        original = dict(font.getBestCmap())
        for table in font["cmap"].tables:
            if table.isUnicode():
                for a, b in swaps:
                    table.cmap[ord(a)], table.cmap[ord(b)] = original[ord(b)], original[ord(a)]
        for record in font["name"].names:
            if record.nameID in (1, 4, 6, 16):
                record.string = "Broken" + fault.title().replace("-", "")
        path = folder / f"{fault}.ttf"
        font.save(path)
        made[fault] = (path, {c for pair in swaps for c in pair})
    return made


def _pdf(pages):
    """pages: [[(font path, text)]]"""
    labels, data = {}, io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 400))
    for lines in pages:
        for i, (path, text) in enumerate(lines):
            if path not in labels:
                labels[path] = f"Scope{uuid.uuid4().hex}"
                pdfmetrics.registerFont(TTFont(labels[path], str(path)))
            page.setFont(labels[path], 14)
            page.drawRightString(390, 370 - 30 * i, display(text))
        page.showPage()
    page.save()
    return data.getvalue()


def _run(data, scope):
    report, document = [], {}
    pages = build.verified_lines(data, glyphs.references(str(FONTS)), set(), None, build.Counter(), report, document,
                                 glyph_scope=scope)
    return [(number, line.text) for number, _, kept in pages for line, _ in kept], document


def _case(name, faces):
    on = lambda face, lines: [(face, t) for t in lines]  # noqa: E731
    a = lambda lines: on(FACE, lines)  # noqa: E731
    many, digits, alike, points = (faces[k][0] for k in ("many", "digits", "alike", "points"))
    return {
        "C1": [a(TEXT[:6]), on(many, TEXT[:7]), a(TEXT[6:])],
        "C2": [a(TEXT[:6]), on(many, TEXT[:6]), a(TEXT[6:]) + on(many, TEXT[3:6])],
        "C3": [a(TEXT[:5]), on(digits, YEARS), a(TEXT[5:]) + on(digits, [YEARS[1]])],
        "C4": [a(TEXT[:6]), a(TEXT[6:]) + on(digits, SPREAD[:1])],
        "C6": [a(TEXT[:6]), on(alike, LOOKALIKE)],
        "C7": [a(TEXT[:6]), on(many, TEXT[:6]), on(alike, LOOKALIKE)],
        "C8": [a(TEXT[:6]), on(many, TEXT[:6]), on(points, POINTS)],
        "C9": [a(TEXT[:3]) + on(digits, SPREAD[:1]), a(TEXT[3:6]) + on(digits, SPREAD[1:2]),
               a(TEXT[6:]) + on(digits, SPREAD[2:])],
    }[name]


def _wrong(pages, faces):
    bad = {path: chars for path, chars in faces.values()}
    return {(n, t) for n, lines in enumerate(pages, 1) for f, t in lines if f in bad and set(t) & bad[f]}


def _drawn_wrong(pages, data, faces, wrong):
    """The control: every wrong line looks different from the same line drawn with the sound source font."""
    twin = _pdf([[(SECOND if f != FACE else FACE, t) for f, t in lines] for lines in pages])
    a, b = pdfium.PdfDocument(data), pdfium.PdfDocument(twin)
    for number, lines in enumerate(pages, 1):
        for i, (_, text) in enumerate(lines):
            if (number, text) in wrong:
                x, y = (np.asarray(d[number - 1].render(scale=3).to_pil().convert("L")).astype(int) for d in (a, b))
                base = (400 - (370 - 30 * i)) * 3
                assert (np.abs(x[base - 48:base + 18] - y[base - 48:base + 18]) > 64).sum() > 40, (number, i)


def test_sound_pages_are_kept_as_the_default_keeps_them():
    data = _pdf([[(FACE, t) for t in TEXT[:6]], [(FACE, t) for t in TEXT[6:] + YEARS], [(SECOND, t) for t in TEXT[:5]]])
    kept, document = _run(data, "family")
    assert kept == _run(data, "file")[0] and len(kept) == 6 + len(TEXT[6:] + YEARS) + 5
    assert document["rejected"] == [] and document["font_families_dropped"] == []


@pytest.mark.parametrize("name", ["C1", "C2", "C3", "C4", "C6", "C7", "C9"])
def test_no_wrong_line_is_kept_and_sound_fonts_survive(name, faces):
    pages = _case(name, faces)
    data, wrong = _pdf(pages), _wrong(pages, faces)
    assert wrong
    _drawn_wrong(pages, data, faces, wrong)
    kept, _ = _run(data, "family")
    assert not set(kept) & wrong, f"{len(set(kept) & wrong)} wrong lines kept"
    sound = {(n, t) for n, lines in enumerate(pages, 1) for f, t in lines if f == FACE}
    assert sound <= set(kept), "every line of the sound font is kept"


def test_the_known_cost_a_punctuation_fault_is_kept(faces):
    """Punctuation is never compared. The default refuses these only because another font in the file fails."""
    pages = _case("C8", faces)
    data, wrong = _pdf(pages), _wrong(pages, faces)
    _drawn_wrong(pages, data, faces, wrong)
    assert _run(data, "file")[0] == []
    kept, _ = _run(data, "family")
    assert set(kept) & wrong == {(3, t) for t in POINTS}, "the documented leak, and nothing else"


def test_what_the_family_drop_adds_to_the_glyph_by_glyph_check(faces):
    """One font with swapped digits and swapped punctuation. Each wrong digit is refused by itself; the wrong
    punctuation can't be compared, and only the distrust of the whole family refuses those lines."""
    face, chars = faces["digits-and-points"]
    assert not any(set(t) & {"4", "7"} for t in POINTS), "the control: these lines hold no wrong digit"
    pages = [[(FACE, t) for t in TEXT[:6]], [(face, t) for t in YEARS + POINTS]]
    data, wrong = _pdf(pages), {(2, t) for t in YEARS + POINTS if set(t) & chars}
    assert {(2, t) for t in POINTS} <= wrong
    _drawn_wrong(pages, data, faces, wrong)
    kept, document = _run(data, "family")
    assert not set(kept) & wrong and {(1, t) for t in TEXT[:6]} <= set(kept)
    assert document["font_families_dropped"] == ["brokendigitsandpoints"]


def test_one_family_under_its_several_names():
    for names, want in ((("ArialMT", "Arial-BoldMT", "Arial-ItalicMT", "ABCDEF+Arial-BoldItalicMT", "Arial,Bold"), "arial"),
                        (("TimesNewRomanPSMT", "TimesNewRomanPS-BoldMT", "TimesNewRomanPS-ItalicMT",
                          "TimesNewRomanPS-BoldItalicMT", "TimesNewRoman"), "timesnewroman")):
        assert {glyphs.family(n) for n in names} == {want}, {n: glyphs.family(n) for n in names}
    assert glyphs.family("DavidLibre-Regular") == "davidlibre" != glyphs.family("MiriamLibre-Regular")
    assert glyphs.family("MT") == "mt"                                  # never stripped down to nothing


def test_rows_carry_their_families_and_family_only_drops_are_counted(faces):
    face, _ = faces["digits-and-points"]
    data = _pdf([[(FACE, t) for t in TEXT[:6]], [(face, t) for t in YEARS + POINTS]])
    report, document = [], {}
    pages = build.verified_lines(data, glyphs.references(str(FONTS)), set(), None, build.Counter(), report, document,
                                 glyph_scope="family")
    only_family = sum(r["drops"].get("glyph_family_dropped", 0) for r in report)
    assert only_family >= len(POINTS) and document["glyph_family_lines_dropped"] == only_family
    summary = build.character_map_report({"a": document})
    assert summary["lines_dropped_only_by_family"] == only_family
    line, box = pages[0][2][0]
    entry = {"sha256": "0" * 64, "source_id": "a", "url": "madeup:a", "image_licence_basis": "cc0", "text_licence": "CC0"}
    row = build.make_row("a/p0001/l000/x", b"png", line, box, entry, 1, "x", "rendered_simulation", {"seed": 1})
    assert __import__("json").loads(row["capture_params"]) == {"font_families": ["davidlibre"], "seed": 1}


def test_uses_lost_with_a_removed_page(faces):
    """C10: one use of the fault stays, two go with a page removed before the file reaches the check."""
    digits = faces["digits"][0]
    pages = [[(FACE, t) for t in TEXT[:5]] + [(digits, SPREAD[0])], [(FACE, t) for t in TEXT[5:]],
             [(digits, SPREAD[1]), (digits, SPREAD[2])]]
    full = _pdf(pages)
    out, saved = pdfium.PdfDocument.new(), io.BytesIO()
    out.import_pages(pdfium.PdfDocument(full), [0, 1])
    out.save(saved)
    kept, document = _run(saved.getvalue(), "family")
    assert (1, SPREAD[0]) not in kept and document["font_families_dropped"] == ["brokendigits"]
    assert {t for _, t in kept} == set(TEXT)


@pytest.mark.parametrize("shape", ["program-later", "program-same-page", "map-later", "map-same-page"])
def test_two_fonts_under_one_name(shape, faulty_face):  # noqa: F811
    if shape == "program-later":
        data, bad = _appended(_preamble(), _page_pdf([OTHERS], faulty_face, rename=True)), set(OTHERS)
    elif shape == "program-same-page":
        page = _overlaid(_page_pdf([SOUND[:5]]), _page_pdf([OTHERS], faulty_face, rename=True, top=LOW))
        data, bad = _appended(_preamble(), page), set(OTHERS)
    elif shape == "map-later":
        data, bad = _appended(_preamble(), _other_unicode_map(_page_pdf([SOUND[:6]]))), None
    else:
        page = _overlaid(_page_pdf([SOUND[:5]]), _other_unicode_map(_page_pdf([OTHERS], top=LOW)))
        data, bad = _appended(_preamble(), page), None
    kept, document = _run(data, "family")
    wrong = [t for _, t in kept if (t in bad if bad else t not in set(SOUND + OTHERS))]
    assert not wrong, f"{len(wrong)} wrong lines kept"
    assert document["font_families_dropped"] == ["davidlibre"], "the family is distrusted whole, its sound copy too"


def test_the_scope_needs_the_whole_file_and_a_receipt(tmp_path):
    data = _pdf([[(FACE, t) for t in TEXT[:3]], [(FACE, t) for t in TEXT[3:6]]])
    refs = glyphs.references(str(FONTS))
    for excluded, max_pages in (({2}, None), (set(), 1)):
        with pytest.raises(ValueError, match="whole file"):
            build.verified_lines(data, refs, excluded, max_pages, build.Counter(), [], {}, glyph_scope="family")
    with pytest.raises(ValueError, match="glyph_scope"):
        build.verified_lines(data, refs, set(), None, build.Counter(), [], {}, glyph_scope="page")
    entry = {"file": "a.pdf", "sha256": "0" * 64, "source_id": "a", "url": "madeup:a", "image_licence_basis": "cc0",
             "text_licence": "CC0"}
    good = {"schema": build.CLEARANCE, "receipt": "test", "files": [entry], "glyph_scope": "family",
            "glyph_scope_receipt": "test"}
    path = tmp_path / "clearance.json"
    for changed, ok in ((good, True), ({k: v for k, v in good.items() if k != "glyph_scope_receipt"}, False),
                        (good | {"files": [entry | {"pages_excluded": [2]}]}, False),
                        (good | {"glyph_scope": "page"}, False)):
        path.write_text(__import__("json").dumps(changed))
        if ok:
            assert build.load_clearance(path)["glyph_scope"] == "family"
        else:
            with pytest.raises(ValueError):
                build.load_clearance(path)
