"""Derive a fixed-resolution old-print run from the upstream PP-OCRv5 mobile configuration."""

from __future__ import annotations

import argparse
from pathlib import Path

import yaml


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    parser.add_argument("packed", type=Path)
    parser.add_argument("pretrained", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cpu", action="store_true")
    args = parser.parse_args()
    cfg = yaml.safe_load(args.upstream.read_text())
    cfg["Global"].update(epoch_num=8, save_epoch_step=1, print_batch_step=25,
                         save_model_dir="./output/heocr-old-print-det", distributed=False,
                         eval_batch_step=[0, 500000], pretrained_model=str(args.pretrained.resolve()),
                         d2s_train_image_shape=[3, 1536, 1536], seed=20261203)
    cfg["Optimizer"]["lr"].update(learning_rate=0.00025, warmup_epoch=1)
    if args.cpu:
        cfg["Global"].update(use_gpu=False, oldprint_save_batches=5, print_batch_step=5)
    train, evaluation = cfg["Train"], cfg["Eval"]
    train["loader"].update(batch_size_per_card=4, num_workers=3)
    for group, name in [(train, "train.txt"), (evaluation, "dev-full-regions.txt")]:
        path = args.packed / name
        if group is evaluation and not path.stat().st_size:
            path = args.packed / "dev-synthetic.txt"
        group["dataset"].update(data_dir=str(args.packed.resolve()),
                                label_file_list=[str(path.resolve())])
    transforms = []
    removed = {"CopyPaste", "IaaAugment", "EastRandomCropData"}
    for transform in train["dataset"]["transforms"]:
        name, config = next(iter(transform.items()))
        if name in removed:
            continue
        if name in ("MakeBorderMap", "MakeShrinkMap"):
            config["total_epoch"] = cfg["Global"]["epoch_num"]
        if name == "MakeShrinkMap":
            config["min_text_size"] = 5
        transforms.append(transform)
        if name == "MakeShrinkMap":
            transforms.append({"OldPrintLossMask": None})
    train["dataset"]["transforms"] = transforms
    args.output.write_text(yaml.safe_dump(cfg, sort_keys=False))


if __name__ == "__main__":
    main()
