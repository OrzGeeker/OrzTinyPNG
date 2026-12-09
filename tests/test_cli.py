"""Unit tests for the CLI, using a fake client so no network/API key is needed."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading

import pytest

from orztinypng import cli
from orztinypng.tinypng import ClientError, Output, ResizeSpec, Result, Source


class FakeClient:
    """Writes ``size + delta`` bytes and records the options it received."""

    def __init__(self, delta=-100, fail_times=None):
        self.delta = delta
        self.fail_times = dict(fail_times or {})
        self.calls = []
        self.init_kwargs = {}
        self.api_calls = 0
        self._lock = threading.Lock()

    def compress_file(self, src, dst, number=None, resize=None):
        with self._lock:
            self.calls.append(
                {"src": src, "dst": dst, "number": number, "resize": resize}
            )
            self.api_calls += 1
        name = os.path.basename(src)
        remaining = self.fail_times.get(name, 0)
        if remaining:
            self.fail_times[name] = remaining - 1
            raise ClientError("boom")
        base = os.path.getsize(dst) if os.path.exists(dst) else os.path.getsize(src)
        size = 42 if resize is not None else max(0, base + self.delta)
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


def names(client):
    return [os.path.basename(call["src"]) for call in client.calls]


# ----------------------------------------------------------------------
# formatting helpers
# ----------------------------------------------------------------------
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


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1920x1080", ResizeSpec("fit", 1920, 1080)),
        ("800X600", ResizeSpec("fit", 800, 600)),
        ("50%", ResizeSpec(percent=50)),
        (" 100 % ", ResizeSpec(percent=100)),
        ("fit:800x600", ResizeSpec("fit", 800, 600)),
        ("COVER:10x20", ResizeSpec("cover", 10, 20)),
        ("thumb:1x2", ResizeSpec("thumb", 1, 2)),
        ("scale:800", ResizeSpec("scale", width=800)),
        ("scale:x600", ResizeSpec("scale", height=600)),
    ],
)
def test_parse_resize_accepts(raw, expected):
    assert cli.parse_resize(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "1920",
        "1920x",
        "x1080",
        "0%",
        "150%",
        "abc%",
        "fit",
        "fit:800",
        "fit:800x",
        "fit:x600",
        "fit:0x600",
        "fit:axb",
        "scale:800x600",
        "scale:0",
        "nope:800x600",
    ],
)
def test_parse_resize_rejects(raw):
    with pytest.raises(cli.argparse.ArgumentTypeError):
        cli.parse_resize(raw)


# ----------------------------------------------------------------------
# basic runs
# ----------------------------------------------------------------------
def test_single_file_in_place(fake, image, capsys):
    path = image(size=1000)

    assert cli.main([str(path), "-n", "1", "-j", "1"]) == 0

    out = capsys.readouterr().out
    assert str(path) in out
    assert "(1000.00B -> 900.00B)[-100.00B]" in out
    assert "完成:" not in out  # no summary for a single successful file
    assert path.stat().st_size == 900
    assert len(fake.calls) == 1


def test_output_file(fake, image, tmp_path):
    src = image(size=1000)

    assert cli.main([str(src), "-o", str(tmp_path / "out" / "compressed.png")]) == 0

    assert src.stat().st_size == 1000
    assert (tmp_path / "out" / "compressed.png").stat().st_size == 900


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

    assert fake.calls[0]["number"] == 2


def test_number_defaults_to_repeat_until_stable(fake, image):
    src = image(size=1000)

    assert cli.main([str(src)]) == 0

    assert fake.calls[0]["number"] is None


def test_multiple_paths(fake, image):
    first = image("a.png", 1000)
    second = image("b.jpg", 500)

    assert cli.main([str(first), str(second), "-n", "1"]) == 0

    assert names(fake) == ["a.png", "b.jpg"]


def test_multiple_paths_create_the_output_directory(fake, image, tmp_path):
    """No trailing separator is needed: >1 image means the target is a directory."""
    first = image("a.png")
    second = image("b.png")
    out_dir = tmp_path / "out"

    assert cli.main([str(first), str(second), "-o", str(out_dir), "-n", "1"]) == 0

    assert (out_dir / "a.png").exists()
    assert (out_dir / "b.png").exists()


def test_directory_input_creates_the_output_directory(fake, image, tmp_path):
    image("photos/a.png")
    out_dir = tmp_path / "out"

    assert cli.main([str(tmp_path / "photos"), "-o", str(out_dir), "-n", "1"]) == 0

    assert (out_dir / "a.png").exists()


def test_existing_file_output_is_rejected(fake, image, tmp_path, capsys):
    first = image("a.png")
    second = image("b.png")
    existing = tmp_path / "single.png"
    existing.write_bytes(b"keep me")

    with pytest.raises(SystemExit) as info:
        cli.main([str(first), str(second), "-o", str(existing)])

    assert info.value.code == 2
    assert "已存在的文件" in capsys.readouterr().err
    assert existing.read_bytes() == b"keep me"


def test_directory_is_walked_recursively_and_filtered(fake, image, tmp_path):
    image("a.png")
    image("b.JPG")
    image("c.webp")
    image("notes.txt")
    image("sub/deep/e.jpeg")

    assert cli.main([str(tmp_path), "-n", "1"]) == 0

    assert sorted(names(fake)) == ["a.png", "b.JPG", "c.webp", "e.jpeg"]


def test_directory_without_images_is_not_an_error(fake, tmp_path, capsys):
    (tmp_path / "notes.txt").write_text("hello")

    assert cli.main([str(tmp_path)]) == 0

    assert fake.calls == []
    assert "没有可压缩的图片" in capsys.readouterr().err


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


def test_invalid_resize_is_rejected(fake, image, capsys):
    src = image()

    with pytest.raises(SystemExit) as info:
        cli.main([str(src), "--resize", "fit:800"])

    assert info.value.code == 2
    assert "需要宽和高" in capsys.readouterr().err


def test_resize_is_forwarded_and_printed(fake, image, capsys):
    src = image(size=1000)

    assert cli.main([str(src), "-r", "fit:800x600", "-n", "1"]) == 0

    assert fake.calls[0]["resize"] == ResizeSpec("fit", 800, 600)
    assert "[fit:800x600]" in capsys.readouterr().out
    assert src.stat().st_size == 42


def test_help_lists_every_option(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--help"])

    assert info.value.code == 0
    out = capsys.readouterr().out
    for option in (
        "--output",
        "--number",
        "--resize",
        "--jobs",
        "--retry",
        "--dry-run",
        "--resume",
        "--state",
        "--app-key",
    ):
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


def test_main_tolerates_streams_without_reconfigure(monkeypatch, fake, image):
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)
    src = image(size=1000)

    assert cli.main([str(src), "-n", "1"]) == 0

    assert "1000.00B" in stream.getvalue()


def test_directory_target_accepts_forward_slash(tmp_path):
    assert cli.is_directory_target(str(tmp_path / "out") + "/") is True
    assert cli.is_directory_target(str(tmp_path)) is True
    assert cli.is_directory_target(str(tmp_path / "out.png")) is False


def test_output_with_forward_slash_on_any_platform(monkeypatch, fake, image, tmp_path):
    src = image(size=1000)
    out_dir = tmp_path / "slashy"

    assert cli.main([str(src), "-o", str(out_dir) + "/"]) == 0

    assert (out_dir / "photo.png").stat().st_size == 900


# ----------------------------------------------------------------------
# summary / concurrency / retry
# ----------------------------------------------------------------------
def test_summary_reports_sizes_and_savings(fake, image, capsys):
    first = image("a.png", 1000)
    second = image("b.png", 500)

    assert cli.main([str(first), str(second), "-n", "1", "-j", "1"]) == 0

    out = capsys.readouterr().out
    assert "完成: 2/2 张" in out
    assert "1.46KB -> 1.27KB" in out
    assert "节省" in out and "%" in out
    assert "API 压缩 2 次" in out


def test_concurrent_run_processes_every_file(fake, image, capsys):
    paths = [image("img{}.png".format(i), 1000) for i in range(6)]

    assert cli.main([str(p) for p in paths] + ["-n", "1", "-j", "4"]) == 0

    assert sorted(names(fake)) == ["img{}.png".format(i) for i in range(6)]
    out = capsys.readouterr().out
    assert "完成: 6/6 张" in out
    assert all(p.stat().st_size == 900 for p in paths)


def test_failure_does_not_stop_following_files(fake, image, capsys):
    first = image("a.png")
    second = image("b.png")
    fake.fail_times = {"a.png": 5}

    assert cli.main([str(first), str(second), "-n", "1", "-j", "1", "--retry", "0"]) == 1

    assert names(fake) == ["a.png", "b.png"]
    captured = capsys.readouterr()
    assert "❌" in captured.err and "boom" in captured.err
    assert "完成: 1/2 张" in captured.out
    assert "失败 1 张" in captured.out


def test_retry_recovers_failed_files(fake, image, capsys):
    src = image("a.png")
    fake.fail_times = {"a.png": 1}

    assert cli.main([str(src), "-n", "1", "--retry", "1"]) == 0

    assert len(fake.calls) == 2
    assert "重试第 1/1 轮" in capsys.readouterr().err
    assert src.stat().st_size == 900


def test_retry_gives_up_after_the_configured_attempts(fake, image, capsys):
    src = image("a.png")
    fake.fail_times = {"a.png": 5}

    assert cli.main([str(src), "-n", "1", "--retry", "2"]) == 1

    assert len(fake.calls) == 3
    assert "失败 1 张" in capsys.readouterr().out


# ----------------------------------------------------------------------
# dry run
# ----------------------------------------------------------------------
def test_dry_run_makes_no_api_calls(fake, image, tmp_path, capsys):
    src = image(size=1000)
    out_dir = tmp_path / "out"

    assert cli.main([str(src), "-o", str(out_dir) + os.sep, "--dry-run"]) == 0

    assert fake.calls == []
    out = capsys.readouterr().out
    assert str(out_dir / "photo.png") in out
    assert "待处理 1 张" in out
    assert "未调用 API" in out
    assert not out_dir.exists()


def test_dry_run_mentions_resize(fake, image, capsys):
    src = image()

    assert cli.main([str(src), "--dry-run", "-r", "scale:512"]) == 0

    assert "[scale:512]" in capsys.readouterr().out
    assert fake.calls == []


# ----------------------------------------------------------------------
# resume
# ----------------------------------------------------------------------
def test_resume_skips_already_processed_files(fake, image, tmp_path, capsys):
    src = image(size=1000)
    state = tmp_path / "state.json"
    argv = [str(src), "-n", "1", "--resume", "--state", str(state)]

    assert cli.main(argv) == 0
    assert len(fake.calls) == 1
    entry = json.loads(state.read_text())[os.path.abspath(str(src))]
    assert entry["dst_size"] == 900

    capsys.readouterr()
    assert cli.main(argv) == 0

    assert len(fake.calls) == 1  # nothing new
    captured = capsys.readouterr()
    assert "跳过: 上次已完成" in captured.out
    assert "跳过 1 张" in captured.out


def test_resume_reprocesses_changed_files(fake, image, tmp_path):
    src = image(size=1000)
    state = tmp_path / "state.json"
    argv = [str(src), "-n", "1", "--resume", "--state", str(state)]

    assert cli.main(argv) == 0
    src.write_bytes(b"y" * 1200)  # the source changed since the last run
    assert cli.main(argv) == 0

    assert len(fake.calls) == 2


def test_resume_ignores_corrupt_state_file(fake, image, tmp_path):
    src = image()
    state = tmp_path / "state.json"
    state.write_text("{not json")

    assert cli.main([str(src), "-n", "1", "--resume", "--state", str(state)]) == 0

    assert len(fake.calls) == 1
    assert json.loads(state.read_text())


def test_output_directory_inside_source_is_not_compressed_again(fake, image, tmp_path):
    src_dir = tmp_path / "photos"
    image("photos/a.png", 1000)
    out_dir = src_dir / "out"

    argv = [str(src_dir), "-o", str(out_dir) + os.sep, "-n", "1"]
    assert cli.main(argv) == 0
    assert len(fake.calls) == 1
    assert (out_dir / "a.png").exists()

    # the compressed copy must not be picked up as a new source
    assert cli.main(argv) == 0
    assert len(fake.calls) == 2


def test_labels_keep_the_global_numbering_with_resume(fake, image, tmp_path, capsys):
    first = image("a.png", 1000)
    second = image("b.png", 1000)
    state = tmp_path / "state.json"
    base = ["-o", str(tmp_path / "out") + os.sep, "-n", "1", "--resume", "--state", str(state), "-j", "1"]

    assert cli.main([str(first), str(second)] + base) == 0
    capsys.readouterr()

    third = image("c.png", 1000)
    assert cli.main([str(first), str(second), str(third)] + base) == 0

    out = capsys.readouterr().out
    assert "[1/3] {} (跳过".format(first) in out
    assert "[3/3] {}".format(third) in out


def test_resume_defaults_the_state_file_next_to_the_output(
    fake, image, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    src = image(size=1000)
    out_dir = tmp_path / "out"

    assert cli.main([str(src), "-o", str(out_dir) + os.sep, "-n", "1", "--resume"]) == 0

    assert (out_dir / cli.DEFAULT_STATE_FILE).is_file()


def test_resume_defaults_the_state_file_in_the_cwd(fake, image, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = image(size=1000)

    assert cli.main([str(src), "-n", "1", "--resume"]) == 0

    assert (tmp_path / cli.DEFAULT_STATE_FILE).is_file()


def test_dry_run_short_flag(fake, image, capsys):
    src = image()

    assert cli.main([str(src), "-d"]) == 0

    assert fake.calls == []
    assert "dry-run" in capsys.readouterr().out


def test_percent_resize_prints_the_percentage(fake, image, capsys):
    src = image(size=1000)

    assert cli.main([str(src), "-r", "50%", "-n", "1"]) == 0

    assert fake.calls[0]["resize"] == ResizeSpec(percent=50)
    assert "[50%]" in capsys.readouterr().out
