# OrzTinyPNG

[![tests](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml/badge.svg)](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml)

The command line tool for compressing **PNG / JPG / WebP** images with the
[TinyPNG](https://tinypng.com/) API.

Requires Python 3.9+ and nothing outside the standard library.

## Installation

```bash
python3 -m pip install --upgrade OrzTinyPNG
```

The wheel is `py3-none-any`, so the same package works on macOS, Linux and
Windows; CI runs the test suite on all three (CPython 3.9 – 3.13). On Windows
the installer also registers `tiny.exe`; if `tiny` is not on `PATH`, use
`py -m orztinypng` instead (e.g. `py -m orztinypng photo.jpg`).

## Usage

```
tiny [options] path [path ...]
```

Three commands cover almost everything:

```bash
tiny photo.jpg                    # compress in place
tiny photos -o out                # compress a folder into out/
tiny photos -o out -r 1920x1080   # ...and limit the size of the results
```

| Option | Description |
| --- | --- |
| `path ...` | One or more image files or directories (directories are walked recursively) |
| `-o, --output PATH` | Write to that file, or into that directory. Directories are created as needed and no trailing `/` is required: with several images (or a directory input) the target is always treated as a directory |
| `-n, --number N` | Compress each image at most `N` times. Without it an image is re-compressed until it stops getting smaller (each pass consumes one compression of the API quota) |
| `-r, --resize SPEC` | Resize after compressing. `1920x1080` scales down proportionally so the image fits inside (TinyPNG `fit`), `50%` uses a percentage of the compressed size; explicit forms are `fit:1920x1080`, `cover:1920x1080`, `thumb:800x600`, `scale:800` and `scale:x600` |
| `-j, --jobs N` | Compress up to `N` images concurrently (default 4) |
| `--retry N` | Retry failed images `N` times (default 1) |
| `-d, --dry-run` | Print the planned work without calling the API |
| `--resume` | Skip images already written by a previous run |
| `--state PATH` | State file for `--resume` (default `<output>/.orztinypng-state.json`, or `./.orztinypng-state.json` when compressing in place) |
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
$ tiny photos -o compressed

# 4. compress everything below the current directory, in place
$ tiny .

# 5. compress several paths at once, each image twice
$ tiny a.png b.jpg -n 2

# 6. compress and resize afterwards
$ tiny photos -o out -r 1920x1080   # fit inside 1920x1080
$ tiny photos -o out -r 50%        # half the size
$ tiny logo.png -r scale:512       # exact width

# 7. see what would happen, without spending API compressions
$ tiny photos -o out -d

# 8. continue an interrupted batch
$ tiny photos -o out --resume

# 9. use your own API key (https://tinypng.com/developers)
$ tiny photo.jpg -k YOUR_API_KEY
$ TINIFY_API_KEY=YOUR_API_KEY tiny photo.jpg
```

### Behaviour worth knowing

* **The original is never corrupted.** The compressed bytes are downloaded
  first and then written through a temporary file (`os.replace`), so an
  interrupted download leaves the original untouched.
* **Failures do not abort the run.** Every image is attempted; the process
  exits with `1` when at least one of them failed and `2` on CLI misuse.
* `-o` becomes a directory automatically when several images or a directory are
  processed (no trailing separator needed); if it already exists as a file, the
  run is rejected instead of overwriting it.
* Missing parent directories of the output path are created.
* Repeated compression (the default) stops as soon as a pass stops making the
  image smaller, and that pass is neither downloaded nor written, so a larger
  file is never produced and no extra download is spent.
* `-j` runs several images at once. Every finished image is reported on its own
  line, and a summary reports the batch total:
  `完成: 3/3 张, 4.20MB -> 1.10MB, 节省 3.10MB (73.8%) | API 压缩 4 次`.
* `--resume` keys the state file on the destination file and the source
  modification time, so files that changed since the last run are picked up
  again while finished ones are skipped.
* When the `-o` directory lives inside an input directory, it is excluded from
  the walk, so compressed copies are never compressed a second time.
* The built-in key is a shared key with monthly and per-minute limits. For any
  real workload use your own key via `-k` or `TINIFY_API_KEY`.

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
from orztinypng import ResizeSpec, TinyPNG, TinyPNGError

client = TinyPNG()                      # or TinyPNG(app_key="YOUR_API_KEY")

result = client.compress_file(
    "photo.png", "out.png", number=2, resize=ResizeSpec("fit", 800, 600)
)
result = client.compress_file("photo.png", "half.png", resize=ResizeSpec(percent=50))
print(result.input.size, result.output.size, result.delta, result.output.ratio)
print(client.api_calls, client.compression_count)  # run / monthly quota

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
make env       # create .venv and install the package in editable mode with dev extras
make test      # unit tests: no network, no API key, no quota
make test-live # the opt-in real-API tests (needs your own TINIFY_API_KEY)
make build   # build sdist + wheel into dist/
make publish # build and upload to PyPI
```

The unit tests mock all HTTP traffic. To additionally run the opt-in tests
against the real API (they consume quota):

```bash
TINIFY_API_KEY=YOUR_API_KEY .venv/bin/python -m pytest -m network   # or: make test-live
```

## Migrating from the Homebrew / Swift edition

The Swift binary was distributed through the `orzgeeker/core` Homebrew tap. It
has been retired, and from `0.0.6` the package is a pure Python implementation:

```bash
brew uninstall orztinypng 2>/dev/null || true   # drop the old Swift binary
python3 -m pip install --upgrade OrzTinyPNG
```

The commands are unchanged (`tiny <file>`, `-o`, `--number`, recursive
directories). `-o` no longer needs a trailing `/` to be treated as a directory,
and `-k/--app-key` / `TINIFY_API_KEY` and several paths per invocation are now
supported. The Swift sources and the Homebrew formula were removed and remain
only in the git history; [CHANGELOG.md](CHANGELOG.md) lists every ported
feature.

## License

[MIT](LICENSE)

## References

- [TinyPNG](https://tinypng.com/)
- [TinyPNG API key](https://tinypng.com/developers)
- [TinyPNG API reference](https://tinypng.com/developers/reference)
