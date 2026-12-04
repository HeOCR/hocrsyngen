"""Build, verify, publish and retire one approved page shard at a time."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import time

import cv2
from huggingface_hub import HfApi, hf_hub_url
import numpy as np
from PIL import Image
import requests

from acquire import ArchiveSource
from areas import classify, crop_record
from build import rows, select
from metadata import REVISION, native_page


def put_bytes(archive, name, data):
    record = tarfile.TarInfo(name)
    record.size = len(data)
    archive.addfile(record, io.BytesIO(data))


def encode(array, fmt="PNG", *, quality=94):
    out = io.BytesIO()
    image = Image.fromarray(array)
    if fmt == "CLASS":
        image = image.convert("P")
        image.putpalette([0, 0, 0, 215, 215, 215, 75, 170, 100] + [0, 0, 0] * 253)
        fmt = "PNG"
    if fmt == "JPEG":
        image.save(out, fmt, quality=quality)
    elif fmt == "WEBP":
        image.save(out, fmt, quality=quality, method=3)
    else:
        image.save(out, fmt, compress_level=2)
    return out.getvalue()


def page_raster(raw, page):
    data = (raw / f'{page["id"]}.jp2').read_bytes()
    if hashlib.sha256(data).hexdigest() != page["scan_sha256"]:
        raise ValueError("source image hash changed")
    long_edge = 2560 if page["split"] == "dev" else 1536
    with Image.open(io.BytesIO(data)) as image:
        source_width, source_height = image.size
        rotation = page.get("raster_rotation", 0)
        if rotation:
            image = image.rotate(rotation, expand=True)
            source_width, source_height = image.size
        elif page["split"] == "train" and max(image.size) >= 2 * long_edge:
            image.reduce = 1
        original = np.asarray(image.convert("L"))
    scale = min(1, long_edge / max(source_width, source_height))
    height, width = max(1, round(source_height * scale)), max(1, round(source_width * scale))
    gray = cv2.resize(original, (width, height), interpolation=cv2.INTER_AREA)
    lines = []
    for line in page["lines"]:
        x0, y0, x1, y1 = line["bbox"]
        if not 0 <= x0 < x1 <= source_width or not 0 <= y0 < y1 <= source_height:
            raise ValueError("annotation outside its pinned source")
        left, top = math.floor(x0 * width / source_width), math.floor(y0 * height / source_height)
        right, bottom = math.ceil(x1 * width / source_width), math.ceil(y1 * height / source_height)
        lines.append({**line, "source_bbox": line["bbox"], "bbox": [left, top, right, bottom],
                      "polygon": [[left, top], [right, top], [right, bottom], [left, bottom]]})
    return {**page, "lines": lines, "width": width, "height": height,
            "source_width": source_width, "source_height": source_height}, gray


def record_page(page, raw):
    page, gray = page_raster(raw, page)
    areas, columns, unknown = classify(page, gray)
    training = page["split"] == "train"
    extension = "webp" if training else "jpg"
    page = {**page, "source_revision": REVISION, "kind": "real_page", "unassigned_ink_fraction": unknown,
            "image": f'pages/{page["id"]}.{extension}', "area_mask": f'areas/{page["id"]}.png'}
    quality = 84 if training else 94
    data = encode(gray, "WEBP", quality=82) if training else encode(gray, "JPEG", quality=quality)
    page["image_sha256"] = hashlib.sha256(data).hexdigest()
    result = [(page, data, encode(areas, "CLASS"))]
    for role, box, lines in columns:
        crop = crop_record(page, role, box, lines)
        crop["image"] = f'regions/{crop["id"]}.jpg'
        crop["area_mask"] = f'areas/{crop["id"]}.png'
        x0, y0, x1, y1 = box
        data = encode(gray[y0:y1, x0:x1], "JPEG", quality=quality)
        crop["image_sha256"] = hashlib.sha256(data).hexdigest()
        result.append((crop, data, encode(areas[y0:y1, x0:x1], "CLASS")))
    return result


def make_shard(approved, raw, path, outcomes, jobs=2):
    counts = Counter(outcomes)
    usable = [page for page, status in zip(approved, outcomes, strict=True)
              if status in ("cached", "downloaded", "range_downloaded")]
    @contextmanager
    def records():
        if jobs == 1:
            yield map(lambda page: record_page(page, raw), usable)
        else:
            with ThreadPoolExecutor(max_workers=jobs) as pool:
                yield pool.map(lambda page: record_page(page, raw), usable)

    with tarfile.open(path, "w") as archive, records() as all_records:
        manifest = []
        for page_records in all_records:
            for page, image, area in page_records:
                put_bytes(archive, page["image"], image)
                put_bytes(archive, page["area_mask"], area)
                if page["kind"] == "real_page":
                    counts["pages"] += 1
                    counts[f'pages_{page["split"]}'] += 1
                else:
                    counts["complete_regions"] += 1
                    counts[f'complete_{page["lines"][0]["region"]}'] += 1
                manifest.append(page)
        index = {"counts": dict(counts), "page_ids": [p["id"] for p in manifest if p["kind"] == "real_page"]}
        put_bytes(archive, "manifest.jsonl",
                  "".join(json.dumps(p, ensure_ascii=False, sort_keys=True) + "\n" for p in manifest).encode())
        put_bytes(archive, "summary.json", json.dumps(index, sort_keys=True).encode())
    return index


def staged_shard(path, batch):
    """Recover a completed local archive if its private transfer was interrupted."""
    by_id = {page["id"]: page for page in batch}
    try:
        with tarfile.open(path, "r:") as archive:
            summary = json.load(archive.extractfile("summary.json"))
            pages = [json.loads(line) for line in archive.extractfile("manifest.jsonl")]
            exported = [page for page in pages if page["kind"] == "real_page"]
            if [page["id"] for page in exported] != summary["page_ids"]:
                return None
            for page in pages:
                with archive.extractfile(page["image"]) as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != page["image_sha256"]:
                        return None
                if not archive.getmember(page["area_mask"]).isfile():
                    return None
            if any(by_id[p["id"]]["scan_sha256"] != p["scan_sha256"] for p in exported):
                return None
            return summary
    except (OSError, KeyError, tarfile.TarError, TypeError, ValueError):
        return None


def sha_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def across_books(pages):
    books = defaultdict(deque)
    for page in sorted(pages, key=lambda p: hashlib.sha256(p["id"].encode()).digest()):
        books[page["book"]].append(page)
    queues = list(books.values())
    while queues:
        for book in queues:
            yield book.popleft()
        queues = [book for book in queues if book]


def batches(approved, size, consecutive=False, training_order=None):
    dev = [p for p in approved if p["split"] == "dev"]
    train = list(across_books(p for p in approved if p["split"] == "train"))
    if training_order:
        by_id = {p["id"]: p for p in train[size:]}
        if len(training_order) != len(by_id) or set(training_order) != set(by_id):
            raise ValueError("the ordered train list must cover every remaining candidate exactly once")
        train[size:] = [by_id[ident] for ident in training_order]
    elif consecutive:
        train[size:] = sorted(train[size:], key=lambda p: (p["book"], p["leaf"], p["id"]))
    groups = {"dev": dev, "train": train}
    # Stage one shard from every training book before finishing development acquisition.
    for split, index in [("dev", 0), ("train", 0)] + [
        (split, n) for split in ("dev", "train")
        for n in range(1, math.ceil(len(groups[split]) / size))
    ]:
        start = index * size
        batch = groups[split][start:start + size]
        if batch:
            yield split, index, batch


def write_index(path, counts, records, state):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"counts": counts, "shards": records, "state": state}, indent=2))
    temporary.replace(path)


class PrivateHub:
    def __init__(self, repo, token, lfs_clone=None):
        self.api = HfApi(token=token)
        self.session = requests.Session()
        self.session.headers["Authorization"] = f"Bearer {token}"
        self.repo = repo
        self.lfs_clone = lfs_clone.resolve() if lfs_clone else None
        if self.lfs_clone and self._git("remote", "get-url", "origin").strip() != (
                f"https://huggingface.co/datasets/{repo}.git"):
            raise ValueError("the Git LFS checkout must point to the same private dataset")
        with self.transfer():
            if not self.api.dataset_info(repo).private:
                raise ValueError("dataset must be private")

    @contextmanager
    def transfer(self):
        lock = os.environ.get("HEOCR_HUB_LOCK")
        if not lock:
            yield
            return
        with open(lock, "a", encoding="utf-8") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def _download(self, relative, revision, destination=None):
        url = hf_hub_url(self.repo, relative, repo_type="dataset", revision=revision)
        digest = hashlib.sha256()
        with self.session.get(url, stream=True, timeout=(15, 60)) as response:
            if not response.ok:
                raise ValueError(f"private artifact readback failed with HTTP {response.status_code}")
            for block in response.iter_content(512 * 1024):
                digest.update(block)
                if destination is not None:
                    destination.write(block)
        return digest.hexdigest()

    def download(self, relative, revision, destination=None):
        with self.transfer():
            return self._download(relative, revision, destination)

    def _git(self, *args, check=True):
        process = subprocess.run(["git", "-C", str(self.lfs_clone), *args],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, check=check)
        return process.stdout

    def _commit_lfs(self, path, relative, digest):
        target = self.lfs_clone / relative
        if target.resolve() != target or not target.is_relative_to(self.lfs_clone):
            raise ValueError("unsafe Git LFS staging path")
        pointer = self._git("show", f"HEAD:{relative}", check=False)
        if not re.search(rf"^oid sha256:{digest}$", pointer, flags=re.M):
            if self._git("status", "--porcelain"):
                raise ValueError("the Git LFS checkout contains unrelated changes")
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            self._git("add", "--", relative)
            pointer = self._git("show", f":{relative}")
            if not re.search(rf"^oid sha256:{digest}$", pointer, flags=re.M):
                raise ValueError("the staged Git LFS pointer has a different content hash")
            self._git("commit", "-m", f"Add {relative}", "-m", "Co-Authored-By: OpenAI Codex <codex@openai.com>")
        self._git("push", "origin", "HEAD:main")
        return self._git("rev-parse", "HEAD").strip()

    def _retire_lfs(self, relative, digest):
        target = self.lfs_clone / relative
        target.unlink(missing_ok=True)
        self._git("checkout", "--", relative)
        if target.stat().st_size > 1024 or self._git("status", "--porcelain"):
            raise ValueError("the Git LFS checkout did not retain a clean pointer")
        object_path = self.lfs_clone / ".git/lfs/objects" / digest[:2] / digest[2:4] / digest
        object_path.unlink(missing_ok=True)

    def _commit_file(self, path, relative, digest):
        if self.lfs_clone and relative.endswith(".tar"):
            return self._commit_lfs(path, relative, digest)
        result = self.api.upload_file(path_or_fileobj=path, path_in_repo=relative, repo_id=self.repo,
                                      repo_type="dataset", commit_message=f"Add {relative}")
        return result.oid

    def publish(self, path, relative):
        digest = sha_file(path)
        for attempt in range(3):
            try:
                with self.transfer():
                    revision = self._commit_file(path, relative, digest)
                    observed = self._download(relative, revision)
                    if observed == digest and self.lfs_clone and relative.endswith(".tar"):
                        self._retire_lfs(relative, digest)
                break
            except (requests.ConnectionError, requests.Timeout) as error:
                if attempt == 2:
                    raise ValueError(f"private shard transfer failed ({type(error).__name__})") from None
                time.sleep(2 ** (attempt + 1))
            except Exception as error:
                raise ValueError(f"private shard transfer failed ({type(error).__name__})") from None
        if observed != digest:
            raise ValueError("published artifact SHA-256 differs from the local shard")
        return {"path": relative, "sha256": digest, "revision": revision, "bytes": path.stat().st_size}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approved", type=Path)
    parser.add_argument("work", type=Path)
    parser.add_argument("repo")
    parser.add_argument("--batch-size", type=int, default=96)
    parser.add_argument("--delay", type=float, default=0.25)
    parser.add_argument("--use-first-raw", type=Path)
    parser.add_argument("--zip-ranges", action="store_true")
    parser.add_argument("--training-order", type=Path)
    parser.add_argument("--lfs-clone", type=Path, help="dedicated Git LFS checkout of the private dataset")
    parser.add_argument("--prefix", default="v1/real")
    args = parser.parse_args()
    if not 1 <= args.batch_size <= 250:
        raise ValueError("shard size must be 1–250")
    cv2.setNumThreads(1)
    args.work.mkdir(parents=True, exist_ok=True)
    approved = select(list(rows(args.approved)), 300)
    if len({p["id"] for p in approved}) != len(approved):
        raise ValueError("duplicate page ID")
    if not all(native_page({"scan_url": p["scan_url"], "scan_digest": p["scan_sha256"]})
               and p["image_licence_basis"] == "pd_il" and len(p["gate_input_sha256"]) == 64
               for p in approved):
        raise ValueError("expected gated, public-domain native leaves")
    source = ArchiveSource(args.delay)
    hub = PrivateHub(args.repo, os.environ["HF_TOKEN"], lfs_clone=args.lfs_clone)
    aggregate = Counter()
    index = args.work / "real-index.json"
    if index.exists():
        previous = json.loads(index.read_text())
        if any(key.startswith("source_http_") for key in previous["counts"]):
            raise ValueError("the source rejected acquisition in this run; do not restart it")
        records = previous["shards"]
        aggregate.update(previous["counts"])
    else:
        records = []
    recorded = {record["path"] for record in records}
    training_order = json.loads(args.training_order.read_text()) if args.training_order else None
    for split, index_in_split, batch in batches(approved, args.batch_size, args.zip_ranges, training_order):
        stem = f"{split}-{index_in_split:04d}"
        relative = f"{args.prefix}/{stem}.tar"
        if relative in recorded:
            original = next(record for record in records if record["path"] == relative)
            if not set(original["page_ids"]) <= {page["id"] for page in batch}:
                raise ValueError("resume roster differs from an already published shard")
            continue
        if shutil.disk_usage(args.work).free < 12_000_000_000:
            raise ValueError("insufficient disk space to stage a shard")
        raw = args.work / f"{stem}.raw"
        raw.mkdir(exist_ok=True)
        if split == "dev" and index_in_split == 0 and args.use_first_raw:
            for copy in args.use_first_raw.glob("*.jp2"):
                target = raw / copy.name
                if not target.exists():
                    target.hardlink_to(copy)
            shutil.rmtree(args.use_first_raw)
        path = args.work / f"{stem}.tar"
        summary = staged_shard(path, batch) if path.exists() else None
        if summary is None:
            outcomes = source.acquire(batch, raw, zip_ranges=args.zip_ranges)
            summary = make_shard(batch, raw, path, outcomes)
        if summary["counts"].get("pages", 0):
            records.append({**hub.publish(path, relative), **summary})
        aggregate.update(summary["counts"])
        refused = source.stopped.is_set() or any(key.startswith("source_http_") for key in summary["counts"])
        write_index(index, aggregate, records, "source_refused" if refused else "building")
        path.unlink()
        shutil.rmtree(raw)
        print(stem, summary["counts"], flush=True)
        if refused:
            hub.publish(index, f"{args.prefix}/index.json")
            print("Archive acquisition stopped after HTTP 403 or 429.", flush=True)
            return
    write_index(index, aggregate, records, "complete")
    hub.publish(index, f"{args.prefix}/index.json")
    print("Real pages published", dict(aggregate), flush=True)


if __name__ == "__main__":
    main()
