"""How full is the page, in two directions? Measured on the text and vector layers alone.

python -m experiments.pdf_page_structure.fill --pool pool.json --pdf-dir DIR --out fill.json

One measure for two uses: ranking pages of one class (page_fill with no area; no page is passed or failed), and the
gate on made documents (gate_document, with the template's declared margins): every page needs V >= GATE and
H >= GATE, and one page below, or one that can't be read, rejects the whole document. Nothing is rendered and no model
or recognizer is involved. The output is numbers only.

The text area is the one the caller declares or, with none, the page's visible box inset by the same share of its width
and height on every side: never the content's own extent. Content is clipped to it:
- the boxes of text lines that hold a letter or a digit;
- a ruled table's cell, or a stroked box, that holds such text and is no taller than a few lines. It counts at its full
  width only if it is no wider than FIELD_SHARE of the text area; a wider one counts only through its text and blanks;
- a blank rule with a label beside it, over its own length. A box's edge or a grid line is not a blank: a rule that a
  vertical rule meets or crosses anywhere, or that has a twin with the same ends close above or below, is left out.
Nothing else fills: no frames, other rules, shading, empty boxes or empty cells, and no bare underscores or dots.

Gaps are bridged only between two pieces of content, never between content and the edge of the text area.
- V: the height covered by content's vertical spans, after bridging gaps up to LINE_GAP body sizes, over the area's.
- H: over the heights V covers, the share of the area's width under content at each height, after bridging gaps there
  up to the smaller of ACROSS_GAP body sizes and ACROSS_SHARE of the width; a height covered only by a vertical bridge
  takes the lower of its two neighbours; averaged by height.
- F = V x H.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import pypdfium2 as pdfium

from experiments.pdf_line_pairs import extract

from . import structure

SCHEMA = "pdf_page_structure.fill.v2"
# fixed on made-up pages
CONSTANTS = {
    "inset": .08,           # with no declared area: this share of the visible box's width and height off every side
    "line_up": .75, "line_down": .25,     # a text line's box above and below its baseline, in its type size
    "line_gap": .80,        # LINE_GAP, in body sizes (vertical bridge)
    "across_gap": 3.0,      # ACROSS_GAP, in body sizes (word gaps and column gutters)
    "across_share": .10,    # ACROSS_SHARE of the text area's width: the horizontal bridge is never more than this
    "cell_lines": 4.0,      # a taller cell or box than this many body sizes x 1.2 counts only through its text
    "field_share": .35,     # FIELD_SHARE: a wider cell or box counts only through its text and blanks
    "twin_pt": 8.0,         # two rules with the same ends this close are the two edges of a shallow box, not blanks
}
GATE = .80                  # made documents only: the least V, and the least H, any page may have


def part_of_a_shape(rule, across, down):
    """Is this horizontal rule a box's edge or a grid line rather than a line on its own?"""
    y, x0, x1 = rule
    if any(x0 - 2 <= x <= x1 + 2 and y0 - 2 <= y <= y1 + 2 for x, y0, y1 in down):
        return True
    # a box too shallow for its sides to be read as rules still has two edges with the same ends
    return any(0 < abs(other - y) <= CONSTANTS["twin_pt"] and abs(a - x0) <= 2 and abs(b - x1) <= 2
               for other, a, b in across)


def labelled_blanks(across, down, used, tables, pieces):
    """Rules to write on: lines on their own, beside a label on its baseline, under no text, outside tables."""
    for y, x0, x1 in across:
        if ("h", (y, x0, x1)) in used or not 25 <= x1 - x0 <= 400 or part_of_a_shape((y, x0, x1), across, down):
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


def filled_boxes(boxes, tables, pieces, body):
    """Stroked boxes outside tables that hold text, if no taller than a few lines."""
    limit = CONSTANTS["cell_lines"] * 1.2 * body
    for box in boxes:
        x0, y0, x1, y1 = box
        if y1 - y0 > limit or any(t[0] - 1 <= (x0 + x1) / 2 <= t[2] + 1 and t[1] - 1 <= (y0 + y1) / 2 <= t[3] + 1
                                  for t in tables):
            continue
        if any(p.letters and structure.inside(p, [box]) and p.box[0] >= x0 - 2 and p.box[2] <= x1 + 2 for p in pieces):
            yield box


def _width(spans, bridge):
    """The length of the union of x spans, with gaps between them up to `bridge` filled."""
    total, start, end = 0.0, None, None
    for a, b in sorted(spans):
        if end is None or a > end + bridge:
            total += 0.0 if end is None else end - start
            start, end = a, b
        else:
            end = max(end, b)
    return total + (0.0 if end is None else end - start)


def _down(value):
    """Six decimals, never rounded up: a figure must not be lifted into a higher band."""
    return math.floor(value * 1e6 + 1e-6) / 1e6


