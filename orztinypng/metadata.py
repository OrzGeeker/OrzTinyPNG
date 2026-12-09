"""Detect and remove AI provenance metadata from PNG/JPEG/WebP images.

The container is edited byte for byte: only whole metadata blocks are dropped,
the pixel stream (and the ICC profile) is copied unchanged, so stripping can
never degrade the image. It is the local counterpart of ``tiny`` compression:
no API key is needed and no TinyPNG quota is spent.

Covered containers:

* PNG: ``tEXt`` / ``zTXt`` / ``iTXt`` text chunks (Stable Diffusion prompts and
  parameters), ``eXIf`` and the C2PA JUMBF chunks (``caBX`` / ``c2pa``).
* JPEG: ``APP1`` Exif and XMP, ``APP11`` JUMBF (C2PA), ``APP13`` IPTC/Photoshop
  and ``COM`` comments. ``APP0`` (JFIF), ``APP2`` (ICC/MPF) and ``APP14``
  (Adobe) are structural and always kept.
* WebP: ``EXIF``, ``XMP `` and ``C2PA`` RIFF chunks, updating the ``VP8X``
  capability flags when they go away.

Two stripping levels are offered:

``ai`` (default)
    Drop the blocks that carry AI provenance: every C2PA manifest (a container
    by definition) plus any Exif / XMP / IPTC / text chunk whose key or value
    names an AI generator. Ordinary camera Exif is kept.

``all``
    Drop every descriptive metadata block, whatever it contains. Colour and
    layout chunks needed to decode the image (ICC, gamma, ``pHYs``...) stay.
"""

from __future__ import annotations

import struct
import zlib
from collections.abc import Sequence
from dataclasses import dataclass

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: PNG text-chunk keywords written only by AI / Stable Diffusion tooling.
AI_TEXT_KEYS = frozenset(
    {
        "parameters",
        "prompt",
        "negative_prompt",
        "workflow",
        "comfyui",
        "sd-metadata",
        "invokeai",
        "invokeai_metadata",
        "generation_data",
        "ai_metadata",
        "dream",
        "sd:prompt",
        "sd:negative_prompt",
        "sd:seed",
        "sd:steps",
        "sd:sampler",
        "sd:cfg_scale",
        "sd:model_hash",
        "c2pa",
        "c2pa_chunk",
        "aigc",
        "aigc_label",
    }
)

#: Lower-case substrings that identify an AI generator inside a metadata value.
#: Covers the C2PA / IPTC markers and the prompt-like keys Diffusion tooling
#: writes into Exif ``UserComment`` and XMP ``dc:description``.
AI_TOKENS: tuple[bytes, ...] = (
    b"c2pa",
    b"jumbf",
    b"contentcredentials",
    b"content credentials",
    b"trainedalgorithmicmedia",
    b"compositesynthetic",
    b"compositewithtrainedalgorithmicmedia",
    b"synthid",
    b"stable diffusion",
    b"stable-diffusion",
    b"stablediffusion",
    b"automatic1111",
    b"comfyui",
    b"invokeai",
    b"sd-metadata",
    b"sdnext",
    b"midjourney",
    b"dall-e",
    b"dalle",
    b"gpt-image",
    b"gpt image",
    b"nano banana",
    b"imagen",
    b"firefly",
    b"dreamstudio",
    b"leonardo ai",
    b"novelai",
    b"ideogram",
    b"recraft",
    b"seedream",
    b"flux.1",
    b"black forest labs",
    b"gemini",
    b"chatgpt",
    b"openai",
    b"copilot image",
    b"grok",
    b"runway",
    b"kling",
    b"jimeng",
    b"doubao",
    b"hailuo",
    b"minimax",
    b"qwen",
    b"wanx",
    b"pika",
    b"luma ai",
    b"lumalabs",
    b"reve.com",
    b"higgsfield",
    b"negative prompt",
    b"cfg scale",
    b"prompt",
    b"workflow",
    b"parameters",
)


class MetadataError(Exception):
    """The container could not be parsed, so the file was left untouched."""


@dataclass(frozen=True)
class Finding:
    """One metadata block that was found (or removed)."""

    container: str
    kind: str
    label: str
    ai: bool

    def __str__(self) -> str:
        return self.label if self.ai else f"{self.label} (非 AI)"


@dataclass(frozen=True)
class Report:
    """What a container carries."""

    format: str = "unknown"
    findings: tuple[Finding, ...] = ()

    @property
    def has_ai(self) -> bool:
        return any(finding.ai for finding in self.findings)

    @property
    def labels(self) -> list[str]:
        return [str(finding) for finding in self.findings]

    def summary(self) -> str:
        if not self.findings:
            return "未发现元数据"
        head = "AI 溯源标记" if self.has_ai else "元数据"
        return "{}: {}".format(head, ", ".join(self.labels))


