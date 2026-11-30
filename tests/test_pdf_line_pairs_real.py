"""Real-capture alignment on made-up pages that are print-simulated here (no real capture is read)."""
import hashlib
import io
import json

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "fontTools", "numpy"):
    pytest.importorskip(name)

import cv2
import numpy as np

from experiments.pdf_line_pairs import build, glyphs, real, register, verify
from tests.test_pdf_line_pairs import FONTS, SENTENCES, _lines, _pdf

OTHER = ["הדייגים חזרו אל הנמל לפני שקיעת החמה", "בספרייה הישנה שמרו מפות מצוירות ביד", "הגנן שתל שורה של עצי לימון צעירים",
         "בקיץ 2014 נסללה הדרך החדשה אל הכפר", "(הערה זו אינה חלק מן הסיפור עצמו) ככתוב", "התלמידה פתרה את החידה הקשה במהירות",
         "רוח קלה הזיזה את הווילונות כל הבוקר"]


def sheet(page_gray, code, top_code=None, payload="PCT1-{}"):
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


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    root = tmp_path_factory.mktemp("pc")
    files = []
    for name, sentences in (("a", SENTENCES), ("b", OTHER)):
        pdf = _pdf(lambda page, s=sentences: _lines(page, s))
        (root / f"{name}.pdf").write_bytes(pdf)
        files.append({"file": f"{name}.pdf", "sha256": hashlib.sha256(pdf).hexdigest(), "source_id": f"made-up-{name}",
                      "url": f"madeup:{name}", "image_licence_basis": "cc0", "text_licence": "CC0"})
    (root / "clearance.json").write_text(json.dumps({"schema": build.CLEARANCE, "receipt": "test", "files": files}))
    pages = [{"page_id": "pageaaaa", "source_id": "made-up-a", "page": 1},
             {"page_id": "pagebbbb", "source_id": "made-up-b", "page": 1}]
    (root / "pages.json").write_text(json.dumps({"schema": real.PAGES, "pages": pages}))
    loaded = real.SourcePages(build.load_clearance(root / "clearance.json"), root,
                              glyphs.references(str(FONTS)), pages)
    return root, loaded


def run(root, tmp_path, shots, detector=lambda image: []):
    captures = []
    folder = tmp_path / "captures"
    folder.mkdir()
    for i, (kind, image, extra) in enumerate(shots):
        data = cv2.imencode(".png", image)[1].tobytes()
        (folder / f"{i}.png").write_bytes(data)
        captures.append({"file": f"{i}.png", "sha256": hashlib.sha256(data).hexdigest(), "kind": kind, **extra})
    (tmp_path / "captures.json").write_text(json.dumps({"schema": real.CAPTURES, "captures": captures}))
    manifest = real.build_real(root / "clearance.json", root, root / "pages.json", tmp_path / "captures.json", folder,
                               FONTS, tmp_path / "out", detector=detector)
    import pyarrow.parquet as pq

    shard = tmp_path / "out/public/train-00000.parquet"
    return manifest, (pq.read_table(shard).to_pylist() if shard.exists() else [])


CONSENT = {"consent_ref": "made-up-consent", "people_check": {"result": "pass", "detector": "made-up"}}


def test_scans_and_photos_give_the_right_lines_and_no_code_band(sources, tmp_path):
    root, loaded = sources
    page_a, page_b = loaded.get("pageaaaa")[2], loaded.get("pagebbbb")[2]
    manifest, rows = run(root, tmp_path, [
        ("scan", scan(sheet(page_a, "pageaaaa")), {}),
        ("phone", phone(sheet(page_b, "pagebbbb")), CONSENT),
        ("phone", phone(sheet(page_a, "pageaaaa"), curl=7), CONSENT),
        ("phone", phone(sheet(page_b, None)), CONSENT),                    # no code: matched by the picture
    ])
    report = manifest["captures"]
    assert [r.get("tied_by") for r in report] == ["code", "code", "code", "image_match"], report
    assert all(r["lines_kept"] >= 6 for r in report), report
    assert all(not any(r["planted_survivors"].values()) for r in report)
    assert {r["capture"] for r in rows} == {"real_scan", "real_phone"}
    for row in rows:
        params = json.loads(row["capture_params"])
        want = SENTENCES if row["source_id"] == "made-up-a" else OTHER
        assert row["text"] in want and row["source_pdf_sha256"] and row["source_url"].startswith("madeup:")
        # the crop is the right line: it matches that line's box on the source render
        page = page_a if row["source_id"] == "made-up-a" else page_b
        x0, y0, x1, y1 = row["bbox"]
        crop = cv2.imdecode(np.frombuffer(row["image"]["bytes"], np.uint8), cv2.IMREAD_GRAYSCALE)
        assert 0 <= x0 < x1 <= page.shape[1] and 0 <= y0 < y1 <= page.shape[0]      # inside the page: no band pixel
        truth = page[y0:y1, x0:x1]
        scale = params["scale"]
        truth = cv2.resize(truth, (round((x1 - x0) * scale), round((y1 - y0) * scale)), interpolation=cv2.INTER_AREA)
        padded = cv2.copyMakeBorder(crop, 12, 12, 12, 12, cv2.BORDER_REPLICATE)     # a pixel or two of slack
        assert cv2.matchTemplate(padded, truth, cv2.TM_CCOEFF_NORMED).max() > .8, (row["id"], params["line"])


