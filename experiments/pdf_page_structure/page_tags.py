"""structure.py's and fill.py's results, written as the page list a draw script reads. Nothing is judged here: class
names are changed and each page's fill figures V, H and F are passed on.

python -m experiments.pdf_page_structure.page_tags --structure structure.json --fill fill.json \
    --frame frame.json --out tags.json

The frame (`{"documents": [{"sha256", "pages"}]}`) lists the pages to hand over. Every frame page comes out exactly
once. A frame page that wasn't measured (for its classes and its fill) or couldn't be read stops the run: an empty tag list means plain, so it must
never stand for a page nothing is known about. Measured pages outside the frame are left out.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

SCHEMA = "pctrain1.page_tags.v1"
NAMES = {"table": "table", "form": "form", "list": "list", "footnotes": "footnotes", "multi_column": "columns",
         "mixed_direction": "mixed_direction", "digit_heavy": "digits", "small_text": "small_text"}


def page_tags(structure: dict, fill: dict, frame: dict) -> dict:
    code = structure["code"]
    if any(fill["code"].get(name) != digest for name, digest in code.items()):
        raise ValueError("the fill and the classes were not measured with the same code")
    filled = {}
    for page in fill["pages"]:
        key = (page["sha256"], page["page"])
        if key in filled:
            raise ValueError("a page's fill was measured twice")
        filled[key] = page
    measured = {}
    for document in structure["per_document"]:
        for page in document["pages"]:
            key = (document["sha256"], page["page"])
            if key in measured:
                raise ValueError("a page was measured twice")
            measured[key] = page
    wanted = [(d["sha256"], n) for d in frame["documents"] for n in d["pages"]]
    if len(wanted) != len(set(wanted)) or not wanted:
        raise ValueError("the frame is empty or names a page twice")
    out = []
    for sha, number in sorted(wanted):
        page = measured.get((sha, number))
        if page is None or "unreadable" in page:
            raise ValueError(f"frame page not measured or unreadable: {sha[:12]} page {number}")
        tags = [new for old, new in NAMES.items() if page[old]]
        if bool(tags) == bool(page["plain_prose"]):
            raise ValueError(f"plain and the other classes disagree: {sha[:12]} page {number}")
        amounts = {k: filled.get((sha, number), {}).get(k) for k in ("V", "H", "F")}
        if not all(type(v) in (int, float) and 0 <= v <= 1 for v in amounts.values()):
            raise ValueError(f"no fill figures for a frame page: {sha[:12]} page {number}")
        out.append({"sha256": sha, "page": number, "tags": tags, **amounts})
    return {"schema": SCHEMA, "tagger_sha256": code["pdf_page_structure/structure.py"],
            "fill_sha256": fill["code"]["pdf_page_structure/fill.py"], "pages": out}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("structure", "fill", "frame", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    a = parser.parse_args(argv)
    result = page_tags(json.loads(a.structure.read_text()), json.loads(a.fill.read_text()),
                       json.loads(a.frame.read_text()))
    with a.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps({"pages": len(result["pages"]),
                      "by_tag": dict(Counter(t for p in result["pages"] for t in p["tags"] or ["plain"]))}))


if __name__ == "__main__":
    main()
