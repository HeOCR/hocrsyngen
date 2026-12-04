"""Build a development shard from gated leaves and visually checked mark coordinates."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import tarfile
import tempfile

import numpy as np
from PIL import Image

from acquire import ArchiveSource
from measure import rectangle
from shards import encode, put_bytes


def prepare(source_list, output):
    source = ArchiveSource(delay=0.45)
    refs = {}
    pages = []
    counts = Counter()
    with tempfile.TemporaryDirectory() as scratch, tarfile.open(output, "w") as destination:
        for page in json.loads(source_list.read_text()):
            if (not re.fullmatch(r"[a-f0-9]{40}", page.get("gate_revision", ""))
                    or not re.fullmatch(r"[a-f0-9]{64}", page.get("gate_input_sha256", ""))):
                raise ValueError("the pointed development leaf lacks a pinned gate run")
            row = {"id": page["id"], "scan_url": page["leaf_url"], "scan_sha256": page["scan_sha256"]}
            result = source.fetch(row, Path(scratch))
            if result != "downloaded":
                raise ValueError(f"gated leaf acquisition stopped ({result})")
            raw = Path(scratch) / f'{page["id"]}.jp2'
            with Image.open(raw) as opened:
                if tuple(page["native_size"]) != opened.size:
                    raise ValueError("native image grid changed")
                image = np.asarray(opened.convert("L"))
            raw.unlink()
            image_name = f'pages/{page["id"]}.png'
            payload = encode(image)
            put_bytes(destination, image_name, payload)
            lines = []
            for index, line in enumerate(sorted(page["lines"], key=lambda line: line["bbox"][1])):
                refs[line["id"]] = line["text"]
                groups = page["verified_marks"].get(line["id"], [])
                counts["checked_mark_components"] += len(groups)
                counts["lines_with_checked_marks"] += bool(groups)
                lines.append({**{k: v for k, v in line.items() if k != "text"},
                              "polygon": rectangle(line["bbox"]), "reading_order": index,
                              "marks": [{"points": points} for points in groups]})
            pages.append({"id": page["id"], "book": page["book"], "split": "dev", "kind": "real_page",
                          "layout": "real_pointed", "width": image.shape[1], "height": image.shape[0],
                          "scan_sha256": page["scan_sha256"], "scan_url": page["leaf_url"],
                          "image": image_name, "image_sha256": hashlib.sha256(payload).hexdigest(), "lines": lines})
        put_bytes(destination, "manifest.jsonl", "".join(json.dumps(row) + "\n" for row in pages).encode())
        put_bytes(destination, "references.json", json.dumps(refs, ensure_ascii=False).encode())
        put_bytes(destination, "mark-review.json", json.dumps(counts, sort_keys=True).encode())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_list", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    prepare(args.source_list, args.output)


if __name__ == "__main__":
    main()
