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
    imaug.OldPrintLossMask = OldPrintLossMask
    script = Path(imaug.__file__).resolve().parents[3] / "tools" / "train.py"
    sys.argv[0] = str(script)
    runpy.run_path(str(script), run_name="__main__")


if __name__ == "__main__":
    main()
