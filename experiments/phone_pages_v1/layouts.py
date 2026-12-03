import random
import textgen as T
from pages import Page, FONTS
SIZES = [("A4", 1240, 1754), ("A4", 1240, 1754), ("A4", 1240, 1754), ("Letter", 1275, 1650), ("A5", 874, 1240), ("A4L", 1754, 1240), ("narrow", 640, 1800)]
def rec_pair(r): a = r.choice(FONTS); return a, (a if r.random() < .6 else r.choice(FONTS))
def head_block(p, y, xr, width, body, size):
    h, hrec = None, None
    for _ in range(3):
        if p.put(T.heading(p.r), xr, y + size * 1.5, hrec or body, int(size * p.r.uniform(1.3, 1.9)), anchor="r"): break
    return y + size * 2.6
def prose(p, xr, y, width, body, size, maxy, nparas=None, mix=.25):
    r = p.r
    for _ in range(nparas or 40):
        if y > maxy - size * 3: break
        y, full = p.para(T.paragraph(r, mix=mix), xr, y, width, body, size, lead=r.uniform(1.3, 1.6), maxy=maxy, indent=int(size * r.choice([0, 0, 1.5])))
        y += size * r.uniform(.4, 1.0)
        if full: break
    return y
def L_prose(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(24, 34); m = int(p.W * .1); xr = p.W - m; w = p.W - 2 * m; y = m
    y = head_block(p, y, xr, w, hd, size)
    prose(p, xr, y, w, body, size, p.H - m)
def L_letter(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(24, 32); m = int(p.W * .11); xr = p.W - m; w = p.W - 2 * m; y = m
    for t in [T.date(r), T.name(r), f"{r.choice(T.STREET)} {r.randint(1, 99)}, {r.choice(T.CITY)}", f"טלפון: {T.phone(r)}"]:
        p.put(t, xr, y + size, body, size); y += size * 1.5
    y += size
    p.put(f"הנדון: {T.phrase(r)} ({T.code(r)})", xr, y + size, hd, int(size * 1.15)); y += size * 2.4
    p.put("שלום רב,", xr, y + size, body, size); y += size * 2
    y = prose(p, xr, y, w, body, size, p.H - m - size * 6, nparas=r.randint(2, 6))
    p.put("בכבוד רב,", xr, y + size, body, size); y += size * 2.2; p.put(T.name(r), xr, y + size, hd, size)
def table_rows(p, ncols, nrows, kinds):
    r = p.r; rows = []
    for _ in range(nrows):
        row = []
        for k in kinds[:ncols]:
            row.append({"text": T.phrase(r), "name": T.name(r), "code": T.code(r), "money": T.money(r, 9999), "num": T.num(r, 0, 9999), "date": T.date(r), "pct": T.pct(r), "phone": T.phone(r), "id": T.idnum(r), "lat": r.choice(T.LATW)}[k])
        rows.append(row)
    return rows
def L_form(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(20, 28); m = int(p.W * .06); xr = p.W - m; w = p.W - 2 * m; y = m
    y = head_block(p, y, xr, w, hd, size) * 1
    ncols = r.choice([3, 4, 4, 5]); nrows = r.randint(14, 42) if p.H > 1500 else r.randint(8, 22)
    kinds = r.choice([["text", "code", "money", "date", "num"], ["name", "id", "phone", "text", "pct"], ["text", "num", "num", "pct", "code"]])
    cw = [w * f for f in r.choice([[.34, .2, .24, .22, 0], [.3, .15, .15, .2, .2]])][:ncols]; cw = [x * w / sum(cw) for x in cw]
    hdr = [T.phrase(r) for _ in range(ncols)]
    rows = [hdr] + table_rows(p, ncols, nrows, kinds)
    # fit: shrink rows to the page
    while True:
        if size < 14: break
        est = y + (nrows + 1) * size * 1.25 * 1.0 + (nrows + 1) * size * .7
        if est < p.H - m: break
        nrows -= 1; rows = rows[:-1]
        if nrows < 5: break
    style = r.choice(["ruled", "ruled", "ruled", "half", "none"])
    p.table(xr, y, cw, rows, style, body, size, header_rows=1, align=["r", "c", "c", "c", "c"][:ncols] if r.random() < .5 else ["r"] * ncols, minrh=min(size * 3.0, (p.H * .93 - y) / len(rows)))
def L_invoice(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(22, 30); m = int(p.W * .08); xr = p.W - m; w = p.W - 2 * m; y = m
    p.put(f"חשבונית מס {T.code(r)}", xr, y + size * 1.6, hd, int(size * 1.6)); y += size * 3
    for t in [f"לכבוד: {T.name(r)}", f"ת.ז. / ח.פ.: {T.idnum(r)}", f"תאריך: {T.date(r)}", f"כתובת: {r.choice(T.STREET)} {r.randint(1, 99)}, {r.choice(T.CITY)}"]:
        p.put(t, xr, y + size, body, size); y += size * 1.5
    y += size
    n = r.randint(5, 18); cw = [w * f for f in (.38, .14, .16, .16, .16)]
    rows = [["תיאור", "כמות", "מחיר", "הנחה", "סה\"כ"]] + [[T.phrase(r), str(r.randint(1, 40)), T.money(r, 900), T.pct(r), T.money(r, 9000)] for _ in range(n)]
    y = p.table(xr, y, cw, rows, r.choice(["ruled", "half", "none"]), body, size, align=["r", "c", "c", "c", "c"]) + size
    for lab in ["סה\"כ לפני מע\"מ", "מע\"מ 17%", "סה\"כ לתשלום"]:
        p.put(f"{lab}: {T.money(r, 90000)}", xr, y + size, hd, size); y += size * 1.6
def L_stats(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(18, 26); m = int(p.W * .05); xr = p.W - m; w = p.W - 2 * m; y = m
    p.put(f"לוח {r.randint(1, 30)}. {T.heading(r)}", xr, y + size * 1.5, hd, int(size * 1.3)); y += size * 2.8
    nc = r.randint(4, 8); lab = w * .3; cw = [lab] + [(w - lab) / (nc - 1)] * (nc - 1)
    years = [str(r.randint(2012, 2018) + i) for i in range(nc - 1)]
    rows = [["", *[T.phrase(r)[:12] for _ in range(nc - 1)]], ["", *years]]
    merges = [(0, 1, nc - 1, T.phrase(r))] if r.random() < .6 else []
    rows[0] = [""] + [""] * (nc - 1) if merges else rows[0]
    nr = r.randint(8, 30); sec = False
    for i in range(nr): rows.append([T.phrase(r)] + [T.num(r, 0, 99999, r.choice([0, 1])) if r.random() > .06 else r.choice(["-", "..", "x"]) for _ in range(nc - 1)])
    while y + (len(rows)) * size * 2 > p.H - m and len(rows) > 6: rows.pop()
    p.table(xr, y, cw, rows, r.choice(["half", "half", "ruled", "none"]), body, size, header_rows=2, merges=merges, align=["r"] + ["c"] * (nc - 1), pad=size * .25, minrh=min(size * 3.0, (p.H * .93 - y) / len(rows)))
import os
NC_CHOICES = [2, 3, 3, 4, 4] if os.environ.get('PUBLIC_MIX') else [2, 2, 3]
def L_columns(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(20, 26); m = int(p.W * .07); nc = r.choice(NC_CHOICES); gut = int(p.W * .04)
    w = (p.W - 2 * m - gut * (nc - 1)) / nc; y = m
    y = head_block(p, y, p.W - m, p.W - 2 * m, hd, size)
    ytop = y; foot = r.random() < .5; maxy = p.H - m - (size * 5 if foot else 0)
    for c in range(nc):
        p.col = c; xr = p.W - m - c * (w + gut); y = ytop
        while y < maxy - size * 3:
            if r.random() < .2: p.put(T.heading(r), xr, y + size * 1.2, hd, int(size * 1.15)); y += size * 2.2
            y, full = p.para(T.paragraph(r, r.randint(1, 3)), xr, y, w, body, size, lead=1.35, maxy=maxy); y += size * .6
            if full: break
    if foot:
        p.col = 0; y = maxy + size
        p.hline(m, p.W - m, y - size * .3, 1)
        for _ in range(r.randint(1, 3)): p.put(f"{r.randint(1, 9)} {T.sentence(r)}", p.W - m, y + size * 1.0, body, int(size * .75)); y += size * 1.0

def L_spread(p):
    """an open book/two-page spread photographed flat: right page first (columns right to left), a wide gutter in the middle, one or two columns per page"""
    r = p.r; body, hd = rec_pair(r); size = r.randint(18, 24); m = int(p.W * .04); mid = int(p.W * .05); half = (p.W - 2 * m - mid) / 2; cpp = r.choice([1, 1, 2]); gut = int(p.W * .015)
    w = (half - gut * (cpp - 1)) / cpp; c = 0
    for page in range(2):
        x0 = p.W - m - page * (half + mid); y = m
        if page == 0 or r.random() < .5:
            p.col = c; p.put(T.heading(r), x0, y + size * 1.6, hd, int(size * 1.5)); y += size * 3
        ytop = y
        for k in range(cpp):
            p.col = c; c += 1; xr = x0 - k * (w + gut); y = ytop; maxy = p.H - m - size * 2
            while y < maxy - size * 3:
                y, full = p.para(T.paragraph(r, r.randint(1, 3)), xr, y, w, body, size, lead=1.35, maxy=maxy); y += size * .6
                if full: break

def L_checkform(p):
    """small-print form: rows of printed boxes (empty or ticked) with a label; labels rich in ס and ם; lone figures beside them"""
    r = p.r; body, hd = rec_pair(r); size = r.randint(20, 26); m = int(p.W * .06); nc = r.choice([1, 2, 2, 3]); gut = int(p.W * .03); w = (p.W - 2 * m - gut * (nc - 1)) / nc
    y0 = m; p.col = 0; p.put(T.heading(r), p.W - m, y0 + size * 1.6, hd, int(size * 1.5)); y0 += size * 3.2
    for c in range(nc):
        p.col = c; xr = p.W - m - c * (w + gut); y = y0
        while y < p.H - m - size * 2:
            if r.random() < .15: p.put(r.choice(T.SAMECH_MEM) + " " + r.choice(T.SAMECH_MEM), xr, y + size * 1.1, hd, int(size * 1.1)); y += size * 2.0; continue
            state = r.choice(["empty", "empty", "ticked"]); bx = p.checkbox(xr, y + size * .15, size * .9, state)
            lab = r.choice([r.choice(T.CHECK_LABELS), T.lone_sentence(r), T.heading(r)]); it = p.put(lab, bx[0] - size * .6, y + size, body, size, anchor="r", maxw=w - size * 2)
            if it and r.random() < .5:                                   # the printed box stands inside the line's polygon (at the start of the line in reading order); the line's text has no box character
                it["box"] = [min(it["box"][0], bx[0]), min(it["box"][1], bx[1]), max(it["box"][2], bx[2]), max(it["box"][3], bx[3])]
                p.marks[-1]["item"] = len(p.items) - 1; p.marks[-1]["char_pos"] = 0
            if it and r.random() < .25: p.put(T.shortfig(r), it["box"][0] - size * .5, y + size, body, size, anchor="r", maxw=size * 4)
            y += size * 1.9
def L_figures(p):
    """clauses and numbers: clause numbers as their own short items, lone figures between words, a grid of 1-3 digit cells, a page number"""
    r = p.r; body, hd = rec_pair(r); size = r.randint(20, 28); m = int(p.W * .08); xr = p.W - m; w = p.W - 2 * m; y = m
    y = head_block(p, y, xr, w, hd, size)
    while y < p.H * .55:
        n = p.put(f"{r.randint(1, 60)}.", xr, y + size, body, size)
        if n: p.put(T.lone_sentence(r) + " " + T.sentence(r, .1), n["box"][0] - size * .6, y + size, body, size, anchor="r", maxw=w - size * 3)
        y += size * 1.9
    ncols = r.choice([4, 5, 6]); rows = [[T.phrase(r) for _ in range(ncols)]] + [[T.shortfig(r) for _ in range(ncols)] for _ in range(r.randint(6, 14))]
    cw = [w / ncols] * ncols; p.table(xr, y + size, cw, rows, r.choice(["ruled", "half", "none"]), body, size, header_rows=1, align=["c"] * ncols)
    p.put(f"- {T.shortfig(r)} -", p.W / 2, p.H - m * .6, body, int(size * .9), anchor="c")
def L_notice(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(28, 40); m = int(p.W * .1); xr = p.W - m; w = p.W - 2 * m; y = m
    for _ in range(r.randint(1, 2)): p.put(T.heading(r), xr - (w if r.random() < .0 else 0), y + size * 2, hd, int(size * r.uniform(1.8, 2.6))); y += size * 3.4
    for _ in range(r.randint(3, 8)):
        p.put("• " + T.sentence(r), xr, y + size, body, size) if r.random() < .5 else p.put(T.sentence(r), xr, y + size, body, size); y += size * 1.7
    small = int(size * .5); y = max(y + size * 2, p.H * .7)
    for _ in range(r.randint(3, 9)):
        if y > p.H - m: break
        y, _f = p.para(T.paragraph(r, 1), xr, y, w, body, small, lead=1.35)
def L_sparse(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(22, 30); m = int(p.W * .1); xr = p.W - m; w = p.W - 2 * m
    y = r.randint(m, int(p.H * .5)); tw = w * r.uniform(.5, .9); nc = r.randint(2, 4)
    rows = [[T.phrase(r) for _ in range(nc)]] + table_rows(p, nc, r.randint(2, 6), r.choice([["text", "num", "money", "date"], ["name", "code", "pct", "id"]]))
    p.table(xr - r.randint(0, int(w - tw)), y, [tw / nc] * nc, rows, r.choice(["ruled", "half"]), body, size)
def L_receipt(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(24, 30); xr = p.W - 30; w = p.W - 60; y = 40
    p.put(T.heading(r)[:22], p.W / 2, y + size * 1.5, hd, int(size * 1.4), anchor="c"); y += size * 3
    for _ in range(r.randint(8, 30)):
        if y > p.H - 100: break
        p.put(T.phrase(r)[:20], xr, y + size, body, size); p.put(T.money(r, 400), 30, y + size, body, size, anchor="l", ltr=True); y += size * 1.5
def L_fulltable(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(17, 22); m = int(p.W * .05); xr = p.W - m; w = p.W - 2 * m; y = m
    p.put(T.heading(r), xr, y + size * 1.5, hd, int(size * 1.3)); y += size * 2.6
    ncols = r.randint(5, 8); nrows = r.randint(25, 40)
    kinds = r.choice([["text", "code", "money", "date", "num", "pct", "id", "name"], ["name", "id", "phone", "text", "pct", "num", "code", "date"], ["text", "num", "num", "pct", "code", "money", "date", "lat"]])
    f0 = [r.uniform(.8, 1.6) for _ in range(ncols)]; cw = [x * w / sum(f0) for x in f0]
    rows = [[T.phrase(r)[:14] for _ in range(ncols)]] + table_rows(p, ncols, nrows, kinds)
    while y + len(rows) * size * 1.25 * 1.0 + len(rows) * size * .5 > p.H - m and len(rows) > 12: rows.pop()
    p.rule_col = r.choice([90, 110, 130, 150]); p.rule_th = 1
    p.table(xr, y, cw, rows, r.choice(["ruled", "ruled", "ruled", "half"]), body, size, header_rows=1, align=["r"] + [r.choice(["c", "r"]) for _ in range(ncols - 1)], pad=size * .22, minrh=min(size * 3.2, (p.H * .93 - y) / len(rows)))
def L_formlines(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(24, 32); m = int(p.W * .1); xr = p.W - m; w = p.W - 2 * m; y = m
    p.put(T.heading(r), xr, y + size * 1.6, hd, int(size * 1.5)); y += size * 3
    kinds = ["name", "id", "phone", "date", "code", "text"]
    while y < p.H - m - size * 2:
        lab = r.choice(["שם", "ת.ז.", "טלפון", "תאריך", "כתובת", "מספר אישור", "חתימה", "הערות"]) + ":"
        it = p.put(lab, xr, y + size, body, size)
        if it:
            if r.random() < .6: p.put(r.choice([T.name(r), T.idnum(r), T.phone(r), T.date(r), T.code(r)]), it["box"][0] - size * .6, y + size - 2, body, size, anchor="r")
            p.leader(m, it["box"][0] - size * .5 if r.random() < .4 else xr - w * .3, y + size + 4, r.choice(["dots", "line"]))
        y += size * 2.1
def fill_page(p):
    """add ink under the content when the page is mostly empty"""
    if p.layout in ("receipt", "form", "fulltable", "formlines"): return
    r = p.r
    for _ in range(4):
        bottom = max([it["box"][3] for it in p.items] + [p.H * .1])
        if bottom > p.H * .84: return
        body, hd = rec_pair(r); size = r.randint(22, 30); m = int(p.W * .1); xr = p.W - m; y = bottom + size * 1.5
        p.col = 0; p.put(T.heading(r), xr, y + size * 1.4, hd, int(size * 1.25)); y += size * 2.6
        prose(p, xr, y, p.W - 2 * m, body, size, p.H - m)
LAYOUTS = {**({"spread": (L_spread, 3.5)} if os.environ.get("PUBLIC_MIX") else {}), "fulltable": (L_fulltable, 5), "formlines": (L_formlines, 1.5), "prose": (L_prose, 3), "letter": (L_letter, 2), "form": (L_form, 4), "invoice": (L_invoice, 2), "stats": (L_stats, 4), "columns": (L_columns, 3), "notice": (L_notice, 2), "sparse": (L_sparse, 0.6), "receipt": (L_receipt, 1)}
P_SMALL = 0.0                                      # share of pages printed small (7-10 pt on the sheet): the canvas is made larger with the same font sizes
SMALL_W = {"fulltable": 3, "stats": 3, "form": 3, "columns": 3, "formlines": 2, "notice": 2, "prose": 2, "letter": 1, "invoice": 2}
if os.environ.get('FIGS'):                        # batch 3c: lone figures, ס/ם in small print, forms with empty and ticked boxes
    _w = (9, 8, 7, 6) if os.environ.get('SOFT') else (6, 5, 5, 4)      # batch 3d: more box forms and lone-figure pages (modern: >= ~700 of 3,000)
    LAYOUTS['checkform'] = (L_checkform, _w[0]); LAYOUTS['figures'] = (L_figures, _w[1]); SMALL_W['checkform'] = _w[2]; SMALL_W['figures'] = _w[3]
if os.environ.get('PUBLIC_MIX'):                  # public variant: harder, more varied mix (spreads, 3-4 columns, many-number ruled tables, small print)
    LAYOUTS['columns'] = (L_columns, 4.5); LAYOUTS['fulltable'] = (L_fulltable, 6.5); LAYOUTS['stats'] = (L_stats, 4.5); SMALL_W['spread'] = 2; SMALL_W['columns'] = 4
if os.environ.get('SHARP'):                       # mostly full-width running text with many figures and Latin words; fewer narrow grids
    for _n, _w in (("prose", 23), ("letter", 11), ("columns", 5), ("notice", 3), ("formlines", 2.5), ("invoice", 3), ("form", 1.7), ("stats", 2.5), ("fulltable", 1.5), ("sparse", .4), ("receipt", .6), ("checkform", 1.5), ("figures", 3.5)):
        if _n in LAYOUTS: LAYOUTS[_n] = (LAYOUTS[_n][0], _w)
    LAYOUTS.pop('spread', None); NC_CHOICES[:] = [2]
def build(seed, layout=None):
    r = random.Random(seed); names = list(LAYOUTS); small = 0
    if P_SMALL and r.random() < P_SMALL: small = r.choice([1.35, 1.5, 1.7, 1.9])
    if small and not layout: layout = r.choices(list(SMALL_W), list(SMALL_W.values()))[0]
    layout = layout or r.choices(names, [LAYOUTS[n][1] for n in names])[0]
    name, W, H = r.choice(SIZES)
    if layout == "receipt": name, W, H = "narrow", 640, r.choice([1500, 1800])
    elif layout == "fulltable": name, W, H = "A4", 1240, 1754
    elif layout in ("form", "stats") and r.random() < .3: name, W, H = "A4L", 1754, 1240
    elif layout == "invoice": name, W, H = "A4", 1240, 1754
    elif layout == "spread": name, W, H = "spread", 2480, 1754
    if small and layout != "receipt": W, H = int(W * small), int(H * small)
    p = Page(r, W, H, layout); p.size_name = name; p.small = small
    for attempt in range(3):
        try: LAYOUTS[layout][0](p); break
        except ZeroDivisionError: continue
    try: fill_page(p)
    except Exception: pass
    return p
def overlaps(p):
    """pairs of items whose boxes overlap (ink of two lines on top of each other)"""
    bad = set(); its = p.items
    for i in range(len(its)):
        a = its[i]["box"]
        for j in range(i + 1, len(its)):
            b = its[j]["box"]; w = min(a[2], b[2]) - max(a[0], b[0]); h = min(a[3], b[3]) - max(a[1], b[1])
            if w > 0 and h > 0 and w * h > 0.04 * min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])): bad.add(i); bad.add(j)
    return bad
def build_clean(seed, layout=None):
    for k in range(4):
        p = build(seed + k * 1000003, layout)
        if not overlaps(p): return p
    return p
