"""Command line interface of OrzTinyPNG."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from . import __version__
from .credentials import (
    clear_file_key,
    config_permission_warning,
    delete_keyring_key,
    keyring_available,
    load_key,
    load_keyring_key,
    mask_key,
    KEYRING_SERVICE,
    resolve_config_path,
    save_key,
    save_keyring_key,
)
from .tinypng import (
    AccountError,
    MissingAPIKeyError,
    ResizeSpec,
    TinyPNG,
    TinyPNGError,
    is_supported_image,
)

FILE_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB", "BB")

DEFAULT_JOBS = 4
DEFAULT_STATE_FILE = ".orztinypng-state.json"
RESIZE_METHODS = ("fit", "cover", "thumb", "scale")

KEY_URL = "https://tinypng.com/developers"

KEY_HELP = """\
未找到 TinyPNG API Key。获取自己的 Key (免费额度 500 次/月):
  1. 打开 {url} , 用邮箱注册/登录
  2. 在 Dashboard 复制你的 API Key
  3. 运行 tiny --init 粘贴保存 (输入不回显, 只存本机钥匙串)

也可以用 -k KEY 临时指定, 或设置 TINIFY_API_KEY 环境变量。
""".format(url=KEY_URL)

EPILOG = """\
EXAMPLES
  原地压缩一张图片 (原图会被替换)
    $ tiny photo.jpg

  写到别处; 目标目录会自动创建, 不需要结尾的斜杠
    $ tiny photo.jpg -o small.jpg
    $ tiny photos/ -o out

  压缩后缩放到 1920x1080 以内, 或者缩到 50%
    $ tiny photos/ -o out -r 1920x1080
    $ tiny photo.jpg -r 50%

  先看会做什么, 不消耗额度
    $ tiny photos/ -o out -d

  中断后继续, 已完成的文件会被跳过
    $ tiny photos/ -o out --resume

  首次使用: 先到 https://tinypng.com/developers 获取自己的 API Key
    $ tiny --init          # 然后粘贴保存一次, 之后不用再传

  也可以临时指定 (优先于配置)
    $ tiny photo.jpg -k YOUR_API_KEY
    $ TINIFY_API_KEY=YOUR_API_KEY tiny photo.jpg
