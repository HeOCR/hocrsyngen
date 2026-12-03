"""Invented CC0 Hebrew/Latin/number text for synthetic phone pages (synth-gen, 2026-12-02). Everything here is written for this generator; no source text. Latin words whose sha1(lowercase) hex starts 0-3 are never produced."""
import hashlib, random, re
_LAT = re.compile(r"[A-Za-z]+")
def latin_ok(s): return all(hashlib.sha1(w.lower().encode()).hexdigest()[0] not in "0123" for w in _LAT.findall(s))

NOUN = "הצעה חוזה הסכם מכרז דוח חשבון חשבונית תשלום ספק לקוח שירות מוצר תעודה אישור בקשה טופס מסמך פרויקט תקציב הזמנה משלוח מחסן עובד מנהל ועדה עירייה משרד חברה עמותה בית־ספר מרפאה תחנה מבנה דירה חנות קופה מכונה מערכת תוכנה רשת כתובת טלפון מספר תאריך סכום יתרה הנחה מס אגרה קנס היתר רישיון ביטוח פוליסה תביעה החלטה פרוטוקול נספח סעיף תנאי מועד מסירה אחריות תחזוקה ביקורת דיווח סקר מדד נתון טבלה גרף שיעור ממוצע חציון סטיית־תקן".split()
VERB = "מגיש מאשר מעביר מקבל שולח בודק מעדכן מפרסם חותם מצרף מבטל מחדש מסכם מדווח מפקח משלם גובה מנפיק מתקין מספק מזמין מאחסן".split()
ADJ = "חדש ישן מלא חלקי שנתי חודשי יומי כללי מיוחד זמני קבוע דחוף רגיל מעודכן סופי ראשוני נוסף עיקרי משני".split()
NAME1 = "דוד שרה יעקב רחל משה מיכל יוסי נועה אבי תמר רון דנה אורי יעל עמית ליאור גיל שלומי רותם מאיה אילן הדס".split()
NAME2 = "כהן לוי מזרחי פרידמן אברהם דהן בן־דוד שפירא גולן אזולאי חדד ביטון קפלן רוזן אשכנזי פרץ סער".split()
CITY = "תל־אביב ירושלים חיפה באר־שבע אשדוד נתניה פתח־תקווה רחובות הרצליה כפר־סבא טבריה אילת עפולה חולון בת־ים".split()
STREET = "הרצל ויצמן ז'בוטינסקי בן־גוריון רוטשילד הנביאים העצמאות הגפן הזית האלון הרימון".split()
LATW = "Excel Word PDF API Google Wi-Fi USB Office Windows Android iPhone Dell Intel Gmail Zoom Cloud Server Admin Online Premium Standard Basic Pro Plus Mini Max Smart Digital Total Net Group Tech Data Link Soft Lab Bank Card Visa Mobile Email Web Pass Login Support Service System Report Invoice Order Item Code Ref Type Unit Qty Price Date Tax VAT".split()
LATW = [w for w in LATW if latin_ok(w)]
def pick(r, xs): return xs[r.randrange(len(xs))]
def name(r): return f"{pick(r, NAME1)} {pick(r, NAME2)}"
def num(r, lo=0, hi=99999, dec=None):
    v = r.uniform(lo, hi); dec = r.choice([0, 0, 1, 2]) if dec is None else dec
    s = f"{v:,.{dec}f}"; return s
def date(r):
    d, m, y = r.randint(1, 28), r.randint(1, 12), r.randint(2019, 2026)
    return r.choice([f"{d:02d}/{m:02d}/{y}", f"{d}.{m}.{y}", f"{d:02d}.{m:02d}.{y % 100:02d}", f"{y}-{m:02d}-{d:02d}"])
def code(r):
    w = pick(r, LATW)
    return r.choice([f"{w[:3].upper()}-{r.randint(100, 99999)}", f"{w.upper()[:2]}{r.randint(10, 9999)}", f"{w}_{r.randint(1, 99)}", f"{r.randint(100, 999)}-{r.randint(1000, 9999)}-{w[:2].upper()}", f"{w}-{r.randint(1, 9)}.{r.randint(0, 9)}"])
