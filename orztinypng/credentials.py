"""API key storage and resolution.

The package ships **no** API key: a key is either passed explicitly, taken from
``TINIFY_API_KEY``, or read from a per-user config file that the user writes
once with ``tiny --init``.

Resolution order (first match wins):

1. ``-k/--app-key`` on the command line
2. ``TINIFY_API_KEY`` environment variable
3. the config file (``~/.config/orztinypng/config.ini`` by default, overridable
   with ``--config PATH`` or ``ORZTINYPNG_CONFIG``)

The config file is written with mode ``0600``; keys are never printed by the
tool.
"""

from __future__ import annotations

import configparser
import os
from typing import Optional

ENV_KEY = "TINIFY_API_KEY"
ENV_CONFIG = "ORZTINYPNG_CONFIG"
CONFIG_SECTION = "tinypng"
CONFIG_OPTION = "api_key"


def default_config_path() -> str:
    """Per-user config location: XDG on POSIX, APPDATA on Windows."""
    override = os.environ.get(ENV_CONFIG)
    if override:
        return os.path.expanduser(override)
    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.path.expanduser("~")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
            os.path.expanduser("~"), ".config"
        )
    return os.path.join(base, "orztinypng", "config.ini")


def resolve_config_path(config_path: Optional[str] = None) -> str:
    if config_path:
        return os.path.abspath(os.path.expanduser(config_path))
    return default_config_path()


def load_key(config_path: Optional[str] = None) -> Optional[str]:
    """Return the stored key, or ``None`` when there is no usable config."""
    path = resolve_config_path(config_path)
    parser = configparser.ConfigParser()
    try:
        read = parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        return None
    if not read or not parser.has_section(CONFIG_SECTION):
        return None
    key = parser.get(CONFIG_SECTION, CONFIG_OPTION, fallback="").strip()
    return key or None


def save_key(key: str, config_path: Optional[str] = None) -> str:
    """Write ``key`` to the config file and return its path.

    The directory is created with mode ``0700`` and the file with ``0600`` so
    that other users on the machine cannot read the key.
    """
    key = key.strip()
    if not key:
        raise ValueError("API Key 不能为空")
    path = resolve_config_path(config_path)
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    parser = configparser.ConfigParser()
    parser[CONFIG_SECTION] = {CONFIG_OPTION: key}
    with open(path, "w", encoding="utf-8") as handle:
        parser.write(handle)
    if os.name == "posix":
        os.chmod(path, 0o600)
    return path


def resolve_key(
    explicit: Optional[str] = None, config_path: Optional[str] = None
) -> Optional[str]:
    """Resolve the key from the CLI argument, the environment, then the config."""
    if explicit and explicit.strip():
        return explicit.strip()
    from_env = os.environ.get(ENV_KEY)
    if from_env and from_env.strip():
        return from_env.strip()
    return load_key(config_path)


def config_permission_warning(config_path: Optional[str] = None) -> Optional[str]:
    """Warn when the config file is readable by other users (POSIX only)."""
    if os.name != "posix":
        return None
    path = resolve_config_path(config_path)
    try:
        mode = os.stat(path).st_mode & 0o777
    except OSError:
        return None
    if mode & 0o077:
        return "配置文件 {} 权限过宽 ({:#o}), 建议执行: chmod 600 {}".format(
            path, mode, path
        )
    return None


def mask_key(key: str) -> str:
    """Show just enough of a key to recognise it, never the whole value."""
    if len(key) <= 4:
        return "*" * len(key)
    return "{}{}".format("*" * (len(key) - 4), key[-4:])
