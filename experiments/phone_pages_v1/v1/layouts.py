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
    p.table(xr, y, cw, rows, style, body, size, header_rows=1, align=["r", "c", "c", "c", "c"][:ncols] if r.random() < .5 else ["r"] * ncols)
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
    p.table(xr, y, cw, rows, r.choice(["half", "half", "ruled", "none"]), body, size, header_rows=2, merges=merges, align=["r"] + ["c"] * (nc - 1), pad=size * .25)
def L_columns(p):
    r = p.r; body, hd = rec_pair(r); size = r.randint(20, 26); m = int(p.W * .07); nc = r.choice([2, 2, 3]); gut = int(p.W * .04)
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
LAYOUTS = {"prose": (L_prose, 3), "letter": (L_letter, 2), "form": (L_form, 4), "invoice": (L_invoice, 2), "stats": (L_stats, 4), "columns": (L_columns, 3), "notice": (L_notice, 2), "sparse": (L_sparse, 1.5), "receipt": (L_receipt, 1)}
def build(seed, layout=None):
    r = random.Random(seed); names = list(LAYOUTS)
    layout = layout or r.choices(names, [LAYOUTS[n][1] for n in names])[0]
    name, W, H = r.choice(SIZES)
    if layout == "receipt": name, W, H = "narrow", 640, r.choice([1500, 1800])
    elif layout in ("form", "stats") and r.random() < .3: name, W, H = "A4L", 1754, 1240
    elif layout == "invoice": name, W, H = "A4", 1240, 1754
    p = Page(r, W, H, layout); p.size_name = name
    for attempt in range(3):
        try: LAYOUTS[layout][0](p); break
        except ZeroDivisionError: continue
    return p