# ----------------------------------------------------------------------
# container model
# ----------------------------------------------------------------------
@dataclass(frozen=True)
class _Part:
    """One container block, kept or dropped as a whole."""

    raw: bytes
    finding: Finding | None = None
    fourcc: bytes = b""  # WebP only, to repair the VP8X flags


@dataclass
class _Container:
    format: str
    prefix: bytes
    parts: list[_Part]
    trailer: bytes = b""
    webp: bool = False

    def build(self, kept: Sequence[_Part]) -> bytes:
        if self.webp:
            body = b"WEBP" + b"".join(_webp_chunk(part, kept) for part in kept)
            return b"RIFF" + struct.pack("<I", len(body)) + body
        return self.prefix + b"".join(part.raw for part in kept) + self.trailer


def _webp_chunk(part: _Part, kept: Sequence[_Part]) -> bytes:
    """Clear the EXIF/XMP capability bits of a VP8X chunk that lost its payload."""
    if part.fourcc != b"VP8X" or len(part.raw) < 9:
        return part.raw
    kept_types = {other.fourcc for other in kept}
    raw = bytearray(part.raw)
    if b"EXIF" not in kept_types:
        raw[8] &= ~0x08
    if b"XMP " not in kept_types:
        raw[8] &= ~0x04
    return bytes(raw)


# ----------------------------------------------------------------------
# detection
# ----------------------------------------------------------------------
def _has_ai(payload: bytes) -> bool:
    lowered = payload.lower()
    return any(token in lowered for token in AI_TOKENS)


def _png_text(fourcc: bytes, payload: bytes) -> tuple[str, str]:
    """Return ``(keyword, text)`` of a PNG text chunk, decompressing when needed."""
    keyword, _, body = payload.partition(b"\x00")
    key = keyword.decode("latin-1", "replace")
    if fourcc == b"tEXt":
        return key, body.decode("latin-1", "replace")
    if fourcc == b"zTXt":
        if len(body) < 1 or body[0] != 0:
            return key, ""
        try:
            text = zlib.decompress(body[1:])
        except zlib.error:
            return key, ""
        return key, text.decode("latin-1", "replace")
    # iTXt: keyword NUL flag(1) method(1) language NUL translated NUL text
    if len(body) < 2:
        return key, ""
    compressed, rest = body[0] == 1, body[2:]
    _, _, rest = rest.partition(b"\x00")  # language tag
    _, _, text = rest.partition(b"\x00")  # translated keyword
    if compressed:
        try:
            text = zlib.decompress(text)
        except zlib.error:
            return key, ""
    return key, text.decode("utf-8", "replace")


def _png_finding(fourcc: bytes, payload: bytes) -> Finding | None:
    if fourcc in (b"caBX", b"c2pa"):
        return Finding("png", "c2pa", "{}(C2PA)".format(fourcc.decode("ascii")), True)
    if fourcc == b"eXIf":
        return Finding("png", "exif", "eXIf", _has_ai(payload))
    if fourcc in (b"tEXt", b"zTXt", b"iTXt"):
        keyword, text = _png_text(fourcc, payload)
        label = "{}:{}".format(fourcc.decode("ascii"), keyword or "?")
        ai = keyword.strip().lower() in AI_TEXT_KEYS or _has_ai(
            text.encode("utf-8", "replace")
        )
        return Finding("png", "text", label, ai)
    return None


def _jpeg_finding(marker: int, payload: bytes) -> Finding | None:
    if marker == 0xE0:  # APP0: JFIF / JFXX, needed to decode
        return None
    if marker == 0xE1:  # APP1: Exif or XMP
        if payload.startswith(b"Exif\x00\x00"):
            return Finding("jpeg", "exif", "APP1/Exif", _has_ai(payload))
        if b"ns.adobe.com/xap" in payload[:64]:
            return Finding("jpeg", "xmp", "APP1/XMP", _has_ai(payload))
        return Finding("jpeg", "unknown", "APP1", _has_ai(payload))
    if marker == 0xE2:  # APP2: ICC profile or MPF, both structural
        if payload.startswith((b"ICC_PROFILE", b"MPF\x00")):
            return None
        return Finding("jpeg", "unknown", "APP2", _has_ai(payload))
    if marker == 0xEB:  # APP11: JUMBF (C2PA) or JPEG XT HDR metadata
        lowered = payload.lower()
        if b"jumb" in lowered or b"c2pa" in lowered:
            return Finding("jpeg", "c2pa", "APP11/JUMBF", True)
        return Finding("jpeg", "unknown", "APP11", _has_ai(payload))
    if marker == 0xED:  # APP13: Photoshop IRB / IPTC
        return Finding("jpeg", "iptc", "APP13/IPTC", _has_ai(payload))
    if marker == 0xEE:  # APP14: Adobe colour transform
        return None
    if marker == 0xFE:  # COM
        return Finding("jpeg", "comment", "COM", _has_ai(payload))
    if 0xE3 <= marker <= 0xEF:
        return Finding("jpeg", "unknown", f"APP{marker - 0xE0}", _has_ai(payload))
    return None


