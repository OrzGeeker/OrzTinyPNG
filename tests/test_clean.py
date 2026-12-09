"""Unit tests for local watermark cleaning (Pillow backend)."""

from __future__ import annotations

import io
import os

import pytest
from builders import ai_png, png_bytes

from orztinypng.clean import STRIP_LEVELS, clean_bytes, clean_file
from orztinypng.erase import EraseError, Region, erase_bytes, parse_region
from orztinypng.metadata import MetadataError

PIL = pytest.importorskip("PIL")
from PIL import Image, ImageDraw  # noqa: E402  (after the importorskip)


def gradient(size=(400, 300)):
    """A smooth blue/green gradient with a red square in the middle."""
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    for y in range(size[1]):
        draw.line([(0, y), (size[0], y)], fill=(20 + y // 6, 60 + y // 4, 160 - y // 4))
    draw.rectangle((180, 130, 240, 170), fill=(250, 20, 20))
    return image


def to_bytes(image, image_format="PNG", **params):
    buffer = io.BytesIO()
    image.save(buffer, format=image_format, **params)
    return buffer.getvalue()


def from_bytes(data):
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


# ----------------------------------------------------------------------
# region parsing
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("800,400,120,60", Region(800, 400, 120, 60)),
        (" 0 , 1 , 2 , 3 ", Region(0, 1, 2, 3)),
    ],
)
def test_parse_region_accepts(raw, expected):
    assert parse_region(raw) == expected


@pytest.mark.parametrize(
    "raw", ["", "1,2,3", "1,2,3,4,5", "a,2,3,4", "-1,2,3,4", "1,2,0,4", "1,2,3,-4"]
)
def test_parse_region_rejects(raw):
    with pytest.raises(ValueError):
        parse_region(raw)


def test_region_str_and_box():
    region = Region(10, 20, 30, 40)

    assert str(region) == "30x40+10+20"
    assert region.box == (10, 20, 40, 60)


# ----------------------------------------------------------------------
# erasing
# ----------------------------------------------------------------------
def test_erase_repaints_a_visible_mark_and_keeps_the_rest():
    source = gradient()
    data = to_bytes(source)

    erased = from_bytes(erase_bytes(data, [Region(180, 130, 60, 40)]))

    center = erased.getpixel((210, 150))
    assert not (center[0] > 150 and center[1] < 120), "the red mark survived"
    assert erased.getpixel((10, 10)) == source.getpixel((10, 10))
    assert erased.getpixel((390, 290)) == source.getpixel((390, 290))


@pytest.mark.parametrize("image_format", ["PNG", "JPEG", "WEBP"])
def test_erase_preserves_the_container(image_format):
    data = to_bytes(gradient(), image_format, quality=95)

    erased = from_bytes(erase_bytes(data, [Region(180, 130, 60, 40)]))

    assert erased.format == image_format
    assert erased.size == (400, 300)


def test_erase_keeps_alpha():
    image = gradient().convert("RGBA")
    image.putalpha(200)
    data = to_bytes(image)

    erased = from_bytes(erase_bytes(data, [Region(180, 130, 60, 40)]))

    assert erased.mode == "RGBA"
    assert erased.getpixel((210, 150))[3] == 200


def test_erase_outside_the_canvas_is_a_no_op():
    data = to_bytes(gradient())

    assert erase_bytes(data, [Region(1000, 1000, 10, 10)]) is data


def test_erase_without_regions_is_a_no_op():
    data = to_bytes(gradient())

    assert erase_bytes(data, []) is data


def test_erase_rejects_a_undecodable_payload():
    with pytest.raises(EraseError):
        erase_bytes(b"not an image", [Region(0, 0, 5, 5)])


# ----------------------------------------------------------------------
# cleaning pipeline
# ----------------------------------------------------------------------
def test_clean_bytes_strips_ai_metadata_only():
    outcome = clean_bytes(ai_png(), strip="ai")

    assert outcome.format == "png"
    assert [str(finding) for finding in outcome.removed] == [
        "tEXt:parameters",
        "caBX(C2PA)",
    ]
    assert outcome.erased == 0
    # the ordinary comment survives level ai
    assert b"a nice day" in outcome.data


def test_clean_bytes_strip_all_removes_every_block():
    outcome = clean_bytes(ai_png(), strip="all")

    assert len(outcome.removed) == 3
    assert b"a nice day" not in outcome.data


def test_clean_bytes_strip_and_erase_together():
    from PIL import PngImagePlugin

    image = gradient()

    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "a red square, steps: 20")
    data = to_bytes(image, pnginfo=info)

    outcome = clean_bytes(data, strip="ai", regions=[Region(180, 130, 60, 40)])

    assert [finding.kind for finding in outcome.removed] == ["text"]
    assert outcome.erased == 1
    cleaned = from_bytes(outcome.data)
    assert not (cleaned.getpixel((210, 150))[0] > 150)
    assert b"parameters" not in outcome.data


def test_clean_bytes_erase_only_also_drops_metadata():
    """Re-encoding cannot keep the source metadata; we do not pretend it does."""
    from PIL import PngImagePlugin

    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "a red square")
    data = to_bytes(gradient(), pnginfo=info)

    outcome = clean_bytes(data, regions=[Region(180, 130, 60, 40)])

    assert b"parameters" not in outcome.data


def test_clean_bytes_out_of_canvas_region_reports_nothing_erased():
    data = to_bytes(gradient())

    outcome = clean_bytes(data, regions=[Region(1000, 1000, 10, 10)])

    assert outcome.erased == 0
    assert outcome.data is data


def test_clean_bytes_rejects_an_unknown_strip_level():
    with pytest.raises(ValueError):
        clean_bytes(png_bytes(), strip="everything")


def test_clean_bytes_rejects_a_non_image():
    with pytest.raises(MetadataError):
        clean_bytes(b"not an image", strip="ai")


def test_strip_levels_are_documented():
    assert STRIP_LEVELS == ("ai", "all")


# ----------------------------------------------------------------------
# files
# ----------------------------------------------------------------------
def test_clean_file_in_place_keeps_the_pixels_and_the_mode(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(ai_png())
    if os.name == "posix":
        os.chmod(path, 0o640)

    outcome = clean_file(str(path), strip="ai")

    assert path.read_bytes() == outcome.data
    assert b"parameters" not in outcome.data
    assert outcome.removed
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o640


def test_clean_file_writes_an_output_file_and_creates_the_directory(tmp_path):
    src = tmp_path / "photo.png"
    src.write_bytes(ai_png())
    dst = tmp_path / "out" / "clean.png"

    clean_file(str(src), str(dst), strip="ai")

    assert dst.is_file()
    assert b"parameters" not in dst.read_bytes()
    assert b"parameters" in src.read_bytes()  # the source is untouched


def test_clean_file_does_not_rewrite_an_untouched_file(tmp_path):
    src = tmp_path / "photo.png"
    data = png_bytes()
    src.write_bytes(data)
    before = src.stat()

    clean_file(str(src), strip="ai")

    after = src.stat()
    assert after.st_ino == before.st_ino
    assert after.st_mtime_ns == before.st_mtime_ns
    assert src.read_bytes() == data
