"""Real scans and phone photos of printed pages -> line pairs, with the source PDF's text layer as truth.

python -m experiments.pdf_line_pairs.real --clearance clearance.json --pdf-dir DIR --records print-record.json [...]
    --intake-dir INTAKE_OUTPUT --accepted-intake-sha256 H --accepted-people-sha256 H
    --reference-fonts DIR --out OUT [--tags tags.json] [--extra-people-check]

The only captures read are those an accepted intake run kept (intake.py here). Each is used only for the page intake
tied it to. Order per capture: pinned digest; optionally a second face and person check (it can only add drops); its
readable codes must not name another page or another set; registration to that page's render; four planted wrong
alignments (another page, one line down, half turn, mirrored), which must keep nothing wrong; per-line judgement by
image agreement. Only line crops cut from the rectified page are written: no raw capture, nothing outside the source
page, and so no pixel of the code band. No OCR model or learned recognizer reads any line.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import build, glyphs, intake, people, register

WRONG_PAGES = 2      # other printed pages each capture is tested against, same document first


def _heic_as_png(data: bytes, suffix: str) -> bytes:
    """Pillow can't read HEIC, so macOS's own converter does it, through a private temporary folder that is removed."""
    with tempfile.TemporaryDirectory(prefix="pdf-lines-heic-") as folder:
        source, target = Path(folder) / f"capture{suffix}", Path(folder) / "capture.png"
        source.write_bytes(data)
        done = subprocess.run(["/usr/bin/sips", "-s", "format", "png", str(source), "--out", str(target)],
                              capture_output=True, timeout=120)
        if done.returncode or not target.is_file():
            raise ValueError("a HEIC capture could not be converted")
        return target.read_bytes()


def _open(data: bytes, suffix: str):
    """Upright BGR pixels."""
    if suffix in (".heic", ".heif"):
        data = _heic_as_png(data, suffix)
    image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


class SourcePages:
    """Renders and checked lines of the printed pages, made once each."""

    def __init__(self, clearance, pdf_dir, refs, pages, glyph_mode="drop"):
        self.entries = {e["source_id"]: e for e in clearance["files"]}
        self.pages = {p["page_id"]: p for p in pages}
        if len(self.pages) != len(pages) or any(p["source_id"] not in self.entries for p in pages):
            raise ValueError("page ids must be unique and every page's source must be cleared")
        self.lines, self.documents, self.cache = {}, {}, {}
        for source_id in sorted({p["source_id"] for p in pages}):
            entry = self.entries[source_id]
            data = (Path(pdf_dir) / entry["file"]).read_bytes()
            if build.sha(data) != entry["sha256"]:
                raise ValueError(f"{source_id}: the file differs from its cleared sha256")
            document = self.documents[source_id] = {}
            printed = {p["page"] for p in pages if p["source_id"] == source_id}
            checked = build.verified_lines(data, refs, set(entry.get("pages_excluded", [])), None, Counter(), [],
                                           document, keep_images=printed,
                                           glyph_scope=clearance.get("glyph_scope", "file"), glyph_mode=glyph_mode)
            for number, image, lines in checked:
                if number in printed:               # only printed pages' renders are held
                    self.lines[source_id, number] = (np.asarray(image.convert("L")), lines)

    def get(self, page_id):
        page = self.pages[page_id]
        found = self.lines.get((page["source_id"], page["page"]))
        if found is None:
            return None
        if page_id not in self.cache:
            self.cache[page_id] = register.features(found[0])
        return page, self.entries[page["source_id"]], found[0], found[1], self.cache[page_id]


def align(image_bgr, matrix, page_gray, boxes):
    """(rectified grey page, scale, [(crop box or None, reason, measures)]) for one alignment."""
    scale = register.output_scale(matrix, page_gray.shape)
    rectified = cv2.cvtColor(register.rectify(image_bgr, matrix, page_gray.shape, scale), cv2.COLOR_BGR2GRAY)
    return rectified, scale, [register.judge_line(rectified, page_gray, box, scale) for box in boxes]


def planted_survivors(image_bgr, matrix, page_gray, boxes) -> dict:
    """How many lines each deliberately wrong alignment would keep. Every count must be zero."""
    out = {}
    for name, (wrong_matrix, wrong_boxes) in register.planted(matrix, page_gray.shape, boxes).items():
        if name == "one_line_shift":
            # the crop is taken one line lower than the truth it is compared with
            scale = register.output_scale(matrix, page_gray.shape)
            rectified = cv2.cvtColor(register.rectify(image_bgr, matrix, page_gray.shape, scale), cv2.COLOR_BGR2GRAY)
            pitch = (wrong_boxes[0][1] - boxes[0][1]) * scale
            moved = cv2.warpAffine(rectified, np.float32([[1, 0, 0], [0, 1, -pitch]]),
                                   (rectified.shape[1], rectified.shape[0]), borderValue=255)
            out[name] = sum(register.judge_line(moved, page_gray, b, scale)[0] is not None for b in boxes)
        else:
            out[name] = sum(r[0] is not None for r in align(image_bgr, wrong_matrix, page_gray, wrong_boxes)[2])
    return out


def _right(box, text, true_lines, true_shape, other_shape) -> bool:
    """Whether another page's line says the same thing at the same place as a line of the true page, as a running
    head does. Keeping it would not be a wrong label."""
    sx, sy = true_shape[1] / other_shape[1], true_shape[0] / other_shape[0]
    x0, y0, x1, y1 = box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy
    return any(line.text == text and min(x1, b[2]) > max(x0, b[0]) and min(y1, b[3]) > max(y0, b[1])
               for line, b in true_lines)


def wrong_page_survivors(image_bgr, seen, matrix, page_id, sources) -> int | None:
    """How many wrong labels this capture would get from other printed pages: each is tried under its own best
    registration, if there is one, and under the true page's. None if there is no other page to try."""
    _, _, true_gray, true_lines, _ = sources.get(page_id)
    mine = sources.pages[page_id]["source_id"]
    others = sorted((p for p in sources.pages if p != page_id),
                    key=lambda p: (sources.pages[p]["source_id"] != mine, p))
    survivors, tried = 0, 0
    for other in others:
        found = sources.get(other)
        if found is None or not found[3]:
            continue
        _, _, gray, lines, features = found
        scaled = np.diag([gray.shape[1] / true_gray.shape[1], gray.shape[0] / true_gray.shape[0], 1.0]) @ matrix
        own, inliers = register.homography(seen, features)
        trials = [scaled] + ([own] if own is not None and inliers >= register.THRESHOLDS["min_inliers"] else [])
        wrong = [(line.text, box) for line, box in lines
                 if not _right(box, line.text, true_lines, true_gray.shape, gray.shape)]
        for trial in trials:
            verdicts = align(image_bgr, trial, gray, [box for _, box in wrong])[2] if wrong else []
            survivors = max(survivors, sum(v[0] is not None for v in verdicts))
        tried += bool(wrong)
        if tried == WRONG_PAGES:
            break
    return survivors if tried else None


