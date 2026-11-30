"""Which pages of a candidate pool would yield lines, asked BEFORE any page is drawn for printing.

python -m experiments.pdf_line_pairs.predraw --pool pool.json --pdf-dir DIR --reference-fonts DIR --out-dir DIR [--workers N]

It runs the same check as screen.py over each candidate document, on at most PAGE_CAP of its candidate pages, and
writes counts only: no line text, no rows, no images. A page is eligible for the draw when its document is not rejected
and the page has at least MIN_LINES accepted lines. Both numbers are constants here, fixed before any pool was run;
there is no option to change them.

It is not a screen of what will be printed. The verdicts rest on the examined pages only, so screen.py must still run
over the final clearance. A pool carries no licence fields and is not a clearance: nothing here can build a row.

Each document's result is written as it finishes, so a stopped run continues where it was. A result made by other code,
reference faces, constants or candidate pages stops the run; it is never silently reused or replaced.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from multiprocessing import get_context
from pathlib import Path

import pypdfium2 as pdfium

from . import build, glyphs

POOL = "pdf_line_pairs.predraw_pool.v1"
RESULT = "pdf_line_pairs.predraw.v1"
MIN_LINES = 5       # accepted lines a page needs to be eligible
PAGE_CAP = 30       # candidate pages examined per document; which ones is set by their hashes, not by their content


def load_pool(path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != POOL or not data.get("receipt") or not data.get("documents"):
        raise ValueError(f"expected a {POOL} file with a receipt and documents")
    ids, digests = set(), set()
    for entry in data["documents"]:
        if not all(entry.get(k) for k in ("source_id", "file", "sha256")):
            raise ValueError("a pool document needs source_id, file and sha256")
        if Path(entry["file"]).name != entry["file"] or Path(entry["source_id"]).name != entry["source_id"]:
            raise ValueError("source ids and file names must be plain names")
        if entry["source_id"] in ids or entry["sha256"] in digests:
            raise ValueError("a source id or a file is listed twice")
        ids.add(entry["source_id"])
        digests.add(entry["sha256"])
        pages = entry.get("pages")
        if pages is not None and (not pages or len(set(pages)) != len(pages)
                                  or not all(type(n) is int and n >= 1 for n in pages)):
            raise ValueError(f"{entry['source_id']}: candidate pages must be distinct page numbers from 1")
    return data


def chosen_pages(digest: str, candidates) -> list[int]:
    """At most PAGE_CAP of the candidate pages, in an order fixed by the file's hash and the page number."""
    ranked = sorted(candidates, key=lambda n: hashlib.sha256(f"predraw:{digest}:{n}".encode()).hexdigest())
    return sorted(ranked[:PAGE_CAP])


def _pins(reference_fonts) -> dict:
    pins = build.builder_pins(reference_fonts)
    pins.pop("commit")       # the code's own digests say what ran; a commit that changes none of them is no difference
    return {**pins, "predraw": {"min_lines": MIN_LINES, "page_cap": PAGE_CAP}}


def _document(job):
    entry, pdf_dir, reference_fonts, out_path, pins = job
    data = (Path(pdf_dir) / entry["file"]).read_bytes()
    if build.sha(data) != entry["sha256"]:
        raise ValueError(f"{entry['source_id']}: the file differs from its listed sha256")
    result = {"source_id": entry["source_id"], "sha256": entry["sha256"], "candidates": entry.get("pages"),
              "pins": pins}
    try:
        with pdfium.PdfDocument(data) as doc:
            count = len(doc)
        candidates = entry.get("pages") or range(1, count + 1)
        if max(candidates) > count:
            raise IndexError("a candidate page is past the end")
        chosen = chosen_pages(entry["sha256"], candidates)
        report, document = [], {}
        build.verified_lines(data, glyphs.references(str(reference_fonts)), set(range(1, count + 1)) - set(chosen),
                             None, Counter(), report, document)
        result.update(
            pages_in_file=count, pages_examined=chosen, verdict_scope=document["verdict_scope"],
            rejected=document["rejected"],
            failed_pairs=[{k: p[k] for k in ("font", "char", "uses", "margin", "score")}
                          for p in document["pairs_failed"]],
            pages=[{"page": p["page"], "lines_found": p["lines_found"], "lines_accepted": p["lines_kept"],
                    **({"refused": p["refused"]} if "refused" in p else {}), "drops": dict(+p["drops"])}
                   for p in report if p["page"] in chosen])
    except Exception as error:      # one unreadable file must not end the run; its message could hold file content
        result["error"] = type(error).__name__
    partial = out_path.with_suffix(".partial")
    partial.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    partial.replace(out_path)
    return entry["source_id"]


def summarise(results: list[dict]) -> dict:
    eligible, excluded, by_font = {}, Counter(), Counter()
    short = 0
    for r in results:
        if "error" in r:
            excluded["error"] += 1
            continue
        if r["rejected"]:
            excluded.update(["+".join(r["rejected"])])
            if "glyph_disagrees_with_layer" in r["rejected"]:
                by_font.update({p["font"].split("+")[-1] for p in r["failed_pairs"] if p["uses"] >= glyphs.SURE_USES})
            continue
        pages = [p["page"] for p in r["pages"] if p["lines_accepted"] >= MIN_LINES]
        short += len(r["pages"]) - len(pages)
        if pages:
            eligible[r["source_id"]] = pages
        else:
            excluded["no_eligible_page"] += 1
    return {"documents": len(results), "documents_eligible": len(eligible),
            "pages_examined": sum(len(r.get("pages_examined", [])) for r in results),
            "pages_eligible": sum(map(len, eligible.values())),
            "pages_of_unrejected_documents_below_min_lines": short,
            "documents_excluded": dict(excluded), "rejected_documents_by_failing_font": dict(by_font),
            "eligible_pages": eligible}


def predraw(pool_path, pdf_dir, reference_fonts, out_dir, workers=1) -> dict:
    pool = load_pool(pool_path)
    pins = _pins(reference_fonts)
    per_document = Path(out_dir) / "documents"
    per_document.mkdir(parents=True, exist_ok=True)
    jobs, paths = [], []
    for entry in pool["documents"]:
        path = per_document / f"{entry['source_id']}.json"
        paths.append(path)
        if not path.exists():
            jobs.append((entry, str(pdf_dir), str(reference_fonts), path, pins))
            continue
        old = json.loads(path.read_text(encoding="utf-8"))
        if (old["pins"], old["sha256"], old["candidates"]) != (pins, entry["sha256"], entry.get("pages")):
            raise ValueError(f"{entry['source_id']}: an earlier result was made differently; use a new --out-dir")
    if workers > 1:
        with get_context("spawn").Pool(workers) as processes:
            for _ in processes.imap_unordered(_document, jobs):
                pass
    else:
        for job in jobs:
            _document(job)
    summary = {"schema": RESULT, "pool": {"receipt": pool["receipt"], "sha256": build.sha(Path(pool_path).read_bytes())},
               "builder": build.builder_pins(reference_fonts), "min_lines": MIN_LINES, "page_cap": PAGE_CAP,
               **summarise([json.loads(p.read_text(encoding="utf-8")) for p in paths])}
    (Path(out_dir) / "predraw.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("pool", "pdf-dir", "reference-fonts", "out-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--workers", type=int, default=1)
    a = parser.parse_args(argv)
    summary = predraw(a.pool, a.pdf_dir, a.reference_fonts, a.out_dir, a.workers)
    print(json.dumps({k: v for k, v in summary.items() if k not in ("eligible_pages", "builder")}))


if __name__ == "__main__":
    main()
