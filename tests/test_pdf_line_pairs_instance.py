"""One wrong glyph inside a passing pair, on made-up pages: every letter and digit is also compared on its own.

The faulty document has one font whose Unicode map sends two different glyphs to one character: the usual glyph, drawn
many times, and another letter's glyph, drawn a few times. The pair's verdict is a median, so the few are outvoted."""
import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

from experiments.pdf_line_pairs import build, glyphs
from tests.test_pdf_line_pairs import FONTS, SENTENCES
from tests.test_pdf_line_pairs_same_name import MORE, _page_pdf, _run

MANY = SENTENCES[:4] + SENTENCES[5:] + MORE
LETTER_LINE = "בקבוק קטן עמד על השולחן"                  # drawn with qof
DIGIT_LINE = "נמכרו 77 כרטיסים עוד באותו היום"             # drawn with seven
PLAIN = [line for line in MANY if "ק" not in line]       # sound lines never draw the letter that turns faulty
HEAVY_ALEF = ["אמא ואבא אכלו אגס אדום", "אנשים אוהבים אוויר אביבי", "האוצר נמצא באותה ארץ אחרת",
              "האורח הביא אתו אגוזים", "אנו אוספים אבנים ואגוזים", "אחי אמר שאבי אוהב אותנו"]
SOUND_DIGITS = ["בשנת 1111 נמנו 111 בתים בכפר", "נשארו 11 מפות ועוד 111 ספרים", "בעמוד 111 מופיעים 11 ציורים",
                "אספו 1111 בולים במשך 11 שנים"]
SOUND_DIGITS_TOO = ["בקומה 111 יש 11 חלונות", "הוקצו 1111 שקלים ל 11 חדרים", "ברחוב 111 גרים 11 שכנים",
                    "נשלחו 111 מכתבים תוך 11 ימים"]


def _two_glyphs_one_name(pdf, drawn, named):
    """The same document with the Unicode map naming `drawn`'s glyph as `named`: both glyphs now read as `named`."""
    start = pdf.index(b"begincmap")
    end = pdf.index(b"endcmap", start)
    cmap = pdf[start:end]
    old, new = f"<{ord(drawn):04X}>".encode(), f"<{ord(named):04X}>".encode()
    assert cmap.count(old) == 1 and new in cmap
    return pdf[:start] + cmap.replace(old, new) + pdf[end:]


def _faulty_document(sound, faulty, drawn, named):
    """Two pages: sound lines, then sound lines with the one faulty line at the foot. The sound uses of `named` above it
    fill the sample on its own page too, so that the page's own pair verdict is sound as well."""
    assert not any(drawn in line for line in sound) and drawn in faulty
    first, second = sound[:-6], sound[-6:]
    assert sum(line.count(named) for line in second) > glyphs.SAMPLES, "the control: the page's sample is all sound"
    return _two_glyphs_one_name(_page_pdf([first, second + [faulty]]), drawn, named)


@pytest.mark.parametrize("sound, faulty, drawn, named", [
    (PLAIN[:6] + HEAVY_ALEF, LETTER_LINE, "ק", "א"),
    (SOUND_DIGITS + SOUND_DIGITS_TOO + SOUND_DIGITS[:2], DIGIT_LINE, "7", "1"),
], ids=["letter", "digit"])
def test_a_wrong_glyph_outvoted_inside_a_passing_pair_keeps_no_line(sound, faulty, drawn, named):
    data = _faulty_document(sound, faulty, drawn, named)
    kept, document = _run(data)
    # the control: the pair-level checks see nothing wrong, so only the comparison of each glyph can refuse the line
    assert document["rejected"] == [] and document["pairs_failed"] == [] and not document["embedded_font_pairs_failed"]
    written = set(sound)
    wrong = [text for _, text in kept if text not in written]
    assert not wrong, f"{len(wrong)} kept lines don't read as they are drawn"
    assert set(text for _, text in kept) == written, "every sound line is still kept"


def test_the_instance_drop_is_a_line_drop_only():
    data = _faulty_document(PLAIN[:6] + HEAVY_ALEF, LETTER_LINE, "ק", "א")
    report, document = [], {}
    build.verified_lines(data, glyphs.references(str(FONTS)), set(), None, build.Counter(), report, document)
    assert [dict(r["drops"]).get("glyph_instance_failed", 0) for r in report] == [0, 1]
    assert document["rejected"] == []