def phone(r): return r.choice([f"0{r.randint(2, 9)}-{r.randint(1000000, 9999999)}", f"05{r.randint(0, 8)}-{r.randint(1000000, 9999999)}", f"*{r.randint(1000, 9999)}"])
def idnum(r): return str(r.randint(10000000, 999999999))
def money(r, hi=50000):
    a = num(r, 1, hi, r.choice([0, 2]))
    return r.choice([f"₪ {a}", f"{a} ₪", f"{a} ש\"ח", f"₪{a}"])
def pct(r): return r.choice([f"{r.uniform(0, 100):.1f}%", f"{r.randint(0, 100)}%", f"%{r.uniform(0, 30):.1f}"])
def wrap_tok(r, t):
    p = r.random()
    if p < .08: return f"({t})"
    if p < .12: return f"[{t}]"
    if p < .15: return f"\"{t}\""
    if p < .17: return f"״{t}״"
    if p < .19: return f"'{t}'"
    return t
def phrase(r):
    n = pick(r, NOUN); a = pick(r, ADJ)
    return r.choice([f"{n} {a}", f"{n} {pick(r, NOUN)}", f"{n}", f"{n} {a} {pick(r, NOUN)}"])
def mixed_token(r):
    k = r.random()
    if k < .22: return code(r)
    if k < .32: return pick(r, LATW)
    if k < .45: return num(r)
    if k < .55: return date(r)
    if k < .65: return money(r)
    if k < .72: return pct(r)
    if k < .78: return phone(r)
    return None
def sentence(r, mix=.25):
    t = r.choice([
        lambda: f"{pick(r, NOUN)} {pick(r, ADJ)} {pick(r, VERB)} את ה{pick(r, NOUN)} {pick(r, ADJ)} עד {date(r)}",
        lambda: f"על ה{pick(r, NOUN)} להגיש {phrase(r)} בתוך {r.randint(2, 90)} ימים מיום {date(r)}",
        lambda: f"{name(r)} מ{pick(r, CITY)} {pick(r, VERB)} {phrase(r)} ({code(r)})",
        lambda: f"בהתאם לסעיף {r.randint(1, 40)}.{r.randint(1, 12)} ל{pick(r, NOUN)}, {phrase(r)} יהיה {pick(r, ADJ)}",
        lambda: f"ה{pick(r, NOUN)} כולל {phrase(r)} בסך {money(r)} לפני מע\"מ",
        lambda: f"לפרטים נוספים ניתן לפנות אל {name(r)}, טלפון {phone(r)}",
        lambda: f"{phrase(r)} {pick(r, VERB)} {r.randint(1, 500)} {pick(r, NOUN)} במהלך שנת {r.randint(2019, 2026)}",
        lambda: f"שיעור ה{pick(r, NOUN)} עמד על {pct(r)} לעומת {pct(r)} בשנה הקודמת",
        lambda: f"ה{pick(r, NOUN)} נשלח לכתובת {pick(r, STREET)} {r.randint(1, 120)}, {pick(r, CITY)}",
        lambda: f"{pick(r, NOUN)} ה{pick(r, ADJ)} מופיע ב{pick(r, LATW)} תחת הכותרת \"{phrase(r)}\"",
    ])()
    if r.random() < mix:
        w = t.split(); w.insert(r.randrange(len(w) + 1), wrap_tok(r, mixed_token(r) or pick(r, LATW))); t = " ".join(w)
    return t
def paragraph(r, n=None, mix=.25): return " ".join(sentence(r, mix) + "." for _ in range(n or r.randint(2, 5)))
def heading(r): return r.choice([phrase(r), f"{phrase(r)} - {phrase(r)}", f"{r.randint(1, 9)}. {phrase(r)}", f"{phrase(r)} {r.randint(2019, 2026)}"])
def clean(t):
    return t if latin_ok(t) else None

