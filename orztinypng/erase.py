"""Erase a visible watermark by inpainting the rectangles you select.

The mark is located by the user (``x,y,w,h``), which is content agnostic: any
logo, caption or vendor sparkle inside the box is repainted from its
surroundings. Pillow is the only requirement and is imported lazily, so the
rest of the tool keeps working without it.

When OpenCV happens to be importable as well it is used for Telea inpainting;
otherwise a Pillow-only multi-scale diffusion fill repaints the hole. Both
backends re-encode the image, so the output no longer carries repository
metadata (the ICC profile is preserved).
"""

from __future__ import annotations

import importlib.util
import io
from collections.abc import Sequence
from dataclasses import dataclass


class EraseError(Exception):
    """Visible watermark erasing is unavailable or the image cannot be read."""


@dataclass(frozen=True)
class Region:
    """A rectangle to repaint, in pixels."""

    x: int
    y: int
    width: int
    height: int

    def __str__(self) -> str:
        return f"{self.width}x{self.height}+{self.x}+{self.y}"

    @property
    def box(self) -> tuple[int, int, int, int]:
        """Pillow ``(left, top, right, bottom)`` box."""
        return (self.x, self.y, self.x + self.width, self.y + self.height)


def parse_region(raw: str) -> Region:
    """Parse ``x,y,w,h`` (spaces allowed) into a :class:`Region`."""
    fields = [field.strip() for field in raw.split(",")]
    if len(fields) != 4 or not all(field for field in fields):
        raise ValueError("区域格式是 x,y,w,h, 例如 800,400,120,60")
    try:
        x, y, width, height = (int(field) for field in fields)
    except ValueError:
        raise ValueError(f"区域的四个值都必须是整数: {raw!r}") from None
    if x < 0 or y < 0:
        raise ValueError(f"x/y 不能为负数: {raw!r}")
    if width <= 0 or height <= 0:
        raise ValueError(f"宽/高必须大于 0: {raw!r}")
    return Region(x, y, width, height)


def pillow_available() -> bool:
    """Whether Pillow can be imported."""
    return importlib.util.find_spec("PIL") is not None


_PIL = None


def _pil():
    """Lazy import of the three Pillow modules used here."""
    global _PIL
    if _PIL is None:
        try:
            from PIL import Image, ImageDraw, ImageFilter
        except ImportError as error:  # pragma: no cover - depends on the install
            raise EraseError(
                '擦除可见水印需要 Pillow: pip install "OrzTinyPNG[visible]"'
            ) from error
        _PIL = (Image, ImageDraw, ImageFilter)
    return _PIL


def _cv2_modules():
    if (
        importlib.util.find_spec("cv2") is None
        or importlib.util.find_spec("numpy") is None
    ):
        return None
    try:
        import cv2
        import numpy
    except ImportError:  # pragma: no cover - depends on the install
        return None
    return cv2, numpy


def _mask(size: tuple[int, int], regions: Sequence[Region]):
    """Paint every region (clipped to the canvas) into an ``L`` mask."""
    Image, ImageDraw, _ = _pil()
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    for region in regions:
        draw.rectangle(region.box, fill=255)
    return mask


def erase_image(image, regions: Sequence[Region]):
    """Return a copy of a Pillow image with every region repainted."""
    Image, _, _ = _pil()
    mask = _mask(image.size, regions)
    if mask.getbbox() is None:
        return image.copy()

    rgb = image.convert("RGB")
    filled = _cv2_fill(rgb, mask)
    if filled is None:
        filled = _diffusion_fill(rgb, mask)
    if image.mode == "RGBA":
        return Image.merge("RGBA", (*filled.split(), image.getchannel("A")))
    return filled


