"""TinyPNG (Tinify) API client.

Standard library only, so the CLI has no third party runtime dependency:

* compress raw image data / a remote image URL / a local file
* download the compressed image
* resize a compressed image
* classify account / client / server / connection errors
"""

from __future__ import annotations

import base64
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

from .credentials import resolve_key

API_HOST = "https://api.tinify.com"

SUPPORTED_FORMATS = ("png", "jpg", "jpeg", "webp")

RESIZE_METHODS = ("scale", "fit", "cover", "thumb")


class TinyPNGError(Exception):
    """Base class of every error raised by this module."""

    def __init__(self, message: str, status: Optional[int] = None) -> None:
        super().__init__(message)
        self.status = status

    def __str__(self) -> str:
        message = super().__str__()
        if self.status is None:
            return message
        return f"HTTP {self.status} - {message}"


class MissingAPIKeyError(TinyPNGError):
    """No API key was passed and none is configured on this machine."""


class AccountError(TinyPNGError):
    """Invalid API key, or the monthly compression limit is exhausted."""


class ClientError(TinyPNGError):
    """The request or the image itself was rejected by the API."""


class ServerError(TinyPNGError):
    """Temporary problem on the TinyPNG side."""


class ConnectionError(TinyPNGError):  # noqa: A001 - mirrors the tinify SDK naming
    """Network problem: the request never made it to the API."""


@dataclass(frozen=True)
class Source:
    """Description of the image that was sent to the API."""

    size: int
    type: str


@dataclass(frozen=True)
class Output:
    """Description of the compressed image returned by the API."""

    size: int
    type: str
    width: int
    height: int
    ratio: float
    url: str


@dataclass(frozen=True)
class Result:
    """A single ``/shrink`` response."""

    input: Source
    output: Output

    @property
    def delta(self) -> int:
        """Byte difference between the compressed and the original image."""
        return self.output.size - self.input.size

    @classmethod
    def from_json(cls, payload: dict) -> "Result":
        source = payload["input"]
        output = payload["output"]
        return cls(
            input=Source(size=int(source["size"]), type=str(source["type"])),
            output=Output(
                size=int(output["size"]),
                type=str(output["type"]),
                width=int(output["width"]),
                height=int(output["height"]),
                ratio=float(output["ratio"]),
                url=str(output["url"]),
            ),
        )


@dataclass(frozen=True)
class ResizeSpec:
    """Target size of the resize step applied after compression.

    Either a ``method`` with pixel dimensions, or ``percent`` (a share of the
    already compressed size, which behaves like ``fit``).
    """

    method: str = "fit"
    width: Optional[int] = None
    height: Optional[int] = None
    percent: Optional[int] = None

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> "ResizeSpec":
        if self.percent is not None:
            if self.method != "fit" or self.width is not None or self.height is not None:
                raise ValueError("percent 不能与 method/width/height 同时使用")
            if not 0 < self.percent <= 100:
                raise ValueError("percent 必须是 1-100 之间的整数")
            return self
        if self.method not in RESIZE_METHODS:
            raise ValueError(
                "method 必须是 {} 之一".format("/".join(RESIZE_METHODS))
            )
        if self.method == "scale":
            if (self.width is None) == (self.height is None):
                raise ValueError(
                    "method=scale 需要且仅需要 width 与 height 中的一个"
                )
        elif self.width is None or self.height is None:
            raise ValueError(
                "method={} 需要同时提供 width 与 height".format(self.method)
            )
        for value in (self.width, self.height):
            if value is not None and value <= 0:
                raise ValueError("缩放尺寸必须为正整数")
        return self

    def resolved(self, width: int, height: int) -> "ResizeSpec":
        """Concrete pixel spec for an image of ``width`` x ``height``."""
        if self.percent is None:
            return self
        return ResizeSpec(
            "fit",
            max(1, int(round(width * self.percent / 100.0))),
            max(1, int(round(height * self.percent / 100.0))),
        )

    def __str__(self) -> str:
        if self.percent is not None:
            return "{}%".format(self.percent)
        if self.method == "scale":
            return "scale:{}".format(self.width or "x{}".format(self.height))
        return "{}:{}x{}".format(self.method, self.width, self.height)


