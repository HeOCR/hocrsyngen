# Individually addressed old-print scans

The metadata catalogue found 22,496 individual scan addresses among 22,951 public-domain page records in the now-withdrawn v2-p7.1 revision `70ebb7114c3513e162559a674485cc0a0a0a12b5`. Of those, 19,375 come from parts other than the Vilna Talmud. The counts describe page records within each part, so two parts can cite the same original page. New builds use [line pairs v2-p7.2](https://huggingface.co/datasets/HeOCR/hebrew-print-line-pairs/tree/v2-p7.2).

| Part | Public-domain pages | Verified addresses | Missing evidence |
| --- | ---: | ---: | --- |
| Default, Commons PDF and DjVu | 1,290 | 1,283 | 7 pages lack matching Commons thumbnail metadata for the pinned file and page. |
| P1, book-level PDF | 555 | 413 | For 142 pages, the page-number metadata names a different Archive item. |
| P2, Vilna regions | 131 | 131 | Native leaf addresses and SHA-256 are already pinned. |
| P3, historical press | 326 | 326 | The addresses are verified. The Ha-Melitz digitization needs the rotation from its original alignment recipe. |
| P4, historical editions | 2,692 | 2,482 | 68 lack matching page-number metadata, 20 lack a document-to-leaf map and 122 have incomplete source metadata. |
| P4b, pointed print | 696 | 696 | Includes 16 volumes and one aligned Mahzor page. Three gated native pages passed a visual box-alignment check. |
| P5, expanded historical editions | 12,779 | 12,683 | For 96 pages, the page-number metadata names a different Archive item. |
| P6, Vilna volumes | 2,990 | 2,990 | Native leaf addresses and SHA-256 are already pinned. |
| P7, additional aligned works | 1,492 | 1,492 | The leaf addresses are verified. |

For Archive derivatives, the catalogue binds the source PDF to its pinned digest, checks how page ordinals map to scan leaves and confirms that each JP2 member exists in the archive directory. For Commons, it matches the file digest and page count, then uses the confirmed per-page thumbnail route. These checks only read source metadata and ZIP directories. [Internet Archive single-page routes](https://github.com/internetarchive/dweb-mirror/blob/master/URL_MAPPING.md)

Before acquiring additional pages, pass the individual addresses and annotations through the exclusion gate. After acquisition, check that the native scan and the annotation raster agree in size, crop and rotation. The address catalogue is suitable for selecting sources at this stage. The three pointed samples are the pages whose native grid was confirmed for this follow-up.

## Prepare a wider build

Use the private catalogue outputs and a list with one development book identifier per line. The first command joins pinned annotations to the verified addresses and selects leaves across physical volumes. The gate runs on the Mac. Send only the approved rows, the checked raster transforms and the experiment code to the detached CPU pod.

```sh
python "$SCRIPT/verified_leaves.py" prepare "$WORK/gating" \
  --catalogue "$CATALOGUE" "$COMMONS_CATALOGUE" --dev-books "$DEV_BOOKS" --limit 3000
python "$SCRIPT/build.py" gate "$WORK/gating" "$GATE"
# On the detached CPU pod, once development results justify new training data:
python "$SCRIPT/verified_leaves.py" render "$APPROVED" "$RASTER_TRANSFORMS" "$OUTPUT" --jobs 16
```

The transform JSON is keyed by the exact page identifier or pinned document digest. Its values describe the rotation in degrees counterclockwise and the scale and offset that map annotation boxes to the resulting raster. The defaults are an identity transform. Include `scan_sha256` for each approved Commons thumbnail. Source metadata establishes the leaf address. A transform entry requires comparing that actual raster with its annotations first. Missing transforms and unpinned Commons thumbnails are skipped before any download. Archive acquisition verifies the pinned ZIP member, and a source stops on HTTP 403 or 429. Each batch produces the existing page and complete-region format with ignore areas. After verifying and storing each output, remove the local shard. Use `--start-batch` with the same approved list and batch size to resume at the first unfinished batch.

The two RTX 4090 attempts stopped during setup. Paddle first needed `setuptools` in the virtual environment. The second attempt passed the CUDA probe and stopped when the packing script imported a PyArrow build that required NumPy 2 while Paddle’s environment pinned NumPy below 2. `gpu_job.sh` now installs the tested setuptools version and the packing path defers PyArrow. The CPU run used this corrected setup with early checkpoints. Keep the GPU arithmetic probe and complete one batch before budgeting a longer run.
