"""Capture variants of a clean page render, each with the line boxes carried through its geometry.

| Variant | Model | Calibration |
| --- | --- | --- |
| flatbed | realism v3, `flatbed` preset | the locked TRAIN preset |
| office_mfp | B&W photocopy or old colour scanner, severity 0-0.35 | the shipped profile curves |
| phone_flat, phone_oblique | fitted phone view | a TRAIN phone fit the caller supplies, pinned by sha256 |
| whatsapp | a fitted phone view, then a messenger-like resize and JPEG | the resize and JPEG are NOT fitted |

No show-through is added, and no development or test capture is read. The messenger step is an engineering choice
(long edge 1600 px, JPEG quality 70-82, 4:2:0), not a measurement of any messenger.
"""
from __future__ import annotations

import hashlib
import io
import json
import math
import random
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from experiments.scanifier_v2 import phone_training, train_realism
from experiments.scanifier_v2.bw_photocopy import bw_photocopy
from experiments.scanifier_v2.old_scanner_color import old_scanner_color

VARIANTS = ("flatbed", "office_mfp", "phone_flat", "phone_oblique", "whatsapp")
WHATSAPP_LONG_EDGE, WHATSAPP_QUALITY = 1600, (70, 82)
OFFICE_SEVERITY = (0.0, 0.35)
CODE = ("phone_training.py", "train_realism.py", "realism_v3.py", "bw_photocopy.py", "old_scanner_color.py",
        "low_ppi.py", "geometry.py", "pipeline.py", "severity.py", "degradations.py", "presets/train_realism_v3.json")


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def code_pins() -> dict:
    root = Path(train_realism.__file__).parent
    return {name: sha((root / name).read_bytes()) for name in CODE if (root / name).exists()}


def load_phone_fits(path: Path | None) -> dict:
    """{variant: (profile, bank, pins)} from a calibration file; every file must match its pinned sha256."""
    if path is None:
        return {}
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    fits = {}
    for variant in ("phone_flat", "phone_oblique"):
        entry, loaded = spec[variant], []
        for part in ("profile", "bank"):
            data = (Path(path).parent / entry[part]).read_bytes()
            if sha(data) != entry[part + "_sha256"]:
                raise ValueError(f"{variant} {part} differs from its pin")
            loaded.append(json.loads(data))
        if loaded[0].get("status") != "train_fit" or loaded[1].get("fit_split") != "train":
            raise ValueError(f"{variant}: only a TRAIN phone fit is accepted")
        fits[variant] = (*loaded, {k: entry[k] for k in ("profile_sha256", "bank_sha256")})
    return fits


def seed_for(*parts) -> int:
    return int.from_bytes(hashlib.sha256("|".join(map(str, parts)).encode()).digest()[:6], "big")


def _phone(image, records, fit, seed):
    profile, bank, pins = fit
    view = phone_training.render_fitted_phone_view(image, records, profile, bank, seed=seed,
                                                   long_edge=max(320, min(6000, max(image.size))))
    return view.image.convert("RGB"), [a["box_polygon"] for a in view.lines], {
        **pins, "fit_capture_sha256": view.parameters.get("fit_capture_sha256")}


def apply(variant: str, image: Image.Image, records: list[dict], seed: int, fits: dict, dpi: int):
    """(captured image, one polygon per record: top-left, top-right, bottom-right, bottom-left; parameters).

    Raises ValueError when the capture can't hold every line.
    """
    rng = random.Random(f"pdf-line-pairs|{variant}|{seed}")
    if variant == "flatbed":
        view = train_realism.render_train_scan(image, records, profile="flatbed", seed=seed)
        out, polygons = view.image.convert("RGB"), [a["box_polygon"] for a in view.lines]
        params = {"profile": "flatbed", "preset_sha256": train_realism.PRESET_SHA256,
                  "v3_pair": view.parameters["v3_pair"]}
    elif variant == "office_mfp":
        model = rng.choice((bw_photocopy, old_scanner_color))
        severity = round(rng.uniform(*OFFICE_SEVERITY), 4)
        view = model(image, source_ppi=dpi, seed=seed, severity=severity)
        out = view.image.convert("RGB")
        polygons = [view.annotation(r)["box_polygon"] for r in records]
        params = {"profile": model.__name__, "severity": severity}
    elif variant in ("phone_flat", "phone_oblique", "whatsapp"):
        base = variant if variant != "whatsapp" else rng.choice(("phone_flat", "phone_oblique"))
        if base not in fits:
            raise KeyError(f"{variant} needs a phone fit")
        out, polygons, params = _phone(image, records, fits[base], seed)
        params["profile"] = base
        if variant == "whatsapp":
            factor = min(1.0, WHATSAPP_LONG_EDGE / max(out.size))
            size = (round(out.width * factor), round(out.height * factor))
            quality = rng.randint(*WHATSAPP_QUALITY)
            fx, fy = size[0] / out.width, size[1] / out.height
            data = io.BytesIO()
            out.resize(size, Image.Resampling.LANCZOS).save(data, "JPEG", quality=quality, subsampling=2)
            out = Image.open(io.BytesIO(data.getvalue())).convert("RGB")
            polygons = [[[x * fx, y * fy] for x, y in p] for p in polygons]
            params.update(messenger={"long_edge": WHATSAPP_LONG_EDGE, "jpeg_quality": quality,
                                     "subsampling": "4:2:0", "fitted": False})
    else:
        raise ValueError(f"unknown variant {variant}")
    return out, [np.asarray(p, float).round(2).tolist() for p in polygons], {**params, "seed": seed}


def cut(image: Image.Image, polygon) -> tuple[Image.Image | None, str | None]:
    """The line deskewed along its top edge, with the Rivok padding, at the capture's own resolution."""
    poly = np.asarray(polygon, float)
    top_left, top_right = poly[0], poly[1]
    angle = math.degrees(math.atan2(*(top_right - top_left)[::-1]))
    turn = cv2.getRotationMatrix2D((float(top_left[0]), float(top_left[1])), angle, 1)
    straight = poly @ turn[:, :2].T + turn[:, 2]
    height = float(np.ptp(straight[:, 1]))
    if height < 9:
        return None, "underresolved"
    pad = max(2.0, .075 * height)
    side = max(3.0, 6 * min(1.0, height / 40))
    left, top = math.floor(straight[:, 0].min() - side), math.floor(straight[:, 1].min() - pad)
    right, bottom = math.ceil(straight[:, 0].max() + side), math.ceil(straight[:, 1].max() + pad)
    corners = np.float64([(left, top), (right, top), (right, bottom), (left, bottom)])
    back = cv2.invertAffineTransform(turn)
    foot = corners @ back[:, :2].T + back[:, 2]
    if np.any(foot < -1) or np.any(foot[:, 0] > image.width + 1) or np.any(foot[:, 1] > image.height + 1):
        return None, "clipped"
    turn[:, 2] += turn[:, :2] @ np.array([.5, .5]) - (left + .5, top + .5)
    crop = cv2.warpAffine(np.asarray(image), turn, (right - left, bottom - top), flags=cv2.INTER_CUBIC,
                          borderMode=cv2.BORDER_REPLICATE)
    if np.ptp(np.asarray(Image.fromarray(crop).convert("L"))) < 30:
        return None, "no_contrast"
    return Image.fromarray(crop), None
