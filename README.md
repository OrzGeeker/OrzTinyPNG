# OrzTinyPNG

[![tests](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml/badge.svg)](https://github.com/OrzGeeker/OrzTinyPNG/actions/workflows/tests.yml)

Compress **PNG / JPG / WebP** from the terminal with the
[TinyPNG](https://tinypng.com/) API.

```bash
uv tool install OrzTinyPNG       # needs Python 3.10+ (uv picks a suitable one)
tiny --init                      # store your API key once
tiny photos -o out -r 1920x1080  # compress and fit into 1920x1080
```

## Install

Requires **Python 3.10+**: one pure-Python wheel, the only dependency is
[`keyring`](https://pypi.org/project/keyring/).

```bash
uv tool install OrzTinyPNG                    # simplest, isolated (see above)
python3.13 -m venv ~/.venvs/tiny             # or a venv you manage yourself
~/.venvs/tiny/bin/pip install --upgrade OrzTinyPNG
```

A plain `pip install OrzTinyPNG` only works with a 3.10+ interpreter that is not
externally managed: 3.9 (macOS Command Line Tools) resolves to the yanked 0.0.5,
while Homebrew/system Pythons refuse installs outside a venv (PEP 668). Check
`python3 --version` first.

On Windows `tiny.exe` is installed too; without it on `PATH` use
`py -m orztinypng`.

## API key

Create your own at <https://tinypng.com/developers> (free plan: 500
compressions a month) and store it once:

```bash
tiny --init                 # hidden prompt, saved in the OS keychain
tiny --init < key.txt       # pipe it in (scripts, CI)
tiny --init --store file    # 0600 config file, for machines without a keychain
tiny --init --force         # replace the stored key
```

Resolution order: `-k/--app-key` → `TINIFY_API_KEY` → keychain → config file
(`~/.config/orztinypng/config.ini`; `--config` or `ORZTINYPNG_CONFIG` moves it).
Keys are never printed, and writing one store clears the other.

## Usage

```bash
tiny photo.jpg                    # in place (the original is replaced)
tiny photo.jpg -o small.jpg       # to another file
tiny photos -o out                # a directory into out/ (created as needed)
tiny photos -o out -r 1920x1080   # ...and fit inside 1920x1080
tiny photos -o out -r 50%         # ...or halve them
tiny photos -o out -d             # show the plan, spend no quota
tiny photos -o out --resume       # continue an interrupted batch
```

| Option | Description |
| --- | --- |
| `path ...` | image files or directories (walked recursively) |
| `-o, --output PATH` | target file or directory; default: in place |
| `-r, --resize SPEC` | `1920x1080` (fit), `50%`, `fit:WxH`, `cover:WxH`, `thumb:WxH`, `scale:W` |
| `-n, --number N` | at most `N` passes per image |
| `-j, --jobs N` | images processed concurrently (default 4) |
| `--retry N` | retry failed images `N` times (default 1) |
| `-d, --dry-run` | list the plan, make no API calls |
| `--resume` / `--state PATH` | skip finished files / where the state lives |
| `-k, --app-key KEY` | key for this run only |
| `--init`, `--force`, `--store`, `--config` | key setup (see above) |
| `-V`, `-h` | version, help |

## Behaviour

* Output is written through a temp file and `os.replace`, so an interrupted
  download never truncates the original.
* `-o` is treated as a directory whenever several images or a directory are
  processed, and is created if missing.
* Without `-n`, an image is compressed again until a pass stops shrinking it;
  that pass is neither downloaded nor written, so a larger file is never saved.
* One failing image does not stop the batch. Exit codes: `0` all good, `1`
  something failed, `2` bad usage or missing key. `-d` needs no key.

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

Errors derive from `TinyPNGError` and expose the HTTP `status`: `AccountError`,
`ClientError`, `ServerError`, `ConnectionError`, `MissingAPIKeyError`.

## Development

```bash
make env        # venv + editable install with dev extras
make test       # unit tests: no network, no key, no quota
make test-live  # opt-in tests against the real API (needs TINIFY_API_KEY)
make build      # sdist + wheel into dist/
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
