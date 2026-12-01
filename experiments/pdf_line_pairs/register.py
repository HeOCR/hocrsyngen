"""Register a scan or photo of a printed page to the render of its source page, and judge each line by the pictures.

Nothing here reads text. A line is kept when the rectified capture agrees with the render at that place (after a
small local shift, which takes up paper curl and lens bend), agrees along the whole line (so that a finger or object
over part of it fails), and is sharp enough.
"""
from __future__ import annotations

import re

import cv2
import numpy as np

CODE = re.compile(r"PCT1-[2-9A-HJ-NP-Z]{6}")      # the printed page id is the whole code text
PH1_CODE = re.compile(r"PH1-[A-Z0-9]{4}")          # the other campaign's page ids
CAMPAIGN_CODES = {"PCT1": CODE, "PH1": PH1_CODE}


def campaign(page_id: str) -> str | None:
    """Which campaign's page id this is, by its whole form."""
    return next((name for name, form in CAMPAIGN_CODES.items() if form.fullmatch(page_id)), None)
# a short upper-case mark, a dash and an id: the form capture campaigns print. A document's own web-address code isn't one
SET_CODE = re.compile(r"[A-Z][A-Z0-9]{1,5}-[A-Z0-9]{4,8}")
# Set on made-up pages; to be fixed, with the first pilot, before any real batch is processed.
THRESHOLDS = {
    "min_inliers": 25,          # feature matches that fit one homography
    "line_agreement": 0.55,     # normalised correlation of the line's ink with the render's
    "tile_agreement": 0.30,     # and of every inked stretch of it, each about two line heights long
    "max_shift": 0.30,          # local shift searched, as a share of the line height (under half a line pitch)
    "blank_tile_ink": 0.10,     # mean ink allowed where the render's stretch is blank
    "min_sharpness": 0.16,      # strong edges per unit of ink contrast
    "min_contrast": 25.0,       # grey levels between paper and ink
}


STRIP = .22         # the share of each side searched on its own for a code band


def code_payloads(image_bgr) -> set[str]:
    """Every code text readable in the picture. A sheet may carry the same code twice, and OpenCV then often reads
    neither from the whole picture, so each side's strip is also searched on its own (a turned photo has its bands
    at the sides)."""
    height, width = image_bgr.shape[:2]
    dy, dx = max(1, int(height * STRIP)), max(1, int(width * STRIP))
    views = (image_bgr, image_bgr[:dy], image_bgr[-dy:], image_bgr[:, :dx], image_bgr[:, -dx:])
    detector = cv2.QRCodeDetector()
    found = set()
    for view in views:
        for scale in (1.0, .5, 2.0):
            scaled = view if scale == 1.0 else cv2.resize(view, None, fx=scale, fy=scale)
            if max(scaled.shape[:2]) > 6000 or min(scaled.shape[:2]) < 21:
                continue
            try:                          # OpenCV's reader can fail on an odd picture: no code from this view, never a stop
                texts = {detector.detectAndDecode(scaled)[0]}
                ok, many, _, _ = detector.detectAndDecodeMulti(scaled)
            except cv2.error:
                continue
            if ok:
                texts.update(many)
            texts.discard("")
            if texts:
                found |= texts
                break
    return found


def check_codes(payloads: set[str], page_id: str) -> str | None:
    """Why a capture that intake tied to `page_id` must not be used, if its readable codes say so. The page id's form
    says which campaign it is; any other campaign's code is another set's."""
    mine = campaign(page_id)
    if mine is None:
        raise ValueError("a page id of no known campaign")
    form = CAMPAIGN_CODES[mine]
    if mine == "PCT1":                   # as before: a PCT1- text that isn't a page code says nothing
        foreign = any(SET_CODE.fullmatch(t) and not t.startswith("PCT1-") for t in payloads)
    else:                                # anything shaped like a set code that isn't exactly a page code is refused
        foreign = any(SET_CODE.fullmatch(t) and not form.fullmatch(t) for t in payloads)
    if foreign:
        return "another_set_code"
    ours = {t for t in payloads if form.fullmatch(t)}
    if ours - {page_id}:
        return "code_disagrees_with_intake"
    return None


