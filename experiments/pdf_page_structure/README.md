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

`page_tags.py` writes a class result and a fill result as the tag list a draw script reads (`pctrain1.page_tags.v1`): `multi_column` is named
`columns` and `digit_heavy` `digits`; a plain page has an empty list. It judges nothing, and stops on a frame page
that wasn't measured or couldn't be read.

## Page fill (`fill.py`)

```
python -m experiments.pdf_page_structure.fill --pool pool.json --pdf-dir DIR --out fill.json
```

`V`, `H` and `F = V x H` per listed page; the definitions are at the top of `fill.py`. The text area is the visible box
inset by 8% on every side, or the one the caller declares (`page_fill(page, area)`, for a made page held to its
template's margins). Gaps are bridged only between content: down to `line_gap` (0.8 body sizes), across to
`across_gap` (3 body sizes, never over 10% of the width). A short cell or stroked box with text counts at full width
only up to 35% of the area's width. Figures have six decimals and are never rounded up. For ranking, no page is passed or
failed. **Made documents** are gated by `gate_document(pdf_bytes, declared_areas)`: every page needs `V >= 0.80` and
`H >= 0.80` over the template's declared margins; one low or unreadable page rejects the whole document, and the lowest
figures are returned, with `blank_share` per page and per document: the part of the covered width that comes from
labelled writing lines (for the report; it decides nothing). A writing line is content, so a page of short labels with
long lines can pass; it isn't to be used as padding. A rule that a vertical rule meets or crosses, or that has a twin
within 8 pt, is a box's edge or a grid line and fills nothing; this also leaves out a real writing line with tick
marks across it, such as a comb field. `structure.py`, and so every class, is unchanged; `page_tags.py` passes `V`, `H` and `F` on and
stops without them.

**Columns and the across bridge:** a gutter no wider than 3 body sizes and 10% of the area counts as filled, so an
ordinary two-column page measures about as full across as a one-column page. A wider gutter counts as empty, all of it,
and lowers `H` by its share of the width. No bridge reaches the area's edge, so one column beside an empty one measures
about half.

**Limits:** a script heuristic, not verified. Pictures, charts and drawn figures count as empty. Text in the layer
that isn't seen (hidden, white, covered) counts. An empty box with a label beside it fills nothing beyond the label.
Layouts with wider margins than the area's inset measure lower, as do unruled tables with wide column gaps and wide
cells holding little. A cell is only seen in a grid the table rule accepts, or as a stroked box of its own. Dot
leaders inside a text line count as covered.

Tests: `tests/test_pdf_page_fill.py`.
