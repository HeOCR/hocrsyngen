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
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pypdfium2 as pdfium
from PIL import Image

from . import capture, extract, glyphs, ownfont, verify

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


def load_clearance(path: Path) -> dict:
    """The list of cleared files. Nothing outside it is opened; NC, ND and unknown licences are refused."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != CLEARANCE or not data.get("receipt") or not data.get("files"):
        raise ValueError(f"expected a {CLEARANCE} file with a receipt and files")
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
            "pairs_taken_on_own_font": sum(len(d.get("pairs_taken_on_own_font", [])) for d in documents.values()),
            "lines_reaching_the_check": candidates, "lines_dropped": dropped,
            "share_dropped": round(dropped / candidates, 4) if candidates else None,
            "lines_dropped_by_font": dict(by_font), "punctuation_checked": False}


def builder_pins(reference_fonts) -> dict:
    here = Path(__file__).parent
    commit = subprocess.run(["git", "-C", str(here), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {"commit": commit, "code": {p.name: sha(p.read_bytes()) for p in sorted(here.glob("*.py"))},
            "ocr_model_or_learned_recognizer": None,
            "character_map_check": "glyph-shape template comparison on the source render only; a near miss is also "
                                   "compared with the glyph the file's own embedded font gives the character, and is taken only if "
                                   "reference ink shape alone ranks the character first",
            "reference_fonts": {p.name: sha(p.read_bytes()) for p in glyphs.reference_files(reference_fonts)},
            "thresholds": {"glyph_margin": glyphs.MARGIN, "glyph_floor": glyphs.FLOOR,
                           "glyph_sure_uses": glyphs.SURE_USES, "own_font_near_margin": ownfont.NEAR_MARGIN,
                           "own_font_ink": ownfont.OWN_INK, "own_font_shift": ownfont.OWN_SHIFT, "final_error_share": verify.FINAL_ERROR_SHARE,
                           "other_ink_px": verify.OTHER_INK_PX, "split_em": extract.SPLIT_EM,
                           "space_em": extract.SPACE_EM}}


def page_image(pdf: bytes, number: int):
    """The clean render of one page (numbered from 1), the same picture the checks saw."""
    return Image.fromarray(verify.render_pair(pdf, number - 1)[0].astype("uint8"))


def verified_lines(pdf: bytes, refs, excluded, max_pages, stats: Counter, pages_report: list, document: dict,
                   keep_images=frozenset()):
    """[(page number, clean render or None, [(line, pixel box)])] after every check, with no lines when the document is
    rejected. A render is returned only for the page numbers in `keep_images`: a page is about 26 MB, so no other
    render outlives its own page."""
    with pdfium.PdfDocument(pdf) as doc:
        count = len(doc)
    samples, staged = glyphs.Samples(), []
    programs, drawn_by = ownfont.Programs(), defaultdict(list)   # pair -> the program of each shape that is held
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
        kept, sampled = [], []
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
                        pair = (char.font, char.text)
                        held = len(samples.shapes.get(pair, ()))
                        samples.add(pair, shape)
                        if len(samples.shapes[pair]) > held:
                            sampled.append((pair, char.index))
        if sampled:
            with pdfium.PdfDocument(pdf) as doc:
                textpage = doc[number].get_textpage()
                for pair, index in sampled:
                    drawn_by[pair].append(programs.add(textpage, index))
                textpage.close()
        image = Image.fromarray(full.astype("uint8")) if number + 1 in keep_images else None
        staged.append((number + 1, image, kept, report))
        del full, bare, changed
    verdicts = glyphs.pair_verdicts(samples, refs)
    failed, confirmed = {}, {}
    for pair, v in verdicts.items():
        if v["fails"]:
            own = ownfont.confirms(programs, refs, pair[1], v, samples.shapes[pair], drawn_by[pair])
            if own:
                confirmed[pair] = {**v, **own}
            else:
                failed[pair] = v
    wrong, words = verify.final_letter_errors(line.text for _, _, kept, _ in staged for line, _ in kept)
    reasons = []
    if any(v["uses"] >= glyphs.SURE_USES for v in failed.values()):
        reasons.append("glyph_disagrees_with_layer")
    if verify.finals_fail(wrong, words):
        reasons.append("final_letters_misplaced")
    before = sum(len(kept) for _, _, kept, _ in staged)
    by_font = Counter()
    for _, _, kept, _ in staged:
        for line, _ in kept:
            pairs = {(c.font, c.text) for c in line.ink}
            if "glyph_disagrees_with_layer" in reasons:
                by_font.update([",".join(sorted({f for f, _ in failed}))])
            elif not reasons and pairs & set(failed):
                by_font.update([",".join(sorted({f for f, _ in pairs & set(failed)}))])
    examined = [r["page"] for r in pages_report if r.get("refused") != "excluded_page"]
    # the scope of the document verdicts: they rest on these pages' evidence and no other
    document.update(pages_in_file=count, pages_examined=examined, pages_examined_count=len(examined),
                    verdict_scope="every_page" if len(examined) == count else "listed_pages_only")
    document.update(glyph_check_lines_dropped=sum(by_font.values()), glyph_check_lines_dropped_by_font=dict(by_font),
                    pairs_tested=len(verdicts), pairs_failed=[{"font": f, "char": c, **v} for (f, c), v in failed.items()],
                    pairs_taken_on_own_font=[{"font": f, "char": c, **v} for (f, c), v in confirmed.items()],
                    final_letter_errors=wrong, hebrew_words=words, rejected=reasons, lines_after_geometry=before)
    out = []
    for number, image, kept, report in staged:
        good = [] if reasons else [row for row in kept
                                   if not {(c.font, c.text) for c in row[0].ink} & set(failed)]
        report["drops"]["document_rejected" if reasons else "glyph_pair_failed"] += len(kept) - len(good)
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
    return {"id": ident, "image": {"bytes": png, "path": ident.replace("/", "_") + ".png"}, "text": line.text,
            "ocr_text": None, "cer_nomarks": None, "bbox": [int(round(v)) for v in box],
            "source_id": entry["source_id"], "scan_url": entry["url"], "scan_digest": digest, "scan_page": number,
            "transcription_id": f"pdf-text-layer:{entry['source_id']}", "transcription_sha256": digest,
            "source_pdf_sha256": digest, "source_url": entry["url"], "capture": captured, "image_sha256": sha(png),
            "tags": ["born_digital_pdf", f"capture:{variant}"], "image_licence_basis": entry["image_licence_basis"],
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
          tags=None) -> dict:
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
                               stats, pages_report, document)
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
                   **stats},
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
    a = parser.parse_args(argv)
    manifest = build(a.clearance, a.pdf_dir, a.out, a.reference_fonts, a.calibration, tuple(a.variants.split(",")),
                     a.max_pages, json.loads(a.tags.read_text()) if a.tags else None)
    print(json.dumps(manifest["totals"], indent=1))


if __name__ == "__main__":
    main()
