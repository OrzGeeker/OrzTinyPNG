"""Opt-in tests against the real TinyPNG API.

They are skipped unless ``TINIFY_API_KEY`` is set, because every run consumes
one compression of the account's monthly quota.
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


@pytest.mark.parametrize("name", ["test.png", "test.jpg", "test.JPEG", "test.webp"])
def test_compress_fixture_in_place(name, tmp_path):
    src = tmp_path / name
    shutil.copy(os.path.join(RESOURCES, name), src)
    original_size = src.stat().st_size

    result = TinyPNG().compress_file(str(src))

    assert result.input.size == original_size
    assert result.output.size == src.stat().st_size
    assert result.output.size < result.input.size
    assert "image" in result.output.type


def test_compress_download_and_resize(tmp_path):
    client = TinyPNG()
    with open(os.path.join(RESOURCES, "test.png"), "rb") as handle:
        result = client.compress_data(handle.read())

    compressed = client.download(result.output.url)
    assert len(compressed) == result.output.size

    resized = client.resize(
        result.output.url,
        method="scale",
        width=max(1, result.output.width // 2),
    )
    assert resized
    assert client.compression_count is not None
