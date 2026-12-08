"""Command line interface of OrzTinyPNG."""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

from . import __version__
from .tinypng import TinyPNG, TinyPNGError, is_supported_image

FILE_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB", "EB", "ZB", "YB", "BB")

EPILOG = """\
EXAMPLES
  1. compress an image in place (the original file is replaced)

       $ tiny photo.jpg

  2. compress an image to another location

       $ tiny photo.jpg -o compressed.jpg

  3. compress all images of a directory into another directory

       $ tiny photos/ -o compressed/

  4. compress everything in the current directory recursively, in place

       $ tiny .

  5. compress several paths at once, each image three times

       $ tiny a.png b.jpg -n 3

  6. use your own API key (https://tinypng.com/developers)

       $ tiny photo.jpg -k YOUR_API_KEY
       $ TINIFY_API_KEY=YOUR_API_KEY tiny photo.jpg
"""


def file_size_desc(size: int) -> str:
    """Format a byte count the way the former Swift edition did (``1.50MB``)."""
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


def collect_image_files(target: str) -> List[str]:
    """Return every supported image below ``target`` if it is a directory."""
    if not os.path.isdir(target):
        return [target]
    found: List[str] = []
    for root, directories, filenames in os.walk(target):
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


def resolve_destination(src_path: str, output: Optional[str]) -> str:
    """Where the compressed version of ``src_path`` has to be written."""
    if output is None:
        return src_path
    if is_directory_target(output):
        return os.path.join(output, os.path.basename(src_path))
    return output


def compress_repeatedly(
    client: TinyPNG,
    src_path: str,
    dst_path: str,
    number: Optional[int] = None,
) -> int:
    """Compress the image and return the size it had before compressing."""
    original_size = os.path.getsize(src_path)
    client.compress_file(src_path, dst_path, number=number)
    return original_size


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tiny",
        description="使用 TinyPNG API 压缩 PNG/JPG/WebP 图片",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "paths",
        nargs="+",
        metavar="path",
        help="图片文件或目录, 目录会被递归处理",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="PATH",
        help="压缩结果写到指定文件或目录; 不设置则原地覆盖原图",
    )
    parser.add_argument(
        "-n",
        "--number",
        type=_positive_int,
        metavar="N",
        help="每张图片最多压缩 N 次; 不设置则重复压缩到体积不再变小 (每次消耗 1 次额度)",
    )
    parser.add_argument(
        "-k",
        "--app-key",
        "--app_key",
        dest="app_key",
        metavar="KEY",
        help="TinyPNG API Key, 默认读取环境变量 TINIFY_API_KEY, 再回退到内置 Key",
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version="%(prog)s {}".format(__version__),
    )
    return parser


def _positive_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError("必须是正整数: {!r}".format(raw))
    if value < 1:
        raise argparse.ArgumentTypeError("必须是正整数: {!r}".format(raw))
    return value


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


def main(argv: Optional[List[str]] = None) -> int:
    _tolerate_console_encoding()
    parser = build_parser()
    args = parser.parse_args(argv)

    targets: List[str] = []
    failures = 0
    for path in args.paths:
        if not os.path.exists(path):
            print("💥 {}: 路径不存在".format(path), file=sys.stderr)
            failures += 1
            continue
        if os.path.isdir(path) and not collect_image_files(path):
            print("⚠️  {}: 目录下没有可压缩的图片".format(path), file=sys.stderr)
            continue
        targets.extend(collect_image_files(path))

    if not targets:
        return 1 if failures else 0

    if args.output is not None and len(targets) > 1 and not is_directory_target(args.output):
        parser.error(
            "多个输入图片时 -o/--output 必须是一个目录 (以 {} 结尾)".format(os.sep)
        )

    client = TinyPNG(app_key=args.app_key)
    total = len(targets)
    for index, src_path in enumerate(targets, start=1):
        dst_path = resolve_destination(src_path, args.output)
        label = "[{}/{}] {}".format(index, total, src_path) if total > 1 else src_path
        try:
            original_size = compress_repeatedly(
                client, src_path, dst_path, number=args.number
            )
            final_size = os.path.getsize(dst_path)
            print(
                "{} ({} -> {})[{}]".format(
                    label,
                    file_size_desc(original_size),
                    file_size_desc(final_size),
                    delta_desc(final_size - original_size),
                )
            )
        except TinyPNGError as error:
            print("{} ❌ {}".format(label, error), file=sys.stderr)
            failures += 1
        except OSError as error:
            print("{} ❌ {}".format(label, error), file=sys.stderr)
            failures += 1

    if total > 1:
        print("完成: {}/{} 张图片压缩成功".format(total - failures, total))
    return 0 if failures == 0 else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
