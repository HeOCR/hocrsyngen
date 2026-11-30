"""Born-digital PDF line pairs, on made-up pages built here (invented sentences only)."""
import hashlib
import io
import json
from pathlib import Path

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

from fontTools.ttLib import TTFont as FontFile
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from experiments.pdf_line_pairs import build, extract, glyphs, verify
from experiments.pdf_line_pairs.order import display, to_logical

FONTS = Path(__file__).parents[1] / "src/hocrsyngen/data/synthetic/fonts"
FACE = FONTS / "DavidLibre-Regular.ttf"
SENTENCES = [
    "הילדים שיחקו בגן הציבורי אחרי הצהריים",
    "מחר בבוקר נצא לטיול ארוך בהרים הגבוהים",
    "הספרן סידר את הכרכים החדשים על המדפים",
    "בשנת 1987 נבנה הגשר הישן מעל הנחל",
    "(ראו את הפרק הקודם) לפני שתמשיכו לקרוא",
    "האופה הכין לחמים טריים ועוגות קטנות לאורחים",
    "גשם חזק ירד כל הלילה ומילא את הבורות",
]


def _pdf(draw, font_path=FACE, name="T"):
    pdfmetrics.registerFont(TTFont(name, str(font_path)))
    data = io.BytesIO()
    page = canvas.Canvas(data, pagesize=(420, 400))
    page.setFont(name, 14)
    draw(page)
    page.showPage()
    page.save()
    return data.getvalue()


def _lines(page, sentences=SENTENCES, y=360):
    for i, text in enumerate(sentences):
        page.drawRightString(390, y - 30 * i, display(text))


def _check(pdf):
    refs = glyphs.references(str(FONTS))
    report, document = [], {}
    pages = build.verified_lines(pdf, refs, set(), None, build.Counter(), report, document)
    return [line.text for _, _, kept in pages for line, _ in kept], report[0]["drops"], document


def test_logical_order_of_mixed_lines_and_refusal_when_unsure():
    for text in SENTENCES + ["המחיר הוא 1,250 שקלים בלבד", "טלפון: 03-5551234 בשעות היום"]:
        got, reason = to_logical(display(text), text)
        assert (got, reason) == (text, None)
    # two numbers joined by a dash: refused unless the reader's own order confirms the reading
    assert to_logical(display("שנים 12 – 15 בלבד"), None)[0] is None


def test_clean_page_gives_exact_lines():
    got, drops, document = _check(_pdf(_lines))
    assert document["rejected"] == [] and sorted(got) == sorted(SENTENCES), (drops, document)


def test_text_the_page_does_not_show_is_dropped():
    def draw(page):
        _lines(page, SENTENCES[:3])
        hidden = page.beginText(60, 250)
        hidden.setTextRenderMode(3)
        hidden.setFont("T", 14)
        hidden.textOut(display("שורה נסתרת שאיש אינו רואה"))
        page.saveState()                       # the render mode outlives the text object
        page.drawText(hidden)
        page.restoreState()
        page.setFillColorRGB(1, 1, 1)
        page.drawRightString(390, 220, display("לבן על גבי לבן"))
        page.setFillColorRGB(0, 0, 0)
        page.drawRightString(390, 190, display("שורה שמכוסה במלבן"))
        page.setFillColorRGB(1, 1, 1)
        page.rect(200, 184, 200, 24, stroke=0, fill=1)
        page.setFillColorRGB(0, 0, 0)
        page.drawRightString(390, 150, display("שורה שקו עובר דרכה"))
        page.line(150, 154, 400, 154)
        struck = display("כתם שאינו טקסט צמוד לשורה")
        page.drawRightString(390, 80, struck)
        page.rect(390 - page.stringWidth(struck, "T", 14) - .5, 81, .8, 7, stroke=0, fill=1)
        page.drawRightString(520, 110, display("שורה מחוץ לדף"))

    got, drops, _ = _check(_pdf(draw))
    assert sorted(got) == sorted(SENTENCES[:3]), (got, drops)
    assert drops["invisible_or_covered"] >= 2 and drops["other_ink_in_crop"] >= 1 and drops["off_page"] >= 1


@pytest.mark.parametrize("pair", [("א", "ו"), ("ל", "ב")])
def test_a_font_that_draws_another_letter_rejects_the_document(tmp_path, pair):
    font = FontFile(str(FACE))
    for cmap in {id(t.cmap): t.cmap for t in font["cmap"].tables}.values():      # subtables can share one dict
        a, b = map(ord, pair)
        if a in cmap and b in cmap:
            cmap[a], cmap[b] = cmap[b], cmap[a]
    for record in font["name"].names:          # a new name, so that the PDF writer doesn't reuse the loaded original
        if record.nameID in (1, 4, 6):
            record.string = "Swapped" + str(ord(pair[0]))
    swapped = tmp_path / "swapped.ttf"
    font.save(swapped)
    # the layer says SENTENCES; the page draws each letter of the pair as the other one
    got, _, document = _check(_pdf(_lines, swapped, "S" + pair[0]))
    assert got == [] and "glyph_disagrees_with_layer" in document["rejected"], document
    report = build.character_map_report({"d": document})
    assert report["documents_rejected"] == 1 and report["rejected_documents_fonts"]["d"] and report["share_dropped"] == 1


def test_misplaced_final_letters_mark_a_reversed_layer():
    assert not verify.finals_fail(*verify.final_letter_errors(SENTENCES))
    assert verify.finals_fail(*verify.final_letter_errors([" ".join(w[::-1] for w in s.split()) for s in SENTENCES]))


def test_clearance_is_enforced_and_rows_name_their_source(tmp_path):
    pdf = _pdf(_lines)
    (tmp_path / "a.pdf").write_bytes(pdf)
    entry = {"file": "a.pdf", "sha256": hashlib.sha256(pdf).hexdigest(), "source_id": "made-up-a",
             "url": "madeup:a", "image_licence_basis": "cc0", "text_licence": "CC0"}
    clearance = tmp_path / "clearance.json"

    def write(**changes):
        clearance.write_text(json.dumps({"schema": build.CLEARANCE, "receipt": "test", "files": [entry | changes]}))

    for changes in ({"text_licence": "CC-BY-NC"}, {"image_licence_basis": "cc_by_nd"}, {"file": "../a.pdf"}):
        write(**changes)
        with pytest.raises(ValueError):
            build.load_clearance(clearance)
    write(sha256="0" * 64)
    with pytest.raises(ValueError, match="cleared sha256"):
        build.build(clearance, tmp_path, tmp_path / "bad", FONTS, variants=("flatbed",))
    write()
    with pytest.raises(ValueError, match="calibration"):
        build.build(clearance, tmp_path, tmp_path / "nofit", FONTS)
    manifest = build.build(clearance, tmp_path, tmp_path / "out", FONTS, variants=("flatbed", "office_mfp"),
                           tags=["private-tag"])
    import pyarrow.parquet as pq

    rows = pq.read_table(tmp_path / "out/public/train-00000.parquet").to_pylist()
    assert manifest["builder"]["ocr_model_or_learned_recognizer"] is None and len(rows) == 2 * len(SENTENCES)
    assert manifest["character_map_check"]["documents_rejected"] == 0
    assert manifest["documents"]["made-up-a"]["verdict_scope"] == "every_page"
    assert manifest["documents"]["made-up-a"]["pages_examined"] == [1]
    for row in rows:
        assert row["source_pdf_sha256"] == entry["sha256"] and row["source_url"] == "madeup:a"
        assert row["text"] in SENTENCES and row["ocr_text"] is None and "private-tag" not in row["tags"]
