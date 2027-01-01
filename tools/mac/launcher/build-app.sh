#!/bin/sh
# 构建 Toxlib.app 薄壳（macOS，b-655；b-694 参数化 + 图标）。
#
#   sh tools/mac/launcher/build-app.sh [输出目录，默认 <仓库>/dist]
#   sh tools/mac/launcher/build-app.sh --output DIR [--app-name NAME]
#                                      [--version V] [--install-dir DIR]
#                                      [--icon PATH]
#
# 产物：<输出目录>/<app-name，默认 Toxlib.app>
#   Contents/MacOS/toxlib         ← swiftc 编的 Mach-O（脚本壳会被 Launch Constraint 拒）
#   Contents/MacOS/toxlib-py      ← b-1700 F1（P6）→ <install-dir>/.venv/bin/python 软链，
#                                    薄壳最终 execv 它，进程身份归 Toxlib.app（Dock 显示 toxlib）
#   Contents/Resources/installdir ← 运行时的源码目录，双击时据此找源码与 .venv
#   Contents/Resources/AppIcon.icns（有 sips + iconutil 时；否则 AppIcon.png）
#   Contents/Info.plist
#
# 运行期找仓库根的顺序：$TOXLIB_HOME > Resources/installdir > ~/toxlib
# （installdir 只影响默认值；换目录后设 TOXLIB_HOME 即可，不必重新构建）。
#
# b-694 修掉三个坑：
#   1. 产物名不再写死小写 toxlib.app —— 默认 Toxlib.app（APFS 大小写不敏感，
#      写错名会 rm -rf 掉现有 Toxlib.app）；
#   2. CFBundleShortVersionString 不再写死 —— 取 --version，缺省读 core/version.py；
#   3. installdir 不再无条件写脚本所在仓根 —— --install-dir 可显式指定。
set -eu

HERE=$(cd "$(dirname "$0")" && pwd -P)
ROOT=$(cd "$HERE/../../.." && pwd -P)

OUT="$ROOT/dist"
APP_NAME="Toxlib.app"
VERSION=""
INSTALL_DIR=""
ICON_ARG=""

usage() {
    sed -n '2,20p' "$0" | sed 's/^# \{0,1\}//'
}

while [ $# -gt 0 ]; do
    case "$1" in
        --output)      [ $# -ge 2 ] || { echo "--output 需要目录" >&2; exit 2; }; OUT=$2; shift 2 ;;
        --output=*)    OUT=${1#*=}; shift ;;
        --app-name)    [ $# -ge 2 ] || { echo "--app-name 需要名字" >&2; exit 2; }; APP_NAME=$2; shift 2 ;;
        --app-name=*)  APP_NAME=${1#*=}; shift ;;
        --version)     [ $# -ge 2 ] || { echo "--version 需要版本号" >&2; exit 2; }; VERSION=$2; shift 2 ;;
        --version=*)   VERSION=${1#*=}; shift ;;
        --install-dir) [ $# -ge 2 ] || { echo "--install-dir 需要目录" >&2; exit 2; }; INSTALL_DIR=$2; shift 2 ;;
        --install-dir=*) INSTALL_DIR=${1#*=}; shift ;;
        --icon)        [ $# -ge 2 ] || { echo "--icon 需要图片路径" >&2; exit 2; }; ICON_ARG=$2; shift 2 ;;
        --icon=*)      ICON_ARG=${1#*=}; shift ;;
        -h|--help)     usage; exit 0 ;;
        -*)            echo "未知参数：$1" >&2; exit 2 ;;
        *)             OUT=$1; shift ;;
    esac
done

if [ -z "$VERSION" ]; then
    VERSION=$(sed -n "s/^[[:space:]]*TOOL_VERSION_NUMBER[[:space:]]*=[[:space:]]*[\"']\([^\"']*\)[\"'].*/\1/p" "$ROOT/core/version.py" 2>/dev/null | head -n 1)
    [ -n "$VERSION" ] || VERSION="0.0.0"
fi
[ -n "$INSTALL_DIR" ] || INSTALL_DIR="$ROOT"

APP="$OUT/$APP_NAME"

if ! command -v swiftc >/dev/null 2>&1; then
    echo "需要 Xcode Command Line Tools：xcode-select --install（或装完整 Xcode）" >&2
    exit 2
fi

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -swift-version 5 -framework Foundation \
    "$HERE/ToxlibLauncher.swift" \
    -o "$APP/Contents/MacOS/toxlib"

