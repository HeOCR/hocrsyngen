"""Register exact unknown-pixel masking and run PaddleOCR's normal trainer."""

from __future__ import annotations

from pathlib import Path
import runpy
import sys

import cv2


class OldPrintLossMask:
    """Exclude each unknown pixel from both DB loss masks after label rasterization."""

    def __init__(self, **_):
        pass

    def __call__(self, data):
        path = Path(data["img_path"]).with_suffix(".areas.png")
        area = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if area is None or area.shape != data["shrink_mask"].shape:
            raise ValueError("missing or distorted old-print supervision mask")
        valid = area != 0
        data["shrink_mask"] *= valid
        data["threshold_mask"] *= valid
        return data


def main():
    from ppocr.data import imaug

    cv2.setNumThreads(1)
    imaug.OldPrintLossMask = OldPrintLossMask
    script = Path(imaug.__file__).resolve().parents[3] / "tools" / "train.py"
    program = script.with_name("program.py")
    code = program.read_text()
    marker = "            global_step += 1\n"
    if code.count(marker) != 1:
        raise ValueError("pinned PaddleOCR trainer step has moved")
    if 'oldprint_save_batches' not in code:
        save = '''            interval = config['Global'].get('oldprint_save_batches', 0)
            if interval and global_step % interval == 0 and dist.get_rank() == 0:
                import os as files
                checkpoint = files.path.join(save_model_dir, f'step_{global_step:06d}.pdparams')
                paddle.save(model.state_dict(), checkpoint + '.pending')
                files.replace(checkpoint + '.pending', checkpoint)
'''
        program.write_text(code.replace(marker, marker + save))
    sys.argv[0] = str(script)
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
