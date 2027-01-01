"""Turns at fixed arc length on open strokes and closed loops."""

import numpy as np


def strokes(points, edges):
    adj = [[] for _ in points]
    for a, b in edges:
        adj[a].append(b)
        adj[b].append(a)
    seen = set()
    for i in sorted(range(len(points)), key=lambda n: len(adj[n]) == 2):
        for j in adj[i]:
            if (i, j) in seen:
                continue
            ids = [i]
            a, b = i, j
            while (a, b) not in seen:
                seen.update(((a, b), (b, a)))
                ids.append(b)
                if len(adj[b]) != 2 or b == i:
                    break
                u, v = adj[b]
                a, b = b, (v if u == a else u)
            if len(ids) >= 3:
                yield points[ids]


def turns(path, radius=5.0):
    p = np.asarray(path, float)
    if p.ndim != 2 or p.shape[1] != 2 or len(p) < 2 or not np.isfinite(p).all():
        raise ValueError("expected a finite planar stroke")
    if not np.isfinite(radius) or radius <= 0:
        raise ValueError("radius must be positive")
    d = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    if d[-1] < 2 * radius:
        return np.empty(0)
    closed = np.array_equal(p[0], p[-1])
    t = (
        np.arange(0, d[-1], 1.0)
        if closed
        else np.arange(radius, d[-1] - radius + 0.001, 1.0)
    )

    def sample(s):
        if closed:
            s = s % d[-1]
        return np.column_stack([np.interp(s, d, v) for v in p.T])

    m = sample(t)
    u, v = m - sample(t - radius), sample(t + radius) - m
    return np.degrees(
        np.arctan2(abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]), (u * v).sum(1))
    )


def counts(paths):
    n = hits = 0
    for p, e in paths:
        for stroke in strokes(p, e):
            a = turns(stroke)
            n += len(a)
            hits += int(np.sum(a >= 45))
    return hits, n


def score(paths):
    hits, n = counts(paths)
    if n == 0:
        raise ValueError("no measurable strokes")
    return hits / n
