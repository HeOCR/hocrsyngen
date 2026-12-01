"""A fitted alignment that can't be reversed is no alignment (made-up matrices and points only)."""
import pytest

for name in ("cv2", "numpy", "reportlab", "pypdfium2", "bidi", "pyarrow", "fontTools"):
    pytest.importorskip(name)

import cv2
import numpy as np

from experiments.pdf_line_pairs import real, register

# its upper-left part keeps orientation, but the whole matrix has no inverse
SINGULAR = np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 0.0]])


def features(seed=0):
    rng = np.random.default_rng(seed)
    points = rng.uniform(10, 900, (60, 2)).astype(np.float32)
    return points, rng.uniform(0, 1, (60, 128)).astype(np.float32)


def fit(monkeypatch, matrix):
    monkeypatch.setattr(cv2, "findHomography",
                        lambda source, *a, **k: (matrix, np.ones((len(source), 1), np.uint8)))


@pytest.mark.parametrize("matrix", [SINGULAR, np.full((3, 3), np.nan),
                                    np.array([[1.0, 0, 0], [0, 1.0, 0], [0, 0, np.inf]])])
def test_a_fit_without_a_usable_inverse_is_no_alignment(monkeypatch, matrix):
    same = features()
    fit(monkeypatch, matrix)
    assert register.homography(same, same) == (None, 0)


def test_the_unreversible_matrix_would_otherwise_stop_a_run():
    assert np.linalg.det(SINGULAR[:2, :2]) > 0                     # the earlier check let it through
    with pytest.raises(np.linalg.LinAlgError):
        register.output_scale(SINGULAR, (1000, 700))


def test_an_ordinary_fit_is_returned_unchanged(monkeypatch):
    same = features()
    shift = np.array([[1.0, 0.0, 5.0], [0.0, 1.0, -3.0], [0.0, 0.0, 1.0]])
    fit(monkeypatch, shift)
    matrix, inliers = register.homography(same, same)
    assert matrix is shift and inliers >= 8


def test_a_wrong_page_trial_without_an_alignment_leaves_the_other_trial_judged(monkeypatch):
    """The wrong-page check keeps its scaled trial of the true alignment when the other page's own fit is unusable."""
    gray = np.full((400, 300), 255, np.uint8)
    image = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

    class Line:
        def __init__(self, text):
            self.text = text

    class Sources:
        pages = {"a": {"source_id": "one"}, "b": {"source_id": "one"}}
        found = {"a": [(Line("made-up one"), [20, 20, 200, 44])], "b": [(Line("made-up two"), [20, 80, 200, 104])]}

        def get(self, page_id):
            return self.pages[page_id], None, gray, self.found[page_id], features()

    fit(monkeypatch, SINGULAR)
    judged = []
    original = register.judge_line
    monkeypatch.setattr(register, "judge_line", lambda *a: judged.append(1) or original(*a))
    assert real.wrong_page_survivors(image, features(), np.eye(3), "a", Sources()) == 0
    assert len(judged) == 1
