"""Cleared born-digital PDFs -> captured line pairs in htext's line-pair row layout. See README.md.

python -m experiments.pdf_line_pairs.build --clearance clearance.json --pdf-dir DIR --out OUT --reference-fonts DIR
    [--calibration phone.json] [--variants a,b] [--max-pages N] [--tags tags.json]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import subprocess
from collections import Counter
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pypdfium2 as pdfium
from PIL import Image

from . import capture, extract, glyphs, verify

CLEARANCE = "pdf_line_pairs.clearance.v1"
PUBLIC_IMAGE = {"pd_il", "cc0", "cc_by", "cc_by_sa"}
INTERNAL_IMAGE = {"pd_us_only", "unclear", "il_s6"}
TEXT_LICENCES = {"PD", "CC0", "CC-BY", "CC-BY-SA", "IL-S6"}
PUBLIC_TEXT = {"PD", "CC0", "CC-BY", "CC-BY-SA"}
SHARD_ROWS = 20_000


_TEXT = ("id", "text", "ocr_text", "source_id", "scan_url", "scan_digest", "transcription_id", "transcription_sha256",
         "source_pdf_sha256", "source_url", "capture", "image_sha256", "image_licence_basis", "text_licence",
         "privacy_gate", "variant", "capture_params")
ROW_SCHEMA = pa.schema([pa.field(n, pa.string()) for n in _TEXT] + [
    pa.field("image", pa.struct([("bytes", pa.binary()), ("path", pa.string())])), pa.field("cer_nomarks", pa.float64()),
    pa.field("bbox", pa.list_(pa.int64())), pa.field("scan_page", pa.int64()), pa.field("tags", pa.list_(pa.string()))])


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# "file": a sure glyph failure rejects the whole document. "family": it rejects the failing font's family instead.
GLYPH_SCOPES = ("file", "family")


def load_clearance(path: Path) -> dict:
    """The list of cleared files. Nothing outside it is opened; NC, ND and unknown licences are refused."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != CLEARANCE or not data.get("receipt") or not data.get("files"):
        raise ValueError(f"expected a {CLEARANCE} file with a receipt and files")
    if data.get("glyph_scope", "file") not in GLYPH_SCOPES:
        raise ValueError(f"glyph_scope must be one of {GLYPH_SCOPES}")
    if data.get("glyph_scope") == "family" and (not data.get("glyph_scope_receipt")
                                                or any(e.get("pages_excluded") for e in data["files"])):
        raise ValueError("the family glyph scope needs its own receipt, and files with no page left out: pages that "
                         "must not be used are removed from the file before it gets here")
    seen = set()
    for entry in data["files"]:
        for key in ("file", "sha256", "source_id", "url", "image_licence_basis", "text_licence"):
            if not entry.get(key):
                raise ValueError(f"a cleared file lacks {key}")
        if entry["image_licence_basis"] not in PUBLIC_IMAGE | INTERNAL_IMAGE:
            raise ValueError(f"image licence basis not accepted: {entry['image_licence_basis']}")
        if entry["text_licence"] not in TEXT_LICENCES:
            raise ValueError(f"text licence not accepted: {entry['text_licence']}")
        if entry["source_id"] in seen or Path(entry["file"]).name != entry["file"]:
            raise ValueError("source ids must be unique and file names must be plain names")
        seen.add(entry["source_id"])
    return data


def character_map_report(documents: dict) -> dict:
    """What the glyph-shape check cost: documents rejected and lines dropped by it, with the failing fonts' names."""
    rejected = {k: sorted({p["font"] for p in d.get("pairs_failed", [])}) for k, d in documents.items()
                if "glyph_disagrees_with_layer" in d.get("rejected", [])}
    dropped = sum(d.get("glyph_check_lines_dropped", 0) for d in documents.values())
    candidates = sum(d.get("lines_after_geometry", 0) for d in documents.values())
    by_font = sum((Counter(d.get("glyph_check_lines_dropped_by_font", {})) for d in documents.values()), Counter())
    return {"documents": len(documents), "documents_rejected": len(rejected), "rejected_documents_fonts": rejected,
            "lines_reaching_the_check": candidates, "lines_dropped": dropped,
            "share_dropped": round(dropped / candidates, 4) if candidates else None,
            "lines_dropped_by_font": dict(by_font), "punctuation_checked": False,
            "font_families_dropped": {k: d["font_families_dropped"] for k, d in documents.items()
                                      if d.get("font_families_dropped")},
            # not part of lines_dropped above, which counts lines with a failing glyph of their own
            "lines_dropped_only_by_family": sum(d.get("glyph_family_lines_dropped", 0) for d in documents.values())}


