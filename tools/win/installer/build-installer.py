#!/usr/bin/env python3
"""构建 Windows 首装下载器 ``dist/toxlib-installer.exe``（b-919，分发施工批②）。

用法::

    python tools/win/installer/build-installer.py

产物（``dist/`` 已 gitignore，不进仓）：

    dist/toxlib-installer.exe   首装下载器（PyInstaller onefile，内嵌 uv.exe + toxlib/ 目录）
    dist/toxlib-installer.ico   从 tools/mac/launcher/AppIcon.png 生成的图标

依赖：PyInstaller 6.21.0（构建机私有）。``uv.exe`` 构建时下载并缓存到
``dist/uv.exe``；``dist/toxlib/``（onedir 薄壳目录）由批①的 ``build-launcher.py`` 产出。

图标生成走共享模块 ``tools/win/ico_gen.py``（与薄壳同一份，禁止两份 ICO 逻辑）。
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
import pathlib
from urllib.parse import urljoin

Path = pathlib.Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
DIST = ROOT / "dist"
WORK = ROOT / "build" / "installer"
ENTRY = HERE / "installer.py"
UNINSTALLER_ENTRY = HERE / "uninstaller.py"
ICON_SRC = ROOT / "tools" / "mac" / "launcher" / "AppIcon.png"
ICO_GEN = ROOT / "tools" / "win" / "ico_gen.py"
LAUNCHER_DIR = DIST / "toxlib"
DEPENDENCY_PROBE = ROOT / "adapters" / "dependency_probe.py"
UV_EXE = DIST / "uv.exe"
UV_INDEX = "https://pypi.tuna.tsinghua.edu.cn/simple/uv/"
UV_WHEEL_PATTERN = re.compile(
    r'href="([^"]*uv-[0-9][^"]*-py3-none-win_amd64\.whl[^"]*)"'
)


def _version() -> str:
    text = (ROOT / "core" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'^\s*TOOL_VERSION_NUMBER\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else "0.0.0"


def _installer_version() -> str:
    text = ENTRY.read_text(encoding="utf-8")
    match = re.search(r'^INSTALLER_VERSION\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else ""


def _dependency_probe_hidden_imports(path: Path = DEPENDENCY_PROBE) -> list[str]:
    """b-1199：``dependency_probe.py`` 是运行时经 importlib 动态加载的，PyInstaller 静态分析
    看不到它的 import；解析其全部 import（含函数内）补 ``--hidden-import``。否则如 ``glob``
    不会进 PYZ/内在解压目录，冻结态 ``exec_module`` 抛 ModuleNotFoundError 被吞成 module_missing。
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return []
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".")[0])
    builtins = set(sys.builtin_module_names)
    return sorted(
        name for name in names if name and name != "__future__" and name not in builtins
    )


def _dependency_probe_pyinstaller_args(path: Path = DEPENDENCY_PROBE) -> list[str]:
    """把 dependency_probe 的运行时 import 转成 PyInstaller ``--hidden-import`` 参数。"""
    args: list[str] = []
    for name in _dependency_probe_hidden_imports(path):
        args += ["--hidden-import", name]
    return args


def _installer_pyinstaller_command(
    python: str,
    *,
    dist: Path,
    work: Path,
    uv: Path,
    uninstaller: Path,
    launcher: Path,
    icon: Path | None = None,
    version_file: Path | None = None,
    probe: Path = DEPENDENCY_PROBE,
) -> list[str]:
    """组装主安装器 PyInstaller 命令行（纯函数，供测试核对打包参数）。"""
    command = [
        python,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        # GUI 子系统：Windows 根本不分配控制台，双击不会出现黑框（b-929）。
        # stdout 为 None 由 installer.py 的 _ensure_stdio() / --log-file 兜底。
        "--windowed",
        "--noupx",
        "--bootloader-ignore-signals",
        "--name",
        "toxlib-installer",
        "--distpath",
        str(dist),
        "--workpath",
        str(work / "build"),
        "--specpath",
        str(work),
        # 首装时目标机还没有 uv 与薄壳，二者都必须内嵌（onefile 解压到 _MEIPASS）。
        # b-930：薄壳是 onedir 目录，按目录内嵌到 _MEIPASS/toxlib/（约 20.8MB）。
        "--add-data",
        f"{uv}{os.pathsep}.",
        "--add-data",
        f"{uninstaller}{os.pathsep}.",
        "--add-data",
        f"{launcher}{os.pathsep}toxlib",
        # b-1086：依赖探测模块（纯标准库）随安装器内嵌，首装前即可扫描本机 Python/R。
        "--add-data",
        f"{probe}{os.pathsep}.",
    ]
    # b-1199：动态加载的 dependency_probe.py 的 import（如 glob）必须显式 hidden-import。
    command += _dependency_probe_pyinstaller_args(probe)
    if icon is not None and icon.is_file():
        command += ["--icon", str(icon)]
    if version_file is not None and version_file.is_file():
        command += ["--version-file", str(version_file)]
    command.append(str(ENTRY))
    return command


