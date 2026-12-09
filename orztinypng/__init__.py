"""OrzTinyPNG - compress PNG/JPG/WebP images with the TinyPNG API."""

from __future__ import annotations

from .credentials import (
    clear_file_key,
    config_permission_warning,
    default_config_path,
    delete_keyring_key,
    keyring_available,
    load_key,
    load_keyring_key,
    mask_key,
    resolve_config_path,
    resolve_key,
    save_key,
    save_keyring_key,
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

__version__ = "0.0.7"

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
    "clear_file_key",
    "config_permission_warning",
    "default_config_path",
    "delete_keyring_key",
    "is_supported_image",
    "keyring_available",
    "load_key",
    "load_keyring_key",
    "mask_key",
    "resolve_config_path",
    "resolve_key",
    "save_key",
    "save_keyring_key",
    "__version__",
]
