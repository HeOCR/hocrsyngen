"""Adapt existing scan and phone damage to a colour sheet with physical margins."""

from dataclasses import dataclass
from functools import cached_property
from io import BytesIO

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from experiments.phone_pages_v1.damage import encode_jpeg
from experiments.phone_pages_v1.damage2 import damage2
from hocrsyngen import office_pages as office


@dataclass
class Capture:
    image: Image.Image
    map_xy: object
    scale: tuple[float, float]
    params: dict
    jpeg: bytes | None = None

    @cached_property
    def pixels(self):
        return np.asarray(self.image)

    def crop(self, box):
        x0, y0, x1, y1 = box
        w = max(1, round((x1 - x0) * self.scale[0]))
        h = max(1, round((y1 - y0) * self.scale[1]))
        u, v = np.meshgrid(x0 + (np.arange(w) + .5) * (x1 - x0) / w,
                           y0 + (np.arange(h) + .5) * (y1 - y0) / h)
        x, y = self.map_xy(u, v)
        if np.any((x < 0) | (x >= self.image.width) | (y < 0) | (y >= self.image.height)):
            raise ValueError("Line crop leaves the captured frame")
        # The same nonlinear map rectifies a curled photo and a flat scan.
        crop = cv2.remap(self.pixels, (x - .5).astype(np.float32), (y - .5).astype(np.float32), cv2.INTER_CUBIC,
                         borderMode=cv2.BORDER_REPLICATE)
        return Image.fromarray(crop)


