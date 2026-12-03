"""Phone-camera damage v2 (synth-gen): real size classes, pages filling the frame, several bend types, exposure like a phone (paper bright, dim = noise/cast/blur), contrast floor, backgrounds from TRAIN captures.
Warp is in BASE page units (flat/<id>.png coordinates); the flat page is upscaled internally when the frame needs more pixels."""
import os, glob, math, numpy as np, cv2
from pathlib import Path
from damage import homography, rotate_cw, rot_point, encode_jpeg
_BANK = None
def bank():
    global _BANK, _NAMES
    if _BANK is None: _NAMES = [Path(f).name for f in sorted(glob.glob(str(Path(os.environ.get("BG_BANK") or Path(__file__).parent / "bg-bank") / "*.png")))]; _BANK = [cv2.imread(f"{os.environ.get('BG_BANK') or Path(__file__).parent / 'bg-bank'}/{n}") for n in _NAMES]
    return _BANK
class Warp2:
    def __init__(s, W, H, Hm, bends):
        s.W, s.H, s.Hm, s.Hinv, s.b = W, H, Hm, np.linalg.inv(Hm), bends
    def disp(s, x, y):
        W, H = s.W, s.H; dx = np.zeros_like(x); dy = np.zeros_like(y)
        for b in s.b:
            k = b["t"]
            if k in ("bend", "crumple"):
                dy = dy + b["a"] * H * np.sin(2 * math.pi * b["f"] * x / W + b["ph"]) * (0.35 + 0.65 * (y / H)); dx = dx + b["b"] * W * np.sin(math.pi * b["g"] * y / H + b["ph2"]) * 0.5
            elif k == "book":
                u = (x - b["xs"] * W) / W; dx = dx + b["a"] * W * np.sin(2 * math.pi * u / 1.6) * np.exp(-(u / 0.55) ** 2); dy = dy + b["c"] * H * (1 - np.exp(-(u / 0.45) ** 2)) * (0.4 + 0.6 * y / H)
            elif k == "fold":
                ca, sa = math.cos(b["ang"]), math.sin(b["ang"]); t = (x - b["x0"] * W) * ca + (y - b["y0"] * H) * sa
                m = b["m"] * np.maximum(0, t); dx = dx - m * sa; dy = dy + m * ca
            elif k == "corner":
                cx, cy = b["cx"] * W, b["cy"] * H; r2 = ((x - cx) ** 2 + (y - cy) ** 2) / (b["R"] * max(W, H)) ** 2; e = np.exp(-r2) * b["L"] * max(W, H)
                vx, vy = (W / 2 - cx), (H / 2 - cy); n = math.hypot(vx, vy) + 1e-6; dx = dx + e * vx / n; dy = dy + e * vy / n
        return dx, dy
    def fwd(s, x, y):
        x, y = np.asarray(x, float), np.asarray(y, float); dx, dy = s.disp(x, y)
        p = np.stack([x + dx, y + dy, np.ones_like(x)], -1) @ s.Hm.T
        return p[..., 0] / p[..., 2], p[..., 1] / p[..., 2]
    def inv(s, u, v):
        q = np.stack([u, v, np.ones_like(u)], -1) @ s.Hinv.T; x0, y0 = q[..., 0] / q[..., 2], q[..., 1] / q[..., 2]; x, y = x0.copy(), y0.copy()
        for _ in range(7):
            dx, dy = s.disp(x, y); x, y = x0 - dx, y0 - dy
        return x, y
