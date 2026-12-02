"""Background patches (96x96) cut from phone captures: the part of the frame that is not the page (Otsu bright component dilated).
python3 harvest_bg.py CAPTURE_DIR [CAPTURE_DIR ...] --exclude-ids EXCLUDE.jsonl [--out bg-bank]
The builder REFUSES any capture whose id (file stem) is in EXCLUDE.jsonl (one JSON object per line with a "capture_id" key: the held-out/test capture list, e.g. the VAL-100 capture
list, the same ids exclude_test_pages.py reads). --exclude-ids is required. Patches are named <capture stem>_<k>.png so the source of every patch stays traceable.
Patches with edge detail (printed text, paper edges) are refused by a Laplacian-variance filter, but still view the patches once: keep only plain surface (desk, floor, cloth, paper edge); drop any with a person, a name, a screen, readable text or a private object."""
import argparse, json, sys
from pathlib import Path
import cv2, numpy as np
ap = argparse.ArgumentParser(); ap.add_argument("dirs", nargs="+"); ap.add_argument("--exclude-ids", required=True); ap.add_argument("--out", default="bg-bank"); a = ap.parse_args()
banned = {json.loads(l)["capture_id"] for l in open(a.exclude_ids) if l.strip()}
out = Path(a.out); out.mkdir(exist_ok=True); n = 0; S = 96; refused = 0
for p in sorted(q for d in a.dirs for q in Path(d).rglob("*.jpg")):
    if p.stem in banned: refused += 1; continue
    im = cv2.imread(str(p))
    if im is None: continue
    h, w = im.shape[:2]; f = 1000 / max(h, w); im = cv2.resize(im, (int(w * f), int(h * f)), interpolation=cv2.INTER_AREA)
    g = cv2.GaussianBlur(cv2.cvtColor(im, cv2.COLOR_BGR2GRAY), (0, 0), 3); t, _ = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    page = (g > max(t * 0.8, 90)).astype(np.uint8); page = cv2.dilate(page, np.ones((21, 21), np.uint8)); bgm = (1 - page).astype(np.uint8)
    ok = cv2.erode(bgm, np.ones((S, S), np.uint8)); ys, xs = np.nonzero(ok)
    if len(ys) == 0: continue
    for k in range(3):
        i = np.random.RandomState(int(__import__("hashlib").md5(p.name.encode()).hexdigest(), 16) % 2 ** 31 + k).randint(len(ys)); y, x = ys[i], xs[i]
        patch = im[max(y - S // 2, 0): y + S // 2, max(x - S // 2, 0): x + S // 2]
        if patch.shape[0] == S and patch.shape[1] == S and patch.std() < 60 and cv2.Laplacian(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var() < 25: cv2.imwrite(str(out / f"{p.stem}_{k}.png"), patch); n += 1
print(n, "patches;", refused, "captures refused (excluded ids)")