def features(gray, edge=2000):
    scale = min(1.0, edge / max(gray.shape))
    small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    points, descriptors = cv2.SIFT_create(nfeatures=6000, contrastThreshold=.02).detectAndCompute(small, None)
    return np.float32([p.pt for p in points]) / scale, descriptors


def homography(capture, page):
    """(3x3 capture -> page render, inliers), or (None, 0). `capture` and `page` are features() results."""
    (points_a, a), (points_b, b) = capture, page
    if a is None or b is None or len(a) < 8 or len(b) < 8:
        return None, 0
    pairs = cv2.BFMatcher(cv2.NORM_L2).knnMatch(a, b, k=2)
    good = [m for m, n in (p for p in pairs if len(p) == 2) if m.distance < .78 * n.distance]
    if len(good) < 8:
        return None, 0
    source = np.float32([points_a[m.queryIdx] for m in good])
    target = np.float32([points_b[m.trainIdx] for m in good])
    matrix, mask = cv2.findHomography(source, target, cv2.RANSAC, 4.0, maxIters=5000, confidence=.999)
    inliers = int(mask.sum()) if mask is not None else 0
    usable = matrix is not None and _reversible(matrix) and np.linalg.det(matrix[:2, :2]) > 0
    return (matrix, inliers) if usable else (None, 0)


def _reversible(matrix) -> bool:
    """Whether the fit has a finite inverse. A degenerate fit, which another page's features can produce, has none, and
    nothing can be cut with it."""
    if not np.isfinite(matrix).all():
        return False
    try:
        return bool(np.isfinite(np.linalg.inv(matrix)).all())
    except np.linalg.LinAlgError:
        return False


def rectify(capture_bgr, matrix, page_shape, out_scale):
    """The capture warped onto the source page at `out_scale` times the render, and cut to the page. Everything
    outside the source page, including the code band printed outside its content, is discarded here."""
    height, width = page_shape[:2]
    size = (round(width * out_scale), round(height * out_scale))
    return cv2.warpPerspective(capture_bgr, np.diag([out_scale, out_scale, 1.0]) @ matrix, size,
                               flags=cv2.INTER_LINEAR, borderValue=(255, 255, 255))


def output_scale(matrix, page_shape) -> float:
    """Keep about the capture's own resolution: neither invent pixels nor throw many away (0.5 to 1 of the render)."""
    height, width = page_shape[:2]
    corners = np.float32([[0, 0], [width, 0], [width, height], [0, height]]).reshape(-1, 1, 2)
    mapped = cv2.perspectiveTransform(corners, np.linalg.inv(matrix)).reshape(-1, 2)
    across = (np.linalg.norm(mapped[1] - mapped[0]) + np.linalg.norm(mapped[2] - mapped[3])) / 2
    return float(min(1.0, max(.5, across / width)))


def ink_map(gray, line_height):
    """0 for paper, 1 for full ink, from the local paper level, so that shade and tone don't count."""
    gray = gray.astype(np.float32)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    reach = max(3, int(line_height / 3))
    paper = cv2.GaussianBlur(cv2.dilate(gray, kernel, iterations=reach), (0, 0), max(2.0, line_height / 2))
    depth = np.clip(paper - gray, 0, None)
    contrast = float(np.percentile(depth, 98))
    return np.clip(depth / max(contrast, 1.0), 0, 1), contrast


def sharpness(ink) -> float:
    gx, gy = cv2.Sobel(ink, cv2.CV_32F, 1, 0) / 8, cv2.Sobel(ink, cv2.CV_32F, 0, 1) / 8
    return float(np.percentile(np.hypot(gx, gy), 97))


def _ncc(a, b) -> float:
    a, b = a - a.mean(), b - b.mean()
    norm = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / norm) if norm > 1e-6 else 0.0


