"""Shared test setup.

Tests run in their own directory, with sockets and the real keychain blocked:
a test must never spend API quota or touch the developer's credentials.
Network tests are opt-in via ``@pytest.mark.network`` (see ``addopts``).
"""

from __future__ import annotations

import os
import socket

import pytest

from orztinypng import credentials

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

NETWORK_MESSAGE = (
    "tests must not touch the network: use the HTTP doubles in "
    "tests/test_tinypng.py, or mark the test with @pytest.mark.network"
)


def _blocked(*args, **kwargs):
    raise RuntimeError(NETWORK_MESSAGE)


@pytest.fixture(autouse=True)
def isolate_cwd(tmp_path, monkeypatch):
    """Run the test in ``tmp_path`` and keep the package importable from there."""
    monkeypatch.chdir(tmp_path)
    pythonpath = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join(filter(None, [REPO_ROOT, pythonpath]))
    )


@pytest.fixture(autouse=True)
def block_network(request, monkeypatch):
    """Make accidental API calls (and quota usage) impossible."""
    if request.node.get_closest_marker("network"):
        return
    monkeypatch.setattr(socket, "socket", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)


@pytest.fixture(autouse=True)
def no_real_keyring(monkeypatch):
    """Never touch the developer's real keychain during the test run.

    Tests that exercise the keychain install their own fake backend by patching
    ``credentials._load_keyring`` again.
    """
    monkeypatch.setattr(credentials, "_load_keyring", lambda: None)