def build_real(clearance_path, pdf_dir, record_paths, intake_dir, accepted, reference_fonts, out, tags=None,
               extra_detector=None, allow_dry_run=False, glyph_mode="drop", planted_mode="drop") -> dict:
    clearance = build.load_clearance(clearance_path)
    pages, digests = intake.print_pages(record_paths, clearance, allow_dry_run)
    captures, record_sha = intake.kept_captures(intake_dir, {p["page_id"] for p in pages}, digests, accepted)
    out = Path(out)
    out.mkdir(parents=True)
    sources = SourcePages(clearance, pdf_dir, glyphs.references(str(reference_fonts)), pages, glyph_mode)
    rows, reports, drops = {"public": [], "internal": []}, [], Counter()
    for item in captures:
        report = {"capture_sha256": item.sha256, "kind": item.kind, "page_id": item.page_id,
                  "intake_match_method": item.match_method}
        reports.append(report)

        def drop(reason):
            report["dropped"] = reason
            drops[f"{item.kind}:{reason}"] += 1

        image = _open(item.read(), item.path.suffix)
        hits = extra_detector(image) if extra_detector else []
        if hits:
            drop("extra_people_check")
            report["detector_hits"] = hits
            continue
        refusal = register.check_codes(register.code_payloads(image), item.page_id)
        if refusal:
            drop(refusal)
            continue
        found = sources.get(item.page_id)
        if found is None or not found[3]:
            drop("no_accepted_lines_on_source_page")
            continue
        page, entry, page_gray, lines, page_features = found
        seen = register.features(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        matrix, inliers = register.homography(seen, page_features)
        if matrix is None or inliers < register.THRESHOLDS["min_inliers"]:
            drop("no_registration")
            continue
        report.update(lines_on_page=len(lines), inliers=inliers)
        boxes = [box for _, box in lines]
        rectified, scale, verdicts = align(image, matrix, page_gray, boxes)
        kept = sum(v[0] is not None for v in verdicts)
        report["line_drops"] = dict(Counter(v[1] for v in verdicts if v[1]))
        if not kept:
            drop("no_line_agrees")
            continue
        planted = planted_survivors(image, matrix, page_gray, boxes)
        planted["wrong_page"] = wrong_page_survivors(image, seen, matrix, item.page_id, sources)
        report["planted_survivors"] = planted
        if planted["wrong_page"] is None:
            drop("wrong_page_check_impossible")
            continue
        survivors = sorted(k for k, v in planted.items() if v)
        if survivors and planted_mode == "drop":
            drop("planted_check_survived")      # a wrong alignment passed here: trust nothing from this capture
            continue
        report["lines_kept"] = kept
        public = entry["image_licence_basis"] in build.PUBLIC_IMAGE and entry["text_licence"] in build.PUBLIC_TEXT
        for index, ((line, box), (crop, _, measures)) in enumerate(zip(lines, verdicts, strict=True)):
            if crop is None:
                continue
            encoded = io.BytesIO()
            Image.fromarray(rectified[crop[1]:crop[3], crop[0]:crop[2]]).save(encoded, "PNG")
            png = encoded.getvalue()
            variant = intake.KINDS[item.kind]
            ident = f"{entry['source_id']}/p{page['page']:04d}/l{index:03d}/{variant}/{item.sha256[:12]}"
            row = build.make_row(ident, png, line, box, entry, page["page"], variant, variant, {
                "capture_sha256": item.sha256, "page_id": item.page_id, "intake_match_method": item.match_method,
                "scale": round(scale, 4), "homography": [round(float(v), 8) for v in matrix.ravel()],
                "line": measures})
            if survivors:      # planted_mode "count": the capture stays, its rows say so (the audit measures them)
                row["tags"] = [*row["tags"], *(f"planted_survivor:{k}" for k in survivors)]
            rows["public" if public else "internal"].append(row)
    shards = {}
    for part, part_rows in rows.items():
        shards.update(build.write_shards(out, part, part_rows))
    every = [r for part in rows.values() for r in part]
    side = "".join(json.dumps({"id": r["id"], "tags": r["tags"] + list(tags or [])}) + "\n" for r in every)
    (out / "private-tags.jsonl.gz").write_bytes(gzip.compress(side.encode(), mtime=0))
    manifest = {
        "schema": "pdf_line_pairs.real_manifest.v1",
        "clearance": {"receipt": clearance["receipt"], "sha256": build.sha(Path(clearance_path).read_bytes())},
        "inputs": {"intake_record_sha256": record_sha, "accepted_intake": accepted,
                   "print_records_sha256": sorted(digests)},
        "builder": {**build.builder_pins(reference_fonts), "registration_thresholds": register.THRESHOLDS,
                    "extra_people_check": getattr(extra_detector, "name", "caller-supplied") if extra_detector else None},
        "documents": sources.documents, "character_map_check": build.character_map_report(sources.documents),
        "totals": {"captures": len(captures), "captures_dropped": dict(drops),
                   "captures_used": sum("lines_kept" in r for r in reports),
                   "line_drops": dict(sum((Counter(r.get("line_drops", {})) for r in reports), Counter())),
                   "rows": {part: len(v) for part, v in rows.items()},
                   "rows_by_capture": dict(Counter(r["capture"] for r in every)),
                   **({"rows_with_a_glyph_flag": sum(any(t.startswith("glyph_flag:") for t in r["tags"]) for r in every)}
                      if glyph_mode == "flag" else {})},
        **({"glyph_mode": "flag"} if glyph_mode == "flag" else {}),
        **({"planted_mode": "count",
            "captures_kept_with_planted_survivors": sum(bool([k for k, v in (r.get("planted_survivors") or {}).items() if v])
                                                        for r in reports if "lines_kept" in r)} if planted_mode == "count" else {}),
        "shards": shards, "captures": reports}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("clearance", "pdf-dir", "intake-dir", "reference-fonts", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--records", type=Path, nargs="+", required=True)
    parser.add_argument("--accepted-intake-sha256", required=True)
    parser.add_argument("--accepted-people-sha256", required=True)
    parser.add_argument("--tags", type=Path)
    parser.add_argument("--extra-people-check", action="store_true",
                        help="also run OpenCV's weak detectors (recall unmeasured); they can only add drops")
    parser.add_argument("--planted-mode", choices=("drop", "count"), default="drop",
                        help="count: a capture whose planted checks survive stays, its rows tagged planted_survivor:<kind>")
    parser.add_argument("--glyph-mode", choices=build.GLYPH_MODES, default="drop",
                        help="flag: keep lines the glyph check would refuse and tag them glyph_flag (our own renders)")
    a = parser.parse_args(argv)
    accepted = {"script_sha256": a.accepted_intake_sha256, "people_script_sha256": a.accepted_people_sha256}
    manifest = build_real(a.clearance, a.pdf_dir, a.records, a.intake_dir, accepted, a.reference_fonts, a.out,
                          json.loads(a.tags.read_text()) if a.tags else None,
                          people.OpenCvPeople() if a.extra_people_check else None, glyph_mode=a.glyph_mode,
                          planted_mode=a.planted_mode)
    print(json.dumps(manifest["totals"], indent=1))


if __name__ == "__main__":
    main()
