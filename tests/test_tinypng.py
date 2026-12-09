"""Unit tests for the stdlib-only TinyPNG client."""

from __future__ import annotations

import json
import os
import urllib.error

import pytest

from orztinypng import tinypng
from orztinypng.tinypng import (
    API_HOST,
    AccountError,
    ClientError,
    ConnectionError,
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

    def getcode(self):
        return self.status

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
        if not self.responses:
            raise AssertionError("unexpected extra request to {}".format(request.full_url))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    @property
    def last(self):
        return self.requests[-1]


def install(monkeypatch, recorder):
    monkeypatch.setattr(tinypng.urllib.request, "urlopen", recorder)
    return recorder


def shrink_response():
    payload = json.dumps(SHRINK_PAYLOAD).encode()
    return FakeResponse(201, payload, {"Compression-Count": "12"})


class FakeReadable:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def close(self):
        pass


def make_http_error(code, body=b'{"error": "BadRequest", "message": "boom"}'):
    return urllib.error.HTTPError(
        "{}/shrink".format(API_HOST), code, "error", None, FakeReadable(body)
    )


def test_compress_data_returns_result_and_tracks_count(monkeypatch):
    recorder = install(monkeypatch, Recorder(shrink_response()))
    client = TinyPNG(app_key="key123")

    result = client.compress_data(b"raw-image-bytes")

    assert result.input.size == 1000
    assert result.output.size == 400
    assert result.delta == -600
    assert result.output.url.endswith("abc.png")
    assert client.compression_count == 12

    request = recorder.last
    assert request.full_url == API_HOST + "/shrink"
    assert request.get_method() == "POST"
    assert request.data == b"raw-image-bytes"
    assert request.get_header("Content-type") == "application/octet-stream"
    assert request.get_header("Authorization").startswith("Basic ")


def test_compress_url_sends_source_json(monkeypatch):
    recorder = install(monkeypatch, Recorder(shrink_response()))
    client = TinyPNG(app_key="key123")

    client.compress_url("https://example.com/a.png")

    payload = json.loads(recorder.last.data.decode())
    assert payload == {"source": {"url": "https://example.com/a.png"}}
    assert recorder.last.get_header("Content-type") == "application/json"


def test_download_returns_bytes(monkeypatch):
    install(monkeypatch, Recorder(FakeResponse(200, b"\x89PNG-compressed")))
    client = TinyPNG(app_key="key123")

    assert client.download("https://api.tinify.com/output/abc.png") == b"\x89PNG-compressed"


@pytest.mark.parametrize(
    "method, width, height",
    [
        ("scale", None, None),
        ("scale", 10, 20),
        ("fit", 10, None),
        ("cover", None, 20),
        ("nope", 10, 20),
    ],
)
def test_resize_validates_dimensions(method, width, height):
    client = TinyPNG(app_key="key123")
    with pytest.raises(ValueError):
        client.resize("https://api.tinify.com/output/abc.png", method, width, height)


def test_resize_sends_payload(monkeypatch):
    recorder = install(monkeypatch, Recorder(FakeResponse(200, b"resized")))
    client = TinyPNG(app_key="key123")

    out = client.resize(
        "https://api.tinify.com/output/abc.png", method="scale", width=50
    )

    assert out == b"resized"
    payload = json.loads(recorder.last.data.decode())
    assert payload == {"resize": {"method": "scale", "width": 50, "height": None}}


def test_unauthorized_raises_account_error(monkeypatch):
    install(monkeypatch, Recorder(make_http_error(401, b'{"message": "Unauthorized"}')))
    client = TinyPNG(app_key="bad", retries=0)

    with pytest.raises(AccountError) as info:
        client.compress_data(b"x")

    assert info.value.status == 401
    assert "Unauthorized" in str(info.value)


def test_compression_limit_is_retried_then_raises(monkeypatch):
    sleep_calls = []
    monkeypatch.setattr(tinypng.time, "sleep", sleep_calls.append)
    recorder = install(
        monkeypatch,
        Recorder(make_http_error(429), make_http_error(429), make_http_error(429)),
    )
    client = TinyPNG(app_key="key", retries=2)

    with pytest.raises(AccountError):
        client.compress_data(b"x")

    assert len(recorder.requests) == 3
    assert sleep_calls == [1, 2]


def test_server_error_is_retried_and_can_recover(monkeypatch):
    monkeypatch.setattr(tinypng.time, "sleep", lambda _seconds: None)
    recorder = install(
        monkeypatch,
        Recorder(make_http_error(503, b"upstream down"), shrink_response()),
    )
    client = TinyPNG(app_key="key", retries=1)

    result = client.compress_data(b"x")

    assert result.output.size == 400
    assert len(recorder.requests) == 2


def test_client_error_is_not_retried(monkeypatch):
    recorder = install(
        monkeypatch,
        Recorder(make_http_error(415, b'{"message": "Unsupported media type"}')),
    )
    client = TinyPNG(app_key="key", retries=2)

    with pytest.raises(ClientError) as info:
        client.compress_data(b"x")

    assert len(recorder.requests) == 1
    assert "Unsupported media type" in str(info.value)


def test_network_error_raises_connection_error(monkeypatch):
    reason = urllib.error.URLError("timed out")
    recorder = install(monkeypatch, Recorder(reason, reason))
    client = TinyPNG(app_key="key", retries=1)
    monkeypatch.setattr(tinypng.time, "sleep", lambda _seconds: None)

    with pytest.raises(ConnectionError) as info:
        client.compress_data(b"x")

    assert len(recorder.requests) == 2
    assert "timed out" in str(info.value)


def test_compress_file_writes_atomically_and_creates_parents(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(shrink_response(), FakeResponse(200, b"compressed-bytes")),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"original")
    dst = tmp_path / "nested" / "deep" / "out.png"

    result = TinyPNG(app_key="key").compress_file(str(src), str(dst), number=1)

    assert result.output.size == 400
    assert dst.read_bytes() == b"compressed-bytes"
    assert src.read_bytes() == b"original"
    assert not list(dst.parent.glob(".tinypng-*"))


def test_compress_file_in_place(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(shrink_response(), FakeResponse(200, b"compressed-bytes")),
    )
    src = tmp_path / "photo.webp"
    src.write_bytes(b"original")

    TinyPNG(app_key="key").compress_file(str(src), number=1)

    assert src.read_bytes() == b"compressed-bytes"


def test_compress_file_keeps_original_when_download_fails(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(shrink_response(), make_http_error(503, b"nope")),
    )
    src = tmp_path / "photo.jpg"
    src.write_bytes(b"original")
    client = TinyPNG(app_key="key", retries=0)

    with pytest.raises(ServerError):
        client.compress_file(str(src))

    assert src.read_bytes() == b"original"
    assert not list(tmp_path.glob(".tinypng-*"))


def test_unsupported_extension_raises_client_error(tmp_path):
    src = tmp_path / "notes.txt"
    src.write_bytes(b"hello")

    with pytest.raises(ClientError):
        TinyPNG(app_key="key").compress_file(str(src))


def test_malformed_response_raises_server_error(monkeypatch):
    install(monkeypatch, Recorder(FakeResponse(201, b"not json")))
    client = TinyPNG(app_key="key", retries=0)

    with pytest.raises(ServerError):
        client.compress_data(b"x")


def test_api_key_precedence(monkeypatch):
    monkeypatch.setenv("TINIFY_API_KEY", "from-env")
    assert TinyPNG().app_key == "from-env"
    assert TinyPNG(app_key="explicit").app_key == "explicit"
    monkeypatch.delenv("TINIFY_API_KEY")
    assert TinyPNG().app_key == tinypng.DEFAULT_API_KEY


def payload(input_size, output_size):
    data = {
        "input": {"size": input_size, "type": "image/png"},
        "output": {
            "size": output_size,
            "type": "image/png",
            "width": 10,
            "height": 10,
            "ratio": 0.5,
            "url": "https://api.tinify.com/output/x.png",
        },
    }
    return json.dumps(data).encode()


def test_compress_file_repeats_until_no_improvement(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 600)),
            FakeResponse(200, b"a" * 600),
            FakeResponse(201, payload(600, 600)),
            FakeResponse(200, b"b" * 600),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)

    result = TinyPNG(app_key="key", retries=0).compress_file(str(src))

    # the second pass did not improve anything: its output is not downloaded,
    # and the returned Result describes the pass that produced the written bytes
    assert len(recorder.requests) == 3
    assert result.input.size == 1000
    assert result.output.size == 600
    assert src.read_bytes() == b"a" * 600


