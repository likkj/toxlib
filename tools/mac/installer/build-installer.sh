#!/bin/sh
# 构建 toxlib 安装器（macOS，b-658；b-662 加图形向导）。
#
#   sh tools/mac/installer/build-installer.sh [输出目录，默认 <仓库>/dist]
#
# 产物：
#   <输出目录>/toxlib-installer                        ← CLI（swiftc 编的 Mach-O）
#   <输出目录>/ToxlibInstaller.app/Contents/MacOS/toxlib-installer
#                                                    ← 同一个二进制装进 .app；
#                                                      双击（无参数）开 SwiftUI 向导
#
# 只用系统框架（Foundation / CryptoKit / URLSession / SwiftUI / AppKit），不引第三方依赖。
# 注意顺序（b-658 实测）：先写 Info.plist 再 codesign，否则报 bundle format unrecognized。
set -eu

HERE=$(cd "$(dirname "$0")" && pwd -P)
ROOT=$(cd "$HERE/../../.." && pwd -P)
OUTDIR=${1:-"$ROOT/dist"}
APP="$OUTDIR/ToxlibInstaller.app"

# b-718：安装器 .app 的版本从 core/version.py 派生（与 launcher/build-app.sh 同法），
# 并校验 Swift 里的 kInstallerVersion 与之相同 —— 后者是编译期常量读不到 Python，
# 发布时人工同步；不一致则拒绝构建，避免 Finder 显示的版本与 `--version` 输出漂移。
VERSION=$(sed -n "s/^[[:space:]]*TOOL_VERSION_NUMBER[[:space:]]*=[[:space:]]*[\"']\([^\"']*\)[\"'].*/\1/p" "$ROOT/core/version.py" 2>/dev/null | head -n 1)
[ -n "$VERSION" ] || VERSION="0.0.0"
SWIFT_VERSION=$(sed -n 's/^let kInstallerVersion = "\([^"]*\)".*/\1/p' "$HERE/ToxlibInstaller.swift" | head -n 1)
if [ "$SWIFT_VERSION" != "$VERSION" ]; then
    echo "版本不一致：ToxlibInstaller.swift 的 kInstallerVersion=$SWIFT_VERSION，core/version.py=$VERSION" >&2
    echo "发布前把两者同步（b-718）。" >&2
    exit 2
fi

if ! command -v swiftc >/dev/null 2>&1; then
    echo "需要 Xcode Command Line Tools：xcode-select --install" >&2
    exit 2
fi

mkdir -p "$OUTDIR"
swiftc -O -swift-version 5 \
    -framework Foundation -framework SwiftUI -framework AppKit \
    "$HERE/ToxlibInstaller.swift" \
    "$HERE/InstallerGUI.swift" \
    -o "$OUTDIR/toxlib-installer"

codesign --force --sign - "$OUTDIR/toxlib-installer" >/dev/null 2>&1 || true

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$OUTDIR/toxlib-installer" "$APP/Contents/MacOS/toxlib-installer"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleName</key><string>ToxlibInstaller</string>
    <key>CFBundleDisplayName</key><string>toxlib 安装向导</string>
    <key>CFBundleIdentifier</key><string>local.toxlib.installer</string>
    <key>CFBundleExecutable</key><string>toxlib-installer</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>$VERSION</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>12.0</string>
    <key>NSHighResolutionCapable</key><true/>
    <!-- 发布源默认是 GitHub Releases（HTTPS）：https://github.com/likkj/toxlib/releases/latest/download。
         这段 ATS 放开只用于自架明文 HTTP 的遗留/自定义源；NSAllowsLocalNetworking
         实测放行不了 CGNAT 段（仍报 -1022），所以整段放开。自用、不上架。 -->
    <key>NSAppTransportSecurity</key>
    <dict>
        <key>NSAllowsArbitraryLoads</key><true/>
    </dict>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || \
    echo "提示：ad-hoc 签名失败（可忽略；需要时手动 codesign --force --deep --sign - \"$APP\"）"

echo "built $OUTDIR/toxlib-installer"
echo "built $APP"
echo "  双击 .app 开图形向导；带参数运行 .app/Contents/MacOS/toxlib-installer 走 CLI"
