"""Unit tests for the self-upgrade helpers (no network, no subprocess)."""

from __future__ import annotations

import json
import urllib.error

import pytest

from orztinypng import upgrade


# ----------------------------------------------------------------------
# versions
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "latest, current, expected",
    [
        ("0.2.0", "0.1.0", True),
        ("0.1.10", "0.1.9", True),
        ("v0.2.0", "0.1.0", True),
        ("1.0", "0.99.99", True),
        ("0.1.0", "0.1.0", False),
        ("0.1.0", "0.2.0", False),
        ("0.2.0rc1", "0.1.0", True),
        ("0.2.0", "0.2.0rc1", False),
    ],
)
def test_is_newer(latest, current, expected):
    assert upgrade.is_newer(latest, current) is expected


# ----------------------------------------------------------------------
# PyPI lookup
# ----------------------------------------------------------------------
class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return self.payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def test_fetch_latest_reads_the_pypi_json(monkeypatch):
    seen = {}

    def opener(request, timeout=None):
        seen["url"] = request.full_url
        seen["agent"] = request.get_header("User-agent")
        return FakeResponse(json.dumps({"info": {"version": "0.2.0"}}).encode())

    monkeypatch.setattr(upgrade.urllib.request, "urlopen", opener)

    assert upgrade.fetch_latest(timeout=3) == "0.2.0"
    assert seen["url"] == upgrade.PYPI_JSON
    assert seen["agent"].startswith("orztinypng/")


def test_fetch_latest_reports_an_offline_pypi(monkeypatch):
    def opener(request, timeout=None):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(upgrade.urllib.request, "urlopen", opener)

    with pytest.raises(upgrade.UpgradeError) as info:
        upgrade.fetch_latest()

    assert "PyPI" in str(info.value)


def test_fetch_latest_rejects_unparseable_json(monkeypatch):
    monkeypatch.setattr(
        upgrade.urllib.request,
        "urlopen",
        lambda request, timeout=None: FakeResponse(b"not json"),
    )

    with pytest.raises(upgrade.UpgradeError):
        upgrade.fetch_latest()


# ----------------------------------------------------------------------
# install-method detection
# ----------------------------------------------------------------------
def test_editable_checkout_is_never_modified(monkeypatch):
    monkeypatch.setattr(upgrade, "_editable_install", lambda: True)

    method = upgrade.detect_install_method()

    assert method.name == "editable"
    assert method.command is None
    assert "git pull" in method.note


def test_uv_tool_is_detected(monkeypatch):
    monkeypatch.setattr(upgrade, "_editable_install", lambda: False)
    monkeypatch.setattr(upgrade.sys, "prefix", "/home/u/.local/share/uv/tools/orztinypng")
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: "/usr/local/bin/uv")

    method = upgrade.detect_install_method()

    assert method.name == "uv"
    assert method.command == ("/usr/local/bin/uv", "tool", "upgrade", "OrzTinyPNG")


def test_uv_tool_without_the_uv_binary_still_has_instructions(monkeypatch):
    monkeypatch.setattr(upgrade, "_editable_install", lambda: False)
    monkeypatch.setattr(upgrade.sys, "prefix", "/home/u/.local/share/uv/tools/orztinypng")
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: None)

    method = upgrade.detect_install_method()

    assert method.command is None
    assert "uv tool upgrade OrzTinyPNG" in method.note


def test_pipx_is_detected(monkeypatch):
    monkeypatch.setattr(upgrade, "_editable_install", lambda: False)
    monkeypatch.setattr(upgrade.sys, "prefix", "/home/u/.local/pipx/venvs/orztinypng")
    monkeypatch.setattr(upgrade.shutil, "which", lambda name: "/opt/pipx")

    method = upgrade.detect_install_method()

    assert method.name == "pipx"
    assert method.command == ("/opt/pipx", "upgrade", "OrzTinyPNG")


def test_plain_virtualenv_uses_its_own_pip(monkeypatch):
    monkeypatch.setattr(upgrade, "_editable_install", lambda: False)
    monkeypatch.setattr(upgrade.sys, "prefix", "/tmp/venv")
    monkeypatch.setattr(upgrade.sys, "base_prefix", "/usr")
    monkeypatch.setattr(upgrade.util, "find_spec", lambda name: object())

    method = upgrade.detect_install_method()

    assert method.name == "pip"
    assert method.command[1:] == (
        "-m",
        "pip",
        "install",
        "--upgrade",
        "OrzTinyPNG",
    )


def test_system_python_is_refused(monkeypatch):
    monkeypatch.setattr(upgrade, "_editable_install", lambda: False)
    monkeypatch.setattr(upgrade.sys, "prefix", "/usr")
    monkeypatch.setattr(upgrade.sys, "base_prefix", "/usr")

    method = upgrade.detect_install_method()

    assert method.name == "system"
    assert method.command is None
    assert "uv tool install" in method.note


# ----------------------------------------------------------------------
# running the installed command
# ----------------------------------------------------------------------
def test_run_upgrade_calls_the_installer(monkeypatch):
    seen = {}

    def fake_call(command, timeout=None):
        seen["command"] = command
        return 7

    monkeypatch.setattr(upgrade.subprocess, "call", fake_call)
    method = upgrade.InstallMethod("pip", ("python", "-m", "pip"), "")

    assert upgrade.run_upgrade(method) == 7
    assert seen["command"] == ["python", "-m", "pip"]


def test_run_upgrade_without_a_command_raises():
    with pytest.raises(upgrade.UpgradeError):
        upgrade.run_upgrade(upgrade.InstallMethod("system", None, "manual"))


def test_installed_version_is_the_running_code(monkeypatch):
    import orztinypng

    monkeypatch.setattr(orztinypng, "__version__", "9.9.9")

    assert upgrade.installed_version() == "9.9.9"


def test_a_source_checkout_is_editable(monkeypatch):
    monkeypatch.setattr(upgrade, "__file__", "/repo/orztinypng/upgrade.py")
    monkeypatch.setattr(
        upgrade.sysconfig,
        "get_path",
        lambda name, scheme=None: "/tmp/venv/lib/python3.13/site-packages",
    )

    assert upgrade._editable_install() is True


def test_an_installed_wheel_is_not_editable(monkeypatch):
    site = "/tmp/venv/lib/python3.13/site-packages"
    monkeypatch.setattr(upgrade, "__file__", site + "/orztinypng/upgrade.py")
    monkeypatch.setattr(
        upgrade.sysconfig, "get_path", lambda name, scheme=None: site
    )

    assert upgrade._editable_install() is False
