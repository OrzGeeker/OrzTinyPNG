"""Unit tests for AI provenance metadata detection and stripping."""

from __future__ import annotations

import pytest
from builders import (
    ai_png,
    jpeg_bytes,
    png_bytes,
    png_chunk_payload,
    png_chunk_types,
    png_itxt,
    png_text,
    png_ztxt,
    webp_bytes,
    webp_chunks,
    webp_vp8x_flags,
)

from orztinypng.metadata import (
    MetadataError,
    inspect_bytes,
    inspect_file,
    strip_bytes,
)

C2PA_CHUNK = (b"caBX", b"jumb" + b"c2pa" + b"\x00manifest")


def kinds(report):
    return sorted(finding.kind for finding in report.findings)


def labels(report):
    return report.labels


# ----------------------------------------------------------------------
# PNG
# ----------------------------------------------------------------------
def test_plain_png_has_no_findings():
    report = inspect_bytes(png_bytes())

    assert report.format == "png"
    assert report.findings == ()
    assert not report.has_ai
    assert "未发现元数据" in report.summary()


def test_png_prompt_and_c2pa_are_ai():
    report = inspect_bytes(ai_png())

    assert report.has_ai
    assert labels(report) == [
        "tEXt:parameters",
        "tEXt:Comment (非 AI)",
        "caBX(C2PA)",
    ]
    assert "AI 溯源标记" in report.summary()


def test_png_strip_ai_keeps_ordinary_text_and_pixels():
    data = ai_png()
    idat = png_chunk_payload(data, b"IDAT")

    stripped, removed = strip_bytes(data, "ai")

    assert png_chunk_types(stripped) == [b"IHDR", b"IDAT", b"tEXt", b"IEND"]
    assert png_chunk_payload(stripped, b"IDAT") == idat
    assert labels(removed) == ["tEXt:parameters", "caBX(C2PA)"]


def test_png_strip_all_drops_every_text_block():
    stripped, removed = strip_bytes(ai_png(), "all")

    assert png_chunk_types(stripped) == [b"IHDR", b"IDAT", b"IEND"]
    assert len(removed.findings) == 3


def test_png_compressed_text_is_inspected_and_removed():
    data = png_bytes(
        extra=((b"zTXt", png_ztxt("parameters", "steps: 20, sampler: Euler")),)
    )
    report = inspect_bytes(data)
    assert report.has_ai

    stripped, removed = strip_bytes(data, "ai")
    assert labels(removed) == ["zTXt:parameters"]
    assert b"zTXt" not in png_chunk_types(stripped)


@pytest.mark.parametrize("compressed", [False, True])
def test_png_itxt_is_inspected(compressed):
    data = png_bytes(
        extra=((b"iTXt", png_itxt("prompt", "a red fox, comfyui", compressed=compressed)),)
    )

    report = inspect_bytes(data)

    assert labels(report) == ["iTXt:prompt"]
    assert report.has_ai


def test_png_non_ai_value_under_a_generic_key_is_kept():
    data = png_bytes(extra=((b"tEXt", png_text("Description", "holiday snapshot")),))

    stripped, removed = strip_bytes(data, "ai")

    assert stripped is data
    assert removed.findings == ()


def test_png_exif_is_kept_unless_it_names_a_generator():
    plain = png_bytes(extra=((b"eXIf", b"MM\x00*\x00\x00\x00\x08camera"),))
    assert not inspect_bytes(plain).has_ai

    stripped, removed = strip_bytes(plain, "ai")
    assert stripped is plain
    assert removed.findings == ()

    generated = png_bytes(extra=((b"eXIf", b"MM\x00*\x00\x00\x00\x08SynthID"),))
    stripped, removed = strip_bytes(generated, "ai")
    assert labels(removed) == ["eXIf"]
    assert b"eXIf" not in png_chunk_types(stripped)

    stripped, _ = strip_bytes(plain, "all")
    assert b"eXIf" not in png_chunk_types(stripped)


def test_png_trailing_bytes_are_reported_but_not_removed():
    data = png_bytes() + b"\nstable diffusion trailer"

    report = inspect_bytes(data)
    stripped, _ = strip_bytes(data, "all")

    assert labels(report) == ["尾部数据(24B)"]
    assert report.has_ai
    assert stripped == data


def test_png_rejects_a_truncated_file():
    with pytest.raises(MetadataError):
        strip_bytes(ai_png()[:-6], "ai")


