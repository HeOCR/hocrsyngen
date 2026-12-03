"""Derive aggregate layout ratios from screened public line-pair annotations."""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import numpy as np

from build import ordinal_aliases, rows, write_row
from metadata import REVISION


def prep(meta, out):
    pages = defaultdict(list)
    for path in sorted(meta.glob("*.jsonl")):
        for row in rows(path):
            if row["part"] in ("p3", "p4b") and row["image_licence_basis"] == "pd_il":
                pages[row["part"], row["scan_url"], row["scan_page"]].append(row)
    gates = []
    candidates = {}
    for (part, url, ordinal), group in sorted(pages.items()):
        ident = hashlib.sha256(f"{url}:{ordinal}".encode()).hexdigest()[:24]
        book = urlsplit(url).path.split("/")[2]
        role = [{
            "id": line["id"], "text": line["text"], "item_id": line["id"],
            "source": {"source_id": line["source_id"], "transcription_id": line["transcription_id"]},
            "pins": {"crop_sha256": line["image_sha256"]},
        } for line in group]
        gates.append({"id": ident, "source": {"source_id": book, "ia_identifier": book,
                                                "leaf_1based": ordinal, "scan_url": url,
                                                "scan_sha1": group[0]["scan_digest"]},
                      "lines": [*ordinal_aliases(book, ordinal), *role]})
        candidates[ident] = part, np.asarray([line["bbox"] for line in group],
                                             dtype=np.float64)
    with out.open("w", encoding="utf-8") as sink:
        for unit in gates:
            write_row(sink, unit)
    return candidates


def columns(boxes):
    if len(boxes) < 16:
        return
    by_center = boxes[np.argsort((boxes[:, 0] + boxes[:, 2]) / 2)]
    midpoints = (by_center[:, 0] + by_center[:, 2]) / 2
    total_width = boxes[:, 2].max() - boxes[:, 0].min()
    if total_width <= 0:
        return
    for index in np.argsort(np.diff(midpoints))[::-1][:4]:
        left, right = by_center[:index + 1], by_center[index + 1:]
        if min(len(left), len(right)) < 6:
            continue
        gap = np.median(right[:, 0]) - np.median(left[:, 2])
        overlap = min(left[:, 3].max(), right[:, 3].max()) - max(left[:, 1].min(), right[:, 1].min())
        if 0.01 * total_width < gap < 0.2 * total_width and overlap > 0.2 * np.ptp(boxes[:, 1]):
            return float(gap / total_width)
    return None


def short_centered_lines(boxes):
    if len(boxes) < 10:
        return
    widths = boxes[:, 2] - boxes[:, 0]
    q20, q80 = np.quantile(widths, (0.2, 0.8))
    if not 0.34 < q20 / q80 < 0.79:
        return
    mids = (boxes[:, 2] + boxes[:, 0]) / 2
    if np.std(mids) <= q80 * 0.15:
        return float(q20 / q80)
    return None


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("metadata", type=Path)
    cli.add_argument("gate", type=Path)
    cli.add_argument("work", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    args.work.mkdir()
    units = args.work / "units.jsonl"
    data = prep(args.metadata, units)
    output = args.work / "gate"
    subprocess.run([sys.executable, "-I", "-B", str(args.gate), "lines", str(units), str(output)],
                   stdout=subprocess.DEVNULL, check=True, timeout=590)
    keep = {row["id"] for row in rows(output / "train/keep.jsonl")}
    drop = {row["id"] for row in rows(output / "train/drop.jsonl")}
    if keep & drop or keep | drop != set(data):
        raise ValueError("layout gate does not partition the candidates")
    gutters, ratios = [], []
    for ident in sorted(keep):
        part, boxes = data[ident]
        if part == "p3" and (value := columns(boxes)) is not None:
            gutters.append(value)
        if part == "p4b" and (value := short_centered_lines(boxes)) is not None:
            ratios.append(value)
    result = {"source_revision": REVISION, "kept": len(keep), "dropped": len(drop),
              "press_two_column_samples": len(gutters), "pointed_short_centered_samples": len(ratios),
              "press_gutter_ratio": round(float(np.median(gutters)), 4) if gutters else None,
              "short_centered_width_ratio": round(float(np.median(ratios)), 4) if ratios else None}
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(result)


if __name__ == "__main__":
    main()
