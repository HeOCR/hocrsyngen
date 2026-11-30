"""How full is the page, in two directions? Measured on the text and vector layers alone.

python -m experiments.pdf_page_structure.fill --pool pool.json --pdf-dir DIR --out fill.json

For comparing pages with each other (say, within one structure class). It rejects nothing and sets no pass mark.
Nothing is rendered and no model or recognizer is involved. The output is numbers only.

The text box is the page less a fixed share on each side: it never comes from where the content happens to reach.
What fills it: pieces of text holding a letter or a digit; a ruled table's cell that holds such text and is no taller
than a few lines; and a blank rule with a label beside it. Page frames, other rules, shading, empty boxes and empty
cells fill nothing, and neither does a run of underscores or dots with no letter or digit.

- vertical: the share of the box's height that content covers. A gap between content no taller than LINE_GAP body sizes
  counts as covered; a taller gap counts as empty, all of it.
- horizontal: over the covered height, the mean share of the box's width that the content's x spans cover.
- combined: vertical x horizontal, the share of the box under content bands.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import pypdfium2 as pdfium

from experiments.pdf_line_pairs import extract

from . import structure

SCHEMA = "pdf_page_structure.fill.v1"
# fixed on made-up pages
CONSTANTS = {
    "margin_x": .10, "margin_y": .08,     # the text box: this share of the page is left out on each side
    "line_up": .75, "line_down": .25,     # a line of text covers this much of its type size above and below its baseline
    "line_gap": .80,                      # LINE_GAP: gaps up to this many body sizes are ordinary line gaps
    "cell_lines": 4.0,                    # a taller cell than this many body sizes x 1.2 counts only for its text
    "row_pt": .5,                         # measuring step
}


def labelled_blanks(across, used, tables, pieces):
    """Rules to write on: beside a label on its baseline, under no text, outside tables (the form rule's own test)."""
    for y, x0, x1 in across:
        if ("h", (y, x0, x1)) in used or not 25 <= x1 - x0 <= 400:
            continue
        if any(b[0] - 1 <= (x0 + x1) / 2 <= b[2] + 1 and b[1] - 1 <= y <= b[3] + 1 for b in tables):
            continue
        over = sum(max(0, min(x1, p.box[2]) - max(x0, p.box[0])) for p in pieces if y - 2 < p.middle[1] < y + 9)
        if over > .2 * (x1 - x0):
            continue
        for p in pieces:
            if p.letters and y - 2 <= p.base <= y + 6 and max(p.box[0] - x1, x0 - p.box[2]) <= 25 \
                    and min(x1, p.box[2]) - max(x0, p.box[0]) <= .2 * (x1 - x0):
                yield x0, p.base - CONSTANTS["line_down"] * p.em, x1, p.base + CONSTANTS["line_up"] * p.em
                break


def filled_cells(across, down, tables, used, pieces, body):
    """The cells of ruled tables that hold text, if no taller than a few lines."""
    limit = CONSTANTS["cell_lines"] * 1.2 * body
    ys = [r for k, r in used if k == "h"]
    xs = [r for k, r in used if k == "v"]
    for p in pieces:
        if not p.letters or not structure.inside(p, tables):
            continue
        x, y = p.middle
        below = [r[0] for r in ys if r[0] < y and r[1] - 2 <= x <= r[2] + 2]
        above = [r[0] for r in ys if r[0] > y and r[1] - 2 <= x <= r[2] + 2]
        left = [r[0] for r in xs if r[0] < x and r[1] - 2 <= y <= r[2] + 2]
        right = [r[0] for r in xs if r[0] > x and r[1] - 2 <= y <= r[2] + 2]
        if below and above and left and right and min(above) - max(below) <= limit:
            yield max(left), max(below), min(right), min(above)


def _union(spans):
    total, end = 0.0, None
    for a, b in sorted(spans):
        if end is None or a > end:
            total, end = total + b - a, b
        elif b > end:
            total, end = total + b - end, b
    return total


def measure_boxes(items, box, gap) -> dict:
    """items and box are (left, bottom, right, top); gap is in points."""
    step = CONSTANTS["row_pt"]
    left, bottom, right, top = box
    count = max(1, round((top - bottom) / step))
    height = (top - bottom) / count
    rows = [[] for _ in range(count)]
    for x0, y0, x1, y1 in items:
        x0, x1 = max(x0, left), min(x1, right)
        if x1 <= x0:
            continue
        for i in range(max(0, int((y0 - bottom) / height)), min(count, int((y1 - bottom) / height) + 1)):
            if y0 <= bottom + (i + .5) * height <= y1:
                rows[i].append((x0, x1))
    covered = [i for i, spans in enumerate(rows) if spans]
    for a, b in zip(covered, covered[1:]):
        if b - a > 1 and (b - a - 1) * height <= gap + 1e-9:
            between = rows[a] + rows[b]
            for i in range(a + 1, b):
                rows[i] = between
    filled = [spans for spans in rows if spans]
    vertical = len(filled) / count
    horizontal = sum(map(_union, filled)) / (len(filled) * (right - left)) if filled else 0.0
    return {"vertical": round(vertical, 3), "horizontal": round(horizontal, 3),
            "combined": round(vertical * horizontal, 3)}


def page_fill(page) -> dict:
    refusal = extract.page_refusal(page)
    if refusal:
        return {"unreadable": refusal}
    pieces = [structure.Piece(line) for line in extract.page_lines(page)]
    if not pieces:
        return {"unreadable": "no_text"}
    weights = sorted((p.em, p.letters) for p in pieces if p.letters)
    half, running, body = sum(w for _, w in weights) / 2, 0, weights[-1][0] if weights else 0.0
    for em, w in weights:
        running += w
        if running >= half:
            body = em
            break
    across, down, _ = structure.drawing(page)
    tables, used = structure.ruled_tables(across, down, pieces)
    items = [(p.box[0], p.base - CONSTANTS["line_down"] * p.em, p.box[2], p.base + CONSTANTS["line_up"] * p.em)
             for p in pieces if p.letters]
    items += filled_cells(across, down, tables, used, pieces, body)
    items += labelled_blanks(across, used, tables, pieces)
    width, high = page.get_size()
    box = (CONSTANTS["margin_x"] * width, CONSTANTS["margin_y"] * high,
           (1 - CONSTANTS["margin_x"]) * width, (1 - CONSTANTS["margin_y"]) * high)
    return measure_boxes(items, box, CONSTANTS["line_gap"] * body)


def measure(pool_path, pdf_dir) -> dict:
    raw = Path(pool_path).read_bytes()
    pool = json.loads(raw)
    if not pool.get("receipt") or not pool.get("documents"):
        raise ValueError("the pool needs a receipt and documents")
    for entry in pool["documents"]:
        if not all(entry.get(k) for k in structure.POOL_KEYS) or Path(entry["file"]).name != entry["file"]:
            raise ValueError("each document needs source_id, a plain file name, sha256 and its pages")
    pages, errors = [], []
    for entry in pool["documents"]:
        data = (Path(pdf_dir) / entry["file"]).read_bytes()
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError(f"{entry['source_id']}: the file differs from its listed sha256")
        try:
            found = []
            for number in sorted(set(entry["pages"])):
                with pdfium.PdfDocument(data) as doc:
                    if not 1 <= number <= len(doc):
                        raise IndexError("no such page")
                    found.append({"sha256": entry["sha256"], "page": number, **page_fill(doc[number - 1])})
            pages += found
        except Exception as error:      # its message could hold file content
            errors.append({"sha256": entry["sha256"], "error": type(error).__name__})
    here = Path(__file__).parent.parent
    code = {name: hashlib.sha256((here / name).read_bytes()).hexdigest()
            for name in ("pdf_page_structure/fill.py", "pdf_page_structure/structure.py",
                         "pdf_line_pairs/extract.py", "pdf_line_pairs/order.py")}
    return {"schema": SCHEMA, "pool": {"receipt": pool["receipt"], "sha256": hashlib.sha256(raw).hexdigest()},
            "code": code, "constants": CONSTANTS, "errors": errors, "pages": pages}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pool", "pdf-dir", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    a = parser.parse_args(argv)
    result = measure(a.pool, a.pdf_dir)
    with a.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps({"pages": len(result["pages"]), "documents_with_errors": len(result["errors"]),
                      "unreadable": sum("unreadable" in p for p in result["pages"])}))


if __name__ == "__main__":
    main()
