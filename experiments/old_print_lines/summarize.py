"""Write the private development handoff from verified shard indices and diagnostics."""

from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from build import rows


def read(path):
    return json.loads(path.read_text())


def fraction(n, d):
    return f"{n:,}/{d:,} ({n/d:.1%})" if d else "No verified denominator"


def counts_line(name, counts, marks=False):
    found = counts.get("found", 0)
    text = f'| {name} | {fraction(found, counts.get("lines", 0))} | {fraction(counts.get("cut", 0), found)} | '
    text += fraction(counts.get("cross_column_merged", 0), counts.get("lines", 0))
    if marks:
        text += " | " + fraction(counts.get("lines_with_verified_marks_cut", 0),
                                 counts.get("found_lines_with_verified_marks", 0))
    return text + " |"


def table(result, marks=False):
    header = "| Detector | Found among aligned lines | Cut among found | In a cross-column merge |"
    separator = "| --- | ---: | ---: | ---: |"
    if marks:
        header += " Clipped marks among found marked lines |"
        separator += " ---: |"
    lines = [header, separator]
    for engine, groups in sorted(result["counts"].items()):
        for name, group in sorted(groups.items()):
            lines.append(counts_line(f"{engine}, {name}", group["all"], marks))
    return "\n".join(lines)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("approved", type=Path)
    cli.add_argument("real_index", type=Path)
    cli.add_argument("synthetic_index", type=Path)
    cli.add_argument("real_metrics", type=Path)
    cli.add_argument("synthetic_metrics", type=Path)
    cli.add_argument("output", type=Path)
    destination = cli.add_mutually_exclusive_group(required=True)
    destination.add_argument("--revision", help="immutable Hugging Face revision")
    destination.add_argument("--archive", action="store_true", help="files returned in a verified private R2 archive")
    cli.add_argument("--pr-commit", required=True)
    args = cli.parse_args()
    real, synth = read(args.real_index), read(args.synthetic_index)
    real_dev, syn_dev = read(args.real_metrics), read(args.synthetic_metrics)
    if real.get("state") != "complete" or sum(s["pages"] for s in synth["shards"]) != 1000:
        raise ValueError("real or synthetic build is unfinished")
    by_id = {p["id"]: p for p in rows(args.approved)}
    ids = [p for shard in real["shards"] for p in shard["page_ids"]]
    if len(set(ids)) != len(ids) or not set(ids) <= by_id.keys():
        raise ValueError("real release contains duplicate or uncleared page IDs")
    counts = real["counts"]
    if real_dev["pages"] != counts["pages_dev"] or syn_dev["pages"] != 100:
        raise ValueError("missing development diagnostics")
    parts = Counter(part for ident in ids for part in by_id[ident]["parts"])
    data = (f'{counts["pages"]:,} real leaves across {len({by_id[p]["book"] for p in ids})} volumes, '
            f'{counts["pages_train"]:,} train and {counts["pages_dev"]:,} development, plus '
            f'{counts.get("complete_regions", 0):,} complete column sections. '
            f'Parts {", ".join(f"{k.upper()} {v:,}" for k,v in sorted(parts.items()))}. '
            "No other-century real scan was fetched. The PDF and DjVu parts lacked a verified individually fetchable leaf and matching coordinate grid.")
    main_table = "\n".join(["| Detector | Found | Cut among found | In a cross-column merge |",
                            "| --- | ---: | ---: | ---: |"] + [
        counts_line(engine, group["all"]["all"]) for engine, group in sorted(real_dev["counts"].items())])
    synthetic_mark_cuts = []
    for engine, groups in sorted(syn_dev["counts"].items()):
        marks = groups["all"]["all"]
        share = fraction(marks["lines_with_verified_marks_cut"], marks["found_lines_with_verified_marks"])
        synthetic_mark_cuts.append(f"{engine} clipped marks on {share} found marked lines")
    location = ("Use the archive containing this report, with its SHA-256 from the private R2 manifest."
                if args.archive else f"Set `DATA_REV={args.revision}`.")
    plan = f"""# Old Hebrew print detector pilot

{data} The 1,000 synthetic pages span five layouts, with 900 for train and 100 for controlled mark diagnostics.

Real development only. Median unassigned ink was {real_dev["median_unassigned_ink_fraction"]:.1%}. These counts are limited to aligned lines and use the current HeOCR routes.

{main_table}

{location} Use the [pinned checkout and data preparation commands](https://github.com/HeOCR/hocrsyngen/blob/{args.pr_commit}/experiments/old_print_lines/PLAN.md). Use one secure RTX 4090 at 24 GB VRAM, 1,536 × 1,536 aspect-preserving inputs, batch 4 and a $3 hard cap. The live 3 December quote was $2.03 worst case for the two-hour pilot including startup.

```sh
CUDA_VISIBLE_DEVICES=0 PYTHONPATH="$PWD/paddleocr" python "$SCRIPT/train_oldprint.py" -c oldprint.yml
```

Compare the first checkpoint and later checkpoints on the same real development pages. In the controlled synthetic diagnostic, {" and ".join(synthetic_mark_cuts)}. Sweep crop padding separately from detector weights and track cross-column merges alongside mark clipping. Real mark clipping has no verified denominator.

Export the chosen checkpoint to ONNX and add it as an opt-in old-print route through HeOCR's existing photo detector, coordinate and crop interfaces. Keep reading order separate. Registered evaluation remains with its owner.

old-det[openai/codex#shay-macbook-m4]@heocr/opensource
"""
    diagnostics = f"""# Internal development diagnostics

{data}

## Real development

The comparison uses {real_dev["pages"]} pages. Only annotated lines count. No real mark positions were verified.

{table(real_dev)}

## Controlled synthetic marks

The comparison uses {syn_dev["pages"]} separate made-up diagnostic pages. The rendered mark coordinates are exact. The mark figures apply to these composites.

{table(syn_dev, True)}
"""
    args.output.mkdir(exist_ok=True)
    (args.output / "PLAN.md").write_text(plan)
    (args.output / "development.md").write_text(diagnostics)
    (args.output / "real-development.json").write_text(json.dumps(real_dev, indent=2, sort_keys=True) + "\n")
    (args.output / "synthetic-development.json").write_text(json.dumps(syn_dev, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
