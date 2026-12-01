"""The pre-draw pass over a candidate pool, on made-up pages (invented sentences only)."""
import hashlib
import io
import json
import re

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

from fontTools.ttLib import TTFont as FontFile
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_line_pairs import build, predraw
from experiments.pdf_line_pairs.order import display
from tests.test_pdf_line_pairs import FACE, FONTS, SENTENCES


def _pdf(lines_per_page, font_path=FACE, name="P"):
    pdfmetrics.registerFont(TTFont(name, str(font_path)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 400))
    for count in lines_per_page:
        page.setFont(name, 14)
        for row, text in enumerate(SENTENCES[:count]):
            page.drawRightString(390, 360 - 30 * row, display(text))
        page.showPage()
    page.save()
    return data.getvalue()


def _swapped(tmp_path):
    font = FontFile(str(FACE))
    for cmap in {id(t.cmap): t.cmap for t in font["cmap"].tables}.values():
        a, b = ord(SENTENCES[0][1]), ord(SENTENCES[0][0])
        cmap[a], cmap[b] = cmap[b], cmap[a]
    for record in font["name"].names:
        if record.nameID in (1, 4, 6):
            record.string = "PredrawSwapped"
    path = tmp_path / "swapped.ttf"
    font.save(path)
    return path


def _pool(tmp_path, files, pages=None, **changes):
    pdfs = tmp_path / "pdfs"
    pdfs.mkdir(exist_ok=True)
    documents = []
    for source_id, data in files.items():
        (pdfs / f"{source_id}.pdf").write_bytes(data)
        documents.append({"source_id": source_id, "file": f"{source_id}.pdf",
                          "sha256": hashlib.sha256(data).hexdigest(),
                          **({"pages": pages[source_id]} if pages and source_id in pages else {})})
    path = tmp_path / "pool.json"
    path.write_text(json.dumps({"schema": predraw.POOL, "receipt": "made-up", "documents": documents, **changes}))
    return path, pdfs


def test_eligible_pages_exclusions_and_no_text_in_any_output(tmp_path):
    files = {"good": _pdf([7, 4, 5]), "short": _pdf([2], name="P2"),
             "bad": _pdf([7, 7], _swapped(tmp_path), "PS"), "broken": b"not a pdf"}
    pool, pdfs = _pool(tmp_path, files)
    summary = predraw.predraw(pool, pdfs, FONTS, tmp_path / "out")
    assert (predraw.MIN_LINES, predraw.PAGE_CAP) == (5, 30)
    assert summary["eligible_pages"] == {"good": [1, 3]}             # page 2 has four lines
    assert summary["documents_excluded"] == {"no_eligible_page": 1, "glyph_disagrees_with_layer": 1, "error": 1}
    assert summary["rejected_documents_by_failing_font"] and summary["pages_eligible"] == 2
    written = "".join(p.read_text() for p in (tmp_path / "out").rglob("*.json"))
    words = {w for s in SENTENCES for w in s.split() if len(w) > 2}
    prose = re.sub(r"\b[0-9a-f]{40}(?:[0-9a-f]{24})?\b", "", written)    # pinned hashes can spell a year by chance
    assert not any(w in prose or w.encode("unicode_escape").decode() in prose for w in words)
    assert sorted(p.suffix for p in (tmp_path / "out").rglob("*") if p.is_file()) == [".json"] * 5
    # a rejected document is described by its reasons and font names, never by characters
    bad = json.loads((tmp_path / "out/documents/bad.json").read_text())
    assert bad["rejected"] and bad["failing_fonts"] and "failed_pairs" not in bad and '"char"' not in written
    assert not any("\u0590" <= c <= "\u05ff" for c in written) and "\\u05" not in written


def test_the_page_cap_picks_by_hash_among_the_candidates(tmp_path, monkeypatch):
    monkeypatch.setattr(predraw, "PAGE_CAP", 2)
    data = _pdf([7] * 6)
    pool, pdfs = _pool(tmp_path, {"long": data}, pages={"long": [2, 3, 5, 6]})
    summary = predraw.predraw(pool, pdfs, FONTS, tmp_path / "out")
    got = summary["eligible_pages"]["long"]
    assert len(got) == 2 and set(got) <= {2, 3, 5, 6}
    assert got == predraw.chosen_pages(hashlib.sha256(data).hexdigest(), [6, 5, 3, 2])
    record = json.loads((tmp_path / "out/documents/long.json").read_text())
    assert record["verdict_scope"] == "listed_pages_only" and record["pages_examined"] == got


def test_a_stopped_run_continues_and_a_different_one_stops(tmp_path, monkeypatch):
    pool, pdfs = _pool(tmp_path, {"one": _pdf([7]), "two": _pdf([6], name="P3")})
    first = predraw.predraw(pool, pdfs, FONTS, tmp_path / "out")
    (tmp_path / "out/documents/two.json").unlink()
    done = []
    real = build.verified_lines
    monkeypatch.setattr(build, "verified_lines", lambda data, *a, **k: done.append(1) or real(data, *a, **k))
    assert predraw.predraw(pool, pdfs, FONTS, tmp_path / "out") == first and len(done) == 1
    monkeypatch.setattr(predraw, "MIN_LINES", 6)
    with pytest.raises(ValueError, match="made differently"):
        predraw.predraw(pool, pdfs, FONTS, tmp_path / "out")


def test_workers_give_the_same_answer(tmp_path):
    pool, pdfs = _pool(tmp_path, {"one": _pdf([7, 3]), "two": _pdf([6], name="P4")})
    assert predraw.predraw(pool, pdfs, FONTS, tmp_path / "a") == predraw.predraw(pool, pdfs, FONTS, tmp_path / "b", 2)


def test_a_pool_is_refused_when_it_is_not_one(tmp_path):
    data = _pdf([7])
    for changes in ({"receipt": ""}, {"schema": build.CLEARANCE}, {"documents": []}):
        pool, _ = _pool(tmp_path, {"one": data}, **changes)
        with pytest.raises(ValueError):
            predraw.load_pool(pool)
    for pages in ([], [0], [1, 1]):
        pool, _ = _pool(tmp_path, {"one": data}, pages={"one": pages})
        with pytest.raises(ValueError):
            predraw.load_pool(pool)
    with pytest.raises(ValueError, match="twice"):
        predraw.load_pool(_pool(tmp_path, {"one": data, "again": data})[0])
    pool, pdfs = _pool(tmp_path, {"one": data})
    (pdfs / "one.pdf").write_bytes(data + b" ")
    with pytest.raises(ValueError, match="differs"):
        predraw.predraw(pool, pdfs, FONTS, tmp_path / "out")
