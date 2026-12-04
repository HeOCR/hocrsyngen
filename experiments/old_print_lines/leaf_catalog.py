"""Resolve individual scan addresses using only the pinned public dataset and source metadata."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path
import re
import time
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit
import xml.etree.ElementTree as ET

from huggingface_hub import HfApi
import pyarrow.parquet as pq
import requests

from acquire import ArchiveSource
from archive_ranges import RangeUnavailable, RemoteZip
from metadata import AnnotationRanges, REPO, REVISION, native_page, part_name


class Unverified(ValueError):
    pass


def parquet_rows(configs, columns):
    dataset = HfApi(token=False).dataset_info(REPO, revision=REVISION, files_metadata=True)
    if dataset.sha != REVISION:
        raise ValueError("line-pair release does not match its pin")
    for shard in dataset.siblings:
        part = part_name(shard.rfilename)
        if not shard.rfilename.endswith(".parquet") or part not in configs:
            continue
        with AnnotationRanges(shard.rfilename, shard.size) as source:
            footer = source.footer()
            parquet = pq.ParquetFile(source, metadata=footer, pre_buffer=False)
            picked = columns.intersection(parquet.schema_arrow.names)
            for index in range(footer.num_row_groups):
                source.prepare(footer.row_group(index), picked)
                for row in parquet.read_row_group(index, columns=sorted(picked), use_threads=False).to_pylist():
                    yield part, row


class Sources:
    def __init__(self):
        self.archive = ArchiveSource(delay=0.45)
        self.commons = requests.Session()
        self.commons.headers['User-Agent'] = 'HeOCR leaf catalogue (https://github.com/HeOCR/hocrsyngen)'
        self.commons_refused = False
        self.commons_files = {}
        self.ia_metadata = {}

    def ia_get(self, url):
        for _ in range(4):
            address = urlsplit(url)
            host = address.hostname or ""
            if address.scheme != "https" or not (host == "archive.org" or host.endswith(".archive.org")):
                raise Unverified("unverified_source_metadata_redirect")
            if not self.archive.reserve_request():
                raise Unverified(self.archive.refusal)
            with self.archive.session().get(url, stream=True, timeout=25, allow_redirects=False) as response:
                if response.status_code in (403, 429):
                    self.archive.refusal = f"source_http_{response.status_code}"
                    self.archive.stopped.set()
                    raise Unverified(self.archive.refusal)
                if response.is_redirect:
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status_code != 200:
                    raise Unverified("source_metadata_unavailable")
                data = bytearray()
                for block in response.iter_content(65536):
                    data.extend(block)
                    if len(data) > 8_000_000:
                        raise Unverified("source_metadata_too_large")
                return bytes(data)
        raise Unverified("source_metadata_redirect_limit")

    def ia_file(self, item, file):
        data = self.ia_get(f"https://archive.org/download/{quote(item, safe='')}/{quote(file['name'], safe='')}")
        if not file.get("sha1") or hashlib.sha1(data).hexdigest() != file["sha1"]:
            raise Unverified("source_metadata_sha_changed")
        return data

    def archive_book(self, item, filename, digest):
        if item not in self.ia_metadata:
            raw = self.ia_get(f"https://archive.org/metadata/{quote(item, safe='')}")
            self.ia_metadata[item] = {file["name"]: file for file in json.loads(raw)["files"]}
        files = self.ia_metadata[item]
        pdf = files.get(filename, {})
        if len(digest) == 40 and pdf.get("sha1") != digest:
            raise Unverified("source_document_sha_changed")
        if len(digest) != 40:
            raise Unverified("source_document_needs_sha256_metadata")

        originals = [file for file in files.values() if file.get("format") == "Single Page Processed JP2 ZIP"]
        derived = [file for file in originals if file.get("original") == filename]
        if len(derived) == 1:
            zip_file = derived[0]
            data = files.get(zip_file["name"].removesuffix("_jp2.zip") + "_scandata.xml")
            if not data:
                raise Unverified("original_pdf_needs_scandata")
            xml = ET.fromstring(self.ia_file(item, data))
            leaves = [int(x.attrib["leafNum"]) for x in xml.findall(".//pageData/page")
                      if x.findtext("addToAccessFormats", "true").lower() == "true"]
            if not leaves or leaves != list(range(leaves[0], leaves[0] + len(leaves))):
                raise Unverified("original_pdf_leaf_order_ambiguous")
            evidence = "scan_stack_derived_from_pinned_pdf"
        elif pdf.get("source") == "derivative" and pdf.get("format") == "Text PDF":
            data = files.get(pdf.get("original"))
            if not data or data.get("format") != "Page Numbers JSON" or len(originals) != 1:
                raise Unverified("text_pdf_needs_same_source_page_numbers")
            zip_file = originals[0]
            metadata = json.loads(self.ia_file(item, data))
            if metadata.get("identifier") != item:
                raise Unverified("page_numbers_item_changed")
            leaves = [int(page["leafNum"]) for page in metadata["pages"]]
            evidence = "page_numbers_used_to_derive_pinned_pdf"
        else:
            raise Unverified("document_to_native_leaf_crosswalk_missing")
        if not leaves or len(leaves) != len(set(leaves)) or leaves != sorted(leaves):
            raise Unverified("leaf_order_ambiguous")

        url = f"https://archive.org/download/{quote(item, safe='')}/{quote(zip_file['name'], safe='')}"
        remote = RemoteZip(self.archive, url)
        stem = zip_file["name"].removesuffix("_jp2.zip")
        members = {}
        for member in remote.directory():
            match = re.fullmatch(fr'{re.escape(stem)}_jp2/{re.escape(stem)}_(\d+)\.jp2', member.name)
            if match:
                members[int(match[1])] = member
        if len(members) != int(zip_file.get("filecount", -1)) or not set(leaves) <= members.keys():
            raise Unverified("native_zip_members_do_not_match_leaf_order")
        for ordinal, leaf in enumerate(leaves, 1):
            member = members[leaf]
            yield ordinal, {"book": item, "leaf": leaf, "leaf_url": f"{url}/{quote(member.name, safe='')}",
                            "leaf_bytes": member.size, "leaf_crc32": f"{member.crc32:08x}",
                            "archive_etag": remote.etag, "mapping": evidence,
                            "mapping_sha1": data["sha1"], "native_coordinates": "requires_raster_check"}

    def commons_page(self, filename, digest, ordinal):
        if self.commons_refused:
            raise Unverified("commons_refused")
        if not filename or not re.fullmatch(r"[a-f0-9]{40}", digest):
            raise Unverified("commons_file_or_digest_missing")
        key = filename, digest
        if key not in self.commons_files:
            time.sleep(0.45)
            query = {"action": "query", "format": "json", "formatversion": "2", "titles": f"File:{filename}",
                     "prop": "imageinfo", "iiprop": "url|sha1|size|mime", "iiurlwidth": "2048",
                     "iiurlparam": "page1-2048px"}
            with self.commons.get("https://commons.wikimedia.org/w/api.php", params=query, timeout=20) as response:
                if response.status_code in (403, 429):
                    self.commons_refused = True
                    raise Unverified("commons_refused")
                response.raise_for_status()
                page = response.json()["query"]["pages"][0]
                file = page.get("imageinfo", [{}])[0]
            thumbnail = urlsplit(file.get("thumburl", ""))
            canvas = re.search(r"/(?:lossy-)?page1-(?=\d+px-)", thumbnail.path)
            query_fields = {name for name, _ in parse_qsl(thumbnail.query, keep_blank_values=True)}
            if (file.get("sha1") != digest or thumbnail.scheme != "https"
                    or not query_fields <= {"utm_source", "utm_campaign", "utm_content"}
                    or thumbnail.hostname not in {"upload.wikimedia.org", "thumb.wikimedia.org"}
                    or file.get("mime") not in {"application/pdf", "image/vnd.djvu"}
                    or not isinstance(file.get("pagecount"), int) or not canvas):
                self.commons_files[key] = None
            else:
                self.commons_files[key] = thumbnail._replace(query=""), file["pagecount"], canvas.end() - 2
        match = self.commons_files[key]
        if match is None or not 1 <= ordinal <= match[1]:
            raise Unverified("commons_render_does_not_match_file_and_page")
        thumbnail, _, position = match
        path = thumbnail.path
        link = thumbnail._replace(path=path[:position] + str(ordinal) + path[position + 1:]).geturl()
        return {"book": filename, "leaf": ordinal, "leaf_url": link,
                "mapping": "commons_pinned_file_page_render", "mapping_sha1": digest,
                "native_coordinates": "requires_raster_check"}


def catalog(parts, output):
    columns = {"scan_page", "scan_url", "scan_digest", "scan_sha1", "scan_file", "image_licence_basis"}
    sources = Sources()
    pages = defaultdict(Counter)
    for part, row in parquet_rows(parts, columns):
        if isinstance(row.get("scan_page"), int) and row.get("image_licence_basis") == "pd_il":
            address = row.get("scan_url") or ""
            document = row.get("scan_digest") or row.get("scan_sha1") or ""
            pages[(part, address, document, row.get("scan_file") or "")][row["scan_page"]] += 1

    totals = defaultdict(Counter)
    books = {}
    priority = {part: index for index, part in enumerate(("p4b", "p3", "p1", "p4", "p5", "p7", "p2", "p6", "default"))}
    with gzip.open(output / "leaf-addresses.jsonl.gz", "wt", encoding="utf-8") as sink:
        for (part, address, digest, scan_file), ordinals in sorted(pages.items(), key=lambda pair: (priority[pair[0][0]], pair[0])):
            totals[part]["public_domain_pages"] += len(ordinals)
            parsed = urlsplit(address)
            path = [unquote(x) for x in parsed.path.split("/")[1:]]
            verified = {}
            try:
                if native_page({"scan_url": address, "scan_digest": digest}):
                    verified = {ordinal: {"book": path[1], "leaf": ordinal, "leaf_url": address,
                                          "leaf_sha256": digest, "mapping": "pinned_native_leaf",
                                          "native_coordinates": "original_annotation_grid"}
                                for ordinal in ordinals}
                elif parsed.hostname == "archive.org" and len(path) == 3 and path[0] == "download":
                    if sources.archive.stopped.is_set():
                        raise Unverified(sources.archive.refusal)
                    key = (path[1], path[2], digest)
                    if key not in books:
                        books[key] = dict(sources.archive_book(*key))
                    verified = books[key]
                elif not address or parsed.hostname == "upload.wikimedia.org":
                    filename = path[-1] if path else scan_file.removeprefix("File:").removeprefix("Index:")
                    for ordinal in ordinals:
                        try:
                            verified[ordinal] = sources.commons_page(filename, digest, ordinal)
                        except (Unverified, requests.RequestException) as error:
                            totals[part][str(error) if isinstance(error, Unverified) else "commons_request_failed"] += 1
                else:
                    raise Unverified("unsupported_source_document")
            except (Unverified, KeyError, ValueError, RangeUnavailable, requests.RequestException, ET.ParseError) as error:
                status = (str(error) if isinstance(error, Unverified) else
                          sources.archive.refusal or "source_metadata_incomplete")
                totals[part][status] += len(ordinals)
                continue
            for ordinal, count in sorted(ordinals.items()):
                leaf = verified.get(ordinal)
                if leaf is None:
                    totals[part]["ordinal_without_verified_member"] += 1
                    continue
                key = hashlib.sha256(leaf["leaf_url"].encode()).hexdigest()[:24]
                sink.write(json.dumps({"id": f"oldprint-{key}", "part": part, "document": address,
                                       "document_digest": digest, "pdf_ordinal": ordinal,
                                       "aligned_lines": count, **leaf}, sort_keys=True) + "\n")
                totals[part]["verified_leaf_addresses"] += 1
    (output / "leaf-inventory.json").write_text(json.dumps(totals, indent=2, sort_keys=True) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--parts", nargs="+", default=["default", "p1", "p2", "p3", "p4", "p4b", "p5", "p6", "p7"])
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    catalog(args.parts, args.output)


if __name__ == "__main__":
    main()
