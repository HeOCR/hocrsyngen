"""The only way a real capture gets in: the files an intake run kept, bound by digest to its `intake-record.json`.

Intake (a separate program) handles consent, location removal, the tie to a printed page, and the face and person check
that is the gate. This reader accepts its record only from the intake scripts the caller names as accepted, only with
the very print records that run used, and opens only the files the record lists as kept.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path

from . import register

SCHEMA, PRINT_RECORD = "heocr.pctrain1.intake.v1", "heocr.pctrain1.print_record.v1"
# a print record's schema says which campaign's page ids it may hold
PRINT_RECORDS = {PRINT_RECORD: "PCT1", "heocr.ph1.train_print_record.v1": "PH1"}
KINDS = {"scan": "real_scan", "phone": "real_phone"}
SUFFIXES = {".jpg", ".png", ".heic", ".heif"}
_SHA = re.compile(r"[0-9a-f]{64}")
_FOLDER = re.compile(r"T\d{2}|scan:batch-\d{2}")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Capture:
    path: Path
    sha256: str
    kind: str
    page_id: str
    match_method: str

    def read(self) -> bytes:
        data = self.path.read_bytes()
        if sha(data) != self.sha256:
            raise ValueError("a kept file differs from the intake record")
        return data


def print_pages(record_paths, clearance, allow_dry_run=False) -> tuple[list[dict], set[str]]:
    """([{page_id, source_id, page}], the records' digests); each printed page's source must be cleared once."""
    by_sha = {}
    for entry in clearance["files"]:
        by_sha.setdefault(entry["sha256"], []).append(entry)
    pages, seen, digests, campaigns = [], set(), set(), set()
    for path in record_paths:
        data = Path(path).read_bytes()
        digests.add(sha(data))
        record = json.loads(data)
        if record.get("schema") not in PRINT_RECORDS or not record.get("pages"):
            raise ValueError("expected a print record")
        campaigns.add(PRINT_RECORDS[record["schema"]])
        if len(campaigns) > 1:
            raise ValueError("one run takes one campaign's print records")
        form = register.CAMPAIGN_CODES[PRINT_RECORDS[record["schema"]]]
        if record.get("dry_run") is not False and not allow_dry_run:
            raise ValueError("nothing was printed from a dry-run print record")
        for row in record["pages"]:
            found = by_sha.get(row["source_pdf_sha256"], [])
            if not form.fullmatch(str(row["page_id"])) or row["page_id"] in seen or len(found) != 1:
                raise ValueError("a printed page's id is malformed or repeated, or its source isn't cleared exactly once")
            if row["source_page"] in set(found[0].get("pages_excluded", [])):
                raise ValueError("an excluded source page was printed")
            seen.add(row["page_id"])
            pages.append({"page_id": row["page_id"], "source_id": found[0]["source_id"], "page": row["source_page"]})
    return pages, digests


def kept_captures(intake_dir, page_ids: set[str], print_record_digests: set[str], accepted: dict):
    """(captures, the intake record's digest). `accepted` pins `script_sha256` and `people_script_sha256`.

    Stops, with nothing opened, if the record doesn't match or the kept folder holds anything the record doesn't list.
    """
    if any(register.campaign(p) != "PCT1" for p in page_ids):
        raise ValueError("this intake record is PC-TRAIN1's; another campaign's captures need a record of their own")
    root = Path(intake_dir)
    data = (root / "intake-record.json").read_bytes()
    record = json.loads(data)
    if record.get("schema") != SCHEMA:
        raise ValueError("expected an intake record")
    for key in ("script_sha256", "people_script_sha256"):
        if not _SHA.fullmatch(str(accepted.get(key))) or record.get(key) != accepted[key]:
            raise ValueError(f"the intake record's {key} isn't the accepted one")
    if set(record.get("print_records_sha256") or []) != print_record_digests:
        raise ValueError("the print records aren't the ones intake used")
    captures, listed = [], set()
    for row in record["files"]:
        if row.get("outcome") != "kept":
            continue
        source, digest, suffix = str(row.get("source")), str(row.get("sanitized_sha256")), row.get("suffix")
        if (row.get("kind") not in KINDS or not _FOLDER.fullmatch(source) or not _SHA.fullmatch(digest)
                or suffix not in SUFFIXES or row.get("page_id") not in page_ids):
            raise ValueError("a kept row of the intake record isn't in form")
        if row["kind"] == "phone" and not _SHA.fullmatch(str(record.get("consents_sha256"))):
            raise ValueError("kept phone photos, but the intake record binds no consent file")
        path = root / "kept" / source.replace("scan:", "scan-") / f"{digest[:16]}{suffix}"
        if path in listed:
            raise ValueError("the intake record lists a kept file twice")
        listed.add(path)
        captures.append(Capture(path, digest, row["kind"], row["page_id"], str(row.get("match_method"))))
    entries = list((root / "kept").rglob("*")) if (root / "kept").is_dir() else []
    if any(e.is_symlink() for e in entries) or {e for e in entries if not e.is_dir()} != listed:
        raise ValueError("the kept folder differs from the intake record's kept files")
    return captures, sha(data)
