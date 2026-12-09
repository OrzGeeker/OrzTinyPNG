"""Shared test setup: never write into the repository working tree."""

from __future__ import annotations

import os

import pytest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture(autouse=True)
def isolate_cwd(tmp_path, monkeypatch):
    """Run every test in its own directory.

    Some CLI paths (``--state``, relative ``-o`` targets) resolve against the
    current directory; running them in ``tmp_path`` keeps the checkout clean.
    ``PYTHONPATH`` keeps ``python -m orztinypng`` importable from there.
    """
    monkeypatch.chdir(tmp_path)
    pythonpath = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH", os.pathsep.join(filter(None, [REPO_ROOT, pythonpath]))
    )