BAD3B = bool(os.environ.get("BAD3B"))             # batch 3b (after the error-by-damage numbers): line-relative blur on most pages, steep camera angles with a soft far end, sharp folds with dark or bright creases, fewer dark-only/shadow-only pages
SOFT = bool(os.environ.get("SOFT"))               # batch 3d (tables' feedback: half of the first 500 pages were unreadable): ~10% pages at the 3b strength, the rest soft with ONE dominant effect
BAD3B = BAD3B or SOFT
BAD3 = bool(os.environ.get("BAD3")) or BAD3B
_ST = {"hard": False, "dom": None}              # batch 3: bad photos (low light, noise, hand/phone shadows, strong blur, crumpling)
def bad_paper(r):
    if SOFT and not _ST["hard"]: return r.uniform(95, 150) if _ST["dom"] == "dark" else r.uniform(150, 215)
    """wide range of exposures: real phones in weak light deliver paper at 125-190; 45-125 is the harder case kept for range"""
    u = r.random()
    return (r.uniform(150, 215) if u < .25 else r.uniform(125, 190) if u < .60 else r.uniform(90, 135) if u < .82 else r.uniform(45, 95)) if not BAD3B else (r.uniform(150, 215) if u < .32 else r.uniform(120, 190) if u < .72 else r.uniform(90, 135) if u < .92 else r.uniform(55, 95))
def bad_noise(r, paper):
    if SOFT and not _ST["hard"]: return r.uniform(4, 9) if _ST["dom"] == "dark" else r.uniform(1.0, 3.5)
    """most shots are lightly noisy (phones denoise); darker shots and a tail are noisier"""
    base = r.uniform(1.5, 5.0) if r.random() < .7 else r.uniform(5, 14)
    return base * (1.0 if paper > 130 else 1.4 if paper > 90 else 1.8)