"""


def file_size_desc(size: int) -> str:
    """Format a byte count, e.g. ``1.50MB``."""
    value = float(size)
    unit_index = 0
    while value >= 1024.0 and unit_index < len(FILE_SIZE_UNITS) - 1:
        value /= 1024.0
        unit_index += 1
    return "{:.2f}{}".format(value, FILE_SIZE_UNITS[unit_index])


def delta_desc(delta: int) -> str:
    """``-12.34KB`` / ``+1.00KB`` / ``0.00B``."""
    sign = "+" if delta > 0 else ("-" if delta < 0 else "")
    return sign + file_size_desc(abs(delta))


def collect_image_files(target: str, exclude_dir: Optional[str] = None) -> List[str]:
    """Return every supported image below ``target`` if it is a directory.

    ``exclude_dir`` is skipped while walking, which matters when the output
    directory lives inside the directory that is being compressed.
    """
    if not os.path.isdir(target):
        return [target]
    found: List[str] = []
    for root, directories, filenames in os.walk(target):
        if exclude_dir is not None:
            directories[:] = [
                name
                for name in directories
                if os.path.abspath(os.path.join(root, name)) != exclude_dir
            ]
        directories.sort()
        for filename in sorted(filenames):
            path = os.path.join(root, filename)
            if is_supported_image(path):
                found.append(path)
    return found


PATH_SEPARATORS = tuple(sorted({os.sep, os.altsep or os.sep, "/"}))


def is_directory_target(output: str) -> bool:
    """A path is a directory target when it exists as one or ends with a separator."""
    return os.path.isdir(output) or output.endswith(PATH_SEPARATORS)


def resolve_destination(
    src_path: str, output: Optional[str], force_directory: bool = False
) -> str:
    """Where the compressed version of ``src_path`` has to be written."""
    if output is None:
        return src_path
    if force_directory or is_directory_target(output):
        return os.path.join(output, os.path.basename(src_path))
    return output


# ----------------------------------------------------------------------
# resume state
# ----------------------------------------------------------------------
class ResumeState:
    """Remembers which images were already written by a previous run."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._entries = self._load()

    def _load(self) -> Dict[str, dict]:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                payload = json.load(handle)
        except (OSError, ValueError):
            return {}
        if not isinstance(payload, dict):
            return {}
        return payload

    @staticmethod
    def _key(src_path: str) -> str:
        return os.path.abspath(src_path)

    def already_done(self, src_path: str, dst_path: str) -> bool:
        entry = self._entries.get(self._key(src_path))
        if not isinstance(entry, dict) or entry.get("dst") != os.path.abspath(dst_path):
            return False
        try:
            return (
                entry.get("dst_size") == os.stat(dst_path).st_size
                and entry.get("src_mtime_ns") == os.stat(src_path).st_mtime_ns
            )
        except OSError:
            return False

    def mark_done(self, src_path: str, dst_path: str) -> None:
        """Record a finished file (called after the file has been written)."""
        with self._lock:
            stat = os.stat(dst_path)
            self._entries[self._key(src_path)] = {
                "dst": os.path.abspath(dst_path),
                "dst_size": stat.st_size,
                "src_mtime_ns": os.stat(src_path).st_mtime_ns,
            }
            self._save()

    def _save(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        temp_path = "{}.tmp".format(self.path)
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(self._entries, handle, indent=2, sort_keys=True)
        os.replace(temp_path, self.path)


# ----------------------------------------------------------------------
# work items
# ----------------------------------------------------------------------
@dataclass
class Task:
    index: int
    src_path: str
    dst_path: str
    src_size: int


@dataclass
class TaskOutcome:
    task: Task
    ok: bool
    dst_size: Optional[int] = None
    error: Optional[str] = None
    hint: Optional[str] = None
    skipped: bool = False


@dataclass
class Totals:
    succeeded: List[TaskOutcome] = field(default_factory=list)
    failed: List[TaskOutcome] = field(default_factory=list)
    skipped: List[TaskOutcome] = field(default_factory=list)

    def add(self, outcome: TaskOutcome) -> None:
        if outcome.skipped:
            self.skipped.append(outcome)
        elif outcome.ok:
            self.succeeded.append(outcome)
        else:
            self.failed.append(outcome)

    @property
    def before(self) -> int:
        return sum(o.task.src_size for o in self.succeeded)

    @property
    def after(self) -> int:
        return sum(o.dst_size or 0 for o in self.succeeded)

    @property
    def processed(self) -> int:
        return len(self.succeeded) + len(self.failed)


# ----------------------------------------------------------------------
# argument parsing
# ----------------------------------------------------------------------
def _integer(raw: str, minimum: int, label: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        value = minimum - 1
    if value < minimum:
        raise argparse.ArgumentTypeError(
            "{} 必须是 >= {} 的整数: {!r}".format(label, minimum, raw)
        )
    return value


def _positive_int(raw: str) -> int:
    return _integer(raw, 1, "数量")


def _non_negative_int(raw: str) -> int:
    return _integer(raw, 0, "次数")


def _dimension(raw: str, label: str) -> int:
    return _integer(raw, 1, label)


def parse_resize(raw: str) -> ResizeSpec:
    """Parse ``1920x1080`` / ``50%`` / ``fit:…`` / ``cover:…`` / ``thumb:…`` / ``scale:…``.

    A bare ``WxH`` means "scale down proportionally so it fits within WxH"
    (the TinyPNG ``fit`` method), which is what most people want.
    """
    text = raw.strip().lower()
    if not text:
        raise argparse.ArgumentTypeError("缩放参数不能为空, 例如 1920x1080 或 50%")
    if text.endswith("%"):
        digits = text[:-1].strip()
        try:
            percent = int(digits)
        except ValueError:
            raise argparse.ArgumentTypeError("百分比必须是整数, 例如 50%")
        if not 0 < percent <= 100:
            raise argparse.ArgumentTypeError("百分比必须在 1-100 之间, 例如 50%")
        return ResizeSpec(percent=percent)
    method, separator, spec = text.partition(":")
    if not separator:
        return _parse_width_height("fit", text)
    method = method.strip()
    spec = spec.strip()
    if method not in RESIZE_METHODS:
        raise argparse.ArgumentTypeError(
            "未知的缩放方式 {!r}, 可选: {}; 也可以直接写 1920x1080 或 50%".format(
                method, "/".join(RESIZE_METHODS)
            )
        )
    if not spec:
        raise argparse.ArgumentTypeError(
            "{} 缺少尺寸, 例如 {}:1920x1080".format(method, method)
        )
    if method != "scale":
        return _parse_width_height(method, spec)
    width_part, _, height_part = spec.partition("x")
    if width_part and height_part:
        raise argparse.ArgumentTypeError(
            "scale 只能指定宽度或高度之一, 例如 scale:800 或 scale:x600"
        )
    if width_part:
        return ResizeSpec(method, width=_dimension(width_part, "宽度"))
    return ResizeSpec(method, height=_dimension(height_part, "高度"))


def _parse_width_height(method: str, spec: str) -> ResizeSpec:
    width_part, separator, height_part = spec.partition("x")
    if not separator or not width_part or not height_part:
        raise argparse.ArgumentTypeError(
            "需要宽和高, 例如 1920x1080 (或 {}:1920x1080)".format(method)
        )
    return ResizeSpec(
        method,
        width=_dimension(width_part, "宽度"),
        height=_dimension(height_part, "高度"),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tiny",
        description="使用 TinyPNG API 压缩 PNG/JPG/WebP 图片",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="path",
        help="图片文件或目录, 目录会被递归处理",
    )
    common = parser.add_argument_group("常用选项")
    common.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        help="写到指定文件或目录; 不设置则原地覆盖 (多张图片时自动当作目录)",
    )
    common.add_argument(
        "-r",
        "--resize",
        type=parse_resize,
        metavar="SPEC",
        help="压缩后缩放: 1920x1080 (等比缩到框内) / 50%% / cover:1920x1080 / thumb:800x600 / scale:800",
    )
    config = parser.add_argument_group("配置")
    config.add_argument(
        "--init",
        action="store_true",
        help="提示输入 TinyPNG API Key 并保存到本机配置 (只需一次)",
    )
    config.add_argument(
        "--force",
        action="store_true",
        help="与 --init 一起使用, 覆盖已存在的配置",
    )
    config.add_argument(
        "--store",
        choices=("auto", "keyring", "file"),
        default="auto",
        help="--init 的保存位置: auto (优先系统钥匙串) / keyring / file",
    )
    config.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help="配置文件路径 (默认 ~/.config/orztinypng/config.ini, 或 $ORZTINYPNG_CONFIG)",
    )
    config.add_argument(
        "-k",
        "--app-key",
        "--app_key",
        dest="app_key",
        metavar="KEY",
        help="本次使用的 API Key (优先于 TINIFY_API_KEY 和配置文件)",
    )

    advanced = parser.add_argument_group("进阶选项")
    advanced.add_argument(
        "-n",
        "--number",
        type=_positive_int,
        metavar="N",
        help="最多压缩 N 轮 (默认重复压到体积不再变小, 每轮消耗 1 次额度)",
    )
    advanced.add_argument(
        "-j",
        "--jobs",
        type=_positive_int,
        default=DEFAULT_JOBS,
        metavar="N",
        help="并发图片数 (默认 {})".format(DEFAULT_JOBS),
    )
    advanced.add_argument(
        "--retry",
        type=_non_negative_int,
        default=1,
        metavar="N",
        help="失败图片的重试轮数 (默认 1)",
    )
    advanced.add_argument(
        "-d",
        "--dry-run",
        action="store_true",
        help="只列出将要处理的文件, 不调用 API",
    )
    advanced.add_argument(
        "--resume",
        action="store_true",
        help="跳过上次已完成的文件 (状态文件默认放在输出目录)",
    )
    advanced.add_argument(
        "--state",
        metavar="PATH",
        default=None,
        help="状态文件路径 (默认 <输出目录>/{})".format(DEFAULT_STATE_FILE),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version="%(prog)s {}".format(__version__),
    )
    return parser


