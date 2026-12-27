"""应用图标（b-1033）：PNG 校验 / ICO 组装 / Windows 快捷方式与图标刷新 helper。

只用标准库（不依赖 Pillow / PowerShell 之外的第三方）：

- ``app-icon.png``：用户裁剪导出的 1024×1024 主 PNG（存 ``<state_home>/``）；
- ``app-icon.ico``：由前端导出的 16/32/48/64/128/256 六张 PNG 按 ICO 容器组装；
- Windows 桌面 ``toxlib.lnk``：已有则只改 ``IconLocation``，无则由显式按钮创建。
"""

from __future__ import annotations

import base64
import binascii
import os
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from typing import Any, Optional

from adapters.storage.dir_manifest.atomic import write_atomic

ICON_FILENAME = "app-icon.png"
ICO_FILENAME = "app-icon.ico"
ICO_SIZES: tuple[int, ...] = (16, 32, 48, 64, 128, 256)
#: b-1532：与前端 icon_crop.mjs / make_appicon.py 同口径的 Apple HIG 圆角网格。
ICON_CANVAS = 1024
ICON_SHAPE = 824
ICON_RADIUS = 185
ICON_INSET = (ICON_CANVAS - ICON_SHAPE) / 2
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_MAIN_PNG_BYTES = 5 * 1024 * 1024
MAX_ICO_BYTES = 2 * 1024 * 1024
MIN_SIDE = 64
MAX_SIDE = 2048
SHORTCUT_NAME = "toxlib.lnk"


def platform_name() -> str:
    """当前平台名（win32 → ``windows``；darwin → ``macos``；其余 ``other``）。"""
    if os.name == "nt":
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "other"


def png_path(state_home: Path | str) -> Path:
    return Path(state_home) / ICON_FILENAME


def ico_path(state_home: Path | str) -> Path:
    return Path(state_home) / ICO_FILENAME


def png_info(data: bytes) -> Optional[tuple[int, int]]:
    """PNG 签名 + IHDR 宽高；不是合法 PNG 返回 ``None``。"""
    if len(data) < 33 or not data.startswith(PNG_SIGNATURE):
        return None
    if data[12:16] != b"IHDR":
        return None
    if struct.unpack(">I", data[8:12])[0] != 13:
        return None
    width, height = struct.unpack(">II", data[16:24])
    if width <= 0 or height <= 0:
        return None
    return int(width), int(height)