def _webp_finding(fourcc: bytes, payload: bytes) -> Finding | None:
    if fourcc == b"C2PA":
        return Finding("webp", "c2pa", "C2PA", True)
    if fourcc == b"EXIF":
        return Finding("webp", "exif", "EXIF", _has_ai(payload))
    if fourcc == b"XMP ":
        return Finding("webp", "xmp", "XMP", _has_ai(payload))
    return None


# ----------------------------------------------------------------------
# parsers
# ----------------------------------------------------------------------
def _parse_png(data: bytes) -> _Container | None:
    if not data.startswith(PNG_SIGNATURE):
        return None
    parts: list[_Part] = []
    pos = 8
    fourcc = b""
    while True:
        if pos + 8 > len(data):
            return None
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        fourcc = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            return None
        payload = data[pos + 8 : pos + 8 + length]
        parts.append(_Part(data[pos:end], _png_finding(fourcc, payload), fourcc))
        pos = end
        if fourcc == b"IEND":
            break
    if not parts or parts[0].fourcc != b"IHDR" or fourcc != b"IEND":
        return None
    return _Container("png", PNG_SIGNATURE, parts, data[pos:])


def _parse_jpeg(data: bytes) -> _Container | None:
    if not data.startswith(b"\xff\xd8"):
        return None
    parts: list[_Part] = []
    pos = 2
    while pos < len(data):
        if data[pos] != 0xFF:
            return None
        start = pos
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            return None
        marker = data[pos]
        pos += 1
        if marker == 0x00:
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:
            parts.append(_Part(data[start:pos]))
            if marker == 0xD9:  # EOI
                return _Container("jpeg", b"\xff\xd8", parts, data[pos:])
            continue
        if pos + 2 > len(data):
            return None
        length = struct.unpack(">H", data[pos : pos + 2])[0]
        if length < 2 or pos + length > len(data):
            return None
        payload = data[pos + 2 : pos + length]
        if marker == 0xDA:  # start of scan: entropy data runs to the end
            parts.append(_Part(data[start:]))
            return _Container("jpeg", b"\xff\xd8", parts, b"")
        parts.append(_Part(data[start : pos + length], _jpeg_finding(marker, payload)))
        pos += length
    return None


def _parse_webp(data: bytes) -> _Container | None:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    parts: list[_Part] = []
    pos = 12
    while pos + 8 <= len(data):
        fourcc = data[pos : pos + 4]
        size = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        end = pos + 8 + size + (size & 1)  # chunks are word aligned
        if end > len(data):
            return None
        payload = data[pos + 8 : pos + 8 + size]
        parts.append(_Part(data[pos:end], _webp_finding(fourcc, payload), fourcc))
        pos = end
    if not parts:
        return None
    return _Container("webp", b"RIFF", parts, data[pos:], webp=True)


def _parse(data: bytes) -> _Container | None:
    for parser in (_parse_png, _parse_jpeg, _parse_webp):
        container = parser(data)
        if container is not None:
            return container
    return None


# ----------------------------------------------------------------------
# public API
# ----------------------------------------------------------------------
def inspect_bytes(data: bytes) -> Report:
    """List the metadata blocks of an image (raises ``MetadataError`` if unknown)."""
    container = _parse(data)
    if container is None:
        raise MetadataError("无法识别的图片容器 (仅支持 PNG/JPEG/WebP)")
    findings = [part.finding for part in container.parts if part.finding is not None]
    trailer = container.trailer.strip()
    if trailer:
        findings.append(
            Finding(
                container.format,
                "trailer",
                f"尾部数据({len(trailer)}B)",
                _has_ai(trailer),
            )
        )
    return Report(container.format, tuple(findings))


def inspect_file(path: str) -> Report:
    """Read ``path`` and return its metadata report."""
    with open(path, "rb") as handle:
        return inspect_bytes(handle.read())


def strip_bytes(data: bytes, level: str = "ai") -> tuple[bytes, Report]:
    """Remove provenance metadata, returning ``(new_bytes, removed_report)``.

    ``level`` is ``"ai"`` (only blocks carrying AI provenance) or ``"all"``
    (every descriptive block). The bytes are returned unchanged when there is
    nothing to remove, so callers can compare object identity to skip a write.
    """
    if level not in ("ai", "all"):
        raise ValueError(f"level 必须是 ai 或 all: {level!r}")
    container = _parse(data)
    if container is None:
        raise MetadataError("无法识别的图片容器 (仅支持 PNG/JPEG/WebP)")
    kept: list[_Part] = []
    removed: list[Finding] = []
    for part in container.parts:
        finding = part.finding
        if finding is not None and (level == "all" or finding.ai):
            removed.append(finding)
        else:
            kept.append(part)
    if not removed:
        return data, Report(container.format, ())
    return container.build(kept), Report(container.format, tuple(removed))