def shade_field(r, W, H, bends, strong):
    """multiplicative shading on the flat page (fold crease, corner lift, book gutter, hand shadow), computed small and resized"""
    w, h = max(W // 4, 8), max(H // 4, 8); yy, xx = np.mgrid[0:h, 0:w].astype(np.float32); xx *= 4; yy *= 4; sh = np.ones((h, w), np.float32); info = []
    for b in bends:
        if b["t"] == "fold":
            ca, sa = math.cos(b["ang"]), math.sin(b["ang"]); t = (xx - b["x0"] * W) * ca + (yy - b["y0"] * H) * sa
            sh *= 1 - (0.30 if not BAD3B else b.get('crease', .3)) * np.exp(-(t / (5.0 if not BAD3B else b.get('cw', 5.0))) ** 2); sh *= np.where(t > 0, 1 - 0.10 * np.minimum(t / 200, 1), 1); info.append("fold")
        elif b["t"] == "corner":
            r2 = ((xx - b["cx"] * W) ** 2 + (yy - b["cy"] * H) ** 2) / (b["R"] * max(W, H)) ** 2; sh *= 1 - 0.22 * np.exp(-r2 * 0.8); info.append("corner")
        elif b["t"] == "book":
            u = (xx - b["xs"] * W) / W; sh *= 1 - 0.28 * np.exp(-(u / 0.07) ** 2) - 0.06 * np.exp(-(u / 0.3) ** 2); info.append("book")
    if BAD3:
        for b in bends:                                              # crumple ripples also shade the paper
            if b["t"] == "crumple": sh *= 1 + b["s"] * np.sin(2 * math.pi * b["f"] * xx / W + b["ph"]) * np.sin(2 * math.pi * b["g"] * yy / H + b["ph2"])
        info.append("crumple") if any(b["t"] == "crumple" for b in bends) else None
        if r.random() < .6:                                          # phone shadow: a straight soft-edged dark half-plane/band across the page
            ang = r.uniform(0, math.pi); t = ((xx - r.uniform(.2, .8) * W) * math.cos(ang) + (yy - r.uniform(.2, .8) * H) * math.sin(ang)); wd = r.uniform(.15, .45) * max(W, H); pen = r.uniform(8, 60)
            dark = r.uniform(.25, .6)
            if r.random() < .5: sh *= 1 - dark / (1 + np.exp(np.clip(-(t - wd * r.choice([-1, 1])) / pen, -50, 50)))
            else: sh *= 1 - dark * np.exp(-(t / wd) ** 2)
            info.append("phone_shadow")
    if r.random() < (.35 if strong else .12) if not BAD3 else (r.random() < (.8 if not BAD3B else .45)) if not (SOFT and not _ST["hard"]) else (_ST["dom"] == "shadow"):       # hand / object shadow
        cx, cy = r.uniform(-.1, 1.1) * W, r.uniform(-.1, 1.1) * H; rx, ry = r.uniform(.12, .35) * W, r.uniform(.1, .3) * H; a = r.uniform(.15, .38) if not BAD3 else r.uniform(.3, .7)
        sh *= 1 - a * np.exp(-(((xx - cx) / rx) ** 2 + ((yy - cy) / ry) ** 2) ** 1.5); info.append("hand")
    return cv2.resize(np.clip(sh, .3, 1), (W, H), interpolation=cv2.INTER_CUBIC), info
def background(r, Wo, Ho):
    B = bank()
    if B and r.random() < .6:
        t = r.choice(B); background.last = _NAMES[[id(x) for x in B].index(id(t))]; z = r.uniform(.8, 1.9); t = cv2.resize(t, None, fx=z, fy=z, interpolation=cv2.INTER_CUBIC); th, tw = t.shape[:2]
        reps = (Ho // th + 2, Wo // tw + 2); big = np.tile(np.concatenate([t, t[:, ::-1]], 1), (1, 1)); big = np.concatenate([big, big[::-1]], 0); big = np.tile(big, (reps[0] // 2 + 1, reps[1] // 2 + 1, 1))
        img = big[:Ho, :Wo].astype(np.float32); kind = "bank"; img = img + 0.8 * (img - cv2.GaussianBlur(img, (0, 0), 3))
        n = np.random.RandomState(r.randrange(2 ** 31)).randn(Ho // 64 + 2, Wo // 64 + 2).astype(np.float32); img *= (1 + .10 * cv2.resize(n, (Wo, Ho), interpolation=cv2.INTER_CUBIC))[..., None]
        return np.clip(img, 0, 255), kind
    k = r.choice(["wood", "dark", "white", "grey", "wood", "cloth"])
    base = {"wood": (125, 88, 58), "dark": (38, 38, 42), "white": (225, 225, 222), "grey": (150, 150, 155), "cloth": (70, 85, 110)}[k]
    rs = np.random.RandomState(r.randrange(2 ** 31)); img = np.ones((Ho, Wo, 3), np.float32) * np.array(base, np.float32)[::-1]
    n = rs.randn(Ho // 32 + 2, Wo // 32 + 2).astype(np.float32); img *= (1 + .08 * cv2.resize(n, (Wo, Ho), interpolation=cv2.INTER_CUBIC))[..., None]
    if k == "wood":
        ang = r.uniform(0, math.pi); yy, xx = np.mgrid[0:Ho, 0:Wo].astype(np.float32); t = (xx * math.cos(ang) + yy * math.sin(ang)) / r.uniform(14, 40)
        img *= (1 + .12 * np.sin(t + 3 * cv2.resize(n, (Wo, Ho), interpolation=cv2.INTER_CUBIC)))[..., None]
    return np.clip(img, 0, 255), k
def pick_bends(r, level):
    if level == "none": return []
    out = []; kinds = ["bend", "bend", "book", "fold", "corner"]
    n = 1 if level == "mild" else r.choice([1, 2, 2])
    if BAD3 and level != "mild": n = r.choice([2, 3, 4])
    for k in r.sample(kinds, n):
        sc = .4 if level == "mild" else (1.0 if not BAD3 else 1.5)
        if k == "bend": out.append({"t": "bend", "a": r.uniform(0, .02) * sc, "f": r.uniform(.5, 1.8), "ph": r.uniform(0, 6.28), "b": r.uniform(0, .015) * sc, "g": r.uniform(.5, 1.5), "ph2": r.uniform(0, 6.28)})
        elif k == "book": out.append({"t": "book", "xs": r.uniform(.3, .7), "a": r.uniform(.01, .05) * sc, "c": r.uniform(0, .02) * sc})
        elif k == "fold":
            fb = {"t": "fold", "ang": r.choice([0, math.pi / 2]) + r.uniform(-.25, .25), "x0": r.uniform(.2, .8), "y0": r.uniform(.2, .8), "m": r.uniform(.03, .12) * sc}
            if BAD3B and level != "mild": fb.update(m=r.uniform(.05, .2), crease=r.choice([-1, 1]) * r.uniform(.15, .45), cw=r.uniform(1.5, 6.0))     # sharper fold, a dark or a bright crease
            out.append(fb)
        else: out.append({"t": "corner", "cx": r.choice([0, 1]) + r.uniform(-.05, .05), "cy": r.choice([0, 1]) + r.uniform(-.05, .05), "R": r.uniform(.15, .3), "L": r.uniform(.02, .07) * sc})
    if SOFT and not _ST["hard"] and _ST["dom"] == "fold" and level != "mild":
        for _ in range(r.randint(2, 3)): out.append({"t": "fold", "ang": r.choice([0, math.pi / 2]) + r.uniform(-.4, .4), "x0": r.uniform(.15, .85), "y0": r.uniform(.15, .85), "m": r.uniform(.03, .12), "crease": r.choice([-1, 1]) * r.uniform(.2, .5), "cw": r.uniform(1.5, 5.0)})
    if BAD3 and level != "mild":                                      # crumpled paper: several high-frequency ripples
        for _ in range(r.randint(2, 5) if not (SOFT and not _ST["hard"]) else r.randint(0, 3) if _ST["dom"] != "crumple" else r.randint(2, 4)): out.append({"t": "crumple", "a": r.uniform(.002, .007) * (0.5 if SOFT and not _ST["hard"] else 1), "f": r.uniform(2.5, 7), "ph": r.uniform(0, 6.28), "b": r.uniform(.001, .005), "g": r.uniform(2, 6), "ph2": r.uniform(0, 6.28), "s": r.uniform(.04, .12) * (0.5 if SOFT and not _ST["hard"] else 1)})
    return out
def damage_sharp(r, flat, W, H, lh, level):
    """SHARP mode (after modern's real-vs-synthetic line measures): a full-resolution phone frame with the page filling it, large letters, almost no blur, light sensor noise;
    about 15% of pages dim and unevenly lit at the strength of real dim photos (paper 115-150)."""
    P = {"level": level, "version": 2, "sharp": True, "size_class": "big"}
    L = r.uniform(3250, 3900); a = r.choices([.75, .5625], [.85, .15])[0]; portrait = H >= W
    Wo, Ho = (int(L * a), int(L)) if portrait else (int(L), int(L * a))
    frac = r.uniform(.92, 1.0); sc = min(Wo * frac / W, Ho * frac / H); P.update(page_fraction=frac, frame=[Wo, Ho], page_scale=sc, line_px=lh * sc)
    cx, cy = Wo / 2, Ho / 2; hw, hh = W * sc / 2, H * sc / 2
    tilt = 0.0 if level == "none" else math.radians(r.uniform(-2, 2) if level == "mild" else r.uniform(-5, 5)); jit = 0 if level == "none" else (.015 if level == "mild" else .04)
    P["tilt_deg"] = math.degrees(tilt); P["persp"] = jit; corners = []
    for sx, sy in [(-1, -1), (1, -1), (1, 1), (-1, 1)]:
        x, y = sx * hw, sy * hh
        corners.append((cx + x * math.cos(tilt) - y * math.sin(tilt) + r.uniform(-jit, jit) * hw, cy + x * math.sin(tilt) + y * math.cos(tilt) + r.uniform(-jit, jit) * hh))
    Hm = homography([(0, 0), (W, 0), (W, H), (0, H)], corners)
    bends = [] if level == "none" else pick_bends(r, "mild"); P["bends"] = [b["t"] for b in bends if b["t"] in ("bend", "book", "fold", "corner")]
    w = Warp2(W, H, Hm, bends); f = max(1, math.ceil(sc)); P["flat_upscale"] = f
    fl = cv2.resize(flat, None, fx=f, fy=f, interpolation=cv2.INTER_LANCZOS4).astype(np.float32) if f > 1 else flat.astype(np.float32)
    u, v = np.meshgrid(np.arange(Wo, dtype=np.float32), np.arange(Ho, dtype=np.float32)); fx, fy = w.inv(u, v); mx, my = (fx * f).astype(np.float32), (fy * f).astype(np.float32); del fx, fy, u, v
    page = cv2.remap(fl, mx, my, cv2.INTER_AREA if sc < f * .7 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=-1)
    inside = (mx >= 0) & (mx < fl.shape[1]) & (my >= 0) & (my < fl.shape[0]); mask = cv2.GaussianBlur(inside.astype(np.float32), (0, 0), .8)[..., None]; del mx, my, fl
    tint = np.array([r.uniform(.965, 1.0), r.uniform(.975, 1.0), r.uniform(.96, 1.0)], np.float32)
    bg, bk = background(r, Wo, Ho); P["background"] = bk
    if bk == "bank": P["bank_patch"] = background.last
    thin = r.uniform(0, .9); P["thinned"] = round(thin, 2)          # real prints photograph with thinner strokes than the flat render: blend in a one-pixel dilation of the paper
    page = np.clip(page, 0, 255).astype(np.float32); page = page * (1 - thin) + cv2.dilate(page, np.ones((3, 3), np.uint8)) * thin
    img = np.clip(page, 0, 255)[..., None] * tint[None, None, :] * mask + bg * (1 - mask)
    dim = r.random() < .06; P["dim"] = dim; P["group"] = "hard" if dim else "main"
    yy, xx = np.mgrid[0:Ho, 0:Wo].astype(np.float32); st = r.uniform(.18, .40) if dim else r.uniform(.06, .36); ang = r.uniform(0, 2 * math.pi)
    img *= (1 - st * (((xx / Wo - .5) * math.cos(ang) + (yy / Ho - .5) * math.sin(ang)) + .5))[..., None]; P["light"] = st; del yy, xx
    pm = mask[..., 0] > .98; T = r.uniform(115, 160) if dim else r.uniform(187, 222); P["paper_target"] = T
    if pm.sum() > 100:
        lum = img.mean(-1)[pm]; img *= float(np.clip(T / max(float(np.percentile(lum, 90)), 1), .3, 4))
        lum = np.clip(img, 0, 255).mean(-1)[pm]; p90, p2 = float(np.percentile(lum, 90)), float(np.percentile(lum, 2)); span = p90 - p2
        want = r.uniform(85, 120) if dim else r.uniform(148, 192)           # ink-to-paper contrast as measured on real photos
        k = float(np.clip(want / max(span, 5), .4, 2.0)); img = p90 - (p90 - img) * k; P["contrast_stretch"] = k
    sg = r.uniform(1.0, 1.8) if dim else r.uniform(0, .45) if level != "strong" else r.uniform(.25, .75)     # slight softness in frame pixels
    extra = 0.0 if dim else r.uniform(.2, .75)          # a camera's blur differs by direction: vertical strokes stay a little sharper than horizontal ones
    if not dim: img = np.clip(img, 0, 255)
    lift = 0.0 if dim else r.uniform(4, 40)            # a camera never delivers pure black ink; the paper level stays where it is
    if lift and pm.sum() > 100: img = lift + img * (1 - lift / max(float(np.percentile(img.mean(-1)[pm], 90)), 60))
    sy = math.hypot(sg, extra)
    if sy > .25: img = cv2.GaussianBlur(img, (0, 0), sigmaX=max(sg, .05), sigmaY=sy)
    P["soft_sigma_px"] = round(sg, 2); P["soft_sigma_y_px"] = round(sy, 2); P["black_lift"] = round(lift, 1)
    ns = r.uniform(.8, 3.0) * (1.8 if dim else 1.0); P["noise"] = ns
    img = img + np.random.RandomState(r.randrange(2 ** 31)).randn(*img.shape).astype(np.float32) * ns
    return np.clip(img, 0, 255).astype(np.uint8), w, P
def damage2(r, flat, W, H, lh, level, small=0):
    if os.environ.get("SHARP"): return damage_sharp(r, flat, W, H, lh, level)
    P = {"level": level, "version": 2}
    if SOFT:
        _ST["hard"] = r.random() < .10; _ST["dom"] = r.choice(["blur", "dark", "crumple", "fold", "angle", "shadow"]); P["soft_hard"] = _ST["hard"]; P["soft_dominant"] = None if _ST["hard"] else _ST["dom"]
    cl = r.choices(["big", "mid", "small"], [.7, .3, 0] if small else [.5, .3, .2])[0]; L = {"big": r.uniform(3000, 4032), "mid": r.uniform(1600, 3000), "small": r.uniform(900, 1600)}[cl]; P["size_class"] = cl
    portrait = H >= W; a = r.choices([.75, .5625, 1.0], [.7, .15, .15])[0]
    if a < 1: Wo, Ho = (int(L * a), int(L)) if portrait else (int(L), int(L * a))
    else: Wo = Ho = int(L)
    frac = r.uniform(.93, 1.0) if level == "none" else r.choices([r.uniform(.9, 1.0), r.uniform(.75, .9), r.uniform(.55, .75)], [.7, .22, .08])[0]; P["page_fraction"] = frac
    sc = min(Wo * frac / W, Ho * frac / H)
    if SOFT and not _ST["hard"] and lh * sc < 20 and r.random() < .85:          # line height at least 20 px on most pages: a bigger frame (phones go to 4032 px)
        k = min(20 / (lh * sc), 4032 / max(Wo, Ho))
        if k > 1: Wo, Ho = int(Wo * k), int(Ho * k); sc = min(Wo * frac / W, Ho * frac / H)
    P["frame"] = [Wo, Ho]; P["page_scale"] = sc; P["line_px"] = lh * sc
    cx, cy = Wo / 2 + r.uniform(-.03, .03) * Wo * (1 - frac + .1), Ho / 2 + r.uniform(-.03, .03) * Ho * (1 - frac + .1); hw, hh = W * sc / 2, H * sc / 2
    tilt = 0.0 if level == "none" else math.radians(r.uniform(-3, 3) if level == "mild" else r.uniform(-9, 9)); jit = 0 if level == "none" else (0.025 if level == "mild" else 0.07)
    P["tilt_deg"] = math.degrees(tilt); P["persp"] = jit
    corners = []
    for sx, sy in [(-1, -1), (1, -1), (1, 1), (-1, 1)]:
        x, y = sx * hw, sy * hh; xr = x * math.cos(tilt) - y * math.sin(tilt); yr = x * math.sin(tilt) + y * math.cos(tilt)
        corners.append((cx + xr + r.uniform(-jit, jit) * hw, cy + yr + r.uniform(-jit, jit) * hh))
    if BAD3B and level != "none" and r.random() < ((.3) if not SOFT else (.9 if _ST["dom"] == "angle" and not _ST["hard"] else .15)):                  # steep camera angle (35-55 deg): the far end is smaller; a soft far end is added after the warp
        f = r.uniform(.15, .42); far = 0 if r.random() < .8 else 2          # corners 0,1 are the top edge
        for i in ((0, 1) if far == 0 else (2, 3)):
            x, y = corners[i]; corners[i] = (cx + (x - cx) * (1 - f), y + (cy - y) * f * .55)
        P["steep"] = round(f, 2); P["steep_far_top"] = far == 0
    Hm = homography([(0, 0), (W, 0), (W, H), (0, H)], corners); bends = pick_bends(r, level); P["bends"] = [b["t"] for b in bends]
    w = Warp2(W, H, Hm, bends); f = max(1, math.ceil(sc)); P["flat_upscale"] = f
    fl = cv2.resize(flat, None, fx=f, fy=f, interpolation=cv2.INTER_LANCZOS4).astype(np.float32) if f > 1 else flat.astype(np.float32)
    if level != "none":
        sh, info = shade_field(r, fl.shape[1], fl.shape[0], bends, level == "strong"); fl = fl * sh; P["shade"] = info
        if r.random() < (.12 if level == "mild" else .25):
            al = r.uniform(.03, .1); other = cv2.GaussianBlur(np.fliplr(fl), (0, 0), 1.5 * f); fl = fl * (1 - al * (1 - other / 255.0)); P["show_through"] = al
    u, v = np.meshgrid(np.arange(Wo, dtype=np.float32), np.arange(Ho, dtype=np.float32)); fx, fy = w.inv(u, v)
    mx, my = (fx * f).astype(np.float32), (fy * f).astype(np.float32); del fx, fy, u, v
    page = cv2.remap(fl, mx, my, cv2.INTER_AREA if sc < f * .7 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=-1)
    inside = (mx >= 0) & (mx < fl.shape[1]) & (my >= 0) & (my < fl.shape[0]); mask = cv2.GaussianBlur(inside.astype(np.float32), (0, 0), 0.8)[..., None]; del mx, my
    tint = np.array([r.uniform(.965, 1.0), r.uniform(.975, 1.0), r.uniform(.96, 1.0)], np.float32); dim = r.random() < (.1 if level == "none" else .3)
    if dim: tint = tint * np.array([.86, .95, 1.0], np.float32); P["dim_cast"] = True      # warm cast (BGR order)
    pg = np.clip(page, 0, 255)[..., None] * tint[None, None, :]
    bg, bk = background(r, Wo, Ho); P["background"] = bk
    if bk == "bank": P["bank_patch"] = background.last
    img = pg * mask + bg * (1 - mask)
    if level != "none":                                              # uneven light, a gradient (never a dark sheet)
        yy, xx = np.mgrid[0:Ho, 0:Wo].astype(np.float32); st = r.uniform(.05, .22) if level == "mild" else r.uniform(.12, .38); ang = r.uniform(0, 2 * math.pi)
        g = 1 - st * (((xx / Wo - .5) * math.cos(ang) + (yy / Ho - .5) * math.sin(ang)) + .5); vig = 1 - st * .35 * (((xx / Wo - .5) ** 2 + (yy / Ho - .5) ** 2) * 2)
        img *= (g * vig)[..., None]; P["light"] = st; del yy, xx, g, vig
    pm = mask[..., 0] > .98
    if pm.sum() > 100:                                               # phone exposure: paper comes out bright
        lum = img.mean(-1)[pm]; p90 = float(np.percentile(lum, 90)); T = (r.uniform(175, 250) if r.random() > .03 else r.uniform(110, 170)) if not BAD3 else bad_paper(r)
        img *= float(np.clip(T / max(p90, 1), .4, 4)); P["paper_target"] = T
        lum = np.clip(img, 0, 255).mean(-1)[pm]; p90, p2 = float(np.percentile(lum, 90)), float(np.percentile(lum, 2)); span = p90 - p2
        floor = (r.uniform(25, 50) if r.random() < .04 else 62) if not BAD3 else r.uniform(34, 62)
        if span < floor: k = min(floor / max(span, 5), 3.0); img = p90 - (p90 - img) * k; P["contrast_stretch"] = k
    lp = P["line_px"]
    if BAD3B:                                                         # blur scaled to the letters: motion 0.1-0.35 and focus disk radius 0.05-0.15 of a line height (a few stronger)
        if level != "none" and r.random() < .85:
            ex = r.random() < .08; kind = r.choices(["motion", "focus", "both"], [.4, .4, .2] if not (SOFT and not _ST["hard"]) else [.45, .45, .1])[0]
            if kind in ("focus", "both"):
                R = lp * ((r.uniform(.05, .15) if not ex else r.uniform(.15, .19)) if not (SOFT and not _ST["hard"]) else r.uniform(.02, .08)); rr = max(1, int(math.ceil(R))); k = np.zeros((2 * rr + 1, 2 * rr + 1), np.float32); cv2.circle(k, (rr, rr), max(int(round(R)), 1), 1, -1); k /= k.sum()
                img = cv2.filter2D(img, -1, k); P["defocus_disk_px"] = round(R, 2); P["defocus_over_line_cfg"] = round(R / lp, 3)
            if kind in ("motion", "both"):
                Lm = lp * ((r.uniform(.1, .35) if not ex else r.uniform(.35, .55)) if not (SOFT and not _ST["hard"]) else r.uniform(.05, .2)); n = max(3, int(round(Lm))) | 1; k = np.zeros((n, n), np.float32); k[n // 2, :] = 1; ang = r.uniform(0, 180)
                M = cv2.getRotationMatrix2D((n / 2 - .5, n / 2 - .5), ang, 1); k = cv2.warpAffine(k, M, (n, n)); k /= max(k.sum(), 1e-6); img = cv2.filter2D(img, -1, k); P["motion"] = [n, ang]; P["motion_over_line_cfg"] = round(Lm / lp, 3)
        if P.get("steep"):                                            # soft far end: blend toward a blurred copy along the depth axis
            sgm = max(1.5, lp * .12); bl = cv2.GaussianBlur(img, (0, 0), sgm); ramp = np.linspace(1, 0, Ho, dtype=np.float32) if P["steep_far_top"] else np.linspace(0, 1, Ho, dtype=np.float32)
            img = img * (1 - ramp[:, None, None]) + bl * ramp[:, None, None]
    if not BAD3B:
        both = BAD3 and level == "strong" and r.random() < .35
        if level != "none" and (r.random() < (.5 if not BAD3 else .92)):
            defo = r.random() < .5 or both
            if defo:
                sg = (max(Wo, Ho) / 4000.0) * (r.uniform(.4, 1.4) if level == "mild" else (r.uniform(.6, 3.2) if not BAD3 else r.uniform(1.0, 4.5)))       # blur in frame pixels (not relative to the text), so small print suffers more
                if BAD3: img = cv2.GaussianBlur(img, (0, 0), sg); P["defocus"] = sg      # (batch 2 never applied this blur: the call sat inside the comment; kept as is for reproducibility)
            if not defo or both:
                n = max(3, int((max(Wo, Ho) / 4000.0) * (r.uniform(2, 6) if level == "mild" else (r.uniform(3, 14) if not BAD3 else r.uniform(6, 24))))) | 1; k = np.zeros((n, n), np.float32); k[n // 2, :] = 1; ang = r.uniform(0, 180)
                M = cv2.getRotationMatrix2D((n / 2 - .5, n / 2 - .5), ang, 1); k = cv2.warpAffine(k, M, (n, n)); k /= max(k.sum(), 1e-6); img = cv2.filter2D(img, -1, k); P["motion"] = [n, ang]
    ns = (r.uniform(1, 4) if level == "mild" else r.uniform(2, 9)) * (2.5 if dim else 1) * (1 if level != "none" else .5)
    if BAD3: ns = bad_noise(r, P.get("paper_target", 180))            # low-light sensor noise, tied to how dark the shot is
    nz = np.random.RandomState(r.randrange(2 ** 31)).randn(*img.shape).astype(np.float32) * ns
    if BAD3 and r.random() < .5: nz = cv2.GaussianBlur(nz, (0, 0), r.uniform(.6, 1.2)) * 1.6           # smeared by the phone's denoiser
    img = img + nz; P["noise"] = ns
    img = np.clip(img, 0, 255).astype(np.uint8)
    if r.random() < .10: img = cv2.resize(cv2.resize(img, (Wo, max(Ho // 2, 2)), interpolation=cv2.INTER_AREA), (Wo, Ho), interpolation=cv2.INTER_LINEAR); P["half_vres"] = True
    return img, w, P
