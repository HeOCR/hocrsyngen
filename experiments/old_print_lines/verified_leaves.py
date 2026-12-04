"""Prepare and build gated shards from individually addressed public-domain leaves."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
import math
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import unquote, urlsplit

import requests

from acquire import ArchiveSource, MAX_SCAN_BYTES
from archive_ranges import RemoteZip, RangeUnavailable, unpack_member
from build import ordinal_aliases, region, rows, write_row
from leaf_catalog import parquet_rows
from shards import across_books, make_shard, sha_file


def annotation_key(part, address, document_digest, ordinal, filename=""):
    file_key = (filename.removeprefix("File:").removeprefix("Index:") if not address else "")
    return part, address, document_digest, ordinal, file_key


def leaf_index(catalogues, parts):
    leaves = {}
    for catalogue in catalogues:
        with gzip.open(catalogue, "rt", encoding="utf-8") as stream:
            for line in stream:
                leaf = json.loads(line)
                if leaf["part"] in parts:
                    key = annotation_key(leaf["part"], leaf["document"], leaf["document_digest"], leaf["pdf_ordinal"], leaf["book"])
                    previous = leaves.setdefault(key, leaf)
                    if previous != leaf:
                        raise ValueError(f'conflicting evidence for {leaf["id"]}')
    return leaves


def prepare(catalogues, parts, work, development_books, limit):
    leaves = leaf_index(catalogues, parts)
    columns = {"id", "text", "bbox", "source_id", "transcription_id", "image_sha256",
               "scan_url", "scan_digest", "scan_sha1", "scan_file", "scan_page", "image_licence_basis"}
    pages = {}
    annotations = defaultdict(dict)
    for part, row in parquet_rows(parts, columns):
        if row.get("image_licence_basis") != "pd_il" or not row.get("bbox"):
            continue
        key = annotation_key(part, row.get("scan_url") or "", row.get("scan_digest") or row.get("scan_sha1") or "",
                             row.get("scan_page"), row.get("scan_file") or "")
        leaf = leaves.get(key)
        if leaf is None:
            continue
        box = tuple(row["bbox"])
        if len(box) != 4 or not 0 <= box[0] < box[2] or not 0 <= box[1] < box[3]:
            continue
        page = pages.setdefault(leaf["id"], {**leaf, "split": "dev" if leaf["book"] in development_books else "train"})
        if any(page[field] != leaf[field] for field in ("book", "leaf", "leaf_url", "mapping")):
            raise ValueError(f'catalogue entries disagree on physical page {leaf["id"]}')
        annotations[page["id"]].setdefault(box, {**row, "region": region(row, part)})
    work.mkdir(parents=True, exist_ok=True)
    with (work / "candidates.jsonl").open("x", encoding="utf-8") as candidates, \
            (work / "units.jsonl").open("x", encoding="utf-8") as units:
        for index, page in enumerate(across_books(pages.values())):
            if limit and index >= limit:
                break
            source = {"source_id": page["book"], "scan_url": page["leaf_url"]}
            if page["mapping"] == "commons_pinned_file_page_render":
                source["leaf_1based"] = page["leaf"]
            else:
                source.update(ia_identifier=page["book"], leaf_1based=page["leaf"] + 1)
            pins = {"source_image_sha256": page["leaf_sha256"]} if page.get("leaf_sha256") else {}
            ordered = sorted(annotations[page["id"]].values(), key=lambda r: r["id"])
            write_row(units, {"id": page["id"], "source": source, "pins": pins,
                              "lines": ordinal_aliases(page["book"], page["leaf"]) + [
                {"id": line["id"], "text": line["text"], "item_id": line["id"],
                 "source": {"source_id": line.get("source_id") or page["book"],
                            "transcription_id": line.get("transcription_id")},
                 "pins": {"crop_sha256": line["image_sha256"]} if line.get("image_sha256") else {}}
                for line in ordered]})
            write_row(candidates, {**page, "scan_url": page["leaf_url"], "image_licence_basis": "pd_il",
                                  "lines": [{"id": line["id"], "bbox": line["bbox"], "region": line["region"],
                                             "reading_order": i} for i, line in enumerate(ordered)]})


def checked_raster(page, grid):
    if (not re.fullmatch(r"oldprint-[0-9a-f]{24}", page.get("id", ""))
            or not re.fullmatch(r"[0-9a-f]{40}", page.get("gate_revision", "")) or not re.fullmatch(
                r"[0-9a-f]{64}", page.get("gate_input_sha256", ""))):
        raise ValueError("rendering requires the approved page list")
    record = grid.get(page["id"], grid.get(page["document_digest"]))
    if record is None:
        return None
    rotation = record.get("rotation", 0)
    sx, sy = record.get("scale", [1, 1])
    dx, dy = record.get("offset", [0, 0])
    if rotation not in (0, 90, 180, 270) or not (0 < sx <= 4 and 0 < sy <= 4 and math.isfinite(dx) and math.isfinite(dy)):
        raise ValueError("invalid documented raster transform")
    lines = []
    for item in page["lines"]:
        left, top, right, bottom = item["bbox"]
        box = [math.floor(left * sx + dx), math.floor(top * sy + dy),
               math.ceil(right * sx + dx), math.ceil(bottom * sy + dy)]
        lines.append({**item, "annotation_bbox": item["bbox"], "bbox": box})
    return {**page, "raster_rotation": rotation, "lines": lines,
            **({"scan_sha256": record["scan_sha256"]} if "scan_sha256" in record else {})}


def verified_member(page, caches, source):
    url, member_name = page["leaf_url"].split(".zip/", 1)
    url += ".zip"
    if url not in caches:
        archive = RemoteZip(source, url)
        caches[url] = archive, {entry.name: entry for entry in archive.directory()}
    archive, members = caches[url]
    member = members.get(unquote(member_name))
    if (member is None or archive.etag != page["archive_etag"]
            or member.size != page["leaf_bytes"] or f"{member.crc32:08x}" != page["leaf_crc32"]):
        raise RangeUnavailable("pinned ZIP member has changed")
    return unpack_member(member, archive.read(member.offset, member.end))


class CommonsLeaves:
    def __init__(self):
        self.http = requests.Session()
        self.http.headers["User-Agent"] = "HeOCR leaf builder (https://github.com/HeOCR/hocrsyngen)"
        self.stopped = False

    def fetch(self, page, path):
        digest = page.get("scan_sha256", "")
        if self.stopped:
            return "commons_stopped"
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            return "commons_needs_raster_pin"
        url = urlsplit(page["leaf_url"])
        if (url.scheme != "https" or url.netloc not in {"upload.wikimedia.org", "thumb.wikimedia.org"}
                or url.query or url.fragment):
            raise ValueError("the Commons raster URL is outside the verified thumbnail route")
        time.sleep(0.6)
        with self.http.get(url.geturl(), stream=True, allow_redirects=False, timeout=(10, 20)) as res:
            if res.status_code in (403, 429):
                self.stopped = True
                return "commons_stopped"
            if res.status_code != 200:
                return "commons_unavailable"
            data = bytearray()
            for chunk in res.iter_content(128 * 1024):
                data.extend(chunk)
                if len(data) > MAX_SCAN_BYTES:
                    return "commons_oversize"
        if hashlib.sha256(data).hexdigest() != digest:
            return "commons_sha_changed"
        path.write_bytes(data)
        return "downloaded"


def render(approved, geometry, output, batch_size, jobs, start_batch):
    grid = json.loads(geometry.read_text(encoding="utf-8"))
    source = ArchiveSource(delay=0.6)
    commons = CommonsLeaves()
    # Reuse the live ZIP directory between neighbouring pages but keep the cache bounded by batches.
    counts = Counter()
    output.mkdir(parents=True, exist_ok=True)
    for index, batch in enumerate(page_batches(rows(approved), batch_size)):
        if index < start_batch:
            continue
        archive = output / f"leaves-{index:04d}.tar"
        if archive.exists():
            raise FileExistsError(archive)
        caches = {}
        available = []
        with tempfile.TemporaryDirectory(dir=output) as directory:
            raw = Path(directory)
            for page in batch:
                checked = checked_raster(page, grid)
                if checked is None:
                    counts["grid_unverified"] += 1
                    continue
                if page["mapping"] == "commons_pinned_file_page_render":
                    try:
                        outcome = commons.fetch(checked, raw / f'{page["id"]}.jp2')
                    except requests.RequestException:
                        outcome = "commons_unavailable"
                    if outcome == "downloaded":
                        available.append(checked)
                    else:
                        counts[outcome] += 1
                    continue
                if source.stopped.is_set():
                    counts["source_stopped"] += 1
                    continue
                if page.get("leaf_sha256"):
                    checked["scan_sha256"] = page["leaf_sha256"]
                    if source.fetch(checked, raw) != "downloaded":
                        counts["source_unavailable"] += 1
                        continue
                else:
                    try:
                        data = verified_member(page, caches, source)
                    except (RangeUnavailable, requests.RequestException):
                        counts["source_unavailable"] += 1
                        continue
                    checked["scan_sha256"] = hashlib.sha256(data).hexdigest()
                    (raw / f'{page["id"]}.jp2').write_bytes(data)
                available.append(checked)
            if available:
                pending = archive.with_suffix(".partial")
                try:
                    result = make_shard(available, raw, pending, ["downloaded"] * len(available), jobs=jobs)
                    digest = sha_file(pending)
                    pending.replace(archive)
                finally:
                    pending.unlink(missing_ok=True)
                print(json.dumps({"shard": archive.name, "sha256": digest, **result["counts"]}), flush=True)
    print(json.dumps(dict(counts), sort_keys=True), flush=True)


def page_batches(pages, size):
    batch = []
    for page in pages:
        batch.append(page)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    commands = cli.add_subparsers(dest="command", required=True)
    select = commands.add_parser("prepare")
    select.add_argument("work", type=Path)
    select.add_argument("--catalogue", type=Path, nargs="+", required=True)
    select.add_argument("--parts", nargs="+", default=["default", "p1", "p3", "p4", "p4b", "p5", "p7"])
    select.add_argument("--dev-books", type=Path, required=True)
    select.add_argument("--limit", type=int, default=3000)
    build = commands.add_parser("render")
    build.add_argument("approved", type=Path)
    build.add_argument("geometry", type=Path)
    build.add_argument("output", type=Path)
    build.add_argument("--batch-size", type=int, choices=range(1, 129), default=64)
    build.add_argument("--jobs", type=int, choices=range(1, 17), default=1)
    build.add_argument("--start-batch", type=int, default=0)
    args = cli.parse_args()
    if args.command == "prepare":
        prepare(args.catalogue, set(args.parts), args.work, set(args.dev_books.read_text().splitlines()), args.limit)
    else:
        render(args.approved, args.geometry, args.output, args.batch_size, args.jobs, args.start_batch)


if __name__ == "__main__":
    main()
