"""Real scans and phone photos of printed pages -> line pairs, with the source PDF's text layer as truth.

python -m experiments.pdf_line_pairs.real --clearance clearance.json --pdf-dir DIR --pages pages.json
    --captures captures.json --capture-dir DIR --reference-fonts DIR --out OUT [--tags tags.json]

pages.json    {"schema": "pdf_line_pairs.pages.v1", "pages": [{"page_id", "source_id", "page"}]}, from the print kit.
captures.json {"schema": "pdf_line_pairs.captures.v1", "captures": [{"file", "sha256", "kind": "scan" | "phone",
              "consent_ref", "people_check": {"result": "pass", "detector"}}]}, written from intake's passed and
              matched captures. A phone photo without a consent reference and intake's passed people check is not
              opened.

Order per capture: pinned digest, then a second face and person check (it can only add drops), then the page code (or image matching), then
registration, planted checks and per-line judgement. Only line crops cut from the rectified page are written: no raw
capture, nothing outside the source page, and so no pixel of the code band.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
from collections import Counter
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import build, glyphs, people, register

PAGES, CAPTURES = "pdf_line_pairs.pages.v1", "pdf_line_pairs.captures.v1"
KINDS = {"scan": "real_scan", "phone": "real_phone"}


def _load(path, schema, key):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != schema or not data.get(key):
        raise ValueError(f"expected a {schema} file")
    return data[key]


def _open(data: bytes):
    """Upright BGR pixels."""
    image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


class SourcePages:
    """Renders and checked lines of the printed pages, made once each."""

    def __init__(self, clearance, pdf_dir, refs, pages):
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
            checked = build.verified_lines(data, refs, set(entry.get("pages_excluded", [])), None, Counter(), [],
                                           document)
            for number, image, lines in checked:
                self.lines[source_id, number] = (np.asarray(image.convert("L")), lines)

    def get(self, page_id):
        page = self.pages[page_id]
        found = self.lines.get((page["source_id"], page["page"]))
        if found is None:
            return None
        if page_id not in self.cache:
            self.cache[page_id] = register.features(found[0])
        return page, self.entries[page["source_id"]], found[0], found[1], self.cache[page_id]


def tie(image_bgr, sources: SourcePages):
    """(page_id, how, homography) for a capture, or (None, reason, None). A decoded code names the page; without one,
    one page must match the picture clearly better than every other."""
    seen = register.features(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY))
    code, refusal = register.decode_code(image_bgr)
    if refusal:
        return None, refusal, None
    if code is not None:
        if code not in sources.pages:
            return None, "code_of_another_set", None
        candidates = [code]
    else:
        candidates = sorted(sources.pages)
    scored = []
    for page_id in candidates:
        found = sources.get(page_id)
        if found is None:
            continue
        matrix, inliers = register.homography(seen, found[4])
        scored.append((inliers, page_id, matrix))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] < register.THRESHOLDS["min_inliers"]:
        return None, "no_registration", None
    if code is None and len(scored) > 1 and scored[0][0] < register.THRESHOLDS["match_margin"] * scored[1][0]:
        return None, "ambiguous_page", None
    return scored[0][1], "code" if code else "image_match", scored[0][2]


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


def build_real(clearance_path, pdf_dir, pages_path, captures_path, capture_dir, reference_fonts, out, tags=None,
               detector=None) -> dict:
    clearance = build.load_clearance(clearance_path)
    pages = _load(pages_path, PAGES, "pages")
    captures = _load(captures_path, CAPTURES, "captures")
    detector = detector or people.OpenCvPeople()
    out = Path(out)
    out.mkdir(parents=True)
    sources = SourcePages(clearance, pdf_dir, glyphs.references(str(reference_fonts)), pages)
    rows, reports, drops = {"public": [], "internal": []}, [], Counter()
    for item in captures:
        report = {"capture_sha256": item.get("sha256"), "kind": item.get("kind")}
        reports.append(report)

        def drop(reason):
            report["dropped"] = reason
            drops[f"{item.get('kind')}:{reason}"] += 1

        if item.get("kind") not in KINDS:
            raise ValueError("a capture's kind is scan or phone")
        if item["kind"] == "phone" and not item.get("consent_ref"):
            drop("no_consent")                  # the file is not even read
            continue
        check = item.get("people_check") or {}
        if item["kind"] == "phone" and not (check.get("result") == "pass" and check.get("detector")):
            drop("no_intake_people_check")      # intake's own check is the gate; the one below only adds drops
            continue
        data = (Path(capture_dir) / item["file"]).read_bytes()
        if build.sha(data) != item["sha256"]:
            raise ValueError("a capture differs from its pinned sha256")
        image = _open(data)
        hits = detector(image)
        if hits:
            drop("person_or_face")
            report["detector_hits"] = hits
            continue
        page_id, how, matrix = tie(image, sources)
        if page_id is None:
            drop(how)
            continue
        page, entry, page_gray, lines, _ = sources.get(page_id)
        report.update(page_id=page_id, tied_by=how, lines_on_page=len(lines))
        if not lines:
            drop("no_accepted_lines_on_source_page")
            continue
        boxes = [box for _, box in lines]
        rectified, scale, verdicts = align(image, matrix, page_gray, boxes)
        kept = sum(v[0] is not None for v in verdicts)
        report["line_drops"] = dict(Counter(v[1] for v in verdicts if v[1]))
        if not kept:
            drop("no_line_agrees")
            continue
        report["planted_survivors"] = planted_survivors(image, matrix, page_gray, boxes)
        if any(report["planted_survivors"].values()):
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
            variant = KINDS[item["kind"]]
            ident = f"{entry['source_id']}/p{page['page']:04d}/l{index:03d}/{variant}/{item['sha256'][:12]}"
            row = build.make_row(ident, png, line, box, entry, page["page"], variant, variant, {
                "capture_sha256": item["sha256"], "page_id": page_id, "tied_by": how, "scale": round(scale, 4),
                "homography": [round(float(v), 8) for v in matrix.ravel()], "line": measures})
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
        "inputs": {"pages_sha256": build.sha(Path(pages_path).read_bytes()),
                   "captures_sha256": build.sha(Path(captures_path).read_bytes())},
        "builder": {**build.builder_pins(reference_fonts), "detector": getattr(detector, "name", "caller-supplied"),
                    "registration_thresholds": register.THRESHOLDS},
        "documents": sources.documents,
        "totals": {"captures": len(captures), "captures_dropped": dict(drops),
                   "captures_used": sum("lines_kept" in r for r in reports),
                   "line_drops": dict(sum((Counter(r.get("line_drops", {})) for r in reports), Counter())),
                   "rows": {part: len(v) for part, v in rows.items()},
                   "rows_by_capture": dict(Counter(r["capture"] for r in every))},
        "shards": shards, "captures": reports}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("clearance", "pdf-dir", "pages", "captures", "capture-dir", "reference-fonts", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--tags", type=Path)
    a = parser.parse_args(argv)
    manifest = build_real(a.clearance, a.pdf_dir, a.pages, a.captures, a.capture_dir, a.reference_fonts, a.out,
                          json.loads(a.tags.read_text()) if a.tags else None)
    print(json.dumps(manifest["totals"], indent=1))


if __name__ == "__main__":
    main()
