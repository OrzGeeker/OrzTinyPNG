"""Opt-in tests against the real TinyPNG API.

They are excluded from the default run (``-m 'not network'``) and skipped
unless ``TINIFY_API_KEY`` holds a personal key: every run consumes compression
quota and the built-in key is shared, so it is never used here.
"""

from __future__ import annotations

import os
import shutil

import pytest

from orztinypng.tinypng import DEFAULT_API_KEY, TinyPNG

RESOURCES = os.path.join(os.path.dirname(__file__), "resources")
API_KEY = os.environ.get("TINIFY_API_KEY", "")

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        not API_KEY or API_KEY == DEFAULT_API_KEY,
        reason="set TINIFY_API_KEY to your own key; the built-in key is shared",
    ),
]


def test_compress_fixture_in_place(tmp_path):
    src = tmp_path / "test.webp"
    shutil.copy(os.path.join(RESOURCES, "test.webp"), src)
    original_size = src.stat().st_size

    result = TinyPNG(app_key=API_KEY).compress_file(str(src))

    assert result.input.size == original_size
    assert result.output.size == src.stat().st_size
    assert result.output.size < result.input.size


def test_compress_download_and_resize():
    client = TinyPNG(app_key=API_KEY)
    with open(os.path.join(RESOURCES, "test.png"), "rb") as handle:
        result = client.compress_data(handle.read())

    assert len(client.download(result.output.url)) == result.output.size

    resized = client.resize(
        result.output.url, method="scale", width=max(1, result.output.width // 2)
    )
    assert resized
    assert client.compression_count is not None
