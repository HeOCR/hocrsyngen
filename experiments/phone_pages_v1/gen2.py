"""Synthetic phone pages: python3 -B gen.py OUTDIR SEED0 N [WORKERS]. Per page: flat/<id>.png (undamaged), images/<id>.jpg (damaged, EXIF/dpi as written), labels/<id>.json, warp/<id>.npz, crops/<id>/<line>.png, units.jsonl."""
import hashlib, io, json, math, os, random, sys, time
from multiprocessing import Pool
from pathlib import Path
import numpy as np, cv2
from PIL import Image
sys.path.insert(0, str(Path(__file__).parent))
import layouts, damage as D, damage2 as D2, textgen as T, cutter
layouts.P_SMALL = float(__import__('os').environ.get('P_SMALL', '0'))
SCHEMA = "heocr.synth_phone_page.v2"
def quad_of(w, k, Wo0, Ho0, box, pad=0.0):
    l, t, r, b = box; l -= pad; r += pad; t -= pad; b += pad
    pts = [(l, t), (r, t), (r, b), (l, b)]; out = []
    for x, y in pts:
        fx, fy = w.fwd(np.array(x), np.array(y)); out.append(D.rot_point(float(fx), float(fy), Wo0, Ho0, k))
    return out
def poly_of(w, k, Wo0, Ho0, box, n=6):
    l, t, r, b = box; xs = np.linspace(l, r, n); top = [(x, t) for x in xs]; bot = [(x, b) for x in xs[::-1]]; out = []
    for x, y in top + bot:
        fx, fy = w.fwd(np.array(x), np.array(y)); out.append(D.rot_point(float(fx), float(fy), Wo0, Ho0, k))
    return [[round(a, 1), round(b_, 1)] for a, b_ in out]
