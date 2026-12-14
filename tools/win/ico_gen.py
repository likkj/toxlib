#!/usr/bin/env python3
"""Windows 多尺寸 ICO 生成（b-919 抽出；b-960 扩成多尺寸）。

两个构建脚本共用**同一份** ICO 生成逻辑，避免出现两份：

- ``tools/win/launcher/build-launcher.py``（软件本体薄壳，批①）直接 import；
- ``tools/win/installer/build-installer.py``（首装下载器，批②）用子进程调本文件。

b-960：旧版只写**单个 256 条目**，资源管理器在 16/32/48 小图标尺寸下会拿 256 硬缩，
边缘发糊。现在从 ``tools/mac/launcher/AppIcon.png`` 用 Windows 自带 .NET
（System.Drawing）分别缩到 **16/32/48/64/128/256** 六个尺寸，每个尺寸内嵌一张 PNG，
手写 ICONDIR 多条目——**不依赖 Pillow**。纯标准库（struct / subprocess / argparse）。

命令行（给 build-installer.py 用）::

    python tools/win/ico_gen.py --src <png> --out <ico>
"""

from __future__ import annotations

import argparse
import struct
import subprocess
from pathlib import Path

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

#: 资源管理器常用的小图标到 256 大图标，六个尺寸各一条 ICONDIRENTRY。
ICON_SIZES = (16, 32, 48, 64, 128, 256)


def png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE) or data[12:16] != b"IHDR":
        return None
    return struct.unpack(">II", data[16:24])


def build_ico(pngs: list[tuple[int, bytes]]) -> bytes:
    """把 ``(size, png_bytes)`` 列表写成多条目 ICO（每条目内嵌 PNG）。

    条目顺序按尺寸升序；偏移从 ``6 + 16 * N`` 起逐条累加。
    """
    count = len(pngs)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    blobs = b""
    offset = 6 + 16 * count
    for size, png in pngs:
        width_byte = 0 if size >= 256 else size
        height_byte = 0 if size >= 256 else size
        entries += struct.pack(
            "<BBBBHHII",
            width_byte,
            height_byte,
            0,
            0,
            1,
            32,
            len(png),
            offset,
        )
        blobs += png
        offset += len(png)
    return header + entries + blobs


def resize_png(source: Path, target: Path, size: int) -> bool:
    """用 Windows 自带 .NET（System.Drawing）缩到 size×size PNG；失败返回 False。"""
    script = (
        "Add-Type -AssemblyName System.Drawing; "
        f"$src=[System.Drawing.Image]::FromFile('{source.as_posix()}'); "
        f"$bmp=New-Object System.Drawing.Bitmap {size},{size}; "
        "$g=[System.Drawing.Graphics]::FromImage($bmp); "
        "$g.InterpolationMode="
        "[System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic; "
        "$g.PixelOffsetMode=[System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality; "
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
    """从 PNG 生成多尺寸 ICO；任一步失败打印提示并返回 False（调用方降级默认图标）。"""
    if not icon_src.is_file():
        print(f"提示：找不到 {icon_src}，使用 PyInstaller 默认图标")
        return False
    try:
        pngs: list[tuple[int, bytes]] = []
        for size in ICON_SIZES:
            resized = target.with_name(f"{target.stem}-{size}.png")
            try:
                if resize_png(icon_src, resized, size):
                    pngs.append((size, resized.read_bytes()))
                else:
                    print(f"提示：{size}×{size} 缩图失败，跳过该尺寸")
            finally:
                try:
                    resized.unlink()
                except OSError:
                    pass
        if not pngs:
            # 一个尺寸都缩不出来时，直接内嵌原图（保持单条目可用）。
            png = icon_src.read_bytes()
            size = png_size(png)
            if size is None:
                print("提示：PNG 头不合法，使用默认图标")
                return False
            pngs = [(min(size), png)]
        target.write_bytes(build_ico(pngs))
        pretty = "/".join(str(s) for s, _ in pngs)
        print(f"图标：{target}（{len(pngs)} 尺寸：{pretty}）")
        return True
    except OSError as exc:
        print(f"提示：生成图标失败（{exc}），使用默认图标")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从 PNG 生成 Windows 多尺寸 ICO")
    parser.add_argument("--src", required=True, help="源 PNG")
    parser.add_argument("--out", required=True, help="目标 ICO")
    args = parser.parse_args(argv)
    ok = build_icon(Path(args.src), Path(args.out))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
