"""Whole-writer sampling and local displacements for synthetic midlines."""

import math
import numpy as np

FAMILIES = (
    "החת",
    "רדך",
    "בכ",
    "נן",
    "וזי",
    "פף",
    "סם",
    "טמ",
    "עצץ",
    "ש",
    "ל",
    "א",
    "ג",
    "ק",
)
PUSH = ("width", "slant", "tall", "corners", "own", "letter", "word", "baseline", "pen")


def style(person, page, means, sd, rng, push, sign):
    # Each bundle stays intact. The two sources have no common identities.
    target = {}
    for k, x in person.items():
        z = x - means[k]
        target[k] = x + 0.15 * z + rng.uniform(-0.15, 0.15) * sd[k]
    for k, x in page.items():
        target[k] = x + rng.uniform(-0.045, 0.045) * sd[k]
    if push in person:
        target[push] += sign * 0.82 * sd[push]
    else:
        target[push] += sign * 0.21 * sd[push]
    return target


def transform(path, scale, shear, tall, angular):
    """Preserve the ductus of a family, adjusting long strokes around the baseline."""
    p, e = path
    q = p.copy()
    q[:, 0] -= q[:, 0].mean()
    q[:, 1] *= tall
    q[:, 0] = q[:, 0] * scale + shear * (q[:, 1] + 22)
    if angular:
        # Piecewise changes of direction at writer-specific heights.
        ax, ay = angular
        q[:, 0] += ax * (np.abs(q[:, 1] + 26) - 12)
        q[:, 1] += ay * (np.abs(q[:, 0]) - 9)
    return q, e


def repeat(path, model, rng, strength):
    """A real repeat's proportions plus small local, piecewise linear motion."""
    p, e = path
    extent = np.maximum(np.ptp(p, axis=0), [13.0, 18.0])
    mid = (p.max(0) + p.min(0)) / 2
    xy = (p - mid) / extent
    u, v = xy.T
    dw, dh, lean = model
    # Avoid folding the pen path when exaggerating a narrow glyph.
    dw = np.clip(0.64 * dw + rng.gauss(0, 0.085), -0.25, 0.25)
    dh = np.clip(0.64 * dh + rng.gauss(0, 0.072), -0.20, 0.20)
    lean = np.clip(0.60 * lean + rng.gauss(0, 0.066), -0.23, 0.23)
    knots = np.linspace(-0.55, 0.55, 4)

    def perturb(t):
        return np.interp(t, knots, [rng.gauss(0, 0.93) for _ in knots])

    dx = u * extent[0] * dw + v * extent[1] * lean + perturb(v) + 0.6 * perturb(u)
    dy = v * extent[1] * dh + perturb(u) + 0.45 * perturb(v)
    q = p + strength * np.c_[dx, dy]
    return q, e


def dynamics(variants):
    stats = []
    for p, e in variants:
        w, h = np.maximum(np.ptp(p, axis=0), [12, 12])
        y = p[:, 1] - p[:, 1].mean()
        tilt = float(y @ p[:, 0] / max(y @ y, 1.0))
        stats.append([math.log(w), math.log(h), tilt])
    x = np.array(stats)
    return (x - np.median(x, axis=0)).tolist()
