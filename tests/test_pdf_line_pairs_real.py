"""Real-capture alignment on made-up pages that are print-simulated here (no real capture is read)."""
import hashlib
import io
import json

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

import cv2
import numpy as np

from experiments.pdf_line_pairs import build, glyphs, intake, real, register
from tests.test_pdf_line_pairs import FONTS, SENTENCES, _lines, _pdf

HEAD = "קובץ לדוגמה שנכתב לצורך בדיקה בלבד"      # the same running head on both made-up pages
OTHER = ["הדייגים חזרו אל הנמל לפני שקיעת החמה", "בספרייה הישנה שמרו מפות מצוירות ביד", "הגנן שתל שורה של עצי לימון צעירים",
         "בקיץ 2014 נסללה הדרך החדשה אל הכפר", "(הערה זו אינה חלק מן הסיפור עצמו) ככתוב", "התלמידה פתרה את החידה הקשה במהירות",
         "רוח קלה הזיזה את הווילונות כל הבוקר"]


def sheet(page_gray, code, top_code=None, payload="{}"):
    """The printed sheet: the page scaled into the sheet, and a code band below it (and above it, with `top_code`),
    outside the page."""
    h, w = page_gray.shape
    paper = np.full((int(h * 1.12), int(w * 1.06)), 255, np.uint8)
    small = cv2.resize(page_gray, (int(w * .96), int(h * .96)), interpolation=cv2.INTER_AREA)
    paper[40:40 + small.shape[0], 40:40 + small.shape[1]] = small
    def band(text):
        qr = cv2.QRCodeEncoder_create().encode(payload.format(text))
        return cv2.resize(qr, (qr.shape[1] * 7, qr.shape[0] * 7), interpolation=cv2.INTER_NEAREST)

    if top_code:
        qr = band(top_code)
        paper = np.vstack([np.full((qr.shape[0] + 40, paper.shape[1]), 255, np.uint8), paper])
        paper[20:20 + qr.shape[0], 60:60 + qr.shape[1]] = qr
    if code:
        qr = band(code)
        top = paper.shape[0] - qr.shape[0] - 30
        paper[top:top + qr.shape[0], 60:60 + qr.shape[1]] = qr
    return paper


