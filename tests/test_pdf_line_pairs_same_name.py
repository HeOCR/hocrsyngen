"""Two fonts under one name, on made-up pages: a faulty one must not pass behind a sound one.

A "faulty" font here draws one letter where the text layer names another: either its program's glyphs are swapped, or the
same program comes with a swapped Unicode map. Every kept line must read as it is drawn."""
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

from experiments.pdf_line_pairs import build, extract, glyphs
from experiments.pdf_line_pairs.order import display
from tests.test_pdf_line_pairs import FACE, FONTS, SENTENCES

NAME, STAND_IN = "DavidLibre-Regular", "DavidLibre-RegulaX"          # same length: renamed in the finished bytes
MORE = ["הדייגים חזרו אל הנמל לפני שקיעת החמה", "בספרייה הישנה שמרו מפות מצוירות ביד",
        "הגנן שתל שורה של עצי לימון צעירים", "התלמידה פתרה את החידה הקשה במהירות"]
SOUND = SENTENCES[:4] + SENTENCES[5:] + MORE[:2]
# drawn only by the second font, never by the sound preamble, so that a kept line says which font it came from
OTHERS = [MORE[2], MORE[3], SENTENCES[4], "הנגר בנה שולחן עגול מעץ אלון ישן", "בערב ישבו כולם סביב המדורה ושתקו"]
SWAPS = [("א", "ל"), ("ב", "ש"), ("מ", "ת"), ("ד", "ק")]
# for the Unicode map: no letter with a final form, or the final-letter check would refuse the file by itself
MAP_SWAPS = [("א", "ל"), ("ב", "ש"), ("ד", "ק")]


def _page_pdf(pages, face=FACE, rename=False, top=360):
    """pages: [[text]], all drawn with `face`."""
    # unique even if this module is imported twice: the library silently keeps the first font a label was given to
    label = f"SameName{uuid.uuid4().hex}"
    pdfmetrics.registerFont(TTFont(label, str(face)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 400), pageCompression=0)
    for lines in pages:
        page.setFont(label, 14)
        for i, text in enumerate(lines):
            page.drawRightString(390, top - 28 * i, display(text))
        page.showPage()
    page.save()
    out = data.getvalue()
    if rename:
        assert STAND_IN.encode() in out
        out = out.replace(STAND_IN.encode(), NAME.encode())
    return out


@pytest.fixture(scope="module")
def faulty_face(tmp_path_factory):
    """DavidLibre with four pairs of letters drawn as each other, under a stand-in name."""
    font = FontFile(FACE)
    original = dict(font.getBestCmap())                      # a copy: the tables below are edited in place
    for table in font["cmap"].tables:
        if table.isUnicode():
            for a, b in SWAPS:
                table.cmap[ord(a)], table.cmap[ord(b)] = original[ord(b)], original[ord(a)]
    for record in font["name"].names:
        if record.nameID in (4, 6):
            record.string = STAND_IN
    path = tmp_path_factory.mktemp("faulty") / "faulty.ttf"
    font.save(path)
    # the control for every case that uses it: the same text really is drawn differently
    assert _pixels_differing(_page_pdf([SOUND[:4]], path, rename=True), _page_pdf([SOUND[:4]])) > 1000
    return path


def _other_unicode_map(pdf):
    """The same document and font program with two letters exchanged in the Unicode map: the text layer now misnames
    what is drawn."""
    start = pdf.index(b"begincmap")
    end = pdf.index(b"endcmap", start)
    cmap = pdf[start:end]
    for a, b in MAP_SWAPS:
        one, two = f"<{ord(a):04X}>".encode(), f"<{ord(b):04X}>".encode()
        assert one in cmap and two in cmap
        cmap = cmap.replace(one, b"<@@@@>").replace(two, one).replace(b"<@@@@>", two)
    return pdf[:start] + cmap + pdf[end:]


def _pixels_differing(first, second, page=0):
    a, b = (np.asarray(pdfium.PdfDocument(d)[page].render(scale=2).to_pil().convert("L")).astype(int)
            for d in (first, second))
    return int((np.abs(a - b) > 64).sum())


def _appended(first, second):
    """Every page of `second` after every page of `first`; each keeps its own embedded fonts."""
    out, saved = pdfium.PdfDocument.new(), io.BytesIO()
    out.import_pages(pdfium.PdfDocument(first))
    out.import_pages(pdfium.PdfDocument(second))
    out.save(saved)
    return saved.getvalue()


def _overlaid(first, second):
    """Page 1 of `second` drawn over page 1 of `first`, as a form, so that both fonts are on one page."""
    out, saved = pdfium.PdfDocument.new(), io.BytesIO()
    out.import_pages(pdfium.PdfDocument(first), [0])
    source = pdfium.PdfDocument(second)
    form = source.page_as_xobject(0, out).as_pageobject()
    page = out[0]
    page.insert_obj(form)
    page.gen_content()
    out.save(saved)
    return saved.getvalue()


