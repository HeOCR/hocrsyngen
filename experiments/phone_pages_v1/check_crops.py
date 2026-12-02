"""Automatic crop check (last step of every batch): read a random sample of crops with the released recognizer (heocr_modern_v1 traineddata shipped in the heocr wheel, tesseract psm 7)
and compare with the labels, split by EXIF tag x level x bend.  A group far worse than the others means a cutting fault.
python3 check_crops.py OUT [--recut] [--n 100] [--seed 1]   (--recut reads OUT/recut/{labels,crops}, else OUT/{labels,crops})"""
import sys, json, glob, random, subprocess, tempfile, os, collections, argparse
from pathlib import Path
ap = argparse.ArgumentParser(); ap.add_argument("out"); ap.add_argument("--recut", action="store_true"); ap.add_argument("--n", type=int, default=100); ap.add_argument("--seed", type=int, default=1); ap.add_argument("--model", default="heocr_modern_measured"); ap.add_argument("--tessdata", default=os.path.expanduser("~/.cache/heocr/models"))
a = ap.parse_args(); base = Path(a.out) / ("recut" if a.recut else "."); import heocr
TD = a.tessdata if (Path(a.tessdata) / (a.model + ".traineddata")).exists() else str(Path(heocr.__file__).parent / "models_data"); rnd = random.Random(a.seed)
def cer(x, y):
    if not y: return 0.0 if not x else 1.0
    p = list(range(len(y) + 1))
    for i, cx in enumerate(x, 1):
        c = [i]
        for j, cy in enumerate(y, 1): c.append(min(p[j] + 1, c[j - 1] + 1, p[j - 1] + (cx != cy)))
        p = c
    return p[-1] / len(y)
groups = collections.defaultdict(list)
for f in glob.glob(str(base / "labels" / "*.json")):
    d = json.load(open(f)); tag = d["orientation"]["exif_orientation_tag"]; m = d["damage"]
    g = (f"tag{tag}", "strong" if m["level"] == "strong" else "none/mild", "bent" if any(b != "crumple" for b in m.get("bends", [])) else "flat")
    for ln in d["lines"]:
        if ln.get("crop") and len(ln["text"].strip()) >= 6: groups[g].append((str(base / ln["crop"]["path"]), ln["text"].strip()))
res = {}
for g, items in sorted(groups.items()):
    s = rnd.sample(items, min(a.n, len(items))); errs = []
    for p, t in s:
        r = subprocess.run(["tesseract", p, "-", "--tessdata-dir", TD, "-l", a.model if (Path(TD) / (a.model + ".traineddata")).exists() else "heocr_modern_v1", "--psm", "7"], capture_output=True, text=True).stdout.strip()
        errs.append(cer(r, t))
    res[g] = (len(s), sum(errs) / len(errs), sum(e <= 0.2 for e in errs) / len(errs)); print(g, res[g], flush=True)
best = min(v[1] for v in res.values())                      # reference: the best group (when many groups are broken the median is not safe)
for g, v in res.items():
    if v[0] >= 20 and v[1] > best + 0.4: print("SUSPECT GROUP", g, v)
json.dump({str(k): v for k, v in res.items()}, open(base / "crop_check.json", "w"), indent=1)