def rnd(q): return [[round(a, 1), round(b, 1)] for a, b in q]
def make(args):
    out, seed = args; out = Path(out); r = random.Random(seed * 7919 + 13); pid = f"SPH-{seed:08d}"
    try:
        if os.environ.get('NO_REAL'): T.REAL = False
        T.load_real() if T.REAL is None else None
        p = layouts.build_clean(seed)
        if len(p.items) < 3: return {"id": pid, "skipped": "few_items"}
        lh = float(np.median([(it["box"][3] - it["box"][1]) for it in p.items]))
        flat = np.array(p.img)
        level = r.choices(["none", "mild", "strong"], [float(x) for x in os.environ["LEVEL_W"].split(",")] if os.environ.get("LEVEL_W") else [.25, .35, .40])[0]
        img, w, P = D2.damage2(r, flat, p.W, p.H, lh, level, getattr(p, 'small', 0))
        Ho0, Wo0 = img.shape[:2]
        k = 0
        if os.environ.get('HELD_ROT_FROM'): k = (1 if seed % 2 else 2) if seed >= int(os.environ['HELD_ROT_FROM']) else 0
        elif level == "strong" and r.random() < float(os.environ.get('ROT_STRONG', .30)): k = r.choice([1, 2, 3])
        elif level == "mild" and r.random() < float(os.environ.get('ROT_MILD', .06)): k = r.choice([1, 3])
        if os.environ.get("SHARP") and k == 2: k = 0
        if k: img = D.rotate_cw(img, k)
        Ho, Wo = img.shape[:2]
        tag = {0: None, 1: 8, 2: 3, 3: 6}[k] if (k and r.random() < .6) else None
        if r.random() < .2 and level != "none" and not os.environ.get("SHARP"): img = cv2.bilateralFilter(img, 5, 25, 3); P["heic_like"] = True
        q = r.choice([r.randint(35, 70), r.randint(60, 92), r.randint(75, 95)]); dpi = r.choice([72, 72, 72, None, None, 300, 96])
        if os.environ.get("SHARP"): q = r.randint(80, 95)
        P["jpeg_q"] = q
        jb = D.encode_jpeg(img, q, dpi, tag)
        if os.environ.get("CHAT_P") and r.random() < float(os.environ["CHAT_P"]):      # chat-app recompression: decode, encode again at a lower quality (4:2:0)
            q2 = r.randint(25, 50); jb = D.encode_jpeg(cv2.imdecode(np.frombuffer(jb, np.uint8), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION), q2, dpi, tag); P["chat_recompress_q"] = q2
        dec = cv2.imdecode(np.frombuffer(jb, np.uint8), cv2.IMREAD_GRAYSCALE | cv2.IMREAD_IGNORE_ORIENTATION)        # stored pixels: the outlines are in stored pixels (an EXIF tag must not turn the image first)
        (out / "images").mkdir(parents=True, exist_ok=True); (out / "flat").mkdir(exist_ok=True); (out / "labels").mkdir(exist_ok=True); (out / "warp").mkdir(exist_ok=True); (out / "crops" / pid).mkdir(parents=True, exist_ok=True)
        (out / "images" / f"{pid}.jpg").write_bytes(jb); Image.fromarray(flat).save(out / "flat" / f"{pid}.png", optimize=True)
        sc = P["page_scale"]; lines = []; pins = {}
        for i, it in enumerate(p.items):
            box = it["box"]; hh = box[3] - box[1]; pad = 0.35 * hh
            quad = quad_of(w, k, Wo0, Ho0, box); qe = quad_of(w, k, Wo0, Ho0, box, pad)
            vis = any(-2 <= x <= Wo + 2 and -2 <= y <= Ho + 2 for x, y in quad); full = all(-2 <= x <= Wo + 2 and -2 <= y <= Ho + 2 for x, y in qe)
            lid = f"{pid}-L{i:03d}"; crop = None
            if os.environ.get("SHARP"):          # a line drawn partly off the paper is clipped in the picture: no crop, and not visible
                inpage = box[0] >= -1 and box[1] >= -1 and box[2] <= p.W + 1 and box[3] <= p.H + 1; full = full and inpage; vis = vis and inpage
            if full:
                cw = max(int((box[2] - box[0] + 2 * pad) * sc), 8); ch = max(int((hh + 2 * pad) * sc), 8)
                pl = poly_of(w, k, Wo0, Ho0, (box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad), 17)     # dense outline of the padded box: top edge left to right, then bottom edge right to left
                c = cutter.strip(dec, pl[:17], pl[17:][::-1], (cw, ch), pad_v=0.0, pad_u=0.0)
                ok, png = cv2.imencode(".png", c); b = png.tobytes(); sh = hashlib.sha256(b).hexdigest()
                (out / "crops" / pid / f"{lid}.png").write_bytes(b); crop = {"path": f"crops/{pid}/{lid}.png", "sha256": sh, "size": [cw, ch]}; pins[lid] = sh
            words = [{"text": wd["text"], "polygon": poly_of(w, k, Wo0, Ho0, wd["box"], 3)} for wd in it["words"]]
            lines.append({"id": lid, "text": it["text"], "reading_order": i, "column": it["column"], "cell": it["cell"], "font": it["font"], "size_flat_px": it["size"], "visible": vis,
                          "quad_page_frame": rnd(quad), "polygon": poly_of(w, k, Wo0, Ho0, box), "words": words, "crop": crop, "direction": "ltr" if it["ltr"] else "rtl"})
        tables = []
        for t in p.tables:
            tables.append({"id": t["id"], "style": t["style"], "n_rows": t["n_rows"], "n_cols": t["n_cols"], "polygon": poly_of(w, k, Wo0, Ho0, t["box"], 2),
                           "cells": [{"row": c["row"], "col": c["col"], "rowspan": c["rowspan"], "colspan": c["colspan"], "quad": rnd(quad_of(w, k, Wo0, Ho0, c["box"]))} for c in t["cells"]]})
        marks = [{"kind": m_["kind"], "state": m_["state"], "polygon": poly_of(w, k, Wo0, Ho0, m_["box"], 2), "text": None, "line_id": (f"{pid}-L{m_['item']:03d}" if "item" in m_ else None), "char_pos_in_line_text": m_.get("char_pos")} for m_ in getattr(p, "marks", [])]
        rules = []
        for ru in p.rules:
            a = D.rot_point(*[float(v) for v in w.fwd(np.array(ru["p1"][0]), np.array(ru["p1"][1]))], Wo0, Ho0, k); b = D.rot_point(*[float(v) for v in w.fwd(np.array(ru["p2"][0]), np.array(ru["p2"][1]))], Wo0, Ho0, k)
            rules.append({"kind": ru["kind"], "p1": [round(a[0], 1), round(a[1], 1)], "p2": [round(b[0], 1), round(b[1], 1)], "thickness_flat": ru["thickness"]})
        gx = np.arange(0, p.W + 1, 32, dtype=np.float32); gy = np.arange(0, p.H + 1, 32, dtype=np.float32); GX, GY = np.meshgrid(gx, gy)
        fx, fy = w.fwd(GX, GY); fwd_xy = np.stack([fx, fy], -1).astype(np.float32)
        fr = np.zeros(fwd_xy.shape, np.float32)
        for a_ in range(fwd_xy.shape[0]):
            for b_ in range(fwd_xy.shape[1]): fr[a_, b_] = D.rot_point(fwd_xy[a_, b_, 0], fwd_xy[a_, b_, 1], Wo0, Ho0, k)
        us = np.arange(0, Wo + 1, 16, dtype=np.float32); vs = np.arange(0, Ho + 1, 16, dtype=np.float32); U, V = np.meshgrid(us, vs)
        # inverse of the stored-pixel rotation: stored (u,v) -> pre-rotation (u0,v0)
        pu, pv = U.copy(), V.copy(); Wc, Hc = Wo, Ho
        for _ in range(k % 4): pu, pv, Wc, Hc = pv, (Wc - 1) - pu, Hc, Wc            # rotate 90 CCW (undo one CW turn)
        ix, iy = w.inv(pu.astype(np.float32), pv.astype(np.float32)); inv_xy = np.stack([ix, iy], -1).astype(np.float32)
        np.savez_compressed(out / "warp" / f"{pid}.npz", fwd_xy=fr, fwd_grid_step=32, inv_xy=inv_xy, inv_grid_step=16)
        lab = {"schema": SCHEMA, "page_id": pid, "source_page_id": pid, "layout": p.layout, "small_print_factor": getattr(p, "small", 0), "page_size_name": p.size_name, "flat_size": [p.W, p.H], "image_size": [Wo, Ho], "has_table": bool(p.tables),
               "orientation": {"cw_degrees_in_stored_pixels": 90 * k, "exif_orientation_tag": tag, "rotated_save_without_tag": bool(k and tag is None)}, "declared_dpi": dpi, "jpeg_quality": q,
               "flat_scale_in_label_units": 1, "group": P.get("group", "main"), "fonts": sorted({l["font"] for l in lines}), "overlap_checked": True, "damage": {kk: (v if not isinstance(v, tuple) else list(v)) for kk, v in P.items()}, "image": f"images/{pid}.jpg", "flat": f"flat/{pid}.png", "warp": f"warp/{pid}.npz", "lines": lines, "marks": marks, "tables": tables, "rules": rules}
        (out / "labels" / f"{pid}.json").write_text(json.dumps(lab, ensure_ascii=False))
        if os.environ.get("GOLD_BY_CAPTURE"):
            (out / "gold-by-capture").mkdir(exist_ok=True)
            (out / "gold-by-capture" / f"{pid}.json").write_text(json.dumps({"capture_id": pid, "page": pid, "turn_cw_degrees": 90 * k, "lines": [{"id": l["id"], "text": l["text"], "reading_order": l["reading_order"], "column": l["column"], "cell": l["cell"], "polygon": l["polygon"], "quad_page_frame": l["quad_page_frame"], "visible": l["visible"]} for l in lines]}, ensure_ascii=False))
        unit = {"id": pid, "lines": [{"id": l["id"], "text": l["text"]} for l in lines if l["crop"]], "source": "synth-phone-v1 (invented text; open fonts)", "pins": {"crop_sha256": pins}}
        return {"id": pid, "unit": unit, "layout": p.layout, "level": level, "k": k, "nlines": len(lines), "ncrops": len(pins), "has_table": bool(p.tables)}
    except Exception as e:
        import traceback; return {"id": pid, "error": traceback.format_exc()[-600:]}
if __name__ == "__main__":
    out, s0, n = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]); wk = int(sys.argv[4]) if len(sys.argv) > 4 else 12
    Path(out).mkdir(parents=True, exist_ok=True); t0 = time.time(); ok = err = 0
    with Pool(wk) as pool, open(Path(out) / "units.jsonl", "a") as uf, open(Path(out) / "run-log.jsonl", "a") as lf:
        for res in pool.imap_unordered(make, [(out, s) for s in (json.load(open(sys.argv[5])) if len(sys.argv) > 5 else range(s0, s0 + n))], chunksize=2):
            u = res.pop("unit", None)
            if u: uf.write(json.dumps(u, ensure_ascii=False) + "\n"); uf.flush(); ok += 1
            else: err += 1
            lf.write(json.dumps(res, ensure_ascii=False) + "\n"); lf.flush()
            if (ok + err) % 50 == 0: print(ok, err, round(time.time() - t0), flush=True)
    print("done", ok, err, round(time.time() - t0))
