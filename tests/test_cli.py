"""Unit tests for the CLI, using a fake client so no network/API key is needed."""

from __future__ import annotations

import io
import os
import subprocess
import sys

import pytest

from orztinypng import cli
from orztinypng.tinypng import ClientError, Result, Source, Output


class FakeClient:
    """Writes ``size + delta`` bytes, recording how often and with which options."""

    def __init__(self, delta=-100, errors=None):
        self.delta = delta
        self.errors = errors or {}
        self.calls = []
        self.init_kwargs = {}

    def compress_file(self, src, dst, number=None):
        self.calls.append((src, dst, number))
        for key, error in self.errors.items():
            if key in (src, os.path.basename(src)):
                raise error
        base = os.path.getsize(dst) if os.path.exists(dst) else os.path.getsize(src)
        size = max(0, base + self.delta)
        parent = os.path.dirname(dst)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(dst, "wb") as handle:
            handle.write(b"x" * size)
        return Result(
            input=Source(size=base, type="image/png"),
            output=Output(
                size=size,
                type="image/png",
                width=1,
                height=1,
                ratio=1.0,
                url="https://api.tinify.com/output/x.png",
            ),
        )


@pytest.fixture
def fake(monkeypatch):
    client = FakeClient()

    def factory(**kwargs):
        client.init_kwargs.update(kwargs)
        return client

    monkeypatch.setattr(cli, "TinyPNG", factory)
    return client


@pytest.fixture
def image(tmp_path):
    def make(name="photo.png", size=1000):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    return make


@pytest.mark.parametrize(
    "size, expected",
    [
        (0, "0.00B"),
        (1, "1.00B"),
        (1023, "1023.00B"),
        (1024, "1.00KB"),
        (1536, "1.50KB"),
        (1024 ** 2, "1.00MB"),
        (1234567, "1.18MB"),
    ],
)
def test_file_size_desc(size, expected):
    assert cli.file_size_desc(size) == expected


@pytest.mark.parametrize(
    "delta, expected",
    [(-1536, "-1.50KB"), (0, "0.00B"), (1024, "+1.00KB")],
)
def test_delta_desc(delta, expected):
    assert cli.delta_desc(delta) == expected


def test_single_file_in_place(fake, image, capsys):
    path = image(size=1000)

    assert cli.main([str(path), "-n", "1"]) == 0

    out = capsys.readouterr().out
    assert str(path) in out
    assert "(1000.00B -> 900.00B)[-100.00B]" in out
    assert path.stat().st_size == 900
    assert len(fake.calls) == 1


def test_output_file(fake, image, tmp_path, capsys):
    src = image(size=1000)
    dst = tmp_path / "out" / "compressed.png"

    assert cli.main([str(src), "-o", str(dst)]) == 0

    assert src.stat().st_size == 1000
    assert dst.stat().st_size == 900


def test_output_existing_directory(fake, image, tmp_path):
    src = image(size=1000)
    out_dir = tmp_path / "out"
    out_dir.mkdir()

    assert cli.main([str(src), "-o", str(out_dir)]) == 0

    assert (out_dir / "photo.png").stat().st_size == 900
    assert src.stat().st_size == 1000


def test_output_directory_with_trailing_separator(fake, image, tmp_path):
    src = image(size=1000)
    out_dir = tmp_path / "created" / "out"

    assert cli.main([str(src), "-o", str(out_dir) + os.sep]) == 0

    assert (out_dir / "photo.png").stat().st_size == 900


def test_number_option_is_forwarded(fake, image):
    src = image(size=1000)

    assert cli.main([str(src), "-n", "2"]) == 0

    assert fake.calls == [(str(src), str(src), 2)]


def test_number_defaults_to_repeat_until_stable(fake, image):
    src = image(size=1000)

    assert cli.main([str(src)]) == 0

    assert fake.calls == [(str(src), str(src), None)]


