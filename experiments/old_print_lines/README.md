# Old Hebrew print line geometry

This experiment turns a pinned subset of [HeOCR Hebrew print line pairs v2-p7.1](https://huggingface.co/datasets/HeOCR/hebrew-print-line-pairs/tree/70ebb7114c3513e162559a674485cc0a0a0a12b5) into real page and line geometry. It runs outside the generator package and uses the existing HeOCR exclusion program. Coordinates are in the original scan's pixel grid with a top-left origin. The output excludes transcription text.

| Part | Rows | Page locator and scan | Box | Native polygon | Region |
| --- | ---: | --- | --- | --- | --- |
| Default | 47,979 | Scan file, ordinal, Wikisource page ID, document SHA-1 | Yes | No | No |
| P1 | 12,465 | Source ID, ordinal, PDF URL and digest | Yes | No | No |
| P2 | 5,031 | Source ID, native leaf, individual JP2 URL and SHA-256 | Yes | No | Gemara, Rashi, Rashbam, Tosafot via witness |
| P3 | 8,449 | Source ID, ordinal, PDF URL and digest | Yes | No | No. Historical press uses column order upstream. |
| P4 | 64,235 | Source ID, ordinal, PDF URL and digest | Yes | No | No |
| P4b | 12,001 | Source ID, ordinal, PDF URL and digest | Yes | No | No. Pointed-print transcriptions. |
| P5 | 278,746 | Source ID, ordinal, PDF URL and digest | Yes | No | No |
| P6 | 119,939 | Source ID, folio, native leaf, individual JP2 URL and SHA-256 | Yes | No | Explicit Gemara, Rashi, Tosafot tags |
| P7 | 30,688 | Source ID, ordinal, PDF URL and digest | Yes | No | No |

Every configuration has row IDs, line boxes and page ordinals. The `image_sha256` field hashes the line crop. Only P2 and P6 pin the individual original page bytes. The current acquisition adapter accepts only those pages marked `pd_il`. Other configurations need a verified mapping from the PDF or DjVu ordinal and raster grid to an independently fetchable leaf. Fetching a whole book can fetch leaves outside the approved set. Never substitute a whole-document download for a leaf request.

## Build and verify one shard at a time

Use Python 3.12 with `huggingface_hub`, `pyarrow`, `requests`, `numpy`, `opencv-python-headless` and `Pillow` with JPEG 2000 and WebP. Set `SCRIPT`, `WORK` and `GATE` to the experiment, scratch and approved `exclude_test_pages.py` checkout paths. Load the authorized private Hub token through `HF_TOKEN`. To serialize Hub transfers from concurrent stages, set `HEOCR_HUB_LOCK` to one lockfile inside scratch.

```sh
python "$SCRIPT/metadata.py" "$WORK/metadata"
python "$SCRIPT/build.py" prepare "$WORK/metadata" "$WORK/gating"
python "$SCRIPT/build.py" gate "$WORK/gating" "$GATE"
python "$SCRIPT/shards.py" "$WORK/gating/approved.jsonl" "$WORK/real" HeOCR/old-hebrew-print-line-pages --zip-ranges
```

The range reader requests annotation columns and avoids image columns. The Mac gate runs before native pages are acquired. Physical books are split before fetching and the developed roster approaches 300 pages. Each candidate carries a scan SHA-256. The Archive client uses two connections at most with a pause between requests and stops on HTTP 403 or 429. For each shard, it checks the native JP2 hashes, assembles the labelled payload, uploads to the private repository, checks the bytes from the immutable Hub revision, then removes the local shard and raw pages.

The optional ZIP transport reads its directory and then exact byte spans that contain consecutive approved members only. A strong ETag and exact HTTP range response are required throughout. Unsupported range requests are closed before reading the body and the client falls back to the approved individual leaf addresses.

If the Hub API upload stalls, `--lfs-clone` accepts a dedicated clone of the same private dataset. Clone with `GIT_LFS_SKIP_SMUDGE=1`, configure two LFS transfers at most, and provide authentication through the process environment. The builder checks the committed pointer and the served bytes against the local shard and retires the local LFS object after verification.

Published page images are grayscale. Training leaves use WebP at a 1,536-pixel long edge, with a 2,048-pixel JPEG initial shard for the line bank. Development leaves use JPEG at up to 2,560 pixels. The manifest preserves native dimensions, line rectangles and scan SHA-256 alongside the published image's dimensions, rescaled polygons and own SHA-256. The full-page score uses the published development image. Reading order groups independently numbered streams: Gemara, Rashi or Rashbam, then Tosafot.

Each PNG area map uses three integer values: 0 (ignore), 1 (sure background) and 2 (known line). Sure background is restricted to empty edge bands and safely blank pixels inside complete annotated column sections. Unassigned ink and uncertain spaces stay ignored. Every gate-approved page with intact source bytes is retained even when only a small part of its text is annotated. A complete column section also becomes a separate sample if its crop excludes adjacent print and a conservative connected-ink check finds no missing line. Derived regions inherit the parent split.

## Seeded layouts and clipping diagnosis

`layout_priors.py` uses only gated geometric aggregates from the historical press and pointed-print parts. These parts supply two-column gutter and short centered-line proportions without fetching their scans. Commentary widths come from Vilna train geometry. Footnote and side-note bands follow the inspected Vilna layout. Synthetic pages use the extracted pixels of train line crops, clean procedural paper, region order, exact polygons and deliberately rendered mark pixels. Five layouts cycle from root seed 20261203. Every tenth page of each layout is reserved for synthetic diagnostics and excluded from the training export.

```sh
python "$SCRIPT/publish_synthetic.py" bank HeOCR/old-hebrew-print-line-pages "$WORK/synth" --real-index "$WORK/real/real-index.json"
python "$SCRIPT/publish_synthetic.py" publish HeOCR/old-hebrew-print-line-pages "$WORK/synth" --priors "$SCRIPT/layout-priors.json"
```

Inspect a sample covering all five layouts before publication. The bank provenance and seed list travel with the verified dataset shards. The controlled marks are only for development diagnostics and do not estimate real clipping.

Run `measure_shards.py --local ... --onnx ... --output ...` with real or synthetic shards. It calls HeOCR's normal Tesseract PSM 3 boxes and the unmodified PP-OCRv5 mobile detector with its real crop geometry. On the pod, three detector workers may each run one Tesseract child. A found line has at least half its annotated ink inside a crop. A found line is cut below 90% containment in its best crop. A cross-column merge is one crop finding two side-by-side annotated lines. The real-page counts use the available annotations. Mark clipping is counted only on synthetic development pages with known mark pixels.

For a detached private R2 build, stage `pod_job.sh`, the Python modules it imports, `approved-candidates.jsonl.gz`, `train-zip-order.json`, `layout-priors.json`, and `code-revision.txt` in the approved public-domain staging root. Build the candidate list locally with the exclusion gate. The job downloads only its vetted native leaves and fetches pinned public detector models independently. It uses two paced source connections and writes one verified R2 archive with the real and synthetic shards, their indices, and the internal development reports. Raw source scans are removed after each shard is built. The job stops acquisitions on HTTP 403 or 429 and records the partial state in the real index.

`prepare_paddle.py` writes standard PaddleOCR detection labels with `###` ignore polygons and matching pixel class maps. The training wrapper masks unknown pixels in both DB loss maps. See the [detector training plan](PLAN.md).

## Crop padding and reading comparison

`ink_padding.py` keeps HeOCR's existing crop by default. When small detached ink extends beyond a crop boundary near the line's strokes, it looks for a low-ink path on that side in the detector's straightened frame. Adjacent line cores restrict the search and connected ink assigned to those neighbours stays out of the crop. Existing merged detections still count as merges. `measure_padding.py` compares the ordinary and adapted crops against exact synthetic mark positions or manually verified real points.

`read_compare.py` matches each known reference line to at most one detector crop. It runs the same private reader for each crop route and counts unmatched lines as deletions. It aligns Hebrew letters first, then counts point insertion, deletion and substitution separately. Select development books against the reader's exact pinned training list before running it. A set without reference points can report spurious marks as a count. Use `pointed_shard.py` for manually verified development points on individually gated and hash-pinned scan leaves.

`leaf_catalog.py` reads source metadata and ZIP directories to locate individual JP2s. It records the original document hash, the leaf-number evidence and the independently addressed member. An image derived from a PDF or DjVu can differ in scale, crop or rotation. Check the geometry on an approved native raster before using its line boxes. The catalogue itself downloads metadata only. [Internet Archive single-page routes](https://github.com/internetarchive/dweb-mirror/blob/master/URL_MAPPING.md)