# ---------------------------------------------------------------------------
# 图标：源仓库里只放 AppIcon.png；.icns 由本机 sips + iconutil 现场生成。
# 缺工具时降级为直接拷 PNG；连 PNG 都没有就跳过（不建图标，不失败）。
# ---------------------------------------------------------------------------
ICON_FILE=""
ICON_SRC="${ICON_ARG:-$HERE/AppIcon.png}"
ICON_DST="$APP/Contents/Resources"
if [ -f "$ICON_SRC" ]; then
    cp "$ICON_SRC" "$ICON_DST/AppIcon.png"
    ICON_FILE="AppIcon.png"
    if command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
        ICON_TMP=$(mktemp -d "${TMPDIR:-/tmp}/toxlib-icon.XXXXXX")
        ICONSET="$ICON_TMP/AppIcon.iconset"
        mkdir -p "$ICONSET"
        icon_ok=1
        for pair in \
            "16 icon_16x16" "32 icon_16x16@2x" \
            "32 icon_32x32" "64 icon_32x32@2x" \
            "128 icon_128x128" "256 icon_128x128@2x" \
            "256 icon_256x256" "512 icon_256x256@2x" \
            "512 icon_512x512" "1024 icon_512x512@2x"
        do
            set -- $pair
            if ! sips -z "$1" "$1" "$ICON_SRC" --out "$ICONSET/$2.png" >/dev/null 2>&1; then
                icon_ok=0
                break
            fi
        done
        if [ "$icon_ok" = 1 ] && iconutil -c icns "$ICONSET" -o "$ICON_DST/AppIcon.icns" >/dev/null 2>&1; then
            ICON_FILE="AppIcon.icns"
            rm -f "$ICON_DST/AppIcon.png"
        else
            echo "提示：生成 .icns 失败，降级为 Resources/AppIcon.png"
        fi
        rm -rf "$ICON_TMP"
    else
        echo "提示：没有 sips/iconutil，图标降级为 Resources/AppIcon.png"
    fi
else
    echo "提示：找不到 $ICON_SRC，本次不写应用图标"
fi

ICON_PLIST=""
if [ -n "$ICON_FILE" ]; then
    ICON_PLIST="    <key>CFBundleIconFile</key><string>$ICON_FILE</string>"
fi

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>toxlib</string>
    <key>CFBundleDisplayName</key><string>toxlib</string>
    <key>CFBundleIdentifier</key><string>local.toxlib.app</string>
    <key>CFBundleExecutable</key><string>toxlib</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>1</string>
$ICON_PLIST
    <!-- b-1707：新薄壳协议标记（updater.app_needs_launcher_upgrade 用它判新旧薄壳；
         不用二进制字面量扫描——Swift 小字符串内联优化后产物里没有 toxlib-py 字面量）。 -->
    <key>ToxlibLauncherProtocol</key><string>p6-execv</string>
    <key>LSMinimumSystemVersion</key><string>11.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <!-- b-664：主窗口 WKWebView 加载 http://127.0.0.1:<端口>。macOS 27.2 实测 loopback
         本来就豁免 ATS（无例外也能加载），这里显式声明「只用本地网络例外」作为防御：
         未来系统收紧或改绑局域网地址时不至于白屏；不放开公网明文。 -->
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsLocalNetworking</key><true/>
    </dict>
</dict>
</plist>
PLIST

printf '%s\n' "$INSTALL_DIR" > "$APP/Contents/Resources/installdir"

# b-1700 F1（P6）：Contents/MacOS/toxlib-py → <install-dir>/.venv/bin/python 软链。
# 薄壳最终 execv 该软链（CFBundleExecutable 仍是 toxlib）；缺 .venv 时只提示不失败，
# 薄壳启动时还会尝试 /bin/ln -sf 自愈，失败才回退旧的 Process spawn。
PYTHON_LINK_TARGET="$INSTALL_DIR/.venv/bin/python"
if [ -x "$PYTHON_LINK_TARGET" ]; then
    ln -sf "$PYTHON_LINK_TARGET" "$APP/Contents/MacOS/toxlib-py"
else
    echo "提示：$PYTHON_LINK_TARGET 不存在，未创建 Contents/MacOS/toxlib-py 软链（薄壳启动时会自愈）"
fi

# 本机自用：ad-hoc 签名（Sequoia 对完全未签名的 .app 更激进）。失败不算构建失败。
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || \
    echo "提示：ad-hoc 签名失败（可忽略；需要时手动 codesign --force --deep --sign - \"$APP\"）"

echo "built $APP"
echo "  version=$VERSION"
echo "  installdir=$INSTALL_DIR"
echo "  python-link=$APP/Contents/MacOS/toxlib-py"
echo "  icon=${ICON_FILE:-无}"
echo "  首次打开若被 Gatekeeper 拦：右键 → 打开，或 xattr -dr com.apple.quarantine \"$APP\""
