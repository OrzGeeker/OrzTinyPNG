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
    ServerError,
    Source,
    TinyPNG,
    TinyPNGError,
    is_supported_image,
)

__version__ = "0.1.0"

__all__ = [
    "API_HOST",
    "DEFAULT_API_KEY",
    "SUPPORTED_FORMATS",
    "AccountError",
    "ClientError",
    "ConnectionError",
    "Output",
    "Result",
    "ServerError",
    "Source",
    "TinyPNG",
    "TinyPNGError",
    "is_supported_image",
    "__version__",
]
