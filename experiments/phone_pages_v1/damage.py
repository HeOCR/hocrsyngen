"""Phone-camera damage with an exact warp (synth-gen). forward F: flat page point -> curl displacement -> homography -> frame; inverse by fixed-point iteration. Labels are forward-mapped; the image is made with the inverse."""
import io, math, numpy as np, cv2
from PIL import Image
def homography(src, dst): return cv2.getPerspectiveTransform(np.float32(src), np.float32(dst))
class Warp:
    def __init__(s, W, H, Hm, curl):
        s.W, s.H, s.Hm, s.Hinv, s.c = W, H, Hm, np.linalg.inv(Hm), curl
    def disp(s, x, y):
        a, f, ph, b, g, ph2 = s.c
        dy = a * s.H * np.sin(2 * math.pi * f * x / s.W + ph) * (0.35 + 0.65 * (y / s.H))
        dx = b * s.W * np.sin(math.pi * g * y / s.H + ph2) * 0.5
        return dx, dy
    def fwd(s, x, y):
        x, y = np.asarray(x, float), np.asarray(y, float); dx, dy = s.disp(x, y)
        p = np.stack([x + dx, y + dy, np.ones_like(x)], -1) @ s.Hm.T
        return p[..., 0] / p[..., 2], p[..., 1] / p[..., 2]
    def inv(s, u, v):
        q = np.stack([u, v, np.ones_like(u)], -1) @ s.Hinv.T; x0, y0 = q[..., 0] / q[..., 2], q[..., 1] / q[..., 2]
        x, y = x0.copy(), y0.copy()
        for _ in range(8):
            dx, dy = s.disp(x, y); x, y = x0 - dx, y0 - dy
        return x, y
