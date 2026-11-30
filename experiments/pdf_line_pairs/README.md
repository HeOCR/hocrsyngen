# Line pairs from born-digital PDFs

Cuts line images paired with their exact text from born-digital Hebrew PDFs, in the row layout of htext's line pairs,
so that training can mix them. Two paths share the same truth and the same checks:

- `build.py`: renders each page and applies capture models (`flatbed`, `office_mfp`, `phone_flat`, `phone_oblique`,
  `whatsapp`);
- `real.py`: takes real scans and phone photos of printed pages.

```sh
pip install -r experiments/pdf_line_pairs/requirements.txt
python -m experiments.pdf_line_pairs.build --clearance clearance.json --pdf-dir pdfs --out out \
    --reference-fonts src/hocrsyngen/data/synthetic/fonts --calibration phone.json
python -m experiments.pdf_line_pairs.real --clearance clearance.json --pdf-dir pdfs --pages pages.json \
    --captures captures.json --capture-dir captures --reference-fonts src/hocrsyngen/data/synthetic/fonts --out out
```

## What is opened

Only the files listed in the clearance file (`pdf_line_pairs.clearance.v1`: `receipt`, and per file `file`, `sha256`,
`source_id`, `url`, `image_licence_basis`, `text_licence`, optional `pages_excluded` and `privacy_gate`). Every digest
is checked before a page is read. NC, ND and unknown licences are refused. Rows of an `internal` licence basis go to a
separate shard. Every row carries `source_pdf_sha256` and `source_url`. Screening the sources (rights, privacy,
contamination) is the caller's job; this tool records the receipt it was given and judges none of it.

## Truth: the text layer, after a render check

No recognizer reads a line, so nothing is kept or dropped because a model can or can't read it. `ocr_text` and
`cer_nomarks` are empty.

- **Page:** refused if rotated, if it has no text objects, or if one image covers 80% of it.
- **Visible:** the page is rendered with and without its text. A glyph that changes nothing (invisible, transparent,
  background-coloured, covered) drops its line; so does a glyph off the page.
- **Nothing else:** the line's crop must be bare without the text (no rule, picture or outlined letter), with no other
  line's glyph in it or right beside it.
- **Glyph map:** for each (font, letter or digit) pair, the drawn shape and its place against the baseline are compared
  with that character and all others in open reference faces. A failing pair used three or more times rejects the
  document; a rarer one drops its lines. Punctuation isn't compared.
- **Order:** the logical order is rebuilt from where the glyphs are, and must reproduce the drawn order under the
  Unicode bidi algorithm. Lines with more than one possible reading are dropped; number joins and Latin with digits
  also need the PDF reader's own order to agree. Misplaced Hebrew final letters reject a document.
- **Dropped in this version:** pointed text, dot leaders, letter-spaced words, lines that may join two columns.

## Real captures (`real.py`)

Before printing, `screen.py` runs the same whole-document check over the cleared sources and lists each page's accepted
line count, so that pages that would yield nothing aren't printed.

Inputs: `pages.json` (from the print kit: `page_id`, `source_id`, `page`) and `captures.json` (`file`, `sha256`,
`kind` = `scan` or `phone`, `consent_ref`, and for phone photos intake's `people_check`: `result` = `pass`,
`detector`). The printed sheet carries a QR code `PCT1-<page id>`, which may be printed twice, outside the source
page's crop box. Output is cut to that box.

1. A phone photo without a consent reference and intake's passed people check isn't read. Intake's check is the gate.
2. A second local face and person check runs before anything else and can only add drops. The built-in detectors (OpenCV Haar faces and
   HOG pedestrians) are weak, and their recall has not been measured. Pass a stronger local one to `build_real`.
3. The capture is tied to a page by its code (read from the whole picture and from each side's strip). Two different
   page ids, or only a foreign code, drop it. With no readable code, image matching must clearly prefer one page. That
   fallback has been tried only on simple made-up pages.
4. It is registered to the source render (one homography, then a small shift per line) and cut to the page, so no
   output pixel comes from outside the source page, the code band included.
5. A line is kept only if the pictures agree along its whole length and it is sharp enough
   (`register.THRESHOLDS`).
6. Planted wrong alignments (one line down, half turn, mirrored) must keep nothing, or the capture is dropped.

Rows have `capture` = `real_scan` or `real_phone`. No raw capture is written.

**Limits:** agreement of pictures can't tell two printings that differ by one character, so the page code is what
identifies a page. One homography with per-line shifts takes mild curl; strongly curled lines are dropped. The
thresholds come from made-up pages with simulated capture only. Audit a random sample of crops before training.

## Capture models (`build.py`)

See `capture.py` for each model and its calibration. Phone variants need a TRAIN phone fit supplied with its pinned
digests (`--calibration`). No show-through is added. The office variant uses the photocopy and old-colour models; the
registered office-scanner profile needs a private profile and isn't used.

Two weaknesses seen on a made-up page:
- `flatbed` is strongly blurred at 300 dpi page scale.
- `whatsapp` shrinks small print under the crop's minimum height: most lines of that page were dropped, and the rest
  are barely legible. Its resize and JPEG settings are choices, not measurements.

Private tags for rows (`--tags`) go only to `private-tags.jsonl.gz`.

## Tests

`tests/test_pdf_line_pairs.py` and `tests/test_pdf_line_pairs_real.py` use made-up pages and need the packages in
`requirements.txt` plus `reportlab`, `fonttools` and `pytest`; without them they are skipped.
