"""Local watermark cleaning: strip AI provenance metadata, erase visible marks.

Nothing here talks to TinyPNG: ``tiny --clean`` needs no API key and spends no
compression quota. Both steps are optional and independent.

* :mod:`orztinypng.metadata` drops C2PA / Exif / XMP / IPTC / text metadata
  without re-encoding the pixels.
* :mod:`orztinypng.erase` repaints the rectangles you name (needs Pillow).

Erasing re-encodes the image, so it discards the source metadata even when
``strip`` is not requested; stripping first keeps that metadata out of the way
(and reports exactly what was removed).
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass

from .erase import Region, erase_bytes
from .metadata import Finding, inspect_bytes, strip_bytes
from .tinypng import write_atomically

#: ``ai`` removes AI provenance only, ``all`` every descriptive block.
STRIP_LEVELS = ("ai", "all")


@dataclass(frozen=True)
class CleanOutcome:
    """Result of cleaning one image."""

    data: bytes
    format: str
    removed: tuple[Finding, ...] = ()
    erased: int = 0


def clean_bytes(
    data: bytes,
    strip: str | None = None,
    regions: Sequence[Region] = (),
) -> CleanOutcome:
    """Return the cleaned bytes of one image.

    ``strip`` is ``None``, ``"ai"`` or ``"all"``; ``regions`` are repainted (this
    requires Pillow). The source container format is preserved.
    """
    if strip is not None and strip not in STRIP_LEVELS:
        raise ValueError(
            "strip 必须是 {} 之一: {!r}".format("/".join(STRIP_LEVELS), strip)
        )
    report = inspect_bytes(data)
    removed: tuple[Finding, ...] = ()
    if strip is not None:
        removed = tuple(
            finding for finding in report.findings if strip == "all" or finding.ai
        )
        data, _ = strip_bytes(data, strip)
    erased = 0
    if regions:
        cleaned = erase_bytes(data, list(regions))
        if cleaned is not data:  # a region outside the canvas leaves it untouched
            data = cleaned
            erased = len(regions)
    return CleanOutcome(data=data, format=report.format, removed=removed, erased=erased)


def clean_file(
    src: str,
    dst: str | None = None,
    strip: str | None = None,
    regions: Sequence[Region] = (),
) -> CleanOutcome:
    """Clean ``src`` and write the result to ``dst`` (default: in place).

    The write is atomic and keeps the file mode; an untouched file is not
    rewritten, which preserves its mtime for ``--resume``.
    """
    with open(src, "rb") as handle:
        data = handle.read()
    outcome = clean_bytes(data, strip=strip, regions=regions)
    target = dst or src
    if outcome.data is not data or os.path.abspath(target) != os.path.abspath(src):
        write_atomically(target, outcome.data)
    return outcome


__all__ = ["STRIP_LEVELS", "CleanOutcome", "clean_bytes", "clean_file"]
