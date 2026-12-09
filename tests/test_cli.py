"""Unit tests for the CLI, using a fake client so no network/API key is needed."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading

import pytest
from builders import ai_png, png_bytes

from orztinypng import cli
from orztinypng.tinypng import (
    AccountError,
    ClientError,
    Output,
    ResizeSpec,
    Result,
    Source,
)


class FakeClient:
    """Writes ``size + delta`` bytes and records the options it received."""

    def __init__(self, delta=-100):
        self.delta = delta
        self.fail_times = {}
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
# formatting / argument parsing
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "size, expected",
    [(0, "0.00B"), (1023, "1023.00B"), (1024, "1.00KB"), (1536, "1.50KB"), (1024 ** 2, "1.00MB")],
)
def test_file_size_desc(size, expected):
    assert cli.file_size_desc(size) == expected


@pytest.mark.parametrize("delta, expected", [(-1536, "-1.50KB"), (0, "0.00B"), (1024, "+1.00KB")])
def test_delta_desc(delta, expected):
    assert cli.delta_desc(delta) == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("1920x1080", ResizeSpec("fit", 1920, 1080)),
        ("800X600", ResizeSpec("fit", 800, 600)),
        ("50%", ResizeSpec(percent=50)),
        ("fit:800x600", ResizeSpec("fit", 800, 600)),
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
        "fit",
        "fit:",
        "fit:800",
        "fit:0x10",
        "0%",
        "150%",
        "abc%",
        "scale:1x2",
        "nope:1x1",
    ],
)
def test_parse_resize_rejects(raw):
    with pytest.raises(cli.argparse.ArgumentTypeError):
        cli.parse_resize(raw)


# ----------------------------------------------------------------------
# compressing
# ----------------------------------------------------------------------
def test_single_file_in_place(fake, image, capsys):
    path = image(size=1000)

    assert cli.main([str(path), "-n", "1", "-j", "1"]) == 0

    out = capsys.readouterr().out
    assert "(1000.00B -> 900.00B)[-100.00B]" in out
    assert "完成:" not in out  # no summary for a single successful file
    assert path.stat().st_size == 900


def test_output_file_target(fake, image, tmp_path):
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


def test_output_directory_is_created_without_a_trailing_slash(fake, image, tmp_path):
    first = image("a.png", 1000)
    second = image("b.png", 500)

    # several inputs -> the target is a directory
    assert cli.main([str(first), str(second), "-o", str(tmp_path / "out"), "-n", "1"]) == 0
    assert (tmp_path / "out" / "a.png").exists()
    assert (tmp_path / "out" / "b.png").exists()

    # a directory input with a trailing separator behaves the same way
    assert (
        cli.main([str(tmp_path / "out"), "-o", str(tmp_path / "again") + os.sep, "-n", "1"])
        == 0
    )
    assert (tmp_path / "again" / "a.png").exists()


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


@pytest.mark.parametrize(
    "extra, expected",
    [([], 1), (["-n", "2"], 2), (["--deep"], None)],
)
def test_number_is_forwarded(fake, image, extra, expected):
    src = image(size=1000)

    assert cli.main([str(src)] + extra) == 0

    assert fake.calls[0]["number"] == expected


def test_multiple_paths_in_place(fake, image):
    first = image("a.png", 1000)
    second = image("b.jpg", 500)

    assert cli.main([str(first), str(second), "-n", "1"]) == 0

    assert names(fake) == ["a.png", "b.jpg"]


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


@pytest.mark.parametrize(
    "argv",
    [
        ["-n", "0"],
        ["-n", "abc"],
        ["--retry", "-1"],
        ["-r", "fit:800"],
        ["-r", "0%"],
        ["-r", "150%"],
    ],
)
def test_invalid_arguments_exit_with_2(fake, image, capsys, argv):
    with pytest.raises(SystemExit) as info:
        cli.main([str(image())] + argv)

    assert info.value.code == 2
    assert capsys.readouterr().err


@pytest.mark.parametrize(
    "spec, expected",
    [
        ("fit:800x600", ResizeSpec("fit", 800, 600)),
        ("1920x1080", ResizeSpec("fit", 1920, 1080)),
        ("scale:512", ResizeSpec("scale", width=512)),
        ("50%", ResizeSpec(percent=50)),
    ],
)
def test_resize_is_forwarded_and_printed(fake, image, capsys, spec, expected):
    src = image(size=1000)

    assert cli.main([str(src), "-r", spec, "-n", "1"]) == 0

    assert fake.calls[0]["resize"] == expected
    assert "[{}]".format(expected) in capsys.readouterr().out


# ----------------------------------------------------------------------
# help / summary / concurrency / retries
# ----------------------------------------------------------------------
def test_help_lists_every_option():
    completed = subprocess.run(
        [sys.executable, "-m", "orztinypng", "--help"],
        capture_output=True,
        encoding="utf-8",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
    )

    assert completed.returncode == 0
    assert "压缩 PNG/JPG/WebP 图片" in completed.stdout
    for option in (
        "--output",
        "--resize",
        "--init",
        "--config",
        "--force",
        "--app-key",
        "--number",
        "--deep",
        "--jobs",
        "--retry",
        "--dry-run",
        "--resume",
        "--state",
        "--strip",
        "--erase",
        "--clean",
        "--inspect",
        "-i",
        "-c",
        "--upgrade",
        "--check",
        "--yes",
    ):
        assert option in completed.stdout
    for group in ("常用选项", "配置", "去水印", "进阶选项"):
        assert group in completed.stdout
    assert "https://tinypng.com/developers" in completed.stdout


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])

    assert info.value.code == 0
    assert cli.__version__ in capsys.readouterr().out


def test_main_tolerates_streams_without_reconfigure(monkeypatch, fake, image):
    stream = io.StringIO()
    monkeypatch.setattr(sys, "stdout", stream)

    assert cli.main([str(image(size=1000)), "-n", "1"]) == 0

    assert "1000.00B" in stream.getvalue()


def test_summary_reports_sizes_savings_and_api_calls(fake, image, capsys):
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
    assert "完成: 6/6 张" in capsys.readouterr().out


def test_failure_does_not_stop_following_files(fake, image, capsys):
    first = image("a.png")
    second = image("b.png")
    fake.fail_times = {"a.png": 5}

    assert cli.main([str(first), str(second), "-n", "1", "-j", "1", "--retry", "0"]) == 1

    assert names(fake) == ["a.png", "b.png"]
    captured = capsys.readouterr()
    assert "❌" in captured.err and "boom" in captured.err
    assert "失败 1 张" in captured.out


@pytest.mark.parametrize(
    "fail_times, retry, calls, expected_rc",
    [
        (1, 1, 2, 0),  # a failed file is retried and succeeds
        (5, 2, 3, 1),  # one initial attempt plus two retries, then give up
    ],
)
def test_retry(fake, image, capsys, fail_times, retry, calls, expected_rc):
    src = image("a.png")
    fake.fail_times = {"a.png": fail_times}

    assert cli.main([str(src), "-n", "1", "--retry", str(retry)]) == expected_rc

    assert len(fake.calls) == calls


@pytest.mark.parametrize(
    "extra, expected_label",
    [(["-d"], ""), (["--dry-run", "-r", "50%"], "[50%]")],
)
def test_dry_run_makes_no_api_calls(fake, image, capsys, extra, expected_label):
    src = image(size=1000)
    out_dir = src.parent / "out"

    assert cli.main([str(src), "-o", str(out_dir) + os.sep] + extra) == 0

    assert fake.calls == []
    out = capsys.readouterr().out
    assert "未调用 API" in out
    assert str(out_dir / "photo.png") in out
    if expected_label:
        assert expected_label in out
    assert not out_dir.exists()


# ----------------------------------------------------------------------
# resume
# ----------------------------------------------------------------------
def test_resume_skips_finished_files_and_reprocesses_changed_ones(
    fake, image, tmp_path, capsys
):
    src = image(size=1000)
    state = tmp_path / "state.json"
    argv = [str(src), "-n", "1", "--resume", "--state", str(state)]

    assert cli.main(argv) == 0
    assert len(fake.calls) == 1
    entry = json.loads(state.read_text())[os.path.abspath(str(src))]
    assert entry["dst_size"] == 900

    capsys.readouterr()
    assert cli.main(argv) == 0
    assert len(fake.calls) == 1  # skipped
    captured = capsys.readouterr()
    assert "跳过: 上次已完成" in captured.out
    assert "跳过 1 张" in captured.out

    src.write_bytes(b"y" * 1200)  # the source changed since the last run
    assert cli.main(argv) == 0
    assert len(fake.calls) == 2


@pytest.mark.parametrize("use_output", [False, True])
def test_resume_state_file_location(fake, image, tmp_path, monkeypatch, use_output):
    monkeypatch.chdir(tmp_path)
    src = image(size=1000)
    argv = [str(src), "-n", "1", "--resume"]
    expected_dir = tmp_path
    if use_output:
        argv += ["-o", str(tmp_path / "out") + os.sep]
        expected_dir = tmp_path / "out"

    assert cli.main(argv) == 0

    assert (expected_dir / cli.DEFAULT_STATE_FILE).is_file()


@pytest.mark.parametrize("content", ["{not json", "[]", '"text"'])
def test_resume_ignores_an_invalid_state_file(fake, image, tmp_path, content):
    src = image()
    state = tmp_path / "state.json"
    state.write_text(content)

    assert cli.main([str(src), "-n", "1", "--resume", "--state", str(state)]) == 0

    assert len(fake.calls) == 1
    assert json.loads(state.read_text())


def test_os_errors_on_a_file_are_reported_and_the_run_continues(fake, image, capsys):
    broken = image("a.png")
    good = image("b.png")

    def boom(src, dst, number=None, resize=None):
        if os.path.basename(src) == "a.png":
            raise PermissionError("denied")
        return FakeClient.compress_file(fake, src, dst, number, resize)

    fake.compress_file = boom

    assert cli.main([str(broken), str(good), "-n", "1", "-j", "1"]) == 1

    assert "denied" in capsys.readouterr().err
    assert os.path.getsize(good) == 900


def test_labels_keep_the_global_numbering_with_resume(fake, image, tmp_path, capsys):
    first = image("a.png", 1000)
    second = image("b.png", 1000)
    state = tmp_path / "state.json"
    base = ["-n", "1", "--resume", "--state", str(state), "-j", "1"]
    out_dir = ["-o", str(tmp_path / "out") + os.sep]

    assert cli.main([str(first), str(second)] + out_dir + base) == 0
    capsys.readouterr()

    third = image("c.png", 1000)
    assert cli.main([str(first), str(second), str(third)] + out_dir + base) == 0

    out = capsys.readouterr().out
    assert "[1/3] {} (跳过".format(first) in out
    assert "[3/3] {}".format(third) in out


def test_output_directory_inside_the_source_is_not_compressed_again(fake, image, tmp_path):
    image("photos/a.png", 1000)
    out_dir = tmp_path / "photos" / "out"
    argv = [str(tmp_path / "photos"), "-o", str(out_dir), "-n", "1"]

    assert cli.main(argv) == 0
    assert len(fake.calls) == 1

    assert cli.main(argv) == 0
    assert len(fake.calls) == 2  # the compressed copy is not a new source


# ----------------------------------------------------------------------
# API key handling
# ----------------------------------------------------------------------
def test_init_saves_the_key_once_and_the_cli_uses_it(fake, image, tmp_path, capsys):
    config = tmp_path / "conf" / "config.ini"

    assert cli.main(["--init", "-k", "secret-key", "--config", str(config)]) == 0
    out = capsys.readouterr().out
    assert "已保存 API Key" in out
    assert "secret-key" not in out  # never echo the key
    assert "现在可以直接使用了" in out
    assert config.is_file()
    if os.name == "posix":
        assert os.stat(config).st_mode & 0o777 == 0o600

    assert cli.main([str(image()), "--config", str(config), "-n", "1"]) == 0
    assert fake.init_kwargs["config_path"] == str(config)
    assert len(fake.calls) == 1


def test_init_reads_the_key_from_stdin(monkeypatch, tmp_path, capsys):
    config = tmp_path / "config.ini"
    monkeypatch.setattr(sys, "stdin", io.StringIO("piped-key\n"))

    assert cli.main(["--init", "--config", str(config)]) == 0

    from orztinypng.credentials import load_key

    assert load_key(str(config)) == "piped-key"


def test_init_refuses_to_overwrite_without_force(tmp_path, capsys):
    config = tmp_path / "config.ini"

    assert cli.main(["--init", "-k", "first", "--config", str(config)]) == 0
    capsys.readouterr()

    assert cli.main(["--init", "-k", "second", "--config", str(config)]) == 2
    assert "已存在" in capsys.readouterr().err

    assert cli.main(["--init", "-k", "second", "--config", str(config), "--force"]) == 0
    from orztinypng.credentials import load_key

    assert load_key(str(config)) == "second"


def test_init_without_input_fails(monkeypatch, tmp_path, capsys):
    config = tmp_path / "config.ini"
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))

    assert cli.main(["--init", "--config", str(config)]) == 2

    assert "没有读到 API Key" in capsys.readouterr().err
    assert not config.exists()


def test_missing_key_prints_guidance_and_exits_2(image, monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.delenv("ORZTINYPNG_CONFIG", raising=False)

    assert cli.main([str(image()), "--config", str(tmp_path / "none.ini")]) == 2

    err = capsys.readouterr().err
    assert "https://tinypng.com/developers" in err
    assert "tiny --init" in err
    assert "TINIFY_API_KEY" in err
    assert "Dashboard" in err


def test_dry_run_needs_no_api_key(image, monkeypatch, tmp_path):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)

    assert cli.main([str(image()), "-d", "--config", str(tmp_path / "none.ini")]) == 0


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions only")
def test_world_readable_config_warns(fake, image, tmp_path, capsys):
    config = tmp_path / "config.ini"
    os.makedirs(config.parent, exist_ok=True)
    config.write_text("[tinypng]\napi_key = secret\n")
    os.chmod(config, 0o644)

    assert cli.main([str(image()), "--config", str(config), "-n", "1"]) == 0

    assert "权限过宽" in capsys.readouterr().err


# ----------------------------------------------------------------------
# keychain storage
# ----------------------------------------------------------------------
class FakeKeyring:
    def __init__(self):
        self.store = {}
        self.fail = False

    def _check(self):
        if self.fail:
            raise RuntimeError("keychain locked")

    def get_password(self, service, username):
        self._check()
        return self.store.get((service, username))

    def set_password(self, service, username, value):
        self._check()
        self.store[(service, username)] = value

    def delete_password(self, service, username):
        self._check()
        self.store.pop((service, username), None)


@pytest.fixture
def keychain(monkeypatch):
    from orztinypng import credentials

    backend = FakeKeyring()
    monkeypatch.setattr(credentials, "_load_keyring", lambda: backend)
    return backend


def test_init_prefers_the_keychain(keychain, fake, image, tmp_path, capsys):
    config = tmp_path / "config.ini"

    assert cli.main(["--init", "-k", "secret-key", "--config", str(config)]) == 0

    out = capsys.readouterr().out
    assert "系统钥匙串" in out
    assert "secret-key" not in out
    assert keychain.store[("orztinypng", "tinypng")] == "secret-key"
    assert not config.exists()  # nothing plaintext is written

    assert cli.main([str(image()), "--config", str(config), "-n", "1"]) == 0
    assert len(fake.calls) == 1


def test_init_moves_a_plaintext_key_into_the_keychain(keychain, tmp_path, capsys):
    from orztinypng import credentials

    config = tmp_path / "config.ini"
    credentials.save_key("old-plaintext", str(config))
    capsys.readouterr()

    assert cli.main(["--init", "-k", "new-key", "--config", str(config)]) == 0

    assert keychain.store[("orztinypng", "tinypng")] == "new-key"
    assert not config.exists()


def test_init_store_file_drops_the_keychain_entry(keychain, tmp_path, capsys):
    keychain.store[("orztinypng", "tinypng")] = "old"
    config = tmp_path / "config.ini"

    assert cli.main(["--init", "-k", "file-key", "--store", "file", "--config", str(config)]) == 0

    assert ("orztinypng", "tinypng") not in keychain.store
    assert config.read_text().find("file-key") >= 0


def test_init_store_keyring_without_backend_exits_2(tmp_path, capsys):
    config = tmp_path / "config.ini"

    assert cli.main(["--init", "-k", "key", "--store", "keyring", "--config", str(config)]) == 2

    assert "系统钥匙串不可用" in capsys.readouterr().err
    assert not config.exists()


def test_help_lists_the_store_option():
    completed = subprocess.run(
        [sys.executable, "-m", "orztinypng", "--help"],
        capture_output=True,
        encoding="utf-8",
        env=dict(os.environ, PYTHONIOENCODING="utf-8"),
    )

    assert "--store" in completed.stdout


def test_init_auto_falls_back_to_a_file_when_the_keychain_write_fails(
    keychain, tmp_path, capsys
):
    keychain.fail = True
    config = tmp_path / "config.ini"

    assert cli.main(["--init", "-k", "fallback-key", "--config", str(config)]) == 0

    captured = capsys.readouterr()
    assert "改为保存到配置文件" in captured.err  # warns instead of failing
    assert "fallback-key" in config.read_text()


def test_init_store_keyring_reports_a_platform_hint(keychain, tmp_path, capsys):
    keychain.fail = True
    config = tmp_path / "config.ini"

    assert cli.main(["--init", "-k", "key", "--store", "keyring", "--config", str(config)]) == 2

    assert "系统钥匙串不可用" in capsys.readouterr().err


def test_no_arguments_shows_help_and_key_guidance(image, monkeypatch, tmp_path, capsys):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)

    assert cli.main(["--config", str(tmp_path / "none.ini")]) == 2

    captured = capsys.readouterr()
    assert "用法:" in captured.out
    assert "tiny --init" in captured.err
    assert "https://tinypng.com/developers" in captured.err


def test_no_arguments_with_a_key_only_shows_help(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TINIFY_API_KEY", "configured")

    assert cli.main(["--config", str(tmp_path / "none.ini")]) == 2

    captured = capsys.readouterr()
    assert "用法:" in captured.out
    assert "首次使用" not in captured.err


@pytest.mark.parametrize("status, expected", [(401, "tiny --init --force"), (429, "免费额度")])
def test_account_errors_point_at_the_key_page(fake, image, capsys, status, expected):
    fake.compress_file = lambda *a, **k: (_ for _ in ()).throw(
        AccountError("API Key 无效或未授权", status)
    )

    assert cli.main([str(image("a.png")), "-n", "1", "--retry", "0"]) == 1

    err = capsys.readouterr().err
    assert "https://tinypng.com/developers" in err
    assert expected in err


# ----------------------------------------------------------------------
# watermark removal (local, no API key, no quota)
# ----------------------------------------------------------------------
def test_inspect_reports_provenance_without_touching_the_file(
    fake, tmp_path, capsys
):
    src = tmp_path / "ai.png"
    data = ai_png()
    src.write_bytes(data)

    assert cli.main([str(src), "--inspect"]) == 0

    out = capsys.readouterr().out
    assert "AI 溯源标记" in out
    assert "caBX(C2PA)" in out
    assert "tEXt:parameters" in out
    assert fake.calls == []
    assert src.read_bytes() == data


def test_inspect_reports_a_clean_file(fake, tmp_path, capsys):
    src = tmp_path / "photo.png"
    src.write_bytes(png_bytes())

    assert cli.main([str(src), "--inspect"]) == 0

    assert "未发现元数据" in capsys.readouterr().out


def test_inspect_reports_an_unreadable_file(fake, image, capsys):
    assert cli.main([str(image()), "--inspect"]) == 1

    assert "💥" in capsys.readouterr().err


def test_clean_needs_no_key_and_defaults_to_stripping_ai_metadata(
    fake, tmp_path, capsys
):
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())
    out_dir = tmp_path / "out"

    assert cli.main([str(src), "--clean", "-o", str(out_dir) + os.sep]) == 0

    cleaned = (out_dir / "ai.png").read_bytes()
    assert b"parameters" not in cleaned
    assert b"a nice day" in cleaned  # level ai keeps ordinary text
    assert fake.calls == []
    out = capsys.readouterr().out
    assert "清除 tEXt:parameters" in out
    assert "API 压缩" not in out


def test_clean_strip_all_copies_an_unchanged_file(monkeypatch, tmp_path, capsys):
    src = tmp_path / "photo.png"
    src.write_bytes(png_bytes())
    dst = tmp_path / "out" / "photo.png"
    monkeypatch.setattr(cli, "TinyPNG", lambda **kwargs: pytest.fail("no API"))

    assert cli.main([str(src), "--clean", "--strip", "all", "-o", str(dst)]) == 0

    assert dst.read_bytes() == src.read_bytes()


def test_clean_erases_a_visible_region(monkeypatch, tmp_path, capsys):
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (60, 40), (30, 90, 200))
    ImageDraw.Draw(image).rectangle((20, 10, 40, 30), fill=(250, 20, 20))
    src = tmp_path / "wm.png"
    image.save(src)
    out = tmp_path / "out" / "wm.png"
    monkeypatch.setattr(cli, "TinyPNG", lambda **kwargs: pytest.fail("no API"))

    argv = [str(src), "--clean", "--erase", "20,10,21,21", "-o", str(out)]
    assert cli.main(argv) == 0

    red = Image.open(out).convert("RGB").getpixel((30, 20))
    assert not (red[0] > 150 and red[1] < 120)
    assert "擦除 1 处" in capsys.readouterr().out


def test_erase_without_pillow_exits_with_a_helpful_message(
    monkeypatch, tmp_path, capsys
):
    monkeypatch.setattr(cli, "pillow_available", lambda: False)
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())

    assert cli.main([str(src), "--clean", "--erase", "1,1,2,1"]) == 2

    assert 'pip install "OrzTinyPNG[visible]"' in capsys.readouterr().err


def test_invalid_erase_region_exits_with_2(fake, image, capsys):
    with pytest.raises(SystemExit) as info:
        cli.main([str(image()), "--clean", "--erase", "1,2,3"])

    assert info.value.code == 2
    assert capsys.readouterr().err


def test_clean_dry_run_prints_the_plan(fake, tmp_path, capsys):
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())

    assert cli.main([str(src), "--clean", "-d"]) == 0

    out = capsys.readouterr().out
    assert "strip ai" in out
    assert "未调用 API" in out


def test_clean_failure_does_not_stop_following_files(fake, tmp_path, capsys):
    bad = tmp_path / "a.png"
    bad.write_bytes(b"not an image")
    good = tmp_path / "b.png"
    good.write_bytes(ai_png())

    assert cli.main([str(bad), str(good), "--clean", "-j", "1"]) == 1

    captured = capsys.readouterr()
    assert "a.png" in captured.err and "无法识别" in captured.err
    assert "b.png" in captured.out
    assert bad.read_bytes() == b"not an image"  # left untouched


def test_strip_is_applied_to_the_compressed_output(monkeypatch, tmp_path, capsys):
    compressed = ai_png()
    calls = []

    class Client:
        api_calls = 1

        def compress_file(self, src, dst, number=None, resize=None):
            calls.append(dst)
            with open(dst, "wb") as handle:
                handle.write(compressed)

    monkeypatch.setattr(cli, "TinyPNG", lambda **kwargs: Client())
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 100)

    assert cli.main([str(src), "-n", "1", "--strip", "ai"]) == 0

    data = src.read_bytes()
    assert b"parameters" not in data
    assert b"a nice day" in data
    assert calls == [str(src)]
    assert "清除 tEXt:parameters" in capsys.readouterr().out


def test_erase_happens_before_the_upload(monkeypatch, tmp_path, capsys):
    """Compressing an already erased image avoids a second lossy re-encode."""
    pytest.importorskip("PIL")
    from PIL import Image, ImageDraw

    image = Image.new("RGB", (60, 40), (30, 90, 200))
    ImageDraw.Draw(image).rectangle((20, 10, 40, 30), fill=(250, 20, 20))
    src = tmp_path / "wm.png"
    image.save(src)
    uploaded = {}

    class Client:
        api_calls = 1

        def compress_file(self, src_path, dst, number=None, resize=None):
            assert src_path.endswith(".png"), src_path
            with open(src_path, "rb") as handle:
                uploaded["data"] = handle.read()
            with open(dst, "wb") as handle:
                handle.write(uploaded["data"])

    monkeypatch.setattr(cli, "TinyPNG", lambda **kwargs: Client())

    assert cli.main([str(src), "-n", "1", "--erase", "20,10,21,21"]) == 0

    pixel = Image.open(io.BytesIO(uploaded["data"])).convert("RGB").getpixel((30, 20))
    assert not (pixel[0] > 150 and pixel[1] < 120)
    assert "擦除 1 处" in capsys.readouterr().out


def test_clean_warns_about_an_ignored_resize(fake, tmp_path, capsys):
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())

    assert cli.main([str(src), "--clean", "-r", "50%"]) == 0

    assert "忽略 -r" in capsys.readouterr().err


# ----------------------------------------------------------------------
# streamlined flow: aliases, quota awareness, safer destinations
# ----------------------------------------------------------------------
def test_short_aliases_for_inspect_and_clean(fake, tmp_path, capsys):
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())
    out = tmp_path / "out" / "ai.png"

    assert cli.main([str(src), "-i"]) == 0
    first = capsys.readouterr()
    assert "AI 溯源标记" in first.out

    assert cli.main([str(src), "-c", "-o", str(out)]) == 0
    assert b"parameters" not in out.read_bytes()
    assert "清除" in capsys.readouterr().out


@pytest.mark.parametrize(
    "extra, expected",
    [
        ([], "约 2 次"),
        (["-n", "3"], "约 6 次"),
        (["--deep"], "至少 2 次 (--deep)"),
        (["-c"], "不消耗"),
    ],
)
def test_dry_run_estimates_the_quota(fake, image, capsys, extra, expected):
    first = image("a.png", 1000)
    second = image("b.png", 500)

    assert cli.main([str(first), str(second), "-d"] + extra) == 0

    out = capsys.readouterr().out
    assert expected in out
    assert "未调用 API" in out


def test_format_change_is_rejected(fake, image, tmp_path, capsys):
    src = image("photo.png")

    with pytest.raises(SystemExit) as info:
        cli.main([str(src), "-o", str(tmp_path / "photo.jpg")])

    assert info.value.code == 2
    assert "不会转换格式" in capsys.readouterr().err
    assert fake.calls == []


def test_jpg_and_jpeg_are_the_same_format(fake, image, tmp_path):
    src = image("photo.jpg", 1000)
    dst = tmp_path / "out" / "photo.jpeg"

    assert cli.main([str(src), "-o", str(dst), "-n", "1"]) == 0

    assert dst.is_file()


def test_colliding_destinations_are_rejected(fake, image, tmp_path, capsys):
    first = image("a/photo.png", 1000)
    second = image("b/photo.png", 500)

    with pytest.raises(SystemExit) as info:
        cli.main([str(first), str(second), "-o", str(tmp_path / "out")])

    assert info.value.code == 2
    assert "同一个文件" in capsys.readouterr().err
    assert fake.calls == []


def test_summary_reports_the_monthly_quota(fake, image, capsys):
    fake.compression_count = 123

    assert cli.main([str(image("a.png", 1000)), str(image("b.png", 500))]) == 0

    assert "本月已用 123 次额度" in capsys.readouterr().out


def test_summary_reports_cleaning_totals(fake, tmp_path, capsys):
    first = tmp_path / "a.png"
    second = tmp_path / "b.png"
    first.write_bytes(ai_png())
    second.write_bytes(ai_png())

    assert cli.main([str(first), str(second), "-c"]) == 0

    assert "清理元数据 2 张" in capsys.readouterr().out


def test_first_run_prompts_for_the_key_and_continues(
    fake, image, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.delenv("ORZTINYPNG_CONFIG", raising=False)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli, "_prompt_api_key", lambda: "prompted-key")
    config = tmp_path / "config.ini"

    assert cli.main([str(image(size=1000)), "-n", "1", "--config", str(config)]) == 0

    assert cli.load_key(str(config)) == "prompted-key"
    captured = capsys.readouterr()
    assert "首次使用需要 TinyPNG API Key" in captured.out
    assert "已保存到" in captured.out


def test_first_run_prompt_can_be_abandoned(fake, image, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli, "_prompt_api_key", lambda: None)
    config = tmp_path / "config.ini"

    assert cli.main([str(image()), "--config", str(config)]) == 2

    assert "tiny --init" in capsys.readouterr().err
    assert not config.exists()


def test_clean_and_inspect_never_prompt(fake, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli, "_prompt_api_key", lambda: pytest.fail("prompted"))
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())

    assert cli.main([str(src), "-i"]) == 0
    assert cli.main([str(src), "-c"]) == 0


def test_non_interactive_first_run_keeps_the_guidance(
    image, monkeypatch, tmp_path, capsys
):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.setattr(cli, "_interactive", lambda: False)

    assert cli.main([str(image()), "--config", str(tmp_path / "none.ini")]) == 2

    assert "https://tinypng.com/developers" in capsys.readouterr().err


def test_duplicate_inputs_are_processed_once(fake, image):
    src = image(size=1000)

    assert cli.main([str(src), str(src), "-n", "1"]) == 0

    assert len(fake.calls) == 1


def test_clean_warns_about_the_ignored_compression_options(
    fake, tmp_path, capsys
):
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())

    assert cli.main([str(src), "-c", "-n", "2", "--deep", "-r", "50%"]) == 0

    assert "忽略 -r/--resize 和 -n/--deep" in capsys.readouterr().err


def test_quick_start_does_not_nag_about_a_key_for_local_commands(
    monkeypatch, capsys
):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.setattr(cli, "key_configured", lambda args: False)

    assert cli.main(["-c"]) == 2
    assert "首次使用" not in capsys.readouterr().err

    assert cli.main(["-i"]) == 2
    assert "首次使用" not in capsys.readouterr().err

    assert cli.main([]) == 2
    assert "首次使用" in capsys.readouterr().err


def test_local_clean_does_not_retry_deterministic_failures(
    fake, tmp_path, capsys
):
    bad = tmp_path / "a.png"
    bad.write_bytes(b"not an image")

    assert cli.main([str(bad), "-c", "--retry", "3"]) == 1

    captured = capsys.readouterr()
    assert "重试第" not in captured.err
    assert "无法识别" in captured.err


def test_first_run_prompt_explains_an_unavailable_keychain(
    image, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli, "_prompt_api_key", lambda: "prompted-key")

    argv = [
        str(image()),
        "--store",
        "keyring",
        "--config",
        str(tmp_path / "config.ini"),
    ]
    assert cli.main(argv) == 2

    assert "系统钥匙串不可用" in capsys.readouterr().err


def test_first_run_prompt_can_store_the_key_in_the_keychain(
    fake, image, tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    monkeypatch.setattr(cli, "_interactive", lambda: True)
    monkeypatch.setattr(cli, "_prompt_api_key", lambda: "prompted-key")
    monkeypatch.setattr(cli, "keyring_available", lambda: True)
    monkeypatch.setattr(cli, "save_keyring_key", lambda key: key == "prompted-key")
    monkeypatch.setattr(cli, "clear_file_key", lambda config=None: True)

    config = tmp_path / "config.ini"
    assert cli.main([str(image()), "--config", str(config)]) == 0

    assert not config.exists()  # never leave a plaintext copy behind
    assert "已保存到系统钥匙串" in capsys.readouterr().out


def test_missing_key_suggests_local_cleaning(image, tmp_path, capsys):
    assert cli.main([str(image()), "--strip", "--config", str(tmp_path / "x.ini")]) == 2

    assert "-c/--clean" in capsys.readouterr().err


def test_clean_dry_run_shows_the_erase_plan(fake, tmp_path, capsys):
    src = tmp_path / "ai.png"
    src.write_bytes(ai_png())

    assert cli.main([str(src), "-c", "--erase", "1,1,2,1", "-d"]) == 0

    out = capsys.readouterr().out
    assert "strip ai" in out and "erase 2x1+1+1" in out
    assert "不消耗" in out
    assert src.read_bytes() == ai_png()


def test_output_without_an_extension_is_a_directory(fake, image, tmp_path):
    src = image("photo.jpg", 1000)
    out = tmp_path / "out"

    assert cli.main([str(src), "-o", str(out), "-n", "1"]) == 0

    assert out.is_dir()
    assert (out / "photo.jpg").is_file()


def test_a_file_name_output_for_a_batch_is_rejected(fake, image, tmp_path, capsys):
    first = image("a.png", 1000)
    second = image("b.png", 500)

    with pytest.raises(SystemExit) as info:
        cli.main([str(first), str(second), "-o", str(tmp_path / "out.png")])

    assert info.value.code == 2
    assert "请给出目录" in capsys.readouterr().err
    assert fake.calls == []


# ----------------------------------------------------------------------
# self-upgrade
# ----------------------------------------------------------------------
def _install_method(monkeypatch, name="uv", command=("uv", "tool", "upgrade", "OrzTinyPNG"), note=""):
    method = cli.upgrade.InstallMethod(name, command, note)
    monkeypatch.setattr(cli.upgrade, "detect_install_method", lambda: method)
    return method


def test_upgrade_check_reports_a_newer_release(monkeypatch, capsys):
    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", lambda: "0.2.0")
    called = []
    monkeypatch.setattr(
        cli.upgrade, "run_upgrade", lambda method: called.append(method) or 0
    )
    _install_method(monkeypatch)

    assert cli.main(["--upgrade", "--check"]) == 0

    out = capsys.readouterr().out
    assert "当前版本: 0.1.0" in out
    assert "PyPI 最新: 0.2.0" in out
    assert "uv tool upgrade OrzTinyPNG" in out
    assert "未执行升级" in out
    assert called == []


def test_upgrade_says_when_already_current(monkeypatch, capsys):
    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.2.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", lambda: "0.2.0")

    assert cli.main(["--upgrade"]) == 0

    assert "已是最新版本" in capsys.readouterr().out


def test_upgrade_yes_runs_the_installer(monkeypatch, capsys):
    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", lambda: "0.2.0")
    called = []
    monkeypatch.setattr(
        cli.upgrade, "run_upgrade", lambda method: called.append(method) or 0
    )
    method = _install_method(monkeypatch)

    assert cli.main(["-U", "--yes"]) == 0

    assert called == [method]
    assert "升级完成" in capsys.readouterr().out


def test_upgrade_non_interactive_needs_yes(monkeypatch, capsys):
    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", lambda: "0.2.0")
    monkeypatch.setattr(cli, "_interactive", lambda: False)
    called = []
    monkeypatch.setattr(
        cli.upgrade, "run_upgrade", lambda method: called.append(method) or 0
    )
    _install_method(monkeypatch)

    assert cli.main(["--upgrade"]) == 2

    assert "--yes" in capsys.readouterr().err
    assert called == []


def test_upgrade_explains_an_environment_it_cannot_update(monkeypatch, capsys):
    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", lambda: "0.2.0")
    _install_method(
        monkeypatch,
        name="editable",
        command=None,
        note="请在仓库里 git pull 后重新安装",
    )

    assert cli.main(["--upgrade"]) == 2

    err = capsys.readouterr().err
    assert "不能自动升级" in err
    assert "git pull" in err


def test_upgrade_reports_an_offline_pypi(monkeypatch, capsys):
    def fail():
        raise cli.upgrade.UpgradeError("无法查询 PyPI: offline")

    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", fail)

    assert cli.main(["--upgrade"]) == 1

    err = capsys.readouterr().err
    assert "无法查询 PyPI" in err
    assert "pip install --upgrade OrzTinyPNG" in err


def test_upgrade_reports_a_failing_installer(monkeypatch, capsys):
    monkeypatch.setattr(cli.upgrade, "installed_version", lambda: "0.1.0")
    monkeypatch.setattr(cli.upgrade, "fetch_latest", lambda: "0.2.0")

    def fail(method):
        raise cli.upgrade.UpgradeError("boom")

    monkeypatch.setattr(cli.upgrade, "run_upgrade", fail)
    _install_method(monkeypatch)

    assert cli.main(["--upgrade", "--yes"]) == 1

    assert "pip install --upgrade OrzTinyPNG" not in capsys.readouterr().err


@pytest.mark.parametrize("argv", [["--yes"], ["--check"]])
def test_upgrade_only_flags_require_upgrade(monkeypatch, capsys, argv):
    with pytest.raises(SystemExit) as info:
        cli.main(argv)

    assert info.value.code == 2
    assert "--upgrade" in capsys.readouterr().err