# --------------------------------------------------------------------------- #
# b-1532：旧方形图标兼容——纯标准库 PNG 解码 + 圆角透明蒙版（不依赖 Pillow）
# --------------------------------------------------------------------------- #
def _png_chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("不是 PNG")
    chunks: list[tuple[bytes, bytes]] = []
    pos = 8
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        if len(body) != length:
            raise ValueError("PNG 截断")
        chunks.append((kind, body))
        pos += 12 + length
        if kind == b"IEND":
            break
    return chunks


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    body = kind + payload
    return struct.pack(">I", len(payload)) + body + struct.pack(
        ">I", zlib.crc32(body) & 0xFFFFFFFF
    )


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def decode_png_rgba(data: bytes) -> tuple[int, int, bytearray]:
    """解码 8 位非隔行 PNG（灰度 / RGB / 灰度+alpha / RGBA）为 RGBA 字节。"""
    chunks = _png_chunks(data)
    if not chunks or chunks[0][0] != b"IHDR" or len(chunks[0][1]) != 13:
        raise ValueError("PNG 缺少 IHDR")
    width, height, bit_depth, color_type, compression, filter_type, interlace = (
        struct.unpack(">IIBBBBB", chunks[0][1])
    )
    if bit_depth != 8 or compression != 0 or filter_type != 0 or interlace != 0:
        raise ValueError("只支持 8 位非隔行 PNG")
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(color_type)
    if channels is None:
        raise ValueError("不支持的 PNG 色彩类型")
    idat = b"".join(body for kind, body in chunks if kind == b"IDAT")
    raw = zlib.decompress(idat)
    stride = width * channels
    if len(raw) < height * (stride + 1):
        raise ValueError("PNG 数据不完整")
    pixels = bytearray(height * stride)
    prev = bytearray(stride)
    pos = 0
    for y in range(height):
        kind = raw[pos]
        pos += 1
        line = bytearray(raw[pos : pos + stride])
        pos += stride
        if kind == 1:
            for i in range(channels, stride):
                line[i] = (line[i] + line[i - channels]) & 255
        elif kind == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif kind == 3:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                left = line[i - channels] if i >= channels else 0
                up_left = prev[i - channels] if i >= channels else 0
                line[i] = (line[i] + _paeth(left, prev[i], up_left)) & 255
        elif kind != 0:
            raise ValueError("未知 PNG 行滤镜")
        pixels[y * stride : (y + 1) * stride] = line
        prev = line
    if color_type == 6:
        return width, height, pixels
    rgba = bytearray(width * height * 4)
    for index in range(width * height):
        base = index * channels
        out = index * 4
        if color_type == 2:
            rgba[out : out + 3] = pixels[base : base + 3]
            rgba[out + 3] = 255
        elif color_type == 0:
            grey = pixels[base]
            rgba[out : out + 4] = bytes((grey, grey, grey, 255))
        else:  # color_type == 4
            grey, alpha = pixels[base], pixels[base + 1]
            rgba[out : out + 4] = bytes((grey, grey, grey, alpha))
    return width, height, rgba


def encode_png_rgba(width: int, height: int, rgba: bytes | bytearray) -> bytes:
    """把 RGBA 字节编码为确定性 PNG（滤镜 0）。"""
    stride = width * 4
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        rows.extend(rgba[y * stride : (y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + _png_chunk(b"IEND", b"")
    )


def _rounded_coverage(px: float, py: float, width: int, height: int) -> float:
    """像素中心到圆角形状边界的抗锯齿覆盖率（0..1）。"""
    inset_x = width * ICON_INSET / ICON_CANVAS
    inset_y = height * ICON_INSET / ICON_CANVAS
    shape_w = width - 2 * inset_x
    shape_h = height - 2 * inset_y
    radius = shape_w * (ICON_RADIUS / ICON_SHAPE)
    cx, cy = width / 2.0, height / 2.0
    dx = abs(px - cx) - (shape_w / 2.0 - radius)
    dy = abs(py - cy) - (shape_h / 2.0 - radius)
    outside = (max(dx, 0.0) ** 2 + max(dy, 0.0) ** 2) ** 0.5
    if dx > 0 and dy > 0:
        dist = outside - radius
    elif dx > 0:
        dist = dx - radius
    elif dy > 0:
        dist = dy - radius
    else:
        dist = max(dx, dy)
    return max(0.0, min(1.0, 0.5 - dist))


def png_corners_transparent(rgba: bytes | bytearray, width: int, height: int) -> bool:
    for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1)):
        if rgba[(y * width + x) * 4 + 3] != 0:
            return False
    return True


def mask_png_rounded(data: bytes) -> bytes:
    """给方形 PNG 套上透明圆角蒙版；四角已透明的图标原样返回。"""
    width, height, rgba = decode_png_rgba(data)
    if png_corners_transparent(rgba, width, height):
        return data
    for y in range(height):
        py = y + 0.5
        row_base = y * width * 4
        for x in range(width):
            coverage = _rounded_coverage(x + 0.5, py, width, height)
            if coverage >= 1.0:
                continue
            idx = row_base + x * 4 + 3
            alpha = rgba[idx]
            if alpha == 0:
                continue
            rgba[idx] = int(round(alpha * coverage))
    return encode_png_rgba(width, height, rgba)