def is_supported_image(path: str) -> bool:
    """Whether the file extension is one of the formats the API accepts."""
    extension = os.path.splitext(path)[1].lower().lstrip(".")
    return extension in SUPPORTED_FORMATS


class TinyPNG:
    """Thin wrapper around the TinyPNG HTTP API."""

    def __init__(
        self,
        app_key: Optional[str] = None,
        timeout: float = 60.0,
        retries: int = 2,
        config_path: Optional[str] = None,
    ) -> None:
        resolved = resolve_key(app_key, config_path)
        if not resolved:
            raise MissingAPIKeyError(
                "未找到 TinyPNG API Key: 可用 tiny --init 保存一次, "
                "或通过 -k / TINIFY_API_KEY 传入"
            )
        self.app_key = resolved
        self.timeout = timeout
        self.retries = retries
        #: Latest value of the ``Compression-Count`` response header, if seen.
        self.compression_count: Optional[int] = None
        #: Number of successful ``/shrink`` calls made by this client.
        self.api_calls = 0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # public API
    # ------------------------------------------------------------------
    def compress_data(self, image_data: bytes) -> Result:
        """Compress raw image bytes."""
        _, payload = self._request(
            "/shrink",
            method="POST",
            body=image_data,
            content_type="application/octet-stream",
        )
        return self._parse_result(payload)

    def compress_url(self, image_url: str) -> Result:
        """Compress an image that is reachable over the network."""
        body = json.dumps({"source": {"url": image_url}}).encode("utf-8")
        _, payload = self._request("/shrink", method="POST", body=body)
        return self._parse_result(payload)

    def compress_file(
        self,
        src_path: str,
        dst_path: Optional[str] = None,
        number: Optional[int] = None,
        resize: Optional[ResizeSpec] = None,
    ) -> Result:
        """Compress a local file, writing the result to ``dst_path``.

        ``dst_path`` defaults to ``src_path`` (compress in place).  Missing
        parent directories are created and the destination is replaced
        atomically, so a failed download can never truncate the original.

        With ``number`` left as ``None`` the already compressed bytes are
        submitted again until TinyPNG stops making the image smaller.  A pass
        that does not improve the result is dropped without being downloaded,
        so a larger file is never written.  ``resize`` applies the TinyPNG
        resize operation to the best pass before the file is written.
        """
        dst_path = dst_path or src_path
        if not is_supported_image(src_path):
            raise ClientError(
                "不支持的图片格式: {} (支持 {})".format(
                    os.path.splitext(src_path)[1] or "<无扩展名>",
                    "/".join(SUPPORTED_FORMATS),
                )
            )
        with open(src_path, "rb") as handle:
            payload = handle.read()

        result = self.compress_data(payload)
        best = self.download(result.output.url)
        passes = 1
        while (number is None or passes < number) and result.delta < 0:
            candidate = self.compress_data(best)
            passes += 1
            if candidate.delta >= 0:
                # No gain (or the image got bigger): keep the bytes we have.
                break
            result = candidate
            best = self.download(result.output.url)

        data = best
        if resize is not None:
            concrete = resize.resolved(result.output.width, result.output.height)
            data = self.resize(
                result.output.url, concrete.method, concrete.width, concrete.height
            )
        write_atomically(dst_path, data)
        return result

    def download(self, url: str) -> bytes:
        """Download a compressed image."""
        status, payload = self._request(url, method="GET")
        if status != 200:
            raise ServerError("下载压缩后的图片失败", status)
        return payload

    def resize(
        self,
        url: str,
        method: str = "fit",
        width: Optional[int] = None,
        height: Optional[int] = None,
    ) -> bytes:
        """Resize an already compressed image and return its bytes.

        ``scale`` needs exactly one of ``width``/``height``; the other methods
        need both.
        """
        ResizeSpec(method, width, height)
        resize = {"method": method}
        if width is not None:
            resize["width"] = width
        if height is not None:
            resize["height"] = height
        body = json.dumps({"resize": resize}).encode("utf-8")
        status, payload = self._request(url, method="POST", body=body)
        if status != 200:
            raise ServerError("缩放图片失败", status)
        return payload

    # ------------------------------------------------------------------
    # internals
    # ------------------------------------------------------------------
    @property
    def authorization(self) -> str:
        token = base64.b64encode(
            "api:{}".format(self.app_key).encode("utf-8")
        ).decode("ascii")
        return "Basic {}".format(token)

    def _request(
        self,
        path_or_url: str,
        method: str = "GET",
        body: Optional[bytes] = None,
        content_type: str = "application/json",
    ) -> tuple:
        """Perform a request, retrying temporary failures."""
        url = (
            path_or_url
            if path_or_url.startswith("http")
            else API_HOST + path_or_url
        )
        attempt = 0
        while True:
            try:
                return self._send(url, method, body, content_type)
            except (ConnectionError, ServerError) as exc:
                error, retryable = exc, True
            except AccountError as exc:
                error, retryable = exc, exc.status == 429
            if not retryable or attempt >= self.retries:
                raise error
            time.sleep(min(2 ** attempt, 8))
            attempt += 1

    def _send(
        self,
        url: str,
        method: str,
        body: Optional[bytes],
        content_type: str,
    ) -> tuple:
        request = urllib.request.Request(url, data=body, method=method)
        request.add_header("Authorization", self.authorization)
        if body is not None:
            request.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                payload = response.read()
                self._track_compression_count(response)
                return response.status, payload
        except urllib.error.HTTPError as error:
            raise _error_for_status(error.code, _read_error_body(error)) from None
        except urllib.error.URLError as error:
            raise ConnectionError("网络请求失败: {}".format(error.reason)) from None
        except OSError as error:  # socket timeout, DNS failure, ...
            raise ConnectionError("网络请求失败: {}".format(error)) from None

    def _track_compression_count(self, response) -> None:
        raw = response.headers.get("Compression-Count")
        if raw is None:
            return
        try:
            self.compression_count = int(raw)
        except (TypeError, ValueError):
            pass

    def _parse_result(self, payload: bytes) -> Result:
        try:
            result = Result.from_json(json.loads(payload.decode("utf-8")))
        except (KeyError, TypeError, ValueError):
            raise ServerError("无法解析 TinyPNG 返回的数据") from None
        with self._lock:
            self.api_calls += 1
        return result