def scan(sheet, mask, rng, profile):
    backing = (232, 233, 230)
    img = Image.composite(sheet, Image.new("RGB", sheet.size, backing), mask)
    transform, size, params = office.geometry("office_scan", sheet.size, rng)
    x_factor = y_factor = 1.0
    if profile != "standard":
        dpi = rng.randint(95, 120) if profile == "fax" else rng.randint(135, 165)
        x_factor = dpi / params["dpi"]
        y_factor = x_factor * (rng.uniform(.63, .78) if profile == "fax" else 1)
        params.update(dpi=dpi, vertical_dpi=round(params["dpi"] * y_factor))
        transform = [value * (x_factor, y_factor, 1)[index // 3]
                     for index, value in enumerate(transform)]
        size = (round(size[0] * x_factor), round(size[1] * y_factor))
    img = office.warp(img, transform, size, backing)
    img, photometry = office.photometric(img, "office_scan", rng, 240,
                                        scan_binarise="otsu" if profile == "fax" else "grey",
                                        scan_bleed=rng.random() < (.55 if profile == "fax" else .80))
    scale = (params["dpi"] / office.DPI, params.get("vertical_dpi", params["dpi"]) / office.DPI)
    return Capture(img, lambda x, y: office.apply_h(transform, x, y), scale,
                   {**params, **photometry, "scan_profile": profile})


def soft_mask(alpha, radius):
    h, w = alpha.shape[:2]
    small = cv2.resize(alpha, (max(1, w // 4), max(1, h // 4)), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), max(.5, radius / 4))
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)[..., None]


def desk_texture(bg, surface, rng):
    """Add fine grain to the shared renderer's procedural wood or cloth surface."""
    if surface not in {"wood", "cloth"}:
        return
    h, w = bg.shape[:2]
    gen = np.random.default_rng(rng.getrandbits(64))
    if surface == "wood":
        surface_detail = gen.normal(0, 1.0, (h, w)).astype(np.float32)
    else:
        rows, cols = np.ogrid[:h, :w]
        surface_detail = 2 * np.sin(rows * 1.24) * np.cos(cols * 1.45)
        surface_detail += gen.normal(0, 1.15, (h, w)).astype(np.float32)
    bg += surface_detail[..., None]


def finger_at_edge(size, rng):
    """A small, partly off-frame fingertip at the lower corner of the shot."""
    w, h = size
    scale = min(w, h)
    fw, fh = round(scale * .11), round(scale * .22)
    local = Image.new("RGBA", (fw * 2, fh * 2))
    draw = ImageDraw.Draw(local)
    x0, y0, x1, y1 = fw // 2, fh // 3, fw * 3 // 2, fh * 3 // 2
    shade = rng.choice([(177, 122, 94), (196, 143, 118), (146, 99, 79)])
    draw.rounded_rectangle((x0, y0, x1, y1), radius=fw // 2, fill=(*shade, 255))
    rgba = np.array(local, dtype=np.float32)
    yy, xx = np.ogrid[:rgba.shape[0], :rgba.shape[1]]
    lit = 34 * np.exp(-((xx - (x0 + fw * .45)) / (.46 * fw)) ** 2 - ((yy - (y0 + fw * .6)) / fw) ** 2)
    rgba[..., :3] += lit[..., None]
    local = Image.fromarray(np.clip(rgba, 0, 255).astype(np.uint8))
    nail = tuple(min(255, c + d) for c, d in zip(shade, (47, 43, 36)))
    ImageDraw.Draw(local).rounded_rectangle((x0 + fw * .28, y0 + fw * .12, x1 - fw * .19, y0 + fw * .56),
                                            radius=round(fw * .19), fill=(*nail, 235))
    local = local.filter(ImageFilter.GaussianBlur(.95))
    local = local.rotate(-32, resample=Image.Resampling.BICUBIC, expand=True)
    layer = Image.new("RGBA", size)
    layer.paste(local, (w - (local.width * 3 // 5), h - round(local.height * .56)))
    return np.asarray(layer, dtype=np.float32)


def compositor(rng, surface, prop):
    def compose(bg, paper, alpha, corners):
        desk_texture(bg, surface, rng)
        h, w = bg.shape[:2]
        if prop == "second_page":
            corners = np.asarray(corners)
            offset = np.array([-w * .12, -h * .035])
            under = np.round(corners + offset + np.array([[0, -12], [12, 0], [45, 20], [12, 0]])).astype(np.int32)
            shape = np.zeros((h, w), np.float32)
            cv2.fillConvexPoly(shape, under, 1)
            bg *= 1 - .22 * soft_mask(shape, 13)
            loose = np.zeros_like(bg) + np.array([213, 230, 239], np.float32)
            for t in np.linspace(.13, .94, 23):
                a = under[0] * (1 - t) + under[3] * t
                b = under[1] * (1 - t) + under[2] * t
                cv2.line(loose, tuple(np.rint(a).astype(int)), tuple(np.rint(b).astype(int)), (193, 206, 214), 2)
            bg = loose * shape[..., None] + bg * (1 - shape[..., None])
        offset = np.roll(alpha[..., 0], shift=(5, 7), axis=(0, 1))
        offset[:5] = 0
        offset[:, :7] = 0
        bg *= 1 - .31 * soft_mask(offset, 14)
        result = paper * alpha + bg * (1 - alpha)
        if prop == "finger":
            finger = finger_at_edge((w, h), rng)
            cover = finger[..., 3:4] / 255
            result *= 1 - .26 * soft_mask(cover, 18)
            result = finger[..., 2::-1] * cover + result * (1 - cover)
        return result
    return compose


def photo(sheet, mask, rng, surface, prop, shadow, strength, line_height):
    width, height = sheet.size
    scene_rng = type(rng)(rng.getrandbits(64))
    pixels, warp, params = damage2(rng, np.ascontiguousarray(np.asarray(sheet)[..., ::-1]), width, height,
                                  line_height, strength, surface=surface, page_mask=np.asarray(mask),
                                  frame_long=rng.randint(1690, 2110), shadow=shadow,
                                  scene=compositor(scene_rng, surface, prop), soft_curves=(strength == "mild"))
    if "motion" not in params and "defocus_disk_px" not in params and "defocus" not in params:
        sigma = rng.uniform(.40, .93)
        pixels = cv2.GaussianBlur(pixels, (0, 0), sigma)
        params["defocus"] = round(sigma, 2)
    dpi = round(params["page_scale"] * office.DPI)
    quality = rng.randint(66, 88)
    jpeg = encode_jpeg(pixels, quality, dpi, None)
    with Image.open(BytesIO(jpeg)) as im:
        image = im.copy()
    scale = (params["page_scale"],) * 2
    return Capture(image, warp.fwd, scale, {**params, "dpi": dpi, "jpeg": quality, "prop": prop}, jpeg)
