"""Measure adjacent ink boxes on right-to-left lines."""

import statistics
import numpy as np

BODY = "אבדהחטכםמנסעפרשת"


def analyze(boxes, pen):
    # Right to left. Boxes are (character, position, starts_word, x0, y0, x1, y1).
    middle = [(x0 + x1, y1, y1 - y0) for c, _, _, x0, y0, x1, y1 in boxes if c in BODY]
    if len(middle) < 5:
        return
    x, y, h = np.array(middle, float).T
    body = np.median(h)
    ok = (h > 0.55 * body) & (h < 1.6 * body)
    if ok.sum() < 5 or body <= 0 or np.ptp(x[ok]) == 0:
        return
    x, y = x[ok] / 2, y[ok]
    slope, offset = np.polyfit(x, y, 1)
    residual = y - (slope * x + offset)
    values = {
        "baseline": float(np.median(abs(residual - np.median(residual))) / body),
        "pen": float(pen / body),
    }
    gaps = [[], []]
    for a, b in zip(boxes, boxes[1:]):
        if b[1] == a[1] + 1:
            gaps[int(b[2])].append((a[3] - b[5]) / body)
    for name, vals in zip(("letter", "word"), gaps):
        if vals:
            values[name] = float(np.median(vals))
    return values


def summary(lines):
    return {
        key: float(statistics.median(x[key] for x in lines if key in x))
        for key in ("letter", "word", "baseline", "pen")
    }
