"""A very long made-up document is checked in bounded memory: no render outlives its page unless it was asked for."""
import io
import tracemalloc
import weakref

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "numpy"):
    pytest.importorskip(name)

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_line_pairs import build, glyphs
from experiments.pdf_line_pairs.order import display
from tests.test_pdf_line_pairs import FACE, FONTS, SENTENCES

PAGES, SHORT, KEEP = 900, 90, {1, 450, 900}


def _long_pdf(count):
    """One short line on each of `count` very small pages, so that the test is cheap to render."""
    pdfmetrics.registerFont(TTFont("Long", str(FACE)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(250, 40))
    for number in range(count):
        page.setFont("Long", 11)
        page.drawRightString(240, 16, display(SENTENCES[number % 4]))
        page.showPage()
    page.save()
    return data.getvalue()


def _check(pdf, monkeypatch):
    """Run the whole check; return (result, report, most renders alive at once, peak traced bytes, shapes held)."""
    alive, most, held = weakref.WeakSet(), [0], {}
    real_fromarray, real_verdicts = build.Image.fromarray, glyphs.pair_verdicts

    class Counting:
        @staticmethod
        def fromarray(array):
            image = real_fromarray(array)
            key = type("Key", (), {})()
            image._alive_key = key                    # a PIL image can't be hashed; its attribute lives as long as it
            alive.add(key)
            most[0] = max(most[0], len(alive))
            return image

    def spy(samples, refs):
        held.update({pair: (len(shapes), samples.uses[pair]) for pair, shapes in samples.shapes.items()})
        return real_verdicts(samples, refs)

    monkeypatch.setattr(build, "Image", Counting)
    monkeypatch.setattr(glyphs, "pair_verdicts", spy)
    refs, report, document = glyphs.references(str(FONTS)), [], {}
    tracemalloc.start()
    pages = build.verified_lines(pdf, refs, set(), None, build.Counter(), report, document, keep_images=KEEP)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return pages, report, most[0], peak, held


def test_a_900_page_document_stays_bounded(monkeypatch):
    _, _, _, short_peak, _ = _check(_long_pdf(SHORT), monkeypatch)
    monkeypatch.undo()
    pages, report, most, peak, held = _check(_long_pdf(PAGES), monkeypatch)
    assert len(report) == PAGES and sum(r["lines_kept"] for r in report) == PAGES
    # only the pages asked for come back with a render, and renders never pile up
    assert {number for number, image, _ in pages if image is not None} == KEEP & {n for n, _, _ in pages}
    assert most <= len(KEEP) + 1
    # the glyph samples are capped, while every use is still counted
    assert all(shapes <= glyphs.SAMPLES for shapes, _ in held.values()) and max(u for _, u in held.values()) > PAGES / 9
    # what still grows with length is the lines themselves; a retained render (hundreds of kB even here) would not fit
    assert (peak - short_peak) / (PAGES - SHORT) < 100_000, (short_peak, peak)