def judge_line(rectified_gray, page_gray, box, scale):
    """(accepted crop box in rectified pixels or None, reason or None, measures). `box` is in render pixels."""
    t = THRESHOLDS
    box = [v * scale for v in box]
    height = box[3] - box[1]
    page = page_gray if scale == 1.0 else cv2.resize(page_gray, (rectified_gray.shape[1], rectified_gray.shape[0]),
                                                     interpolation=cv2.INTER_AREA)
    pad, reach = max(3, int(round(.075 * height))), max(2, int(round(t["max_shift"] * height)))
    x0, y0 = int(box[0]) - 6, int(box[1]) - pad
    x1, y1 = int(np.ceil(box[2])) + 6, int(np.ceil(box[3])) + pad
    rows, cols = rectified_gray.shape
    if x0 - reach < 0 or y0 - reach < 0 or x1 + reach > cols or y1 + reach > rows or height < 10:
        return None, "outside_capture_or_too_small", {}
    want, _ = ink_map(page[y0:y1, x0:x1], height)
    window, contrast = ink_map(rectified_gray[y0 - reach:y1 + reach, x0 - reach:x1 + reach], height)
    soft = lambda m: cv2.GaussianBlur(m, (0, 0), max(.8, height / 40))  # noqa: E731
    result = cv2.matchTemplate(soft(window).astype(np.float32), soft(want).astype(np.float32), cv2.TM_CCOEFF_NORMED)
    _, agreement, _, (dx, dy) = cv2.minMaxLoc(result)
    got = window[dy:dy + want.shape[0], dx:dx + want.shape[1]]
    measures = {"agreement": round(float(agreement), 3), "shift": [dx - reach, dy - reach],
                "contrast": round(contrast, 1), "sharpness": round(sharpness(got), 3)}
    if contrast < t["min_contrast"]:
        return None, "low_contrast", measures
    if dx in (0, 2 * reach) or dy in (0, 2 * reach):
        return None, "shift_at_limit", measures
    if agreement < t["line_agreement"]:
        return None, "disagrees_with_render", measures
    stretch = max(8, int(2 * height))
    starts = list(range(0, max(1, want.shape[1] - stretch // 2), stretch))
    worst = 1.0
    for n, start in enumerate(starts):
        stop = want.shape[1] if n == len(starts) - 1 else start + stretch
        a, b = soft(want)[:, start:stop], soft(got)[:, start:stop]
        if want[:, start:stop].mean() < .03:
            if got[:, start:stop].mean() > t["blank_tile_ink"]:
                return None, "ink_where_page_is_blank", measures
            continue
        # a stretch may sit a pixel or two off the line's own shift
        slack = 2
        padded = np.pad(b, slack, mode="edge").astype(np.float32)
        worst = min(worst, float(cv2.matchTemplate(padded, a.astype(np.float32), cv2.TM_CCOEFF_NORMED).max()))
    measures["worst_stretch"] = round(worst, 3)
    if worst < t["tile_agreement"]:
        return None, "part_of_line_disagrees", measures
    if measures["sharpness"] < t["min_sharpness"]:
        return None, "blurred", measures
    shift_x, shift_y = dx - reach, dy - reach
    return [x0 + shift_x, y0 + shift_y, x1 + shift_x, y1 + shift_y], None, measures


def planted(matrix, page_shape, boxes) -> dict:
    """The wrong alignments that must be rejected, as (matrix, line boxes) pairs."""
    height, width = page_shape[:2]
    half_turn = np.array([[-1.0, 0, width], [0, -1.0, height], [0, 0, 1]])
    mirror = np.array([[-1.0, 0, width], [0, 1.0, 0], [0, 0, 1]])
    ordered = sorted(boxes, key=lambda b: b[1])
    pitch = np.median([b[1] - a[1] for a, b in zip(ordered, ordered[1:]) if b[1] - a[1] > .8 * (a[3] - a[1])]
                      or [1.4 * (ordered[0][3] - ordered[0][1])])
    return {"one_line_shift": (matrix, [[b[0], b[1] + pitch, b[2], b[3] + pitch] for b in boxes]),
            "half_turn": (half_turn @ matrix, boxes), "mirrored": (mirror @ matrix, boxes)}
