"""Invented strokes and right-to-left lines only."""

import random
import pytest

np = pytest.importorskip("numpy")
from experiments.handwriting_variation import corners, spacing, style
from experiments.handwriting_variation.repeat import judge


def test_turns_ignore_stroke_density_and_translation():
    elbow = np.array([[0, 0], [20, 0], [20, 20]], float)
    dense = np.vstack(
        [np.c_[np.arange(21), np.zeros(21)], np.c_[np.full(20, 20), np.arange(1, 21)]]
    )
    np.testing.assert_allclose(corners.turns(elbow), corners.turns(dense + 40))
    assert corners.turns(elbow).max() == 90
    assert not corners.turns(elbow[:2]).any()
    with pytest.raises(ValueError):
        corners.turns(elbow, radius=0)


def test_branch_is_not_a_corner_and_loop_keeps_its_seam():
    cross = np.array([[0, 0], [20, 0], [-20, 0], [0, 20], [0, -20]], float)
    assert corners.counts([(cross, [(0, i) for i in range(1, 5)])])[0] == 0
    square = np.array([[0, 0], [20, 0], [20, 20], [0, 20]], float)
    strokes = list(corners.strokes(square, [(0, 1), (1, 2), (2, 3), (3, 0)]))
    assert len(strokes) == 1
    assert np.sum(corners.turns(strokes[0]) == 90) == 4


def test_context_permits_a_close_call_but_rejects_a_substitution():
    assert judge("ב", 1.9, {"כ": 1.6}).keep
    assert not judge("ב", 1.9, {"כ": 1.6}, in_word=False).keep
    assert not judge("ב", 1.9, {"כ": 0.28}).keep
    assert not judge("ב", 1.9, {"כ": float("nan")}).keep
    assert judge("ש", 0.8, {}).keep


def test_spacing_is_scale_invariant_and_skips_missing_adjacencies():
    def boxes(scale):
        seq = zip("אבאאבא", [0, 1, 2, 3, 4, 6], [110, 98, 86, 54, 42, 10])
        return [
            (c, i, i == 3, x * scale, 0, (x + 10) * scale, 20 * scale)
            for c, i, x in seq
        ]

    for k in [1, 3]:
        result = spacing.analyze(boxes(k), 2 * k)
        assert result == pytest.approx(
            dict(letter=0.1, word=1.1, pen=0.1, baseline=0), abs=1e-8
        )


def test_piecewise_motion_is_seeded_and_preserves_topology():
    source = np.array([[0.0, 0.0], [10.0, 10.0], [15.0, -10.0]])
    edges = [(0, 1), (1, 2)]

    def draw(seed):
        return style.repeat(
            (source, edges), (0.1, -0.05, 0.03), random.Random(seed), 1.0
        )

    a, e = draw(4)
    assert e == edges
    np.testing.assert_array_equal(a, draw(4)[0])
    assert not np.allclose(a, draw(5)[0])
    np.testing.assert_array_equal(source, [[0, 0], [10, 10], [15, -10]])
