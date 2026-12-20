# Changelog

All notable changes to Sahaf will be documented in this file.

Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
versioning follows [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

* A light engine for machines without a CUDA card. It reads the text layer of
  digital pages with PyMuPDF and sends scanned pages through Tesseract one at a
  time, so there is no torch, no model download and memory stays flat. Every page
  starts with a `<!-- page N -->` marker (`· ocr` when it was OCR'd) so text can be
  traced back to its PDF page. Headings, tables and figures come out as plain
  paragraphs. Measured on an i5-5200U with 8GB RAM and no usable GPU: a 14-page
  chapter of a scanned Turkish textbook converts in 27 seconds at 300 DPI.
* The light engine cleans what OCR leaves behind: bars read from margin rules, lone
  letters and figure debris are dropped, sentences split across two blocks and words
  hyphenated across them are rejoined, and the book title or chapter name repeated
  at the top of the pages is removed (its page number is kept).
* Scanned pages are OCR'd in parallel, half the logical CPUs by default
  (`SAHAF_OCR_WORKERS`). Tesseract does not fill a CPU on its own: on a 4-thread
  laptop two processes took the time per page from 2.8 to 1.7 seconds.
* `SAHAF_ENGINE` picks the engine: `auto` (default) uses Marker when it is
  installed and the light engine otherwise; `marker` and `light` force one.
  `SAHAF_OCR_LANG` (default `tur+eng`), `SAHAF_OCR_DPI` (default 300),
  `SAHAF_OCR_WORKERS` and `SAHAF_TESSDATA` tune Tesseract.
* `python -m backend.light_converter book.pdf --from 373 --to 386 -o out.md`
  converts a page range from the command line, with page-by-page progress.

## [0.2.3] - 2026-08-02

### Fixed

* Scanned PDFs failed on GPUs smaller than roughly 8GB. Marker's CUDA defaults
  encode images in 32768-token chunks and size the KV cache by batch, which
  overruns a 6GB card partway through the first page even though the weights take
  only 3.25GB. Sahaf now measures VRAM and fills in settings that fit, leaving any
  value you set yourself alone. Measured on a GTX 1660 Ti: a 6-page scanned PDF
  that used to die at 30% converts in 271 seconds with nothing configured.
* `PYTORCH_CUDA_ALLOC_CONF` is set as `converter.py` is imported. torch reads it
  once while initialising CUDA, so setting it at conversion time did nothing.
* Long documents no longer fail on small cards. Peak memory grows with the number
  of pages Marker holds at once, so below 8GB of VRAM the span is converted in runs
  of five pages and stitched back together, with each run's images prefixed by its
  starting page so they cannot overwrite each other.
* A run that still overruns the card is retried as two halves, down to single pages.
  How much VRAM a page needs depends on what is on it: in the book used for testing,
  pages 1-5 fit and 6-10 did not. This needed two leaks closed first — surya's KV
  cache survives a prediction loop interrupted by an OOM, and the exception's
  traceback keeps the failed run's tensors alive for as long as the handler runs.
  Verified on a GTX 1660 Ti: a 27-page scanned book converts end to end.

### Changed

* A run length that has proved too big now stays reduced for the rest of the
  document instead of being tried again at the next run. Going back up meant
  hitting the same wall on every heavy page and throwing that run's work away each
  time. On the same 27-page book and card the conversion went from 5 failed
  attempts and 40 minutes to 2 and 32, with identical output. The step is a
  rounded-up halving (5, 3, 2, 1) rather than a straight halving, to give up as
  little batching as the card allows.

## [0.2.2] - 2026-08-02

### Fixed

* Installed package was unusable — the wheel shipped no `frontend/` directory, so
  `sahaf` died at startup with `RuntimeError: Directory ... does not exist`. The UI
  now lives in `backend/frontend/` and ships as package data.
* Uploads and conversion output no longer get written into `site-packages`. They go
  to `$XDG_DATA_HOME/sahaf` (`~/.local/share/sahaf`), overridable with `SAHAF_DATA_DIR`.
* Upload filenames are stripped of directory components. A crafted request could
  previously write a `.pdf`/`.epub` outside its task directory.
* Oversized uploads are cut off while streaming to disk instead of being read into
  memory in full before the 200MB limit was checked.
* `/api/images/{task_id}/{name}` now refuses paths resolving outside the images directory.
* Turkish UI strings had lost their diacritics ("Dosyayi surukle birak").

### Added

* CI job that builds the wheel, installs it clean, and boots the app — the packaging
  break above would have been caught before release.
* API tests covering upload sanitation, size limits, and static asset serving.

### Changed

* Both Marker lines are supported. The `marker-pdf` pin widened to `>=1.10.0,<3.0.0`
  and `converter.py` configures whichever is installed. Marker 1.x OCRs in-process
  with torch and runs on pre-Ampere GPUs; Marker 2.x is faster and more accurate but
  serves its OCR model from a separate process. `pip install sahaf "marker-pdf<2"`
  picks the first, plain `pip install sahaf` takes the newest.
* Under Marker 2, Sahaf's digital/scanned classification now picks the conversion
  mode: digital PDFs run in `fast` mode, which never starts the OCR inference server.
  Scanned and mixed PDFs keep `force_ocr` and leave the mode to Marker's device default.
* When Marker 2's OCR server fails to start, the error now says what to install
  instead of surfacing a bare Docker message. A CUDA OOM likewise points at
  `TORCH_DEVICE=cpu`, since Marker 1's model set does not fit on a 6GB card.
* `requires-python` now caps at `<3.14`. marker-pdf pins `pillow<11`, and Pillow 10.4
  (the last 10.x) ships no cp314 wheels, so 3.14 fails while building Pillow from
  source. Python 3.13 is fine and is now tested in CI.
* App version is read from package metadata instead of being hardcoded in `main.py`.

## [0.2.1] - 2026-04-10

### Added

* PyPI package — `pip install sahaf`
* Publish workflow (trusted publisher, auto-publish on release)
* CI, PyPI, and license badges in README

## [0.2.0] - 2026-04-10

### Added

* CLI entry point — run `sahaf` after `pip install -e .`
* Unit test suite for splitter, models, classifier, and utils (26 tests)
* GitHub Actions CI pipeline (lint + test on Python 3.10-3.12)
* Shared `backend/utils.py` module for image path rewriting

### Changed

* Badge labels and split-part labels now use i18n translations
* `marker-pdf` dependency pinned to `>=1.0.0,<2.0.0`
* Inline ebooklib import in api.py moved to module level
* Default server binds to `127.0.0.1` (localhost only) for security
* Enriched pyproject.toml with classifiers, keywords, URLs, and dev dependencies

### Fixed

* Duplicate `rangeLabel`, `rangeFrom`, `rangeTo` keys in lang.js

### Removed

* Windows `install.bat` and `start.bat` scripts (replaced by CLI entry point)

## [0.1.0] - 2025-06-08

Initial release.

### Added

* PDF to Markdown conversion via Marker (95.67% accuracy) with Surya OCR (90+ languages)
* EPUB to Markdown conversion via ebooklib + markdownify
* Automatic PDF classification (digital / scanned / mixed) using PyMuPDF
* Page range selection for partial PDF conversion
* Chapter range selection for partial EPUB conversion
* Smart splitting algorithm that cuts at heading/paragraph boundaries
* Self-contained output with base64-embedded images
* Split preview endpoint to inspect part boundaries before download
* ZIP download for split outputs
* Bilingual UI (Turkish / English) with client-side toggle
* Dark/light theme with persistent toggle
* Drag & drop single-page web interface
* FastAPI REST API with upload, classify, convert, status, result, and download endpoints
* Windows install.bat and start.bat scripts

[0.2.1]: https://github.com/arikusi/sahaf/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/arikusi/sahaf/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/arikusi/sahaf/releases/tag/v0.1.0
