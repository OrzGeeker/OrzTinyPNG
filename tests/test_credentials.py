"""Tests for the per-user API key storage."""

from __future__ import annotations

import os

import pytest

from orztinypng import credentials


def test_config_path_defaults_and_overrides(monkeypatch, tmp_path):
    monkeypatch.delenv(credentials.ENV_CONFIG, raising=False)
    if os.name == "nt":
        monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
        expected = tmp_path / "appdata" / "orztinypng" / "config.ini"
    else:
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        expected = tmp_path / "xdg" / "orztinypng" / "config.ini"
    assert credentials.default_config_path() == str(expected)

    monkeypatch.setenv(credentials.ENV_CONFIG, str(tmp_path / "env.ini"))
    assert credentials.default_config_path() == str(tmp_path / "env.ini")
    assert credentials.resolve_config_path() == str(tmp_path / "env.ini")

    explicit = tmp_path / "explicit.ini"
    assert credentials.resolve_config_path(str(explicit)) == str(explicit)


def test_save_and_load_roundtrip(tmp_path):
    path = tmp_path / "nested" / "config.ini"

    saved = credentials.save_key("  secret-key  ", str(path))

    assert saved == str(path)
    assert credentials.load_key(str(path)) == "secret-key"
    assert "[tinypng]" in path.read_text()
    if os.name == "posix":
        assert os.stat(path).st_mode & 0o777 == 0o600
        assert os.stat(path.parent).st_mode & 0o777 == 0o700


def test_save_key_rejects_an_empty_key(tmp_path):
    with pytest.raises(ValueError):
        credentials.save_key("   ", str(tmp_path / "config.ini"))


@pytest.mark.parametrize(
    "content",
    [None, "not an ini", "[other]\nx = 1\n", "[tinypng]\napi_key = \n"],
)
def test_load_key_returns_none_for_unusable_files(tmp_path, content):
    path = tmp_path / "config.ini"
    if content is not None:
        path.write_text(content)

    assert credentials.load_key(str(path)) is None


def test_resolve_key_order(monkeypatch, tmp_path):
    path = tmp_path / "config.ini"
    credentials.save_key("from-config", str(path))
    monkeypatch.delenv(credentials.ENV_KEY, raising=False)

    assert credentials.resolve_key(None, str(path)) == "from-config"
    monkeypatch.setenv(credentials.ENV_KEY, "from-env")
    assert credentials.resolve_key(None, str(path)) == "from-env"
    assert credentials.resolve_key("explicit", str(path)) == "explicit"
    monkeypatch.setenv(credentials.ENV_KEY, "  ")
    assert credentials.resolve_key(None, str(path)) == "from-config"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions only")
def test_permission_warning(tmp_path):
    path = tmp_path / "config.ini"
    credentials.save_key("secret", str(path))
    assert credentials.config_permission_warning(str(path)) is None

    os.chmod(path, 0o644)
    warning = credentials.config_permission_warning(str(path))
    assert warning is not None
    assert "chmod 600" in warning


def test_permission_warning_is_quiet_for_missing_files(tmp_path):
    assert credentials.config_permission_warning(str(tmp_path / "nope.ini")) is None


def test_mask_key_never_shows_the_whole_key():
    assert credentials.mask_key("abcdefgh") == "****efgh"
    assert credentials.mask_key("ab") == "**"
