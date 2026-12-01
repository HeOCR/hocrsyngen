"""Which source pages would yield any line? Run before printing, so that no page is printed that the render check will
refuse (a rotated page, no text, a page-sized image, a rejected document, no accepted line).

python -m experiments.pdf_line_pairs.screen --clearance clearance.json --pdf-dir DIR --reference-fonts DIR --out screen.json

It makes the same whole-document check as real.py and writes counts only: no line text.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from . import build, glyphs


def screen(clearance_path, pdf_dir, reference_fonts) -> dict:
    clearance = build.load_clearance(clearance_path)
    refs = glyphs.references(str(reference_fonts))
    sources, documents = {}, {}
    for entry in clearance["files"]:
        data = (Path(pdf_dir) / entry["file"]).read_bytes()
        if build.sha(data) != entry["sha256"]:
            raise ValueError(f"{entry['source_id']}: the file differs from its cleared sha256")
        pages, document = [], documents.setdefault(entry["source_id"], {})
        build.verified_lines(data, refs, set(entry.get("pages_excluded", [])), None, Counter(), pages, document,
                             glyph_scope=clearance.get("glyph_scope", "file"))
        sources[entry["source_id"]] = {
            "sha256": entry["sha256"], "rejected": document.get("rejected", []),
            "glyph_scope": document["glyph_scope"], "font_families_dropped": document["font_families_dropped"],
            **{k: document[k] for k in ("verdict_scope", "pages_in_file", "pages_examined_count", "pages_examined")},
            "pages": [{"page": p["page"], "lines_found": p["lines_found"], "lines_accepted": p["lines_kept"],
                       **({"refused": p["refused"]} if "refused" in p else {}), "drops": dict(+p["drops"])}
                      for p in pages]}
    every = [p for s in sources.values() for p in s["pages"]]
    return {"schema": "pdf_line_pairs.screen.v1", "builder": build.builder_pins(reference_fonts),
            "clearance": {"receipt": clearance["receipt"], "sha256": build.sha(Path(clearance_path).read_bytes())},
            "totals": {"sources": len(sources), "pages": len(every),
                       "pages_with_lines": sum(p["lines_accepted"] > 0 for p in every),
                       "lines_accepted": sum(p["lines_accepted"] for p in every)},
            "character_map_check": build.character_map_report(documents), "sources": sources}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("clearance", "pdf-dir", "reference-fonts", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    a = parser.parse_args(argv)
    result = screen(a.clearance, a.pdf_dir, a.reference_fonts)
    with a.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=1)
    print(json.dumps(result["totals"]))


if __name__ == "__main__":
    main()
