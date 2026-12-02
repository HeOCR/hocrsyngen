"""Which bg-bank patch did each page use?  Replays the page's rng up to background() (no files written).  python3 replay_bank.py OUTDIR  -> OUTDIR/bank_patch_by_page.json"""
import sys, os, json, random, glob, time
import numpy as np, cv2
from pathlib import Path
from multiprocessing import Pool
sys.path.insert(0, str(Path(__file__).parent))
import damage2 as D2, layouts, textgen as T
names = [Path(f).name for f in sorted(glob.glob(str(Path(__file__).parent / "bg-bank/*.png")))]
class Got(Exception): pass
def fake_bg(r, Wo, Ho):
    if r.random() < .6:
        t = r.choice(D2.bank()); raise Got(names[[id(x) for x in D2.bank()].index(id(t))])
    raise Got(None)
D2.background = fake_bg
class Shim:
    def __getattr__(s, k): return getattr(cv2, k)
    @staticmethod
    def resize(a, dsize, fx=0, fy=0, interpolation=None):
        if dsize is None: return np.zeros((max(1, int(a.shape[0] * fy)), max(1, int(a.shape[1] * fx))), np.float32)
        return cv2.resize(a, dsize, interpolation=interpolation)
    @staticmethod
    def remap(src, mx, my, *a, **k): return np.zeros(mx.shape, np.float32)
D2.cv2 = Shim()
D2.Warp2.inv = lambda s, u, v: (np.zeros_like(u), np.zeros_like(v))
def one(a):
    out, seed = a; pid = f"SPH-{seed:08d}"; lab = json.load(open(f"{out}/labels/{pid}.json")); dm = lab["damage"]
    W, H = lab["flat_size"]; flat = np.zeros((H, W), np.uint8); lh = dm["line_px"] / dm["page_scale"]
    for small in (lab.get('small_print_factor', 0) or 0,):
        r = random.Random(seed * 7919 + 13); level = r.choices(["none", "mild", "strong"], [.25, .35, .40])[0]
        if level != dm["level"]: continue
        try: D2.damage2(r, flat, W, H, lh, level, small)
        except Got as g:
            P = sys._getframe(0).f_locals  # unused
            return seed, str(g), small
        except Exception as e: return seed, "ERR " + repr(e)[:80], small
    return seed, "nomatch", -1
if __name__ == "__main__":
    out = sys.argv[1]; seeds = [int(Path(f).stem.split('-')[1]) for f in sorted(glob.glob(f"{out}/labels/*.json"))]
    lim = int(sys.argv[2]) if len(sys.argv) > 2 else None
    if lim: seeds = seeds[:lim]
    t = time.time()
    with Pool(2) as P: res = P.map(one, [(out, s) for s in seeds], chunksize=8)
    json.dump({f"SPH-{s:08d}": [v, sm] for s, v, sm in res}, open(f"{out}/bank_patch_by_page{'_test' if lim else ''}.json", "w")); print(len(res), time.time() - t)