def measure_boxes(items, area, line_gap, across_gap) -> dict:
    """items and area are (left, bottom, right, top); the gaps are in points. Exact: no sampling grid."""
    left, bottom, right, top = area
    across = min(across_gap, CONSTANTS["across_share"] * (right - left))
    clipped = [(max(a, left), max(b, bottom), min(c, right), min(d, top)) for a, b, c, d in items]
    clipped = [i for i in clipped if i[2] > i[0] and i[3] > i[1]]
    edges = sorted({y for i in clipped for y in (i[1], i[3])})
    slabs = []                                      # (low, high, share of the width) for every covered slab
    for low, high in zip(edges, edges[1:]):
        middle = (low + high) / 2
        spans = [(i[0], i[2]) for i in clipped if i[1] <= middle <= i[3]]
        if spans and high - low > 1e-9:
            slabs.append((low, high, _width(spans, across) / (right - left)))
    bridges = [(a[1], b[0], min(a[2], b[2])) for a, b in zip(slabs, slabs[1:])
               if 1e-9 < b[0] - a[1] <= line_gap + 1e-9]
    covered = sum(high - low for low, high, _ in slabs + bridges)
    vertical = covered / (top - bottom)
    horizontal = sum((high - low) * share for low, high, share in slabs + bridges) / covered if covered else 0.0
    return {"V": _down(vertical), "H": _down(horizontal), "F": _down(vertical * horizontal)}


def text_area(page):
    """The visible box inset on every side."""
    media, crop = page.get_mediabox(), page.get_cropbox()
    left, bottom = max(media[0], crop[0]), max(media[1], crop[1])
    right, top = min(media[2], crop[2]), min(media[3], crop[3])
    dx, dy = CONSTANTS["inset"] * (right - left), CONSTANTS["inset"] * (top - bottom)
    return left + dx, bottom + dy, right - dx, top - dy


def page_fill(page, area=None, blank_share=False) -> dict:
    """V, H and F of one page over `area` (left, bottom, right, top in points), or over text_area(page). With
    `blank_share`, also the part of the covered width (F, the area under content) that is there because of blank rules:
    (F - F without them) / F."""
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
    across, down, boxes = structure.drawing(page)
    tables, used = structure.ruled_tables(across, down, pieces)
    area = tuple(area) if area else text_area(page)
    items = [(p.box[0], p.base - CONSTANTS["line_down"] * p.em, p.box[2], p.base + CONSTANTS["line_up"] * p.em)
             for p in pieces if p.letters]
    widest = CONSTANTS["field_share"] * (area[2] - area[0])
    fields = list(filled_cells(across, down, tables, used, pieces, body)) + list(filled_boxes(boxes, tables, pieces, body))
    items += [f for f in fields if f[2] - f[0] <= widest]
    gaps = CONSTANTS["line_gap"] * body, CONSTANTS["across_gap"] * body
    blanks = list(labelled_blanks(across, down, used, tables, pieces))
    figures = measure_boxes(items + blanks, area, *gaps)
    if blank_share:
        without = measure_boxes(items, area, *gaps)["F"]
        figures["blank_share"] = _down(max(0.0, figures["F"] - without) / figures["F"]) if figures["F"] else 0.0
    return figures


def gate_document(data: bytes, areas) -> dict:
    """The made-document gate. `areas` is the template's declared text area (left, bottom, right, top in points), one
    for every page or a list with one per page; there is no default. Returns each page's figures, the lowest V and H,
    `rejected`, and the share of the covered width that comes from blank rules, per page and for the document (over
    the pages that could be read). That share is for the report; it decides nothing."""
    if not areas:
        raise ValueError("the gate needs the template's declared text area")
    with pdfium.PdfDocument(data) as doc:
        count = len(doc)
    per_page = list(areas) if isinstance(areas[0], (list, tuple)) else [areas] * count
    if len(per_page) != count or not all(len(a) == 4 and a[2] > a[0] and a[3] > a[1] for a in per_page):
        raise ValueError("one declared area (left, bottom, right, top) is needed for every page")
    pages = []
    for number, area in enumerate(per_page, 1):
        with pdfium.PdfDocument(data) as doc:
            figures = page_fill(doc[number - 1], area, blank_share=True)
        passes = "unreadable" not in figures and figures["V"] >= GATE and figures["H"] >= GATE
        pages.append({"page": number, **figures, "passes": passes})
    read = [p for p in pages if "unreadable" not in p]
    # each page's share, weighted by what it covers of its own area
    covered = sum(p["F"] for p in read)
    from_blanks = _down(sum(p["F"] * p["blank_share"] for p in read) / covered) if covered else 0.0
    return {"gate": GATE, "pages": pages, "rejected": not pages or not all(p["passes"] for p in pages),
            "blank_share": from_blanks,
            "lowest_V": min((p["V"] for p in read), default=None), "lowest_H": min((p["H"] for p in read), default=None)}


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