def test_compress_file_repeats_only_number_times(monkeypatch, tmp_path):
    responses = []
    for _ in range(3):
        responses.append(FakeResponse(201, payload(600, 500)))
        responses.append(FakeResponse(200, b"compressed"))
    recorder = install(monkeypatch, Recorder(*responses))
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 600)

    TinyPNG(app_key="key", retries=0).compress_file(str(src), number=3)

    assert len(recorder.requests) == 6
    # every pass re-submits the bytes returned by the previous pass
    uploads = [request.data for request in recorder.requests if request.get_method() == "POST"]
    assert uploads == [b"x" * 600, b"compressed", b"compressed"]


def test_compress_file_stops_when_image_stops_shrinking(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 800)),
            FakeResponse(200, b"compressed"),
            FakeResponse(201, payload(800, 810)),
            FakeResponse(200, b"bigger"),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)

    TinyPNG(app_key="key", retries=0).compress_file(str(src))

    # the second pass made the image bigger: it is neither downloaded nor written
    assert len(recorder.requests) == 3
    assert src.read_bytes() == b"compressed"


def test_compress_file_with_output_does_not_touch_source(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 500)),
            FakeResponse(200, b"a" * 500),
            FakeResponse(201, payload(500, 500)),
            FakeResponse(200, b"b" * 500),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)
    dst = tmp_path / "out.png"

    TinyPNG(app_key="key", retries=0).compress_file(str(src), str(dst))

    assert src.read_bytes() == b"x" * 1000
    assert dst.read_bytes() == b"a" * 500


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX specific")
def test_compress_file_preserves_file_mode(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(shrink_response(), FakeResponse(200, b"compressed-bytes")),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"original" * 10)
    os.chmod(src, 0o640)

    TinyPNG(app_key="key").compress_file(str(src), number=1)

    assert os.stat(src).st_mode & 0o777 == 0o640