def _preamble():
    """Sound pages with far more than the sample cap of every swapped letter, so that whatever comes after under the
    same name is beyond the cap."""
    uses = {c: sum(line.count(c) for line in SOUND) * 5 for pair in SWAPS for c in pair}
    assert min(uses.values()) > glyphs.SAMPLES, uses
    return _page_pdf([SOUND] * 5)


def _run(data):
    report, document = [], {}
    pages = build.verified_lines(data, glyphs.references(str(FONTS)), set(), None, build.Counter(), report, document)
    return [(number, line.text) for number, _, kept in pages for line, _ in kept], document


def _fonts(data):
    """{font name: number of distinct (program, per-page font object) keys}, to show the case is what it says."""
    keys = {}
    doc = pdfium.PdfDocument(data)
    for number in range(len(doc)):
        for line in extract.page_lines(doc[number]):
            for char in line.ink:
                keys.setdefault(char.font, set()).add((char.program, number, char.face))
    return keys


SWAPPED = {c for pair in SWAPS for c in pair}


def _no_faulty_program_line(kept):
    """With a faulty program the layer names what was written and the page draws the swapped letters: any kept line of
    that font that holds one of them is wrong."""
    assert all(set(text) & SWAPPED for text in OTHERS), "the control: every faulty line holds a swapped letter"
    wrong = [text for _, text in kept if text in OTHERS]
    assert not wrong, f"{len(wrong)} lines kept from the faulty font"


def _no_misnamed_line(kept, written):
    """With a faulty Unicode map the page draws what was written and the layer misnames it."""
    wrong = [text for _, text in kept if text not in written]
    assert not wrong, f"{len(wrong)} kept lines don't read as they are drawn"


LOW = 150          # the second font's lines sit lower, so that two overlaid pages don't touch


def test_another_program_under_the_same_name_on_later_pages(faulty_face):
    second = _page_pdf([OTHERS], faulty_face, rename=True)
    kept, _ = _run(_appended(_preamble(), second))
    _no_faulty_program_line(kept)


def test_another_program_under_the_same_name_on_the_same_page(faulty_face):
    first = _page_pdf([SOUND[:5]])
    second = _page_pdf([OTHERS], faulty_face, rename=True, top=LOW)
    page = _overlaid(first, second)
    assert list(_fonts(page)) == [NAME] and len({face for _, _, face in _fonts(page)[NAME]}) == 2
    kept, _ = _run(_appended(_preamble(), page))
    _no_faulty_program_line(kept)


def test_the_same_program_with_another_unicode_map_on_later_pages():
    data = _appended(_preamble(), _other_unicode_map(_page_pdf([SOUND[:6]])))
    doc = pdfium.PdfDocument(data)
    assert len(doc) == 6 and list(_fonts(data)) == [NAME]
    # the control: page 6 is drawn exactly as the sound page is; only what the text layer says has changed
    plain = _appended(_preamble(), _page_pdf([SOUND[:6]]))
    assert _pixels_differing(data, plain, page=5) == 0
    assert [c.text for ln in extract.page_lines(doc[5]) for c in ln.ink] != \
        [c.text for ln in extract.page_lines(pdfium.PdfDocument(plain)[5]) for c in ln.ink]
    kept, document = _run(data)
    assert "final_letters_misplaced" not in document["rejected"]
    _no_misnamed_line(kept, set(SOUND))


def test_the_same_program_with_another_unicode_map_on_the_same_page():
    first = _page_pdf([SOUND[:5]])
    second = _other_unicode_map(_page_pdf([OTHERS], top=LOW))
    page = _overlaid(first, second)
    assert len({face for _, _, face in _fonts(page)[NAME]}) == 2
    kept, _ = _run(_appended(_preamble(), page))
    _no_misnamed_line(kept, set(SOUND + OTHERS))


def test_faulty_uses_spread_over_pages_still_reject_the_file(faulty_face):
    """One faulty line a page, each page's font its own copy: no copy reaches the sure count alone."""
    data = _preamble()
    for text in OTHERS[:3]:
        data = _appended(data, _page_pdf([[text]], faulty_face, rename=True))
    kept, document = _run(data)
    assert "glyph_disagrees_with_layer" in document["rejected"] and kept == []


def test_two_sound_fonts_under_one_name_lose_nothing():
    data = _appended(_page_pdf([SOUND[:6]]), _page_pdf([MORE]))
    kept, document = _run(data)
    assert sorted(t for _, t in kept) == sorted(SOUND[:6] + MORE) and document["rejected"] == []
