"""Three-way supervision for partial old-print pages."""

from __future__ import annotations

from collections import defaultdict

import cv2
import numpy as np

from build import line_scale

IGNORE, BACKGROUND, LINE = 0, 1, 2


def candidate_blocks(lines, height):
    """Yield complete-role candidates, then runs of adjacent known rows."""
    if len(lines) < 3:
        return
    lines = sorted(lines, key=lambda l: (l["bbox"][1], -l["bbox"][2]))
    yield lines
    run = [lines[0]]
    for line in lines[1:]:
        left, top, right, bottom = line["bbox"]
        x0, y0, x1, y1 = run[-1]["bbox"]
        overlap = min(x1, right) - max(x0, left)
        if y0 < top <= y1 + 0.5 * height and overlap > 0.4 * min(right - left, x1 - x0):
            run.append(line)
            continue
        if 3 <= len(run) < len(lines):
            yield run
        run = [line]
    if 3 <= len(run) < len(lines):
        yield run


def complete_columns(page, ink, known, height):
    """Find annotation-complete portions inside a single commentary column."""
    regions = defaultdict(list)
    for line in page["lines"]:
        regions[line["region"]].append(line)
    rows, columns = ink.shape
    pad = max(2, round(height * 0.14))
    for role, lines in sorted(regions.items()):
        used = set()
        for members in candidate_blocks(lines, height):
            if used.intersection(line["id"] for line in members):
                continue
            boxes = [line["bbox"] for line in members]
            x0 = max(0, min(box[0] for box in boxes) - pad)
            y0 = max(0, min(box[1] for box in boxes) - pad)
            x1 = min(columns, max(box[2] for box in boxes) + pad)
            y1 = min(rows, max(box[3] for box in boxes) + pad)
            patch = ink[y0:y1, x0:x1]
            member = np.zeros_like(patch)
            for left, top, right, bottom in boxes:
                member[top - y0:bottom - y0, left - x0:right - x0] = 1
            if np.any(known[y0:y1, x0:x1] & (1 - member)):
                continue
            edges = (patch[0], patch[-1], patch[:, 0], patch[:, -1])
            if any(edge.mean() > 0.003 for edge in edges):
                continue
            unassigned = patch & (1 - member)
            _, _, components, _ = cv2.connectedComponentsWithStats(unassigned, connectivity=8)
            if len(components) > 1 and np.max(components[1:, cv2.CC_STAT_AREA]) >= max(3, round(height * 0.10)):
                continue
            if unassigned.sum() > max(3, round(0.0015 * patch.size)):
                continue
            used.update(line["id"] for line in members)
            yield role, (x0, y0, x1, y1), members


def margin_mask(ink, known, height):
    """Find empty edge bands without mistaking spaces in an unknown region for paper."""
    mask = np.zeros_like(ink)
    solid = cv2.morphologyEx(ink, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    content = solid | known
    for axis in (0, 1):
        oriented = content if axis == 0 else content.T
        required = np.flatnonzero(oriented.sum(axis=1) > max(2, round(oriented.shape[1] * 0.002)))
        if len(required):
            target = mask if axis == 0 else mask.T
            pad = round(height * 0.8)
            target[:max(0, required[0] - pad)] = 1
            target[required[-1] + 1 + pad:] = 1
    return mask


def classify(page, gray):
    height = line_scale(page["lines"])
    width = max(15, round(height * 2) // 2 * 2 + 1)
    ink = 1 - cv2.adaptiveThreshold(
        gray, 1, cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, width, 15)
    known = np.zeros_like(gray)
    h, w = known.shape
    for line in page["lines"]:
        x0, y0, x1, y1 = line["bbox"]
        if not 0 <= x0 < x1 <= w or not 0 <= y0 < y1 <= h:
            raise ValueError("annotation outside its pinned page")
        known[y0:y1, x0:x1] = 1
    columns = list(complete_columns(page, ink, known, height))
    safe = margin_mask(ink, known, height)
    for _, (x0, y0, x1, y1), _ in columns:
        safe[y0:y1, x0:x1] = 1
    ink_buffer = max(1, round(height * 0.14))
    near_ink = cv2.dilate(ink, np.ones((2 * ink_buffer + 1, 2 * ink_buffer + 1), np.uint8))
    areas = np.zeros_like(known)
    areas[(safe != 0) & (near_ink == 0)] = BACKGROUND
    areas[known != 0] = LINE
    ink_pixels = int(np.count_nonzero(ink))
    unknown = int(np.count_nonzero(ink & (1 - known)))
    return areas, columns, unknown / ink_pixels if ink_pixels else None


def crop_record(page, role, box, lines):
    x0, y0, x1, y1 = box
    cropped = []
    for index, line in enumerate(sorted(lines, key=lambda l: l["reading_order"])):
        left, top, right, bottom = line["bbox"]
        cropped.append({**line, "bbox": [left - x0, top - y0, right - x0, bottom - y0],
                        "polygon": [[x - x0, y - y0] for x, y in line["polygon"]],
                        "reading_order": index, "reading_order_in_region": index})
    return {**page, "id": f'{page["id"]}-{role}-{y0}', "parent": page["id"], "parent_box": box,
            "lines": cropped, "width": x1 - x0, "height": y1 - y0, "kind": "complete_region"}