# ----------------------------------------------------------------------
# execution
# ----------------------------------------------------------------------
def _tolerate_console_encoding() -> None:
    """Never crash on consoles that cannot encode the emoji/Chinese output."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(errors="replace")
        except (ValueError, OSError):  # pragma: no cover - exotic streams
            pass


def _label(task: Task, total: int) -> str:
    if total > 1:
        return "[{}/{}] {}".format(task.index, total, task.src_path)
    return task.src_path


def _compress_task(
    client: TinyPNG,
    task: Task,
    number: Optional[int],
    resize: Optional[ResizeSpec],
) -> TaskOutcome:
    try:
        client.compress_file(task.src_path, task.dst_path, number=number, resize=resize)
        return TaskOutcome(
            task=task, ok=True, dst_size=os.path.getsize(task.dst_path)
        )
    except AccountError as error:
        return TaskOutcome(
            task=task, ok=False, error=str(error), hint=_account_error_hint(error)
        )
    except TinyPNGError as error:
        return TaskOutcome(task=task, ok=False, error=str(error))
    except OSError as error:
        return TaskOutcome(task=task, ok=False, error=str(error))


def _account_error_hint(error: AccountError) -> Optional[str]:
    if error.status == 401:
        return "请在 {} 确认/获取 API Key, 然后运行 tiny --init --force 重新保存".format(
            KEY_URL
        )
    if error.status == 429:
        return "免费额度可能已用尽, 详见 {}".format(KEY_URL)
    return None


def _report(outcome: TaskOutcome, total: int, resize: Optional[ResizeSpec]) -> None:
    label = _label(outcome.task, total)
    if outcome.skipped:
        print("{} (跳过: 上次已完成)".format(label))
        return
    if not outcome.ok:
        print("{} ❌ {}".format(label, outcome.error), file=sys.stderr)
        if outcome.hint:
            print("     ↳ {}".format(outcome.hint), file=sys.stderr)
        return
    delta = (outcome.dst_size or 0) - outcome.task.src_size
    line = "{} ({} -> {})[{}]".format(
        label,
        file_size_desc(outcome.task.src_size),
        file_size_desc(outcome.dst_size or 0),
        delta_desc(delta),
    )
    if resize is not None:
        line += " [{}]".format(resize)
    print(line)


def _finish(
    outcome: TaskOutcome,
    state: Optional[ResumeState],
    totals: Totals,
    total: int,
    resize: Optional[ResizeSpec],
) -> None:
    if outcome.ok and state is not None:
        state.mark_done(outcome.task.src_path, outcome.task.dst_path)
    totals.add(outcome)
    _report(outcome, total, resize)


def _run_sequential(
    client: TinyPNG,
    tasks: List[Task],
    number: Optional[int],
    resize: Optional[ResizeSpec],
    state: Optional[ResumeState],
    totals: Totals,
    total: int,
) -> None:
    for task in tasks:
        outcome = _compress_task(client, task, number, resize)
        _finish(outcome, state, totals, total, resize)


def _run_concurrent(
    client: TinyPNG,
    tasks: List[Task],
    number: Optional[int],
    resize: Optional[ResizeSpec],
    state: Optional[ResumeState],
    totals: Totals,
    jobs: int,
    total: int,
) -> None:
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {
            pool.submit(_compress_task, client, task, number, resize): task
            for task in tasks
        }
        for future in as_completed(futures):
            _finish(future.result(), state, totals, total, resize)


def _print_summary(totals: Totals, api_calls: Optional[int]) -> None:
    if totals.processed:
        parts = ["完成: {}/{} 张".format(len(totals.succeeded), totals.processed)]
        before, after = totals.before, totals.after
        saved = before - after
        percent = (saved * 100.0 / before) if before else 0.0
        parts[0] += ", {} -> {}, 节省 {} ({:.1f}%)".format(
            file_size_desc(before),
            file_size_desc(after),
            file_size_desc(saved),
            percent,
        )
    else:
        parts = ["完成: 0 张"]
    if totals.failed:
        parts.append("失败 {} 张".format(len(totals.failed)))
    if totals.skipped:
        parts.append("跳过 {} 张".format(len(totals.skipped)))
    if api_calls:
        parts.append("API 压缩 {} 次".format(api_calls))
    print(" | ".join(parts))


def _prompt_api_key() -> Optional[str]:
    """Read a key from the terminal (hidden) or from piped stdin."""
    try:
        if sys.stdin.isatty():
            prompt = "TinyPNG API Key ({} 获取, 输入不回显): ".format(KEY_URL)
            return getpass.getpass(prompt).strip() or None
        line = sys.stdin.readline()
    except (EOFError, KeyboardInterrupt):
        return None
    return line.strip() or None


def key_configured(args) -> bool:
    """Whether a key is available from the flag, the env or the local stores."""
    if (args.app_key or "").strip() or os.environ.get("TINIFY_API_KEY", "").strip():
        return True
    return bool(load_keyring_key() or load_key(resolve_config_path(args.config)))


def _keychain_hint() -> str:
    if sys.platform == "darwin":
        return "请确认 macOS 钥匙串已解锁"
    if os.name == "nt":
        return "请确认 Windows 凭据管理器可用"
    return "Linux 需要 Secret Service (gnome-keyring / KWallet)"


def _run_init(args) -> int:
    store = args.store
    if store == "auto":
        store = "keyring" if keyring_available() else "file"

    # Only the target store counts: a key that lives in the other store is
    # migrated (and removed there), which is the upgrade path for old installs.
    if store == "keyring":
        existing = load_keyring_key() is not None
    else:
        existing = load_key(resolve_config_path(args.config)) is not None
    if existing and not args.force:
        print("已存在 API Key, 如需覆盖请加 --force", file=sys.stderr)
        return 2

    key = (args.app_key or "").strip() or _prompt_api_key()
    if not key:
        print(
            "没有读到 API Key: 可用 tiny --init 交互输入, 或 tiny --init < key.txt 管道输入",
            file=sys.stderr,
        )
        return 2

    if store == "keyring":
        if save_keyring_key(key):
            # never leave a plaintext copy behind
            clear_file_key(args.config)
            print(
                "已保存 API Key {} 到系统钥匙串 (service: {})".format(
                    mask_key(key), KEYRING_SERVICE
                )
            )
            print("现在可以直接使用了: tiny <图片或目录>")
            return 0
        if args.store == "keyring":
            print(
                "系统钥匙串不可用: {}; 可改用 --store file 保存到权限 600 的配置文件".format(
                    _keychain_hint()
                ),
                file=sys.stderr,
            )
            return 2
        print(
            "⚠️  系统钥匙串不可用 ({}), 改为保存到配置文件".format(_keychain_hint()),
            file=sys.stderr,
        )

    path = save_key(key, args.config)
    # a keychain entry would take precedence, so drop it when moving to a file
    delete_keyring_key()
    print("已保存 API Key {} 到 {}".format(mask_key(key), path))
    if os.name == "posix":
        print("文件权限已设置为 600, 仅当前用户可读")
    print("现在可以直接使用了: tiny <图片或目录>")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    _tolerate_console_encoding()
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.init:
        return _run_init(args)
    if not args.paths:
        parser.print_help()
        if not key_configured(args):
            print(file=sys.stderr)
            print(KEY_HELP, file=sys.stderr)
        return 2

    # `-o` is a directory when it exists as one, ends with a separator, or when
    # more than one image is involved. No trailing slash is required.
    directory_input = any(
        os.path.isdir(path) for path in args.paths if os.path.exists(path)
    )
    output_is_dir = args.output is not None and (
        is_directory_target(args.output)
        or len(args.paths) > 1
        or directory_input
    )
    if output_is_dir and os.path.isfile(args.output):
        parser.error("-o/--output 是一个已存在的文件, 但这里需要目录")
    excluded_dir = os.path.abspath(args.output) if output_is_dir else None

    targets: List[str] = []
    failures = 0
    for path in args.paths:
        if not os.path.exists(path):
            print("💥 {}: 路径不存在".format(path), file=sys.stderr)
            failures += 1
            continue
        found = collect_image_files(path, exclude_dir=excluded_dir)
        if not found and os.path.isdir(path):
            print("⚠️  {}: 目录下没有可压缩的图片".format(path), file=sys.stderr)
            continue
        targets.extend(found)

    if not targets:
        return 1 if failures else 0

    tasks = [
        Task(
            index=index,
            src_path=src_path,
            dst_path=resolve_destination(src_path, args.output, output_is_dir),
            src_size=os.path.getsize(src_path),
        )
        for index, src_path in enumerate(targets, start=1)
    ]
    total = len(tasks)

    state: Optional[ResumeState] = None
    pending: List[Task] = []
    totals = Totals()
    if args.resume:
        state_path = args.state
        if state_path is None:
            state_path = (
                os.path.join(excluded_dir, DEFAULT_STATE_FILE)
                if excluded_dir
                else DEFAULT_STATE_FILE
            )
        state = ResumeState(state_path)
    for task in tasks:
        if state is not None and state.already_done(task.src_path, task.dst_path):
            outcome = TaskOutcome(task=task, ok=True, skipped=True)
            totals.add(outcome)
            _report(outcome, total, args.resize)
        else:
            pending.append(task)

    if args.dry_run:
        for task in pending:
            line = "{} ({}) -> {}".format(
                _label(task, total), file_size_desc(task.src_size), task.dst_path
            )
            if args.resize is not None:
                line += " [{}]".format(args.resize)
            print(line)
        planned = sum(task.src_size for task in pending)
        print(
            "待处理 {} 张, 合计 {} (dry-run, 未调用 API)".format(
                len(pending), file_size_desc(planned)
            )
        )
        return 1 if failures else 0

    try:
        client = TinyPNG(app_key=args.app_key, config_path=args.config)
    except MissingAPIKeyError:
        print(KEY_HELP, file=sys.stderr)
        return 2
    warning = config_permission_warning(args.config)
    if warning:
        print("⚠️  {}".format(warning), file=sys.stderr)

    for attempt in range(args.retry + 1):
        if not pending:
            break
        if attempt:
            print(
                "重试第 {}/{} 轮: {} 张".format(attempt, args.retry, len(pending)),
                file=sys.stderr,
            )
            totals.failed.clear()
        if args.jobs > 1 and len(pending) > 1:
            _run_concurrent(
                client,
                pending,
                args.number,
                args.resize,
                state,
                totals,
                args.jobs,
                total,
            )
        else:
            _run_sequential(
                client, pending, args.number, args.resize, state, totals, total
            )
        pending = [outcome.task for outcome in totals.failed]

    api_calls = client.api_calls
    if total > 1 or totals.failed or totals.skipped:
        _print_summary(totals, api_calls)
    return 0 if not totals.failed and not failures else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
