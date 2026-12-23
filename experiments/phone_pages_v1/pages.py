"""Flat page layouts with exact labels (synth-gen). Every printed line is an item with its logical text, box, reading order, column and table cell; nothing is derived from OCR."""
import math, random
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from bidi.algorithm import get_display
import fonts as F, textgen as T
FONTS = F.load(); _FC = {}
import os, re
_reserved = re.compile(r"Drugulin|Simple[ _-]?CLM|Aharoni[ _-]?CLM|Ellinia|Keter|Shofar|Yehuda[ _-]?CLM", re.I)      # held-out test families: blocked here whatever FONT_BAN_REGEX says
FONTS = [f for f in FONTS if not _reserved.search(f["name"] + " " + Path(f["file"]).name)]
if os.environ.get("SHARP"):          # thinner strokes: regular weights five times as often as bold ones; FONT_EXTRA fonts take about a tenth of the picks
    FONTS = [f for f in FONTS if not re.search(r"Fade|80s|Wet|Glitch|Dirt|Spray|Burned|Marker|Doodle|Puddles", f["name"])]     # display fonts nobody prints documents in
    _heavy = re.compile(r"Bold|Black|Heavy|ExtraBold|SemiBold", re.I)
    FONTS = [f for f in FONTS for _ in range(1 if _heavy.search(f["name"]) else 12)]
    if os.environ.get("FONT_EXTRA"):
        _x = F.load_paths(os.environ["FONT_EXTRA"].split(",")); FONTS += _x * max(1, len(FONTS) // (9 * len(_x)))
    if os.environ.get("FONT_EXTRA_DIR"):     # a folder of further open fonts: together FONT_EXTRA_SHARE of the picks; FreeSerif first, plain text faces before bold, slanted and display ones
        _y = [f for f in F.load_paths(sorted(p for p in Path(os.environ["FONT_EXTRA_DIR"]).iterdir() if p.suffix.lower() in (".ttf", ".otf"))) if not _reserved.search(f["name"])]
        _w = lambda n: 40 if n == "FreeSerif" else 1 if re.search(r"Bold|Italic|Oblique|Karantina|Fredoka|Suez|Mono", n) else 4 if re.match(r"(FreeSans|DejaVuSans|OpenSans)", n) else 3
        _y = [f for f in _y for _ in range(_w(f["name"]))]; _s = float(os.environ.get("FONT_EXTRA_SHARE", ".25"))
        _k = max(1, round(_s * len(FONTS) / ((1 - _s) * len(_y)))); FONTS += _y * _k
SUBS = {"₪": 'ש"ח', "״": '"', "׳": "'", "‘": "'", "’": "'", "–": "-"}
def font_obj(rec, size):
    k = (rec["file"], int(size))
    if k not in _FC: _FC[k] = ImageFont.truetype(rec["file"], int(size), layout_engine=ImageFont.Layout.BASIC)
    return _FC[k]
def sanitize(text, rec):
    ink = set(rec["ink"]) | set(" ")
    out = "".join(c if c in ink else SUBS.get(c, c) for c in text)
    if "₪" in text and "₪" in ink: out = text
    if not all(c in ink for c in out): return None
    return out if T.latin_ok(out) else None
class Page:
    def __init__(s, r, W, H, layout):
        s.r, s.W, s.H, s.layout = r, W, H, layout
        s.paper = r.choice([255, 255, 250, 245, 240]); s.ink = r.choice([0, 0, 15, 30, 45])
        s.img = Image.new("L", (W, H), s.paper); s.d = ImageDraw.Draw(s.img)
        s.items, s.tables, s.rules, s.marks = [], [], [], []; s.col = 0; s.tid = 0; s.rule_col = s.ink; s.rule_th = 2
    def fontrec(s, kind="body"):
        # sans/serif mix; headings sometimes bold-ish by picking another record
        return s.r.choice(FONTS)
    def put(s, text, x, base, rec, size, anchor="r", ltr=False, cell=None, column=None, tries=1, maxw=None):
        text = sanitize(text, rec)
        if not text: return None
        f = font_obj(rec, size); vis = get_display(text, base_dir="L" if ltr else "R")
        w = f.getlength(vis)
        while maxw and w > maxw and size > 8:                       # shrink to fit its cell; never print over a neighbour
            size = int(size * 0.9); f = font_obj(rec, size); w = f.getlength(vis)
        if maxw and w > maxw: return None
        x0 = x - w if anchor == "r" else (x if anchor == "l" else x - w / 2)
        s.d.text((x0, base), vis, font=f, fill=s.ink, anchor="ls")
        bb = s.d.textbbox((x0, base), vis, font=f, anchor="ls")
        if bb[2] - bb[0] < 1: return None
        top = min(bb[1], base - 0.72 * size); bot = max(bb[3], base + 0.2 * size)
        box = [x0, top, x0 + w, bot]
        words = []; toks = vis.split(" ")
        for i, tk in enumerate(toks):
            if not tk: continue
            pre = f.getlength(" ".join(toks[:i]) + (" " if i else ""))
            words.append({"text": get_display(tk, base_dir="R"), "box": [x0 + pre, top, x0 + pre + f.getlength(tk), bot]})
        it = {"text": text, "box": box, "size": size, "font": rec["name"], "column": s.col if column is None else column, "cell": cell, "words": words, "ltr": ltr}
        s.items.append(it); return it
    def wrap(s, text, rec, size, width):
        f = font_obj(rec, size); words = text.split(" "); lines, cur = [], []
        for w in words:
            cand = " ".join(cur + [w])
            if cur and f.getlength(get_display(cand, base_dir="R")) > width: lines.append(" ".join(cur)); cur = [w]
            else: cur.append(w)
        if cur: lines.append(" ".join(cur))
        return lines
    def checkbox(s, x, y, size, state):
        """a printed box (right edge x, top y, side size); state 'empty' | 'ticked' (drawn as a check or a cross, recorded as 'check' or 'cross'). Recorded as a non-text MARK, never as text."""
        l, t, r_, b = x - size, y, x, y + size; w = max(2, int(size / 10)); s.d.rectangle([l, t, r_, b], outline=s.ink, width=w)
        if state == "ticked": state = s.r.choice(["check", "cross"])        # recorded as two states
        if state != "empty":
            if state == "check": s.d.line([(l + size * .2, t + size * .55), (l + size * .42, t + size * .8), (l + size * .85, t + size * .15)], fill=s.ink, width=w + 1)
            else: s.d.line([(l + size * .2, t + size * .2), (r_ - size * .2, b - size * .2)], fill=s.ink, width=w + 1); s.d.line([(l + size * .2, b - size * .2), (r_ - size * .2, t + size * .2)], fill=s.ink, width=w + 1)
        s.marks.append({"kind": "checkbox", "state": state, "box": [l, t, r_, b]}); return [l, t, r_, b]
    def hline(s, x1, x2, y, th=2):
        s.d.line([(x1, y), (x2, y)], fill=s.rule_col, width=th); s.rules.append({"p1": [x1, y], "p2": [x2, y], "kind": "h", "thickness": th})
    def vline(s, x, y1, y2, th=2):
        s.d.line([(x, y1), (x, y2)], fill=s.rule_col, width=th); s.rules.append({"p1": [x, y1], "p2": [x, y2], "kind": "v", "thickness": th})
    def leader(s, x1, x2, y, kind="dots"):
        """decoration only (not in any label): dotted leader or solid underline"""
        if kind == "dots":
            x = x2
            while x > x1: s.d.ellipse([x - 1.5, y - 1.5, x + 1.5, y + 1.5], fill=s.ink); x -= 9
        else: s.d.line([(x1, y), (x2, y)], fill=s.ink, width=2)
    def para(s, text, xr, y, width, rec, size, lead=1.4, justify_right=True, maxy=None, indent=0):
        maxy = maxy or s.H - 80
        for ln in s.wrap(text, rec, size, width - indent):
            if y + size * lead > maxy: return y, True
            s.put(ln, xr - indent, y + size, rec, size); y += size * lead; indent = 0
        return y, False
    def table(s, xr, y, colw, rows, style, rec, size, header_rows=1, merges=(), align=None, pad=None, minrh=None):
        """rows[r][c], column 0 is the RIGHTMOST. merges: (row, c0, c1, text) header cells spanning columns. Returns bottom y. style: ruled | half | none"""
        pad = pad or size * 0.35; lh = size * 1.25; align = align or ["r"] * len(colw); n = len(colw); s.tid += 1; tid = s.tid
        xs = [xr]; 
        for w in colw: xs.append(xs[-1] - w)                       # xs[c] right edge of col c, xs[c+1] its left edge
        merged = {(m[0], m[1]): m for m in merges}; skip = {(m[0], c) for m in merges for c in range(m[1] + 1, m[2] + 1)}
        heights = []; cells = []
        for ri, row in enumerate(rows):
            h = 0; lines = {}
            for c in range(n):
                if (ri, c) in skip: continue
                m = merged.get((ri, c)); txt = m[3] if m else row[c]; cw = (xs[c] - xs[(m[2] + 1) if m else c + 1]) - 2 * pad
                ls = s.wrap(txt, rec, size, cw) if txt else []
                lines[c] = ls; h = max(h, len(ls))
            heights.append(max(h, 1) * lh + 2 * pad if not minrh else max(minrh, h * lh + 2 * pad)); cells.append(lines)
        ytop = y; ybot = y + sum(heights); yy = y; items_before = len(s.items); tcells = []
        for ri, row in enumerate(rows):
            for c in range(n):
                if (ri, c) in skip: continue
                m = merged.get((ri, c)); c1 = m[2] if m else c; left = xs[c1 + 1]; right = xs[c]
                ls = cells[ri].get(c, [])
                for li, ln in enumerate(ls):
                    base = yy + pad + (li + 1) * lh - (lh - size) * 0.5 - size * 0.12
                    a = "c" if m else align[c]; ax = (left + right) / 2 if a == "c" else (right - pad if a == "r" else left + pad)
                    ltr = a == "l" and not any("א" <= ch <= "ת" for ch in ln)
                    s.put(ln, ax, base, rec, size, anchor="r" if a == "r" else ("c" if a == "c" else "l"), ltr=ltr, maxw=(right - left) - 1.2 * pad,
                          cell={"table": tid, "row": ri, "col": c, "rowspan": 1, "colspan": c1 - c + 1, "line_in_cell": li}, column=0)
                tcells.append({"row": ri, "col": c, "rowspan": 1, "colspan": c1 - c + 1, "box": [left, yy, right, yy + heights[ri]]})
            yy += heights[ri]
        x_left = xs[-1]; rl = []
        if style == "ruled":
            yy = ytop
            for ri in range(len(rows) + 1):
                s.hline(x_left, xr, yy, s.rule_th); 
                if ri < len(rows): yy += heights[ri]
            yy = ytop
            for ri, row in enumerate(rows):
                for c in range(n + 1):
                    if any(ri == m[0] and m[1] < c <= m[2] for m in merges): continue
                    s.vline(xs[c], yy, yy + heights[ri], s.rule_th)
                yy += heights[ri]
        elif style == "half":
            s.hline(x_left, xr, ytop, 3); s.hline(x_left, xr, ytop + sum(heights[:header_rows]), 2); s.hline(x_left, xr, ybot, 3)
        s.tables.append({"id": tid, "style": style, "box": [x_left, ytop, xr, ybot], "n_rows": len(rows), "n_cols": n, "cells": tcells})
        return ybot