def ensure_rounded_png_file(path: Path | str) -> Path:
    """旧版保存的方形自定义图标在重建前就地补圆角（失败保持原样）。"""
    target = Path(path)
    try:
        data = target.read_bytes()
        masked = mask_png_rounded(data)
    except (OSError, ValueError, struct.error, zlib.error):
        return target
    if masked != data:
        write_atomic(target, masked)
    return target


def _ico_frames(data: bytes) -> list[tuple[int, bytes]]:
    if len(data) < 6:
        raise ValueError("ICO 过短")
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    if reserved != 0 or kind != 1:
        raise ValueError("不是 ICO 容器")
    frames: list[tuple[int, bytes]] = []
    for index in range(count):
        base = 6 + index * 16
        if base + 16 > len(data):
            raise ValueError("ICO 目录截断")
        width, _height, _c, _r, _p, _b, size, offset = struct.unpack(
            "<BBBBHHII", data[base : base + 16]
        )
        frames.append((width or 256, data[offset : offset + size]))
    return frames


def mask_ico_rounded(data: bytes) -> bytes:
    """给 ICO 每帧 PNG 套上圆角蒙版（无法解码的帧原样保留）。"""
    frames = _ico_frames(data)
    masked: list[tuple[int, bytes]] = []
    for size, blob in frames:
        try:
            blob = mask_png_rounded(blob)
        except (ValueError, struct.error, zlib.error):
            pass
        masked.append((size, blob))
    return build_ico(masked)


def ensure_rounded_ico_file(path: Path | str) -> Path:
    """旧版保存的方形 ICO 在创建/更新快捷方式前就地补圆角（失败保持原样）。"""
    target = Path(path)
    try:
        data = target.read_bytes()
        masked = mask_ico_rounded(data)
    except (OSError, ValueError, struct.error, zlib.error):
        return target
    if masked != data:
        write_atomic(target, masked)
    return target


def decode_base64(value: Any, *, max_bytes: int, label: str) -> bytes:
    """先按编码长度限体，再严格解 base64 并复核实测大小。"""
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} 不是合法 base64")
    max_encoded = max_bytes * 4 // 3 + 16
    if len(value) > max_encoded:
        raise ValueError(f"{label} 超过大小上限（{max_bytes} 字节）")
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"{label} 不是合法 base64") from None
    if not raw:
        raise ValueError(f"{label} 为空")
    if len(raw) > max_bytes:
        raise ValueError(f"{label} 超过大小上限（{max_bytes} 字节）")
    return raw


def validate_main_png(data: bytes) -> tuple[int, int]:
    """主图：只收 PNG，必须正方形且边长 64..2048。"""
    if len(data) > MAX_MAIN_PNG_BYTES:
        raise ValueError(f"图片超过大小上限（{MAX_MAIN_PNG_BYTES} 字节）")
    info = png_info(data)
    if info is None:
        raise ValueError("只接受 PNG 图片")
    width, height = info
    if width != height:
        raise ValueError(f"图片必须是正方形（当前 {width}×{height}）")
    if not (MIN_SIDE <= width <= MAX_SIDE):
        raise ValueError(f"边长必须在 {MIN_SIDE}..{MAX_SIDE} 之间（当前 {width}）")
    return width, height


