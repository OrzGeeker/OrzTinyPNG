# Changelog

## 0.2.0

### Added

- `tiny --upgrade` (alias `-U`) checks PyPI and upgrades the tool through
  whoever installed it (`uv tool upgrade`, `pipx upgrade`, or the active
  virtualenv's `pip`), so package managers keep owning the environment. It never
  replaces its own files. `--check` only reports the available version and
  `--yes`/`-y` skips the confirmation for scripts. Editable checkouts and system
  Pythons are reported with instructions instead of being modified.
- Normal runs never check for updates in the background: only an explicit
  `--upgrade` reaches the network, and it spends no API quota.
- `tiny` with no arguments lists the upgrade command too.

## 0.1.0

### Added

- Local AI watermark removal, no API key and no quota spent:
  - `--inspect` reports C2PA/JUMBF manifests, Exif/XMP/IPTC blocks and
    Stable Diffusion text chunks.
  - `--strip [ai|all]` removes them from PNG, JPEG and WebP **losslessly**:
    only whole container blocks are dropped (PNG chunks, JPEG `APPn` segments,
    WebP RIFF chunks with the `VP8X` flags repaired), the pixel stream and the
    ICC profile are copied unchanged. `ai` keeps ordinary camera Exif, `all`
    drops every descriptive block.
  - `--erase X,Y,W,H` (repeatable) repaints a visible watermark inside the
    rectangle, using Telea inpainting when OpenCV is importable and a
    Pillow-only multi-scale diffusion fill otherwise.
  - `--clean` runs the local steps without calling TinyPNG, so it works without
    a key and consumes no compression quota. `--strip`/`--erase` also apply to
    the compressed output when compressing normally.
- `visible` extra (`pillow>=10`) for `--erase`; the base install stays pure
  Python. `--erase` without Pillow exits with `2` and an install hint.
- Library: `inspect_bytes`/`inspect_file`, `strip_bytes`, `clean_bytes`,
  `clean_file`, `Region`/`parse_region`, `erase_bytes`, and the
  `MetadataError`/`EraseError` errors.
- Tests for the PNG/JPEG/WebP container walkers, the eraser and the new CLI
  flags, plus synthetic container builders that need no third-party library.

### Verified

- End-to-end acceptance against the real API with a test key: 16/16 checks
  (inspect, strip ai/all, JPEG/WebP, visible erasing, dry-run, destination
  guards, compress in place, directory + 50% resize, `--deep`, compress+strip,
  erase-before-upload, 401 guidance, `--resume`, `--init --store file`), plus
  the package's own 2 live tests and 240 offline tests.
- Observation: the API's `Compression-Count` does not grow for repeated
  identical images (cached responses), so the batch summary reports both that
  number and this run's request count.
- `scripts/acceptance.py` / `make accept` / `make accept-live` keep the run
  reproducible; the live phase reads `TINIFY_API_KEY` only from the environment.

### Changed

- **One compression pass per image by default** (`-n 1`) so the free plan's
  quota is predictable; `--deep` restores the previous "compress until it stops
  shrinking" behaviour. `-d/--dry-run` now prints the expected quota cost.
- Shorter, task-first CLI: `-i/--inspect`, `-c/--clean`, a help screen grouped
  into 常用选项 / 去水印 / 配置 / 进阶选项, and `tiny` with no arguments prints a
  four-line quick start instead of the full help.
- First interactive run without a key asks for it once (hidden input, keychain or
  `0600` file) and continues; piped/non-tty runs keep the existing guidance.
- The batch summary shows the account's monthly quota usage (`Compression-Count`;
  the API does not increment it for repeated identical images) and how many
  images had metadata removed / regions repainted.
- Destination checks before spending quota: a changed image format (TinyPNG never
  converts; `.jpg` and `.jpeg` are the same) and two inputs colliding on one
  output file are rejected, and a repeated input path is processed once.
- `-c/--clean` warns that `-r/--resize` and `-n/--deep` are ignored (it never
  compresses).
- `tinypng._write_atomically` is now the public `write_atomically` helper, used
  by both the compressor and the local cleaner.

## 0.0.7

### Fixed

- `-r scale:512` (and `resize(..., method="scale", width=…)`) sent
  `"height": null`, which TinyPNG rejects with `HTTP 400`; missing dimensions
  are now omitted from the request.
- The live webp test required the output to be smaller, which does not hold for
  already optimal files.

## 0.0.6

Single Python implementation; the Swift edition and its packaging were removed.
Every capability of the old Swift CLI is covered by the test suite.

### Added

- `-o/--output` (file or directory), `-n/--number`, `-r/--resize`
  (`1920x1080`, `50%`, `fit:`, `cover:`, `thumb:`, `scale:`), `-j/--jobs`,
  `--retry`, `-d/--dry-run`, `--resume`/`--state`, and several paths per run.
- `tiny --init` stores the API key in the OS keychain; `--store file` uses a
  `0600` config file instead. Resolution: `-k` → `TINIFY_API_KEY` → keychain →
  config. The package ships no key, and keys are never printed.
- Library: `TinyPNG` with `compress_data`, `compress_url`,
  `compress_file(number=, resize=)`, `download`, `resize`, `api_calls`,
  `compression_count`, plus classified errors carrying the HTTP status.
- Batch summary with before/after sizes, savings and API calls used.
- Onboarding: a run without a key (or plain `tiny`) explains how to get one at
  tinypng.com; `401`/`429` errors point at the same page.

### Changed

- Repeated passes re-submit the compressed bytes, not the original file, and
  stop as soon as a pass stops helping. A bigger result is never written.
- Output is atomic and keeps the file mode; a failing image no longer aborts the
  batch.
- Minimum Python version is 3.10; `keyring>=25.7` is the only runtime
  dependency, and the dev tooling was updated to its latest releases.

### Fixed

- `-r scale:W` / `resize(..., method="scale", width=…)` sent `"height": null`,
  which the API rejects with HTTP 400. Missing dimensions are now omitted.
- `-k KEY` was treated as a path (the parsed arguments were overwritten).
- `e.message` crashed on Python 3 when reporting an API error.
- `twine` was declared as a runtime dependency.
- Compressing repeatedly with `-o` never terminated.
- A test could write a stray file into the repository.

### Removed

- The built-in shared API key, the `tinify` dependency, the Swift sources,
  `Package.swift`/`Package.resolved`, the Homebrew formula, `setup.py`,
  `setup.cfg`, `make_env` and `requirements`.