def scan(paper, seed=1):
    rng = np.random.default_rng(seed)
    h, w = paper.shape
    turned = cv2.warpAffine(paper, cv2.getRotationMatrix2D((w / 2, h / 2), .7, .995), (w, h), borderValue=245)
    noisy = cv2.GaussianBlur(turned, (0, 0), .7).astype(float) * .93 + 8 + rng.normal(0, 3, turned.shape)
    return cv2.cvtColor(np.clip(noisy, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR)


def phone(paper, seed=2, curl=0.0, blur=.9):
    rng = np.random.default_rng(seed)
    h, w = paper.shape
    if curl:
        x, y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
        paper = cv2.remap(paper, x, y + (curl * np.sin(np.pi * x / w)).astype(np.float32), cv2.INTER_LINEAR,
                          borderValue=255)
    size = (int(w * .9), int(h * .9))
    quad = np.float32([[size[0] * .09, size[1] * .07], [size[0] * .93, size[1] * .1], [size[0] * .97, size[1] * .95],
                       [size[0] * .04, size[1] * .92]])
    matrix = cv2.getPerspectiveTransform(np.float32([[0, 0], [w, 0], [w, h], [0, h]]), quad)
    shot = cv2.warpPerspective(paper, matrix, size, borderValue=70).astype(float)
    shot *= np.linspace(.75, 1.02, size[0])[None, :]
    shot = cv2.GaussianBlur(shot, (0, 0), blur) + rng.normal(0, 2.5, shot.shape)
    ok, data = cv2.imencode(".jpg", np.clip(shot, 0, 255).astype(np.uint8), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


PAGE_A, PAGE_B = "PCT1-AAAA22", "PCT1-BBBB33"
ACCEPTED = {"script_sha256": "1" * 64, "people_script_sha256": "2" * 64}
TEXT = {"made-up-a": [HEAD, *SENTENCES[:6]], "made-up-b": [HEAD, *OTHER[:6]]}


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    root = tmp_path_factory.mktemp("pc")
    files, printed = [], []
    for name, page_id in (("a", PAGE_A), ("b", PAGE_B)):
        pdf = _pdf(lambda page, s=TEXT[f"made-up-{name}"]: _lines(page, s))
        (root / f"{name}.pdf").write_bytes(pdf)
        digest = hashlib.sha256(pdf).hexdigest()
        files.append({"file": f"{name}.pdf", "sha256": digest, "source_id": f"made-up-{name}", "url": f"madeup:{name}",
                      "image_licence_basis": "cc0", "text_licence": "CC0"})
        printed.append({"page_id": page_id, "source_pdf_sha256": digest, "source_page": 1})
    (root / "clearance.json").write_text(json.dumps({"schema": build.CLEARANCE, "receipt": "test", "files": files}))
    (root / "print-record.json").write_text(json.dumps(
        {"schema": intake.PRINT_RECORD, "dry_run": False, "pages": printed}))
    clearance = build.load_clearance(root / "clearance.json")
    pages, _ = intake.print_pages([root / "print-record.json"], clearance)
    return root, real.SourcePages(clearance, root, glyphs.references(str(FONTS)), pages)


def intake_dir(root, folder, shots, **changes):
    """An intake output folder as intake writes it, from [(kind, image, page id)] of made-up captures."""
    rows = []
    for number, (kind, image, page_id) in enumerate(shots):
        data = cv2.imencode(".png", image)[1].tobytes()
        digest = hashlib.sha256(data).hexdigest()
        source = "scan:batch-01" if kind == "scan" else "T01"
        target = folder / "kept" / source.replace("scan:", "scan-")
        target.mkdir(parents=True, exist_ok=True)
        (target / f"{digest[:16]}.png").write_bytes(data)
        rows.append({"source": source, "kind": kind, "original_sha256": f"{number:064d}", "outcome": "kept",
                     "page_id": page_id, "match_method": "qr", "sanitized_sha256": digest, "suffix": ".png"})
    rows.append({"source": "T01", "kind": "phone", "original_sha256": "f" * 64, "outcome": "dropped_person"})
    record = {"schema": intake.SCHEMA, **ACCEPTED, "consents_sha256": "3" * 64,
              "print_records_sha256": [hashlib.sha256((root / "print-record.json").read_bytes()).hexdigest()],
              "files": rows} | changes
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "intake-record.json").write_text(json.dumps(record))
    return folder


def run(root, tmp_path, shots, extra_detector=None):
    manifest = real.build_real(root / "clearance.json", root, [root / "print-record.json"],
                               intake_dir(root, tmp_path / "intake", shots), ACCEPTED, FONTS, tmp_path / "out",
                               extra_detector=extra_detector)
    import pyarrow.parquet as pq

    shard = tmp_path / "out/public/train-00000.parquet"
    return manifest, (pq.read_table(shard).to_pylist() if shard.exists() else [])


def test_scans_and_photos_give_the_right_lines_and_no_code_band(sources, tmp_path):
    root, loaded = sources
    page_a, page_b = loaded.get(PAGE_A)[2], loaded.get(PAGE_B)[2]
    manifest, rows = run(root, tmp_path, [
        ("scan", scan(sheet(page_a, PAGE_A)), PAGE_A),
        ("phone", phone(sheet(page_b, PAGE_B)), PAGE_B),
        ("phone", phone(sheet(page_a, PAGE_A), curl=7), PAGE_A),
        ("phone", phone(sheet(page_b, None)), PAGE_B),                 # no readable code: intake's page is used
    ])
    report = manifest["captures"]
    assert all(r.get("lines_kept", 0) >= 6 for r in report), report
    assert all(r["planted_survivors"] == {"one_line_shift": 0, "half_turn": 0, "mirrored": 0, "wrong_page": 0}
               for r in report), report                                # the shared running head isn't a wrong label
    assert {r["capture"] for r in rows} == {"real_scan", "real_phone"}
    assert manifest["character_map_check"]["documents_rejected"] == 0
    for row in rows:
        params = json.loads(row["capture_params"])
        assert row["text"] in TEXT[row["source_id"]] and row["source_pdf_sha256"] and row["source_url"]
        page = page_a if row["source_id"] == "made-up-a" else page_b
        x0, y0, x1, y1 = row["bbox"]
        assert 0 <= x0 < x1 <= page.shape[1] and 0 <= y0 < y1 <= page.shape[0]      # inside the page: no band pixel
        crop = cv2.imdecode(np.frombuffer(row["image"]["bytes"], np.uint8), cv2.IMREAD_GRAYSCALE)
        scale = params["scale"]
        truth = cv2.resize(page[y0:y1, x0:x1], (round((x1 - x0) * scale), round((y1 - y0) * scale)),
                           interpolation=cv2.INTER_AREA)
        padded = cv2.copyMakeBorder(crop, 12, 12, 12, 12, cv2.BORDER_REPLICATE)     # a pixel or two of slack
        assert cv2.matchTemplate(padded, truth, cv2.TM_CCOEFF_NORMED).max() > .8, (row["id"], params["line"])


def test_a_wrong_page_tie_a_mirror_and_codes_that_disagree_give_no_rows(sources, tmp_path):
    root, loaded = sources
    page_a = loaded.get(PAGE_A)[2]
    manifest, rows = run(root, tmp_path, [
        ("scan", cv2.flip(scan(sheet(page_a, None)), 1), PAGE_A),
        ("scan", scan(sheet(page_a, PAGE_A), seed=7), PAGE_B),                      # the code names another page
        ("scan", scan(sheet(page_a, "PH1-T002"), seed=8), PAGE_A),                  # another set's code
        ("scan", scan(sheet(page_a, PAGE_A, top_code="PH2-AB12"), seed=9), PAGE_A),  # beside our own
    ])
    assert rows == []
    assert [r["dropped"] for r in manifest["captures"]][1:] == [
        "code_disagrees_with_intake", "another_set_code", "another_set_code"], manifest["captures"]


def test_a_mistaken_tie_with_no_readable_code_keeps_only_what_is_the_same_on_both_pages(sources, tmp_path):
    root, loaded = sources
    page_a = loaded.get(PAGE_A)[2]
    _, rows = run(root, tmp_path, [("scan", scan(sheet(page_a, None)), PAGE_B)])
    assert {r["text"] for r in rows} <= {HEAD}


def test_the_wrong_page_check_counts_wrong_labels_only(sources):
    _, loaded = sources
    page_a = loaded.get(PAGE_A)[2]
    shot = scan(sheet(page_a, PAGE_A))
    seen = register.features(cv2.cvtColor(shot, cv2.COLOR_BGR2GRAY))
    _, _, gray, lines, features = loaded.get(PAGE_A)
    matrix, _ = register.homography(seen, features)
    assert real.wrong_page_survivors(shot, seen, matrix, PAGE_A, loaded) == 0
    boxes = [box for _, box in lines]
    assert real.planted_survivors(shot, matrix, gray, boxes) == {"one_line_shift": 0, "half_turn": 0, "mirrored": 0}
    # told that the capture is of page B, page A is then "another page" whose lines it shows: they must be counted
    other_matrix = np.diag([loaded.get(PAGE_B)[2].shape[1] / gray.shape[1], 1.0, 1.0]) @ matrix
    assert real.wrong_page_survivors(shot, seen, other_matrix, PAGE_B, loaded) >= 5


def test_occluded_and_blurred_lines_are_dropped(sources, tmp_path):
    root, loaded = sources
    _, _, page_a, lines, _ = loaded.get(PAGE_A)
    covered = page_a.copy()
    x0, y0, x1, y1 = map(int, lines[2][1])
    cv2.rectangle(covered, (x0 + (x1 - x0) // 3, y0 - 6), (x0 + (x1 - x0) // 2, y1 + 6), 120, -1)   # something on it
    manifest, rows = run(root, tmp_path, [("scan", scan(sheet(covered, PAGE_A)), PAGE_A),
                                          ("phone", phone(sheet(page_a, PAGE_A), blur=4.5), PAGE_A)])
    texts = [r["text"] for r in rows]
    assert lines[2][0].text not in texts and len(texts) == len(lines) - 1, manifest["captures"]
    assert not [r for r in rows if r["capture"] == "real_phone"]


def test_only_what_an_accepted_intake_kept_gets_in(sources, tmp_path):
    root, loaded = sources
    shot = [("phone", phone(sheet(loaded.get(PAGE_A)[2], PAGE_A)), PAGE_A)]
    ids, digests = {PAGE_A, PAGE_B}, {hashlib.sha256((root / "print-record.json").read_bytes()).hexdigest()}
    good = intake_dir(root, tmp_path / "good", shot)
    captures, _ = intake.kept_captures(good, ids, digests, ACCEPTED)
    assert len(captures) == 1 and captures[0].page_id == PAGE_A and captures[0].read()
    for name, changes in (("script", {"script_sha256": "9" * 64}), ("people", {"people_script_sha256": "9" * 64}),
                          ("print", {"print_records_sha256": ["9" * 64]}), ("consent", {"consents_sha256": None}),
                          ("schema", {"schema": "something.else"})):
        with pytest.raises(ValueError):
            intake.kept_captures(intake_dir(root, tmp_path / name, shot, **changes), ids, digests, ACCEPTED)
    with pytest.raises(ValueError):
        intake.kept_captures(good, ids, digests, {})
    (good / "kept/T01/stray.png").write_bytes(b"not listed")
    with pytest.raises(ValueError, match="differs from the intake record"):
        intake.kept_captures(good, ids, digests, ACCEPTED)
    (good / "kept/T01/stray.png").unlink()
    captures[0].path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        captures[0].read()
    (tmp_path / "bare").mkdir()                                             # a plain folder of pictures
    cv2.imwrite(str(tmp_path / "bare/photo.png"), shot[0][1])
    with pytest.raises(FileNotFoundError):
        intake.kept_captures(tmp_path / "bare", ids, digests, ACCEPTED)


def test_a_dry_run_print_record_and_an_uncleared_source_are_refused(sources, tmp_path):
    root, _ = sources
    clearance = build.load_clearance(root / "clearance.json")
    record = json.loads((root / "print-record.json").read_text())
    for changes in ({"dry_run": True}, {"pages": [record["pages"][0] | {"source_pdf_sha256": "0" * 64}]},
                    {"pages": [record["pages"][0] | {"page_id": "AAAA22"}]}):
        (tmp_path / "r.json").write_text(json.dumps(record | changes))
        with pytest.raises(ValueError):
            intake.print_pages([tmp_path / "r.json"], clearance)


def test_the_extra_people_check_only_adds_drops(sources, tmp_path):
    root, loaded = sources
    manifest, rows = run(root, tmp_path, [("phone", phone(sheet(loaded.get(PAGE_A)[2], PAGE_A)), PAGE_A)],
                         lambda image: ["face"])
    assert rows == [] and manifest["totals"]["captures_dropped"] == {"phone:extra_people_check": 1}


@pytest.mark.parametrize("quarter_turns", [0, 1, 2, 3])
def test_a_sheet_with_two_equal_codes_is_read_however_it_is_turned(sources, quarter_turns):
    _, loaded = sources
    page_a = loaded.get(PAGE_A)[2]
    shot = np.ascontiguousarray(np.rot90(phone(sheet(page_a, PAGE_A, top_code=PAGE_A)), quarter_turns))
    payloads = register.code_payloads(shot)
    assert payloads == {PAGE_A} and register.check_codes(payloads, PAGE_A) is None
    assert register.check_codes(payloads, PAGE_B) == "code_disagrees_with_intake"


def test_the_screen_before_printing_counts_lines_without_text(sources):
    root, _ = sources
    from experiments.pdf_line_pairs import screen

    result = screen.screen(root / "clearance.json", root, FONTS)
    assert result["totals"] == {"sources": 2, "pages": 2, "pages_with_lines": 2, "lines_accepted": 14}
    assert result["character_map_check"]["documents_rejected"] == 0
    assert not any(s in json.dumps(result, ensure_ascii=False) for s in TEXT["made-up-a"] + TEXT["made-up-b"])


def test_the_reference_faces_must_match_their_pins(tmp_path):
    import shutil

    for name in glyphs.PINS:
        shutil.copy(FONTS / name, tmp_path / name)
    assert len(glyphs.reference_files(tmp_path)) == len(glyphs.PINS)
    (tmp_path / "Alef-Regular.ttf").write_bytes(b"another face")
    with pytest.raises(ValueError, match="pins"):
        glyphs.reference_files(tmp_path)


def test_a_heic_capture_opens_the_same_way(sources, tmp_path):
    import shutil
    import subprocess

    if not shutil.which("sips"):
        pytest.skip("HEIC goes through macOS's sips")
    _, loaded = sources
    shot = phone(sheet(loaded.get(PAGE_A)[2], PAGE_A))
    cv2.imwrite(str(tmp_path / "a.png"), shot)
    subprocess.run(["sips", "-s", "format", "heic", str(tmp_path / "a.png"), "--out", str(tmp_path / "a.heic")],
                   check=True, capture_output=True)
    opened = real._open((tmp_path / "a.heic").read_bytes(), ".heic")
    assert opened.shape == shot.shape and register.code_payloads(opened) == {PAGE_A}