def validate_ico_pngs(entries: Any, *, platform: str) -> list[tuple[int, bytes]]:
    """校验前端导出的六张尺寸 PNG；Windows 必须六张齐全。"""
    if entries is None:
        if platform == "windows":
            raise ValueError("缺少 ico_pngs（Windows 需要 16/32/48/64/128/256 六张）")
        return []
    if not isinstance(entries, list):
        raise ValueError("ico_pngs 必须是数组")
    parsed: list[tuple[int, bytes]] = []
    seen: set[int] = set()
    total = 0
    for item in entries:
        if not isinstance(item, dict):
            raise ValueError("ico_pngs 每项必须是对象")
        size = item.get("size")
        if isinstance(size, bool) or not isinstance(size, int):
            raise ValueError("ico_pngs 的 size 必须是整数")
        if size not in ICO_SIZES:
            raise ValueError(f"不支持的图标尺寸：{size}")
        if size in seen:
            raise ValueError(f"图标尺寸重复：{size}")
        seen.add(size)
        data = decode_base64(
            item.get("data_base64"), max_bytes=MAX_ICO_BYTES, label=f"{size}px 图标"
        )
        info = png_info(data)
        if info is None or info != (size, size):
            raise ValueError(f"{size}px 图标必须是 {size}×{size} PNG")
        total += len(data)
        if total > MAX_ICO_BYTES:
            raise ValueError(f"ICO 源图合计超过上限（{MAX_ICO_BYTES} 字节）")
        parsed.append((size, data))
    if platform == "windows" and seen != set(ICO_SIZES):
        missing = sorted(set(ICO_SIZES) - seen)
        raise ValueError(f"缺少图标尺寸：{missing}")
    parsed.sort(key=lambda pair: pair[0])
    return parsed


def build_ico(entries: list[tuple[int, bytes]]) -> bytes:
    """把 ``(size, png_bytes)`` 列表组装成 ICO 容器（每帧内嵌 PNG）。"""
    ordered = sorted(entries, key=lambda pair: pair[0])
    if not ordered:
        raise ValueError("ICO 至少需要一张图标")
    header = struct.pack("<HHH", 0, 1, len(ordered))
    offset = 6 + 16 * len(ordered)
    directory = bytearray()
    payload = bytearray()
    for size, data in ordered:
        dim = 0 if size >= 256 else size
        directory.extend(
            struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        )
        payload.extend(data)
        offset += len(data)
    return header + bytes(directory) + bytes(payload)


def parse_ico(data: bytes) -> list[dict[str, Any]]:
    """解析 ICO 目录（测试与自检用）：返回每帧尺寸 / 字节数 / PNG 宽高。"""
    if len(data) < 6:
        raise ValueError("ICO 过短")
    reserved, kind, count = struct.unpack("<HHH", data[:6])
    if reserved != 0 or kind != 1:
        raise ValueError("不是 ICO 容器")
    frames: list[dict[str, Any]] = []
    for index in range(count):
        base = 6 + index * 16
        if base + 16 > len(data):
            raise ValueError("ICO 目录截断")
        width, height, _colors, _res, _planes, _bpp, size, offset = struct.unpack(
            "<BBBBHHII", data[base : base + 16]
        )
        blob = data[offset : offset + size]
        info = png_info(blob)
        frames.append(
            {
                "width": width or 256,
                "height": height or 256,
                "bytes": size,
                "png": info,
            }
        )
    return frames


def write_icons(
    state_home: Path | str, png_bytes: bytes, ico_bytes: Optional[bytes]
) -> dict[str, str]:
    """原子写 ``app-icon.png`` / ``app-icon.ico``；返回落盘路径。"""
    home = Path(state_home)
    home.mkdir(parents=True, exist_ok=True)
    png_target = png_path(home)
    write_atomic(png_target, png_bytes)
    result = {"png": str(png_target)}
    ico_target = ico_path(home)
    if ico_bytes is not None:
        write_atomic(ico_target, ico_bytes)
        result["ico"] = str(ico_target)
    elif ico_target.exists():
        try:
            ico_target.unlink()
        except OSError:
            pass
    return result


def remove_icons(state_home: Path | str) -> list[str]:
    """删除自定义图标文件；返回实际删掉的路径列表。"""
    home = Path(state_home)
    removed: list[str] = []
    for target in (png_path(home), ico_path(home)):
        try:
            if target.exists():
                target.unlink()
                removed.append(str(target))
        except OSError:
            pass
    return removed


