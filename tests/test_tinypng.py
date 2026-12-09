"""Unit tests for the TinyPNG client (all HTTP traffic is faked)."""

from __future__ import annotations

import json
import os
import socket
import urllib.error

import pytest

from orztinypng import tinypng
from orztinypng.credentials import save_key
from orztinypng.tinypng import (
    API_HOST,
    AccountError,
    ClientError,
    ConnectionError,
    MissingAPIKeyError,
    ResizeSpec,
    ServerError,
    TinyPNG,
)

SHRINK_PAYLOAD = {
    "input": {"size": 1000, "type": "image/png"},
    "output": {
        "size": 400,
        "type": "image/png",
        "width": 100,
        "height": 50,
        "ratio": 0.4,
        "url": "https://api.tinify.com/output/abc.png",
    },
}


class FakeResponse:
    def __init__(self, status=200, payload=b"", headers=None):
        self.status = status
        self._payload = payload
        self.headers = headers or {}

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class Recorder:
    """Records requests and replays a scripted list of responses."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.requests = []

    def __call__(self, request, timeout=None):
        self.requests.append(request)
        assert self.responses, "unexpected extra request to {}".format(request.full_url)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def last(self):
        return self.requests[-1]


class FakeReadable:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def close(self):
        pass


def install(monkeypatch, recorder):
    monkeypatch.setattr(tinypng.urllib.request, "urlopen", recorder)
    return recorder


def payload(input_size, output_size, width=10, height=10):
    return json.dumps(
        {
            "input": {"size": input_size, "type": "image/png"},
            "output": {
                "size": output_size,
                "type": "image/png",
                "width": width,
                "height": height,
                "ratio": 0.5,
                "url": "https://api.tinify.com/output/x.png",
            },
        }
    ).encode()


def shrink(input_size=1000, output_size=400):
    return FakeResponse(201, payload(input_size, output_size), {"Compression-Count": "12"})


def image_bytes(data):
    return FakeResponse(200, data)


def http_error(code, body=b'{"error": "BadRequest", "message": "boom"}'):
    return urllib.error.HTTPError(
        "{}/shrink".format(API_HOST), code, "error", None, FakeReadable(body)
    )


def test_compress_data_posts_the_image_and_tracks_the_quota(monkeypatch):
    recorder = install(monkeypatch, Recorder(shrink()))
    client = TinyPNG(app_key="key123")

    result = client.compress_data(b"raw-image-bytes")

    assert (result.input.size, result.output.size, result.delta) == (1000, 400, -600)
    assert client.api_calls == 1
    assert client.compression_count == 12

    request = recorder.last
    assert request.full_url == API_HOST + "/shrink"
    assert request.get_method() == "POST"
    assert request.data == b"raw-image-bytes"
    assert request.get_header("Content-type") == "application/octet-stream"
    assert request.get_header("Authorization").startswith("Basic ")


def test_compress_url_sends_the_source_json(monkeypatch):
    recorder = install(monkeypatch, Recorder(shrink()))

    TinyPNG(app_key="key123").compress_url("https://example.com/a.png")

    assert json.loads(recorder.last.data.decode()) == {
        "source": {"url": "https://example.com/a.png"}
    }
    assert recorder.last.get_header("Content-type") == "application/json"


def test_download_returns_the_bytes(monkeypatch):
    install(monkeypatch, Recorder(image_bytes(b"\x89PNG-compressed")))

    assert TinyPNG(app_key="key").download("https://api.tinify.com/output/x.png") == (
        b"\x89PNG-compressed"
    )


def test_resize_sends_the_resize_payload(monkeypatch):
    recorder = install(monkeypatch, Recorder(image_bytes(b"resized")))

    out = TinyPNG(app_key="key").resize(
        "https://api.tinify.com/output/x.png", method="scale", width=50
    )

    assert out == b"resized"
    # the API rejects null dimensions, so missing ones must be omitted
    assert json.loads(recorder.last.data.decode()) == {
        "resize": {"method": "scale", "width": 50}
    }


def test_transient_server_errors_are_retried(monkeypatch):
    sleeps = []
    monkeypatch.setattr(tinypng.time, "sleep", sleeps.append)
    recorder = install(monkeypatch, Recorder(http_error(503, b"down"), shrink()))

    result = TinyPNG(app_key="key", retries=1).compress_data(b"x")

    assert result.output.size == 400
    assert len(recorder.requests) == 2
    assert sleeps == [1]


def test_retries_are_exhausted_with_backoff(monkeypatch):
    sleeps = []
    monkeypatch.setattr(tinypng.time, "sleep", sleeps.append)
    recorder = install(
        monkeypatch, Recorder(http_error(429), http_error(429), http_error(429))
    )

    with pytest.raises(AccountError):
        TinyPNG(app_key="key", retries=2).compress_data(b"x")

    assert len(recorder.requests) == 3
    assert sleeps == [1, 2]


@pytest.mark.parametrize(
    "status, expected",
    [(401, AccountError), (415, ClientError)],
)
def test_client_side_errors_are_not_retried(monkeypatch, status, expected):
    recorder = install(monkeypatch, Recorder(http_error(status, b'{"message": "nope"}')))

    with pytest.raises(expected) as info:
        TinyPNG(app_key="key", retries=2).compress_data(b"x")

    assert info.value.status == status
    assert "nope" in str(info.value)
    assert len(recorder.requests) == 1


def test_network_errors_are_retried_then_reported(monkeypatch):
    reason = urllib.error.URLError("timed out")
    recorder = install(monkeypatch, Recorder(reason, reason))
    monkeypatch.setattr(tinypng.time, "sleep", lambda _seconds: None)

    with pytest.raises(ConnectionError) as info:
        TinyPNG(app_key="key", retries=1).compress_data(b"x")

    assert len(recorder.requests) == 2
    assert "timed out" in str(info.value)


def test_malformed_response_raises_server_error(monkeypatch):
    install(monkeypatch, Recorder(FakeResponse(201, b"not json")))

    with pytest.raises(ServerError):
        TinyPNG(app_key="key", retries=0).compress_data(b"x")


def test_api_key_resolution_order(monkeypatch, tmp_path):
    monkeypatch.delenv("TINIFY_API_KEY", raising=False)
    config = tmp_path / "config.ini"
    save_key("from-config", str(config))
    monkeypatch.setenv("TINIFY_API_KEY", "from-env")

    assert TinyPNG(config_path=str(config)).app_key == "from-env"
    assert TinyPNG(app_key="explicit", config_path=str(config)).app_key == "explicit"

    monkeypatch.delenv("TINIFY_API_KEY")
    assert TinyPNG(config_path=str(config)).app_key == "from-config"

    with pytest.raises(MissingAPIKeyError):
        TinyPNG(config_path=str(tmp_path / "missing.ini"))


@pytest.mark.parametrize("in_place", [True, False])
def test_compress_file_writes_the_result(monkeypatch, tmp_path, in_place):
    install(monkeypatch, Recorder(shrink(), image_bytes(b"compressed-bytes")))
    src = tmp_path / "photo.webp"
    src.write_bytes(b"original")
    dst = src if in_place else tmp_path / "nested" / "deep" / "out.webp"

    result = TinyPNG(app_key="key").compress_file(str(src), str(dst), number=1)

    assert result.output.size == 400
    assert dst.read_bytes() == b"compressed-bytes"
    assert src.read_bytes() == (b"compressed-bytes" if in_place else b"original")
    assert not list(dst.parent.glob(".tinypng-*"))


def test_compress_file_keeps_the_original_when_the_download_fails(monkeypatch, tmp_path):
    install(monkeypatch, Recorder(shrink(), http_error(503, b"nope")))
    src = tmp_path / "photo.jpg"
    src.write_bytes(b"original")

    with pytest.raises(ServerError):
        TinyPNG(app_key="key", retries=0).compress_file(str(src))

    assert src.read_bytes() == b"original"
    assert not list(tmp_path.glob(".tinypng-*"))


def test_unsupported_extension_raises_client_error(tmp_path):
    src = tmp_path / "notes.txt"
    src.write_bytes(b"hello")

    with pytest.raises(ClientError):
        TinyPNG(app_key="key").compress_file(str(src))


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX specific")
def test_compress_file_keeps_the_mode(monkeypatch, tmp_path):
    install(monkeypatch, Recorder(shrink(), image_bytes(b"compressed")))
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 100)
    os.chmod(src, 0o640)

    TinyPNG(app_key="key").compress_file(str(src), number=1)

    assert os.stat(src).st_mode & 0o777 == 0o640

    new_dst = tmp_path / "new.png"
    install(monkeypatch, Recorder(shrink(), image_bytes(b"compressed")))
    TinyPNG(app_key="key").compress_file(str(src), str(new_dst), number=1)
    umask = os.umask(0)
    os.umask(umask)
    assert os.stat(new_dst).st_mode & 0o777 == 0o666 & ~umask


def test_target_mode_without_umask_support(monkeypatch, tmp_path):
    """Windows has no ``os.umask``; a plain 0o666 must be used instead."""
    monkeypatch.setattr(tinypng.os, "umask", None, raising=False)
    assert tinypng._target_mode(str(tmp_path / "new.png")) == 0o666


def test_repeated_compression_sends_the_previous_result(monkeypatch, tmp_path):
    responses = []
    for _ in range(3):
        responses.extend([FakeResponse(201, payload(600, 500)), image_bytes(b"compressed")])
    recorder = install(monkeypatch, Recorder(*responses))
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 600)
    client = TinyPNG(app_key="key", retries=0)

    client.compress_file(str(src), number=3)

    uploads = [r.data for r in recorder.requests if r.get_method() == "POST"]
    assert uploads == [b"x" * 600, b"compressed", b"compressed"]
    assert client.api_calls == 3


@pytest.mark.parametrize(
    "number, responses, expected_bytes",
    [
        # no gain on the second pass: its output is neither downloaded nor kept
        (None, [shrink(1000, 600), image_bytes(b"a" * 600), FakeResponse(201, payload(600, 600))], b"a" * 600),
        # the second pass makes the image bigger: keep the previous result
        (None, [shrink(1000, 800), image_bytes(b"a" * 800), FakeResponse(201, payload(800, 810))], b"a" * 800),
        # --number is a cap, but there is no point in continuing without a gain
        (5, [shrink(1000, 800), image_bytes(b"a" * 800), FakeResponse(201, payload(800, 800))], b"a" * 800),
    ],
)
def test_repetition_stops_without_a_gain(monkeypatch, tmp_path, number, responses, expected_bytes):
    recorder = install(monkeypatch, Recorder(*responses))
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)

    TinyPNG(app_key="key", retries=0).compress_file(str(src), number=number)

    assert len(recorder.requests) == 3
    assert src.read_bytes() == expected_bytes


def test_compress_file_applies_resize(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(shrink(1000, 500), image_bytes(b"compressed"), image_bytes(b"resized")),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)
    dst = tmp_path / "out.png"

    TinyPNG(app_key="key", retries=0).compress_file(
        str(src), str(dst), number=1, resize=ResizeSpec("fit", 100, 50)
    )

    assert dst.read_bytes() == b"resized"
    assert json.loads(recorder.last.data.decode()) == {
        "resize": {"method": "fit", "width": 100, "height": 50}
    }


def test_resize_omits_the_missing_dimension(monkeypatch):
    recorder = install(monkeypatch, Recorder(image_bytes(b"resized")))

    TinyPNG(app_key="key").resize(
        "https://api.tinify.com/output/x.png", method="scale", height=600
    )

    assert json.loads(recorder.last.data.decode()) == {
        "resize": {"method": "scale", "height": 600}
    }


def test_percent_resize_uses_the_compressed_dimensions(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 500, width=1000, height=500)),
            image_bytes(b"compressed"),
            image_bytes(b"resized"),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)

    TinyPNG(app_key="key", retries=0).compress_file(
        str(src), number=1, resize=ResizeSpec(percent=50)
    )

    assert json.loads(recorder.last.data.decode()) == {
        "resize": {"method": "fit", "width": 500, "height": 250}
    }
    assert str(ResizeSpec(percent=50)) == "50%"
    assert str(ResizeSpec("fit", 800, 600)) == "fit:800x600"
    assert str(ResizeSpec("scale", width=800)) == "scale:800"
    assert str(ResizeSpec("scale", height=600)) == "scale:x600"


@pytest.mark.parametrize(
    "args",
    [
        ("nope", 10, 10),  # unknown method
        ("fit", 10, None),  # fit needs both dimensions
        ("fit", 0, 10),  # dimensions must be positive
        ("scale", 10, 10),  # scale takes exactly one dimension
        ("scale", None, None),
    ],
)
def test_resize_spec_rejects_invalid_pixel_requests(args):
    with pytest.raises(ValueError):
        ResizeSpec(*args)


@pytest.mark.parametrize(
    "kwargs",
    [{"percent": 0}, {"percent": 101}, {"percent": -5}, {"percent": 50, "width": 10}],
)
def test_resize_spec_rejects_invalid_percentages(kwargs):
    with pytest.raises(ValueError):
        ResizeSpec(**kwargs)


def test_public_resize_validates_its_arguments():
    client = TinyPNG(app_key="key")
    with pytest.raises(ValueError):
        client.resize("https://api.tinify.com/output/x.png", "fit", 10, None)


def test_socket_errors_are_reported_as_connection_errors(monkeypatch):
    recorder = install(monkeypatch, Recorder(OSError("connection reset")))

    with pytest.raises(ConnectionError):
        TinyPNG(app_key="key", retries=0).compress_data(b"x")

    assert len(recorder.requests) == 1


def test_an_invalid_compression_count_header_is_ignored(monkeypatch):
    install(
        monkeypatch,
        Recorder(FakeResponse(201, payload(1000, 400), {"Compression-Count": "n/a"})),
    )
    client = TinyPNG(app_key="key")

    client.compress_data(b"x")

    assert client.compression_count is None


@pytest.mark.parametrize("body", [b"<html>nope</html>", b'{"foo": 1}'])
def test_the_error_body_is_used_as_the_message(monkeypatch, body):
    install(monkeypatch, Recorder(http_error(400, body)))

    with pytest.raises(ClientError) as info:
        TinyPNG(app_key="key", retries=0).compress_data(b"x")

    assert info.value.status == 400


def test_empty_error_bodies_fall_back_to_a_generic_message(monkeypatch):
    install(monkeypatch, Recorder(http_error(415, b"")))

    with pytest.raises(ClientError) as info:
        TinyPNG(app_key="key", retries=0).compress_data(b"x")

    assert "请求被 TinyPNG 拒绝" in str(info.value)


def test_a_failing_write_removes_the_temporary_file(monkeypatch, tmp_path):
    install(monkeypatch, Recorder(shrink(), image_bytes(b"compressed")))
    src = tmp_path / "photo.png"
    src.write_bytes(b"original")
    monkeypatch.setattr(tinypng.os, "replace", lambda *args: (_ for _ in ()).throw(OSError("disk full")))

    with pytest.raises(OSError):
        TinyPNG(app_key="key", retries=0).compress_file(str(src), number=1)

    assert src.read_bytes() == b"original"
    assert not list(tmp_path.glob(".tinypng-*"))


def test_the_suite_cannot_reach_the_network():
    """Guard against accidentally spending real API quota."""
    with pytest.raises(RuntimeError, match="must not touch the network"):
        socket.create_connection(("127.0.0.1", 9), timeout=0.1)
