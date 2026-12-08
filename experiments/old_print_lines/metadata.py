"""Read only annotation columns of the pinned line-pair release."""

from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import io
import json
from pathlib import Path
import re
import struct
import time

from huggingface_hub import HfApi
import requests

REPO = "HeOCR/hebrew-print-line-pairs"
REVISION = "ecf72c55ccfb71ce755c1aa4f7eca526abba5782"
COLUMNS = {
    "id", "bbox", "scan_page", "scan_url", "source_id", "scan_file",
    "scan_digest", "scan_sha1", "transcription_id", "image_sha256",
    "image_licence_basis", "image_licence_page", "wikisource_page",
    "wikisource_page_id", "tags", "text",
}


class AnnotationRanges(io.RawIOBase):
    """A Parquet range reader that rejects reads beyond approved column chunks."""

    def __init__(self, path, size):
        self.session = requests.Session()
        self.url = f"https://huggingface.co/datasets/{REPO}/resolve/{REVISION}/{path}"
        self.size = size
        self.position = 0
        self.blocks = []

    def close(self):
        self.session.close()
        super().close()

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=0):
        self.position = (0, self.position, self.size)[whence] + offset
        return self.position

    def fetch(self, start, stop):
        if not 0 <= start < stop <= self.size:
            raise ValueError("invalid Parquet range")
        headers = {"Range": f"bytes={start}-{stop - 1}", "Accept-Encoding": "identity"}
        for attempt in range(3):
            try:
                with self.session.get(self.url, headers=headers, stream=True, timeout=25) as response:
                    expected = f"bytes {start}-{stop - 1}/{self.size}"
                    if response.status_code != 206 or response.headers.get("Content-Range") != expected:
                        raise ValueError(f"Parquet server returned HTTP {response.status_code} for a range")
                    data = response.content
                    if len(data) != stop - start:
                        raise ValueError("incomplete Parquet range")
                    return data
            except (requests.RequestException, ValueError):
                if attempt == 2:
                    raise
                time.sleep(attempt + 1)

    def footer(self):
        import pyarrow.parquet as pq

        trailer = self.fetch(self.size - 8, self.size)
        length, magic = struct.unpack("<I4s", trailer)
        if magic != b"PAR1" or not 0 < length < min(16_000_000, self.size - 8):
            raise ValueError("invalid Parquet footer")
        footer = self.fetch(self.size - 8 - length, self.size - 8)
        return pq.read_metadata(io.BytesIO(b"PAR1" + footer + trailer))

    def prepare(self, group, columns):
        spans = []
        for index in range(group.num_columns):
            chunk = group.column(index)
            if chunk.path_in_schema.split(".")[0] not in columns:
                continue
            start = min(chunk.dictionary_page_offset or chunk.data_page_offset, chunk.data_page_offset)
            spans.append((start, start + chunk.total_compressed_size))
        ranges = []
        for start, stop in sorted(spans):
            if ranges and ranges[-1][1] == start:
                ranges[-1] = (ranges[-1][0], stop)
            else:
                ranges.append((start, stop))
        self.blocks = [(start, stop, self.fetch(start, stop)) for start, stop in ranges]

    def read(self, size=-1):
        start = self.position
        stop = self.size if size < 0 else min(self.size, start + size)
        if start == stop:
            return b""
        for left, right, data in self.blocks:
            if left <= start <= stop <= right:
                self.position = stop
                return data[start - left:stop - left]
        raise ValueError("Parquet attempted to read outside annotation columns")


def part_name(path):
    match = re.match(r"v2/(p\d+b?)-", path)
    return match[1] if match else "default"


def extract(shard, work):
    import pyarrow.parquet as pq

    part = part_name(shard.rfilename)
    name = shard.rfilename.replace("/", "_")
    target = work / f"{name}.jsonl"
    temporary = target.with_suffix(".tmp")
    counts = Counter()
    with AnnotationRanges(shard.rfilename, shard.size) as source:
        metadata = source.footer()
        parquet = pq.ParquetFile(source, metadata=metadata, pre_buffer=False)
        columns = COLUMNS.intersection(parquet.schema_arrow.names)
        with temporary.open("w", encoding="utf-8") as sink:
            for index in range(metadata.num_row_groups):
                source.prepare(metadata.row_group(index), columns)
                table = parquet.read_row_group(index, columns=sorted(columns), use_threads=False)
                for row in table.to_pylist():
                    counts["rows"] += 1
                    for field in ("bbox", "scan_page", "scan_url", "source_id"):
                        counts[field] += row.get(field) is not None
                    counts["native_page_sha256"] += native_page(row)
                    counts["pd_il"] += row.get("image_licence_basis") == "pd_il"
                    counts["named_region"] += region(row, part) != "body"
                    sink.write(json.dumps({"part": part, **row}, ensure_ascii=False) + "\n")
        temporary.replace(target)
    return part, counts


def native_page(row):
    return bool(re.fullmatch(r"[a-f0-9]{64}", row.get("scan_digest") or "")
                and re.fullmatch(r"https://archive\.org/download/[^?#]+\.jp2", row.get("scan_url") or ""))


def region(row, part):
    for tag in row.get("tags") or ():
        if tag.startswith("region:"):
            return tag.split(":", 1)[1]
    if part == "p2":
        witness = row["transcription_id"].split(":", 1)[-1]
        for name in ("Rashi", "Rashbam", "Tosafot", "Ran", "Rabbeinu Gershom", "Mefaresh"):
            if re.match(rf"{name}\b", witness, re.I):
                return name.lower().replace(" ", "_")
        return "gemara"
    return "body"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("work", type=Path)
    parser.add_argument("--part", nargs="+")
    parser.add_argument("--workers", type=int, default=8)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    release = HfApi(token=False).dataset_info(REPO, revision=REVISION, files_metadata=True)
    if release.sha != REVISION:
        raise ValueError("unexpected line-pair revision")
    shards = [shard for shard in release.siblings
              if shard.rfilename.endswith(".parquet")
              and (not args.part or part_name(shard.rfilename) in args.part)]
    totals = {}
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(extract, shard, args.work): shard for shard in shards}
        from concurrent.futures import as_completed
        for future in as_completed(futures):
            shard = futures[future]
            part, counts = future.result()
            totals.setdefault(part, Counter()).update(counts)
            print(shard.rfilename, dict(counts), flush=True)
    print(json.dumps(totals, sort_keys=True))


if __name__ == "__main__":
    main()
