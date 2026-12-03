"""Cut old-print lines along local ink valleys in the detector's line frame."""

from __future__ import annotations

from dataclasses import dataclass
import math

import cv2
import numpy as np
from PIL import Image

from heocr.ocr import pieces


@dataclass
class Cut:
    polygon: list[tuple[float, float]]
    image: Image.Image | None = None


def valleys(ink, low, high, goal, height):
    """Find a smooth seam with ink, nearby ink and displacement as costs."""
    rows, width = ink.shape
    low, high = np.broadcast_to(low, (width,)), np.broadcast_to(high, (width,))
    columns = np.r_[np.arange(0, width - 1, 3), width - 1]
    ordinate = np.arange(rows, dtype=np.float32)[:, None]
    blur = cv2.boxFilter(ink.astype(np.float32), -1, (7, 3))
    cost = (5 * ink[:, columns] + 12 * blur[:, columns]
            + 1.4 * np.abs(ordinate - goal[columns]) / height)
    legal = (ordinate >= low[columns]) & (ordinate <= high[columns])
    cost[~legal] = np.inf
    offsets = np.arange(-2, 3)
    sources = np.arange(rows)[None, :] + offsets[:, None]
    outside = (sources < 0) | (sources >= rows)
    sources = np.clip(sources, 0, rows - 1)
    previous = cost[:, 0]
    trace = np.empty((len(columns), rows), dtype=np.int16)
    for index in range(1, len(columns)):
        alternatives = previous[sources] + 0.12 * np.abs(offsets[:, None])
        alternatives[outside] = np.inf
        best = alternatives.argmin(axis=0)
        trace[index] = sources[best, np.arange(rows)]
        previous = cost[:, index] + alternatives[best, np.arange(rows)]
    if not np.isfinite(previous).any():
        return np.clip(goal, low, high).round().astype(np.int32)
    path = np.empty(len(columns), dtype=np.int32)
    path[-1] = previous.argmin()
    for index in range(len(columns) - 1, 0, -1):
        path[index - 1] = trace[index, path[index]]
    return np.clip(np.interp(np.arange(width), columns, path).round(), low, high).astype(np.int32)


