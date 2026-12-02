"""Re-cut the line crops of finished pages from their JPEG with the fixed cutter (EXIF tag ignored, cut along the bend).
python3 recut_crops.py OUT SHARD NSHARDS  -> writes NEW files OUT/recut/crops/<page>/*.png and OUT/recut/labels/<page>.json (crop paths relative to OUT/recut); the old crops/ and labels/ are not touched
(shas in existing receipts stay valid; delete the old ones once every consumer has switched). python3 recut_crops.py OUT merge -> OUT/recut/units.jsonl from OUT/units.jsonl with the new pins.
Needs only the stored JPEG and the label's line polygons (first half of the 12-point polygon is the top edge left to right, second half the bottom edge right to left)."""
import sys, json, glob, hashlib
from pathlib import Path
import numpy as np, cv2
sys.path.insert(0, str(Path(__file__).parent)); import cutter
out = Path(sys.argv[1])
if sys.argv[2] == "merge":
    lines = []
    for l in open(out / "units.jsonl"):
        u = json.loads(l); lab = json.load(open(out / "recut" / "labels" / f"{u['id']}.json"))
        u["pins"]["crop_sha256"] = {ln["id"]: ln["crop"]["sha256"] for ln in lab["lines"] if ln.get("crop")}
        lines.append(json.dumps(u, ensure_ascii=False))
    (out / "recut" / "units.jsonl").write_text("\n".join(lines) + "\n"); print(len(lines)); sys.exit()
sh, nsh = int(sys.argv[2]), int(sys.argv[3]); labs = sorted(glob.glob(str(out / "labels" / "*.json")))[sh::nsh]; n = 0
for lf in labs:
    d = json.load(open(lf)); pid = d["page_id"]
    g = cv2.imread(str(out / "images" / f"{pid}.jpg"), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)
    for ln in d["lines"]:
        c = ln.get("crop")
        if not c: continue
        p = ln["polygon"]; h = len(p) // 2
        png = cv2.imencode(".png", cutter.strip(g, p[:h], p[h:][::-1], tuple(c["size"]), pad_v=0.35))[1].tobytes()
        c["path"] = c["path"]; dst = out / "recut" / c["path"]; dst.parent.mkdir(parents=True, exist_ok=True); dst.write_bytes(png); c["sha256"] = hashlib.sha256(png).hexdigest(); n += 1
    (out / "recut" / "labels").mkdir(parents=True, exist_ok=True); json.dump(d, open(out / "recut" / "labels" / Path(lf).name, "w"), ensure_ascii=False)
print(sh, nsh, len(labs), "pages", n, "crops")