def erase_bytes(data: bytes, regions: Sequence[Region]) -> bytes:
    """Re-encode ``data`` with the given regions repainted.

    The container format is preserved; the metadata of the source is dropped by
    the re-encode (the ICC profile is kept).
    """
    if not regions:
        return data
    Image, _, _ = _pil()
    try:
        with Image.open(io.BytesIO(data)) as source:
            source.load()
            image_format = source.format
            icc_profile = source.info.get("icc_profile")
            quality = source.info.get("quality")
            base = source.copy()
    except (OSError, ValueError) as error:  # Pillow raises a variety of these
        raise EraseError(f"无法解码图片: {error}") from None
    if image_format is None:
        raise EraseError("无法识别图片格式 (仅支持 Pillow 能读的格式)")
    if _mask(base.size, regions).getbbox() is None:
        # Every region is outside the canvas: nothing to repaint, keep the bytes.
        return data

    has_alpha = base.mode in ("RGBA", "LA", "PA") or "transparency" in base.info
    work = base.convert("RGBA") if has_alpha else base.convert("RGB")
    result = erase_image(work, regions)
    if result.mode == "RGBA" and image_format == "JPEG":
        result = result.convert("RGB")

    buffer = io.BytesIO()
    result.save(
        buffer, format=image_format, **_save_params(image_format, quality, icc_profile)
    )
    return buffer.getvalue()


def _save_params(image_format: str, quality, icc_profile) -> dict:
    params = {}
    if icc_profile:
        params["icc_profile"] = icc_profile
    if image_format == "JPEG":
        params.update(quality=int(quality or 95), subsampling=0, optimize=True)
    elif image_format == "WEBP":
        params.update(quality=int(quality or 95), method=6)
    return params


# ----------------------------------------------------------------------
# fill backends
# ----------------------------------------------------------------------
def _cv2_fill(image, mask) -> object | None:
    """Telea inpainting through OpenCV, or ``None`` when it is not installed."""
    modules = _cv2_modules()
    if modules is None:
        return None
    cv2, numpy = modules
    Image, _, _ = _pil()
    source = numpy.array(image)
    hole = (numpy.array(mask) > 0).astype("uint8") * 255
    bgr = cv2.cvtColor(source, cv2.COLOR_RGB2BGR)
    filled = cv2.inpaint(bgr, hole, 3, cv2.INPAINT_TELEA)
    return Image.fromarray(cv2.cvtColor(filled, cv2.COLOR_BGR2RGB))


def _diffusion_fill(image, mask):
    """Pillow-only fill: diffuse the surrounding colours into the hole."""
    Image, _, ImageFilter = _pil()
    bbox = mask.getbbox()
    if bbox is None:
        return image.copy()
    left, top, right, bottom = bbox
    pad = max(16, int(max(right - left, bottom - top) * 1.5))
    box = (
        max(0, left - pad),
        max(0, top - pad),
        min(image.width, right + pad),
        min(image.height, bottom + pad),
    )
    crop = image.crop(box)
    hole = mask.crop(box)

    filled = _push_pull(crop, hole)
    # Soften the seam: the repainted hole has no texture of its own.
    feather = hole.filter(ImageFilter.GaussianBlur(1.2))
    filled = Image.composite(filled, crop, feather)

    result = image.copy()
    result.paste(filled, box[:2])
    return result


def _push_pull(crop, hole):
    """Coarse-to-fine diffusion of the known pixels into the hole."""
    Image, _, ImageFilter = _pil()
    factor = 4 if min(crop.size) >= 96 else 1
    if factor > 1:
        small = crop.resize(
            (max(1, crop.width // factor), max(1, crop.height // factor)),
            Image.BOX,
        )
        small_hole = hole.resize(small.size, Image.BOX).point(
            lambda value: 255 if value > 0 else 0
        )
    else:
        small, small_hole = crop, hole

    seed = small.resize((1, 1), Image.BOX).getpixel((0, 0))
    filled = Image.new(small.mode, small.size, seed)
    filled = Image.composite(filled, small, small_hole)
    for radius in (12, 8, 4, 2, 1):
        blurred = filled.filter(ImageFilter.GaussianBlur(radius))
        filled = Image.composite(blurred, filled, small_hole)

    if factor > 1:
        filled = filled.resize(crop.size, Image.BICUBIC)
        filled = Image.composite(filled, crop, hole)
    for _ in range(2):
        blurred = filled.filter(ImageFilter.GaussianBlur(1))
        filled = Image.composite(blurred, filled, hole)
    return filled


__all__ = [
    "EraseError",
    "Region",
    "erase_bytes",
    "erase_image",
    "parse_region",
    "pillow_available",
]
