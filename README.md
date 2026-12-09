# OrzTinyPNG

[![tests](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml/badge.svg)](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml)

Compress **PNG / JPG / WebP** from the terminal with the
[TinyPNG](https://tinypng.com/) API, and remove **AI provenance watermarks**
from the images you own:

* inspect and strip C2PA manifests, Exif / XMP / IPTC AI tags, and Stable
  Diffusion prompt chunks (lossless: pixels are never re-encoded);
* repaint a visible watermark or vendor label inside a rectangle you select.

```bash
uv tool install OrzTinyPNG   # needs Python 3.10+ (uv picks a suitable one)
tiny --init                  # paste your key once (also prompted on first run)
tiny photos -o out           # compress a folder into out/
tiny photos -o out -d        # dry run: the plan and the quota it will cost
tiny photo.jpg -i            # what AI provenance does this image carry?
tiny photos -o clean -c      # local watermark cleanup: no key, no quota
tiny --upgrade               # upgrade tiny itself (uv/pipx/pip)
```

`tiny` with no arguments prints these commands. Local cleaning needs no
API key and spends no quota; repainting a visible mark needs the optional Pillow
backend: `uv tool install "OrzTinyPNG[visible]"`.

## Install

Requires **Python 3.10+**: one pure-Python wheel, the only dependency is
[`keyring`](https://pypi.org/project/keyring/).

```bash
uv tool install OrzTinyPNG                    # simplest, isolated (see above)
uv tool install "OrzTinyPNG[visible]"         # ...with visible-watermark erasing
python3.13 -m venv ~/.venvs/tiny             # or a venv you manage yourself
~/.venvs/tiny/bin/pip install --upgrade "OrzTinyPNG[visible]"
```

The `visible` extra adds [Pillow](https://pypi.org/project/pillow/) for
`--erase`. Everything else (compressing, `--inspect`, `--strip`) works without
it, and OpenCV is used automatically for higher-quality inpainting when it
happens to be installed.

A plain `pip install OrzTinyPNG` only works with a 3.10+ interpreter that is not
externally managed: 3.9 (macOS Command Line Tools) resolves to the yanked 0.0.5,
while Homebrew/system Pythons refuse installs outside a venv (PEP 668). Check
`python3 --version` first.

On Windows `tiny.exe` is installed too; without it on `PATH` use
`py -m orztinypng`.

## API key

Create your own at <https://tinypng.com/developers> (free plan: 500
compressions a month) and store it once. The first interactive run without a key
asks for it automatically; `--init` is the explicit way:

```bash
tiny --init                 # hidden prompt, saved in the OS keychain
tiny --init < key.txt       # pipe it in (scripts, CI)
tiny --init --store file    # 0600 config file, for machines without a keychain
tiny --init --force         # replace the stored key
```

Resolution order: `-k/--app-key` → `TINIFY_API_KEY` → keychain → config file
(`~/.config/orztinypng/config.ini`; `--config` or `ORZTINYPNG_CONFIG` moves it).
Keys are never printed, and writing one store clears the other.

## Upgrade

```bash
tiny --upgrade            # ask PyPI, then run the right upgrade command
tiny --upgrade --check    # only show whether a newer release exists
tiny -U --yes             # script/CI: no prompt
```

The tool does not rewrite its own files: it detects how it was installed and
delegates to `uv tool upgrade OrzTinyPNG`, `pipx upgrade OrzTinyPNG`, or
`python -m pip install --upgrade OrzTinyPNG` in the active virtualenv. Extras
such as `[visible]` are preserved by uv/pipx. An editable checkout or a system
Python is reported with instructions instead of being modified. Only
`--upgrade` contacts PyPI; normal runs never check for updates, and the command
uses no TinyPNG quota.

## Usage

```bash
tiny photo.jpg                    # in place (the original is replaced)
tiny photo.jpg -o small.jpg       # to another file (same format only)
tiny photos -o out                # a directory into out/ (created as needed)
tiny photos -o out -r 1920x1080   # ...and fit inside 1920x1080
tiny photos -o out -r 50%         # ...or halve them
tiny photos -o out -d             # plan + quota estimate, no API calls
tiny photos -o out --deep         # keep compressing while it still shrinks
tiny photos -o out --resume       # continue an interrupted batch
```

| Option | Description |
| --- | --- |
| `path ...` | image files or directories (walked recursively) |
| `-o, --output PATH` | target file or directory; default: in place |
| `-r, --resize SPEC` | `1920x1080` (fit), `50%`, `fit:WxH`, `cover:WxH`, `thumb:WxH`, `scale:W` |
| `-n, --number N` | at most `N` passes per image (default 1) |
| `--deep` | compress until it stops shrinking (1-2 extra quota per image) |
| `-j, --jobs N` | images processed concurrently (default 4) |
| `--retry N` | retry failed images `N` times (default 1) |
| `-d, --dry-run` | plan + expected quota, make no API calls |
| `--resume` / `--state PATH` | skip finished files / where the state lives |
| `-k, --app-key KEY` | key for this run only |
| `--init`, `--force`, `--store`, `--config` | key setup (see above) |
| `-U, --upgrade` | check PyPI and upgrade through uv/pipx/pip |
| `--check` / `-y, --yes` | with `--upgrade`: only report / skip the confirmation |
| `-i, --inspect` | report C2PA/Exif/XMP/IPTC/text provenance, change nothing |
| `-c, --clean` | clean locally only: no TinyPNG call, no API key, no quota |
| `--strip [MODE]` | drop AI metadata: `ai` (default) or `all` descriptive metadata |
| `--erase X,Y,W,H` | repaint a visible watermark, repeatable (needs the `visible` extra) |
| `-V`, `-h` | version, help |

The short forms are the ones to remember: `tiny photos -o out`, `tiny photos -o
clean -c`, `tiny photo.jpg -i`.

## Watermark removal

```bash
tiny photo.jpg -i                              # list what the container carries
tiny photo.jpg -c                              # drop AI provenance in place (no key)
tiny photos -o clean -c                        # ...same, to a new directory
tiny photos -o clean -c --strip all            # drop every descriptive tag
tiny photo.jpg -c --erase 800,400,120,60       # repaint one visible mark
tiny photo.jpg --strip --erase 800,400,120,60  # compress, then strip + erase
tiny photos -o clean -c --erase 0,0,120,40 --erase 1800,1000,120,60
```

`--strip ai` (the default for `--clean`) keeps ordinary camera Exif and removes
only blocks that carry AI provenance: every C2PA/JUMBF manifest, plus Exif, XMP,
IPTC and PNG text chunks whose key or value names a generator (`parameters`,
`prompt`, `comfyui`, `stable diffusion`, `gemini`, `trainedAlgorithmicMedia`…).
`--strip all` drops every descriptive metadata block; ICC/gamma/layout chunks
needed to decode the image always stay.

Stripping is **lossless**: only whole container blocks are removed (PNG chunks,
JPEG `APPn` segments, WebP RIFF chunks, with the WebP `VP8X` flags repaired), so
the pixel stream is copied byte for byte. `--erase` has to decode and re-encode
the image, which also discards its metadata; the ICC profile is kept.

Typical uses: remove the C2PA/XMP disclosure that Instagram and X read as
"Made with AI", or remove the visible sparkle/logo a generator stamped on your
own artwork. Invisible pixel watermarks (SynthID and friends) are not removed by
this tool — that needs model-based regeneration, not container editing.

## Behaviour

* Output is written through a temp file and `os.replace`, so an interrupted
  download never truncates the original.
* `-o` is treated as a directory whenever several images, a directory, a trailing
  separator, or a new path without an image extension is given, and is created if
  missing (`-o out` never creates a file named `out`).
* One pass per image by default, so the free plan's quota is predictable:
  `-d` shows the expected cost up front. `--deep` (or `-n N`) keeps compressing
  while it still helps; a pass that does not shrink the image is discarded, so a
  larger file is never written.
* The summary also shows the account's monthly `Compression-Count`. The API does
  not increment it for repeated identical images (their response is cached), so
  `API 压缩 N 次` — this run's requests — is the number to watch.
* One failing image does not stop the batch. Exit codes: `0` all good, `1`
  something failed, `2` bad usage or missing key. `-d` needs no key.
* The first interactive run without a key asks for it once and continues; piped
  or non-tty runs print the setup instructions instead, so CI never blocks.
* `-o` must keep the source format (TinyPNG does not convert; `.jpg` and `.jpeg`
  are the same). Two inputs that would write the same output file are rejected
  before any quota is spent, and a repeated input path is processed once.
* `--inspect` and `--clean` never call the API, need no key and spend no quota.
  A clean run writes through the same atomic, mode-preserving path as compression.

## Library

```python
from orztinypng import ResizeSpec, TinyPNG

client = TinyPNG()                       # -k / TINIFY_API_KEY / keychain / config
result = client.compress_file("a.png", "out.png", number=2,
                              resize=ResizeSpec("fit", 800, 600))
print(result.input.size, result.output.size, result.delta)
print(client.api_calls, client.compression_count)

client.compress_data(image_bytes)        # raw bytes
client.compress_url("https://…/a.png")   # remote image
client.download(result.output.url)       # compressed bytes
client.resize(result.output.url, method="scale", width=400)
```

Local watermark removal is a separate, keyless API:

```python
from orztinypng import Region, clean_bytes, clean_file, inspect_bytes, strip_bytes

inspect_bytes(image_bytes)               # Report(format, findings)
inspect_bytes(image_bytes).has_ai        # True when provenance was found
strip_bytes(image_bytes, "ai")           # (clean_bytes, removed_report), lossless
strip_bytes(image_bytes, "all")          # ...or every descriptive block

clean_file("a.png", "out.png", strip="ai",
           regions=[Region(800, 400, 120, 60)])   # strip + erase (needs Pillow)
clean_bytes(image_bytes, strip="all")             # same, in memory
```

Errors derive from `TinyPNGError` and expose the HTTP `status`: `AccountError`,
`ClientError`, `ServerError`, `ConnectionError`, `MissingAPIKeyError`.

## Development

```bash
make env          # venv + editable install with dev extras
make test         # unit tests: no network, no key, no quota
make accept       # end-to-end acceptance, offline (no key, no quota)
make accept-live  # ...plus real compressions (needs TINIFY_API_KEY, ~8 quota)
make test-live    # opt-in pytest tests against the real API (needs a key)
make build        # sdist + wheel into dist/
```

## Releasing

Bump `version` in `pyproject.toml`, then create a GitHub release for the matching
tag. The `publish` workflow builds the sdist/wheel and uploads them to PyPI via
OIDC trusted publishing (no token); `workflow_dispatch` can publish an existing
tag manually.

## License

[MIT](LICENSE) · [TinyPNG](https://tinypng.com/) ·
[API key](https://tinypng.com/developers) ·
[API reference](https://tinypng.com/developers/reference)