def _version_tuple(version: str) -> tuple[int, int, int, int]:
    parts = []
    for item in version.split(".")[:4]:
        digits = re.match(r"\d+", item)
        parts.append(int(digits.group(0)) if digits else 0)
    parts += [0] * (4 - len(parts))
    return tuple(parts)  # type: ignore[return-value]


def _write_version_file(target: Path, version: str) -> bool:
    quad = _version_tuple(version)
    text = f"""\
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={quad!r},
    prodvers={quad!r},
    mask=0x3f,
    flags=0x0,
    OS=0x4,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable('040904B0', [
        StringStruct('CompanyName', 'toxlib'),
        StringStruct('FileDescription', 'toxlib installer'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', 'toxlib-installer'),
        StringStruct('OriginalFilename', 'toxlib-installer.exe'),
        StringStruct('ProductName', 'toxlib'),
        StringStruct('ProductVersion', '{version}')
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    try:
        target.write_text(text, encoding="utf-8")
        return True
    except OSError as exc:
        print(f"提示：写版本资源文件失败（{exc}），exe 将不带版本号")
        return False


def _build_icon(target: Path) -> bool:
    if not ICO_GEN.is_file():
        print(f"提示：找不到 {ICO_GEN}，使用默认图标")
        return False
    result = subprocess.run(
        [sys.executable, str(ICO_GEN), "--src", str(ICON_SRC), "--out", str(target)]
    )
    return result.returncode == 0 and target.is_file()


def _parse_uv_wheel(index_html: str, index_url: str = UV_INDEX) -> tuple[str, str] | None:
    """从 PyPI simple 索引取 last win_amd64 wheel 的 URL 与 ``#sha256=``。"""
    matches = UV_WHEEL_PATTERN.findall(index_html or "")
    if not matches:
        return None
    raw = matches[-1]
    url_part, _, fragment = raw.partition("#")
    sha_match = re.search(r"(?:^|[&#])sha256=([0-9a-fA-F]{64})", fragment or raw)
    if not sha_match:
        return None
    return urljoin(index_url, url_part), sha_match.group(1).lower()


def _download_uv_wheel(target: Path) -> bool:
    """从 TUNA PyPI 取 uv 的 win_amd64 wheel，按索引 sha256 校验后解出 uv.exe。"""
    try:
        with urllib.request.urlopen(UV_INDEX, timeout=30) as response:
            index = response.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError) as exc:
        print(f"提示：取 uv 简单索引失败（{exc}）")
        return False
    parsed = _parse_uv_wheel(index)
    if parsed is None:
        print("提示：简单索引里没找到 uv 的 win_amd64 wheel，或缺少 sha256 校验值")
        return False
    wheel_url, expected_sha = parsed
    handle_fd, temp_name = tempfile.mkstemp(prefix="uv-", suffix=".whl", dir=str(target.parent))
    os.close(handle_fd)
    temp = Path(temp_name)
    try:
        print(f"下载 uv wheel：{wheel_url}（sha256 {expected_sha}）")
        digest = hashlib.sha256()
        with urllib.request.urlopen(wheel_url, timeout=120) as response, temp.open("wb") as out:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                out.write(chunk)
        actual_sha = digest.hexdigest().lower()
        if actual_sha != expected_sha:
            print(
                f"提示：uv wheel sha256 校验失败（期望 {expected_sha}，实际 {actual_sha}）",
                file=sys.stderr,
            )
            return False
        with zipfile.ZipFile(temp) as wheel:
            members = [n for n in wheel.namelist() if n.endswith("scripts/uv.exe")]
            if not members:
                print("提示：wheel 里没有 scripts/uv.exe")
                return False
            target.write_bytes(wheel.read(members[0]))
        return True
    except (urllib.error.URLError, OSError, zipfile.BadZipFile) as exc:
        print(f"提示：下载/解出 uv.exe 失败（{exc}）")
        return False
    finally:
        try:
            temp.unlink()
        except OSError:
            pass


def _ensure_uv() -> Path | None:
    DIST.mkdir(parents=True, exist_ok=True)
    if UV_EXE.is_file():
        print(f"uv：复用缓存 {UV_EXE}")
        return UV_EXE
    explicit = os.environ.get("TOXLIB_UV_EXE")
    found = shutil.which("uv")
    source = Path(explicit) if explicit and Path(explicit).is_file() else (
        Path(found) if found else None
    )
    if source is not None:
        shutil.copy2(source, UV_EXE)
        print(f"uv：从 {source} 复制到 {UV_EXE}")
        return UV_EXE
    if _download_uv_wheel(UV_EXE):
        print(f"uv：已下载到 {UV_EXE}")
        return UV_EXE
    return None