def builder_pins(reference_fonts) -> dict:
    here = Path(__file__).parent
    commit = subprocess.run(["git", "-C", str(here), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {"commit": commit, "code": {p.name: sha(p.read_bytes()) for p in sorted(here.glob("*.py"))},
            "ocr_model_or_learned_recognizer": None,
            "character_map_check": "glyph-shape template comparison on the source render only",
            "reference_fonts": {p.name: sha(p.read_bytes()) for p in glyphs.reference_files(reference_fonts)},
            "thresholds": {"glyph_margin": glyphs.MARGIN, "glyph_floor": glyphs.FLOOR,
                           "glyph_sure_uses": glyphs.SURE_USES, "final_error_share": verify.FINAL_ERROR_SHARE,
                           "other_ink_px": verify.OTHER_INK_PX, "split_em": extract.SPLIT_EM,
                           "space_em": extract.SPACE_EM}}


def page_image(pdf: bytes, number: int):
    """The clean render of one page (numbered from 1), the same picture the checks saw."""
    return Image.fromarray(verify.render_pair(pdf, number - 1)[0].astype("uint8"))


GLYPH_MODES = ("drop", "flag")


def verified_lines(pdf: bytes, refs, excluded, max_pages, stats: Counter, pages_report: list, document: dict,
                   keep_images=frozenset(), glyph_scope="file", glyph_mode="drop"):
    """[(page number, clean render or None, [(line, pixel box)])] after every check, with no lines when the document is
    rejected. A render is returned only for the page numbers in `keep_images`: a page is about 26 MB, so no other
    render outlives its own page.

    glyph_scope "family" needs every page of the file, since the file is the group that shares the verdicts. A failure
    at any level counts with a single use (the group may be what is left of a larger file, so uses can't be counted on),
    each page is also judged by itself, and instead of the document, the failing font's whole family is dropped from
    every page. It keeps lines that the "file" scope refuses, a wrong punctuation mark among them.

    glyph_mode "flag" (for our own renders, whose text is known) keeps every line the glyph check would have refused, at
    any level, and tags it: line.glyph_flags is a list of "pair", "family", "instance" and "file". Nothing else changes:
    a document the final-letter check rejects is still rejected. The default, "drop", is the behaviour before this mode."""
    if glyph_mode not in GLYPH_MODES:
        raise ValueError(f"glyph_mode must be one of {GLYPH_MODES}")
    if glyph_scope not in GLYPH_SCOPES:
        raise ValueError(f"glyph_scope must be one of {GLYPH_SCOPES}")
    if glyph_scope == "family" and (excluded or max_pages is not None):
        raise ValueError("the family glyph scope takes the whole file: no page left out and no page limit")
    with pdfium.PdfDocument(pdf) as doc:
        count = len(doc)
    samples, staged = glyphs.Samples(), []
    checks = glyphs.FontChecks(refs, pages_alone=glyph_scope == "family")
    odd = set()                         # kept lines with a glyph that fails on its own, by id()
    for number in range(count if max_pages is None else min(count, max_pages)):
        report = {"page": number + 1, "lines_found": 0, "lines_kept": 0, "drops": Counter()}
        pages_report.append(report)
        if number + 1 in excluded:
            report["refused"] = "excluded_page"
            continue
        with pdfium.PdfDocument(pdf) as doc:
            refusal = extract.page_refusal(doc[number])
            lines = [] if refusal else extract.page_lines(doc[number])
        if refusal:
            report["refused"] = refusal
            continue
        report["lines_found"] = len(lines)
        full, bare, to_pixel = verify.render_pair(pdf, number)
        changed = np.abs(full - bare).max(axis=2) > verify.CHANGE
        kept = []
        for i, line in enumerate(lines):
            reason, box = line.reason, None
            if reason is None:
                box, reason = verify.geometry_check(line, lines[:i] + lines[i + 1:], full, bare, to_pixel)
            if reason:
                report["drops"][reason] += 1
                continue
            kept.append((line, box))
            for char in line.ink:
                if char.text in glyphs.ALPHABET:
                    shape = verify.glyph_shape(char, changed, to_pixel)
                    if shape is not None:
                        samples.add((char.font, char.text), shape)
                        checks.add(number + 1, char, shape)
                    if glyphs.instance_fails(refs, char.text, shape):
                        odd.add(id(line))
        image = Image.fromarray(full.astype("uint8")) if number + 1 in keep_images else None
        checks.end_page(number + 1)
        staged.append((number + 1, image, kept, report))
        del full, bare, changed
    verdicts = glyphs.pair_verdicts(samples, refs)
    failed = {pair: v for pair, v in verdicts.items() if v["fails"]}
    wrong, words = verify.final_letter_errors(line.text for _, _, kept, _ in staged for line, _ in kept)
    reasons = []
    checks.finish()
    dropped_families, file_flag = set(), False
    if glyph_scope == "family":
        dropped_families = {glyphs.family(name) for name in {font for font, _ in failed} | checks.failing_names()}
    elif any(v["uses"] >= glyphs.SURE_USES for v in failed.values()) or checks.sure():
        if glyph_mode == "flag":
            file_flag = True
        else:
            reasons.append("glyph_disagrees_with_layer")
    if verify.finals_fail(wrong, words):
        reasons.append("final_letters_misplaced")
    before = sum(len(kept) for _, _, kept, _ in staged)
    def failing(number, line):
        """The names of the fonts for which a character of this line failed, at any level."""
        return sorted({c.font for c in line.ink if (c.font, c.text) in failed or checks.failed(number, c)})

    every_failing = sorted({f for f, _ in failed} | checks.failing_names())
    by_font = Counter()
    for number, _, kept, _ in staged:
        for line, _ in kept:
            if "glyph_disagrees_with_layer" in reasons or (file_flag and not reasons):
                by_font.update([",".join(every_failing)])
            elif not reasons and failing(number, line):
                by_font.update([",".join(failing(number, line))])
    examined = [r["page"] for r in pages_report if r.get("refused") != "excluded_page"]
    # the scope of the document verdicts: they rest on these pages' evidence and no other
    document.update(pages_in_file=count, pages_examined=examined, pages_examined_count=len(examined),
                    verdict_scope="every_page" if len(examined) == count else "listed_pages_only",
                    glyph_scope=glyph_scope, font_families_dropped=sorted(dropped_families),
                    glyph_family_lines_dropped=0)                # lines only the family drop refused, counted below
    document.update(glyph_check_lines_dropped=sum(by_font.values()), glyph_check_lines_dropped_by_font=dict(by_font),
                    pairs_tested=len(verdicts), pairs_failed=[{"font": f, "char": c, **v} for (f, c), v in failed.items()],
                    embedded_font_pairs_failed=checks.report(), final_letter_errors=wrong, hebrew_words=words, rejected=reasons, lines_after_geometry=before)
    out = []
    if glyph_mode == "flag":
        flagged = Counter()
        for number, image, kept, report in staged:
            good = [] if reasons else list(kept)
            if reasons:
                report["drops"]["document_rejected"] += len(kept)
            for line, _ in good:
                kinds = [k for k, hit in (("file", file_flag), ("pair", bool(failing(number, line))),
                                          ("family", bool({glyphs.family(c.font) for c in line.ink} & dropped_families)),
                                          ("instance", id(line) in odd)) if hit]
                if kinds:
                    line.glyph_flags = kinds
                    flagged.update(kinds)
                    report.setdefault("flags", Counter()).update(kinds)
            report["lines_kept"] = len(good)
            out.append((number, image, good))
        document.update(glyph_mode="flag", glyph_flagged=dict(flagged), glyph_check_lines_flagged_by_font=dict(by_font),
                        glyph_check_lines_dropped=0, glyph_check_lines_dropped_by_font={},
                        glyph_file_verdict_would_reject=file_flag)
        stats["documents_rejected"] += bool(reasons)
        return out
    for number, image, kept, report in staged:
        good = [] if reasons else [row for row in kept if not failing(number, row[0])]
        report["drops"]["document_rejected" if reasons else "glyph_pair_failed"] += len(kept) - len(good)
        if dropped_families:
            left = [row for row in good if not {glyphs.family(c.font) for c in row[0].ink} & dropped_families]
            if len(left) < len(good):
                report["drops"]["glyph_family_dropped"] += len(good) - len(left)
                document["glyph_family_lines_dropped"] += len(good) - len(left)
                good = left
        alone = [row for row in good if id(row[0]) in odd]        # a line drop only: no pair or file verdict changes
        if alone:
            report["drops"]["glyph_instance_failed"] += len(alone)
            good = [row for row in good if id(row[0]) not in odd]
        report["lines_kept"] = len(good)
        out.append((number, image, good))
    stats["documents_rejected"] += bool(reasons)
    return out


def page_rows(entry, digest, number, image, lines, variants, fits, report):
    records = [{"box": box} for _, box in lines]
    for variant in variants:
        seed = capture.seed_for(digest, number, variant)
        try:
            captured, polygons, params = capture.apply(variant, image, records, seed, fits, verify.DPI)
        except ValueError as exc:
            report.setdefault("variants_held", {})[variant] = str(exc)[:80]
            continue
        for index, ((line, box), polygon) in enumerate(zip(lines, polygons, strict=True)):
            crop, reason = capture.cut(captured, polygon)
            if reason:
                report.setdefault("crop_drops", Counter())[f"{variant}:{reason}"] += 1
                continue
            data = io.BytesIO()
            crop.save(data, "PNG")
            png = data.getvalue()
            yield make_row(f"{entry['source_id']}/p{number:04d}/l{index:03d}/{variant}", png, line, box, entry,
                           number, variant, "rendered_simulation",
                           {**params, "polygon": polygon, "render_dpi": verify.DPI})


def make_row(ident, png, line, box, entry, number, variant, captured, params) -> dict:
    """One line pair in htext's row layout, plus the capture fields. No recognizer fills ocr_text or cer_nomarks."""
    digest = entry["sha256"]
    # the families the line is drawn with, by the family glyph scope's own function, so that rows can be audited by family
    params = {**params, "font_families": sorted({glyphs.family(c.font) for c in line.ink})}
    return {"id": ident, "image": {"bytes": png, "path": ident.replace("/", "_") + ".png"}, "text": line.text,
            "ocr_text": None, "cer_nomarks": None, "bbox": [int(round(v)) for v in box],
            "source_id": entry["source_id"], "scan_url": entry["url"], "scan_digest": digest, "scan_page": number,
            "transcription_id": f"pdf-text-layer:{entry['source_id']}", "transcription_sha256": digest,
            "source_pdf_sha256": digest, "source_url": entry["url"], "capture": captured, "image_sha256": sha(png),
            "tags": ["born_digital_pdf", f"capture:{variant}", *(f"glyph_flag:{k}" for k in getattr(line, "glyph_flags", ()))],
            "image_licence_basis": entry["image_licence_basis"],
            "text_licence": entry["text_licence"], "privacy_gate": entry.get("privacy_gate"), "variant": variant,
            "capture_params": json.dumps(params, sort_keys=True)}


def write_shards(out: Path, part: str, rows: list) -> dict:
    shards = {}
    rows.sort(key=lambda r: r["id"])
    for i in range(0, len(rows), SHARD_ROWS):
        chunk = rows[i:i + SHARD_ROWS]
        buffer = io.BytesIO()
        pq.write_table(pa.Table.from_pylist(chunk, schema=ROW_SCHEMA), buffer, compression="zstd")
        name = f"{part}/train-{i // SHARD_ROWS:05d}.parquet"
        (out / part).mkdir(exist_ok=True)
        (out / name).write_bytes(buffer.getvalue())
        shards[name] = {"rows": len(chunk), "sha256": sha(buffer.getvalue())}
    return shards


def build(clearance_path, pdf_dir, out, reference_fonts, calibration=None, variants=capture.VARIANTS, max_pages=None,
          tags=None, glyph_mode="drop") -> dict:
    clearance = load_clearance(clearance_path)
    fits = capture.load_phone_fits(calibration)
    needs_fit = {"phone_flat", "phone_oblique", "whatsapp"} & set(variants)
    if needs_fit and set(fits) != {"phone_flat", "phone_oblique"}:
        raise ValueError("phone variants need --calibration with a pinned TRAIN phone fit")
    inputs = {}
    for entry in clearance["files"]:                       # every file is checked before any page is read
        data = (Path(pdf_dir) / entry["file"]).read_bytes()
        if sha(data) != entry["sha256"]:
            raise ValueError(f"{entry['source_id']}: the file differs from its cleared sha256")
        inputs[entry["source_id"]] = data
    out = Path(out)
    out.mkdir(parents=True)
    refs = glyphs.references(str(reference_fonts))
    rows, report, documents, stats = {"public": [], "internal": []}, {}, {}, Counter()
    for entry in clearance["files"]:
        pages_report = []
        document = documents[entry["source_id"]] = {}
        pages = verified_lines(inputs[entry["source_id"]], refs, set(entry.get("pages_excluded", [])), max_pages,
                               stats, pages_report, document, glyph_scope=clearance.get("glyph_scope", "file"),
                               glyph_mode=glyph_mode)
        public = entry["image_licence_basis"] in PUBLIC_IMAGE and entry["text_licence"] in PUBLIC_TEXT
        by_page = {r["page"]: r for r in pages_report}
        for number, _, lines in pages:
            if lines:
                image = page_image(inputs[entry["source_id"]], number)      # rendered again, one page at a time
                rows["public" if public else "internal"] += page_rows(
                    entry, entry["sha256"], number, image, lines, variants, fits, by_page[number])
        report[entry["source_id"]] = pages_report
    shards = {}
    for part, part_rows in rows.items():
        shards.update(write_shards(out, part, part_rows))
    every = [r for part in rows.values() for r in part]
    side = "".join(json.dumps({"id": r["id"], "tags": r["tags"] + list(tags or [])}, ensure_ascii=False) + "\n"
                   for r in every)
    (out / "private-tags.jsonl.gz").write_bytes(gzip.compress(side.encode(), mtime=0))
    pages_all = [p for pages in report.values() for p in pages]
    drops = sum((p["drops"] for p in pages_all), Counter())
    manifest = {
        "schema": "pdf_line_pairs.manifest.v1",
        "clearance": {"receipt": clearance["receipt"], "sha256": sha(Path(clearance_path).read_bytes())},
        "sources": {e["source_id"]: {k: e[k] for k in ("sha256", "url", "image_licence_basis", "text_licence")}
                    for e in clearance["files"]},
        "variants": list(variants),
        "builder": {**builder_pins(reference_fonts), "capture_code": capture.code_pins(),
                    "phone_fits": {k: v[2] for k, v in fits.items()}},
        "documents": documents, "character_map_check": character_map_report(documents),
        "totals": {"pages": len(pages_all), "pages_refused": dict(Counter(p["refused"] for p in pages_all if "refused" in p)),
                   "lines_found": sum(p["lines_found"] for p in pages_all),
                   "lines_kept": sum(p["lines_kept"] for p in pages_all), "line_drops": dict(+drops),
                   "rows": {part: len(v) for part, v in rows.items()},
                   "rows_by_variant": dict(Counter(r["variant"] for r in every)),
                   "crop_drops": dict(sum((p.get("crop_drops", Counter()) for p in pages_all), Counter())),
                   "variant_pages_held": dict(Counter(v for p in pages_all for v in p.get("variants_held", {}))),
                   **({"glyph_flags": dict(sum((Counter(d.get("glyph_flagged", {})) for d in documents.values()), Counter()))}
                      if glyph_mode == "flag" else {}), **stats},
        **({"glyph_mode": "flag"} if glyph_mode == "flag" else {}),
        "shards": shards, "pages": report}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--clearance", type=Path, required=True)
    parser.add_argument("--pdf-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--reference-fonts", type=Path, required=True,
                        help="a directory of open faces covering Hebrew and digits, for the glyph check")
    parser.add_argument("--calibration", type=Path)
    parser.add_argument("--variants", default=",".join(capture.VARIANTS))
    parser.add_argument("--max-pages", type=int)
    parser.add_argument("--tags", type=Path, help="JSON list of private tags, written to the sidecar only")
    parser.add_argument("--glyph-mode", choices=GLYPH_MODES, default="drop",
                        help="flag: keep lines the glyph check would refuse and tag them glyph_flag (our own renders)")
    a = parser.parse_args(argv)
    manifest = build(a.clearance, a.pdf_dir, a.out, a.reference_fonts, a.calibration, tuple(a.variants.split(",")),
                     a.max_pages, json.loads(a.tags.read_text()) if a.tags else None, a.glyph_mode)
    print(json.dumps(manifest["totals"], indent=1))


if __name__ == "__main__":
    main()
