"""Synthetic PNG / JPEG / WebP containers with metadata, for the tests.

They are built by hand so the metadata tests do not need Pillow, and so every
chunk is exactly what the test says it is.
"""

from __future__ import annotations

import struct
import zlib

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


# ----------------------------------------------------------------------
# PNG
# ----------------------------------------------------------------------
def png_chunk(fourcc: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + fourcc
        + payload
        + struct.pack(">I", zlib.crc32(fourcc + payload) & 0xFFFFFFFF)
    )


def png_text(keyword: str, text: str) -> bytes:
    return keyword.encode("latin-1") + b"\x00" + text.encode("latin-1")


def png_ztxt(keyword: str, text: str) -> bytes:
    return (
        keyword.encode("latin-1")
        + b"\x00\x00"
        + zlib.compress(text.encode("latin-1"))
    )


def png_itxt(keyword: str, text: str, *, compressed: bool = False) -> bytes:
    body = text.encode("utf-8")
    flag = b"\x01\x00" if compressed else b"\x00\x00"
    if compressed:
        body = zlib.compress(body)
    return (
        keyword.encode("latin-1")
        + b"\x00"
        + flag
        + b"en\x00"
        + b"\x00"
        + body
    )


def png_bytes(*, extra=(), width=4, height=3) -> bytes:
    """A valid 4x3 RGB PNG with ``extra`` ``(fourcc, payload)`` chunks."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    rows = b"".join(b"\x00" + bytes([y, y, y]) * width for y in range(height))
    data = PNG_SIGNATURE + png_chunk(b"IHDR", ihdr)
    data += png_chunk(b"IDAT", zlib.compress(rows))
    for fourcc, payload in extra:
        data += png_chunk(fourcc, payload)
    return data + png_chunk(b"IEND", b"")


def ai_png(texts=None) -> bytes:
    """A PNG that looks like a Stable Diffusion export (plus a normal comment)."""
    if texts is None:
        texts = (
            (b"tEXt", png_text("parameters", "a cat, steps: 30, sampler: Euler")),
            (b"tEXt", png_text("Comment", "a nice day")),
        )
    return png_bytes(
        extra=tuple(texts)
        + ((b"caBX", b"jumb" + b"c2pa" + b"\x00manifest"),)
    )


def png_chunk_types(data: bytes):
    types = []
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        types.append(data[pos + 4 : pos + 8])
        pos += 12 + length
        if types[-1] == b"IEND":
            break
    return types


def png_chunk_payload(data: bytes, fourcc: bytes):
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        if data[pos + 4 : pos + 8] == fourcc:
            return data[pos + 8 : pos + 8 + length]
        pos += 12 + length
    return None


# ----------------------------------------------------------------------
# JPEG
# ----------------------------------------------------------------------
def jpeg_segment(marker: int, payload: bytes) -> bytes:
    return bytes((0xFF, marker)) + struct.pack(">H", len(payload) + 2) + payload


def jpeg_bytes(*, exif=None, xmp=None, jumbf=None, iptc=None, comment=None) -> bytes:
    """A structurally valid JPEG whose scan data is opaque filler."""
    out = b"\xff\xd8"
    out += jpeg_segment(0xE0, b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00")
    if exif is not None:
        out += jpeg_segment(0xE1, b"Exif\x00\x00" + exif)
    if xmp is not None:
        out += jpeg_segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00" + xmp)
    if jumbf is not None:
        out += jpeg_segment(0xEB, b"JP\x00\x00\x00\x00" + jumbf)
    if iptc is not None:
        out += jpeg_segment(0xED, iptc)
    if comment is not None:
        out += jpeg_segment(0xFE, comment)
    out += jpeg_segment(0xDB, b"\x00" * 65)
    out += jpeg_segment(0xDA, b"\x01\x01\x00\x00\x3f\x00")
    return out + b"\x12\x34\x56\xff\xd9"


def jpeg_markers(data: bytes):
    markers = []
    pos = 2
    while pos + 1 < len(data):
        if data[pos] != 0xFF:
            break
        marker = data[pos + 1]
        markers.append(marker)
        if marker == 0xDA:
            break
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        pos += 2 + length
    return markers


# ----------------------------------------------------------------------
# WebP
# ----------------------------------------------------------------------
def riff_chunk(fourcc: bytes, payload: bytes) -> bytes:
    padding = b"\x00" if len(payload) % 2 else b""
    return fourcc + struct.pack("<I", len(payload)) + payload + padding


def webp_bytes(*, exif=None, xmp=None, c2pa=None, width=4, height=3) -> bytes:
    flags = (0x08 if exif is not None else 0) | (0x04 if xmp is not None else 0)
    vp8x = (
        bytes([flags])
        + b"\x00\x00\x00"
        + (width - 1).to_bytes(3, "little")
        + (height - 1).to_bytes(3, "little")
    )
    chunks = [riff_chunk(b"VP8X", vp8x), riff_chunk(b"VP8L", b"\x2f\x00\x00\x00\x00")]
    if exif is not None:
        chunks.append(riff_chunk(b"EXIF", exif))
    if xmp is not None:
        chunks.append(riff_chunk(b"XMP ", xmp))
    if c2pa is not None:
        chunks.append(riff_chunk(b"C2PA", c2pa))
    body = b"WEBP" + b"".join(chunks)
    return b"RIFF" + struct.pack("<I", len(body)) + body


def webp_chunks(data: bytes):
    chunks = []
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        chunks.append((fourcc, data[pos + 8 : pos + 8 + size]))
        pos += 8 + size + (size & 1)
    return chunks


def webp_vp8x_flags(data: bytes):
    for fourcc, payload in webp_chunks(data):
        if fourcc == b"VP8X":
            return payload[0]
    return None
