#!/bin/sh
# 构建 toxlib-fetcher（macOS 下载器，b-655）。
#
#   sh tools/mac/fetcher/build-fetcher.sh [输出文件，默认 <仓库>/dist/toxlib-fetcher]
#
# 产物是 swiftc 编的 Mach-O；下载器不用 shell 脚本（见 ToxlibFetcher.swift 头注释）。
set -eu

HERE=$(cd "$(dirname "$0")" && pwd -P)
ROOT=$(cd "$HERE/../../.." && pwd -P)
OUT=${1:-"$ROOT/dist/toxlib-fetcher"}

if ! command -v swiftc >/dev/null 2>&1; then
    echo "需要 Xcode Command Line Tools：xcode-select --install（或装完整 Xcode）" >&2
    exit 2
fi

mkdir -p "$(dirname "$OUT")"
swiftc -O -swift-version 5 -framework Foundation \
    "$HERE/ToxlibFetcher.swift" \
    -o "$OUT"

codesign --force --sign - "$OUT" >/dev/null 2>&1 || true
echo "built $OUT"
