"""Opt-in tests against the real TinyPNG API.

They are skipped unless ``TINIFY_API_KEY`` is set, because every run consumes
the account's monthly compression quota.
"""

from __future__ import annotations

import os
import shutil

import pytest

from orztinypng.tinypng import TinyPNG

RESOURCES = os.path.join(os.path.dirname(__file__), "resources")

pytestmark = pytest.mark.skipif(
    not os.environ.get("TINIFY_API_KEY"),
    reason="set TINIFY_API_KEY to run the tests against the real API",
)


def test_compress_fixture_in_place(tmp_path):
    src = tmp_path / "test.webp"
    shutil.copy(os.path.join(RESOURCES, "test.webp"), src)
    original_size = src.stat().st_size

    result = TinyPNG().compress_file(str(src))

    assert result.input.size == original_size
    assert result.output.size == src.stat().st_size
    assert result.output.size < result.input.size


def test_compress_download_and_resize():
    client = TinyPNG()
    with open(os.path.join(RESOURCES, "test.png"), "rb") as handle:
        result = client.compress_data(handle.read())

    assert len(client.download(result.output.url)) == result.output.size

    resized = client.resize(
        result.output.url, method="scale", width=max(1, result.output.width // 2)
    )
    assert resized
    assert client.compression_count is not None