def background(r, Wo, Ho):
    k = r.choice(["wood", "dark", "white", "grey", "wood", "cloth"])
    base = {"wood": (120, 85, 55), "dark": (35, 35, 38), "white": (225, 225, 222), "grey": (150, 150, 155), "cloth": (60, 80, 110)}[k]
    rs = np.random.RandomState(r.randrange(2 ** 31)); img = np.ones((Ho, Wo, 3), np.float32) * np.array(base, np.float32)[::-1]
    n = rs.randn(Ho // 8 + 1, Wo // 8 + 1).astype(np.float32); n = cv2.resize(n, (Wo, Ho), interpolation=cv2.INTER_CUBIC)
    img *= (1 + 0.12 * n)[..., None]
    if k == "wood":
        ang = r.uniform(0, math.pi); yy, xx = np.mgrid[0:Ho, 0:Wo].astype(np.float32); t = (xx * math.cos(ang) + yy * math.sin(ang)) / r.uniform(6, 14)
        img *= (1 + 0.10 * np.sin(t + 2 * n))[..., None]
    return np.clip(img, 0, 255), k
def illum(r, Wo, Ho, strength):
    yy, xx = np.mgrid[0:Ho, 0:Wo].astype(np.float32); ang = r.uniform(0, 2 * math.pi)
    g = 1 - strength * 0.5 * ((xx / Wo - .5) * math.cos(ang) + (yy / Ho - .5) * math.sin(ang) + .5)
    cx, cy = r.uniform(.2, .8) * Wo, r.uniform(.2, .8) * Ho; rad = r.uniform(.2, .6) * max(Wo, Ho)
    blob = 1 - strength * r.uniform(0, .6) * np.exp(-(((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * rad ** 2)))
    vig = 1 - strength * 0.3 * (((xx / Wo - .5) ** 2 + (yy / Ho - .5) ** 2) * 2)
    return (g * blob * vig)[..., None]
def damage(r, flat, W, H, lh, level):
    """flat: HxW uint8 gray of the clean page, lh = median body line height in flat px. level in {'none','mild','strong'}. Returns image RGB uint8 (stored pixels), Warp, params."""
    P = {"level": level}
    tgt = r.choice([r.uniform(12, 25)] * 4 + [r.uniform(25, 45)]) if level != "none" else r.uniform(14, 28)
    s = tgt / max(lh, 8); P["line_px"] = tgt
    if level == "none":
        Wo, Ho = int(W * s), int(H * s); out = cv2.resize(flat, (Wo, Ho), interpolation=cv2.INTER_AREA)
        out = cv2.cvtColor(out, cv2.COLOR_GRAY2BGR)
        Hm = np.diag([s, s, 1.0]); w = Warp(W, H, Hm, (0, 1, 0, 0, 1, 0)); return out, w, P
    frac = r.uniform(.55, 1.0) if level == "strong" else r.uniform(.8, 1.0); P["page_fraction"] = frac
    pw, ph = W * s, H * s; Wo, Ho = int(min(max(pw / frac, 200), 2400)), int(min(max(ph / (frac * r.uniform(.85, 1.0)), 200), 2400))
    P["frame"] = [Wo, Ho]
    sc = min(Wo * frac / W, Ho * frac / H) if frac < .98 else min(Wo / W, Ho / H) * .98; sc = min(sc, s * 1.05)
    cx, cy = Wo / 2 + r.uniform(-.05, .05) * Wo, Ho / 2 + r.uniform(-.05, .05) * Ho; hw, hh = W * sc / 2, H * sc / 2
    tilt = math.radians(r.uniform(-4, 4) if level == "mild" else r.uniform(-12, 12)); jit = (0.03 if level == "mild" else 0.10); P["tilt_deg"] = math.degrees(tilt); P["persp"] = jit
    corners = []
    for sx, sy in [(-1, -1), (1, -1), (1, 1), (-1, 1)]:
        x, y = sx * hw, sy * hh; xr = x * math.cos(tilt) - y * math.sin(tilt); yr = x * math.sin(tilt) + y * math.cos(tilt)
        corners.append((cx + xr + r.uniform(-jit, jit) * hw, cy + yr + r.uniform(-jit, jit) * hh))
    Hm = homography([(0, 0), (W, 0), (W, H), (0, H)], corners)
    curl = (r.uniform(0, .015 if level == "mild" else .04), r.uniform(.5, 1.8), r.uniform(0, 6.28), r.uniform(0, .01 if level == "mild" else .03), r.uniform(.5, 1.5), r.uniform(0, 6.28)); P["curl"] = curl
    w = Warp(W, H, Hm, curl)
    fl = flat.astype(np.float32)
    if r.random() < (.15 if level == "mild" else .3):            # show-through from the back of the sheet
        a = r.uniform(.03, .12); other = cv2.GaussianBlur(np.fliplr(fl), (0, 0), 1.5); fl = fl * (1 - a * (1 - other / 255.0)); P["show_through"] = a
    u, v = np.meshgrid(np.arange(Wo, dtype=np.float32), np.arange(Ho, dtype=np.float32)); fx, fy = w.inv(u, v)
    mx, my = fx.astype(np.float32), fy.astype(np.float32)
    page = cv2.remap(fl, mx, my, cv2.INTER_AREA if s < .7 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=-1)
    inside = (mx >= 0) & (mx < W) & (my >= 0) & (my < H); mask = cv2.GaussianBlur(inside.astype(np.float32), (0, 0), 0.8)[..., None]
    bg, bk = background(r, Wo, Ho); P["background"] = bk
    tint = np.array([r.uniform(.9, 1.0), r.uniform(.93, 1.0), r.uniform(.9, 1.0)], np.float32)
    pg = np.clip(page, 0, 255)[..., None] * tint[None, None, ::-1]
    img = pg * mask + bg * (1 - mask)
    st = r.uniform(.1, .5) if level == "mild" else r.uniform(.3, .9); P["light"] = st
    img = img * illum(r, Wo, Ho, st)
    if r.random() < (.2 if level == "mild" else .5):
        gain = r.uniform(.3, .7); img = img * gain; P["low_light"] = gain
    if r.random() < .5:                                            # blur: defocus or motion
        if r.random() < .5:
            sg = r.uniform(.4, 1.0) if level == "mild" else r.uniform(.6, 2.0); img = cv2.GaussianBlur(img, (0, 0), sg); P["defocus"] = sg
        else:
            n = r.randint(3, 6 if level == "mild" else 11); k = np.zeros((n, n), np.float32); k[n // 2, :] = 1; ang = r.uniform(0, 180)
            M = cv2.getRotationMatrix2D((n / 2 - .5, n / 2 - .5), ang, 1); k = cv2.warpAffine(k, M, (n, n)); k /= max(k.sum(), 1e-6); img = cv2.filter2D(img, -1, k); P["motion"] = [n, ang]
    ns = r.uniform(1, 4) if level == "mild" else r.uniform(2, 12) * (2 if "low_light" in P else 1)
    img = img + np.random.RandomState(r.randrange(2 ** 31)).randn(*img.shape).astype(np.float32) * ns; P["noise"] = ns
    img = np.clip(img, 0, 255).astype(np.uint8)
    if r.random() < .12:                                           # fax-like: half vertical resolution
        img = cv2.resize(cv2.resize(img, (Wo, max(Ho // 2, 2)), interpolation=cv2.INTER_AREA), (Wo, Ho), interpolation=cv2.INTER_LINEAR); P["half_vres"] = True
    return img, w, P
def rotate_cw(img, k):
    return np.ascontiguousarray(np.rot90(img, -k))
def rot_point(x, y, Wo, Ho, k):
    """point in the frame -> point after rotating the stored pixels k quarter turns clockwise"""
    for _ in range(k % 4): x, y, Wo, Ho = Ho - 1 - y, x, Ho, Wo
    return x, y
def encode_jpeg(img_bgr, q, dpi, exif_tag):
    im = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)); buf = io.BytesIO(); kw = {"quality": int(q), "subsampling": 2 if q < 80 else 1}
    if dpi: kw["dpi"] = (dpi, dpi)
    if exif_tag:
        ex = Image.Exif(); ex[274] = exif_tag; kw["exif"] = ex.tobytes()
    im.save(buf, "JPEG", **kw); return buf.getvalue()