# --------------------------------------------------------------------------- #
# Windows 快捷方式（仅 Windows 生效；找不到桌面目录时全部降级为 no-op）
# --------------------------------------------------------------------------- #
def _ps_quote(text: str) -> str:
    """PowerShell 单引号字符串转义（单引号本身写两次）。"""
    return "'" + str(text).replace("'", "''") + "'"


def _run_powershell(script: str) -> str:
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        raise OSError(f"PowerShell 退出码 {completed.returncode}：{detail[:200]}")
    return (completed.stdout or "").strip()


def desktop_dir() -> Optional[Path]:
    """桌面目录：``TOXLIB_DESKTOP_DIR`` 覆盖优先，否则 Windows API（尊重 OneDrive 重定向）。"""
    override = os.environ.get("TOXLIB_DESKTOP_DIR")
    if override:
        return Path(override)
    if os.name != "nt":
        return None
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(260)
        # CSIDL_DESKTOPDIRECTORY = 0x0010
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buffer) != 0:
            return None
        text = buffer.value
        return Path(text) if text else None
    except Exception:
        return None


def shortcut_path() -> Optional[Path]:
    folder = desktop_dir()
    return (folder / SHORTCUT_NAME) if folder is not None else None


def shchangenotify() -> None:
    """通知 Explorer 刷新图标缓存（尽力调用，失败静默）。"""
    if os.name != "nt":
        return
    try:
        import ctypes

        # SHCNE_ASSOCCHANGED = 0x08000000, SHCNF_IDLIST = 0x0000
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def _shortcut_exists() -> Optional[Path]:
    lnk = shortcut_path()
    if lnk is None or not lnk.is_file():
        return None
    return lnk


def read_shortcut_icon(lnk: Path) -> str:
    """读已有快捷方式的 IconLocation（失败返回空串）。"""
    if not lnk.is_file():
        return ""
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        "Write-Output ([string]$sc.IconLocation)"
    )
    try:
        return _run_powershell(script).strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _icon_points_to(icon_location: str, ico: Path) -> bool:
    if not icon_location:
        return False
    stored = icon_location.split(",", 1)[0].strip().strip('"')
    if not stored:
        return False
    try:
        return os.path.normcase(str(Path(stored))) == os.path.normcase(str(ico))
    except (OSError, ValueError):
        return False


def shortcut_state(ico: Path) -> dict[str, Any]:
    """快捷方式是否存在，以及其 IconLocation 是否指向我们的 app-icon.ico。"""
    lnk = _shortcut_exists()
    if lnk is None:
        return {"exists": False, "custom": False, "path": ""}
    if os.name != "nt":
        return {"exists": True, "custom": False, "path": str(lnk)}
    location = read_shortcut_icon(lnk)
    return {
        "exists": True,
        # 只有 IconLocation 指向实际存在的 app-icon.ico 才算自定义（b-1035）。
        "custom": bool(_icon_points_to(location, ico) and ico.is_file()),
        "path": str(lnk),
    }


def update_shortcut_icon(ico: Path) -> dict[str, Any]:
    """已有快捷方式只改 IconLocation（保留其它字段）；不存在则不动。"""
    lnk = _shortcut_exists()
    if lnk is None:
        return {"exists": False, "updated": False, "path": ""}
    if os.name != "nt":
        return {"exists": True, "updated": False, "path": str(lnk)}
    # b-1035：ico 不存在时不写入指向不存在文件的 IconLocation。
    if not ico.is_file():
        return {
            "exists": True,
            "updated": False,
            "path": str(lnk),
            "reason": "missing_icon",
        }
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        f"$sc.IconLocation = {_ps_quote(str(ico) + ',0')}; "
        "$sc.Save()"
    )
    _run_powershell(script)
    shchangenotify()
    return {"exists": True, "updated": True, "path": str(lnk)}


