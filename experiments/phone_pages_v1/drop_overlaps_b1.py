"""Batch 1: drop crops of lines whose quad overlaps another line's quad (ink of two cells on top of each other) from units.jsonl; the originals stay in units-all.jsonl and the labels get overlap=true."""
import json, sys, numpy as np, cv2
from pathlib import Path
O = Path(sys.argv[1]); units = {}
if not (O / "units-all.jsonl").exists(): (O / "units.jsonl").rename(O / "units-all.jsonl")
for l in open(O / "units-all.jsonl"): u = json.loads(l); units[u["id"]] = u
dropped = tot = 0; pages_hit = 0; out = open(O / "units.jsonl", "w")
for pid, u in units.items():
    lab = json.load(open(O / "labels" / f"{pid}.json")); L = lab["lines"]
    quads = [np.float32(l["quad_page_frame"]) for l in L]; bad = set()
    bb = [(q[:, 0].min(), q[:, 1].min(), q[:, 0].max(), q[:, 1].max()) for q in quads]
    for i in range(len(L)):
        for j in range(i + 1, len(L)):
            a, b = bb[i], bb[j]
            if a[0] >= b[2] or b[0] >= a[2] or a[1] >= b[3] or b[1] >= a[3]: continue
            ar, _ = cv2.intersectConvexConvex(quads[i], quads[j])
            if ar > 0.04 * min(cv2.contourArea(quads[i]), cv2.contourArea(quads[j])): bad.add(i); bad.add(j)
    bid = {L[i]["id"] for i in bad}
    for i, l in enumerate(L): l["overlap"] = i in bad
    (O / "labels" / f"{pid}.json").write_text(json.dumps(lab, ensure_ascii=False))
    keep = [x for x in u["lines"] if x["id"] not in bid]; tot += len(u["lines"]); dropped += len(u["lines"]) - len(keep); pages_hit += bool(bid)
    u["lines"] = keep; u["pins"]["crop_sha256"] = {k: v for k, v in u["pins"]["crop_sha256"].items() if k not in bid}
    out.write(json.dumps(u, ensure_ascii=False) + "\n")
print("lines", tot, "dropped", dropped, "pages with overlaps", pages_hit)
