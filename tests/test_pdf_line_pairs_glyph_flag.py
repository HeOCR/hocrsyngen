"""The glyph-flag mode on made-up pages: lines the glyph check would refuse are kept and tagged, nothing else changes."""
import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

from collections import Counter

from experiments.pdf_line_pairs import build, glyphs, verify
from tests.test_pdf_line_pairs import FACE, FONTS
from tests.test_pdf_line_pairs_family_scope import _case, _pdf, _wrong, faces  # noqa: F401
from tests.test_pdf_line_pairs_instance import (HEAVY_ALEF, LETTER_LINE, PLAIN, _faulty_document)


def _lines(data, scope, mode=None):
    """mode None leaves the argument out: the default itself."""
    report, document = [], {}
    extra = {} if mode is None else {"glyph_mode": mode}
    pages = build.verified_lines(data, glyphs.references(str(FONTS)), set(), None, Counter(), report, document,
                                 glyph_scope=scope, **extra)
    return [(number, line.text, tuple(getattr(line, "glyph_flags", ()))) for number, _, kept in pages for line, _ in kept], \
        document, report


@pytest.mark.parametrize("name", ["C1", "C2", "C3", "C7"])
@pytest.mark.parametrize("scope", ["file", "family"])
def test_the_default_is_unchanged_and_tags_nothing(name, scope, faces):  # noqa: F811
    data = _pdf(_case(name, faces))
    first, document, report = _lines(data, scope)
    again, _, _ = _lines(data, scope, "drop")
    assert not [1 for _, t, f in first if f]
    assert first == again and all(flags == () for _, _, flags in first)
    assert "glyph_mode" not in document and not any("flags" in r for r in report)


@pytest.mark.parametrize("name", ["C1", "C2", "C3", "C7", "C9"])
@pytest.mark.parametrize("scope", ["file", "family"])
def test_flag_mode_keeps_what_drop_refuses_and_tags_exactly_that(name, scope, faces):  # noqa: F811
    pages = _case(name, faces)
    data = _pdf(pages)
    dropped_mode, _, _ = _lines(data, scope)             # the default
    flag_mode, document, report = _lines(data, scope, "flag")
    kept_plain = {(n, t) for n, t, _ in dropped_mode}
    kept_flag = {(n, t) for n, t, _ in flag_mode}
    assert kept_plain <= kept_flag, "every line kept by default is still kept"
    every = {(n, t) for n, lines in enumerate(pages, 1) for _, t in lines}
    assert kept_flag == every, "nothing the glyph check refused is lost"
    refused = kept_flag - kept_plain
    assert refused, "the control: the default refuses something here"
    flagged = {(n, t) for n, t, flags in flag_mode if flags}
    assert flagged == refused, "exactly the lines the default refuses are tagged"
    assert not any(flags for (n, t, flags) in flag_mode if (n, t) in kept_plain)
    assert document["glyph_mode"] == "flag" and document["glyph_check_lines_dropped"] == 0
    assert sum(document["glyph_flagged"].values()) >= len(refused)
    assert sum(sum(r.get("flags", {}).values()) for r in report) == sum(document["glyph_flagged"].values())


def test_every_level_is_tagged(faces):  # noqa: F811
    pages = _case("C1", faces)
    data = _pdf(pages)
    flags = {f for _, _, fl in _lines(data, "family", "flag")[0] for f in fl}
    assert {"pair", "family"} <= flags
    assert "file" in {f for _, _, fl in _lines(data, "file", "flag")[0] for f in fl}, "a sure failure flags the file's lines"
    letter = _faulty_document(PLAIN[:6] + HEAVY_ALEF, LETTER_LINE, "ק", "א")
    lines, document, _ = _lines(letter, "file", "flag")
    sound = set(PLAIN[:6] + HEAVY_ALEF)               # the faulty line reads differently from how it is drawn
    odd = [(t, fl) for _, t, fl in lines if t not in sound]
    assert len(odd) == 1 and odd[0][1] == ("instance",), odd
    assert all(fl == () for _, t, fl in lines if t in sound) and document["rejected"] == []
    assert {t for _, t, _ in lines} - {odd[0][0]} == sound, "every sound line is kept, untagged"


def test_a_document_the_final_letter_check_rejects_is_still_rejected(monkeypatch, faces):  # noqa: F811
    data = _pdf(_case("C1", faces))
    monkeypatch.setattr(verify, "finals_fail", lambda wrong, words: True)
    lines, document, report = _lines(data, "family", "flag")
    assert lines == [] and document["rejected"] == ["final_letters_misplaced"]
    assert sum(r["drops"]["document_rejected"] for r in report) > 0


def test_rows_carry_the_flag_as_a_tag_and_sound_rows_are_unchanged():
    from types import SimpleNamespace as N
    entry = {"sha256": "a" * 64, "source_id": "s", "url": "u", "image_licence_basis": "x", "text_licence": "y"}
    base = dict(box=(0, 0, 1, 1))
    ink = [N(font="Foo-Regular")]
    sound = N(text="abc", ink=ink)
    flagged = N(text="abc", ink=ink, glyph_flags=["pair", "instance"])
    a = build.make_row("i", b"png", sound, base["box"], entry, 1, "scan", "scan", {})
    b = build.make_row("i", b"png", flagged, base["box"], entry, 1, "scan", "scan", {})
    assert a["tags"] == ["born_digital_pdf", "capture:scan"]
    assert b["tags"] == ["born_digital_pdf", "capture:scan", "glyph_flag:pair", "glyph_flag:instance"]
    assert {k: v for k, v in a.items() if k != "tags"} == {k: v for k, v in b.items() if k != "tags"}


def test_an_unknown_mode_is_refused(faces):  # noqa: F811
    with pytest.raises(ValueError, match="glyph_mode"):
        _lines(_pdf(_case("C1", faces)), "family", "fix")
