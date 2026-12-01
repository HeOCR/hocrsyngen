"""Two campaigns' page ids and print records, on made-up records and codes only."""
import json

import pytest

for name in ("reportlab", "pypdfium2", "bidi", "cv2", "pyarrow", "numpy"):
    pytest.importorskip(name)

import cv2
import numpy as np

from experiments.pdf_line_pairs import build, intake, register

PCT, PCT_B, PH, PH_B = "PCT1-AAAA22", "PCT1-BBBB33", "PH1-AB12", "PH1-ZZ99"
SHA = "a" * 64
PH1_RECORD = "heocr.ph1.train_print_record.v1"
CLEARANCE = {"files": [{"sha256": SHA, "source_id": "made-up", "pages_excluded": []}]}


def record(tmp_path, name, schema, ids, **changes):
    path = tmp_path / f"{name}.json"
    pages = [{"page_id": p, "source_pdf_sha256": SHA, "source_page": n} for n, p in enumerate(ids, 1)]
    path.write_text(json.dumps({"schema": schema, "dry_run": False, "pages": pages} | changes))
    return path


def test_each_print_record_schema_takes_its_own_id_form(tmp_path):
    for schema, ids in ((intake.PRINT_RECORD, [PCT, PCT_B]), (PH1_RECORD, [PH, PH_B])):
        pages, digests = intake.print_pages([record(tmp_path, "ok", schema, ids)], CLEARANCE)
        assert [p["page_id"] for p in pages] == ids and [p["page"] for p in pages] == [1, 2] and len(digests) == 1
    for schema, bad in ((PH1_RECORD, PCT), (intake.PRINT_RECORD, PH), (PH1_RECORD, "PH1-AB123"),
                        (PH1_RECORD, "PH1-ab12"), (PH1_RECORD, "PH2-AB12"), (intake.PRINT_RECORD, "PCT1-0OI1AA")):
        with pytest.raises(ValueError, match="malformed"):
            intake.print_pages([record(tmp_path, "bad", schema, [bad])], CLEARANCE)
    with pytest.raises(ValueError, match="one campaign"):
        intake.print_pages([record(tmp_path, "a", intake.PRINT_RECORD, [PCT]), record(tmp_path, "b", PH1_RECORD, [PH])],
                           CLEARANCE)
    with pytest.raises(ValueError, match="print record"):
        intake.print_pages([record(tmp_path, "c", "heocr.ph1.print_record.v1", [PH])], CLEARANCE)
    with pytest.raises(ValueError, match="dry-run"):
        intake.print_pages([record(tmp_path, "d", PH1_RECORD, [PH], dry_run=True)], CLEARANCE)


@pytest.mark.parametrize("page_id, payloads, want", [
    # the first campaign: as before
    (PCT, set(), None), (PCT, {PCT}, None), (PCT, {PCT, "https://example.org/x"}, None), (PCT, {"PCT1-xyz"}, None),
    (PCT, {PCT_B}, "code_disagrees_with_intake"), (PCT, {PCT, PCT_B}, "code_disagrees_with_intake"),
    (PCT, {PH}, "another_set_code"), (PCT, {PCT, "ABC-1234"}, "another_set_code"), (PCT, {"PCT1-AAAA2222"}, None),
    # the second: its own id only; another of its ids disagrees; any other set's code is refused
    (PH, set(), None), (PH, {PH}, None), (PH, {PH, "https://example.org/x"}, None),
    (PH, {PH_B}, "code_disagrees_with_intake"), (PH, {PH, PH_B}, "code_disagrees_with_intake"),
    (PH, {PCT}, "another_set_code"), (PH, {PH, PCT}, "another_set_code"), (PH, {"PH2-AB12"}, "another_set_code"),
    (PH, {"ABC-1234"}, "another_set_code"), (PH, {"PH1-AB123"}, "another_set_code"),
    (PH, {"PCT1-AAAA2222"}, "another_set_code"),
])
def test_what_a_readable_code_says(page_id, payloads, want):
    assert register.check_codes(payloads, page_id) == want


def test_a_page_id_of_no_campaign_is_an_error():
    with pytest.raises(ValueError):
        register.check_codes(set(), "XYZ-1234")


