"""Retain Paddle checkpoints and export representative epochs for HeOCR development."""

import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def export(paddleocr, config, checkpoint, destination):
    with tempfile.TemporaryDirectory(prefix="oldprint-export-") as work:
        model = Path(work)
        subprocess.run([sys.executable, str(paddleocr / "tools/export_model.py"), "-c", str(config), "-o",
                        f"Global.pretrained_model={checkpoint}", f"Global.save_inference_dir={model}"], check=True)
        graph = next(iter(sorted(model.glob("*.json")) or sorted(model.glob("*.pdmodel"))))
        parameters = next(model.glob("*.pdiparams"))
        subprocess.run(["paddle2onnx", "--model_dir", str(model), "--model_filename", graph.name,
                        "--params_filename", parameters.name, "--save_file", str(destination),
                        "--opset_version", "12"], check=True)
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        session = onnxruntime.InferenceSession(str(destination), options, providers=["CPUExecutionProvider"])
        assert len(session.get_inputs()[0].shape) == 4


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("paddleocr", "config", "checkpoints", "output"):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    epochs = sorted(((int(match[1]), path) for path in args.checkpoints.glob("*.pdparams")
                     if (match := re.fullmatch(r"iter_epoch_(\d+)\.pdparams", path.name))))
    scope = "epoch"
    if not epochs:
        epochs = sorted(((int(match[1]), path) for path in args.checkpoints.glob("step_*.pdparams")
                         if (match := re.fullmatch(r"step_(\d+)\.pdparams", path.name))))
        scope = "step"
    if not epochs:
        latest = args.checkpoints / "latest.pdparams"
        if not latest.exists():
            raise SystemExit("training did not write a complete checkpoint")
        epochs = [(0, latest)]
    selected = {0, len(epochs) // 2, len(epochs) - 1}
    retained = []
    for index in sorted(selected):
        epoch, checkpoint = epochs[index]
        stem = f"oldprint-{scope}-{epoch:02d}"
        weights = args.output / f"{stem}.pdparams"
        shutil.copyfile(checkpoint, weights)
        retained.append(weights)
    for checkpoint in retained:
        export(args.paddleocr, args.config, checkpoint, checkpoint.with_suffix(".onnx"))


if __name__ == "__main__":
    main()
