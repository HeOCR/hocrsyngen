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

## Build and check

Use Python 3.12 with `huggingface_hub`, `pyarrow`, `requests`, `numpy`, `opencv-python-headless` and `Pillow` with JPEG 2000. Set `SCRIPT`, `WORK` and `GATE` to the experiment, a scratch directory and the approved `exclude_test_pages.py` checkout path. The exclusion program requires its pinned Mac runtime. Stage only its resulting candidate rows on a cloud job.

```sh
python "$SCRIPT/metadata.py" "$WORK/metadata"
python "$SCRIPT/build.py" prepare "$WORK/metadata" "$WORK/gating"
python "$SCRIPT/build.py" gate "$WORK/gating" "$GATE"
python "$SCRIPT/build.py" fetch "$WORK/gating/approved.jsonl" "$WORK/pages"
```

The first command reads only annotation columns using exact HTTP byte ranges. The gate receives page addresses, source and leaf identities, known scan and crop hashes and source line IDs. A drop removes the entire page. Acquisition follows only after a successful gate and confirms the SHA-256 before decoding each native JP2. The resulting page manifest records the scan and gate pins. For a smoke run use `fetch --limit-train 4 --limit-dev 4`. Complete scan and measurement runs belong on the cloud runner.

Whole scan volumes are assigned to development before acquisition. The deterministic selection approaches 300 candidates and prevents a physical volume from appearing in both splits. The local order is the upstream line index within each witness. The page order enumerates the Gemara stream, then Rashi or Rashbam, then Tosafot. It is a declared convention for independent reading streams. The four vertex polygons represent the supplied axis-aligned crop edges.

The builder thresholds the page locally and counts ink outside the annotation boxes. It dilates unassigned ink by a line-scale neighborhood and writes it to a separate ignore mask, where white means ignore. Annotated interiors remain valid. This identifies incomplete coverage without erasing the image. The fraction includes ornaments, marginalia and scan noise. Review overlays before using the masks as loss supervision. Reject empty or out-of-bounds line boxes and pages with less than five lines or less than 12% assigned ink.

Run `measure.py PAGES DETECTOR_ONNX OUTPUT_JSON` with the pinned HeOCR package and released recognizer installed. It uses HeOCR's normal Tesseract PSM 3 line boxes and the PP-OCRv5 mobile detector plus its photo crop geometry. It reports internal development counts by commentary layout and region. A crop finds an annotated line when it contains at least half of the line box's ink. A found line is cut when the best crop contains less than 90%. A cross-column merge is one crop finding two side-by-side annotated lines. Unlabelled lines are outside the recall denominator and can hide additional cross-column merges. To count clipped marks, supply independent `--marks` annotations with `page_id`, `line_id` and native-coordinate points on verified marks. Unicode marks in an aligned transcription cannot establish the marks' pixel locations.

See [the detector pilot plan](PLAN.md) for training and integration.
