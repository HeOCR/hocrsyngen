# phone_pages_v1: synthetic phone-photographed Hebrew pages with line crops

Code that made the synthetic phone pages of 2026-12-02 (batches 1 and 2 and a font-held-out set). Everything here is **candidate/internal training data code**; the pages are marked synthetic
and labelled `heocr.synth_phone_page.v2` (batch 2) / the batch-1 variant of it. No image, patch, text pool, capture id or local path is committed: those stay in the private backup.

## What it does
`layouts.py` + `pages.py` compose a flat page (letters, notices, forms, full tables with thin grey rules, footnotes, small print) with Pillow (`ImageFont.Layout.BASIC`, bidi via python-bidi),
`damage.py` (v1, batch 1) / `damage2.py` (v2, batch 2: homography, bends, shading, exposure, blur, noise, JPEG, EXIF orientation, real-capture background patches) turn it into a phone photo, and
`gen*.py` writes the JPEG, the flat page, per-line crops cut from the *damaged* JPEG (upright, rectified; sha256 pinned per crop), labels and a `units.jsonl`. Quarter-turn rotations are
applied with the pre-rotation frame size (`quad_of/poly_of/rot_point(..., Wo0, Ho0, k)`); batch 1's 195 affected pages were regenerated after that fix.

## Inputs that are NOT in the repo (set by environment)
- `FONT_DIR` (default `~/Library/Fonts`): open fonts only (OFL / GPL+exception / Apache). `FONT_BAN_REGEX` = the private list of held-out/test fonts to exclude. `FONT_ONLY`: a held-out font set (files exactly).
- `HEOCR_REAL_POOL`: a text file of cleared TRAIN lines (batch 2 only; batch 1 and the public variant use invented text: set `NO_REAL=1`). `NO_LATIN=1` for fonts without Latin letters.
- `bg-bank/*.png`: 96x96 background patches from `harvest_bg.py` (needs `--exclude-ids`, the held-out capture list: the builder refuses any excluded capture). View the patches once before any release.

## Order the steps ran in
1. Fonts scan (`fonts.py`: cmap + ink check; look-alikes of held-out fonts excluded).
2. Batch 1 (`v1/`): `python3 v1/gen.py OUT 1000 2000 WORKERS` (seeds 1000-2999), then `drop_overlaps_b1.py OUT` (drops crops whose boxes overlap another line's ink). Invented text, procedural backgrounds only.
3. `harvest_bg.py CAPTURE_DIRS --exclude-ids HELDOUT_CAPTURES.jsonl` -> `bg-bank/`; screen (held-out ids, then view).
4. Batch 2 (`gen2.py`, seeds 10000-14999 with `P_SMALL=0`, seeds 20000-25227 with `P_SMALL=0.5` = half the pages small print 7-10 pt): `P_SMALL=... python3 gen2.py OUT FIRST_SEED COUNT WORKERS [SEEDLIST.json]`.
   Interrupted runs were finished with a seed list (`SEEDLIST.json`, same P_SMALL as the original page; the flat page is byte-identical per seed and P_SMALL).
5. Font-held-out set (300 pages, seeds 40000-40299): `FONT_ONLY=... NO_LATIN=1 HELD_ROT_FROM=... python3 gen2.py ...` (the HELD_ROT_FROM value used is not recorded here).
6. Audits: `replay_bank.py OUT` (which bank patch each page used, by replaying the page's rng; checked against each label's own background kind) and `replay_pool.py OUT` (which pool lines each page drew; conservative:
   a line is listed if it was drawn even if later cut). Since 2026-12-02 new labels carry `damage.bank_patch`.

## Known limits
- Bank patch contents are cut by an Otsu mask and some include printed page text; view and screen before release (`harvest_bg.py` docstring). The bank is a private artifact (not reproducible from the code alone).
- The per-line `source` field of units says "invented text"; real-pool use is in the audit output (`pool_use_by_page.json`), not in the unit.
- Licence status of the pool text is per source and not cleared as CC0 (Knesset and replayed lanes stay internal); the public phone set is the invented-text variant.

## Public (invented-text) variant, ids 50000+
`. run-public-env.sh`-style environment: `PUBLIC_MIX=1 NO_REAL=1 P_SMALL=0.4 ROT_STRONG=0.45 ROT_MILD=0.12 BG_BANK=<dir of viewed plain-surface patches>`, then
`python3 gen2.py OUT 50000 5000 2`. PUBLIC_MIX raises the share of 3-4 column pages, open spreads (`L_spread`: two pages side by side, right page first), ruled many-number tables and small print; ROT_* raise sideways/upside-down shares.
Text is invented only (NO_REAL), backgrounds only from patches viewed once and found to be plain surface (no text, people, screens). `harvest_bg.py` now also refuses patches with edge detail.