class InkPadding:
    def __init__(self, image, detections):
        self.image = image.convert("L")
        self.gray = np.asarray(self.image)
        self.detections = detections
        self.boxes = [p.bbox() for p in detections]

    def cut(self, index, render=False):
        piece = self.detections[index]
        line_height = max(4.0, piece.height)
        near = pieces._near(self.detections, index)
        width, base_height, back = pieces.frame(piece, near)
        reach = max(2, round(0.48 * line_height))
        height = base_height + 2 * reach
        middle = height / 2
        cosine, sine = math.cos(piece.angle), math.sin(piece.angle)
        along = np.arange(width, dtype=np.float32) - width / 2
        bend = np.array([piece.offset(x) for x in along], dtype=np.float32) if piece.bend else 0
        centre_x = piece.centre[0] + cosine * along - sine * bend
        centre_y = piece.centre[1] + sine * along + cosine * bend
        dy = np.arange(height, dtype=np.float32)[:, None] - middle
        map_x = np.ascontiguousarray(centre_x - sine * dy, dtype=np.float32)
        map_y = np.ascontiguousarray(centre_y + cosine * dy, dtype=np.float32)
        local = cv2.remap(self.gray, map_x, map_y,
                          cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=255)
        contrast = cv2.boxFilter(local, cv2.CV_32F, (max(9, round(line_height) | 1),) * 2)
        ink = ((local.astype(np.float32) + 12 < contrast) & (local < 210)).astype(np.uint8)

        upper = np.zeros(width, dtype=np.float32)
        lower = np.full(width, height - 1, dtype=np.float32)
        neighbour = np.zeros(ink.shape, dtype=bool)
        x0, y0, x1, y1 = self.boxes[index]
        for j, (px0, py0, px1, py1) in enumerate(self.boxes):
            if index == j or px1 <= x0 - reach or x1 + reach <= px0 or py1 <= y0 - 2 * reach or y1 + 2 * reach <= py0:
                continue
            other = self.detections[j]
            oc, os = math.cos(other.angle), math.sin(other.angle)
            parallel = cosine * oc + sine * os
            if parallel < 0.7:
                continue
            ox, oy = centre_x - other.centre[0], centre_y - other.centre[1]
            axis = oc * ox + os * oy
            shared = np.abs(axis) < other.width / 2
            peer_bend = np.array([other.offset(x) for x in axis]) if other.bend else 0
            peer = middle - (-os * ox + oc * oy - peer_bend) / parallel
            core = max(1.0, other.height * 0.23)
            neighbour |= shared & (np.abs(dy - (peer - middle)) <= core)
            above = shared & (peer < middle - 0.30 * line_height)
            below = shared & (peer > middle + 0.30 * line_height)
            upper[above] = np.maximum(upper[above], peer[above] + core)
            lower[below] = np.minimum(lower[below], peer[below] - core)

        _, labels, groups, centres = cv2.connectedComponentsWithStats(ink, connectivity=8)
        own_core = np.abs(dy) < 0.23 * line_height
        other_ids = np.setdiff1d(np.unique(labels[neighbour & (ink > 0)]),
                                 np.unique(labels[own_core[:, 0], :]))
        protected = np.isin(labels, other_ids) if len(other_ids) else np.zeros(ink.shape, dtype=bool)
        forbidden_above = np.where(protected & (dy < 0), dy + middle + 1, 0).max(axis=0)
        forbidden_below = np.where(protected & (dy > 0), dy + middle - 1, height - 1).min(axis=0)
        top_last = max(reach, round(middle - 0.22 * line_height))
        bottom_first = min(height - reach - 1, round(middle + 0.22 * line_height))
        upper = np.minimum(top_last, np.ceil(np.maximum(upper, forbidden_above))).astype(np.int32)
        lower = np.maximum(bottom_first, np.floor(np.minimum(lower, forbidden_below))).astype(np.int32)

        extend_top = extend_bottom = False
        if len(groups) > 1:
            widths, heights, sizes = groups[1:, 2:].T
            cx, cy = centres[1:].T
            cx = np.clip(cx.round().astype(int), 0, width - 1)
            satellites = ((widths <= 0.50 * line_height) & (heights <= 0.33 * line_height)
                          & (sizes >= 2) & (np.abs(cy - middle) >= 0.25 * line_height)
                          & (cy > upper[cx]) & (cy < lower[cx]))
            core_columns = np.max(ink[own_core[:, 0]], axis=0, keepdims=True)
            has_stroke = cv2.dilate(core_columns, np.ones((1, max(3, round(line_height * 0.40))), np.uint8))[0]
            in_line = (cx >= 0.10 * line_height) & (cx <= width - 0.10 * line_height) & has_stroke[cx].astype(bool)
            candidates = satellites & in_line & ~np.isin(np.arange(1, len(groups)), other_ids)
            enough_marks = np.count_nonzero(candidates) >= max(2, round(width / (24 * line_height)))
            extend_top = enough_marks and np.any(candidates & (cy < reach - 0.5))
            extend_bottom = enough_marks and np.any(candidates & (cy > height - reach - 0.5))
        if not extend_top and not extend_bottom:
            step = max(4, round(piece.height / 2))
            edges = [*range(0, width, step), width] if piece.bend else [0, width]
            polygon = [back(x, 0) for x in edges] + [back(x, base_height) for x in reversed(edges)]
            return Cut(polygon, pieces.cut(self.image, piece, near)[0] if render else None)

        margin = 0.38 * line_height
        top_goal = np.full(width, max(0, reach - margin), dtype=np.float32)
        bottom_goal = np.full(width, min(height - 1, height - reach - 1 + margin), dtype=np.float32)
        top = valleys(ink, upper, top_last, top_goal, line_height) if extend_top else np.full(width, reach)
        bottom = (valleys(ink, bottom_first, lower, bottom_goal, line_height) if extend_bottom
                  else np.full(width, height - reach))
        polygon = ([back(x, int(top[x]) - reach) for x in range(width)]
                   + [back(x, int(bottom[x]) - reach) for x in range(width - 1, -1, -1)])
        cropped = None
        if render:
            ordinate = np.arange(height)[:, None]
            masked = (ordinate < top) | (ordinate > bottom) | protected
            local[masked] = 255
            begin, end = top.min(), bottom.max() + 1
            active = np.flatnonzero((ink.astype(bool) & ~masked).any(axis=1))
            if active.size:
                begin, end = max(begin, active[0] - 2), min(end, active[-1] + 3)
            cropped = Image.fromarray(local[begin:end])
        return Cut(polygon, cropped)
