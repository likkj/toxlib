#!/usr/bin/env python3
"""Windows ICO 生成（b-919 从 build-launcher.py 抽出）。

两个构建脚本共用**同一份** ICO 生成逻辑，避免出现两份：

- ``tools/win/launcher/build-launcher.py``（软件本体薄壳，批①）直接 import；
- ``tools/win/installer/build-installer.py``（首装下载器，批②）用子进程调本文件。

做法与批①完全一致：从 ``tools/mac/launcher/AppIcon.png`` 用 Windows 自带 .NET
（System.Drawing）缩到 256×256，再手写 ICO 头内嵌 PNG——**不依赖 Pillow**。
纯标准库（struct / subprocess / argparse）。抽出的函数体逐字沿用批①，重构前后
产物字节一致（sha256 不变）。

命令行（给 build-installer.py 用）::

    python tools/win/ico_gen.py --src <png> --out <ico>
"""

from __future__ import annotations

import argparse
import struct
import subprocess
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def wrap_png_as_ico(png: bytes, width: int, height: int) -> bytes:
    """手写 ICO：ICONDIR + ICONDIRENTRY + 内嵌 PNG（不依赖 Pillow）。"""
    width_byte = 0 if width >= 256 else width
    height_byte = 0 if height >= 256 else height
    header = struct.pack("<HHH", 0, 1, 1)
    entry = struct.pack(
        "<BBBBHHII", width_byte, height_byte, 0, 0, 1, 32, len(png), 6 + 16
    )
    return header + entry + png


def resize_png(source: Path, target: Path, size: int = 256) -> bool:
    """用 Windows 自带 .NET（System.Drawing）缩到 256×256 PNG；失败返回 False。"""
    script = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$src=[System.Drawing.Image]::FromFile('{source.as_posix()}'); "
        f"$bmp=New-Object System.Drawing.Bitmap {size},{size}; "
        "$g=[System.Drawing.Graphics]::FromImage($bmp); "
        "$g.InterpolationMode="
        "[System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic; "
        f"$g.DrawImage($src,0,0,{size},{size}); "
        f"$bmp.Save('{target.as_posix()}',"
        "[System.Drawing.Imaging.ImageFormat]::Png); "
        "$g.Dispose(); $bmp.Dispose(); $src.Dispose()"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and target.is_file()


def build_icon(icon_src: Path, target: Path) -> bool:
    """从 PNG 生成 ICO；任一步失败打印提示并返回 False（调用方降级默认图标）。"""
    if not icon_src.is_file():
        print(f"提示：找不到 {icon_src}，使用 PyInstaller 默认图标")
        return False
    resized = target.with_name(target.stem + "-256.png")
    try:
        if resize_png(icon_src, resized):
            png = resized.read_bytes()
        else:
            print("提示：缩图失败，尝试直接内嵌原图")
            png = icon_src.read_bytes()
        size = png_size(png)
        if size is None:
            print("提示：PNG 头不合法，使用默认图标")
            return False
        target.write_bytes(wrap_png_as_ico(png, *size))
        print(f"图标：{target}（{size[0]}×{size[1]}）")
        return True
    except OSError as exc:
        print(f"提示：生成图标失败（{exc}），使用默认图标")
        return False
    finally:
        try:
            resized.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 PNG 生成 Windows ICO")
    parser.add_argument("--src", required=True, help="源 PNG")
    parser.add_argument("--out", required=True, help="目标 ICO")
    args = parser.parse_args(argv)
    ok = build_icon(Path(args.src), Path(args.out))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