def test_planted_and_wrong_alignments_keep_nothing(sources):
    _, loaded = sources
    _, _, page_a, lines, _ = loaded.get("pageaaaa")
    shot = phone(sheet(page_a, "pageaaaa"))
    page_id, how, matrix = real.tie(shot, loaded)
    assert (page_id, how) == ("pageaaaa", "code")
    boxes = [box for _, box in lines]
    assert sum(v[0] is not None for v in real.align(shot, matrix, page_a, boxes)[2]) >= 6
    assert real.planted_survivors(shot, matrix, page_a, boxes) == {"one_line_shift": 0, "half_turn": 0, "mirrored": 0}


def test_wrong_page_mirrored_capture_and_wrong_code_give_no_rows(sources, tmp_path):
    root, loaded = sources
    page_a = loaded.get("pageaaaa")[2]
    manifest, rows = run(root, tmp_path, [
        ("scan", scan(sheet(page_a, "pagebbbb")), {}),                     # page A printed under B's code
        ("scan", cv2.flip(scan(sheet(page_a, None)), 1), {}),              # mirrored
        ("scan", scan(sheet(page_a, "othersetzz")), {}),                   # a code this campaign doesn't know
    ])
    assert rows == [], manifest["captures"]


def test_occluded_and_blurred_lines_are_dropped(sources, tmp_path):
    root, loaded = sources
    _, _, page_a, lines, _ = loaded.get("pageaaaa")
    covered = page_a.copy()
    x0, y0, x1, y1 = map(int, lines[2][1])
    cv2.rectangle(covered, (x0 + (x1 - x0) // 3, y0 - 6), (x0 + (x1 - x0) // 2, y1 + 6), 120, -1)   # something on it
    manifest, rows = run(root, tmp_path, [("scan", scan(sheet(covered, "pageaaaa")), {}),
                                          ("phone", phone(sheet(page_a, "pageaaaa"), blur=4.5), CONSENT)])
    texts = [r["text"] for r in rows]
    assert lines[2][0].text not in texts and len(texts) == len(lines) - 1, manifest["captures"]
    assert not [r for r in rows if r["capture"] == "real_phone"]


def test_consent_and_the_person_check_come_before_anything_else(sources, tmp_path):
    root, loaded = sources
    page_a = loaded.get("pageaaaa")[2]
    seen = []

    def detector(image):
        seen.append(image.shape)
        return ["face"]

    manifest, rows = run(root, tmp_path, [("phone", phone(sheet(page_a, "pageaaaa")), {}),
                                          ("phone", phone(sheet(page_a, "pageaaaa"), seed=4),
                                           {"consent_ref": "made-up-consent"}),
                                          ("phone", phone(sheet(page_a, "pageaaaa"), seed=5), CONSENT)], detector)
    assert rows == [] and len(seen) == 1
    assert manifest["totals"]["captures_dropped"] == {
        "phone:no_consent": 1, "phone:no_intake_people_check": 1, "phone:person_or_face": 1}


@pytest.mark.parametrize("quarter_turns", [0, 1, 2, 3])
def test_a_sheet_with_two_equal_codes_is_read_however_it_is_turned(sources, quarter_turns):
    _, loaded = sources
    page_a = loaded.get("pageaaaa")[2]
    shot = np.ascontiguousarray(np.rot90(phone(sheet(page_a, "pageaaaa", top_code="pageaaaa")), quarter_turns))
    assert register.decode_code(shot) == ("pageaaaa", None)


def test_two_different_codes_or_a_foreign_code_are_never_matched_by_picture(sources):
    _, loaded = sources
    page_a = loaded.get("pageaaaa")[2]
    assert real.tie(scan(sheet(page_a, "pageaaaa", top_code="pagebbbb")), loaded)[1] == "conflicting_codes"
    assert real.tie(scan(sheet(page_a, "pageaaaa", payload="OTHERSET-{}")), loaded)[1] == "code_of_another_set"


def test_the_screen_before_printing_counts_lines_without_text(sources):
    root, _ = sources
    from experiments.pdf_line_pairs import screen

    result = screen.screen(root / "clearance.json", root, FONTS)
    assert result["totals"] == {"sources": 2, "pages": 2, "pages_with_lines": 2,
                                "lines_accepted": len(SENTENCES) + len(OTHER)}
    assert not any(s in json.dumps(result, ensure_ascii=False) for s in SENTENCES + OTHER)
