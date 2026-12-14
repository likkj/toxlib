#!/usr/bin/env python3
"""构建 Windows 软件本体薄壳 ``dist/toxlib/``（b-915；b-930 改 onedir）。

对标 ``tools/mac/launcher/build-app.sh``：只把启动器打成一个**目录**，**不打包项目
代码、不打包 Python 依赖**。软件本体仍然在 ``<仓库>\\.venv`` 里，exe 只负责找根、
启动 ``python -m adapters.ui``、转发参数与退出码。

b-941：``--console`` 改 ``--windowed``。Console 子系统会让 Windows 在双击启动时
分配一个常驻控制台（GUI 背后多一个终端窗口，b-940 实测）；GUI 子系统根本不分配。

b-930：由 onefile 改为 onedir。onefile 的引导器父进程会继承并始终持有启动时的 CWD，
子进程再 ``chdir`` 也解不掉（b-928 实测），安装根内的薄壳因此挡住软件内更新的整根
rename。onedir 没有引导器父进程（单进程），``ToxlibLauncher.py`` 自身的 ``chdir``
就能把安装根释放掉。

用法::

    python tools/win/launcher/build-launcher.py

产物：

    dist/toxlib/toxlib.exe          启动器（PyInstaller onedir）
    dist/toxlib/_internal/          运行时依赖目录（与 exe 同目录）
    dist/toxlib/installdir.txt      exe 同级的源码目录占位指针（b-1016：不含构建机路径，安装时由 installer 重写）
    dist/Toxlib.ico                 从 tools/mac/launcher/AppIcon.png 生成的图标（可降级）

图标与版本资源都是「尽力」：任一步失败只降级并打印提示，构建本身不失败。
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
LAUNCHER = HERE / "ToxlibLauncher.py"
ICON_SRC = ROOT / "tools" / "mac" / "launcher" / "AppIcon.png"

#: dist/toxlib/installdir.txt 的占位符（b-1016）：构建产物不得携带构建机绝对路径；
#: 安装时 installer.step_shell 会把它重写为安装根。只含字母/下划线，非绝对路径。
INSTALLDIR_PLACEHOLDER = "__TOXLIB_INSTALL_DIR__"

# 图标生成抽到共享模块 tools/win/ico_gen.py（b-919）：薄壳与首装下载器共用一份，
# 避免两份 ICO 逻辑。重构前后产物字节一致（同源同算法）。
sys.path.insert(0, str(HERE.parent))
from ico_gen import build_icon  # noqa: E402


def _version() -> str:
    text = (ROOT / "core" / "version.py").read_text(encoding="utf-8")
    match = re.search(r'^\s*TOOL_VERSION_NUMBER\s*=\s*"([^"]+)"', text, re.MULTILINE)
    return match.group(1) if match else "0.0.0"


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
        StringStruct('FileDescription', 'toxlib launcher'),
        StringStruct('FileVersion', '{version}'),
        StringStruct('InternalName', 'toxlib'),
        StringStruct('OriginalFilename', 'toxlib.exe'),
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建 dist/toxlib/（Windows 薄壳，onedir）")
    parser.add_argument("--dist", default=str(ROOT / "dist"), help="产物目录")
    parser.add_argument("--work", default=str(ROOT / "build" / "launcher"), help="PyInstaller 工作目录")
    parser.add_argument("--python", default=sys.executable, help="用于构建的解释器（需装 PyInstaller 6.21.0）")
    args = parser.parse_args(argv)

    dist = Path(args.dist)
    work = Path(args.work)
    dist.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)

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
    print(f"版本：{version}")

    icon = dist / "Toxlib.ico"
    has_icon = build_icon(ICON_SRC, icon)

    version_file = work / "version_info.txt"
    has_version_file = _write_version_file(version_file, version)

    command = [
        args.python,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        # b-930：onedir。onefile 的引导器父进程会持有启动时的 CWD，挡住安装根 rename；
        # onedir 是单进程，ToxlibLauncher.py 自身的 chdir 就能解掉占用（b-928 实测）。
        "--onedir",
        # b-941：GUI 子系统。--console 会让 Windows 给本壳分配控制台——双击后 GUI
        # 背后多一个常驻终端窗口（b-940 实测）；--windowed 根本不分配。子进程一侧
        # 用 CREATE_NO_WINDOW 隐藏控制台，见 ToxlibLauncher.py。
        "--windowed",
        "--noupx",
        # --bootloader-ignore-signals 是 onefile 引导器父进程的开关（父进程收到
        # Ctrl+C/Ctrl+Break 时转发还是忽略，见 PyInstaller feature-notes）。
        # onedir 没有引导器父进程；b-941 起启动器也不再安装 SetConsoleCtrlHandler
        # （GUI 子系统无控制台，放弃 Ctrl+C 转发），该开关更没有意义。
        "--name",
        "toxlib",
        "--distpath",
        str(dist),
        "--workpath",
        str(work / "build"),
        "--specpath",
        str(work),
    ]
    if has_icon:
        command += ["--icon", str(icon)]
    if has_version_file:
        command += ["--version-file", str(version_file)]
    command.append(str(LAUNCHER))

    print("构建：", " ".join(command))
    result = subprocess.run(command)
    if result.returncode != 0:
        print(f"PyInstaller 失败（退出码 {result.returncode}）", file=sys.stderr)
        return result.returncode

    exe = dist / "toxlib" / "toxlib.exe"
    if not exe.is_file():
        print(f"构建结束但没找到 {exe}", file=sys.stderr)
        return 1

    # 指针必须与 exe 同级（ToxlibLauncher._pointer_dir() 读 _exe_dir()/installdir.txt）；
    # onedir 下 exe 在 <dist>/toxlib/ 里，所以指针也写进该目录。
    # b-1016：不写构建机绝对路径，只写占位符；安装时 installer.step_shell 重写为安装根。
    (exe.parent / "installdir.txt").write_text(
        INSTALLDIR_PLACEHOLDER + "\n", encoding="utf-8"
    )
    total = sum(p.stat().st_size for p in exe.parent.rglob("*") if p.is_file())
    print(f"built {exe}")
    print(f"  shape=onedir dir={exe.parent}")
    print(f"  size={exe.stat().st_size} total={total}")
    print(f"  version={version}")
    print(f"  icon={'Toxlib.ico' if has_icon else '默认'}")
    print(f"  installdir={INSTALLDIR_PLACEHOLDER}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
