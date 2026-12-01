"""planted_mode "count" keeps a capture whose planted checks survive and tags its rows; the default still drops it. And the
code reader never stops a run on a picture OpenCV can't read."""
import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

import cv2
import numpy as np

from experiments.pdf_line_pairs import real, register
from tests.test_pdf_line_pairs_real import PAGE_A, run, scan, sheet, sources  # noqa: F401

SURVIVED = {"one_line_shift": 3, "half_turn": 0, "mirrored": 0, "wrong_page": 1}


def _with_survivors(monkeypatch):
    monkeypatch.setattr(real, "planted_survivors", lambda *a, **k: dict(SURVIVED))
    monkeypatch.setattr(real, "wrong_page_survivors", lambda *a, **k: 1)


def test_the_default_drops_a_capture_whose_planted_checks_survive(sources, tmp_path, monkeypatch):  # noqa: F811
    root, loaded = sources
    _with_survivors(monkeypatch)
    manifest, rows = run(root, tmp_path, [("scan", scan(sheet(loaded.get(PAGE_A)[2], PAGE_A)), PAGE_A)])
    assert rows == [] and manifest["captures"][0]["dropped"] == "planted_check_survived"
    assert "planted_mode" not in manifest


def test_count_mode_keeps_the_capture_and_tags_its_rows(sources, tmp_path, monkeypatch):  # noqa: F811
    root, loaded = sources
    _with_survivors(monkeypatch)
    import pyarrow.parquet as pq
    from tests.test_pdf_line_pairs_real import ACCEPTED, FONTS, intake_dir
    manifest = real.build_real(root / "clearance.json", root, [root / "print-record.json"],
                               intake_dir(root, tmp_path / "intake", [("scan", scan(sheet(loaded.get(PAGE_A)[2], PAGE_A)), PAGE_A)]),
                               ACCEPTED, FONTS, tmp_path / "out", planted_mode="count")
    rows = pq.read_table(tmp_path / "out/public/train-00000.parquet").to_pylist()
    assert rows and manifest["planted_mode"] == "count" and manifest["captures_kept_with_planted_survivors"] == 1
    assert manifest["captures"][0]["planted_survivors"]["one_line_shift"] == 3 and "dropped" not in manifest["captures"][0]
    for row in rows:
        assert {"planted_survivor:one_line_shift", "planted_survivor:wrong_page"} <= set(row["tags"])
        assert not [t for t in row["tags"] if t.endswith("half_turn") or t.endswith("mirrored")]


def test_count_mode_tags_nothing_when_nothing_survives(sources, tmp_path):  # noqa: F811
    root, loaded = sources
    import pyarrow.parquet as pq
    from tests.test_pdf_line_pairs_real import ACCEPTED, FONTS, intake_dir
    manifest = real.build_real(root / "clearance.json", root, [root / "print-record.json"],
                               intake_dir(root, tmp_path / "intake", [("scan", scan(sheet(loaded.get(PAGE_A)[2], PAGE_A)), PAGE_A)]),
                               ACCEPTED, FONTS, tmp_path / "out", planted_mode="count")
    rows = pq.read_table(tmp_path / "out/public/train-00000.parquet").to_pylist()
    assert rows and manifest["captures_kept_with_planted_survivors"] == 0
    assert not any(t.startswith("planted_survivor") for r in rows for t in r["tags"])


def test_an_opencv_error_in_the_code_reader_gives_no_code_not_a_stop(monkeypatch):
    class Broken:
        def detectAndDecode(self, image):
            raise cv2.error("made-up convexHull assertion")

        detectAndDecodeMulti = detectAndDecode

    monkeypatch.setattr(cv2, "QRCodeDetector", Broken)
    assert register.code_payloads(np.full((400, 300, 3), 255, np.uint8)) == set()