def test_multiple_paths(fake, image):
    first = image("a.png", 1000)
    second = image("b.jpg", 500)

    assert cli.main([str(first), str(second), "-n", "1"]) == 0

    assert [os.path.basename(call[0]) for call in fake.calls] == ["a.png", "b.jpg"]


def test_multiple_paths_require_directory_output(fake, image, tmp_path, capsys):
    first = image("a.png")
    second = image("b.png")

    with pytest.raises(SystemExit) as info:
        cli.main([str(first), str(second), "-o", str(tmp_path / "single.png")])

    assert info.value.code == 2
    assert "必须是一个目录" in capsys.readouterr().err


def test_directory_is_walked_recursively_and_filtered(fake, image, tmp_path):
    image("a.png")
    image("b.JPG")
    image("c.webp")
    image("notes.txt")
    image("sub/deep/e.jpeg")

    assert cli.main([str(tmp_path), "-n", "1"]) == 0

    names = sorted(os.path.basename(call[0]) for call in fake.calls)
    assert names == ["a.png", "b.JPG", "c.webp", "e.jpeg"]


def test_directory_without_images_is_not_an_error(fake, tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("hello")

    assert cli.main([str(tmp_path)]) == 0

    assert fake.calls == []
    assert "没有可压缩的图片" in capsys.readouterr().err


def test_failure_does_not_stop_following_files(fake, image, capsys):
    first = image("a.png")
    second = image("b.png")
    fake.errors = {"a.png": ClientError("boom")}

    assert cli.main([str(first), str(second), "-n", "1"]) == 1

    assert [os.path.basename(call[0]) for call in fake.calls] == ["a.png", "b.png"]
    captured = capsys.readouterr()
    assert "❌" in captured.err and "boom" in captured.err
    assert "完成: 1/2 张图片压缩成功" in captured.out


def test_missing_path_exits_non_zero(fake, tmp_path, capsys):
    assert cli.main([str(tmp_path / "nope.png")]) == 1

    assert "路径不存在" in capsys.readouterr().err
    assert fake.calls == []


def test_app_key_is_forwarded(fake, image):
    src = image()

    assert cli.main([str(src), "-n", "1", "-k", "my-key"]) == 0
    assert fake.init_kwargs["app_key"] == "my-key"

    assert cli.main([str(src), "-n", "1", "--app_key", "underscore-key"]) == 0
    assert fake.init_kwargs["app_key"] == "underscore-key"


def test_invalid_number_is_rejected(fake, image, capsys):
    src = image()

    with pytest.raises(SystemExit) as info:
        cli.main([str(src), "-n", "0"])

    assert info.value.code == 2
    assert "必须是正整数" in capsys.readouterr().err


def test_help_lists_every_option(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--help"])

    assert info.value.code == 0
    out = capsys.readouterr().out
    for option in ("--output", "--number", "--app-key"):
        assert option in out


def test_module_entry_point_prints_help():
    completed = subprocess.run(
        [sys.executable, "-m", "orztinypng", "--help"],
        capture_output=True,
        encoding="utf-8",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
    )

    assert completed.returncode == 0
    assert "使用 TinyPNG API 压缩" in completed.stdout


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])

    assert info.value.code == 0
    assert cli.__version__ in capsys.readouterr().out


def test_directory_target_accepts_forward_slash(tmp_path):
    assert cli.is_directory_target(str(tmp_path / "out") + "/") is True
    assert cli.is_directory_target(str(tmp_path)) is True
    assert cli.is_directory_target(str(tmp_path / "out.png")) is False


def test_output_with_forward_slash_on_any_platform(monkeypatch, fake, image, tmp_path):
    src = image(size=1000)
    out_dir = tmp_path / "slashy"

    assert cli.main([str(src), "-o", str(out_dir) + "/"]) == 0

    assert (out_dir / "photo.png").stat().st_size == 900


def test_main_tolerates_streams_without_reconfigure(monkeypatch, fake, image):
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)
    src = image(size=1000)

    assert cli.main([str(src), "-n", "1"]) == 0

    assert "1000.00B" in stream.getvalue()
