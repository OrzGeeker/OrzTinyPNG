# Changelog

## 0.0.6

The project now ships a single Python implementation. The Swift edition
(SwiftPM + Homebrew) is retired; `Package.swift`, `Package.resolved`,
`Sources/`, `Tests/`, the old `src/` package and `setup.py` were removed (they
remain in the git history) and the `orztinypng` formula was dropped from the
[`orzgeeker/core`](https://github.com/OrzGeeker/homebrew-core) tap.

### Added

- `-o/--output`: write to another file, or into a directory (created when
  missing, parent directories included). No trailing `/` is required.
- `-n/--number N`: compress each image at most `N` times.
- `-k/--app-key` (alias `--app_key`) and the `TINIFY_API_KEY` environment
  variable.
- Several paths per invocation.
- `-r/--resize METHOD:SPEC`: TinyPNG resize after compression
  (`fit:1920x1080`, `cover:800x600`, `thumb:800x600`, `scale:512`,
  `scale:x512`).
- `-j/--jobs N`: process several images concurrently (default 4).
- `--dry-run`: list the planned work without calling the API.
- `--retry N`: retry failed images (default 1 extra round).
- `--resume` with `--state PATH`: skip files already written by a previous run,
  so an interrupted batch can be continued.
- A summary line per run: images done, total size before/after, bytes and
  percentage saved, failures/skips and the number of API compressions used.
- WebP support, so the supported formats are `png`, `jpg`, `jpeg` and `webp`
  (case insensitive).
- Per-image output with sizes and delta:
  `photo.png (49.79KB -> 46.97KB)[-2.82KB]`.
- `tiny --init`: prompts for the API key (hidden) and stores it once in the
  system keychain (macOS Keychain, Windows Credential Manager, Linux Secret
  Service) via `keyring`; `--store file` forces the `0600` config file instead,
  `--store auto` is the default. `--config PATH` / `ORZTINYPNG_CONFIG`
  relocate the file, `--force` overwrites an existing entry.
- Moving a key into the keychain deletes the plaintext copy, and moving it back
  to a file deletes the keychain entry, so no stale copy lingers.
- The key is resolved from `-k` → `TINIFY_API_KEY` → keychain → config file. The
  tool warns when the file is readable by other users and never prints keys.
- `MissingAPIKeyError`, raised when no key is available anywhere; the CLI prints
  the setup instructions instead of a traceback.
- `-d/--dry-run`: list the planned work without an API key and without spending
  quota.
- `orztinypng.TinyPNG` library API: `compress_data`, `compress_url`,
  `compress_file(number=)`, `download`, `resize`, plus `compression_count`.
- Classified errors (`AccountError`, `ClientError`, `ServerError`,
  `ConnectionError`) carrying the HTTP `status`.
- Retries with exponential backoff for `429`, `5xx` and network failures.
- 58 unit tests with mocked HTTP plus opt-in tests against the real API, a CI
  matrix (Ubuntu/macOS/Windows × Python 3.9–3.13) and Dependabot for `pip` and
  `github-actions`.

### Changed

- Default behaviour (no `--number`) repeats compression until the image stops
  shrinking, and now re-submits the **compressed** bytes instead of the
  original file. A pass that does not improve the result is neither downloaded
  nor written, so a bigger file is never produced and one download per image is
  saved. `--number` is now a cap that also stops early when a pass stops
  helping, which avoids pointless API quota usage.
- Simpler command line: `-r 1920x1080` (implicit `fit`) and `-r 50%` in
  addition to the explicit `method:WxH` forms; `-o` creates a directory without
  a trailing separator when several images or a directory are compressed;
  `--resume` stores its state file in the output directory by default; `-d` is
  a shorthand for `--dry-run`; `--help` groups the options as
  "常用/进阶" and shows a short recipe block.
- Tests never touch the network or the real keychain: unit tests block sockets
  and install a null keyring backend, and the real-API tests are opt-in
  (`pytest -m network` / `make test-live`) and need your own `TINIFY_API_KEY`,
  since the package ships no key.
- The destination is written through a temporary file and `os.replace`, keeping
  the permissions of the replaced file, so an interrupted download can never
  truncate the original image.
- A failing image no longer aborts the remaining ones; the exit code is `1`
  when anything failed and `2` on CLI misuse.
- `stdin`/`stdout` are reconfigured with `errors="replace"` so emoji/Chinese
  output cannot crash on legacy Windows code pages.
- Minimum Python version is 3.9 (PEP 639 metadata needs `setuptools >= 77`,
  which does not support 3.8).
- Onboarding for new users: running `tiny` without arguments, or any run without
  a configured key, prints the three steps to obtain a key at
  <https://tinypng.com/developers> (email sign-up, copy it from the dashboard,
  `tiny --init`). `401`/`429` errors point at the same page and at
  `tiny --init --force`.