# ---- real TRAIN text (a pool of cleared TRAIN lines, one per line, path in HEOCR_REAL_POOL; not committed) ----
import os
REAL = None; P_REAL = 0.85
def load_real(path=None):
    global REAL
    path = path or os.environ["HEOCR_REAL_POOL"]
    REAL = [l.strip() for l in open(path, encoding="utf-8") if 12 <= len(l.strip()) <= 120 and sum("\u05d0" <= c <= "\u05ea" for c in l) >= 0.6 * len(l.replace(" ", ""))]
    return len(REAL)
def real_chunk(r, n):
    i = r.randrange(len(REAL) - n); return " ".join(REAL[i:i + n])
import os
_paragraph_gen, _heading_gen, _sentence_gen = paragraph, heading, sentence
def paragraph(r, n=None, mix=.25):
    if REAL and r.random() < P_REAL:
        t = real_chunk(r, (n or r.randint(2, 5)) * 2)
        if r.random() < mix:
            w = t.split(); w.insert(r.randrange(len(w) + 1), wrap_tok(r, mixed_token(r) or pick(r, LATW))); t = " ".join(w)
        if os.environ.get("SHARP") and r.random() < .75:          # many more figures and Latin words inside running text
            w = t.split()
            for _ in range(r.randint(2, max(3, len(w) // 7))): w.insert(r.randrange(len(w) + 1), wrap_tok(r, mixed_token(r) or pick(r, LATW)))
            t = " ".join(w)
        return t
    return _paragraph_gen(r, n, mix)
def heading(r):
    if REAL and r.random() < P_REAL:
        w = real_chunk(r, 1).split()[:r.randint(2, 5)]; return " ".join(w).rstrip(",.;:") 
    return _heading_gen(r)
def sentence(r, mix=.25):
    if REAL and r.random() < P_REAL:
        t = real_chunk(r, r.randint(1, 2)).rstrip(".")
        if r.random() < mix:
            w = t.split(); w.insert(r.randrange(len(w) + 1), wrap_tok(r, mixed_token(r) or pick(r, LATW))); t = " ".join(w)
        return t
    return _sentence_gen(r, mix)

import os as _os
if _os.environ.get("NO_LATIN"):            # a held-out font without Latin letters: no Latin words or codes at all
    LATW = [w for w in NOUN]
    def code(r): return r.choice([f"{r.randint(100, 99999)}", f"{r.randint(100, 999)}-{r.randint(1000, 9999)}", f"{r.randint(1, 9)}.{r.randint(0, 9)}.{r.randint(1, 99)}"])

# ---- batch 3c: lone figures and the letters ס / ם next to 0 / empty boxes ----
def shortfig(r):
    """1-3 digits, every digit equally likely (no leading zero on longer figures)"""
    n = r.choice([1, 1, 2, 2, 3]); s = "".join(str(r.randrange(10)) for _ in range(n))
    return s if n == 1 or s[0] != "0" else str(r.randint(1, 9)) + s[1:]
SAMECH_MEM = ["סעיף", "סכום", "סטטוס", "סיכום", "שירותים", "מסמכים", "קצבאות", "עסקים", "אחריות", "תושבים", "ראשונים", "סוג", "תקנות", "מסלולים", "דמי", "ניסיון", "אישורים", "סדר", "מספר", "ימים", "חודשים", "שנים", "אנשים", "סיום", "סמל", "סכומים"]
CHECK_LABELS = ["כן", "לא", "אישור קבלת מסמכים", "מקבל שירותים", "בעל עסק", "סטודנט", "שכיר", "עצמאי", "אין לי", "יש לי ילדים", "מסלול ראשון", "מסלול שני", "הסכמה לקבלת הודעות", "אישור סופי", "סיום הליך"]
def lone_sentence(r):
    """a sentence with a lone short figure between two words, a clause number or an amount of items"""
    a, b = T_pick(r)
    return r.choice([f"{a} {shortfig(r)} {b}", f"לפי סעיף {shortfig(r)} {b}", f"{a} ({shortfig(r)}) {b}", f"{shortfig(r)}. {a} {b}"])
def T_pick(r): return r.choice(SAMECH_MEM), r.choice(SAMECH_MEM)
