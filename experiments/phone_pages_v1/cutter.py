"""Line crops straightened along the page's own bend (phone_pages_v1).
strip(gray_stored, top, bot, size, pad_v, pad_u): top/bot = polylines (frame pixels, STORED pixels, left to right in the line's flat frame) of the line box's top and bottom edge;
the crop is sampled on a grid between them: u runs along the line (extended by pad_u of the line length at both ends), s from -pad_v to 1+pad_v of the line height. Always pass the image
decoded WITHOUT its EXIF orientation (cv2.IMREAD_IGNORE_ORIENTATION): the outlines are in stored pixels."""
import numpy as np, cv2
def _along(pts, u):
    p = np.asarray(pts, np.float64); d = np.r_[0, np.cumsum(np.hypot(*np.diff(p, axis=0).T))]; t = d / max(d[-1], 1e-9)
    x = np.interp(u, t, p[:, 0]); y = np.interp(u, t, p[:, 1])
    lo, hi = u < 0, u > 1                                           # linear extension at both ends along the end tangents
    if lo.any(): v = p[1] - p[0]; v /= max(np.hypot(*v), 1e-9); L = d[-1]; x[lo] = p[0, 0] + v[0] * u[lo] * L; y[lo] = p[0, 1] + v[1] * u[lo] * L
    if hi.any(): v = p[-1] - p[-2]; v /= max(np.hypot(*v), 1e-9); L = d[-1]; x[hi] = p[-1, 0] + v[0] * (u[hi] - 1) * L; y[hi] = p[-1, 1] + v[1] * (u[hi] - 1) * L
    return x, y
def strip(gray, top, bot, size, pad_v=0.35, pad_u=None, ss=2):
    """ss: sample on a grid ss times finer than the output, then shrink with INTER_AREA (remap alone has no antialiasing)"""
    if ss > 1: return cv2.resize(strip(gray, top, bot, (size[0] * ss, size[1] * ss), pad_v, pad_u, 1), tuple(size), interpolation=cv2.INTER_AREA)
    cw, ch = size; hh = ch / (1 + 2 * pad_v)
    L = float(np.hypot(*(np.asarray(top[-1]) - np.asarray(top[0])))); pad_u = pad_u if pad_u is not None else (pad_v * hh) / max(L, 1e-9)
    u = np.linspace(-pad_u, 1 + pad_u, cw); s = np.linspace(-pad_v, 1 + pad_v, ch)
    tx, ty = _along(top, u); bx, by = _along(bot, u)
    X = tx[None, :] + s[:, None] * (bx - tx)[None, :]; Y = ty[None, :] + s[:, None] * (by - ty)[None, :]
    return cv2.remap(gray, X.astype(np.float32), Y.astype(np.float32), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
