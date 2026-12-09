"""OrzTinyPNG - compress PNG/JPG/WebP images with the TinyPNG API."""

from __future__ import annotations

from .credentials import (
    config_permission_warning,
    default_config_path,
    load_key,
    mask_key,
    resolve_config_path,
    resolve_key,
    save_key,
)
from .tinypng import (
    API_HOST,
    SUPPORTED_FORMATS,
    AccountError,
    ClientError,
    ConnectionError,
    MissingAPIKeyError,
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
    "SUPPORTED_FORMATS",
    "AccountError",
    "ClientError",
    "ConnectionError",
    "MissingAPIKeyError",
    "Output",
    "Result",
    "ResizeSpec",
    "ServerError",
    "Source",
    "TinyPNG",
    "TinyPNGError",
    "config_permission_warning",
    "default_config_path",
    "is_supported_image",
    "load_key",
    "mask_key",
    "resolve_config_path",
    "resolve_key",
    "save_key",
    "__version__",
]
