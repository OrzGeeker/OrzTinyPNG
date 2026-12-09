# Changelog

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
