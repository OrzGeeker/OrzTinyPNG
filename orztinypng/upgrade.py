"""Check for and install a newer OrzTinyPNG release.

The tool never overwrites its own files. It asks PyPI for the latest version and
then hands the upgrade to whoever installed it (``uv tool``, ``pipx`` or the
active virtualenv's ``pip``), so the package manager keeps owning the
environment. Editable checkouts and system Pythons are reported, never modified.

Only an explicit ``tiny --upgrade`` reaches the network: normal runs never check
for updates in the background.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import sysconfig
import urllib.error
import urllib.request
from dataclasses import dataclass
from importlib import util
from pathlib import Path
from typing import Optional, Tuple

PYPI_NAME = "OrzTinyPNG"
PYPI_JSON = "https://pypi.org/pypi/{}/json".format(PYPI_NAME)
DEFAULT_TIMEOUT = 8.0
UPGRADE_TIMEOUT = 600.0


class UpgradeError(Exception):
    """The installed version is unknown, PyPI is unreachable, or the upgrade failed."""


@dataclass(frozen=True)
class InstallMethod:
    """How this copy was installed, and how to upgrade it."""

    name: str  # uv | pipx | pip | editable | venv | system
    command: Optional[Tuple[str, ...]]
    note: str

    @property
    def automatic(self) -> bool:
        return self.command is not None


def installed_version() -> str:
    """Version of the code that is actually running.

    ``__version__`` is authoritative: an editable install keeps stale metadata
    until it is reinstalled, and that stale number must not make ``--upgrade``
    believe an old release is current.
    """
    from . import __version__

    return __version__


def _version_parts(version: str) -> Tuple[int, ...]:
    """Numeric prefix of a version, enough for the releases this project ships."""
    parts = []
    for chunk in version.strip().lstrip("vV").replace("-", ".").split("."):
        digits = ""
        for character in chunk:
            if not character.isdigit():
                break
            digits += character
        parts.append(int(digits or 0))
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(latest: str, current: str) -> bool:
    """Whether ``latest`` is a later release than ``current``."""
    return _version_parts(latest) > _version_parts(current)


def fetch_latest(timeout: float = DEFAULT_TIMEOUT) -> str:
    """Latest release on PyPI (raises :class:`UpgradeError` when offline)."""
    request = urllib.request.Request(
        PYPI_JSON,
        headers={
            "Accept": "application/json",
            "Cache-Control": "no-cache",
            "User-Agent": "orztinypng/{}".format(installed_version()),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as error:
        raise UpgradeError("无法查询 PyPI: {}".format(error)) from None
    try:
        return str(payload["info"]["version"])
    except (KeyError, TypeError):
        raise UpgradeError("PyPI 返回的数据无法解析") from None


def _site_packages() -> Tuple[Path, ...]:
    locations = [Path(sysconfig.get_path("purelib"))]
    try:
        scheme = sysconfig.get_preferred_scheme("user")
        locations.append(Path(sysconfig.get_path("purelib", scheme=scheme)))
    except (AttributeError, KeyError):  # pragma: no cover - exotic interpreters
        pass
    return tuple(location.resolve() for location in locations)


def _editable_install() -> bool:
    """Whether the running code lives outside every site-packages directory.

    That is what ``pip install -e .`` (and running from a checkout) looks like,
    and a wheel must never silently replace such an installation.
    """
    package = Path(__file__).resolve().parent
    for location in _site_packages():
        try:
            package.relative_to(location)
        except ValueError:
            continue
        return False
    return True


def _prefix_is(*fragments: str) -> bool:
    prefix = sys.prefix.replace("\\", "/").lower()
    return any(fragment.lower() in prefix for fragment in fragments)


def detect_install_method() -> InstallMethod:
    """Classify the current environment without touching it."""
    if _editable_install():
        return InstallMethod(
            "editable",
            None,
            "当前是源码/可编辑安装: 在仓库里 git pull 后重新 pip install -e \".[dev]\"",
        )
    if _prefix_is("/uv/tools/"):
        uv = shutil.which("uv")
        if uv:
            return InstallMethod(
                "uv", (uv, "tool", "upgrade", PYPI_NAME), ""
            )
        return InstallMethod("uv", None, "uv tool upgrade {}".format(PYPI_NAME))
    if _prefix_is("/pipx/venvs/"):
        pipx = shutil.which("pipx")
        if pipx:
            return InstallMethod("pipx", (pipx, "upgrade", PYPI_NAME), "")
        return InstallMethod("pipx", None, "pipx upgrade {}".format(PYPI_NAME))
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        if util.find_spec("pip") is not None:
            return InstallMethod(
                "pip",
                (sys.executable, "-m", "pip", "install", "--upgrade", PYPI_NAME),
                "",
            )
        return InstallMethod(
            "venv",
            None,
            "{} -m pip install --upgrade {}".format(sys.executable, PYPI_NAME),
        )
    return InstallMethod(
        "system",
        None,
        "不要用系统 Python 直接升级; 推荐 uv tool install --force {} "
        "或 pipx install --force {}".format(PYPI_NAME, PYPI_NAME),
    )


def run_upgrade(method: InstallMethod, timeout: float = UPGRADE_TIMEOUT) -> int:
    """Run the installer's own upgrade command and return its exit code."""
    if method.command is None:
        raise UpgradeError(method.note)
    try:
        return subprocess.call(list(method.command), timeout=timeout)
    except (OSError, subprocess.SubprocessError) as error:
        raise UpgradeError("执行升级命令失败: {}".format(error)) from None


__all__ = [
    "DEFAULT_TIMEOUT",
    "InstallMethod",
    "PYPI_JSON",
    "PYPI_NAME",
    "UpgradeError",
    "detect_install_method",
    "fetch_latest",
    "installed_version",
    "is_newer",
    "run_upgrade",
]