@pytest.mark.skipif(os.name != "posix", reason="umask is POSIX specific")
def test_compress_file_uses_umask_for_new_files(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(shrink_response(), FakeResponse(200, b"compressed-bytes")),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"original" * 10)
    dst = tmp_path / "out.png"

    TinyPNG(app_key="key").compress_file(str(src), str(dst), number=1)

    umask = os.umask(0)
    os.umask(umask)
    assert os.stat(dst).st_mode & 0o777 == 0o666 & ~umask


def test_target_mode_without_umask_support(monkeypatch, tmp_path):
    """Windows has no ``os.umask``; a plain 0o666 must be used instead."""
    monkeypatch.setattr(tinypng.os, "umask", None, raising=False)
    assert tinypng._target_mode(str(tmp_path / "new.png")) == 0o666


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX specific")
def test_target_mode_keeps_existing_mode(tmp_path):
    existing = tmp_path / "existing.png"
    existing.write_bytes(b"x")
    os.chmod(existing, 0o644)
    assert tinypng._target_mode(str(existing)) == 0o644


def test_number_is_a_cap_but_stops_when_there_is_no_gain(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 800)),
            FakeResponse(200, b"compressed"),
            FakeResponse(201, payload(800, 800)),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)

    TinyPNG(app_key="key", retries=0).compress_file(str(src), number=5)

    # only one extra pass is attempted even though 5 were allowed
    assert len(recorder.requests) == 3
    assert src.read_bytes() == b"compressed"


def test_api_calls_counts_successful_passes(monkeypatch, tmp_path):
    install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 600)),
            FakeResponse(200, b"a" * 600),
            FakeResponse(201, payload(600, 600)),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)
    client = TinyPNG(app_key="key", retries=0)

    client.compress_file(str(src))

    assert client.api_calls == 2


def test_compress_file_applies_resize(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 500)),
            FakeResponse(200, b"compressed"),
            FakeResponse(200, b"resized"),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)
    dst = tmp_path / "out.png"

    TinyPNG(app_key="key", retries=0).compress_file(
        str(src), str(dst), number=1, resize=ResizeSpec("fit", 100, 50)
    )

    assert dst.read_bytes() == b"resized"
    resize_request = recorder.requests[-1]
    assert json.loads(resize_request.data.decode()) == {
        "resize": {"method": "fit", "width": 100, "height": 50}
    }


def test_resize_spec_validates_on_creation():
    with pytest.raises(ValueError):
        ResizeSpec("nope", 10, 10)
    with pytest.raises(ValueError):
        ResizeSpec("fit", 10, None)
    with pytest.raises(ValueError):
        ResizeSpec("fit", 0, 10)
    with pytest.raises(ValueError):
        ResizeSpec("scale", 10, 10)


def test_resize_spec_str():
    assert str(ResizeSpec("fit", 800, 600)) == "fit:800x600"
    assert str(ResizeSpec("scale", width=800)) == "scale:800"
    assert str(ResizeSpec("scale", height=600)) == "scale:x600"


def test_percent_resize_is_resolved_from_the_compressed_size(monkeypatch, tmp_path):
    recorder = install(
        monkeypatch,
        Recorder(
            FakeResponse(201, payload(1000, 500)),
            FakeResponse(200, b"compressed"),
            FakeResponse(200, b"resized"),
        ),
    )
    src = tmp_path / "photo.png"
    src.write_bytes(b"x" * 1000)

    TinyPNG(app_key="key", retries=0).compress_file(
        str(src), number=1, resize=ResizeSpec(percent=50)
    )

    request = recorder.requests[-1]
    assert json.loads(request.data.decode()) == {
        "resize": {"method": "fit", "width": 5, "height": 5}
    }
    assert str(ResizeSpec(percent=50)) == "50%"


@pytest.mark.parametrize("percent", [0, 101, -5])
def test_percent_resize_validation(percent):
    with pytest.raises(ValueError):
        ResizeSpec(percent=percent)


def test_percent_resize_conflicts_with_pixels():
    with pytest.raises(ValueError):
        ResizeSpec("fit", 100, 100, percent=50)
