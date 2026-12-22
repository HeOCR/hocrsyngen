import json

import pytest

from hocrsyngen.line_render import governed_faces, pointed_font_faults, render_lines
from hocrsyngen.mark_placement import mark_faults

POINTED = [{"id": f"p{i}", "text": "הַדֹּב הַחוּם שָׁתָה תֵּה בַּגַּן"} for i in range(8)]
PLAIN = [{"id": "plain", "text": "הדב החום שתה תה בגן"}]


def test_the_font_file_is_judged_not_the_family():
    faces = governed_faces()
    below = mark_faults(str(faces["tinos-regular"].path))
    assert {"patah", "qamats", "hiriq", "sheva"} <= below.keys() and "holam" not in below
    assert mark_faults(str(faces["tinos-bold"].path)) == {}


@pytest.mark.parametrize("weight", [400, 550, 700])
def test_a_covered_but_hidden_holam_is_a_fault(weight):
    faces = governed_faces()
    assert list(mark_faults(str(faces["open-sans"].path), weight)) == ["holam"]
    assert mark_faults(str(faces["heebo"].path), weight) == {}


def test_only_the_two_known_packaged_files_fail():
    assert pointed_font_faults(governed_faces().values(), (400, 700)).keys() == {"tinos-regular", "open-sans"}


@pytest.mark.parametrize("bad", ["tinos-regular", "open-sans"])
def test_a_named_bad_font_stops_a_pointed_run_before_writing(tmp_path, bad):
    with pytest.raises(ValueError, match="misplace or hide vowel marks"):
        render_lines(POINTED, tmp_path / "out", seed=1, fonts=["alef-regular", bad], preset="none")
    assert not (tmp_path / "out").exists()
    assert render_lines(PLAIN, tmp_path / "plain", seed=1, fonts=[bad], preset="none")["rendered"] == 1


def test_without_named_fonts_the_bad_ones_are_left_out_and_recorded(tmp_path):
    rows = [{"id": f"{r['id']}-{k}", "text": r["text"]} for k in range(4) for r in POINTED]
    summary = render_lines(rows, tmp_path, seed=1, preset="none")
    assert summary["fonts_left_out_for_marks"].keys() == {"tinos-regular", "open-sans"}
    used = {json.loads(line)["font_id"] for line in (tmp_path / "manifest.jsonl").read_text(encoding="utf-8").splitlines()}
    assert len(used) == len(governed_faces()) - 2 and used.isdisjoint({"tinos-regular", "open-sans"})
    assert "fonts_left_out_for_marks" not in render_lines(PLAIN, tmp_path / "plain", seed=1, preset="none")
