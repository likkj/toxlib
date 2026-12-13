#!/usr/bin/env python3
"""从 AppIcon-source.png 生成 macOS 风格圆角图标 AppIcon.png（b-711）。

用法::

    python tools/mac/launcher/make_appicon.py
    python tools/mac/launcher/make_appicon.py --source PATH --output PATH

按 Apple HIG（macOS Big Sur 起）的图标网格：1024×1024 画布上，图标形状占
824×824（四周透明留白 100px），圆角半径 185px。原画等比缩放后居中放进这个
形状，四角全透明（alpha=0）。

只做缩放 / 居中 / 加圆角遮罩，不改原图内容（不重画、不调色、不去水印）。
依赖 Pillow（matplotlib 的传递依赖，仓里已有）。同一源图重复执行结果字节相同。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw

#: Apple HIG 图标网格：1024 画布 / 824 形状 / 185 圆角。
CANVAS = 1024
SHAPE = 824
RADIUS = 185
#: 遮罩先在 4 倍尺寸上画再缩回，得到抗锯齿的圆角边缘。
SUPERSAMPLE = 4

HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = HERE / "AppIcon-source.png"
DEFAULT_OUTPUT = HERE / "AppIcon.png"


def _rounded_mask(size: int, radius: int, supersample: int) -> Image.Image:
    """正方形容器、四角圆角的 8 位遮罩（内部 255，外部 0）。"""
    big = Image.new("L", (size * supersample, size * supersample), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, size * supersample - 1, size * supersample - 1),
        radius=radius * supersample,
        fill=255,
    )
    return big.resize((size, size), Image.LANCZOS)


def render(source: Path, output: Path) -> None:
    """读源图，写 1024×1024 RGBA 圆角图标。"""
    with Image.open(source) as opened:
        icc_profile = opened.info.get("icc_profile")
        art = opened.convert("RGB")

    # 等比缩放到 824×824 盒子内，再居中（源图是正方形时正好 824×824）。
    width, height = art.size
    scale = min(SHAPE / width, SHAPE / height)
    scaled = (max(1, round(width * scale)), max(1, round(height * scale)))
    art = art.resize(scaled, Image.LANCZOS)

    canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    offset = ((CANVAS - scaled[0]) // 2, (CANVAS - scaled[1]) // 2)
    canvas.paste(art, offset)

    # alpha 单独贴遮罩：RGB 不在边缘与透明黑混合，避免出现暗边。
    alpha = Image.new("L", (CANVAS, CANVAS), 0)
    alpha.paste(_rounded_mask(SHAPE, RADIUS, SUPERSAMPLE), offset)
    canvas.putalpha(alpha)

    save_kwargs = {"format": "PNG"}
    if icc_profile:
        save_kwargs["icc_profile"] = icc_profile
    canvas.save(output, **save_kwargs)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成 macOS 风格圆角应用图标")
    parser.add_argument("--source", default=str(DEFAULT_SOURCE), help="源图（默认 AppIcon-source.png）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT), help="输出（默认 AppIcon.png）")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    render(Path(args.source), Path(args.output))
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
