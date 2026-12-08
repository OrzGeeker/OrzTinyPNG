# OrzTinyPNG

[![tests](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml/badge.svg)](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml)

The command line tool for compressing **PNG / JPG / WebP** images with the
[TinyPNG](https://tinypng.com/) API.

Since `0.1.0` the project ships a single Python implementation; the former
Swift edition (SwiftPM + Homebrew) was retired — see
[Migrating from the Swift edition](#migrating-from-the-swift-edition).

## Installation

```bash
python3 -m pip install --upgrade OrzTinyPNG
```

The package has **no runtime dependency** outside the Python standard library
(`>= 3.9`).

The wheel is pure Python (`py3-none-any`), so the same package works on macOS,
Linux and Windows. CI runs the test suite on all three operating systems with
CPython 3.9 – 3.13. On Windows the installer also registers `tiny.exe`, so the
commands below work unchanged (prefix them with `py -m` if `tiny` is not on
`PATH`, e.g. `py -m orztinypng photo.jpg`).

## Usage

```
tiny [options] path [path ...]
```

| Option | Description |
| --- | --- |
| `path ...` | One or more image files or directories (directories are walked recursively) |
| `-o, --output PATH` | Write the result to that file, or into that directory. Without it the original image is replaced |
| `-n, --number N` | Compress each image at most `N` times. Without it an image is re-compressed until it stops getting smaller (each pass consumes one compression of the API quota) |
| `-k, --app-key KEY` | TinyPNG API key. Falls back to `TINIFY_API_KEY`, then to the built-in shared key |
| `-V, --version` | Print the version |
| `-h, --help` | Print the help text |

Supported formats: `png`, `jpg`, `jpeg`, `webp` (extension matching is case
insensitive).

### Examples

```bash
# 1. compress an image in place
$ tiny photo.jpg
photo.jpg (1.24MB -> 402.11KB)[-845.37KB]

# 2. compress an image to another location
$ tiny photo.jpg -o compressed.jpg

# 3. compress a whole directory into another directory
$ tiny photos/ -o compressed/

# 4. compress everything below the current directory, in place
$ tiny .

# 5. compress several paths at once, each image twice
$ tiny a.png b.jpg -n 2

# 6. use your own API key (https://tinypng.com/developers)
$ tiny photo.jpg -k YOUR_API_KEY
$ TINIFY_API_KEY=YOUR_API_KEY tiny photo.jpg
```

### Behaviour worth knowing

* **The original is never corrupted.** The compressed bytes are downloaded
  first and then written through a temporary file (`os.replace`), so an
  interrupted download leaves the original untouched.
* **Failures do not abort the run.** Every image is attempted; the process
  exits with `1` when at least one of them failed and `2` on CLI misuse.
* `-o` must point to a directory when more than one image is processed.
* Missing parent directories of the output path are created.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Everything compressed |
| `1` | At least one path was missing or failed to compress |
| `2` | Invalid command line arguments |

## Library usage

The CLI is a thin wrapper around `orztinypng.TinyPNG`, which can be used
directly:

```python
from orztinypng import TinyPNG, AccountError, TinyPNGError

client = TinyPNG()                      # or TinyPNG(app_key="YOUR_API_KEY")

result = client.compress_file("photo.png", "out.png", number=2)
print(result.input.size, result.output.size, result.delta, result.output.ratio)

result = client.compress_data(image_bytes)        # raw bytes in
result = client.compress_url("https://.../a.png") # remote image
data = client.download(result.output.url)         # compressed bytes
resized = client.resize(result.output.url, method="fit", width=200, height=200)

print(client.compression_count)                   # value of the Compression-Count header
```

Errors are all subclasses of `TinyPNGError` and expose the HTTP `status`:
`AccountError` (invalid key / quota exhausted), `ClientError` (request or image
rejected), `ServerError`, `ConnectionError`.

## Development

```bash
make env     # create .venv and install the package in editable mode with dev extras
make test    # run the test suite (no network, no API key needed)
make build   # build sdist + wheel into dist/
make publish # build and upload to PyPI
```

The unit tests mock all HTTP traffic. To additionally run the opt-in tests
against the real API (they consume quota):

```bash
TINIFY_API_KEY=YOUR_API_KEY .venv/bin/python -m pytest tests/test_integration.py
```

## Migrating from the Swift edition

The Swift edition was retired in `0.1.0`. Before removing it, every capability
of `Sources/libTinyPNG` + `Sources/OrzTinyPNG` was mapped onto the Python
package:

| Swift edition | Python edition | Verified in |
| --- | --- | --- |
| `tiny <image>` (in place) | `tiny <image>` | `test_single_file_in_place` |
| `tiny <image> -o <file>` | same | `test_output_file` |
| `tiny <dir> -o <dir>` (trailing `/` required) | same (trailing separator optional) | `test_output_existing_directory`, `test_output_directory_with_trailing_separator` |
| `tiny <dir>` (recursive, format filter) | same | `test_directory_is_walked_recursively_and_filtered` |
| `tiny .` | same | same as above |
| `--number n` | `-n/--number n` | `test_compress_file_repeats_only_number_times` |
| repeat until the size stops shrinking | default behaviour | `test_compress_file_repeats_until_no_improvement` |
| progress bar with `(in -> out)[±delta]` | one deterministic line per image, same size/delta info | `test_single_file_in_place` |
| formats png/jpg/jpeg/webp | same | `test_directory_is_walked_recursively_and_filtered` |
| create missing output directories | same | `test_compress_file_writes_atomically_and_creates_parents` |
| library: `compress(imageData:)` | `TinyPNG.compress_data` | `test_compress_data_returns_result_and_tracks_count` |
| library: `compress(url:)` | `TinyPNG.compress_url` | `test_compress_url_sends_source_json` |
| library: `download(url:)` | `TinyPNG.download` | `test_download_returns_bytes` |
| library: `resize(for:resizeModel:)` | `TinyPNG.resize(url, method, width, height)` | `test_resize_sends_payload` |
| `TinyPNGAPIError` cases | `TinyPNGError` subclasses with HTTP `status` | `test_unauthorized_raises_account_error`, `test_client_error_is_not_retried`, `test_network_error_raises_connection_error` |
| API key injected via `TinyPNGAPI(apiKey:)` | `TinyPNG(app_key=...)`, `-k`, `TINIFY_API_KEY` | `test_api_key_precedence`, `test_app_key_is_forwarded` |

Improvements made while porting:

* a failing image no longer aborts the remaining files;
* the compressed bytes (not the untouched original) are re-submitted when
  compressing repeatedly — the Swift loop never terminated for `-o` output;
* the destination is written atomically, so an interrupted download can never
  truncate the original image.

`Package.swift`, `Package.resolved`, the Swift sources and the Swift tests were
removed (they remain in the git history), and the Homebrew formula was dropped
from the `orzgeeker/core` tap:

```bash
brew uninstall orztinypng 2>/dev/null || true
python3 -m pip install OrzTinyPNG
```

## License

[MIT](LICENSE)

## References

- [TinyPNG](https://tinypng.com/)
- [TinyPNG API key](https://tinypng.com/developers)
- [TinyPNG API reference](https://tinypng.com/developers/reference)