- `keyring` is the only runtime dependency now, because it provides the OS
  keychain backends. It is imported lazily, so running from source without it
  still works (the CLI then falls back to the `0600` config file).

### Fixed

- `tiny -k KEY image.png` treated `-k` and `KEY` as paths: the parsed arguments
  were overwritten with `sys.argv[1:]`.
- The error branch itself raised `AttributeError` (`e.message` does not exist
  in Python 3).
- `twine` was declared as a runtime dependency.
- Infinite loop when compressing repeatedly with `-o` to another path.

### Removed

- The built-in shared API key. Publishing the tool no longer exposes a usable
  key: everyone configures their own with `tiny --init`, `-k` or
  `TINIFY_API_KEY`.
- `tinify` runtime dependency: the API client is implemented on `urllib`.
- The Swift edition, its tests, `Package.swift`/`Package.resolved`, `setup.py`,
  `setup.cfg`, `make_env` and `requirements`.

### Feature parity check with the retired Swift edition

| Swift edition | Python edition | Test |
| --- | --- | --- |
| `tiny <image>` (in place) | `tiny <image>` | `test_single_file_in_place` |
| `tiny <image> -o <file>` | same | `test_output_file` |
| `tiny <dir> -o <dir>` (trailing `/` required) | same (separator optional) | `test_output_existing_directory`, `test_output_directory_with_trailing_separator` |
| `tiny <dir>` (recursive, format filter) | same | `test_directory_is_walked_recursively_and_filtered` |
| `tiny .` | same | same as above |
| `--number n` | `-n/--number n` | `test_compress_file_repeats_only_number_times` |
| repeat until the size stops shrinking | default behaviour | `test_compress_file_repeats_until_no_improvement` |
| progress bar with `(in -> out)[±delta]` | one line per image, same size/delta info | `test_single_file_in_place` |
| formats png/jpg/jpeg/webp | same | `test_directory_is_walked_recursively_and_filtered` |
| create missing output directories | same | `test_compress_file_writes_atomically_and_creates_parents` |
| library `compress(imageData:)` | `TinyPNG.compress_data` | `test_compress_data_returns_result_and_tracks_count` |
| library `compress(url:)` | `TinyPNG.compress_url` | `test_compress_url_sends_source_json` |
| library `download(url:)` | `TinyPNG.download` | `test_download_returns_bytes` |
| library `resize(for:resizeModel:)` | `TinyPNG.resize(url, method, width, height)` | `test_resize_sends_payload` |
| `TinyPNGAPIError` cases | `TinyPNGError` subclasses with HTTP `status` | `test_unauthorized_raises_account_error`, `test_client_error_is_not_retried`, `test_network_error_raises_connection_error` |
| API key passed to `TinyPNGAPI(apiKey:)` | `TinyPNG(app_key=...)`, `-k`, `TINIFY_API_KEY` | `test_api_key_precedence`, `test_app_key_is_forwarded` |
