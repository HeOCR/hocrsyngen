# Handwriting capture prototype

This experiment assembles handwritten pages from external fonts and exact Hebrew line labels. It uses Pillow with libraqm to shape each full line before applying baseline, size, slant and spacing variation to the pixels. A writer ID assigns one font and a stable pen style. The office-page scan and phone-photo pipeline supplies the capture geometry and degradation. The corresponding line crops are rectified from the captured page.

The code lives outside the package. The input font root and text plan are provided by the caller, who is responsible for rights, content review and decontamination. Use Pillow with libraqm and the package's existing dependencies, plus `fonttools` from the `niqqud-probe` extra.

```sh
PYTHONPATH=src python experiments/handwriting_capture/render.py \
  --writers /private/writers.jsonl --plan /private/pages.jsonl \
  --font-root /private/fonts --output /private/run --seed 17
```

The writer inventory has one object per line. `id` is an opaque synthetic writer ID, `file` is a path under the font root, and `sha256` pins the input font bytes. The renderer checks the digest and character map and opens the font read-only.

The page plan has one object per page, with `id`, `writer`, `paper` (`plain` or `ruled`), `capture` (`office_scan` or `phone_photo`), and `lines`. Each line has `text` in logical, NFC unpointed Hebrew and caller-supplied `source` provenance. A shared optional `ink_id` lets two captures of the same layout reuse the ink and paper draws. Baseline, pen and capture seeds derive from the top-level seed and the corresponding IDs, so reordering pages does not change page content.

The output must be a new directory. It contains page PNGs, crop PNGs and matching `.gt.txt` labels, with a separate `manifest.jsonl` documenting each crop's text, source, font digest, geometry, and capture parameters. This prototype uses its own line manifest. A completed run has one manifest row per planned line. A failed run can leave partial output and should be inspected separately. Keep the software and input pins with any private run that needs to be reproduced.