def clear_shortcut_icon(ico: Path) -> dict[str, Any]:
    """若快捷方式图标指向我们的 app-icon.ico 则清空 IconLocation 并刷新。"""
    lnk = _shortcut_exists()
    if lnk is None:
        return {"exists": False, "cleared": False, "path": ""}
    if os.name != "nt":
        return {"exists": True, "cleared": False, "path": str(lnk)}
    location = read_shortcut_icon(lnk)
    if not _icon_points_to(location, ico):
        return {"exists": True, "cleared": False, "path": str(lnk)}
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        # WScript.Shell 对 IconLocation='' 会当成「不修改」；写 ",0"（空路径）才是实际清空。
        "$sc.IconLocation = ','; "
        "$sc.Save()"
    )
    _run_powershell(script)
    shchangenotify()
    return {"exists": True, "cleared": True, "path": str(lnk)}


def resolve_launcher_exe() -> Optional[Path]:
    """桌面快捷方式的目标 exe：``TOXLIB_LAUNCHER`` → ``<安装根>/toxlib.exe``（兼容旧 ``toxlib/toxlib.exe``）。"""
    env_launcher = os.environ.get("TOXLIB_LAUNCHER")
    if env_launcher:
        candidate = Path(env_launcher).expanduser()
        return candidate if candidate.is_file() else None
    try:
        from adapters import updater

        install = updater.resolve_install_dir()
    except Exception:
        return None
    if install is None:
        return None
    for candidate in (
        Path(install) / "toxlib.exe",
        Path(install) / "toxlib" / "toxlib.exe",
    ):
        if candidate.is_file():
            return candidate
    return None


def create_shortcut(
    target_exe: Path, *, ico: Optional[Path] = None
) -> dict[str, Any]:
    """在桌面创建 ``toxlib.lnk``（目标 exe 必须存在）；写后刷新图标缓存。"""
    folder = desktop_dir()
    if folder is None:
        raise OSError("找不到桌面目录")
    folder.mkdir(parents=True, exist_ok=True)
    lnk = folder / SHORTCUT_NAME
    working = folder
    try:
        import tempfile

        # 与 installer 同规则：起点若落在安装根内，改用临时目录。
        # b-1120 A1：根级 toxlib.exe 的 parent 就是安装根；旧布局才是 parent.parent。
        root = target_exe.parent
        if not (root / "adapters" / "ui" / "server.py").is_file() and (
            root.parent / "adapters" / "ui" / "server.py"
        ).is_file():
            root = root.parent
        if working.resolve().is_relative_to(root.resolve()):
            working = Path(tempfile.gettempdir())
    except OSError:
        pass
    script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_quote(str(lnk))}); "
        f"$sc.TargetPath = {_ps_quote(str(target_exe))}; "
        f"$sc.WorkingDirectory = {_ps_quote(str(working))}; "
        "$sc.Description = 'toxlib'; "
    )
    use_ico = ico if ico is not None and Path(ico).is_file() else None
    if use_ico is not None:
        script += f"$sc.IconLocation = {_ps_quote(str(use_ico) + ',0')}; "
    script += "$sc.Save()"
    _run_powershell(script)
    if not lnk.is_file():
        raise OSError(f"快捷方式没有创建成功：{lnk}")
    shchangenotify()
    return {"created": True, "path": str(lnk)}


__all__ = [
    "ICON_FILENAME",
    "ICO_FILENAME",
    "ICO_SIZES",
    "MAX_MAIN_PNG_BYTES",
    "MAX_ICO_BYTES",
    "platform_name",
    "png_path",
    "ico_path",
    "png_info",
    "decode_base64",
    "validate_main_png",
    "validate_ico_pngs",
    "build_ico",
    "parse_ico",
    "write_icons",
    "remove_icons",
    "desktop_dir",
    "shortcut_path",
    "shchangenotify",
    "read_shortcut_icon",
    "shortcut_state",
    "update_shortcut_icon",
    "clear_shortcut_icon",
    "resolve_launcher_exe",
    "create_shortcut",
]
