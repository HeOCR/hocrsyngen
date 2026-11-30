"""What kind of page is it? Asked of a born-digital PDF's text layer and vector drawing alone.

python -m experiments.pdf_page_structure.structure --pool pool.json --pdf-dir DIR --out structure.json

Nothing is rendered and no model or recognizer is involved: the page's characters (with their places and sizes, as
pdf_line_pairs.extract groups them into line pieces) and its drawn paths are measured by the fixed rules below. The
output holds counts and classes only, never text.

Classes are not exclusive, except `plain_prose`, which a page gets when it has no other class and one column. They are
heuristics for planning which pages to take, not ground truth. All lengths are PDF points.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as C

from experiments.pdf_line_pairs import extract

POOL_KEYS = ("source_id", "file", "sha256", "pages")
SCHEMA = "pdf_page_structure.v1"
FLAGS = ("table", "form", "multi_column", "list", "footnotes", "small_text", "digit_heavy", "mixed_direction")

# fixed before any real page is measured
THRESHOLDS = {
    "thin": 2.5,                  # a filled shape no thicker than this is a drawn rule
    "table_cell_chars": 18,       # unruled table: the median cell is no longer than this (prose pieces are longer)
    "table_aligned_cells": 3,     # unruled table: so many cells line up with the row above...
    "table_rows": 3,              # ...over at least so many rows
    "form_fields": 3,             # blanks and boxes with a label
    "column_lines": 8,            # line pieces needed on each side of a gutter
    "column_crossing_share": .15,  # at most this share of line pieces may cross a gutter
    "column_gutter": 6.0,
    "list_items": 3,              # marked line starts at one indent
    "footnote_size": .85,         # footnote type is at most this share of the body size
    "footnote_zone": .30,         # of the page height, from the foot
    "superscript_size": .78,
    "small_body_pt": 9.0,         # body text under this size
    "digit_share": .20,           # of letters and digits
    "mixed_lines": 3,             # lines holding Hebrew letters and a Latin word
}

_HEBREW = re.compile("[א-ת]")
_LATIN_WORD = re.compile("[A-Za-z]{2,}")
_BULLETS = set("•▪◦‣●■–—-*·⁃∙➢✓✔")
_CHECKBOXES = set("☐☑☒□❏❑")
# a marker as it reads left to right on the page: a number or one letter with its stop or bracket on either side
_MARKER = re.compile("^(?:[.()\\[\\]](?:\\d{1,2}|[א-תA-Za-z])[()\\[\\]]?"
                     "|[()\\[\\]]?(?:\\d{1,2}|[א-תA-Za-z])[.()\\[\\]][()\\[\\]]?"
                     "|\\.?\\d{1,2}(?:\\.\\d{1,2}){1,3}\\.?)$")


# ---------------------------------------------------------------- drawn paths

def _apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def _compose(inner, outer):
    a, b, c, d, e, f = inner
    A, B, Cc, D, E, F = outer
    return (a * A + b * Cc, a * B + b * D, c * A + d * Cc, c * B + d * D, e * A + f * Cc + E, e * B + f * D + F)


def _matrix(obj):
    m = C.FS_MATRIX()
    return (m.a, m.b, m.c, m.d, m.e, m.f) if C.FPDFPageObj_GetMatrix(obj, m) else (1, 0, 0, 1, 0, 0)


def _white(getter, obj):
    r, g, b, a = (ctypes.c_uint() for _ in range(4))
    return bool(getter(obj, r, g, b, a)) and (a.value == 0 or min(r.value, g.value, b.value) >= 250)


def _paths(count, get, matrix, depth=0):
    for i in range(count):
        obj = get(i)
        kind = C.FPDFPageObj_GetType(obj)
        own = _compose(_matrix(obj), matrix)
        if kind == C.FPDF_PAGEOBJ_FORM and depth < 8:
            yield from _paths(C.FPDFFormObj_CountObjects(obj), lambda j, o=obj: C.FPDFFormObj_GetObject(o, j), own,
                              depth + 1)
        elif kind == C.FPDF_PAGEOBJ_PATH:
            yield obj, own


def drawing(page):
    """(horizontal rules as (y, x0, x1), vertical rules as (x, y0, y1), stroked rectangles as boxes)."""
    across, down, boxes = [], [], []
    thin = THRESHOLDS["thin"]
    found = _paths(C.FPDFPage_CountObjects(page.raw), lambda i: C.FPDFPage_GetObject(page.raw, i), (1, 0, 0, 1, 0, 0))
    for obj, matrix in found:
        fill, stroke = ctypes.c_int(), ctypes.c_int()
        if not C.FPDFPath_GetDrawMode(obj, fill, stroke):
            continue
        stroked = bool(stroke.value) and not _white(C.FPDFPageObj_GetStrokeColor, obj)
        filled = bool(fill.value) and not _white(C.FPDFPageObj_GetFillColor, obj)
        if not stroked and not filled:
            continue
        subpaths = []
        for i in range(C.FPDFPath_CountSegments(obj)):
            segment = C.FPDFPath_GetPathSegment(obj, i)
            x, y = ctypes.c_float(), ctypes.c_float()
            C.FPDFPathSegment_GetPoint(segment, x, y)
            point, kind = _apply(matrix, x.value, y.value), C.FPDFPathSegment_GetType(segment)
            if kind == C.FPDF_SEGMENT_MOVETO or not subpaths:
                subpaths.append({"points": [point], "edges": [], "curved": False})
                continue
            sub = subpaths[-1]
            if kind == C.FPDF_SEGMENT_LINETO:
                sub["edges"].append((sub["points"][-1], point))
            else:
                sub["curved"] = True
            sub["points"].append(point)
            if C.FPDFPathSegment_GetClose(segment):
                sub["edges"].append((point, sub["points"][0]))
        for sub in subpaths:
            xs, ys = [p[0] for p in sub["points"]], [p[1] for p in sub["points"]]
            left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
            wide, high = right - left, top - bottom
            if filled and not sub["curved"] and min(wide, high) <= thin and max(wide, high) >= 8:
                if wide >= high:
                    across.append(((bottom + top) / 2, left, right))
                else:
                    down.append(((left + right) / 2, bottom, top))
                continue
            if not stroked or sub["curved"]:
                continue
            straight = 0
            for (x0, y0), (x1, y1) in sub["edges"]:
                if abs(y1 - y0) <= .8 and abs(x1 - x0) >= 5:
                    across.append(((y0 + y1) / 2, min(x0, x1), max(x0, x1)))
                    straight += 1
                elif abs(x1 - x0) <= .8 and abs(y1 - y0) >= 5:
                    down.append(((x0 + x1) / 2, min(y0, y1), max(y0, y1)))
                    straight += 1
            if straight >= 3 and wide > thin and high > thin:
                boxes.append((left, bottom, right, top))
    return _merge(across), _merge(down), boxes


def _merge(rules):
    """Rules on one level that touch or overlap are one rule (tables are often drawn cell by cell)."""
    levels = []
    for rule in sorted(rules):
        if levels and rule[0] - levels[-1][0][0] <= 1.5:
            levels[-1].append(rule)
        else:
            levels.append([rule])
    out = []
    for group in levels:
        at, current = group[0][0], None
        for _, a, b in sorted(group, key=lambda r: r[1]):
            if current and a <= current[1] + 2:
                current[1] = max(current[1], b)
            else:
                if current:
                    out.append((at, current[0], current[1]))
                current = [a, b]
        out.append((at, current[0], current[1]))
    return out


# ---------------------------------------------------------------- text pieces

class Piece:
    """One run of text on one baseline with no gap wider than the extractor's split."""

    def __init__(self, line):
        self.chars = line.ink
        self.box = line.box
        sizes = sorted(c.em for c in line.ink)
        self.em = sizes[len(sizes) // 2]
        ys = sorted(c.origin[1] for c in line.ink)
        self.base = ys[len(ys) // 2]
        self.visual = extract._visual(line.chars)          # left to right as drawn
        self.letters = sum(c.text.isalpha() or c.text.isdigit() for c in line.ink)
        self.hebrew = bool(_HEBREW.search(self.visual))

    @property
    def middle(self):
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

    def first_token(self):
        """(the token a reader meets first, the edge it starts at): the rightmost on a line with Hebrew."""
        tokens = self.visual.split()
        if not tokens:
            return "", 0.0
        return (tokens[-1], self.box[2]) if self.hebrew else (tokens[0], self.box[0])


def rows_of(pieces):
    rows = []
    for piece in sorted(pieces, key=lambda p: -p.base):
        if rows and abs(rows[-1][0].base - piece.base) <= .35 * rows[-1][0].em:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    return rows


# ---------------------------------------------------------------- classes

def ruled_tables(across, down, pieces):
    """Boxes of ruled grids that hold text in two rows and two columns, and the rules that belong to them."""
    nodes = [("h", r) for r in across] + [("v", r) for r in down]
    parent = list(range(len(nodes)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (_, (y, x0, x1)) in enumerate(nodes[:len(across)]):
        for j, (_, (x, y0, y1)) in enumerate(nodes[len(across):], len(across)):
            if x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2:
                parent[root(i)] = root(j)
    groups = defaultdict(list)
    for i, node in enumerate(nodes):
        groups[root(i)].append(node)
    tables, used = [], set()
    for group in groups.values():
        ys = sorted({round(r[0]) for k, r in group if k == "h"})
        xs = sorted({round(r[0]) for k, r in group if k == "v"})
        if len(ys) < 3 or len(xs) < 3:
            continue
        cells = set()
        for piece in pieces:
            x, y = piece.middle
            if xs[0] < x < xs[-1] and ys[0] < y < ys[-1]:
                cells.add((sum(v < y for v in ys), sum(v < x for v in xs)))
        if len({r for r, _ in cells}) >= 2 and len({c for _, c in cells}) >= 2:
            tables.append((xs[0], ys[0], xs[-1], ys[-1]))
            used.update((k, r) for k, r in group)
    return tables, used


def aligned_tables(pieces):
    """Unruled tables: consecutive rows of short pieces whose edges or middles line up, three or more across."""
    need, cells = THRESHOLDS["table_aligned_cells"], THRESHOLDS["table_cell_chars"]
    runs, run = [], []

    def lines_up(a, b):
        return sum(any(min(abs(p.box[0] - q.box[0]), abs(p.box[2] - q.box[2]), abs(p.middle[0] - q.middle[0])) <= 4
                       for q in b) for p in a)

    for row in rows_of(pieces):
        lengths = sorted(len(p.visual.replace(" ", "")) for p in row)
        fits = len(row) >= need and lengths[len(lengths) // 2] <= cells
        if fits and run and run[-1][0].base - row[0].base <= 3.5 * row[0].em and lines_up(row, run[-1]) >= need:
            run.append(row)
            continue
        if len(run) >= THRESHOLDS["table_rows"]:
            runs.append(run)
        run = [row] if fits else []
    if len(run) >= THRESHOLDS["table_rows"]:
        runs.append(run)
    return [(min(p.box[0] for r in g for p in r), min(p.box[1] for r in g for p in r),
             max(p.box[2] for r in g for p in r), max(p.box[3] for r in g for p in r)) for g in runs]


def inside(piece, boxes):
    x, y = piece.middle
    return any(b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1 for b in boxes)


def columns(pieces):
    """1 + the number of clear vertical gutters between side-by-side runs of lines."""
    lines = [p for p in pieces if p.letters >= 12]
    need = THRESHOLDS["column_lines"]
    if len(lines) < 2 * need:
        return 1 if pieces else 0
    left, right = min(p.box[0] for p in lines), max(p.box[2] for p in lines)
    width = right - left
    clear, x = [], left + .18 * width
    while x <= right - .18 * width:
        a = [p for p in lines if p.box[2] <= x]
        b = [p for p in lines if p.box[0] >= x]
        crossing = len(lines) - len(a) - len(b)
        ok = len(a) >= need and len(b) >= need and crossing <= THRESHOLDS["column_crossing_share"] * len(lines)
        if ok:
            spans = [(min(p.base for p in s), max(p.base for p in s)) for s in (a, b)]
            shared = min(s[1] for s in spans) - max(s[0] for s in spans)
            ok = shared >= .3 * max(1.0, min(s[1] - s[0] for s in spans))
        if ok:
            ok = all(sorted(p.box[2] - p.box[0] for p in s)[len(s) // 2] >= .16 * width for s in (a, b))
        clear.append((x, ok))
        x += 1.0
    gutters, start, last = 0, None, None
    for x, ok in clear + [(None, False)]:
        if ok:
            start, last = x if start is None else start, x
        elif start is not None:
            gutters += last - start + 1 >= THRESHOLDS["column_gutter"]
            start = None
    return min(4, 1 + gutters)


def list_items(pieces):
    """The largest number of marked line starts that share one indent."""
    starts = []
    for row in rows_of(pieces):
        hebrew = any(p.hebrew for p in row)
        lead = max(row, key=lambda p: p.box[2]) if hebrew else min(row, key=lambda p: p.box[0])
        tokens = lead.visual.split()
        if not tokens:
            continue
        token, edge = (tokens[-1], lead.box[2]) if hebrew else (tokens[0], lead.box[0])
        followed = len(tokens) > 1 or len(row) > 1          # a marker alone on its row is a page or cell number
        if followed and (token in _BULLETS or _MARKER.match(token)):
            starts.append((hebrew, edge))
    best = 0
    for hebrew, edge in starts:
        best = max(best, sum(h == hebrew and abs(e - edge) <= 4 for h, e in starts))
    return best


def form_fields(across, boxes, used, tables, pieces):
    """Blanks and boxes that have a label beside them: rules to write on, empty or tick boxes, underscore runs."""
    fields = 0

    def labelled(x0, x1, y0, y1, reach):
        for p in pieces:
            if not p.letters or not (y0 <= p.base <= y1):
                continue
            overlap = min(x1, p.box[2]) - max(x0, p.box[0])
            gap = max(p.box[0] - x1, x0 - p.box[2])
            if gap <= reach and overlap <= .2 * (x1 - x0):
                return True
        return False

    def text_over(x0, x1, y0, y1):
        return sum(max(0, min(x1, p.box[2]) - max(x0, p.box[0])) for p in pieces if y0 < p.middle[1] < y1)

    def in_table(x, y):
        return any(b[0] - 1 <= x <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1 for b in tables)

    edges = set()
    for x0, y0, x1, y1 in boxes:
        wide, high = x1 - x0, y1 - y0
        if in_table((x0 + x1) / 2, (y0 + y1) / 2):
            continue
        tick = 5 <= wide <= 16 and 5 <= high <= 16
        blank = 30 <= wide <= 400 and 10 <= high <= 32
        if (tick or blank) and text_over(x0, x1, y0, y1) <= .1 * wide \
                and labelled(x0, x1, y0 - 4, y1 + 2, 14 if tick else 25):
            fields += 1
            edges.update([(round(y0), round(x0)), (round(y1), round(x0))])
    for y, x0, x1 in across:
        if ("h", (y, x0, x1)) in used or not 25 <= x1 - x0 <= 400 or (round(y), round(x0)) in edges:
            continue
        if in_table((x0 + x1) / 2, y):
            continue
        # no text sits on the rule (that would be an underline), and a label stands beside it on its baseline
        if text_over(x0, x1, y - 2, y + 9) <= .2 * (x1 - x0) and labelled(x0, x1, y - 2, y + 6, 25):
            fields += 1
    for row in rows_of(pieces):
        text = " ".join(p.visual for p in row)
        if any(ch.isalpha() for ch in text):
            fields += len(re.findall(r"_{4,}", text.replace("_ _", "__")))
        fields += sum(ch in _CHECKBOXES for ch in text)
    return fields


def footnotes(pieces, body, height):
    """(small marked lines at the foot, raised small marks in the text above)."""
    zone = THRESHOLDS["footnote_zone"] * height
    foot = [p for p in pieces if p.base <= zone and p.em <= THRESHOLDS["footnote_size"] * body]
    marked = 0
    for row in rows_of(foot):
        if sum(p.letters for p in row) < 10:
            continue
        first = max(row, key=lambda p: p.box[2]) if any(p.hebrew for p in row) else min(row, key=lambda p: p.box[0])
        token, _ = first.first_token()
        marked += bool(re.match(r"^[.()\[\]]?(\d{1,2}|\*{1,3})", token) or re.search(r"(\d{1,2}|\*{1,3})[.()\[\]]?$", token))
    big = [c for p in pieces for c in p.chars if c.em >= .9 * body]
    raised = 0
    for p in pieces:
        for c in p.chars:
            if not (c.text.isdigit() or c.text == "*") or c.em > THRESHOLDS["superscript_size"] * body:
                continue
            raised += any(.15 * body <= c.origin[1] - n.origin[1] <= .8 * body
                          and max(n.box[0] - c.box[2], c.box[0] - n.box[2]) <= .6 * body for n in big)
    return marked, raised


def page_structure(page) -> dict:
    refusal = extract.page_refusal(page)
    if refusal:
        return {"unreadable": refusal}
    pieces = [Piece(line) for line in extract.page_lines(page)]
    if not pieces:
        return {"unreadable": "no_text"}
    weights = sorted((p.em, p.letters) for p in pieces if p.letters)
    half, running, body = sum(w for _, w in weights) / 2, 0, weights[-1][0] if weights else 0.0
    for em, w in weights:
        running += w
        if running >= half:
            body = em
            break
    across, down, boxes = drawing(page)
    ruled, used = ruled_tables(across, down, pieces)
    unruled = aligned_tables([p for p in pieces if not inside(p, ruled)])
    tables = ruled + unruled
    running_text = [p for p in pieces if not inside(p, tables)]
    count = columns(running_text)
    items = list_items(running_text)
    fields = form_fields(across, boxes, used, ruled, pieces)
    foot, raised = footnotes(pieces, body, page.get_size()[1])
    chars = [c.text for p in pieces for c in p.chars]
    letters, digits = sum(ch.isalpha() for ch in chars), sum(ch.isdigit() for ch in chars)
    share = digits / (letters + digits) if letters + digits else 0.0
    rows = ["  ".join(p.visual for p in row) for row in rows_of(pieces)]
    hebrew_rows = [r for r in rows if _HEBREW.search(r)]
    mixed = sum(bool(_LATIN_WORD.search(r)) for r in hebrew_rows)
    flags = {
        "table": bool(tables), "form": fields >= THRESHOLDS["form_fields"], "multi_column": count >= 2,
        "list": items >= THRESHOLDS["list_items"], "footnotes": foot >= 1 and raised >= 1,
        "small_text": body < THRESHOLDS["small_body_pt"] - .05,
        "digit_heavy": share >= THRESHOLDS["digit_share"],
        "mixed_direction": mixed >= THRESHOLDS["mixed_lines"],
    }
    return {**flags, "plain_prose": not any(flags.values()) and count == 1, "columns": count,
            "ruled_tables": len(ruled), "aligned_tables": len(unruled), "form_fields": fields, "list_items": items,
            "footnote_lines": foot, "raised_marks": raised, "body_pt": round(body, 1), "digit_share": round(share, 3),
            "rows": len(rows), "rows_hebrew_with_latin": mixed,
            "rows_hebrew_with_digits": sum(any(ch.isdigit() for ch in r) for r in hebrew_rows)}


def summarise(documents: list[dict]) -> dict:
    pages = [p for d in documents for p in d.get("pages", [])]
    read = [p for p in pages if "unreadable" not in p]
    return {"documents": len(documents), "documents_with_errors": sum("error" in d for d in documents),
            "pages": len(pages), "pages_read": len(read),
            "unreadable": dict(Counter(p["unreadable"] for p in pages if "unreadable" in p)),
            "pages_by_class": {k: sum(p[k] for p in read) for k in FLAGS + ("plain_prose",)},
            "pages_by_columns": dict(sorted(Counter(str(p["columns"]) for p in read).items()))}


def measure(pool_path, pdf_dir) -> dict:
    raw = Path(pool_path).read_bytes()
    pool = json.loads(raw)
    if not pool.get("receipt") or not pool.get("documents"):
        raise ValueError("the pool needs a receipt and documents")
    for entry in pool["documents"]:
        if not all(entry.get(k) for k in POOL_KEYS) or Path(entry["file"]).name != entry["file"]:
            raise ValueError("each document needs source_id, a plain file name, sha256 and its pages")
    documents = []
    for entry in pool["documents"]:
        data = (Path(pdf_dir) / entry["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"{entry['source_id']}: the file differs from its listed sha256")
        record = {"source_id": entry["source_id"], "sha256": entry["sha256"]}
        try:
            record["pages"] = []
            for number in sorted(set(entry["pages"])):
                with pdfium.PdfDocument(data) as doc:
                    if not 1 <= number <= len(doc):
                        raise IndexError("no such page")
                    record["pages"].append({"page": number, **page_structure(doc[number - 1])})
        except Exception as error:      # one bad file must not end the run; its message could hold file content
            record.update(pages=[], error=type(error).__name__)
        documents.append(record)
    here = Path(__file__).parent.parent
    code = {name: hashlib.sha256((here / name).read_bytes()).hexdigest()
            for name in ("pdf_page_structure/structure.py", "pdf_line_pairs/extract.py", "pdf_line_pairs/order.py")}
    return {"schema": SCHEMA, "pool": {"receipt": pool["receipt"], "sha256": hashlib.sha256(raw).hexdigest()},
            "code": code, "pypdfium2": str(pdfium.version.PYPDFIUM_INFO), "thresholds": THRESHOLDS,
            **summarise(documents), "per_document": documents}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pool", "pdf-dir", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    a = parser.parse_args(argv)
    result = measure(a.pool, a.pdf_dir)
    with a.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps({k: result[k] for k in ("documents", "documents_with_errors", "pages", "pages_read",
                                             "unreadable", "pages_by_class", "pages_by_columns")}))


if __name__ == "__main__":
    main()
