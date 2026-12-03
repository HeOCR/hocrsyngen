"""Build a reproducible line bank and publish verified synthetic page shards."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import time

import cv2

from shards import PrivateHub, sha_file
from synthesize import SEED, extract_bank, generate

PREFIX = "v1/synthetic"


def stage_bank(args, hub):
    bank = args.work / "train-line-bank.tar"
    pin = args.work / "bank-source.json"
    if bank.exists():
        source = json.loads(pin.read_text())
        if sha_file(bank) != source["bank_sha256"]:
            raise ValueError("previous line bank is inconsistent")
        return bank
    while True:
        if args.real_index.exists():
            index = json.loads(args.real_index.read_text())
            head = next((item for item in index["shards"] if item["path"].endswith("/train-0000.tar")), None)
            if head:
                break
            if any(field.startswith("source_http_") for field in index["counts"]):
                raise ValueError("acquisition stopped before publishing a training shard")
        time.sleep(8)
    scratch = args.work / "train-origin.tar"
    with scratch.open("wb") as destination:
        observed = hub.download(head["path"], head["revision"], destination)
    if observed != head["sha256"]:
        raise ValueError("source shard hash disagreement")
    temp = bank.with_suffix(".partial")
    count = extract_bank([scratch], temp, 5, SEED)
    if count < 120:
        raise ValueError("too few source line crops to make a useful bank")
    pin.write_text(json.dumps({"lines": count, "bank_sha256": sha_file(temp),
                               "source_shard": head["path"], "source_revision": head["revision"],
                               "source_sha256": observed}, indent=2) + "\n")
    temp.replace(bank)
    scratch.unlink()
    return bank


def publish(args, hub):
    priors = json.loads(args.priors.read_text())
    bank = args.work / "train-line-bank.tar"
    pin = json.loads((args.work / "bank-source.json").read_text())
    if sha_file(bank) != pin["bank_sha256"]:
        raise ValueError("source bank pin changed")
    index = args.work / "synthetic-index.json"
    if index.exists():
        record = json.loads(index.read_text())
        if record["source"]["bank_sha256"] != pin["bank_sha256"] or record["layout_priors"] != priors:
            raise ValueError("resume inputs differ from published shards")
    else:
        record = {"root_seed": SEED, "source": pin, "layout_priors": priors,
                  "line_bank": hub.publish(bank, f"{PREFIX}/line-bank.tar"), "shards": []}
    done = {item["start"] for item in record["shards"]}
    for start in range(0, 1000, 50):
        if start in done:
            continue
        name = f"pages-{start:04d}.tar"
        path = args.work / name
        generate(bank, path, start, 50, SEED, priors)
        record["shards"].append({**hub.publish(path, f"{PREFIX}/{name}"), "start": start, "pages": 50})
        temporary = index.with_suffix(".tmp")
        temporary.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
        temporary.replace(index)
        path.unlink()
        print(f"Published {start + 50} synthetic pages", flush=True)
    hub.publish(index, f"{PREFIX}/index.json")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("mode", choices=("bank", "publish"))
    cli.add_argument("repo")
    cli.add_argument("work", type=Path)
    cli.add_argument("--real-index", type=Path)
    cli.add_argument("--priors", type=Path)
    args = cli.parse_args()
    cv2.setNumThreads(1)
    args.work.mkdir(parents=True, exist_ok=True)
    hub = PrivateHub(args.repo, os.environ["HF_TOKEN"])
    if args.mode == "bank":
        if args.real_index is None:
            cli.error("bank requires --real-index")
        print(stage_bank(args, hub))
    else:
        if args.priors is None:
            cli.error("publish requires --priors")
        publish(args, hub)


if __name__ == "__main__":
    main()
