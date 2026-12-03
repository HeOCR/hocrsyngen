"""Open Hebrew fonts from FONT_DIR (default ~/Library/Fonts) only (OFL / GPL+exception / Apache); excluded: held-out/test fonts (FONT_BAN_REGEX), proprietary fonts. A char is usable in a font only if it is in the cmap AND draws ink."""
import json, re
from pathlib import Path
from PIL import ImageFont
import os
DIR = Path(os.environ.get("FONT_DIR", str(Path.home() / "Library/Fonts")))
BAN = re.compile(os.environ.get("FONT_BAN_REGEX") or r"Arial|Times|Tahoma|SF[A-Z\-]|Microsoft|Lucida|Courier|LastResort")  # the private exclusion list (held-out and test fonts) comes from FONT_BAN_REGEX and is not committed
NEED = "אבגדהוזחטיכלמנסעפצקרשתךםןףץ" + "0123456789" + "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz" + "()[]{}.,:;-/%\"'*+="
EXTRA = "₪״׳‘’–"
CACHE = Path(__file__).parent / "fonts-cache.json"
def scan():
    out = []
    for p in sorted(DIR.glob("*")):
        if p.suffix.lower() not in (".ttf", ".otf") or BAN.search(p.name): continue
        if re.search(r"Italic|Oblique|Thin|Hairline|Black|ExtraLight|Fade|Variable|\[", p.name) and not re.search(r"Heebo\[|Assistant\[|Rubik\[|MiriamLibre\[|FrankRuhl|NotoSansHebrew\[|NotoSerif", p.name): pass
        try: f = ImageFont.truetype(str(p), 48)
        except Exception: continue
        try:
            from fontTools.ttLib import TTFont
            cm = TTFont(str(p), lazy=True, fontNumber=0).getBestCmap()
        except Exception: continue
        ink = set()
        for ch in NEED + EXTRA:
            if ord(ch) not in cm: continue
            try:
                if f.getmask(ch).getbbox(): ink.add(ch)
            except Exception: pass
        if all(c in ink for c in "אבגדהוזחטיכלמנסעפצקרשת0123456789AaBb()") and len(ink & set(NEED)) >= len(NEED) - 6:
            out.append({"file": str(p), "ink": "".join(sorted(ink)), "name": p.stem})
    return out
def load_only(names):
    """held-out font set: exactly these files, no coverage requirement (a font without Latin letters simply cannot draw Latin: those lines are not generated)"""
    from fontTools.ttLib import TTFont
    out = []
    for n in names:
        p = DIR / n; f = ImageFont.truetype(str(p), 48); cm = TTFont(str(p), lazy=True, fontNumber=0).getBestCmap(); ink = set()
        for ch in NEED + EXTRA:
            if ord(ch) in cm and f.getmask(ch).getbbox(): ink.add(ch)
        out.append({"file": str(p), "ink": "".join(sorted(ink)), "name": p.stem})
    return out
def load_paths(paths):
    """extra open fonts outside FONT_DIR (FONT_EXTRA, comma-separated paths): coverage by cmap and drawn ink"""
    from fontTools.ttLib import TTFont
    out = []
    for p in map(Path, paths):
        f = ImageFont.truetype(str(p), 48); cm = TTFont(str(p), lazy=True, fontNumber=0).getBestCmap()
        out.append({"file": str(p), "ink": "".join(sorted(ch for ch in NEED + EXTRA if ord(ch) in cm and f.getmask(ch).getbbox())), "name": p.stem})
    return out
def load():
    import os
    if os.environ.get("FONT_ONLY"): return load_only(os.environ["FONT_ONLY"].split(","))
    if CACHE.exists(): return json.loads(CACHE.read_text())
    fs = scan(); CACHE.write_text(json.dumps(fs, ensure_ascii=False)); return fs
if __name__ == "__main__":
    fs = load(); print(len(fs)); print([f["name"] for f in fs])
