"""Shared test setup.

* Every test runs in its own directory, so relative paths (``--state``,
  ``-o``) can never write into the checkout.
* Any attempt to open a real socket fails loudly: the unit tests use HTTP
  doubles, and a real API call spends the user's compression quota, so no test
  may reach the network by accident.
* The system keychain is disabled too: tests that need it install a fake
  backend, so a test run can never read or modify the developer's keychain. Tests marked with ``@pytest.mark.network`` opt out
  and are excluded from the default run (see ``addopts`` in pyproject.toml).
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