def test_a_printed_code_of_the_second_campaign_is_read_and_accepted():
    code = cv2.QRCodeEncoder_create().encode(PH)
    code = cv2.resize(code, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    sheet = np.full((900, 700), 255, np.uint8)
    sheet[-code.shape[0] - 40:-40, 60:60 + code.shape[1]] = code
    found = register.code_payloads(cv2.cvtColor(sheet, cv2.COLOR_GRAY2BGR))
    assert found == {PH} and register.check_codes(found, PH) is None
    assert register.check_codes(found, PH_B) == "code_disagrees_with_intake"
    assert register.check_codes(found, PCT) == "another_set_code"


ACCEPTED = {"script_sha256": "1" * 64, "people_script_sha256": "2" * 64}
PINS = {**{k: "3" * 64 for k in intake.PH1_PINNED}, **{k: ["4" * 64] for k in intake.PH1_PINNED_LISTS},
        "consent_record_sha256": "3" * 64, "collection_record_sha256": None}


def intake_folder(tmp_path, schema, page_id, kind="scan", source=None, method="qr", name="in", **changes):
    folder = tmp_path / name
    data = b"made-up capture bytes"
    digest = intake.sha(data)
    source = source or (intake.PH1_SOURCES[kind] if schema == intake.PH1_SCHEMA else "scan:batch-01")
    target = folder / "kept" / source.replace(":", "-")
    target.mkdir(parents=True)
    (target / f"{digest[:16]}.png").write_bytes(data)
    row = {"source": source, "kind": kind, "outcome": "kept", "page_id": page_id, "match_method": method,
           "sanitized_sha256": digest, "suffix": ".png"}
    record = {"schema": schema, **ACCEPTED, "print_records_sha256": ["5" * 64], "files": [row]}
    record |= (PINS if schema == intake.PH1_SCHEMA else {"consents_sha256": "6" * 64}) | changes
    (folder / "intake-record.json").write_text(json.dumps({k: v for k, v in record.items() if v != "ABSENT"}))
    return folder


def read(folder, page_id):
    return intake.kept_captures(folder, {page_id}, {"5" * 64}, ACCEPTED)[0]


def test_each_campaigns_captures_come_in_its_own_record(tmp_path):
    for schema, page_id, kind in ((intake.SCHEMA, PCT, "scan"), (intake.PH1_SCHEMA, PH, "scan"),
                                  (intake.PH1_SCHEMA, PH, "phone")):
        got = read(intake_folder(tmp_path, schema, page_id, kind, name=f"ok-{page_id}-{kind}"), page_id)
        assert [(c.page_id, c.kind) for c in got] == [(page_id, kind)] and got[0].read()
    for n, (schema, page_id) in enumerate(((intake.SCHEMA, PH), (intake.PH1_SCHEMA, PCT))):
        with pytest.raises(ValueError, match="campaign"):
            read(intake_folder(tmp_path, schema, page_id, name=f"crossed-{n}"), page_id)
    with pytest.raises(ValueError, match="one campaign"):
        intake.kept_captures(tmp_path / "absent", {PH, PCT}, set(), ACCEPTED)       # before anything is opened


@pytest.mark.parametrize("changes", [
    {"capture_list_sha256": "ABSENT"}, {"train_list_sha256": "x"}, {"consent_record_sha256": "x"},
    {"consent_record_sha256": "ABSENT"}, {"clean_exclusions_sha256": "ABSENT"}, {"stage_manifests_sha256": []}, {"ph1_intake_sha256": "4" * 64},
    {"collection_record_sha256": "ABSENT"}, {"collection_record_sha256": "x"},
], ids=lambda c: next(iter(c)))
def test_the_adapter_record_must_pin_its_inputs(tmp_path, changes):
    with pytest.raises(ValueError, match="pin every input"):
        read(intake_folder(tmp_path, intake.PH1_SCHEMA, PH, **changes), PH)


@pytest.mark.parametrize("method", ["qr", "qr_vision", "owner_tie", "ops_visual"])
def test_a_code_tie_or_the_owners_tie_is_taken(tmp_path, method):
    got = read(intake_folder(tmp_path, intake.PH1_SCHEMA, PH, method=method, name=f"m-{method}"), PH)
    assert [(c.page_id, c.match_method) for c in got] == [(PH, method)]


def test_the_consent_record_sha_is_optional_but_in_form(tmp_path):
    for n, value in enumerate((None, "7" * 64)):
        got = read(intake_folder(tmp_path, intake.PH1_SCHEMA, PH, consent_record_sha256=value, name=f"c-{n}"), PH)
        assert [c.page_id for c in got] == [PH]


@pytest.mark.parametrize("changes", [{"method": "manual"}, {"method": "image"}, {"source": "scan:batch-01"},
                                     {"kind": "scan", "source": "ph1:phone"}, {"method": "owner-tie"}, {"method": "Owner_Tie"}, {"method": "ops-visual"}, {"method": "visual"},
                                     {"method": "owner_tie ", "source": "ph1:phone"}], ids=str)
def test_only_code_tied_rows_in_form_are_taken(tmp_path, changes):
    with pytest.raises(ValueError, match="in form"):
        read(intake_folder(tmp_path, intake.PH1_SCHEMA, PH, **changes), PH)