def _read_error_body(error: "urllib.error.HTTPError") -> str:
    try:
        raw = error.read()
    except Exception:  # pragma: no cover - defensive
        return ""
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return ""
    try:
        payload = json.loads(text)
    except ValueError:
        return text[:200]
    if isinstance(payload, dict):
        for key in ("message", "error"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
    return text[:200]


def _error_for_status(status: int, detail: str) -> TinyPNGError:
    if status == 401:
        message = "API Key 无效或未授权"
    elif status == 429:
        message = "已达到本月免费压缩次数上限, 可稍后重试或使用 -k 指定自己的 API Key"
    elif 400 <= status < 500:
        message = detail or "请求被 TinyPNG 拒绝"
    else:
        message = detail or "TinyPNG 服务暂时不可用"
    if detail and detail not in message:
        message = "{}: {}".format(message, detail)
    if status == 401 or status == 429:
        return AccountError(message, status)
    if 400 <= status < 500:
        return ClientError(message, status)
    return ServerError(message, status)


def write_atomically(path: str, data: bytes) -> None:
    """Write ``data`` next to ``path`` and ``os.replace`` it into place.

    The destination is never truncated by a failed write, missing parent
    directories are created, and an existing file keeps its mode.
    """
    directory = os.path.dirname(os.path.abspath(path)) or os.curdir
    os.makedirs(directory, exist_ok=True)
    handle_fd, temp_path = tempfile.mkstemp(
        dir=directory, prefix=".tinypng-", suffix=".tmp"
    )
    try:
        with os.fdopen(handle_fd, "wb") as handle:
            handle.write(data)
        os.chmod(temp_path, _target_mode(path))
        os.replace(temp_path, path)
    except BaseException:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise


def _target_mode(path: str) -> int:
    """Keep the mode of an existing file, otherwise apply the umask."""
    try:
        return os.stat(path).st_mode & 0o777
    except OSError:
        pass
    umask = getattr(os, "umask", None)  # not available on Windows
    if umask is None:
        return 0o666
    current = umask(0)
    umask(current)
    return 0o666 & ~current
