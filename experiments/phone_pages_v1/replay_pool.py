"""Which real pool lines did each batch-2 page use?  Replays build_clean(seed) with the page's own P_SMALL and records textgen.real_chunk calls (no images written).
python3 replay_pool.py OUTDIR -> OUTDIR/pool_use_by_page.json {page: [pool line numbers, 1-based in pool.txt]}"""
import os, sys, json, glob, random
from pathlib import Path
from multiprocessing import Pool
sys.path.insert(0, str(Path(__file__).parent))
import layouts, textgen as T
POOL = None; LOG = []
def init():
    global POOL
    T.load_real(); POOL = {}
    for i, l in enumerate(open(os.environ["HEOCR_REAL_POOL"], encoding="utf-8"), 1): POOL.setdefault(l.strip(), i)
    orig = T.real_chunk
    def rc(r, n):
        i = r.randrange(len(T.REAL) - n); LOG.extend(T.REAL[i:i + n]); return " ".join(T.REAL[i:i + n])
    T.real_chunk = rc
def one(a):
    out, pid = a; lab = json.load(open(f"{out}/labels/{pid}.json")); layouts.P_SMALL = 0.5 if (lab.get("small_print_factor", 0) or 0) > 0 else 0.0
    del LOG[:]
    try: layouts.build_clean(int(pid.split("-")[1]))
    except Exception as e: return pid, "ERR " + repr(e)[:60]
    return pid, sorted({POOL[t] for t in LOG if t in POOL})
if __name__ == "__main__":
    out = sys.argv[1]; pids = [Path(f).stem for f in sorted(glob.glob(f"{out}/labels/*.json"))]
    with Pool(2, initializer=init) as P: res = P.map(one, [(out, p) for p in pids], chunksize=16)
    json.dump(dict(res), open(f"{out}/pool_use_by_page.json", "w")); print(len(res), sum(isinstance(v, str) for _, v in res))