def _build_uninstaller(
    python: str, dist: Path, work: Path, icon: Path | None
) -> Path | None:
    """构建独立图形卸载器 ``dist/uninstaller.exe``（随后内嵌进安装器）。"""
    if not UNINSTALLER_ENTRY.is_file():
        print(f"缺少 {UNINSTALLER_ENTRY}", file=sys.stderr)
        return None
    command = [
        python,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--windowed",
        "--noupx",
        "--bootloader-ignore-signals",
        "--name",
        "uninstaller",
        "--distpath",
        str(dist),
        "--workpath",
        str(work / "build-uninstaller"),
        "--specpath",
        str(work),
    ]
    if icon is not None and icon.is_file():
        command += ["--icon", str(icon)]
    command.append(str(UNINSTALLER_ENTRY))
    print("构建卸载器：", " ".join(command))
    result = subprocess.run(command)
    if result.returncode != 0:
        print(
            f"PyInstaller 构建卸载器失败（退出码 {result.returncode}）", file=sys.stderr
        )
        return None
    out = dist / "uninstaller.exe"
    if not out.is_file():
        print(f"构建结束但没找到 {out}", file=sys.stderr)
        return None
    return out


def main(argv: list[str] | None = None) -> int:
    global DIST, UV_EXE
    parser = argparse.ArgumentParser(description="构建 dist/toxlib-installer.exe")
    parser.add_argument("--dist", default=str(DIST), help="产物目录")
    parser.add_argument(
        "--python", default=sys.executable, help="用于构建的解释器（需装 PyInstaller 6.21.0）"
    )
    args = parser.parse_args(argv)

    dist = Path(args.dist)
    work = WORK
    dist.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    DIST = dist
    UV_EXE = dist / "uv.exe"
    launcher = dist / "toxlib"

    try:
        subprocess.run(
            [args.python, "-m", "PyInstaller", "--version"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError):
        print(
            f"{args.python} 没有可用的 PyInstaller。先装："
            f"{args.python} -m pip install pyinstaller==6.21.0",
            file=sys.stderr,
        )
        return 2

    version = _version()
    installer_version = _installer_version()
    if installer_version != version:
        print(
            f"版本漂移：installer.py 的 INSTALLER_VERSION={installer_version!r} "
            f"与 core/version.py 的 TOOL_VERSION_NUMBER={version!r} 不一致，拒绝构建。",
            file=sys.stderr,
        )
        return 2
    print(f"版本：{version}")

    if not (launcher / "toxlib.exe").is_file() or not (launcher / "_internal").is_dir():
        print(
            f"缺少 {launcher / 'toxlib.exe'} 或 {launcher / '_internal'}："
            "先运行 python tools/win/launcher/build-launcher.py",
            file=sys.stderr,
        )
        return 2
    if not DEPENDENCY_PROBE.is_file():
        print(f"缺少依赖探测模块：{DEPENDENCY_PROBE}", file=sys.stderr)
        return 2
    uv = _ensure_uv()
    if uv is None:
        print("无法准备 uv.exe（构建所需），终止。", file=sys.stderr)
        return 2

    icon = dist / "toxlib-installer.ico"
    has_icon = _build_icon(icon)

    uninstaller = _build_uninstaller(
        args.python, dist, work, icon if has_icon else None
    )
    if uninstaller is None:
        print("无法构建 uninstaller.exe，终止。", file=sys.stderr)
        return 2

    version_file = work / "version_info.txt"
    has_version_file = _write_version_file(version_file, version)

    command = _installer_pyinstaller_command(
        args.python,
        dist=dist,
        work=work,
        uv=uv,
        uninstaller=uninstaller,
        launcher=launcher,
        icon=icon if has_icon else None,
        version_file=version_file if has_version_file else None,
    )

    print("构建：", " ".join(command))
    result = subprocess.run(command)
    if result.returncode != 0:
        print(f"PyInstaller 失败（退出码 {result.returncode}）", file=sys.stderr)
        return result.returncode

    exe = dist / "toxlib-installer.exe"
    if not exe.is_file():
        print(f"构建结束但没找到 {exe}", file=sys.stderr)
        return 1
    print(f"built {exe}")
    print(f"  size={exe.stat().st_size}")
    print(f"  version={version}")
    print(f"  icon={'toxlib-installer.ico' if has_icon else '默认'}")
    print("  embedded=[uv.exe, uninstaller.exe, toxlib/, dependency_probe.py]")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
