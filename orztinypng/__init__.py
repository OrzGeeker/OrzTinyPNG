"""OrzTinyPNG - compress PNG/JPG/WebP images with the TinyPNG API."""

from __future__ import annotations

from .tinypng import (
    API_HOST,
    DEFAULT_API_KEY,
    SUPPORTED_FORMATS,
    AccountError,
    ClientError,
    ConnectionError,
    Output,
    Result,
    ResizeSpec,
    ServerError,
    Source,
    TinyPNG,
    TinyPNGError,
    is_supported_image,
)

__version__ = "0.0.6"

__all__ = [
    "API_HOST",
    "DEFAULT_API_KEY",
    "SUPPORTED_FORMATS",
    "AccountError",
    "ClientError",
    "ConnectionError",
    "Output",
    "Result",
    "ResizeSpec",
    "ServerError",
    "Source",
    "TinyPNG",
    "TinyPNGError",
    "is_supported_image",
    "__version__",
]
