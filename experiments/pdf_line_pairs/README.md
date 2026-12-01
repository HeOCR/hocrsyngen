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
python -m experiments.pdf_line_pairs.real --clearance clearance.json --pdf-dir pdfs --records print-record.json \
    --intake-dir intake-output --accepted-intake-sha256 H --accepted-people-sha256 H \
    --reference-fonts src/hocrsyngen/data/synthetic/fonts --out out
```

## Scope of the document verdicts

The glyph-map and final-letter verdicts rest on the pages that are checked: every page not named in the clearance's
`pages_excluded`. Each manifest and screen gives, per document, `verdict_scope`, `pages_in_file` and the pages examined.
When only listed pages are examined, every kept line is still checked on its own page, but the document verdicts are
weaker: a glyph pair rejects only if it fails with three or more uses **on those pages**, so a wrong map that shows
mostly elsewhere no longer rejects the document; and the final-letter share rests on far fewer words (up to two wrong
words always pass, more from 200 words). Such a run accepts those pages, not the document, and can differ from a
whole-document run either way. A screen and the run it screens for must use the same clearance bytes.

## Memory

A page render is held only while its page is checked, except the pages a caller asks to keep (`real.py` keeps the
printed pages; `screen.py` keeps none; `build.py` renders each page again when it captures it). At most 12 glyph shapes
are held per (font, character) at each of the glyph check's three levels, a page's own being dropped when it ends. The extracted lines of every checked page are still held until the document is done.

## What is opened

Only the files listed in the clearance file (`pdf_line_pairs.clearance.v1`: `receipt`, and per file `file`, `sha256`,
`source_id`, `url`, `image_licence_basis`, `text_licence`, optional `pages_excluded` and `privacy_gate`). Every digest
is checked before a page is read. NC, ND and unknown licences are refused. Rows of an `internal` licence basis go to a
separate shard. Every row carries `source_pdf_sha256` and `source_url`. Screening the sources (rights, privacy,
contamination) is the caller's job; this tool records the receipt it was given and judges none of it.

## Truth: the text layer, after a render check

No OCR model or learned recognizer reads any line; a glyph-shape template comparison checks the PDF's character map.
Nothing is kept or dropped because a model can or can't read it, and `ocr_text` and `cer_nomarks` are empty.

- **Page:** refused if rotated, if it has no text objects, or if one image covers 80% of it.
- **Visible:** the page is rendered with and without its text. A glyph that changes nothing (invisible, transparent,
  background-coloured, covered) drops its line; so does a glyph off the page.
- **Nothing else:** the line's crop must be bare without the text (no rule, picture or outlined letter), with no other
  line's glyph in it or right beside it.
- **Glyph map (truth acceptance, on the source render only, never on a capture):** for each (font, letter or digit)
  pair, the drawn shape and its place against the baseline are compared with that character and all others in the
  reference faces, pinned by sha256 in `reference_faces.json`: does another character's shape explain the ink better?
  A failing pair used three or more times rejects the document; a rarer one drops its lines. `MARGIN`, `FLOOR` and the
  use count (`glyphs.py`) are to be fixed before a real batch; made-up and pilot training pages may set them. Each
  manifest and screen reports, under `character_map_check`, the documents it rejected and the lines it dropped, with
  font names and the share. **It leans to conventional typefaces:** unusual ones are likelier to be rejected.
  **Punctuation isn't compared,** so a sample audit has to cover it.
- **Every letter and digit is also compared on its own,** with the same margin and floor and no sample cap; a line with
  any glyph that fails by itself is dropped (`glyph_instance_failed`), and so is one with a glyph too faint to compare.
  A pair's verdict is a median, which outvotes a few wrong glyphs, as when one font's map sends two glyphs to one
  character. This is a line drop only: pair verdicts and file rejection don't change.
- **A narrower rejection, off unless a clearance asks for it** (`"glyph_scope": "family"` with a
  `glyph_scope_receipt`; the default is `"file"`, as above). Any failure at any level counts with one use, every page is
  also judged by itself, and instead of the document the failing font's family is dropped from every page. The file must
  be checked whole (no excluded page, no page limit): pages that mustn't be used are removed before it gets here, and
  never split into smaller files, because the whole file shares the verdicts. **It keeps lines the default refuses:** a
  fault the comparison can't see, such as a wrong punctuation mark, was only ever refused because something else in
  the file failed. A run that uses it has to say so, and audit punctuation.
- **A font's name doesn't identify it.** One file can hold several fonts of one name, and only the first 12 shapes of
  a pair are compared, so the same comparison also runs per embedded font program over the checked pages, and per font
  object on each page (one program can come with two Unicode maps). A pair failing at any of the three levels drops its
  lines. The document is rejected as above by name, or when the failing programs, or the failing per-page font
  objects, add up to three uses of one character of one font name. The finer levels only add refusals; they are
  listed under `embedded_font_pairs_failed`. Two faults they can't separate: two fonts that the reader can't tell
  apart, and a fault in a program whose shapes still pass the comparison.
- **Order:** the logical order is rebuilt from where the glyphs are, and must reproduce the drawn order under the
  Unicode bidi algorithm. Lines with more than one possible reading are dropped; number joins and Latin with digits
  also need the PDF reader's own order to agree. Misplaced Hebrew final letters reject a document.
- **Dropped in this version:** pointed text, dot leaders, letter-spaced words, lines that may join two columns.
  With the typeface lean above, **forms and tables may be thinned.**

## Real captures (`real.py`)

Before printing, `screen.py` runs the same whole-document check over the cleared sources and lists each page's accepted
line count, so that pages that would yield nothing aren't printed.

**The only input is an intake run's output** (`intake.py`): its `intake-record.json` and `kept/` folder, plus the print
records that run used. Intake is a separate program that handles consent, location removal, the tie to a printed page
(`PCT1-XXXXXX`) and the face and person check that is the gate. This tool:

A print record's schema says which campaign's page ids it holds, and so which printed codes are a page's own; one run
takes one campaign. Any other campaign's code refuses the capture. The intake record above takes `PCT1` pages only;
the other form's captures come in an adapter's own record, which pins every input the adapter read and takes only
captures tied by a decoder's reading of the printed code.

- accepts the record only if its intake and people-check script digests are the ones the caller names as accepted, and
  its print-record digests equal those of the records given;
- opens only files listed as `kept`, each matching its recorded sha256, and stops if the folder holds anything else;
- takes each capture's page, kind and tie from the record. It has no consent field and no page search of its own.
  HEIC files are converted with macOS's `sips`.

Then, per capture:

1. Optionally (`--extra-people-check`), OpenCV's weak face and pedestrian detectors run too. They are not the gate,
   can only add drops, and their recall is unmeasured.
2. Readable codes (whole picture and each side's strip): a code of another set, or another page's id, drops it.
3. It is registered to its page's render (one homography, then a small shift per line) and cut to the page, so no
   output pixel comes from outside the source page, the code band included.
4. A line is kept only if the pictures agree along its whole length and it is sharp enough
   (`register.THRESHOLDS`).
5. Four planted wrong alignments must keep nothing wrong, or the capture is dropped: another printed page (same
   document first; a line that says the same at the same place, like a running head, isn't wrong), one line down,
   half turn, mirrored. With no other page to try, the capture is dropped.

Rows have `capture` = `real_scan` or `real_phone`. No raw capture is written.

**Limits:** agreement of pictures can't tell two printings that differ by one character, so the page code and intake's
tie are what identify a page. Pages from one template could trip the wrong-page check; its drops are counted. One
homography with per-line shifts takes mild curl; strongly curled lines are dropped. The thresholds come from made-up
pages with simulated capture only: they are to be fixed with a first pilot before a real batch, followed by an audit of
a random sample of crops (punctuation included).

## Pre-draw pass over a candidate pool (`predraw.py`)

Run before pages are drawn for printing, so that the draw takes only pages likely to yield lines. The pool
(`pdf_line_pairs.predraw_pool.v1`: a `receipt`, and per document `source_id`, `file`, `sha256` and optionally the
candidate `pages`) is the caller's screened list; the receipt should name its screening records. It isn't a clearance.

- **Fixed before any run, in code:** at most `PAGE_CAP` = 30 candidate pages per document, picked by a hash of the
  file's sha256 and the page number; a page is eligible with `MIN_LINES` = 5 accepted lines in a document that isn't
  rejected. No option changes them.
- **Output:** per document the verdict, its reasons, the failing fonts' names and line counts per page; in
  `predraw.json` the eligible pages and the excluded documents by reason and font. No characters, line text, rows or
  images.
- **It does not replace the screen.** Its verdicts rest on the examined pages; `screen.py` still runs over the final
  clearance, and may refuse a page this pass called eligible. A document is not offered again with other pages to get
  past a rejection.
- **It shifts what gets drawn** towards documents and typefaces the check accepts. Report the exclusions with any
  draw made from it.
- A stopped run continues from the finished documents; `--workers` splits the pool by document.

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

The `tests/test_pdf_line_pairs*.py` files use made-up pages and need the packages in
`requirements.txt` plus `reportlab`, `fonttools` and `pytest`; without them they are skipped.
