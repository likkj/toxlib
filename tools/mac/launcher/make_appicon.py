#!/usr/bin/env python3
"""程序化绘制 toxlib 自定义图标，并按 macOS 风格圆角导出（b-960）。

不再读取任何外部样图：图形全部由本脚本用 Pillow 现画（自绘、无水印、无第三方
素材）。旧的 ``AppIcon-source.png`` / ``AppIcon.png``（带 Sample 水印的动漫样图）
已删除，本脚本是仓内唯一的图标出处。

用法::

    D:/Miniforge/python.exe tools/mac/launcher/make_appicon.py            # 默认 A 风格
    D:/Miniforge/python.exe tools/mac/launcher/make_appicon.py --style B \
        --output <某目录>/B-plate.png

产物（默认）：

    tools/mac/launcher/AppIcon-logo.png   1024×1024 方形原画（无圆角、全不透明）
    tools/mac/launcher/AppIcon.png        1024×1024 圆角图标（Apple HIG 网格）

``--style`` 可选 ``A``（锥形瓶，默认）/``B``（96 孔板）/``C``（苯环分子）。
一定要用 **D:/Miniforge/python.exe** 跑（Pillow 只装在那里，仓内 ``.venv`` 没有）；
不要用仓里的 ``.venv``，那会 ``ModuleNotFoundError: PIL``。

确定性：所有坐标与色值都是常量，重复执行字节相同（无随机、无外部素材）。
依赖 Pillow（Miniforge 自带）。
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw

#: Apple HIG 图标网格：1024 画布 / 824 形状 / 185 圆角。
CANVAS = 1024
SHAPE = 824
RADIUS = 185
#: 原画在 4 倍尺寸上画再缩回，得到抗锯齿边缘。
SUPERSAMPLE = 4

HERE = Path(__file__).resolve().parent
DEFAULT_LOGO = HERE / "AppIcon-logo.png"
DEFAULT_OUTPUT = HERE / "AppIcon.png"

# --- 配色（自定，无第三方素材） ---------------------------------------------
GRAD_TOP = (6, 182, 212)      # cyan-500
GRAD_BOTTOM = (29, 78, 216)   # blue-700
INK = (255, 255, 255)         # 前景主色（白）
ACCENT = (125, 240, 255)      # 液体 / 高亮（亮青）


def _lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))  # type: ignore[return-value]


def _gradient(size: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    """竖向线性渐变；先在 1×size 上取色再拉伸，避免大画布逐像素循环。"""
    strip = Image.new("RGB", (1, size))
    for y in range(size):
        strip.putpixel((0, y), _lerp(top, bottom, y / max(1, size - 1)))
    return strip.resize((size, size), Image.BILINEAR)


def _draw_flask(size: int) -> Image.Image:
    """A 风格：白色锥形瓶 + 亮青液体 + 气泡。返回 RGBA（透明背景）。"""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    c = size / 2
    # 锥形瓶外轮廓（白色）。
    outline = [
        (c - 0.100 * size, 0.200 * size),
        (c + 0.100 * size, 0.200 * size),
        (c + 0.100 * size, 0.340 * size),
        (c + 0.300 * size, 0.720 * size),
        (c + 0.300 * size, 0.800 * size),
        (c - 0.300 * size, 0.800 * size),
        (c - 0.300 * size, 0.720 * size),
        (c - 0.100 * size, 0.340 * size),
    ]
    d.polygon(outline, fill=INK)
    # 瓶口粗边框（强调颈部）。
    d.rounded_rectangle(
        (c - 0.115 * size, 0.185 * size, c + 0.115 * size, 0.235 * size),
        radius=0.025 * size,
        fill=INK,
    )
    # 液体：整条亮青横带，用瓶身遮罩裁出形状。
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).polygon(outline, fill=255)
    liquid = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ld = ImageDraw.Draw(liquid)
    ld.rectangle((0, 0.580 * size, size, 0.800 * size), fill=ACCENT + (255,))
    # 液面椭圆高光。
    ld.ellipse(
        (c - 0.250 * size, 0.548 * size, c + 0.250 * size, 0.612 * size),
        fill=ACCENT + (255,),
    )
    layer.paste(Image.composite(liquid, Image.new("RGBA", (size, size), (0, 0, 0, 0)), mask),
                (0, 0), liquid)
    # 气泡。
    d = ImageDraw.Draw(layer)
    for fx, fy, fr in ((0.00, 0.680, 0.030), (-0.10, 0.735, 0.020), (0.11, 0.700, 0.024)):
        d.ellipse(
            (c + fx * size - fr * size, fy * size - fr * size,
             c + fx * size + fr * size, fy * size + fr * size),
            fill=INK,
        )
    # 左上角高光弧。
    d.arc(
        (0.10 * size, 0.10 * size, 0.52 * size, 0.52 * size),
        start=200, end=320, fill=(255, 255, 255, 90), width=max(2, size // 90),
    )
    return layer


def _draw_plate(size: int) -> Image.Image:
    """B 风格：8×12 孔板网格，部分孔填亮青。"""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    rows, cols = 8, 12
    margin = 0.16 * size
    gap_x = (size - 2 * margin) / (cols - 1)
    gap_y = (size - 2 * margin) / (rows - 1)
    r = min(gap_x, gap_y) * 0.30
    filled = {(0, 0), (0, 1), (1, 0), (3, 4), (4, 3), (4, 4), (6, 10), (7, 11), (2, 7)}
    for i in range(rows):
        for j in range(cols):
            x = margin + j * gap_x
            y = margin + i * gap_y
            if (i, j) in filled:
                d.ellipse((x - r, y - r, x + r, y + r), fill=ACCENT)
                d.ellipse((x - r * 0.55, y - r * 0.55, x + r * 0.55, y + r * 0.55),
                          fill=(255, 255, 255, 180))
            else:
                d.ellipse((x - r, y - r, x + r, y + r),
                          outline=(255, 255, 255, 210), width=max(2, size // 160))
    return layer


def _draw_molecule(size: int) -> Image.Image:
    """C 风格：正六边形（苯环）+ 三个节点。"""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    c = size / 2
    R = 0.28 * size
    w = max(3, size // 70)
    pts = [
        (c + R * math.cos(math.radians(60 * k - 90)),
         c + R * math.sin(math.radians(60 * k - 90)))
        for k in range(6)
    ]
    d.line(pts + [pts[0]], fill=INK, width=w, joint="curve")
    # 环内双键。
    inner = [
        (c + 0.60 * R * math.cos(math.radians(60 * k - 90)),
         c + 0.60 * R * math.sin(math.radians(60 * k - 90)))
        for k in range(6)
    ]
    for k in (0, 2, 4):
        d.line([inner[k], inner[(k + 1) % 6]], fill=ACCENT, width=w)
    # 外接节点。
    nr = 0.075 * size
    for k in (1, 3, 5):
        x = c + 1.55 * R * math.cos(math.radians(60 * k - 90))
        y = c + 1.55 * R * math.sin(math.radians(60 * k - 90))
        d.line([(c + R * math.cos(math.radians(60 * k - 90)),
                 c + R * math.sin(math.radians(60 * k - 90))), (x, y)], fill=INK, width=w)
        d.ellipse((x - nr, y - nr, x + nr, y + nr), fill=ACCENT)
    return layer


_STYLES = {"A": _draw_flask, "B": _draw_plate, "C": _draw_molecule}


def _rounded_mask(size: int, radius: int, supersample: int) -> Image.Image:
    """正方形容器、四角圆角的 8 位遮罩（内部 255，外部 0）。"""
    big = Image.new("L", (size * supersample, size * supersample), 0)
    ImageDraw.Draw(big).rounded_rectangle(
        (0, 0, size * supersample - 1, size * supersample - 1),
        radius=radius * supersample,
        fill=255,
    )
    return big.resize((size, size), Image.LANCZOS)


def render_art(style: str = "A") -> Image.Image:
    """在 4 倍画布上画渐变底 + 前景，缩回 1024 得到方形原画（RGBA，全不透明）。"""
    size = CANVAS * SUPERSAMPLE
    canvas = _gradient(size, GRAD_TOP, GRAD_BOTTOM).convert("RGBA")
    canvas.alpha_composite(_STYLES[style](size))
    return canvas.resize((CANVAS, CANVAS), Image.LANCZOS)


def round_icon(art: Image.Image) -> Image.Image:
    """把方形原画按 Apple HIG 网格缩进 824 形状并套圆角遮罩，四角透明。"""
    # 等比缩放到 824×824 盒子内，居中。
    width, height = art.size
    scale = min(SHAPE / width, SHAPE / height)
    scaled = (max(1, round(width * scale)), max(1, round(height * scale)))
    art = art.resize(scaled, Image.LANCZOS)
    canvas = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
    offset = ((CANVAS - scaled[0]) // 2, (CANVAS - scaled[1]) // 2)
    canvas.paste(art, offset)
    alpha = Image.new("L", (CANVAS, CANVAS), 0)
    alpha.paste(_rounded_mask(SHAPE, RADIUS, SUPERSAMPLE), offset)
    canvas.putalpha(alpha)
    return canvas


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="程序化生成 toxlib 应用图标")
    parser.add_argument("--style", default="A", choices=sorted(_STYLES),
                        help="绘制风格：A 锥形瓶 / B 96 孔板 / C 分子（默认 A）")
    parser.add_argument("--logo", default=str(DEFAULT_LOGO),
                        help="方形原画输出（默认 AppIcon-logo.png）")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT),
                        help="圆角图标输出（默认 AppIcon.png）")
    parser.add_argument("--no-logo", action="store_true", help="只写圆角图标，不写方形原画")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    art = render_art(args.style)
    if not args.no_logo:
        art.save(args.logo, format="PNG")
        print(f"wrote {args.logo} ({art.size[0]}x{art.size[1]})")
    icon = round_icon(art)
    icon.save(args.output, format="PNG")
    print(f"wrote {args.output} ({icon.size[0]}x{icon.size[1]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