# ----------------------------------------------------------------------
# JPEG
# ----------------------------------------------------------------------
def test_jpeg_keeps_jfif_and_drops_ai_exif_c2pa_and_xmp():
    data = jpeg_bytes(
        exif=b"MM\x00*\x00\x00\x00\x08stable diffusion prompt",
        xmp=b"<x:xmpmeta>Gemini generated</x:xmpmeta>",
        jumbf=b"jumbc2pa",
        comment=b"hello",
    )
    report = inspect_bytes(data)
    assert kinds(report) == ["c2pa", "comment", "exif", "xmp"]

    stripped, removed = strip_bytes(data, "ai")

    assert kinds(removed) == ["c2pa", "exif", "xmp"]
    assert b"Exif\x00\x00" not in stripped
    assert b"jumbc2pa" not in stripped
    # JFIF, the quantisation table and the scan data survive untouched
    assert stripped.startswith(b"\xff\xd8\xff\xe0")
    assert stripped.endswith(b"\x12\x34\x56\xff\xd9")
    assert b"hello" in stripped  # a non-AI comment is kept at level ai


def test_jpeg_plain_exif_is_kept_at_level_ai_and_dropped_at_level_all():
    data = jpeg_bytes(exif=b"MM\x00*\x00\x00\x00\x08Canon EOS")

    assert not inspect_bytes(data).has_ai
    assert strip_bytes(data, "ai")[0] is data

    stripped, removed = strip_bytes(data, "all")
    assert labels(removed) == ["APP1/Exif (非 AI)"]
    assert b"Exif\x00\x00" not in stripped


def test_jpeg_iptc_ai_marker_is_removed():
    data = jpeg_bytes(iptc=b"Photoshop 3.0\x00trainedAlgorithmicMedia")

    stripped, removed = strip_bytes(data, "ai")

    assert labels(removed) == ["APP13/IPTC"]
    assert b"trainedAlgorithmicMedia" not in stripped


def test_jpeg_icc_and_mpf_app2_are_never_touched():
    data = jpeg_bytes()
    icc = b"\xff\xe2" + (2 + len(b"ICC_PROFILE\x00\x00" + b"x" * 20)).to_bytes(
        2, "big"
    ) + b"ICC_PROFILE\x00\x00" + b"x" * 20
    with_icc = data[:2] + icc + data[2:]

    stripped, removed = strip_bytes(with_icc, "all")

    assert removed.findings == ()
    assert stripped is with_icc


def test_jpeg_inspects_an_exif_user_comment():
    data = jpeg_bytes(exif=b"MM\x00*\x00\x00\x00\x08negative prompt: blurry")

    report = inspect_bytes(data)

    assert labels(report) == ["APP1/Exif"]
    assert report.has_ai


# ----------------------------------------------------------------------
# WebP
# ----------------------------------------------------------------------
def test_webp_ai_exif_and_xmp_and_c2pa_are_removed_and_flags_cleared():
    data = webp_bytes(
        exif=b"Exif\x00\x00Gemini",
        xmp=b"<xmp>generated by nano banana</xmp>",
        c2pa=b"jumbc2pa",
    )
    assert webp_vp8x_flags(data) == 0x0C

    stripped, removed = strip_bytes(data, "ai")

    assert kinds(removed) == ["c2pa", "exif", "xmp"]
    assert [fourcc for fourcc, _ in webp_chunks(stripped)] == [b"VP8X", b"VP8L"]
    assert webp_vp8x_flags(stripped) == 0x00
    assert stripped[:4] == b"RIFF"
    assert int.from_bytes(stripped[4:8], "little") == len(stripped) - 8


def test_webp_plain_exif_is_kept_at_ai_level():
    data = webp_bytes(exif=b"Exif\x00\x00Canon EOS")

    assert not inspect_bytes(data).has_ai
    stripped, removed = strip_bytes(data, "ai")
    assert stripped is data
    assert removed.findings == ()

    stripped, removed = strip_bytes(data, "all")
    assert labels(removed) == ["EXIF (非 AI)"]
    assert webp_vp8x_flags(stripped) == 0x00
    assert b"EXIF" not in [fourcc for fourcc, _ in webp_chunks(stripped)]


def test_webp_icc_chunk_is_kept():
    data = webp_bytes()
    body = data[12:] + b"ICCP" + (4).to_bytes(4, "little") + b"prof"
    data = b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body

    stripped, _ = strip_bytes(data, "all")

    assert stripped == data


# ----------------------------------------------------------------------
# API surface
# ----------------------------------------------------------------------
def test_unknown_level_is_rejected():
    with pytest.raises(ValueError):
        strip_bytes(png_bytes(), "everything")


def test_unknown_container_is_rejected():
    with pytest.raises(MetadataError):
        inspect_bytes(b"not an image")


def test_inspect_file_reads_the_path(tmp_path):
    path = tmp_path / "photo.png"
    path.write_bytes(ai_png())

    assert inspect_file(str(path)).has_ai
