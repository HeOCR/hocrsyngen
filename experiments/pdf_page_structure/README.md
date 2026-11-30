# PDF page structure classes

`structure.py` says what kind of page a born-digital PDF page is, from its **text layer and vector drawing only**. Nothing
is rendered, and no model or recognizer is used. It is for planning which pages to take (structural variety). It is not
ground truth and decides nothing about whether a page's text is right.

```
python -m experiments.pdf_page_structure.structure --pool pool.json --pdf-dir DIR --out structure.json
```

The pool has a `receipt` and `documents` of `source_id`, `file`, `sha256`, `pages` (only listed pages are measured).
The output has classes and counts per page and in total, the code's digests and the thresholds. No text. A document
that fails to parse is recorded with the exception's type only.

Classes aren't exclusive, except `plain_prose`: one column and none of the others. Thresholds are in `THRESHOLDS`,
fixed on made-up pages before any real page was measured.

| class | rule |
| --- | --- |
| `table` | a ruled grid (3+ lines each way, stroked or drawn as thin fills) with text in 2+ rows and 2+ columns; or 3+ consecutive rows of 3+ aligned pieces whose median piece is 18 characters or fewer |
| `form` | 3+ fields: a rule or empty box with a label beside it on its baseline, small tick boxes with a label, `____` runs in lines with letters, tick-box characters |
| `multi_column` (`columns`) | 2–4: a clear vertical gutter with 8+ line pieces on each side, side by side, crossed by at most 15% of pieces; tables are left out first |
| `list` | 3+ rows that start with a bullet or a number or single-letter marker, at one indent |
| `footnotes` | a small marked line in the bottom 30% **and** a raised small digit or `*` beside body text |
| `small_text` | median body size (by letters) under 9 pt, as the file sets it |
| `digit_heavy` | digits are 20% or more of letters and digits (`digit_share` is always given) |
| `mixed_direction` | 3+ rows holding Hebrew letters and a Latin word; rows with Hebrew and digits are counted separately |

**Known limits** (made-up pages can't show how often these happen on real ones):
- Tables with two unruled columns, or ruled with horizontal lines only, are found only if their rows align three
  across. Charts or boxed diagrams with text can count as ruled tables.
- Very narrow text columns (about 18 characters) read as an unruled table. Columns that share one text piece across a
  narrow gutter (under one em) aren't split.
- Rules or blanks drawn as curves or inside images are missed; so are fill-in fields made of dots.
- A list marked by the PDF's drawing (not by characters) is missed.
- Footnotes marked only by symbols other than `*`, or endnotes, are missed.
- Size is the size the file declares; scaled printing changes it.
- Pages that are rotated, have no text objects or are mostly one image are `unreadable`.

Tests: `tests/test_pdf_page_structure.py` (made-up pages; needs `reportlab` and `pdf_line_pairs/requirements.txt`).

`page_tags.py` writes a result as the tag list a draw script reads (`pctrain1.page_tags.v1`): `multi_column` is named
`columns` and `digit_heavy` `digits`; a plain page has an empty list. It judges nothing, and stops on a frame page
that wasn't measured or couldn't be read.

## Page fill (`fill.py`)

```
python -m experiments.pdf_page_structure.fill --pool pool.json --pdf-dir DIR --out fill.json
```

`vertical`, `horizontal` and `combined` fill of each listed page's text box (the page less 10% at each side and 8% at
head and foot, never taken from where the content reaches). Ordinary line gaps up to `line_gap` (0.8 body sizes) count
as covered; a taller gap doesn't. Text with a letter or digit, ruled cells holding it (up to `cell_lines`), and
labelled blank rules fill; frames, other rules, shading, empty boxes and cells, and bare underscores or dots don't.
`horizontal` is the mean width covered over the covered height; `combined` is the product. It's a ranking figure: no
page is passed or failed. `structure.py` is unchanged by it.

**Limits:** pictures, charts and drawn figures count as empty, so pages with them measure low. Text that is in the
layer but not seen (hidden, white, covered) counts. A page whose own margins are wider than the fixed box measures
lower than one with narrow margins, and unruled tables and wide column gaps lower the horizontal figure. Dot leaders
inside a text piece count as covered. How it ranks real pages hasn't been checked.

Tests: `tests/test_pdf_page_fill.py`.
