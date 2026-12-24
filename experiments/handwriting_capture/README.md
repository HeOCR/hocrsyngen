# Handwriting capture prototype

This experiment assembles handwritten pages from external fonts and exact Hebrew line labels. Pillow with libraqm shapes the full logical line before the renderer varies the raster. A writer ID assigns a font and pen style. Writing can drift in size, slant, spacing and position down a page. On ruled and squared paper, the handwritten baseline follows the stationery, with small departures above or below it.

The renderer reuses office-page scanning for colour, low-resolution and fax-like scans. Phone captures use the existing `phone_pages_v1` v2 perspective, bends, lighting, blur and noise, with procedural backgrounds and optional page or finger props. The receiver samples each line crop through the same map that made the captured page. A crossed-out word stays visible on the page outside its rectified target crop. An interlinear addition gets its own crop and exact label.

The code lives outside the package. The caller supplies the font root and text plan and is responsible for rights, content review and decontamination. Use Pillow with libraqm and the package's existing dependencies, plus `fonttools`, `numpy`, and `opencv-python`. Keep dependency versions and the code SHA with reproducible runs.

```sh
PYTHONPATH=src:. python -m experiments.handwriting_capture.render \
  --writers /private/writers.jsonl --plan /private/pages.jsonl \
  --font-root /private/fonts --output /private/run --seed 17
```

The writer inventory has one object per line. `id` is an opaque synthetic writer ID, `file` is a path under the font root, and `sha256` pins the input font bytes. The renderer checks the digest and character map and opens the font read-only.

The page plan has one object per page, with `id`, `writer`, `paper` (`plain`, `ruled` or `squared`), `capture` (`office_scan` or `phone_photo`), and `lines`. Each line has `text` in logical, NFC unpointed Hebrew and caller-supplied `source` provenance. Optional `indent`, `crossed_out` and `insert` controls specify an indent, a separate struck word and a short interlinear addition. An insertion must be between two ordinary lines with room for its complete ink box.

Optional page controls include `fill` from 0.45 to 1.0 as a share of the writing area, `pen` (`blue`, `black` or `pencil`), and Boolean `holes` and `margin`. For scans, `scan_profile` selects `standard`, `low_dpi` or `fax`. For phone images, `surface` chooses procedural wood, cloth or a plain tone. `prop` selects `none`, `second_page` or `finger`. `shadow` can be `hand` or `phone`. `strength` chooses `mild` or `strong`. A shared `ink_id` makes paired captures reuse the ink and paper draws when their layout settings and labels match.

The output must be a new directory. It contains scan PNGs, phone JPEGs, crop PNGs and matching `.gt.txt` labels. `manifest.jsonl` records the crops and their source and capture metadata. `pages.jsonl` records stationery, writing fill and line, baseline, guide and correction geometry in the flat page coordinates. A completed run has one crop record per planned line. A failure can leave partial output to inspect separately.
