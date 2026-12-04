# Individually addressed old-print scans

The metadata catalogue found 22,496 individual scan addresses among 22,951 public-domain page records in the pinned line-pair release. Of those, 19,375 come from parts other than the Vilna Talmud. The counts describe page records within each part, so two parts can cite the same original page. [Pinned line-pair release](https://huggingface.co/datasets/HeOCR/hebrew-print-line-pairs/tree/70ebb7114c3513e162559a674485cc0a0a0a12b5)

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
