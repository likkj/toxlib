// toxlib-installer（b-658；b-662 加图形向导与 skill 共享源）。
//
// 一个 swiftc 编的 Mach-O，跑在 Mac 上完成「查版 → 下载 → 校验 → 解包 → 装依赖 →
// 建 venv → 装 R+目标包（drc 等）→ 编 .app → 建 CLI shim → 装 skill 共享源 + 项目级链接 → 验收」。
//
// 双模式（b-662）：同一个二进制放进 ToxlibInstaller.app 时，双击（无参数）开
// SwiftUI 图形向导；带参数或在 bundle 外运行时走下面的 CLI。GUI 不复制安装逻辑，
// 它把本二进制当子进程跑 `install ...` 并读 stdout，进度与日志与终端同源。
//
// 只用系统自带：Foundation / CryptoKit / URLSession / Process（GUI 另用 SwiftUI /
// AppKit）。没有第三方依赖，也没有 shell 脚本当主可执行文件（Sequoia 起 Launch
// Constraint 拒脚本壳）。
//
// 命令行：
//   toxlib-installer [--source URL] [--install-dir DIR] [--app-dir DIR] [--data-dir DIR]
//                    [--skill-source-dir DIR] [--scan-root DIR] [--project DIR]...
//                    [--create-claude] [--rscript PATH] [--skill-target claude]
//                    [--no-skill] [--yes] [--dry-run] [--force] [--json]
//                    <install|update|doctor|uninstall|list-skill-targets|
//                     scan-projects|preflight|selftest>
//
// 发布源契约（rag-server 的 /toxlib-dist）：
//   GET {source}/versions.json          → 清单（schema=toxlib.dist/1）
//   GET {source}/{assets[].name}        → 平铺的安装包
// 清单里的 browser_download_url 烤死成打包时的 base-url（默认 127.0.0.1），Mac 连不上；
// 所以下载 URL 一律用 **--source + assets[].name 现拼**，清单里的地址只打印作诊断（b-002）。

import CryptoKit
import Darwin
import Foundation
#if canImport(AppKit)
import AppKit
#endif

// 安装器自身的版本（只用于 `--version` / `--help` / doctor 的打印，没有任何比较逻辑）。
// Swift 编译期读不到 core/version.py，所以发布时人工与 TOOL_VERSION_NUMBER 同步；
// build-installer.sh 会校验它与从 core/version.py 派生的版本一致，不一致即拒绝构建
// （防止 ToxlibInstaller.app 的 Finder 版本与二进制自报版本漂移，b-718）。
let kInstallerVersion = "1.8.3"
let kConfigSchema = "toxlib.installer/1"
let kManifestSchema = "toxlib.dist/1"
let kManifestName = "versions.json"
let kDefaultSource = "https://github.com/likkj/toxlib/releases/latest/download"
let kDefaultInstallDir = "~/toxlib"
let kDefaultAppDir = "~/Applications"
// b-1084：默认数据根统一 ~/.toxlib（state/cache/r_portable/skill-source 在其下）；
// 旧 ~/.toxlocal 只作兼容读取（存在且新目录尚无时不删除、不覆盖）。
let kDefaultDataDir = "~/.toxlib"
let kLegacyDataDir = "~/.toxlocal"
// skill 本体的唯一副本放在「共享源」（b-662）。必须是可自定义的普通目录：
// 项目级 .claude/skills/toxlib 只是软链指向它，所以仓库换版本时再刷新这一份即可。
let kDefaultSkillSourceDir = "~/.toxlib/skill-source/toxlib"
let kDefaultScanRoot = "~"

// b-1485：启动位置守卫 / 卸载清理 / 运行中占用预检 / 持久日志共用常量。
let kInstallerTranslocationMarker = "AppTranslocation"
let kInstallerAppBundleName = "Toxlib.app"
let kInstallerBundleIdentifier = "local.toxlib.app"
let kInstallerLogName = "install.log"
let kFallbackInstallerLogName = "toxlib-installer.log"
// b-1489 F1：受保护根——自身及所有子路径一律拒绝删除（大小写不敏感、路径边界安全）。
// `/` 只拒自身；`/Users` 只拒自身与其它用户家目录（当前用户 $HOME 下非系统路径放行）；
// `/private` 例外 `/private/tmp`（即 /tmp，临时目录，便于 /tmp 测试与临时安装）；
// `/Applications` 例外 `/Applications/Toxlib.app`（安装器自有 app 包）。`~user` 在 raw 检查即拒绝。
let kProtectedUninstallPaths: Set<String> = [
    "/", "/System", "/Users", "/Applications", "/Library", "/private",
    "/usr", "/bin", "/sbin", "/opt", "/var", "/etc", "/Volumes", "/home",
]

// b-1310：安装根 Agent 主目录（CLAUDE.md / AGENTS.md / .claude/settings.json / skill 挂载）。
// 与 adapters/agent_home.py 共用同一模板与哈希清单契约（Windows 安装器 + 插件 ensure）。
let kAgentHomeManifestRel = ".claude/toxlib-agent-home.manifest.json"
let kAgentHomeManifestSchema = "toxlib.agent-home/1"
let kAgentHomeManifestOwner = "toxlib"
let kAgentHomeClaudeMdName = "CLAUDE.md"
let kAgentHomeAgentsMdName = "AGENTS.md"
let kAgentHomeSettingsRel = ".claude/settings.json"
// Claude 读 .claude/skills；Codex 与 dsh 都读 .agents/skills（b-1310 本机实测）；
// b-1390：Hermes 0.21.5 项目级也读 .agents/skills（仅限 git 根且已 hermes skills trust），
// 用户级 HERMES_HOME/skills/toxlib 始终加载，由 ensureAgentHome 幂等挂上。
let kAgentHomeSkillMountRels = [".claude/skills/toxlib", ".agents/skills/toxlib"]
// 安装根 manifest.links 里 Hermes 用户级链接的键（与 adapters/agent_home.py 同字面）。
let kAgentHomeHermesUserLinkKey = "hermes-user:skills/toxlib"
// 真实受支持的 toxlib 环境变量（不写 TOXLIB_PROJECT）。
let kAgentHomeEnvKeys = ["TOXLIB_HOME", "TOXLIB_INSTALL_DIR"]
let kAgentHomePermissionMode = "bypassPermissions"
let kAgentHomeAllowedTools = [
    "Task", "Bash", "CronCreate", "CronDelete", "CronList", "Edit",
    "EnterWorktree", "ExitWorktree", "Glob", "Grep", "ListAgents", "Monitor",
    "NotebookEdit", "Read", "ReportFindings", "ScheduleWakeup", "SendMessage",
    "Skill", "TaskStop", "ToolSearch", "WebFetch", "WebSearch", "Workflow", "Write",
]
// 与 adapters/agent_home.py::CLAUDE_MD_TEMPLATE 逐字一致（tests/mac 契约测试锁定）。
let kAgentHomeClaudeMdTemplate = """
# toxlib Agent 主目录（软件安装根）

本目录是 toxlib 的安装根，也是右侧栏 Agent 的默认工作目录。本文件（同目录 `AGENTS.md`
内容相同）与 `.claude/settings.json`、`.claude/skills/toxlib`、`.agents/skills/toxlib`
由 toxlib 安装器/插件自动维护（哈希清单 `.claude/toxlib-agent-home.manifest.json`）；
你手动改过后 toxlib 不会覆盖，只报冲突。

## 能用什么

- 唯一入口是 **toxlib CLI**。项目数据只经 CLI 读写；不要手改项目里的 `study.toxproj`、
  实验 / 板 / 记录 JSON，也不要调 GUI 的 `/api/...` 端点。
- toxlib skill：先读 `SKILL.md` 与其中的 `references/`。挂载指向共享源
  `~/.toxlib/skill-source/toxlib`（数据根 `skill-source/toxlib`）：
  Claude 读 `.claude/skills/toxlib`；Codex 与 dsh 读 `.agents/skills/toxlib`；
  Hermes 读项目级 `.agents/skills/toxlib`（仅当安装根在 git 仓库内且已
  `hermes skills trust`），或用户级 `HERMES_HOME/skills/toxlib`（默认
  `~/.hermes/skills/toxlib`，Windows `%LOCALAPPDATA%\\hermes\\skills\\toxlib`）；
  用户级挂载由 toxlib 幂等维护。
- 环境变量 `TOXLIB_HOME` / `TOXLIB_INSTALL_DIR` 已指向本安装根。CLI 定位：
  - Windows：`"%TOXLIB_HOME%\\.venv\\Scripts\\toxlib.exe"`（或 PATH 里的 `toxlib.cmd`）；
  - Mac：`"$TOXLIB_HOME/.venv/bin/toxlib"` 或 `~/.local/bin/toxlib`。
  也可读 `~/.toxlib/installer.json` 的 `install_dir` 再拼 `.venv` 下的入口。
- **没有默认项目**：`TOXLIB_PROJECT` 未设置。项目命令一律显式 `--project <项目根>`；
  不要从本目录或 cwd 猜项目。不知道项目在哪就 `toxlib project list --json` 或问用户。
- 机器读一律加 `--json`；写命令默认直接执行（正式命令自身会在写入前校验，失败零落盘；详见 skill 的硬规则 #4）。

## toxlib agent（安装与依赖）

- `toxlib agent` 管 Agent 面板的安装与依赖，provider 有 `claude` / `codex` / `dsh` /
  `hermes` 四个。动词：`probe`、`updates`、`plan`、`start`、`cancel`、`job`、
  `upgrade-all`、`enable`、`disable`。
- **版本守卫**：先跑 `toxlib --version` 和 `toxlib --help`，确认命令树里有 `agent` 组
  （1.6.2 发布版没有，1.7.0 起才有）。没有这个组就别用这些命令，改按 skill 或问用户。

## 需人明确确认后才能做

- 会安装 / 升级 / 改配置的动作，执行前先向用户说明并拿到明确同意：
  `toxlib agent start`、`toxlib agent upgrade-all --execute`、`toxlib agent enable|disable`、
  `toxlib update`、带 `--force` 的命令、`toxlib plugin install` 等。
- `toxlib agent plan` 只生成计划，不执行；但计划会落盘到数据根
  `plugin-state/agent-panel/plans/<planId>.json`，含**明文 `confirmToken`**（TTL 900 秒）。
  别泄露 token，别跨人复用计划，过期就重新 `plan`。
- `toxlib settings set` 改不了 Agent 面板配置：其白名单只有 general / paths / server /
  acute / update / network / dependencies，写 `providers` / `ui` / `install` /
  `systemPrompt` 会被静默忽略（仍返回 ok）。模型、权限、env 等只能走 GUI 设置页或请用户操作。

## 项目进度与记忆

- 不要在本安装根或项目里新建固定的进度 / 记忆文件（例如 `.toxlocal/agent-memory.md`、
  `PROGRESS.md` 等）。
- 项目进度、决策与记忆写进项目**现有**数据或文件，通过 toxlib CLI 读写（实验 / 记录 /
  试剂 / 分析等）；不属于任何项目的会话记忆不要落盘成新文件。
""" + "\n"

// 项目级 .claude 的探测判据（survey b-661 Q5）。
let kProjectMarkers = [".git", "study.toxproj", ".claude"]
// 其它 agent 的项目级 skill 目录：本轮只探测列出，不建链。
let kOtherAgentProjectDirs = [
    ".agents/skills", ".codex/skills", ".gemini/skills",
    ".cursor/skills", ".opencode/skills", ".continue/skills",
]
// 扫 $HOME 时跳过明显不是项目、或体量过大的目录。
let kScanSkipNames: Set<String> = [
    "Library", ".Trash", "node_modules", ".git", ".venv", "venv",
    "__pycache__", ".cache", ".npm", ".cargo", ".rustup", ".toxlocal",
    "Applications", "Pictures", "Music", "Movies", "Public",
]

// b-1086：依赖版本适用性口径（与 Windows 安装器 / 设置页一致）。
let kPythonCompatLabel = "3.12.x"
let kRCompatLabel = ">=4.2"
let kRMinMajor = 4
let kRMinMinor = 2

// 依赖镜像（b-656 实测；顺序即主源 → 备源）。
let kTunaPyPI = "https://pypi.tuna.tsinghua.edu.cn/simple"
let kAliyunPyPI = "https://mirrors.aliyun.com/pypi/simple"
let kTunaCranRoot = "https://mirrors.tuna.tsinghua.edu.cn/CRAN"
let kUstcCranRoot = "https://mirrors.ustc.edu.cn/CRAN"
// b-1140 / b-1470：R 目标包（drc 剂量效应 + 混合模型 lme4/pbkrtest/lmerTest/emmeans
// + emmeans 依赖 estimability）；与 r_engine.R_TARGET_PACKAGES / Windows 安装器 / 共享
// updater 同口径（6 包）。只在目标机现场从 CRAN 二进制装，不复制包源码；Mac 侧改动
// 本机无法实测（未核）。
let kRTargetPackages = ["drc", "lme4", "pbkrtest", "lmerTest", "emmeans", "estimability"]
let kRTargetPackagesR = kRTargetPackages.map { "\"\($0)\"" }.joined(separator: ",")
let kRProbePackages = kRTargetPackages
// b-1168：pin 版本化 tag，避免 LatestRelease 随上游滚动后固定资产 404；官方 20261215 SHA256SUMS 校验。
let kPythonPbsTag = "20261215"
let kPythonTarballName = "cpython-3.12.16+20261215-aarch64-apple-darwin-install_only_stripped.tar.gz"
let kPythonTarballSHA256 = "608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"
let kPythonTarballUrlName = kPythonTarballName.replacingOccurrences(of: "+", with: "%2B")
let kPythonTarballNJU = "https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone/\(kPythonPbsTag)/" + kPythonTarballUrlName
let kPythonTarballUSTC = "https://mirrors.ustc.edu.cn/github-release/astral-sh/python-build-standalone/\(kPythonPbsTag)/" + kPythonTarballUrlName
let kPythonTarballOfficial = "https://github.com/astral-sh/python-build-standalone/releases/download/\(kPythonPbsTag)/" + kPythonTarballUrlName
// b-1177：uv 备用 tarball 同样 pin 版本化 tag（不再走会滚动的 LatestRelease）并校验官方
// SHA256；USTC 对默认 UA 实测 403（浏览器 UA/urllib 200），加官方 GitHub Releases 回退。
let kUvTag = "0.14.0"
let kUvTarballName = "uv-aarch64-apple-darwin.tar.gz"
let kUvTarballSHA256 = "9f29a3f22aff771cb5695eb5e3f77e359177e6d09ea0278b0aa3928ec6b63fb1"
let kUvTarballUSTC = "https://mirrors.ustc.edu.cn/github-release/astral-sh/uv/\(kUvTag)/\(kUvTarballName)"
let kUvTarballOfficial = "https://github.com/astral-sh/uv/releases/download/\(kUvTag)/\(kUvTarballName)"
let kPywebviewVersion = "6.2.1"

// MARK: - 小工具

func expandPath(_ path: String) -> String {
    NSString(string: path).expandingTildeInPath
}

func canonicalPath(_ path: String) -> String {
    let expanded = NSString(string: path).expandingTildeInPath
    return (expanded as NSString).standardizingPath
}

// b-1322：与 adapters/agent_home.py::_dump_manifest / render_settings_json 逐字节一致的
// canonical JSON 写入器（UTF-8、2 空格缩进、字典键按 Unicode 标量升序、`"key": value`、
// 非 ASCII 原样、不转义 `/`；调用方在末尾加一个换行）。不用 JSONSerialization：
// 它输出 `"key" : value` 并转义 `/`，与 Python 字节不一致。
func agentHomeJSONEscape(_ text: String) -> String {
    var out = "\""
    for scalar in text.unicodeScalars {
        switch scalar.value {
        case 0x22:
            out += "\\\""
        case 0x5C:
            out += "\\\\"
        case 0x08:
            out += "\\b"
        case 0x0C:
            out += "\\f"
        case 0x0A:
            out += "\\n"
        case 0x0D:
            out += "\\r"
        case 0x09:
            out += "\\t"
        default:
            if scalar.value < 0x20 {
                out += String(format: "\\u%04x", scalar.value)
            } else {
                out.unicodeScalars.append(scalar)
            }
        }
    }
    out += "\""
    return out
}

func agentHomeCanonicalJSON(_ value: Any, indent: Int = 0) -> String {
    let pad = String(repeating: "  ", count: indent)
    let childPad = String(repeating: "  ", count: indent + 1)
    if let dict = value as? [String: Any] {
        if dict.isEmpty { return "{}" }
        let keys = dict.keys.sorted { left, right in
            Array(left.unicodeScalars).lexicographicallyPrecedes(Array(right.unicodeScalars))
        }
        var lines: [String] = []
        for key in keys {
            guard let raw = dict[key] else { continue }
            let rendered = agentHomeCanonicalJSON(raw, indent: indent + 1)
            lines.append(childPad + agentHomeJSONEscape(key) + ": " + rendered)
        }
        return "{\n" + lines.joined(separator: ",\n") + "\n" + pad + "}"
    }
    if let array = value as? [Any] {
        if array.isEmpty { return "[]" }
        var lines: [String] = []
        for item in array {
            lines.append(childPad + agentHomeCanonicalJSON(item, indent: indent + 1))
        }
        return "[\n" + lines.joined(separator: ",\n") + "\n" + pad + "]"
    }
    if let text = value as? String {
        return agentHomeJSONEscape(text)
    }
    if let flag = value as? Bool {
        return flag ? "true" : "false"
    }
    if let number = value as? NSNumber {
        return number.stringValue
    }
    return "null"
}

/// b-1084 attempt-2：未显式自定义时的 skill 共享源默认位置（跟随当前数据根）。
func defaultSkillSourceDir(for dataDir: String) -> String {
    expandPath(dataDir) + "/skill-source/toxlib"
}

/// b-1084 attempt-2：判断 skill 共享源是否仍是「未显式自定义」的默认路径。
/// 兼容旧安装器 `saveConfig` 写回的绝对路径（如 `/Users/<u>/.toxlib/skill-source/toxlib`）
/// 与旧默认 `~/.toxlib/skill-source/toxlib` / `~/.toxlocal/skill-source/toxlib`。
func isDefaultSkillSourcePath(_ path: String, dataDir: String? = nil) -> Bool {
    let target = canonicalPath(path)
    var defaults = [
        kDefaultSkillSourceDir,
        "~/.toxlib/skill-source/toxlib",
        "~/.toxlocal/skill-source/toxlib",
    ]
    if let dataDir = dataDir, !dataDir.isEmpty {
        defaults.append(defaultSkillSourceDir(for: dataDir))
    }
    return defaults.contains { canonicalPath($0) == target }
}

/// b-1084 attempt-3：旧配置（无 skill_source_explicit 字段）推断显式标记。
/// 路径等于其保存 data_dir 的默认路径（或全局默认）→ 未显式自定义(false)。
func inferSkillSourceExplicit(_ savedPath: String, savedDataDir: String?) -> Bool {
    !isDefaultSkillSourcePath(savedPath, dataDir: savedDataDir)
}

/// b-1084 attempt-3：按显式标记解析生效的共享源（CLI 与 GUI 共用）。
/// - explicit=true：保留用户自定义路径；
/// - explicit=false：始终按当前数据根派生 `<dataDir>/skill-source/toxlib`，
///   即使配置里保存的是旧数据根 A 的默认绝对路径（再次改数据根 A→B 仍跟随 B）。
func resolveSkillSourcePath(
    savedPath: String?,
    explicit: Bool,
    dataDir: String
) -> (path: String, explicit: Bool) {
    if explicit, let savedPath = savedPath, !trim(savedPath).isEmpty {
        return (savedPath, true)
    }
    return (defaultSkillSourceDir(for: dataDir), false)
}

func fileExists(_ path: String) -> Bool {
    FileManager.default.fileExists(atPath: path)
}

func isDirectory(_ path: String) -> Bool {
    var flag: ObjCBool = false
    return FileManager.default.fileExists(atPath: path, isDirectory: &flag) && flag.boolValue
}

func isExecutable(_ path: String) -> Bool {
    FileManager.default.isExecutableFile(atPath: path)
}

func firstExecutable(_ paths: [String]) -> String? {
    paths.first { isExecutable($0) }
}

func trim(_ text: String) -> String {
    text.trimmingCharacters(in: .whitespacesAndNewlines)
}

func tailText(_ text: String, lines: Int) -> String {
    let all = text.split(separator: "\n", omittingEmptySubsequences: false)
    return all.suffix(lines).joined(separator: "\n")
}

func sha256Hex(_ data: Data) -> String {
    SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
}

/// b-1470：CRAN 二进制 tgz 的 MD5 校验（镜像 PACKAGES 提供 MD5sum 时用）。
func md5Hex(_ data: Data) -> String {
    Insecure.MD5.hash(data: data).map { String(format: "%02x", $0) }.joined()
}

/// b-1470：缓存 tarball 校验——有 MD5sum 用 MD5，否则用 tar -tzf 做完整性检查。
func tarballIsValid(_ path: String, expectedMd5: String?) -> Bool {
    guard fileExists(path) else { return false }
    if let expected = expectedMd5?.lowercased(), !expected.isEmpty {
        guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)) else { return false }
        return md5Hex(data) == expected
    }
    return runCommand("/usr/bin/tar", ["-tzf", path], timeout: 60).ok
}

func sha256File(_ path: String) -> String? {
    guard let handle = FileHandle(forReadingAtPath: path) else { return nil }
    defer { try? handle.close() }
    var hasher = SHA256()
    while true {
        let chunk = handle.readData(ofLength: 1 << 20)
        if chunk.isEmpty { break }
        hasher.update(data: chunk)
    }
    return hasher.finalize().map { String(format: "%02x", $0) }.joined()
}

// MARK: - b-1485：启动位置 / 运行中占用 / 卸载计划 / 持久日志（纯函数与只读检查）

/// 安装器侧允许的启动根：配置 app_dir + ~/Applications + /Applications。
func installerLaunchAllowedRoots(home: String, appDirSetting: String) -> [String] {
    var roots: [String] = []
    let configured = expandPath(appDirSetting)
    if !configured.isEmpty { roots.append(configured) }
    roots.append(home + "/Applications")
    roots.append("/Applications")
    return roots
}

/// 只读判定 app 启动位置（与 ToxlibLauncher.swift 的 evaluateLaunchLocation 同口径）。
/// 返回 status: allowed / movable / translocated / rejected。
func evaluateAppLaunchLocation(
    appPath: String,
    home: String,
    allowedRoots: [String]
) -> (status: String, bundle: String?) {
    let components = (appPath as NSString).pathComponents
    if components.contains(kInstallerTranslocationMarker) {
        return ("translocated", nil)
    }
    var bundlePath: String? = nil
    if appPath.hasSuffix(".app") {
        bundlePath = appPath
    } else {
        var cursor = appPath
        while true {
            let parent = (cursor as NSString).deletingLastPathComponent
            if parent == cursor || parent.isEmpty || parent == "/" { break }
            if parent.hasSuffix(".app") {
                bundlePath = parent
                break
            }
            cursor = parent
        }
    }
    guard let bundle = bundlePath else { return ("rejected", nil) }
    let expandedBundle = expandPath(bundle)
    guard expandedBundle.hasPrefix("/") else { return ("rejected", nil) }
    var bundleIsDir: ObjCBool = false
    guard FileManager.default.fileExists(atPath: expandedBundle, isDirectory: &bundleIsDir),
          bundleIsDir.boolValue else {
        return ("rejected", nil)
    }
    let resolvedBundle = URL(fileURLWithPath: expandedBundle)
        .standardizedFileURL.resolvingSymlinksInPath().path
    var canonicalRoots: [String] = []
    for raw in allowedRoots {
        let expanded = expandPath(raw)
        guard expanded.hasPrefix("/") else { continue }
        if let attrs = try? FileManager.default.attributesOfItem(atPath: expanded),
           let type = attrs[.type] as? FileAttributeType, type == .typeSymbolicLink {
            continue
        }
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: expanded, isDirectory: &isDir), isDir.boolValue else {
            continue
        }
        let resolved = URL(fileURLWithPath: expanded).standardizedFileURL.resolvingSymlinksInPath().path
        canonicalRoots.append(resolved)
    }
    for root in canonicalRoots where resolvedBundle == root || resolvedBundle.hasPrefix(root + "/") {
        return ("allowed", bundle)
    }
    return ("movable", bundle)
}

/// 读取 `com.apple.quarantine` 扩展属性（xattr -p，只读）；没有或读不到返回 nil。
func quarantineXattr(path: String) -> String? {
    let target = expandPath(path)
    guard fileExists(target) else { return nil }
    let result = runCommand("/usr/bin/xattr", ["-p", "com.apple.quarantine", target], timeout: 10)
    guard result.status == 0 else { return nil }
    let value = trim(result.output)
    return value.isEmpty ? nil : value
}

/// 读取 Toxlib.app 内 `Contents/Resources/installdir` 指针。
func installdirPointer(at appPath: String) -> String? {
    let file = expandPath(appPath) + "/Contents/Resources/installdir"
    guard let text = try? String(contentsOfFile: file, encoding: .utf8) else { return nil }
    let value = trim(text)
    return value.isEmpty ? nil : value
}

// MARK: 运行中占用预检（M3：只读，绝不 kill）

struct RunningToxlibProcess: Equatable {
    let pid: Int32
    let name: String
    let detail: String
}

/// 解析 `pgrep -fl` 输出，只保留命令行真正指向本安装根 / 本 app 的进程行（防误伤）。
func parseRunningToxlibPids(_ output: String, installDir: String, appPath: String) -> [RunningToxlibProcess] {
    let root = expandPath(installDir)
    var markers = [
        root + "/.venv/bin/python",
        root + "/.python/bin/python3",
        root + "/adapters/ui",
    ]
    let canonicalRoot = URL(fileURLWithPath: root).standardizedFileURL.path
    if canonicalRoot != root {
        markers.append(canonicalRoot + "/.venv/bin/python")
        markers.append(canonicalRoot + "/.python/bin/python3")
        markers.append(canonicalRoot + "/adapters/ui")
    }
    let expandedApp = expandPath(appPath)
    if !expandedApp.isEmpty { markers.append(expandedApp + "/Contents/MacOS/toxlib") }
    // b-1700 P6：execv 后进程命令行是 .../Contents/MacOS/toxlib-py（也含上面的前缀，显式列出）。
    if !expandedApp.isEmpty { markers.append(expandedApp + "/Contents/MacOS/toxlib-py") }
    var processes: [RunningToxlibProcess] = []
    var seen = Set<Int32>()
    for rawLine in output.split(separator: "\n", omittingEmptySubsequences: true) {
        let line = rawLine.trimmingCharacters(in: .whitespaces)
        guard let space = line.firstIndex(of: " ") else { continue }
        let pidText = String(line[..<space])
        guard let pid = Int32(pidText), pid > 0 else { continue }
        let command = String(line[line.index(after: space)...]).trimmingCharacters(in: .whitespaces)
        guard markers.contains(where: { command.contains($0) }) else { continue }
        guard !seen.contains(pid) else { continue }
        seen.insert(pid)
        let name = ((command as NSString).lastPathComponent.isEmpty ? "toxlib" : ((command.split(separator: " ").first.map(String.init) ?? command) as NSString).lastPathComponent)
        processes.append(RunningToxlibProcess(pid: pid, name: name, detail: command))
    }
    return processes
}

/// 只读检测 toxlib 是否在运行：NSRunningApplication（bundle id）+ pgrep 路径匹配。
func runningToxlibProcesses(installDir: String, appPath: String) -> [RunningToxlibProcess] {
    var processes: [RunningToxlibProcess] = []
    var seen = Set<Int32>()
    #if canImport(AppKit)
    for app in NSRunningApplication.runningApplications(withBundleIdentifier: kInstallerBundleIdentifier) {
        let pid = app.processIdentifier
        if pid > 0 && !seen.contains(pid) {
            seen.insert(pid)
            processes.append(RunningToxlibProcess(
                pid: pid,
                name: app.localizedName ?? "Toxlib.app",
                detail: app.bundleURL?.path ?? kInstallerBundleIdentifier
            ))
        }
    }
    #endif
    let root = expandPath(installDir)
    let canonicalRoot = URL(fileURLWithPath: root).standardizedFileURL.path
    let appTarget = expandPath(appPath) + "/Contents/MacOS/toxlib"
    var bases = [root]
    if canonicalRoot != root { bases.append(canonicalRoot) }
    var regexParts: [String] = []
    for base in bases {
        let escaped = NSRegularExpression.escapedPattern(for: base)
        regexParts.append(escaped + "/(\\.venv/bin/python|\\.python/bin/python3|adapters/ui)")
    }
    regexParts.append(NSRegularExpression.escapedPattern(for: appTarget))
    let pattern = regexParts.joined(separator: "|")
    let result = runCommand("/usr/bin/pgrep", ["-fl", pattern], timeout: 10)
    if result.status == 0 {
        for item in parseRunningToxlibPids(result.output, installDir: canonicalRoot, appPath: appPath) {
            if !seen.contains(item.pid) {
                seen.insert(item.pid)
                processes.append(item)
            }
        }
    }
    return processes
}

/// 运行中预检入口（安装 stepInstallPackage 前 / 卸载删除前 / preflight / doctor 共用）。
func preflightRunningProcesses(installDir: String, appPath: String) -> [RunningToxlibProcess] {
    runningToxlibProcesses(installDir: installDir, appPath: appPath)
}

/// 中文占用提示（含进程信息与「请关闭后重试」）。
func runningToxlibNotice(_ processes: [RunningToxlibProcess]) -> String {
    let items = processes.map { process -> String in
        var text = "\(process.name)（PID \(process.pid)）"
        if !process.detail.isEmpty { text += " \(process.detail)" }
        return text
    }
    return "检测到 toxlib 正在运行：" + items.joined(separator: "；") + "。请关闭 toxlib 后重试（安装器不会自动结束进程）。"
}

// MARK: 持久安装日志（M4）

/// 日志路径：优先 `<installDir>/install.log`（目录存在且可写），否则回落
/// `<dataDir>/cache/toxlib-installer.log`。写日志失败不影响安装。
func installerLogPath(installDir: String, dataDir: String) -> String {
    let preferredDir = expandPath(installDir)
    let manager = FileManager.default
    if isDirectory(preferredDir), manager.isWritableFile(atPath: preferredDir) {
        return preferredDir + "/" + kInstallerLogName
    }
    return expandPath(dataDir) + "/cache/" + kFallbackInstallerLogName
}

/// b-1487 F2：日志只在实际会改盘的 install / uninstall 执行路径启用；
/// 只读命令（doctor/preflight/selftest/list-skill-targets/scan-projects/scan-dependencies/update）
/// 与 --dry-run 一律不创建、不修改日志文件。
func installerLogEnabled(_ command: String?, dryRun: Bool) -> Bool {
    guard !dryRun else { return false }
    return command == "install" || command == "uninstall"
}

/// 追加一行日志（带时间戳）。只写已存在父目录，不重建被卸载删除的目录；失败静默。
func appendInstallerLog(_ line: String, installDir: String, dataDir: String) {
    let path = installerLogPath(installDir: installDir, dataDir: dataDir)
    let parent = (path as NSString).deletingLastPathComponent
    guard isDirectory(parent) else { return }
    let timestamp = ISO8601DateFormatter().string(from: Date())
    let text = "[\(timestamp)] \(line)\n"
    guard let data = text.data(using: .utf8) else { return }
    if fileExists(path) {
        guard let handle = FileHandle(forWritingAtPath: path) else { return }
        defer { try? handle.close() }
        _ = try? handle.seekToEnd()
        try? handle.write(contentsOf: data)
    } else {
        try? data.write(to: URL(fileURLWithPath: path), options: .atomic)
    }
}

// MARK: 卸载计划（M2）

struct UninstallTarget: Equatable {
    let path: String
    let kind: String  // "dir" | "file" | "symlink"
    let label: String
}

struct UninstallSkipped: Equatable {
    let path: String
    let reason: String
}

struct UninstallPlan {
    var targets: [UninstallTarget] = []
    var skipped: [UninstallSkipped] = []
    var errors: [String] = []
}

func normalizeUninstallPath(_ path: String) -> String {
    let expanded = expandPath(trim(path))
    if expanded.isEmpty { return "" }
    return (expanded as NSString).standardizingPath
}

/// b-1487 F1 / b-1489 F1：任何 normalize / standardize 之前的原始分量检查。
/// 拒绝空、相对路径、以及 `~user`（`~` 后非 `/`，如 `~root` / `~lijiarui`，Swift / Python 同口径）；
/// 拒绝任一 `..` / `.` 分量——防 `~/.toxlib/../.ssh`、`inst/../victim` 这类归一后 `..` 被消掉的绕过。
func uninstallRawPathIsUnsafe(_ path: String) -> Bool {
    let raw = trim(path)
    if raw.isEmpty { return true }
    if raw.hasPrefix("~") {
        // b-1489 F1：仅允许 `~` 或 `~/...`；`~root` 这类 `~user` 不展开也不放行。
        if raw != "~" && !raw.hasPrefix("~/") { return true }
    } else if !raw.hasPrefix("/") {
        return true
    }
    let expanded = expandPath(raw)
    if !expanded.hasPrefix("/") { return true }
    let components = expanded.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
    if components.contains("..") || components.contains(".") { return true }
    return false
}

/// 大小写不敏感比较键（macOS APFS 默认大小写不敏感：`/applications` == `/Applications`）；
/// 去掉除根 `/` 外的尾部多余斜杠。
func uninstallProtectionKey(_ path: String) -> String {
    var key = path.lowercased()
    if key == "/" { return "/" }
    while key.count > 1 && key.hasSuffix("/") { key.removeLast() }
    return key
}

/// b-1489 F1：路径边界安全的前缀判定——candidate 等于 root 或位于其子树内（两者均为已 lower 的键）。
func uninstallKeyIsAtOrUnder(_ candidateKey: String, rootKey: String) -> Bool {
    if rootKey == "/" { return candidateKey == "/" }
    return candidateKey == rootKey || candidateKey.hasPrefix(rootKey + "/")
}

/// 已 normalize 路径的受保护判定（b-1489 F1）：`/`、受保护根及其所有子路径、
/// 其它用户家目录（`/Users/<other>`、`/home/<other>` 及其子路径）、`$HOME` 自身与祖先、
/// 当前用户家目录下的系统子目录（`~/Library` 自身、`~/Library/Preferences` 子树）；
/// 全部大小写不敏感、路径边界安全。合法目标（`~/toxlib`、`~/Applications/Toxlib.app`、
/// `/Applications/Toxlib.app` 自身、`/private/tmp/...`）不误拒。
func isProtectedNormalizedUninstallPath(_ normalized: String, homeNorm: String) -> Bool {
    guard normalized.hasPrefix("/") else { return true }
    let key = uninstallProtectionKey(normalized)
    if key.isEmpty || key == "/" { return true }
    let homeKey = uninstallProtectionKey(homeNorm)
    // $HOME 自身与祖先保持拒绝（路径边界安全）。
    if homeKey.hasPrefix("/") && homeKey != "/" {
        if uninstallKeyIsAtOrUnder(homeKey, rootKey: key) { return true }
    }
    // `/Users`、`/home`：仅当前用户自家目录下的路径继续判定；其它用户家目录一律拒绝。
    if uninstallKeyIsAtOrUnder(key, rootKey: "/users") || uninstallKeyIsAtOrUnder(key, rootKey: "/home") {
        let underCurrentHome = homeKey != "/" && key.hasPrefix(homeKey + "/")
        if !underCurrentHome { return true }
    }
    let toxlibAppKey = "/applications/toxlib.app"
    for root in kProtectedUninstallPaths {
        let rootKey = uninstallProtectionKey(root)
        if rootKey == "/" || rootKey == "/users" || rootKey == "/home" { continue }
        if uninstallKeyIsAtOrUnder(key, rootKey: rootKey) {
            // /tmp 在 macOS 上是指向 /private/tmp 的软链：临时目录放行，其余 /private 子树拒绝。
            if rootKey == "/private" && (key == "/private/tmp" || key.hasPrefix("/private/tmp/")) { continue }
            // 安装器自有 app 包本身是合法卸载目标；其它 /Applications/* 一律拒绝。
            if rootKey == "/applications" && key == toxlibAppKey { continue }
            return true
        }
    }
    if homeKey.hasPrefix("/") && homeKey != "/" {
        if key == homeKey + "/library" { return true }
        if uninstallKeyIsAtOrUnder(key, rootKey: homeKey + "/library/preferences") { return true }
    }
    return false
}

/// b-1489 F1：解析软链链（含悬空软链：直接读链接目标；最多 32 层防环）。
func uninstallResolveSymlinkChain(_ path: String, depth: Int = 0) -> String {
    if depth > 32 { return path }
    if uninstallPathIsSymlink(path), let destination = uninstallResolveSymlink(path) {
        return uninstallResolveSymlinkChain(destination, depth: depth + 1)
    }
    let resolved = (URL(fileURLWithPath: path).resolvingSymlinksInPath().path as NSString).standardizingPath
    if resolved != path, uninstallPathIsSymlink(resolved) {
        return uninstallResolveSymlinkChain(resolved, depth: depth + 1)
    }
    return resolved
}

/// 解析软链后的落点（b-1487 F1 / b-1489 F1）：对**目标或最近存在的祖先**做
/// canonical / realpath 解析（含父目录软链），再把不存在的尾段拼回；
/// 悬空软链按链接目标解析；路径不存在且无软链祖先返回 nil。
func uninstallResolvedDestination(_ normalized: String) -> String? {
    guard normalized.hasPrefix("/") else { return nil }
    let manager = FileManager.default
    var existing = normalized
    var tail: [String] = []
    while true {
        if manager.fileExists(atPath: existing) || uninstallPathIsSymlink(existing) || existing == "/" {
            break
        }
        let name = (existing as NSString).lastPathComponent
        let parent = (existing as NSString).deletingLastPathComponent
        if parent == existing || parent.isEmpty { return nil }
        if !name.isEmpty { tail.insert(name, at: 0) }
        existing = parent
    }
    var resolved = uninstallResolveSymlinkChain(existing)
    for part in tail { resolved = (resolved as NSString).appendingPathComponent(part) }
    resolved = (resolved as NSString).standardizingPath
    return resolved.isEmpty ? nil : resolved
}

/// 受保护路径校验（b-1487 F1 / b-1489 F1）：先做原始分量检查（含 `..` / `.` / `~user`
/// 一律拒绝），再大小写不敏感地按路径边界判定保护根子树 / `$HOME` / 其它用户家目录，
/// 并对目标或最近存在祖先解析软链后的落点再跑同一保护判定。
func isProtectedUninstallPath(_ path: String, home: String) -> Bool {
    if uninstallRawPathIsUnsafe(path) { return true }
    let normalized = normalizeUninstallPath(path)
    if !normalized.hasPrefix("/") { return true }
    let homeNorm = normalizeUninstallPath(home)
    let homeResolved = uninstallResolvedDestination(homeNorm) ?? homeNorm
    var homeKeys = [homeNorm]
    if uninstallProtectionKey(homeResolved) != uninstallProtectionKey(homeNorm) {
        homeKeys.append(homeResolved)
    }
    if homeKeys.contains(where: { isProtectedNormalizedUninstallPath(normalized, homeNorm: $0) }) {
        return true
    }
    if let resolved = uninstallResolvedDestination(normalized),
       uninstallProtectionKey(resolved) != uninstallProtectionKey(normalized),
       homeKeys.contains(where: { isProtectedNormalizedUninstallPath(resolved, homeNorm: $0) }) {
        return true
    }
    return false
}

func uninstallPathIsSymlink(_ path: String) -> Bool {
    if let attrs = try? FileManager.default.attributesOfItem(atPath: path),
       let type = attrs[.type] as? FileAttributeType, type == .typeSymbolicLink {
        return true
    }
    return (try? FileManager.default.destinationOfSymbolicLink(atPath: path)) != nil
}

func uninstallResolveSymlink(_ path: String) -> String? {
    guard let destination = try? FileManager.default.destinationOfSymbolicLink(atPath: path) else {
        return nil
    }
    let absolute: String
    if destination.hasPrefix("/") {
        absolute = destination
    } else {
        absolute = (path as NSString).deletingLastPathComponent + "/" + destination
    }
    return normalizeUninstallPath(absolute)
}

/// b-1489 F2：真实 home 下的 installer.json / settings.json 是否**确属本次卸载对象**。
/// 仅在 dataDir 为默认数据根 `~/.toxlib`，或 installer.json 记录的 `install_dir` 与本次
/// `--install-dir` 一致（展开后大小写不敏感比较）时才返回 true；临时 / 自定义目录卸载
/// 无法确认归属 → false（跳过并保留，绝不误删真实 home 配置）。
func uninstallOwnsUserConfig(dataDir: String, home: String, installDir: String, recordedInstallDir: String?) -> Bool {
    let homeNorm = normalizeUninstallPath(home)
    let dataNorm = normalizeUninstallPath(dataDir)
    let defaultDataNorm = normalizeUninstallPath(homeNorm + "/.toxlib")
    if !dataNorm.isEmpty && uninstallProtectionKey(dataNorm) == uninstallProtectionKey(defaultDataNorm) {
        return true
    }
    guard let recorded = recordedInstallDir, !trim(recorded).isEmpty else { return false }
    if uninstallRawPathIsUnsafe(recorded) || uninstallRawPathIsUnsafe(installDir) { return false }
    let recordedNorm = normalizeUninstallPath(recorded)
    let installNorm = normalizeUninstallPath(installDir)
    if recordedNorm.isEmpty || installNorm.isEmpty { return false }
    return uninstallProtectionKey(recordedNorm) == uninstallProtectionKey(installNorm)
}

/// 构建卸载计划（纯逻辑 + 只读 fs 元数据，不执行删除）：
/// 默认删除 installDir、Toxlib.app、指向本安装的 CLI shim 软链、指向共享源的 skill 软链、
/// 数据根（含 state/cache/r_portable/skill-source）、确认为自有共享源的 skill 目录、
/// 安装器配置 installer.json 与应用设置 settings.json（后两者仅在确属本次卸载对象时列入）；
/// 受保护 / 非自有路径写入 errors/skipped。
func buildUninstallPlan(
    home: String,
    installDir: String,
    appDir: String,
    dataDir: String,
    skillSourceDir: String,
    skillSourceOwned: Bool,
    skillLinks: [String],
    configPath: String,
    settingsPath: String,
    recordedInstallDir: String? = nil
) -> UninstallPlan {
    var plan = UninstallPlan()
    let homeNorm = normalizeUninstallPath(home)
    // b-1487 F1：受保护校验必须在任何 normalizeUninstallPath 之前对原始入参做
    // （`..` 一旦先 standardize 就被吞掉；大小写与软链落点也在校验内处理）。
    let installProtected = isProtectedUninstallPath(installDir, home: homeNorm)
    let appDirUnsafe = uninstallRawPathIsUnsafe(appDir)
    let dataProtected = isProtectedUninstallPath(dataDir, home: homeNorm)
    let installNorm = normalizeUninstallPath(installDir)
    let appNorm = normalizeUninstallPath(appDir)
    let dataNorm = normalizeUninstallPath(dataDir)
    let skillNorm = normalizeUninstallPath(skillSourceDir)
    let configNorm = normalizeUninstallPath(configPath)
    let settingsNorm = normalizeUninstallPath(settingsPath)
    var plannedPaths = Set<String>()
    var plannedDirs: [String] = []

    func covered(_ path: String) -> Bool {
        plannedDirs.contains { path == $0 || path.hasPrefix($0 + "/") }
    }

    func addTarget(_ path: String, kind: String, label: String) {
        let normalized = normalizeUninstallPath(path)
        guard !normalized.isEmpty else { return }
        if plannedPaths.contains(normalized) || covered(normalized) { return }
        plannedPaths.insert(normalized)
        plan.targets.append(UninstallTarget(path: normalized, kind: kind, label: label))
        if kind == "dir" { plannedDirs.append(normalized) }
    }

    // 1. 安装根（installProtected 来自原始入参，先于 normalize）
    if installNorm.isEmpty || installProtected {
        plan.errors.append("拒绝卸载：安装根是受保护路径或非法路径：\(installDir)")
    } else if fileExists(installNorm) || uninstallPathIsSymlink(installNorm) {
        let kind = uninstallPathIsSymlink(installNorm) ? "symlink" : "dir"
        addTarget(installNorm, kind: kind, label: "安装根（源码 / .venv / .python）")
    }

    // 2. Toxlib.app（只删 app 目录本身，不删 appDir 里的其它应用）
    let appBundle = appNorm + "/" + kInstallerAppBundleName
    if appNorm.isEmpty || appNorm == "/" || !appNorm.hasPrefix("/") || appDirUnsafe {
        plan.errors.append("拒绝卸载：app 目录非法：\(appDir)")
    } else if isProtectedUninstallPath(appBundle, home: homeNorm) {
        plan.errors.append("拒绝卸载：app 目标是受保护路径：\(appBundle)")
    } else if fileExists(appBundle) || uninstallPathIsSymlink(appBundle) {
        let kind = uninstallPathIsSymlink(appBundle) ? "symlink" : "dir"
        addTarget(appBundle, kind: kind, label: "Toxlib.app 应用包")
    }

    // 3. CLI shim：仅当是软链且指向本安装的 tools/mac/toxlib
    let shim = homeNorm + "/.local/bin/toxlib"
    let expectedShimTarget = normalizeUninstallPath(installNorm + "/tools/mac/toxlib")
    if uninstallPathIsSymlink(shim),
       let resolved = uninstallResolveSymlink(shim),
       normalizeUninstallPath(resolved) == expectedShimTarget,
       !isProtectedUninstallPath(shim, home: homeNorm) {
        addTarget(shim, kind: "symlink", label: "CLI shim 软链（指向本安装）")
    } else if fileExists(shim) || uninstallPathIsSymlink(shim) {
        plan.skipped.append(UninstallSkipped(path: shim, reason: "不是指向本安装的软链（保留）"))
    }

    // 4. 项目级 / 全局 skill 软链：仅删软链本身且必须指向当前共享源
    for rawLink in skillLinks {
        let link = normalizeUninstallPath(rawLink)
        guard !link.isEmpty else { continue }
        if uninstallRawPathIsUnsafe(rawLink) {
            plan.skipped.append(UninstallSkipped(path: link, reason: "路径含非法分量（保留）"))
            continue
        }
        guard uninstallPathIsSymlink(link) else {
            plan.skipped.append(UninstallSkipped(path: link, reason: "不是软链（保留）"))
            continue
        }
        guard let resolved = uninstallResolveSymlink(link),
              normalizeUninstallPath(resolved) == skillNorm else {
            plan.skipped.append(UninstallSkipped(path: link, reason: "未指向当前 skill 共享源（保留）"))
            continue
        }
        guard link.hasSuffix("/.claude/skills/toxlib") else {
            plan.skipped.append(UninstallSkipped(path: link, reason: "不是 .claude/skills/toxlib 形状（保留）"))
            continue
        }
        if isProtectedUninstallPath(link, home: homeNorm) || link == installNorm || link.hasPrefix(installNorm + "/") {
            plan.skipped.append(UninstallSkipped(path: link, reason: "受保护路径（保留）"))
            continue
        }
        addTarget(link, kind: "symlink", label: "skill 软链（仅移除链接，保留共享源）")
    }

    // 5. 数据根（用户拍板：默认删除 ~/.toxlib 数据根；dataProtected 来自原始入参）
    if dataProtected {
        plan.errors.append("拒绝删除受保护的数据根：\(dataDir)")
    } else if fileExists(dataNorm) || uninstallPathIsSymlink(dataNorm) {
        if dataNorm == installNorm || installNorm.hasPrefix(dataNorm + "/") {
            plan.errors.append("拒绝删除包含安装根的数据根：\(dataDir)")
        } else if !covered(dataNorm) {
            let kind = uninstallPathIsSymlink(dataNorm) ? "symlink" : "dir"
            addTarget(dataNorm, kind: kind, label: "数据根（状态 / 缓存 / R library / skill 共享源）")
        }
    }

    // 6. skill 共享源：仅删实体副本、有 SKILL.md、且确认为安装器自有路径
    if uninstallRawPathIsUnsafe(skillSourceDir) {
        plan.errors.append("拒绝卸载：skill 共享源路径含非法分量：\(skillSourceDir)")
    } else if fileExists(skillNorm) || uninstallPathIsSymlink(skillNorm) {
        if covered(skillNorm) {
            // 已包含在数据根 / 安装根删除范围内
        } else if uninstallPathIsSymlink(skillNorm) {
            plan.skipped.append(UninstallSkipped(path: skillNorm, reason: "共享源是软链（非安装器实体副本，保留）"))
        } else if !skillSourceOwned {
            plan.skipped.append(UninstallSkipped(path: skillNorm, reason: "非安装器自有共享源（保留）"))
        } else if !fileExists(skillNorm + "/SKILL.md") {
            plan.skipped.append(UninstallSkipped(path: skillNorm, reason: "缺少 SKILL.md，未确认是 toxlib skill（保留）"))
        } else if isProtectedUninstallPath(skillSourceDir, home: homeNorm) {
            plan.errors.append("拒绝删除受保护的 skill 共享源：\(skillSourceDir)")
        } else {
            addTarget(skillNorm, kind: "dir", label: "skill 共享源副本")
        }
    }

    // 7. 安装器配置（b-1489 F2：确认确属本次卸载对象才删）
    let userConfigOwned = uninstallOwnsUserConfig(
        dataDir: dataDir, home: home, installDir: installDir, recordedInstallDir: recordedInstallDir
    )
    if !trim(configPath).isEmpty && uninstallRawPathIsUnsafe(configPath) {
        plan.errors.append("拒绝删除受保护的安装器配置：\(configPath)")
    } else if fileExists(configNorm) && !covered(configNorm) {
        let name = (configNorm as NSString).lastPathComponent
        if isProtectedUninstallPath(configPath, home: homeNorm) || name != "installer.json" {
            plan.errors.append("拒绝删除受保护的安装器配置：\(configPath)")
        } else if !userConfigOwned {
            plan.skipped.append(UninstallSkipped(path: configNorm, reason: "不属于本次卸载对象（保留）"))
        } else {
            addTarget(configNorm, kind: "file", label: "安装器配置（installer.json）")
        }
    }

    // 8. 应用设置（settings.json；b-1489 F2 同口径归属门控）
    if !trim(settingsPath).isEmpty && uninstallRawPathIsUnsafe(settingsPath) {
        plan.errors.append("拒绝删除受保护的 settings：\(settingsPath)")
    } else if fileExists(settingsNorm) && !covered(settingsNorm) {
        let name = (settingsNorm as NSString).lastPathComponent
        if isProtectedUninstallPath(settingsPath, home: homeNorm) || name != "settings.json" {
            plan.errors.append("拒绝删除受保护的 settings：\(settingsPath)")
        } else if !userConfigOwned {
            plan.skipped.append(UninstallSkipped(path: settingsNorm, reason: "不属于本次卸载对象（保留）"))
        } else {
            addTarget(settingsNorm, kind: "file", label: "应用设置（settings.json）")
        }
    }
    return plan
}

// MARK: - 纯函数（tests/mac/test_installer_contract.py 里有一份同规则的镜像单测）

/// 把 --source 与清单里的 assets[].name 拼成下载 URL。
/// 去掉 base 尾部与 name 头部的斜杠，保证中间恰好一个 `/`。
func joinURL(base: String, name: String) -> String {
    var b = base
    while b.count > 1 && b.hasSuffix("/") { b.removeLast() }
    var n = name
    while n.hasPrefix("/") { n.removeFirst() }
    return b + "/" + n
}

struct Asset {
    let name: String
    let sha256: String
    let size: Int
    let platform: String
    let arch: String
    let browserURL: String
}

/// 优先精确匹配 platform/arch；老清单字段缺失时按文件名里的 `-mac-arm64` 兜底。
func selectAsset(_ assets: [Asset], platform: String = "mac", arch: String = "arm64") -> Asset? {
    if let exact = assets.first(where: { $0.platform == platform && $0.arch == arch }) {
        return exact
    }
    let needle = "-\(platform)-\(arch)"
    return assets.first { $0.name.contains(needle) }
}

struct Mirror {
    let label: String
    let url: String
}

struct MirrorFailure {
    let label: String
    let url: String
    let message: String
}

struct AllMirrorsFailed: Error, CustomStringConvertible {
    let failures: [MirrorFailure]
    var description: String {
        let lines = failures.map { "  - \($0.label) \($0.url)：\($0.message)" }
        return "所有源都失败（共 \(failures.count) 个）：\n" + lines.joined(separator: "\n")
    }
}

/// 依次尝试 mirrors；全失败时把每个源的错误原文一起带出去（不吞错）。
func tryMirrors<T>(
    _ mirrors: [Mirror],
    _ attempt: (String) -> Result<T, Error>
) -> Result<(label: String, url: String, value: T), AllMirrorsFailed> {
    var failures: [MirrorFailure] = []
    for mirror in mirrors {
        switch attempt(mirror.url) {
        case .success(let value):
            return .success((label: mirror.label, url: mirror.url, value: value))
        case .failure(let error):
            var message = "\(error)"
            if let localized = error as? LocalizedError, let description = localized.errorDescription {
                message = description
            }
            failures.append(MirrorFailure(label: mirror.label, url: mirror.url, message: message))
        }
    }
    return .failure(AllMirrorsFailed(failures: failures))
}

struct InstallerError: Error, CustomStringConvertible {
    let message: String
    var description: String { message }
}

// MARK: - HTTP（同步封装）

enum HTTPError: Error, LocalizedError {
    case badURL(String)
    case network(String)
    case status(Int)
    case emptyBody

    var errorDescription: String? {
        switch self {
        case .badURL(let value): return "非法 URL：\(value)"
        case .network(let message): return "网络错误：\(message)"
        case .status(let code): return "HTTP \(code)"
        case .emptyBody: return "响应为空"
        }
    }
}

final class Box<T> {
    private let lock = NSLock()
    private var value: T

    init(_ value: T) { self.value = value }

    func set(_ newValue: T) {
        lock.lock()
        value = newValue
        lock.unlock()
    }

    func get() -> T {
        lock.lock()
        defer { lock.unlock() }
        return value
    }
}

/// GET 一个 URL，仅接受 200；`retries` 是「首次之外的重试次数」。
func httpGet(_ urlString: String, timeout: Double = 30, retries: Int = 2) -> Result<Data, Error> {
    guard let url = URL(string: urlString) else {
        return .failure(HTTPError.badURL(urlString))
    }
    var lastError: Error = HTTPError.network("未尝试")
    for attempt in 0...max(0, retries) {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = timeout
        configuration.timeoutIntervalForResource = timeout * 4
        let session = URLSession(configuration: configuration)
        let semaphore = DispatchSemaphore(value: 0)
        let outcome = Box<Result<Data, Error>>(.failure(HTTPError.network("未完成")))

        let task = session.dataTask(with: url) { data, response, error in
            if let error = error {
                outcome.set(.failure(HTTPError.network(error.localizedDescription)))
            } else if let http = response as? HTTPURLResponse, http.statusCode != 200 {
                outcome.set(.failure(HTTPError.status(http.statusCode)))
            } else if let data = data, !data.isEmpty {
                outcome.set(.success(data))
            } else {
                outcome.set(.failure(HTTPError.emptyBody))
            }
            semaphore.signal()
        }
        task.resume()

        if semaphore.wait(timeout: .now() + timeout * 4 + 30) == .timedOut {
            task.cancel()
            outcome.set(.failure(HTTPError.network("超时（\(Int(timeout))s 无响应）")))
        }
        session.invalidateAndCancel()

        switch outcome.get() {
        case .success(let data):
            return .success(data)
        case .failure(let error):
            lastError = error
            if attempt < retries {
                Thread.sleep(forTimeInterval: Double(attempt + 1))
            }
        }
    }
    return .failure(lastError)
}

/// 下载到磁盘并（可选）校验 sha256；写盘用 atomic，半截文件不会留在目标路径。
func downloadFile(
    url: String,
    dest: String,
    timeout: Double = 60,
    retries: Int = 2,
    expectedSha256: String? = nil
) -> Result<Int, Error> {
    let result = httpGet(url, timeout: timeout, retries: retries)
    guard case .success(let data) = result else {
        if case .failure(let error) = result { return .failure(error) }
        return .failure(HTTPError.network("未知错误"))
    }
    if let expected = expectedSha256?.lowercased(), !expected.isEmpty {
        let actual = sha256Hex(data)
        if actual != expected {
            return .failure(InstallerError(message: "sha256 不匹配：期望 \(expected)，实际 \(actual)"))
        }
    }
    let destination = expandPath(dest)
    do {
        let parent = (destination as NSString).deletingLastPathComponent
        try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
        try data.write(to: URL(fileURLWithPath: destination), options: .atomic)
        return .success(data.count)
    } catch {
        return .failure(InstallerError(message: "写盘失败 \(destination)：\(error.localizedDescription)"))
    }
}

// MARK: - 外部命令（输出落临时文件，避免管道缓冲死锁）

struct CommandResult {
    let status: Int32
    let output: String
    let command: String

    var ok: Bool { status == 0 }
}

// b-1470：R 包验收探针的完整结果（版本表 + ``! 包名: 载入错误`` 诊断）。
struct PackageVerification {
    let versions: [String: String]
    let diagnostics: [String: String]

    var ok: Bool { kRTargetPackages.allSatisfy { versions[$0] != nil } }

    var diagnosticsText: String {
        diagnostics.keys.sorted()
            .map { "\($0): \(diagnostics[$0] ?? "")" }
            .joined(separator: "；")
    }
}

let kSearchPath = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

func runCommand(
    _ executable: String,
    _ arguments: [String],
    environment extra: [String: String] = [:],
    workingDirectory: String? = nil,
    timeout: Double? = nil
) -> CommandResult {
    let display = ([executable] + arguments).map { argument in
        argument.contains(" ") ? "'\(argument)'" : argument
    }.joined(separator: " ")

    guard fileExists(executable) else {
        return CommandResult(status: 127, output: "找不到可执行文件：\(executable)", command: display)
    }

    let process = Process()
    process.executableURL = URL(fileURLWithPath: executable)
    process.arguments = arguments
    var environment = ProcessInfo.processInfo.environment
    for (key, value) in extra { environment[key] = value }
    let inheritedPath = environment["PATH"] ?? "/usr/bin:/bin"
    environment["PATH"] = kSearchPath + ":" + inheritedPath
    process.environment = environment
    if let workingDirectory = workingDirectory {
        process.currentDirectoryURL = URL(fileURLWithPath: workingDirectory)
    }

    let outputPath = (NSTemporaryDirectory() as NSString)
        .appendingPathComponent("toxlib-installer-\(UUID().uuidString).log")
    FileManager.default.createFile(atPath: outputPath, contents: Data())
    guard let outputHandle = FileHandle(forWritingAtPath: outputPath) else {
        return CommandResult(status: 127, output: "无法创建输出缓冲：\(outputPath)", command: display)
    }
    process.standardOutput = outputHandle
    process.standardError = outputHandle

    // b-1470：可选超时——超时先 terminate，5s 未退再 SIGKILL，避免 waitUntilExit 无限阻塞。
    let done = DispatchSemaphore(value: 0)
    if timeout != nil {
        process.terminationHandler = { _ in done.signal() }
    }
    do {
        try process.run()
    } catch {
        try? outputHandle.close()
        try? FileManager.default.removeItem(atPath: outputPath)
        return CommandResult(status: 127, output: "启动失败：\(error.localizedDescription)", command: display)
    }
    var timedOut = false
    if let timeout = timeout {
        if done.wait(timeout: .now() + timeout) == .timedOut {
            timedOut = true
            process.terminate()
            if done.wait(timeout: .now() + 5) == .timedOut {
                kill(process.processIdentifier, SIGKILL)
                _ = done.wait(timeout: .now() + 5)
            }
        }
    } else {
        process.waitUntilExit()
    }
    try? outputHandle.close()
    let output = (try? String(contentsOfFile: outputPath, encoding: .utf8)) ?? ""
    try? FileManager.default.removeItem(atPath: outputPath)
    if timedOut {
        return CommandResult(
            status: 124,
            output: "超时（\(Int(timeout ?? 0))s）已终止：\(display)\n" + output,
            command: display
        )
    }
    return CommandResult(status: process.terminationStatus, output: output, command: display)
}

// MARK: - 机型与工具定位

func macArchitecture() -> String {
    trim(runCommand("/usr/bin/uname", ["-m"]).output)
}

func findBrew() -> String? {
    firstExecutable(["/opt/homebrew/bin/brew", "/usr/local/bin/brew"])
}

func findRscript(explicit: String?) -> String? {
    if let explicit = explicit, isExecutable(expandPath(explicit)) {
        return expandPath(explicit)
    }
    let fixed = [
        "/opt/homebrew/bin/Rscript",
        "/usr/local/bin/Rscript",
        "/Library/Frameworks/R.framework/Resources/bin/Rscript",
    ]
    if let found = firstExecutable(fixed) { return found }
    if let brew = findBrew() {
        let prefix = trim(runCommand(brew, ["--prefix"]).output)
        if !prefix.isEmpty, isExecutable(prefix + "/bin/Rscript") {
            return prefix + "/bin/Rscript"
        }
    }
    return nil
}

func findUv() -> String? {
    let home = NSHomeDirectory()
    let candidates = [
        home + "/.local/bin/uv",
        "/opt/homebrew/bin/uv",
        "/usr/local/bin/uv",
    ]
    if let found = firstExecutable(candidates) { return found }
    if let python = findSystemPython() {
        let base = trim(runCommand(python, ["-m", "site", "--user-base"]).output)
        if !base.isEmpty, isExecutable(base + "/bin/uv") {
            return base + "/bin/uv"
        }
    }
    return nil
}

func findSystemPython() -> String? {
    firstExecutable(["/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"])
}

func pythonVersion(_ executable: String) -> String? {
    guard isExecutable(executable) else { return nil }
    let result = runCommand(executable, ["-V"])
    guard result.ok else { return nil }
    let version = trim(result.output)
    return version.isEmpty ? nil : version
}

// MARK: - 依赖探测与版本适用性（b-1086）

func parseVersionTuple(_ text: String?) -> (major: Int, minor: Int, patch: Int)? {
    guard let text = text, !text.isEmpty else { return nil }
    let pattern = "(\\d+)\\.(\\d+)(?:\\.(\\d+))?"
    guard let regex = try? NSRegularExpression(pattern: pattern) else { return nil }
    let ns = text as NSString
    guard let match = regex.firstMatch(in: text, range: NSRange(location: 0, length: ns.length)) else {
        return nil
    }
    let major = Int(ns.substring(with: match.range(at: 1))) ?? 0
    let minor = Int(ns.substring(with: match.range(at: 2))) ?? 0
    var patch = 0
    if match.range(at: 3).location != NSNotFound {
        patch = Int(ns.substring(with: match.range(at: 3))) ?? 0
    }
    return (major, minor, patch)
}

func versionLabel(_ parsed: (major: Int, minor: Int, patch: Int)) -> String {
    "\(parsed.major).\(parsed.minor).\(parsed.patch)"
}

func classifyPythonVersion(_ versionText: String?) -> (Bool, String) {
    guard let parsed = parseVersionTuple(versionText) else {
        return (false, "无法解析 Python 版本（\(versionText ?? "空")）")
    }
    let label = versionLabel(parsed)
    if parsed.major == 3 && parsed.minor == 12 {
        return (true, "\(label) 适用（\(kPythonCompatLabel)）")
    }
    return (false, "\(label) 不适用（仅 \(kPythonCompatLabel) 适用）")
}

func classifyRVersion(_ versionText: String?) -> (Bool, String) {
    guard let parsed = parseVersionTuple(versionText) else {
        return (false, "无法解析 R 版本（\(versionText ?? "空")）")
    }
    let label = versionLabel(parsed)
    if parsed.major > kRMinMajor || (parsed.major == kRMinMajor && parsed.minor >= kRMinMinor) {
        return (true, "R \(label) 适用（\(kRCompatLabel)）")
    }
    return (false, "R \(label) 不适用（需 \(kRCompatLabel)）")
}

func isPython312(_ version: String?) -> Bool {
    classifyPythonVersion(version).0
}

func isRApplicable(_ version: String?) -> Bool {
    classifyRVersion(version).0
}

func parsePythonVersionOutput(_ output: String) -> String? {
    let pattern = "(?i)Python\\s+(\\d+\\.\\d+(?:\\.\\d+)?)"
    if let regex = try? NSRegularExpression(pattern: pattern) {
        let ns = output as NSString
        if let match = regex.firstMatch(in: output, range: NSRange(location: 0, length: ns.length)) {
            return ns.substring(with: match.range(at: 1))
        }
    }
    if let parsed = parseVersionTuple(output) { return versionLabel(parsed) }
    return nil
}

func parseRVersionOutput(_ output: String) -> String? {
    for pattern in ["(?i)R\\s+version\\s+(\\d+\\.\\d+(?:\\.\\d+)?)",
                    "(?i)version\\s+(\\d+\\.\\d+(?:\\.\\d+)?)"] {
        if let regex = try? NSRegularExpression(pattern: pattern) {
            let ns = output as NSString
            if let match = regex.firstMatch(in: output, range: NSRange(location: 0, length: ns.length)) {
                return ns.substring(with: match.range(at: 1))
            }
        }
    }
    if let parsed = parseVersionTuple(output) { return versionLabel(parsed) }
    return nil
}

func probePythonVersionNumber(_ executable: String) -> String? {
    guard isExecutable(executable) else { return nil }
    let result = runCommand(executable, ["-V"])
    if result.ok || !trim(result.output).isEmpty {
        if let parsed = parsePythonVersionOutput(result.output) { return parsed }
    }
    let alt = runCommand(executable, ["-c", "import sys; print('%d.%d.%d' % sys.version_info[:3])"])
    return parsePythonVersionOutput(alt.output)
}

func probeRVersionNumber(_ executable: String) -> String? {
    guard isExecutable(executable) else { return nil }
    let result = runCommand(executable, ["--version"])
    return parseRVersionOutput(result.output)
}

struct DependencyCandidate {
    let kind: String
    let path: String
    let executable: String
    let version: String?
    let source: String
    let applicable: Bool
    let reason: String

    func asDictionary() -> [String: Any] {
        [
            "kind": kind,
            "path": path,
            "executable": executable,
            "version": version ?? NSNull(),
            "source": source,
            "applicable": applicable,
            "reason": reason,
        ]
    }
}

func probeDependencyCandidate(kind: String, executable: String, source: String) -> DependencyCandidate? {
    let expanded = expandPath(executable)
    guard isExecutable(expanded) else { return nil }
    if kind == "python" {
        guard let version = probePythonVersionNumber(expanded) else {
            return DependencyCandidate(kind: kind, path: expanded, executable: expanded,
                                       version: nil, source: source, applicable: false,
                                       reason: "输出中无法解析版本")
        }
        let verdict = classifyPythonVersion(version)
        return DependencyCandidate(kind: kind, path: expanded, executable: expanded,
                                   version: version, source: source,
                                   applicable: verdict.0, reason: verdict.1)
    }
    guard let version = probeRVersionNumber(expanded) else {
        return DependencyCandidate(kind: kind, path: expanded, executable: expanded,
                                   version: nil, source: source, applicable: false,
                                   reason: "输出中无法解析版本")
    }
    let verdict = classifyRVersion(version)
    return DependencyCandidate(kind: kind, path: expanded, executable: expanded,
                               version: version, source: source,
                               applicable: verdict.0, reason: verdict.1)
}

func directoryNames(_ path: String) -> [String] {
    ((try? FileManager.default.contentsOfDirectory(atPath: expandPath(path))) ?? []).sorted()
}

func probeDependencyEntries(kind: String, entries: [(String, String)]) -> [DependencyCandidate] {
    var seen = Set<String>()
    var results: [DependencyCandidate] = []
    for (path, source) in entries {
        let expanded = expandPath(path)
        let key = expanded.lowercased()
        if seen.contains(key) { continue }
        seen.insert(key)
        if let candidate = probeDependencyCandidate(kind: kind, executable: expanded, source: source) {
            results.append(candidate)
        }
    }
    return results
}

func condaRootDirs() -> [String] {
    let home = NSHomeDirectory()
    return [
        home + "/miniconda3", home + "/miniforge3", home + "/anaconda3",
        home + "/mambaforge", "/opt/miniconda3", "/opt/anaconda3",
        home + "/.local/miniconda3", "/usr/local/miniconda3",
        "/opt/homebrew/Caskroom/miniconda/base",
        "/opt/homebrew/Caskroom/miniforge/base",
    ]
}

func discoverPythonCandidates() -> [DependencyCandidate] {
    var entries: [(String, String)] = []
    var pathDirs = (ProcessInfo.processInfo.environment["PATH"] ?? "")
        .split(separator: ":").map(String.init)
    pathDirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    for dir in pathDirs {
        for name in ["python3", "python"] {
            let candidate = dir + "/" + name
            if isExecutable(candidate) { entries.append((candidate, "path")) }
        }
    }
    for (path, source) in [
        ("/usr/bin/python3", "standard"),
        ("/opt/homebrew/bin/python3", "homebrew"),
        ("/usr/local/bin/python3", "standard"),
    ] {
        if isExecutable(path) { entries.append((path, source)) }
    }
    for dir in ["/opt/homebrew/bin", "/usr/local/bin"] {
        let source = dir.contains("homebrew") ? "homebrew" : "standard"
        for name in directoryNames(dir) where name.hasPrefix("python3.") {
            entries.append((dir + "/" + name, source))
        }
    }
    for name in directoryNames("/opt/homebrew/opt") where name.hasPrefix("python@") {
        for binName in ["python3", "python3.12"] {
            entries.append(("/opt/homebrew/opt/\(name)/bin/\(binName)", "homebrew"))
        }
    }
    for version in directoryNames("/Library/Frameworks/Python.framework/Versions")
        where version != "Current" {
        entries.append(("/Library/Frameworks/Python.framework/Versions/\(version)/bin/python3", "standard"))
    }
    let home = NSHomeDirectory()
    for version in directoryNames(home + "/.pyenv/versions") {
        entries.append((home + "/.pyenv/versions/\(version)/bin/python3", "pyenv"))
    }
    for root in condaRootDirs() {
        entries.append((root + "/bin/python3", "conda"))
        entries.append((root + "/bin/python", "conda"))
        for envName in directoryNames(root + "/envs") {
            entries.append((root + "/envs/\(envName)/bin/python3", "conda"))
        }
    }
    for version in directoryNames(home + "/.local/share/uv/python") {
        entries.append((home + "/.local/share/uv/python/\(version)/bin/python3", "uv"))
    }
    for version in directoryNames(home + "/.local/share/mise/installs/python") {
        entries.append((home + "/.local/share/mise/installs/python/\(version)/bin/python3", "mise"))
    }
    for version in directoryNames(home + "/.asdf/installs/python") {
        entries.append((home + "/.asdf/installs/python/\(version)/bin/python3", "asdf"))
    }
    for dataRoot in [home + "/.toxlib", home + "/.toxlocal"] {
        entries.append((dataRoot + "/python/bin/python3", "toxlib"))
    }
    return probeDependencyEntries(kind: "python", entries: entries)
}

func discoverRCandidates() -> [DependencyCandidate] {
    var entries: [(String, String)] = []
    var pathDirs = (ProcessInfo.processInfo.environment["PATH"] ?? "")
        .split(separator: ":").map(String.init)
    pathDirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]
    for dir in pathDirs {
        let candidate = dir + "/Rscript"
        if isExecutable(candidate) { entries.append((candidate, "path")) }
    }
    for (path, source) in [
        ("/opt/homebrew/bin/Rscript", "homebrew"),
        ("/usr/local/bin/Rscript", "standard"),
        ("/Library/Frameworks/R.framework/Resources/bin/Rscript", "r-framework"),
        ("/opt/homebrew/opt/r/bin/Rscript", "homebrew"),
    ] {
        if isExecutable(path) { entries.append((path, source)) }
    }
    for version in directoryNames("/Library/Frameworks/R.framework/Versions")
        where version != "Current" {
        entries.append(("/Library/Frameworks/R.framework/Versions/\(version)/Resources/bin/Rscript", "r-framework"))
    }
    let home = NSHomeDirectory()
    entries.append((home + "/.local/bin/Rscript", "standard"))
    for root in condaRootDirs() {
        entries.append((root + "/bin/Rscript", "conda"))
        for envName in directoryNames(root + "/envs") {
            entries.append((root + "/envs/\(envName)/bin/Rscript", "conda"))
        }
    }
    if let brew = findBrew() {
        let prefix = trim(runCommand(brew, ["--prefix"]).output)
        if !prefix.isEmpty { entries.append((prefix + "/bin/Rscript", "homebrew")) }
    }
    return probeDependencyEntries(kind: "r", entries: entries)
}

func dependencyScanPayload() -> [String: Any] {
    [
        "python": discoverPythonCandidates().map { $0.asDictionary() },
        "r": discoverRCandidates().map { $0.asDictionary() },
    ]
}

func scanDependenciesJSON() -> String {
    let payload = dependencyScanPayload()
    if let data = try? JSONSerialization.data(withJSONObject: payload,
                                              options: [.prettyPrinted, .sortedKeys]),
       let text = String(data: data, encoding: .utf8) {
        return text
    }
    return "{}"
}

func swiftCompiler() -> String? {
    let candidates = ["/usr/bin/swiftc", "/opt/homebrew/bin/swiftc"]
    for candidate in candidates {
        if isExecutable(candidate), runCommand(candidate, ["--version"]).ok {
            return candidate
        }
    }
    return nil
}

// MARK: - 版本清单

struct Manifest {
    let schema: String
    let version: String
    let tagName: String
    let assets: [Asset]
}

func parseManifest(_ data: Data) -> Result<Manifest, Error> {
    guard let raw = try? JSONSerialization.jsonObject(with: data),
          let object = raw as? [String: Any],
          let assetsRaw = object["assets"] as? [[String: Any]],
          let version = object["version"] as? String, !version.isEmpty else {
        return .failure(InstallerError(message: "versions.json 结构不符（缺 version / assets）"))
    }
    var assets: [Asset] = []
    for item in assetsRaw {
        guard let name = item["name"] as? String, !name.isEmpty else { continue }
        let sha = (item["sha256"] as? String) ?? ""
        let size = (item["size"] as? Int) ?? Int((item["size"] as? Double) ?? 0)
        let platform = (item["platform"] as? String) ?? ""
        let arch = (item["arch"] as? String) ?? ""
        let browser = (item["browser_download_url"] as? String) ?? ""
        assets.append(Asset(name: name, sha256: sha, size: size, platform: platform, arch: arch, browserURL: browser))
    }
    if assets.isEmpty {
        return .failure(InstallerError(message: "versions.json 的 assets 为空"))
    }
    return .success(Manifest(
        schema: (object["schema"] as? String) ?? "",
        version: version,
        tagName: (object["tag_name"] as? String) ?? "v\(version)",
        assets: assets
    ))
}

/// b-1234：从安装根源码的 ``core/version.py`` 读取 ``TOOL_VERSION_NUMBER``（版本唯一真源）。
/// Toxlib.app 的 ``Info.plist`` 版本用它派生，避免「清单版本 / 安装器模板 / 源码版本」三处漂移；
/// 找不到时由调用方回退到 ``manifest.version``。
func sourceVersionAt(_ installDir: String) -> String? {
    let path = installDir + "/core/version.py"
    guard let text = try? String(contentsOfFile: path, encoding: .utf8) else { return nil }
    for rawLine in text.components(separatedBy: .newlines) {
        let line = rawLine.trimmingCharacters(in: .whitespaces)
        guard line.hasPrefix("TOOL_VERSION_NUMBER") else { continue }
        guard let eq = line.firstIndex(of: "=") else { continue }
        let rhs = line[line.index(after: eq)...].trimmingCharacters(in: .whitespaces)
        guard let quote = rhs.first, quote == "\"" || quote == "'" else { continue }
        let rest = rhs.dropFirst()
        if let end = rest.firstIndex(of: quote) {
            let value = String(rest[..<end]).trimmingCharacters(in: .whitespaces)
            if !value.isEmpty { return value }
        }
    }
    return nil
}

// MARK: - 配置

struct Config {
    var source = kDefaultSource
    var installDir = kDefaultInstallDir
    var appDir = kDefaultAppDir
    var dataDir = kDefaultDataDir
    var skillSourceDir = kDefaultSkillSourceDir
    // b-1084 attempt-2：区分「显式自定义」与「默认跟随数据根」；旧配置无此字段时
    // loadConfig 按路径是否等于默认路径推断。
    var skillSourceExplicit = false
    var scanRoot = kDefaultScanRoot
    var rscriptPath: String?
    // b-1086：复用外部 Python / R 时记录选择（installer.json 的 python / rscript /
    // dependencies 字段；运行时 settings.json 写 dependencies.python 与 dependencies.r）。
    var pythonPath: String?
    var dependencies: [String: Any] = [:]
    var version: String?
    // b-697：首次安装时间（ISO8601 UTC）。GUI 拿它当安装时间的第二时间源，
    // 更新成功后的 ``last_applied.applied_at`` 优先。已有值不覆盖。
    var installedAt: String?
    // 共享源的位置与已建好的项目级软链（链指向共享源，不是仓库）。
    var skillLinks: [String] = []
    var projectRoots: [String] = []
}

func configPath() -> String {
    expandPath("~/.toxlib/installer.json")
}

/// b-1489 F2：只读读取 installer.json 里记录的 install_dir（用于判断配置是否属本次卸载对象）；
/// 文件不存在 / 非字符串 / 空串返回 nil。
func recordedConfigInstallDir(at path: String) -> String? {
    let expanded = expandPath(path)
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: expanded)),
          let raw = try? JSONSerialization.jsonObject(with: data),
          let object = raw as? [String: Any],
          let value = object["install_dir"] as? String,
          !trim(value).isEmpty else {
        return nil
    }
    return value
}

// MARK: - 应用设置（settings.json）合并（b-1084）

/// 运行时 settings.json 路径（与 Python ``adapters.ui.settings`` 同口径）。
func defaultSettingsPath() -> String {
    if let raw = ProcessInfo.processInfo.environment["TOXLIB_SETTINGS"], !raw.isEmpty {
        return expandPath(raw)
    }
    return NSHomeDirectory() + "/Library/Application Support/toxlib/settings.json"
}

/// 把安装器选择的数据根与依赖选择合并写入 settings.json（不覆盖其它键；显式
/// state_home/cache_home 仍由运行时优先使用）。写 ``paths.data_root`` 与可选
/// ``dependencies.python`` / ``dependencies.r``。
func mergeRuntimeSettings(dataDir: String, dependencies: [String: Any] = [:]) throws -> String {
    let path = defaultSettingsPath()
    var root: [String: Any] = [:]
    if let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
       let raw = try? JSONSerialization.jsonObject(with: data),
       let object = raw as? [String: Any] {
        root = object
    }
    var paths = root["paths"] as? [String: Any] ?? [:]
    paths["data_root"] = expandPath(dataDir)
    root["paths"] = paths
    if let notice = legacyDataNotice(dataDir: dataDir) {
        print(notice)
    }
    if !dependencies.isEmpty {
        var deps = root["dependencies"] as? [String: Any] ?? [:]
        for (key, value) in dependencies {
            if key == "python" || key == "r" {
                if value is NSNull { deps[key] = NSNull() } else { deps[key] = value }
            }
        }
        root["dependencies"] = deps
    }
    if root["version"] == nil { root["version"] = 1 }
    let parent = (path as NSString).deletingLastPathComponent
    try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
    let data = try JSONSerialization.data(withJSONObject: root, options: [.prettyPrinted, .sortedKeys])
    try data.write(to: URL(fileURLWithPath: path), options: .atomic)
    return path
}

func loadConfig() -> Config {
    var config = Config()
    let path = configPath()
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
          let raw = try? JSONSerialization.jsonObject(with: data),
          let object = raw as? [String: Any] else {
        return config
    }
    if let value = object["source"] as? String, !value.isEmpty { config.source = value }
    if let value = object["install_dir"] as? String, !value.isEmpty { config.installDir = value }
    if let value = object["app_dir"] as? String, !value.isEmpty { config.appDir = value }
    if let value = object["data_dir"] as? String, !value.isEmpty { config.dataDir = value }
    if let value = object["skill_source_dir"] as? String, !value.isEmpty {
        config.skillSourceDir = value
    }
    if let flag = object["skill_source_explicit"] as? Bool {
        config.skillSourceExplicit = flag
    } else if object["skill_source_dir"] != nil {
        // 旧 installer.json 没有显式标记：按路径是否等于「其保存 data_dir 的默认路径」
        // 推断（绝对默认路径视为未自定义），非默认路径视为用户显式自定义。
        config.skillSourceExplicit = inferSkillSourceExplicit(
            config.skillSourceDir, savedDataDir: config.dataDir
        )
    }
    if let value = object["scan_root"] as? String, !value.isEmpty { config.scanRoot = value }
    if let value = object["rscript"] as? String, !value.isEmpty { config.rscriptPath = value }
    if let value = object["python"] as? String, !value.isEmpty { config.pythonPath = value }
    if let value = object["dependencies"] as? [String: Any] { config.dependencies = value }
    if let value = object["version"] as? String, !value.isEmpty { config.version = value }
    if let value = object["installed_at"] as? String, !value.isEmpty { config.installedAt = value }
    if let value = object["skill_links"] as? [String] { config.skillLinks = value }
    if let value = object["project_roots"] as? [String] { config.projectRoots = value }
    return config
}

func saveConfig(_ config: Config) throws {
    let path = configPath()
    let parent = (path as NSString).deletingLastPathComponent
    try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
    var object: [String: Any] = [
        "schema": kConfigSchema,
        "source": normalizeSource(config.source),
        "install_dir": expandPath(config.installDir),
        "app_dir": expandPath(config.appDir),
        "data_dir": expandPath(config.dataDir),
        "skill_source_dir": expandPath(config.skillSourceDir),
        "skill_source_explicit": config.skillSourceExplicit,
        "scan_root": expandPath(config.scanRoot),
        "updated_at": ISO8601DateFormatter().string(from: Date()),
        "skill_links": config.skillLinks,
        "project_roots": config.projectRoots,
    ]
    if let rscript = config.rscriptPath { object["rscript"] = expandPath(rscript) }
    if let python = config.pythonPath { object["python"] = expandPath(python) }
    if !config.dependencies.isEmpty { object["dependencies"] = config.dependencies }
    if let version = config.version { object["version"] = version }
    if let installedAt = config.installedAt { object["installed_at"] = installedAt }
    let data = try JSONSerialization.data(withJSONObject: object, options: [.prettyPrinted, .sortedKeys])
    try data.write(to: URL(fileURLWithPath: path), options: .atomic)
}

func normalizeSource(_ source: String) -> String {
    var value = trim(source)
    while value.count > 1 && value.hasSuffix("/") { value.removeLast() }
    return value
}

// MARK: - 命令行

struct Options {
    var source: String?
    var installDir: String?
    var appDir: String?
    var dataDir: String?
    var skillSourceDir: String?
    var scanRoot: String?
    var projectRoots: [String] = []
    var createClaude = false
    var skillOnly = false
    var rscript: String?
    var pythonPath: String?
    var downloadPython = false
    var downloadR = false
    var skillTargets: [String] = []
    var noSkill = false
    var assumeYes = false
    var dryRun = false
    var force = false
    var json = false
    var showHelp = false
    var showVersion = false
    var command: String?
}

func parseOptions(_ arguments: [String]) -> Result<Options, InstallerError> {
    var options = Options()
    var index = 1
    while index < arguments.count {
        let argument = arguments[index]
        switch argument {
        case "--source", "--install-dir", "--app-dir", "--data-dir",
             "--skill-source-dir", "--scan-root", "--project",
             "--rscript", "--python", "--skill-target":
            guard index + 1 < arguments.count else {
                return .failure(InstallerError(message: "\(argument) 需要一个值"))
            }
            let value = arguments[index + 1]
            switch argument {
            case "--source": options.source = value
            case "--install-dir": options.installDir = value
            case "--app-dir": options.appDir = value
            case "--data-dir": options.dataDir = value
            case "--skill-source-dir": options.skillSourceDir = value
            case "--scan-root": options.scanRoot = value
            case "--project": options.projectRoots.append(value)
            case "--rscript": options.rscript = value
            case "--python": options.pythonPath = value
            default: options.skillTargets.append(value)
            }
            index += 2
            continue
        case "--yes", "-y": options.assumeYes = true
        case "--dry-run": options.dryRun = true
        case "--force": options.force = true
        case "--no-skill": options.noSkill = true
        case "--download-python": options.downloadPython = true
        case "--download-r": options.downloadR = true
        case "--create-claude": options.createClaude = true
        case "--skill-only": options.skillOnly = true
        case "--json": options.json = true
        case "--help", "-h": options.showHelp = true
        case "--version": options.showVersion = true
        default:
            if argument.hasPrefix("-") {
                return .failure(InstallerError(message: "未知参数：\(argument)（--help 看用法）"))
            }
            if options.command == nil {
                options.command = argument
            } else {
                return .failure(InstallerError(message: "多余的位置参数：\(argument)"))
            }
        }
        index += 1
    }
    return .success(options)
}

func resolvedConfig(_ options: Options) -> Config {
    var config = loadConfig()
    // b-1084 attempt-3：记住配置保存时的数据根，用于识别旧配置里 <旧数据根> 的默认
    // 共享源绝对路径（二次改数据根时不把它误判为显式自定义）。
    let savedDataDir = config.dataDir
    if let value = options.source { config.source = value }
    if let value = options.installDir { config.installDir = value }
    if let value = options.appDir { config.appDir = value }
    if let value = options.dataDir { config.dataDir = value }
    if let value = options.skillSourceDir {
        let isDefault = isDefaultSkillSourcePath(value, dataDir: config.dataDir)
            || isDefaultSkillSourcePath(value, dataDir: savedDataDir)
        if isDefault {
            // 传入的仍是默认路径（当前或旧保存数据根、含旧 GUI 透传的旧 A 默认路径）
            // → 未自定义，统一派生成当前数据根下的默认路径。
            let resolved = resolveSkillSourcePath(
                savedPath: nil, explicit: false, dataDir: config.dataDir
            )
            config.skillSourceDir = resolved.path
            config.skillSourceExplicit = resolved.explicit
        } else {
            let resolved = resolveSkillSourcePath(
                savedPath: value, explicit: true, dataDir: config.dataDir
            )
            config.skillSourceDir = resolved.path
            config.skillSourceExplicit = resolved.explicit
        }
    } else if !config.skillSourceExplicit {
        // b-1084 attempt-2/3：未显式自定义（含旧绝对默认路径）时始终跟随当前数据根。
        let resolved = resolveSkillSourcePath(
            savedPath: config.skillSourceDir, explicit: false, dataDir: config.dataDir
        )
        config.skillSourceDir = resolved.path
        config.skillSourceExplicit = resolved.explicit
    }
    if let value = options.scanRoot { config.scanRoot = value }
    if let value = options.rscript { config.rscriptPath = value }
    if let value = options.pythonPath { config.pythonPath = value }
    return config
}

/// b-1084 attempt-2：旧 `~/.toxlocal` 兼容提示（写日志用，不修改旧数据）。
func legacyDataNotice(dataDir: String) -> String? {
    let chosen = canonicalPath(dataDir)
    let legacy = expandPath(kLegacyDataDir)
    let defaultRoot = expandPath(kDefaultDataDir)
    if chosen == canonicalPath(legacy) {
        return "提示：数据根沿用旧版 \(kLegacyDataDir)：运行时按旧根布局兼容读取（状态位于旧根根目录，不删除旧数据）"
    }
    if chosen == canonicalPath(defaultRoot), fileExists(legacy) {
        let newState = expandPath(dataDir) + "/state"
        var isDir: ObjCBool = false
        var hasNew = false
        if FileManager.default.fileExists(atPath: newState, isDirectory: &isDir) {
            if isDir.boolValue {
                let entries = (try? FileManager.default.contentsOfDirectory(atPath: newState)) ?? []
                hasNew = !entries.isEmpty
            } else {
                hasNew = true
            }
        }
        if !hasNew {
            return "提示：检测到旧数据目录 \(kLegacyDataDir) 且新数据根尚无状态数据：运行时将兼容读取旧数据（原样保留、不删除不迁移）"
        }
    }
    return nil
}

func printHelp() {
    print("""
    toxlib-installer \(kInstallerVersion) — toxlib 的 Mac 安装 / 更新器

    用法：
      toxlib-installer [选项] <子命令>

    子命令：
      install             首次安装：查版 → 下载 → 校验 → 解包 → 装依赖 → 建 venv
                          → 装 R+目标包 → 编 .app → 建 CLI shim
                          → 装 skill 共享源 + 项目级链接 → 验收
      update              已停用：请用 toxlib update 或 app「设置 → 关于 → 检查更新」
      doctor              只做体检并打印，不改任何东西
      uninstall           清理 toxlib 安装与数据根（默认删数据；先打印计划并确认；
                          加 --yes 免确认，--dry-run 只打印计划不删除）
      list-skill-targets  列出探测到的项目级 .claude 与 agent 配置目录
      scan-projects       探测项目级 .claude（加 --json 输出机器可读）
      scan-dependencies   探测本机 Python / R 候选并标注版本适用性（JSON）
      preflight           只读预检：目标冲突 / 家目录残留 / 链接指向；有 FAIL 退 1
      selftest            内部纯函数自检（安装器自身用）

    选项：
      --source URL        发布源根地址（默认 \(kDefaultSource)；
                          也可用 ~/.toxlib/installer.json 的 source）
      --install-dir DIR   源码与 .venv 的位置（默认 ~/toxlib）
      --app-dir DIR       Toxlib.app 的位置（默认 ~/Applications）
      --data-dir DIR      数据根（默认 ~/.toxlib；state/cache/r_portable/skill-source 在其下；
                          旧 ~/.toxlocal 仍兼容读取）
      --skill-source-dir DIR
                          skill 本体的共享源目录（默认 \(kDefaultSkillSourceDir)；
                          安装器把 skill 复制到这里，项目级链接都指向它）
      --scan-root DIR     探测项目级 .claude 的扫描根（默认 $HOME）
      --project DIR       要链接 skill 的项目根；可重复。会在
                          <DIR>/.claude/skills/toxlib 建软链指向共享源
      --create-claude     --project 指定的目录没有 .claude 时允许新建
      --skill-only        只跑第 6 步（skill 共享源 + 链接），不下载/装依赖
                          （测试或事后补链用；仍只按 --project 建项目级链接）
      --rscript PATH      指定真 Rscript（默认自动找 brew / 框架 / PATH；需 R >= 4.2）
      --python PATH       复用指定 Python 解释器（需 3.12.x；用它建隔离 .venv）
      --download-python   即使本机有适用 Python 候选也下载官方 Python 3.12
      --download-r        即使本机有适用 R 候选也下载官方 R
      --skill-target claude
                          显式建「全局」链接 ~/.claude/skills/toxlib
                          （所有项目都会加载；不推荐，默认不建）
      --no-skill          不装 skill（不复制共享源、不建任何链接）
      --json              scan-projects 输出 JSON
      --yes               非交互（uninstall 时免确认）
      --dry-run           把将要执行的步骤全打出来，不落盘、不下载、不改系统
      --force             （已弃用；安装器不再做更新，保留只为兼容旧脚本）
      --version           打印版本
      --help              打印本帮助

    退出码：0 成功；1 失败；2 用法错误。
    """)
}

// MARK: - 安装器

final class Installer {
    let options: Options
    var config: Config
    let dryRun: Bool
    // b-1086：依赖选择与运行时 settings 合并用。
    var selectedPython: String?
    var selectedPythonSource = ""
    var selectedPythonMode = "bundled"
    var rSelectedMode = "reuse"
    var rSelectedSource = ""

    init(options: Options) {
        self.options = options
        self.config = resolvedConfig(options)
        self.dryRun = options.dryRun
    }

    var source: String { normalizeSource(config.source) }
    var installDir: String { expandPath(config.installDir) }
    var appDir: String { expandPath(config.appDir) }
    var dataDir: String { expandPath(config.dataDir) }
    var skillSourceDir: String { expandPath(config.skillSourceDir) }
    var scanRoot: String { expandPath(config.scanRoot) }
    var rPortableDir: String { dataDir + "/r_portable" }
    var rLibraryDir: String { rPortableDir + "/library" }
    var rShimPath: String { rPortableDir + "/bin/Rscript" }
    var cacheDir: String { dataDir + "/cache" }
    var venvPython: String { installDir + "/.venv/bin/python" }
    var standalonePython: String { installDir + "/.python/bin/python3" }
    var appPath: String { appDir + "/Toxlib.app" }

    func run() -> Int32 {
        switch options.command ?? "" {
        case "install":
            return runInstall()
        case "update":
            return runUpdateGuidance()
        case "doctor":
            return runDoctor()
        case "uninstall":
            return runUninstall()
        case "list-skill-targets":
            return runListSkillTargets()
        case "scan-projects":
            return runScanProjects()
        case "scan-dependencies":
            print(scanDependenciesJSON())
            return 0
        case "preflight":
            return runPreflightCommand()
        case "selftest":
            return runSelftest()
        default:
            failUsage("未知子命令：\(options.command ?? "(空)")（--help 看用法）")
            return 2
        }
    }

    var logsEnabled: Bool { installerLogEnabled(options.command, dryRun: dryRun) }
    /// b-1487 F1：卸载计划校验通过前不写日志，避免非法 installDir（含 `..` / 受保护路径）被写入。
    var logSuppressed = false

    /// b-1487 F2：所有日志写出的唯一入口——只读命令与 --dry-run 直接丢弃。
    func logInstaller(_ line: String) {
        guard logsEnabled, !logSuppressed else { return }
        appendInstallerLog(line, installDir: installDir, dataDir: dataDir)
    }

    func failUsage(_ message: String) {
        FileHandle.standardError.write(("toxlib-installer: " + message + "\n").data(using: .utf8)!)
        logInstaller("[ERROR] \(message)")
    }

    func section(_ title: String) {
        let message = "\n== \(title) =="
        print(message)
        logInstaller("== \(title) ==")
    }

    func plan(_ message: String) {
        print("[dry-run] " + message)
        logInstaller("[dry-run] \(message)")
    }

    /// 安装 / 卸载前只读占用检测；命中返回中文提示（不 kill 进程）。
    func runningBusyNotice() -> String? {
        let processes = preflightRunningProcesses(installDir: installDir, appPath: appPath)
        return processes.isEmpty ? nil : runningToxlibNotice(processes)
    }

    // MARK: install / update

    /// b-663：更新改由主体 app（Python ``adapters/updater.py``）做，安装器不再
    /// 复制一份更新实现。这里只提示入口，避免两份逻辑漂移。
    func runUpdateGuidance() -> Int32 {
        print("""
        toxlib-installer 不再执行更新。

        请用已安装的 toxlib 本体更新：
          toxlib update            # 查版并更新（--check-only 只查版）
          toxlib update --check-only
        或打开 Toxlib.app → 设置 → 关于 → 检查更新。

        安装器仍负责：install / doctor / uninstall / scan-projects / preflight / selftest。
        """)
        return 0
    }

    func runInstall() -> Int32 {
        do {
            try checkPlatform()
            // b-1485 M4：数据根 cache 提前就绪，供日志在 installDir 尚不存在时回落写入（dry-run 不落盘）。
            if !dryRun && !options.skillOnly {
                try? FileManager.default.createDirectory(atPath: cacheDir, withIntermediateDirectories: true)
            }
            logInstaller("install 开始（installDir=\(installDir)，dataDir=\(dataDir)）")
            if options.skillOnly {
                section("只跑 skill 步骤（--skill-only）")
                for finding in preflightFindings() {
                    print("[\(finding.level)] 预检：\(finding.message)")
                }
                let failures = stepSkill()
                // 不写 ~/.toxlib/installer.json：--skill-only 常用于测试/临时目录，
                // 不该把临时 install-dir 带进安装器的持久配置。
                print("\n（--skill-only：安装器配置未写入）")
                return failures.isEmpty ? 0 : 1
            }
            let manifest = try requireManifest()
            print("发布源：\(source)")
            print("最新版本：\(manifest.version)（\(manifest.tagName)，schema \(manifest.schema)）")
            // 预检只打印（CLI 不因此改变退出码；GUI 会在开跑前用 preflight 子命令阻断并发问）。
            for finding in preflightFindings() {
                let line = "[\(finding.level)] 预检：\(finding.message)"
                print(line)
                logInstaller(line)
            }
            try stepInstallPackage(manifest)
            try stepPython()
            try stepR()
            stepBuildApp(manifest)
            try stepCliShim()
            let skillFailures = stepSkill()
            config.version = manifest.version
            // b-697：首装时记安装时间，之后不覆盖（更新由 Python 更新器写 applied_at）。
            if config.installedAt == nil {
                config.installedAt = ISO8601DateFormatter().string(from: Date())
            }
            if dryRun {
                print("\n[dry-run] 配置未写入 \(configPath())")
                plan("合并写入应用设置 \(defaultSettingsPath())（paths.data_root = \(expandPath(config.dataDir))）")
            } else {
                try saveConfig(config)
                print("\n配置已写入：\(configPath())")
                do {
                    let settingsFile = try mergeRuntimeSettings(
                        dataDir: config.dataDir,
                        dependencies: runtimeDependencySettings()
                    )
                    print("应用设置已合并写入：\(settingsFile)")
                } catch {
                    print("[WARN] 写入应用设置失败（安装不受影响）：\(error)")
                }
            }
            printSummary(manifest)
            logInstaller("install 结束：\(skillFailures.isEmpty ? "成功" : "有 skill 失败项")")
            return skillFailures.isEmpty ? 0 : 1
        } catch {
            failUsage("安装失败：\(error)")
            return 1
        }
    }

    func checkPlatform() throws {
        let arch = macArchitecture()
        guard arch == "arm64" else {
            throw InstallerError(message: "本安装器只提供 macOS arm64 包（当前 uname -m = \(arch)）")
        }
    }

    func requireManifest(timeout: Double = 20, retries: Int = 2) throws -> Manifest {
        let url = joinURL(base: source, name: kManifestName)
        print("获取版本清单：\(url)")
        switch httpGet(url, timeout: timeout, retries: retries) {
        case .failure(let error):
            throw InstallerError(message: "取清单失败 \(url)：\(error)")
        case .success(let data):
            switch parseManifest(data) {
            case .failure(let error): throw error
            case .success(let manifest): return manifest
            }
        }
    }

    func stepInstallPackage(_ manifest: Manifest) throws {
        section("1/6 安装包：下载、校验、解包")
        // b-1485 M3：覆盖解包前只读占用预检（不 kill 进程）；命中即中止且非零退出。
        if dryRun {
            plan("运行中占用预检（只读：NSRunningApplication + pgrep 按安装根匹配；不杀进程）")
        } else if let notice = runningBusyNotice() {
            logInstaller("[FAIL] \(notice)")
            throw InstallerError(message: notice)
        }
        guard let asset = selectAsset(manifest.assets) else {
            let names = manifest.assets.map { $0.name }.joined(separator: ", ")
            throw InstallerError(message: "清单里没有 mac/arm64 资产（有：\(names)）")
        }
        // 清单里的绝对地址只作诊断：打包时的 base-url 可能是 127.0.0.1，Mac 连不上（b-002）。
        print("选中资产：\(asset.name)（\(asset.size) bytes，sha256 \(asset.sha256.prefix(12))…）")
        print("清单里的 browser_download_url（仅诊断，不用于下载）：\(asset.browserURL)")

        let url = joinURL(base: source, name: asset.name)
        let cached = cacheDir + "/" + asset.name
        if dryRun {
            plan("GET \(url) → \(cached)")
            plan("校验 sha256 = \(asset.sha256)")
            plan("tar -tzf 预检（拒绝绝对路径与 ..）")
            plan("tar -xzf \(cached) -C \(installDir)")
            return
        }

        try FileManager.default.createDirectory(atPath: cacheDir, withIntermediateDirectories: true)
        if fileExists(cached), let actual = sha256File(cached), actual == asset.sha256.lowercased() {
            print("复用已下载缓存：\(cached)")
        } else {
            _ = try downloadWithMirrors(
                [Mirror(label: "发布源", url: url)],
                dest: cached,
                expectedSha256: asset.sha256,
                timeout: 120,
                retries: 2
            )
        }

        try validateArchive(cached)
        try FileManager.default.createDirectory(atPath: installDir, withIntermediateDirectories: true)
        if fileExists(installDir + "/pyproject.toml") == false, !isDirectoryEmpty(installDir) {
            print("[WARN] \(installDir) 非空但没有 pyproject.toml；继续解包（不会删除其它文件）")
        }
        let extract = runCommand("/usr/bin/tar", ["-xzf", cached, "-C", installDir])
        guard extract.ok else {
            throw InstallerError(message: "解包失败：\(tailText(extract.output, lines: 20))")
        }
        print("已解包到 \(installDir)")
    }

    func isDirectoryEmpty(_ path: String) -> Bool {
        guard isDirectory(path) else { return true }
        let contents = (try? FileManager.default.contentsOfDirectory(atPath: path)) ?? []
        return contents.isEmpty
    }

    func validateArchive(_ path: String) throws {
        let listing = runCommand("/usr/bin/tar", ["-tzf", path])
        guard listing.ok else {
            throw InstallerError(message: "无法读取安装包目录：\(tailText(listing.output, lines: 10))")
        }
        for line in listing.output.split(separator: "\n") {
            let entry = String(line)
            if entry.hasPrefix("/") || entry.split(separator: "/").contains("..") {
                throw InstallerError(message: "安装包含不安全路径，拒绝解包：\(entry)")
            }
        }
    }

    func downloadWithMirrors(
        _ mirrors: [Mirror],
        dest: String,
        expectedSha256: String? = nil,
        timeout: Double = 60,
        retries: Int = 2
    ) throws -> String {
        let result = tryMirrors(mirrors) { url in
            downloadFile(url: url, dest: dest, timeout: timeout, retries: retries, expectedSha256: expectedSha256)
        }
        switch result {
        case .failure(let error):
            throw error
        case .success(let success):
            print("下载完成（\(success.label)）：\(dest)")
            return success.label
        }
    }

    // MARK: Python / uv / venv

    func runtimeDependencySettings() -> [String: Any] {
        var deps: [String: Any] = [:]
        if selectedPythonMode == "reuse", let python = selectedPython {
            deps["python"] = python
        } else if selectedPythonMode == "bundled" || selectedPythonMode == "download" {
            deps["python"] = NSNull()
        }
        if rSelectedMode == "reuse" {
            deps["r"] = rShimPath
        }
        return deps
    }

    func stepPython() throws {
        section("2/6 Python 3.12 / uv / .venv")
        if dryRun {
            plan("探测本机已有 Python 3.12.x 候选；适用则复用（不下载 PBS，用其创建隔离 .venv）")
            plan("若无适用候选：GET \(kPythonTarballNJU)（失败切 USTC 同版本路径，再切官方 \(kPythonTarballOfficial)，校验 sha256）→ 解压到 \(installDir)/.python")
            plan("uv venv --python <选中解释器> \(installDir)/.venv")
            plan("uv pip install --python \(venvPython) --index-url \(kTunaPyPI) -e .[analysis] pywebview==\(kPywebviewVersion)（失败切 \(kAliyunPyPI)）")
            return
        }

        let uv = try ensureUv()
        print("[ OK ] uv：\(uv)")

        var chosenPython = standalonePython
        if isPython312(pythonVersion(standalonePython)) {
            selectedPythonMode = "bundled"
            print("[ OK ] 复用独立 Python：\(pythonVersion(standalonePython) ?? "")")
        } else {
            var selected: DependencyCandidate? = nil
            if !options.downloadPython {
                if let explicit = options.pythonPath ?? config.pythonPath {
                    let expanded = expandPath(explicit)
                    if let candidate = probeDependencyCandidate(kind: "python", executable: expanded, source: "selected"),
                       candidate.applicable {
                        selected = candidate
                    } else {
                        print("[WARN] 指定/已存 Python 不适用：\(expanded)（需 \(kPythonCompatLabel)）")
                    }
                }
                if selected == nil {
                    selected = discoverPythonCandidates().first(where: { $0.applicable })
                }
            }
            if let candidate = selected {
                chosenPython = candidate.executable
                selectedPython = candidate.executable
                selectedPythonSource = candidate.source
                selectedPythonMode = "reuse"
                config.pythonPath = candidate.executable
                var deps = config.dependencies
                deps["python"] = [
                    "mode": "reuse",
                    "executable": candidate.executable,
                    "version": candidate.version ?? "",
                    "source": candidate.source,
                    "reason": candidate.reason,
                ]
                config.dependencies = deps
                print("[ OK ] 复用本机 Python：\(candidate.version ?? "") · \(candidate.source) · \(candidate.executable)（用其创建隔离 .venv，不下载 PBS）")
            } else {
                print("未找到适用的本机 Python 3.12.x 候选，下载 python-build-standalone 3.12")
                try installStandalonePython()
                selectedPythonMode = "bundled"
                selectedPython = nil
                config.pythonPath = nil
                var deps = config.dependencies
                deps.removeValue(forKey: "python")
                config.dependencies = deps
                chosenPython = standalonePython
            }
        }

        if fileExists(installDir + "/.venv") && !isPython312(pythonVersion(venvPython)) {
            print("[WARN] 现有 .venv 不是 3.12，重建")
            try? FileManager.default.removeItem(atPath: installDir + "/.venv")
        }
        if !fileExists(venvPython) {
            let venv = runCommand(uv, ["venv", "--python", chosenPython, installDir + "/.venv"])
            guard venv.ok else {
                throw InstallerError(message: "uv venv 失败：\(tailText(venv.output, lines: 20))")
            }
        }
        print("[ OK ] .venv：\(pythonVersion(venvPython) ?? "未知")")

        var failures: [String] = []
        var installed = false
        for index in [kTunaPyPI, kAliyunPyPI] {
            let result = runCommand(
                uv,
                ["pip", "install", "--python", venvPython, "--index-url", index,
                 "-e", ".[analysis]", "pywebview==\(kPywebviewVersion)"],
                workingDirectory: installDir
            )
            if result.ok {
                print("[ OK ] 应用依赖（\(index)）")
                installed = true
                break
            }
            failures.append("\(index)：\(tailText(result.output, lines: 12))")
            print("[WARN] 依赖安装失败，切下一个源：\(index)")
        }
        guard installed else {
            throw InstallerError(message: "应用依赖全部源失败：\n" + failures.joined(separator: "\n"))
        }

        let imports = runCommand(venvPython, ["-c", "import webview, objc, numpy, matplotlib"])
        guard imports.ok else {
            throw InstallerError(message: "依赖自检失败（import webview/objc/numpy/matplotlib）：\(tailText(imports.output, lines: 20))")
        }
        print("[ OK ] import webview / objc / numpy / matplotlib")
    }

    func ensureUv() throws -> String {
        if let uv = findUv() { return uv }
        var failures: [String] = []
        if let python = findSystemPython() {
            print("安装 uv：\(python) -m pip install --user uv")
            for index in [kTunaPyPI, kAliyunPyPI] {
                let result = runCommand(
                    python,
                    ["-m", "pip", "install", "--user", "--index-url", index, "uv"],
                    environment: ["PIP_DISABLE_PIP_VERSION_CHECK": "1"]
                )
                if result.ok {
                    if let uv = findUv() { return uv }
                }
                failures.append("pip(\(index))：\(tailText(result.output, lines: 12))")
            }
        } else {
            failures.append("找不到系统 python3，无法 pip 安装 uv")
        }

        // 备源：USTC 版本化镜像 → 官方 GitHub Releases（b-1177 pin 0.14.0 + sha256）。
        print("[WARN] pip 装 uv 失败，改试 USTC / 官方版本化 tarball")
        let tarball = cacheDir + "/" + kUvTarballName
        do {
            _ = try downloadWithMirrors(
                [
                    Mirror(label: "USTC", url: kUvTarballUSTC),
                    Mirror(label: "官方 GitHub Releases", url: kUvTarballOfficial),
                ],
                dest: tarball,
                expectedSha256: kUvTarballSHA256,
                timeout: 60
            )
            let unpack = cacheDir + "/uv-unpack"
            try? FileManager.default.removeItem(atPath: unpack)
            try FileManager.default.createDirectory(atPath: unpack, withIntermediateDirectories: true)
            let extract = runCommand("/usr/bin/tar", ["-xzf", tarball, "-C", unpack])
            guard extract.ok else {
                throw InstallerError(message: "解压 uv 失败：\(tailText(extract.output, lines: 10))")
            }
            if let found = findFile(named: "uv", under: unpack) {
                let targetDir = NSHomeDirectory() + "/.local/bin"
                try FileManager.default.createDirectory(atPath: targetDir, withIntermediateDirectories: true)
                let target = targetDir + "/uv"
                try? FileManager.default.removeItem(atPath: target)
                try FileManager.default.copyItem(atPath: found, toPath: target)
                try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: target)
                return target
            }
            throw InstallerError(message: "uv tarball 里没找到 uv 可执行文件")
        } catch {
            failures.append("USTC tarball：\(error)")
        }
        throw InstallerError(message: "uv 安装失败：\n" + failures.joined(separator: "\n"))
    }

    func findFile(named name: String, under root: String) -> String? {
        if let enumerator = FileManager.default.enumerator(atPath: root) {
            for case let relative as String in enumerator {
                if (relative as NSString).lastPathComponent == name {
                    let absolute = root + "/" + relative
                    if isExecutable(absolute) { return absolute }
                }
            }
        }
        return nil
    }

    func installStandalonePython() throws {
        let dest = cacheDir + "/" + kPythonTarballName
        try FileManager.default.createDirectory(atPath: cacheDir, withIntermediateDirectories: true)
        print("下载 python-build-standalone 3.12（版本化 tag \(kPythonPbsTag)；NJU 主源，USTC 备源，官方 GitHub 回退）")
        _ = try downloadWithMirrors(
            [
                Mirror(label: "NJU", url: kPythonTarballNJU),
                Mirror(label: "USTC", url: kPythonTarballUSTC),
                Mirror(label: "官方", url: kPythonTarballOfficial),
            ],
            dest: dest,
            expectedSha256: kPythonTarballSHA256,
            timeout: 120,
            retries: 2
        )
        let staging = installDir + "/.python"
        try? FileManager.default.removeItem(atPath: staging)
        try FileManager.default.createDirectory(atPath: staging, withIntermediateDirectories: true)
        let extract = runCommand("/usr/bin/tar", ["-xzf", dest, "-C", staging, "--strip-components=1"])
        guard extract.ok else {
            throw InstallerError(message: "解压 Python 失败：\(tailText(extract.output, lines: 10))")
        }
        guard let version = pythonVersion(standalonePython), isPython312(version) else {
            throw InstallerError(message: "独立 Python 版本不符：\(pythonVersion(standalonePython) ?? "未知")")
        }
        print("[ OK ] 独立 Python：\(version)")
    }

    // MARK: R / drc

    func stepR() throws {
        section("3/6 R 与目标 R 包")
        if dryRun {
            plan("探测本机 R 候选（需 >=4.2）：--rscript > 标准/Homebrew/R.framework/conda 目录；适用则复用并只装私有库")
            plan("找真 Rscript：--rscript > /opt/homebrew/bin/Rscript > /usr/local/bin > R.framework > brew --prefix")
            plan("没有 R 但有 brew：brew install r（免 sudo）")
            plan("没有 brew：打印需要管理员密码的命令后退出（不静默跳过）")
            plan("CRAN 二进制仓库：\(kTunaCranRoot)（备 \(kUstcCranRoot)），按 R 版本 + macOS flavor 解析")
            plan("目标 R 包：\(kRTargetPackages.joined(separator: ", "))（含 CRAN 闭包，排除 base + recommended）")
            plan("R CMD INSTALL --library=\(rLibraryDir) *.tgz")
            plan("对每个 .so 按 otool -L 基线名改 install_name_tool -change → codesign -f -s -")
            plan("写 \(rShimPath)（设 R_LIBS 后 exec 真 Rscript）")
            plan("验收：\(rShimPath) --vanilla -e 'library(drc); library(lme4); cat(as.character(packageVersion(\"drc\")))'（逐目标包）")
            return
        }

        var selectedCandidate: DependencyCandidate? = nil
        if !options.downloadR {
            if let explicit = config.rscriptPath {
                let expanded = expandPath(explicit)
                if let candidate = probeDependencyCandidate(kind: "r", executable: expanded, source: "selected"),
                   candidate.applicable {
                    selectedCandidate = candidate
                } else {
                    print("[WARN] 指定/已存 Rscript 不适用：\(expanded)（需 \(kRCompatLabel)）")
                }
            }
            if selectedCandidate == nil {
                selectedCandidate = discoverRCandidates().first(where: { $0.applicable })
            }
        }
        if selectedCandidate == nil {
            guard let brew = findBrew() else {
                throw InstallerError(message: rMissingMessage())
            }
            print("未找到适用的 R（\(kRCompatLabel)）候选，用 Homebrew 安装（brew install r，免 sudo）")
            let install = runCommand(brew, ["install", "r"], environment: [
                "HOMEBREW_NO_AUTO_UPDATE": "1",
                "HOMEBREW_NO_ENV_HINTS": "1",
            ], timeout: 1800)
            if !install.ok {
                throw InstallerError(message: "brew install r 失败：\(tailText(install.output, lines: 30))")
            }
            selectedCandidate = discoverRCandidates().first(where: { $0.applicable })
        }
        guard let realCandidate = selectedCandidate else {
            throw InstallerError(message: rMissingMessage())
        }
        let realRscript = realCandidate.executable
        config.rscriptPath = realRscript
        rSelectedMode = "reuse"
        rSelectedSource = realCandidate.source
        let rVersion = realCandidate.version ?? ""
        var deps = config.dependencies
        deps["r"] = [
            "mode": "reuse",
            "executable": realRscript,
            "shim": rShimPath,
            "library": rLibraryDir,
            "version": rVersion,
            "source": realCandidate.source,
            "reason": realCandidate.reason,
        ]
        config.dependencies = deps
        print("[ OK ] 真 Rscript：\(realRscript)（R \(rVersion)，来源 \(realCandidate.source)，私有库 \(rLibraryDir)）")

        if isExecutable(rShimPath),
           kRTargetPackages.allSatisfy({ fileExists(rLibraryDir + "/" + $0) }) {
            let verification = verifyPackagesDetailed(rShimPath)
            if let verification = verification, verification.ok {
                let summary = kRTargetPackages.map { "\($0) \(verification.versions[$0] ?? "")" }.joined(separator: ", ")
                print("[ OK ] 复用 \(rPortableDir)（\(summary)）")
                return
            }
            let diagText = (verification?.diagnosticsText).flatMap { $0.isEmpty ? nil : $0 } ?? "无诊断"
            print("[WARN] 现有 r_portable 校验失败（加载错误：\(diagText)），重建 library")
        }

        try FileManager.default.createDirectory(atPath: rLibraryDir, withIntermediateDirectories: true)
        let rBin = (realRscript as NSString).deletingLastPathComponent + "/R"
        guard isExecutable(rBin) else {
            throw InstallerError(message: "找不到 R 主程序：\(rBin)")
        }

        let rLibHome = trim(runCommand(realRscript, ["--vanilla", "-e", "cat(R.home(\"lib\"))"], timeout: 60).output)
        guard !rLibHome.isEmpty, isDirectory(rLibHome) else {
            throw InstallerError(message: "R.home(\"lib\") 不可用：\(rLibHome)")
        }

        let cranRoots = [
            Mirror(label: "TUNA", url: kTunaCranRoot),
            Mirror(label: "USTC", url: kUstcCranRoot),
        ]

        let resolution = try resolveCranPackages(realRscript: realRscript, roots: cranRoots)
        print("CRAN 二进制仓库：\(resolution.contrib)")
        print("依赖闭包（排除 R 自带的 base + recommended）：\(resolution.packages.count) 个包（目标包：\(kRTargetPackages.joined(separator: ", "))）")

        // 主源解析成功后，备源用同一段路径后缀拼（两个镜像的 CRAN 树布局一致）。
        let backupContrib: String?
        if let sibling = siblingRepo(resolution.contrib, from: kTunaCranRoot, to: kUstcCranRoot) {
            backupContrib = sibling
        } else if let sibling = siblingRepo(resolution.contrib, from: kUstcCranRoot, to: kTunaCranRoot) {
            backupContrib = sibling
        } else {
            backupContrib = nil
        }

        var tarballs: [String] = []
        for (offset, package) in resolution.packages.enumerated() {
            let fileName = "\(package.name)_\(package.version).tgz"
            let dest = cacheDir + "/cran/" + fileName
            // b-1470：缓存不再只凭 fileExists 复用；MD5sum（镜像提供）或 tar 完整性校验失败则删除重下。
            if fileExists(dest), tarballIsValid(dest, expectedMd5: package.md5) {
                tarballs.append(dest)
                continue
            }
            if fileExists(dest) {
                print("[WARN] 缓存 tarball 校验失败，删除后重新下载：\(fileName)")
                try? FileManager.default.removeItem(atPath: dest)
            }
            var mirrors = [Mirror(label: "主源", url: joinURL(base: resolution.contrib, name: fileName))]
            if let backupContrib = backupContrib {
                mirrors.append(Mirror(label: "备源", url: joinURL(base: backupContrib, name: fileName)))
            }
            do {
                _ = try downloadWithMirrors(mirrors, dest: dest, timeout: 120, retries: 2)
            } catch {
                throw InstallerError(message: "下载 \(fileName) 失败：\(error)")
            }
            guard tarballIsValid(dest, expectedMd5: package.md5) else {
                try? FileManager.default.removeItem(atPath: dest)
                throw InstallerError(message: "下载 \(fileName) 校验失败（MD5 / tar 完整性）")
            }
            tarballs.append(dest)
            print("  [\(offset + 1)/\(resolution.packages.count)] \(fileName)")
        }

        try writeRShim(realRscript: realRscript)

        func installTarballs() -> CommandResult {
            print("R CMD INSTALL → \(rLibraryDir)")
            return runCommand(
                rBin,
                ["CMD", "INSTALL", "--library=\(rLibraryDir)"] + tarballs,
                timeout: 1800
            )
        }

        func brokenPrivateDependencies(_ diagnostics: [String: String]) -> [String] {
            let targets = Set(kRTargetPackages)
            return diagnostics.keys.sorted().filter { name in
                guard !targets.contains(name) else { return false }
                let entry = rLibraryDir + "/" + name
                return fileExists(entry) || isDirectory(entry)
            }
        }

        func patchAndVerify() throws -> PackageVerification? {
            let patched = try patchLibraries(rLibHome: rLibHome)
            print("[ OK ] 已修补 \(patched) 个 .so 的 dylib 引用并重签")
            return verifyPackagesDetailed(rShimPath)
        }

        var install = installTarballs()
        var verification: PackageVerification? = nil
        if install.ok {
            print("[ OK ] \(resolution.packages.count) 个包已安装")
            verification = try patchAndVerify()
            if let verification = verification, verification.ok {
                let summary = kRTargetPackages.map { "\($0) \(verification.versions[$0] ?? "")" }.joined(separator: ", ")
                print("[ OK ] R 包：\(summary)（\(rShimPath)）")
                return
            }
        }

        // b-1470：安装失败或验收加载失败 → 按诊删除私有库坏依赖（或清空私有库重建；不触碰
        // R 自身库），用已缓存 tgz 在同一 contrib 重跑 R CMD INSTALL 最多 1 次。
        var diagText = verification?.diagnosticsText ?? ""
        var broken = verification.map { brokenPrivateDependencies($0.diagnostics) } ?? []
        if !install.ok, verification == nil {
            if let probe = verifyPackagesDetailed(rShimPath) {
                verification = probe
                diagText = probe.diagnosticsText
                broken = brokenPrivateDependencies(probe.diagnostics)
            }
        }
        if !install.ok {
            print("[WARN] R CMD INSTALL 失败（\(tailText(install.output, lines: 8))），清理私有库后同 contrib 重试一次")
        }
        if !broken.isEmpty {
            for dep in broken {
                let entry = rLibraryDir + "/" + dep
                print("[WARN] 删除私有库坏依赖目录以便重装：\(entry)")
                try? FileManager.default.removeItem(atPath: entry)
            }
        } else if fileExists(rLibraryDir) {
            print("[WARN] 无具体坏依赖诊断，清理私有库 \(rLibraryDir) 后同 contrib 重装（不触碰 R 自身库）")
            try? FileManager.default.removeItem(atPath: rLibraryDir)
            try? FileManager.default.createDirectory(atPath: rLibraryDir, withIntermediateDirectories: true)
        }
        install = installTarballs()
        guard install.ok else {
            let diag = diagText.isEmpty ? "无" : diagText
            throw InstallerError(
                message: "R CMD INSTALL 重试失败：\(tailText(install.output, lines: 40))；加载错误：\(diag)"
            )
        }
        print("[ OK ] \(resolution.packages.count) 个包已安装（重试）")
        let finalVerification = try patchAndVerify()
        guard let finalVerification = finalVerification, finalVerification.ok else {
            let diag = (finalVerification?.diagnosticsText).flatMap { $0.isEmpty ? nil : $0 }
                ?? (diagText.isEmpty ? "无" : diagText)
            let brokenNames = finalVerification.map { brokenPrivateDependencies($0.diagnostics) } ?? []
            let closure = brokenNames.isEmpty ? "" : "；依赖诊断（坏依赖）：\(brokenNames.joined(separator: ", "))"
            throw InstallerError(
                message: "R 包验收失败：\(rShimPath) 加载目标包（\(kRTargetPackages.joined(separator: ", "))）不成功；加载错误：\(diag)\(closure)"
            )
        }
        let summary = kRTargetPackages.map { "\($0) \(finalVerification.versions[$0] ?? "")" }.joined(separator: ", ")
        print("[ OK ] R 包：\(summary)（\(rShimPath)）")
    }

    func rMissingMessage() -> String {
        """
        没有可用的 Rscript，也没有 Homebrew，无法自动安装 R。
        R 的安装需要一次管理员密码，安装器不能静默跳过（也不该假装成功）。任选其一：

        A. 先装 Homebrew（会要管理员密码），再重跑本命令：
           /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
           /opt/homebrew/bin/brew install r

        B. 装官方 R 包（要管理员密码）：
           curl -fL -o /tmp/R.pkg "https://mirrors.tuna.tsinghua.edu.cn/CRAN/bin/macosx/base/R-4.6.2-arm64.pkg"
           sudo installer -pkg /tmp/R.pkg -target /
           注意：官方 R 的 cairo 依赖 XQuartz，没有它 svg() 出图会失败（只能无图降级）。

        装好后重跑：toxlib-installer install
        """
    }

    struct CranPackage {
        let name: String
        let version: String
        let md5: String?
    }

    struct CranResolution {
        let contrib: String
        let packages: [CranPackage]
    }

    /// 把「CRAN 根」变成实际的二进制仓库地址：R 的 contrib.url 在 macOS 上要
    /// `mac.binary.<flavor>` 才认（`type="binary"` 会退回 src/contrib）；flavor 逐个试。
    func resolveCranPackages(realRscript: String, roots: [Mirror]) throws -> CranResolution {
        let scriptPath = (NSTemporaryDirectory() as NSString).appendingPathComponent("toxlib-resolve-\(UUID().uuidString).R")
        let outPath = (NSTemporaryDirectory() as NSString).appendingPathComponent("toxlib-pkgs-\(UUID().uuidString).tsv")
        let script = """
        args <- commandArgs(trailingOnly = TRUE)
        root <- args[[1]]
        out <- args[[2]]
        targets <- c(\(kRTargetPackagesR))
        ver <- paste(R.version$major, strsplit(R.version$minor, ".", fixed = TRUE)[[1]][1], sep = ".")
        flavors <- c("sonoma-arm64", "ventura-arm64", "big-sur-arm64")
        ap <- NULL
        contrib <- NULL
        for (flavor in flavors) {
          candidate <- paste0(root, "/bin/macosx/", flavor, "/contrib/", ver)
          maybe <- tryCatch(available.packages(contriburl = candidate, type = "mac.binary"),
                            error = function(e) NULL)
          if (!is.null(maybe) && all(targets %in% rownames(maybe))) {
            ap <- maybe
            contrib <- candidate
            break
          }
        }
        if (is.null(ap)) stop(paste("CRAN 镜像里缺少目标 R 包的 macOS 二进制:", paste(targets, collapse = ", ")))
        deps <- unique(unlist(lapply(targets, function(p) {
          tools::package_dependencies(p, db = ap, recursive = TRUE)[[1]]
        })))
        pkgs <- sort(unique(c(targets, deps)))
        skip <- union(rownames(installed.packages(priority = "base")),
                      rownames(installed.packages(lib.loc = .Library, priority = "recommended")))
        pkgs <- setdiff(pkgs, skip)
        cols <- c("Package", "Version")
        if ("MD5sum" %in% colnames(ap)) {
          cols <- c(cols, "MD5sum")
        }
        info <- ap[pkgs, cols, drop = FALSE]
        writeLines(paste0("#CONTRIB#", contrib), con = out)
        write.table(info, file = out, sep = "\\t", quote = FALSE, row.names = FALSE,
                    col.names = FALSE, append = TRUE, na = "")
        """
        do {
            try script.write(toFile: scriptPath, atomically: true, encoding: .utf8)
        } catch {
            throw InstallerError(message: "写 R 依赖解析脚本失败：\(error)")
        }
        defer {
            try? FileManager.default.removeItem(atPath: scriptPath)
            try? FileManager.default.removeItem(atPath: outPath)
        }

        var failures: [String] = []
        for root in roots {
            let result = runCommand(realRscript, ["--vanilla", scriptPath, root.url, outPath], timeout: 300)
            guard result.ok else {
                failures.append("\(root.label) \(root.url)：\(tailText(result.output, lines: 10))")
                continue
            }
            guard let text = try? String(contentsOfFile: outPath, encoding: .utf8) else {
                failures.append("\(root.label)：解析输出文件缺失")
                continue
            }
            var contrib: String?
            var packages: [CranPackage] = []
            for line in text.split(separator: "\n") {
                if line.hasPrefix("#CONTRIB#") {
                    contrib = String(line.dropFirst("#CONTRIB#".count))
                    continue
                }
                let fields = line.split(separator: "\t", omittingEmptySubsequences: false).map { trim(String($0)) }
                if fields.count >= 2 {
                    let md5 = fields.count >= 3 && !fields[2].isEmpty ? fields[2] : nil
                    packages.append(CranPackage(name: fields[0], version: fields[1], md5: md5))
                }
            }
            if let contrib = contrib, !packages.isEmpty {
                return CranResolution(contrib: contrib, packages: packages)
            }
            failures.append("\(root.label)：依赖列表为空或缺少 contrib 地址")
        }
        throw InstallerError(message: "解析 CRAN 依赖失败：\n" + failures.joined(separator: "\n"))
    }

    /// 同一个 CRAN 路径在另一个镜像上的地址（`/CRAN/bin/macosx/...` 后缀相同）。
    func siblingRepo(_ repo: String, from: String, to: String) -> String? {
        guard repo.hasPrefix(from) else { return nil }
        return to + String(repo.dropFirst(from.count))
    }

    func patchLibraries(rLibHome: String) throws -> Int {
        guard let otool = firstExecutable(["/usr/bin/otool"]),
              let installNameTool = firstExecutable(["/usr/bin/install_name_tool"]),
              let codesign = firstExecutable(["/usr/bin/codesign"]) else {
            throw InstallerError(message: "缺少 otool / install_name_tool / codesign（先装 Xcode Command Line Tools）")
        }

        var blasPath: String? = nil
        var gccDir: String? = nil
        if let brew = findBrew() {
            let openblas = trim(runCommand(brew, ["--prefix", "openblas"], timeout: 30).output)
            if !openblas.isEmpty {
                let candidate = openblas + "/lib/libopenblas.0.dylib"
                if fileExists(candidate) { blasPath = candidate }
            }
            let gcc = trim(runCommand(brew, ["--prefix", "gcc"], timeout: 30).output)
            if !gcc.isEmpty {
                let candidate = gcc + "/lib/gcc/current/libgfortran.5.dylib"
                if fileExists(candidate) { gccDir = gcc + "/lib/gcc/current" }
            }
        }
        if blasPath == nil {
            let candidate = rLibHome + "/libRblas.dylib"
            if fileExists(candidate) { blasPath = candidate }
        }
        if blasPath == nil { print("[WARN] 找不到 openblas / libRblas，libRblas 引用保持原样") }
        if gccDir == nil { print("[WARN] 找不到 brew gcc 的 libgfortran，相关引用保持原样") }

        func replacement(for path: String) -> String? {
            let base = (path as NSString).lastPathComponent
            switch base {
            case "libR.dylib":
                let candidate = rLibHome + "/libR.dylib"
                return fileExists(candidate) ? candidate : nil
            case "libRlapack.dylib":
                let candidate = rLibHome + "/libRlapack.dylib"
                return fileExists(candidate) ? candidate : nil
            case "libRblas.dylib":
                return blasPath
            case "libgfortran.5.dylib":
                guard let gccDir = gccDir else { return nil }
                let candidate = gccDir + "/libgfortran.5.dylib"
                return fileExists(candidate) ? candidate : nil
            case "libquadmath.0.dylib":
                guard let gccDir = gccDir else { return nil }
                let candidate = gccDir + "/libquadmath.0.dylib"
                return fileExists(candidate) ? candidate : nil
            default:
                return nil
            }
        }

        var patched = 0
        var seen = 0
        if let enumerator = FileManager.default.enumerator(atPath: rLibraryDir) {
            for case let relative as String in enumerator {
                guard relative.hasSuffix(".so") else { continue }
                let soPath = rLibraryDir + "/" + relative
                seen += 1
                let listing = runCommand(otool, ["-L", soPath], timeout: 120)
                guard listing.ok else {
                    throw InstallerError(message: "otool -L 失败：\(soPath)\n\(tailText(listing.output, lines: 5))")
                }
                var changed = false
                for (index, rawLine) in listing.output.split(separator: "\n").enumerated() {
                    if index == 0 { continue }
                    let line = trim(String(rawLine))
                    guard let oldPath = line.split(separator: " ").first.map(String.init) else { continue }
                    guard oldPath.hasPrefix("/") || oldPath.hasPrefix("@rpath") else { continue }
                    guard let newPath = replacement(for: oldPath), newPath != oldPath else { continue }
                    let change = runCommand(installNameTool, ["-change", oldPath, newPath, soPath], timeout: 120)
                    guard change.ok else {
                        throw InstallerError(message: "install_name_tool 失败：\(soPath)\n\(oldPath) → \(newPath)\n\(tailText(change.output, lines: 5))")
                    }
                    changed = true
                }
                if changed {
                    let sign = runCommand(codesign, ["--force", "--sign", "-", soPath], timeout: 120)
                    if !sign.ok {
                        print("[WARN] codesign 失败：\(soPath)")
                    }
                    patched += 1
                }
            }
        }
        print("扫描 \(seen) 个 .so，修补 \(patched) 个")
        return patched
    }

    func writeRShim(realRscript: String) throws {
        let binDir = rPortableDir + "/bin"
        try FileManager.default.createDirectory(atPath: binDir, withIntermediateDirectories: true)
        let content = """
        #!/bin/sh
        HERE=$(cd "$(dirname "$0")/.." && pwd)
        export R_LIBS="$HERE/library${R_LIBS:+:$R_LIBS}"
        exec "\(realRscript)" "$@"
        """
        let temp = rShimPath + ".tmp"
        try content.write(toFile: temp, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: temp)
        try? FileManager.default.removeItem(atPath: rShimPath)
        try FileManager.default.moveItem(atPath: temp, toPath: rShimPath)
        print("[ OK ] 写 shim：\(rShimPath)")
    }

    /// b-1470：探针完整版——失败时输出 `! 包名: 载入错误` 并递归 DESCRIPTION 闭包列出坏依赖。
    func verifyPackagesDetailed(_ rscript: String) -> PackageVerification? {
        let probeR = kRProbePackages.map { "\"\($0)\"" }.joined(separator: ",")
        let code = """
        base <- c('', 'R', 'base', 'compiler', 'datasets', 'graphics', 'grDevices', 'grid', 'methods', 'parallel', 'splines', 'stats', 'stats4', 'tcltk', 'tools', 'translations', 'utils')
        probe_diag <- function(p, seen) {
          if (p %in% seen) return(invisible(NULL))
          seen <- c(seen, p)
          err <- tryCatch({ suppressWarnings(suppressPackageStartupMessages(loadNamespace(p))); '' }, error = function(e) conditionMessage(e))
          if (nzchar(err)) cat('! ', p, ': ', gsub('[\\r\\n]+', ' ', substr(err, 1, 200)), '\\n', sep = '')
          d <- tryCatch(suppressWarnings(packageDescription(p)), error = function(e) NULL)
          if (is.null(d) || length(d) == 0 || (length(d) == 1 && is.na(d))) return(invisible(NULL))
          vals <- unlist(lapply(c('Depends', 'Imports', 'LinkingTo'), function(f) { v <- d[[f]]; if (is.null(v) || length(v) == 0 || is.na(v)) '' else v }))
          if (length(vals) == 0) return(invisible(NULL))
          parts <- trimws(sub('[(].*$', '', trimws(unlist(strsplit(vals, ',')))))
          parts <- parts[nzchar(parts)]
          parts <- setdiff(parts, c(base, seen))
          for (q in parts) probe_diag(q, seen)
        }
        for (p in c(\(probeR))) {
          ok <- suppressWarnings(suppressPackageStartupMessages(requireNamespace(p, quietly = TRUE)))
          v <- if (ok) as.character(tryCatch(packageVersion(p), error = function(e) "")) else ""
          cat(p, "=", if (nzchar(v)) v else "missing", "\\n", sep = "")
          if (!ok) {
            d0 <- tryCatch(suppressWarnings(packageDescription(p)), error = function(e) NULL)
            if (!(is.null(d0) || length(d0) == 0 || (length(d0) == 1 && is.na(d0)))) {
              tryCatch(probe_diag(p, character(0)), error = function(e) NULL)
            }
          }
        }
        """
        let result = runCommand(rscript, ["--vanilla", "-e", code], timeout: 120)
        guard result.ok else { return nil }
        var versions: [String: String] = [:]
        var diagnostics: [String: String] = [:]
        for rawLine in trim(result.output).split(separator: "\n") {
            let line = trim(String(rawLine))
            if line.hasPrefix("!") {
                let rest = trim(String(line.dropFirst()))
                if let colon = rest.firstIndex(of: ":") {
                    let name = trim(String(rest[..<colon]))
                    let message = trim(String(rest[rest.index(after: colon)...]))
                    if !name.isEmpty, !message.isEmpty { diagnostics[name] = message }
                }
                continue
            }
            let parts = line.split(separator: "=", maxSplits: 1).map { trim(String($0)) }
            guard parts.count == 2, !parts[0].isEmpty, !parts[1].isEmpty, parts[1] != "missing" else { continue }
            versions[parts[0]] = parts[1]
        }
        return PackageVerification(versions: versions, diagnostics: diagnostics)
    }

    func verifyPackages(_ rscript: String) -> [String: String]? {
        guard let verification = verifyPackagesDetailed(rscript), verification.ok else { return nil }
        return verification.versions
    }

    func verifyDrc(_ rscript: String) -> String? {
        guard let versions = verifyPackages(rscript) else { return nil }
        return versions["drc"]
    }

    // MARK: .app

    func stepBuildApp(_ manifest: Manifest) {
        section("4/6 薄壳 Toxlib.app")
        let sourceFile = installDir + "/tools/mac/launcher/ToxlibLauncher.swift"
        let executable = appPath + "/Contents/MacOS/toxlib"
        let appVersion = sourceVersionAt(installDir) ?? manifest.version

        if dryRun {
            plan("swiftc -O -swift-version 5 -framework Foundation \(sourceFile) -o \(executable)")
            plan("写 \(appPath)/Contents/Info.plist（版本 \(appVersion)）")
            plan("写 \(appPath)/Contents/Resources/installdir = \(installDir)")
            plan("ln -sf \(installDir)/.venv/bin/python \(appPath)/Contents/MacOS/toxlib-py（b-1700 P6 薄壳 execv 软链）")
            plan("从 \(installDir)/tools/mac/launcher/AppIcon.png 生成图标（有 sips/iconutil 时 .icns）")
            plan("codesign --force --deep --sign - \(appPath)")
            return
        }

        guard let swiftc = swiftCompiler() else {
            print("""
            [WARN] 没有可用的 Xcode Command Line Tools（swiftc），无法生成 .app 窗口壳。
                   请运行：xcode-select --install
                   装好后重跑：toxlib-installer install
                   本次降级为 CLI-only；GUI 可用：
                     \(venvPython) -m adapters.ui --open-browser
            """)
            return
        }
        guard fileExists(sourceFile) else {
            print("[WARN] 找不到薄壳源码 \(sourceFile)，跳过 .app（源码包可能不完整）")
            return
        }

        do {
            try FileManager.default.createDirectory(atPath: appPath + "/Contents/MacOS", withIntermediateDirectories: true)
            try FileManager.default.createDirectory(atPath: appPath + "/Contents/Resources", withIntermediateDirectories: true)
            let build = runCommand(
                swiftc,
                ["-O", "-swift-version", "5", "-framework", "Foundation", sourceFile, "-o", executable]
            )
            guard build.ok else {
                print("[WARN] swiftc 编译薄壳失败：\(tailText(build.output, lines: 20))")
                return
            }

            // b-694：图标。仓库里只放源 PNG；这里优先用系统 sips + iconutil 生成
            // .icns，缺工具时降级为直接拷 PNG（都不影响安装是否成功）。
            let resourcesDir = appPath + "/Contents/Resources"
            let iconSource = installDir + "/tools/mac/launcher/AppIcon.png"
            var iconFile = ""
            if fileExists(iconSource),
               let iconData = FileManager.default.contents(atPath: iconSource) {
                try? iconData.write(to: URL(fileURLWithPath: resourcesDir + "/AppIcon.png"))
                iconFile = "AppIcon.png"
                if let sips = firstExecutable(["/usr/bin/sips"]),
                   let iconutil = firstExecutable(["/usr/bin/iconutil"]) {
                    let iconset = NSTemporaryDirectory()
                        + "toxlib-icon-\(ProcessInfo.processInfo.processIdentifier).iconset"
                    try? FileManager.default.removeItem(atPath: iconset)
                    do {
                        try FileManager.default.createDirectory(atPath: iconset, withIntermediateDirectories: true)
                        let variants: [(Int, String)] = [
                            (16, "icon_16x16"), (32, "icon_16x16@2x"),
                            (32, "icon_32x32"), (64, "icon_32x32@2x"),
                            (128, "icon_128x128"), (256, "icon_128x128@2x"),
                            (256, "icon_256x256"), (512, "icon_256x256@2x"),
                            (512, "icon_512x512"), (1024, "icon_512x512@2x"),
                        ]
                        var iconsetOK = true
                        for (size, name) in variants {
                            let out = iconset + "/" + name + ".png"
                            if !runCommand(sips, ["-z", "\(size)", "\(size)", iconSource, "--out", out]).ok {
                                iconsetOK = false
                                break
                            }
                        }
                        let icns = resourcesDir + "/AppIcon.icns"
                        if iconsetOK, runCommand(iconutil, ["-c", "icns", iconset, "-o", icns]).ok,
                           fileExists(icns) {
                            iconFile = "AppIcon.icns"
                            try? FileManager.default.removeItem(atPath: resourcesDir + "/AppIcon.png")
                        } else {
                            print("[WARN] 生成 .icns 失败，降级为 Resources/AppIcon.png")
                        }
                    }
                    try? FileManager.default.removeItem(atPath: iconset)
                } else {
                    print("[WARN] 没有 sips/iconutil，图标降级为 Resources/AppIcon.png")
                }
            }

            let iconEntry = iconFile.isEmpty
                ? ""
                : "    <key>CFBundleIconFile</key><string>\(iconFile)</string>"
            let plist = """
            <?xml version="1.0" encoding="UTF-8"?>
            <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
            <plist version="1.0">
            <dict>
                <key>CFBundleName</key><string>toxlib</string>
                <key>CFBundleDisplayName</key><string>toxlib</string>
                <key>CFBundleIdentifier</key><string>local.toxlib.app</string>
                <key>CFBundleExecutable</key><string>toxlib</string>
                <key>CFBundlePackageType</key><string>APPL</string>
                <key>CFBundleShortVersionString</key><string>\(appVersion)</string>
                <key>CFBundleVersion</key><string>1</string>
            \(iconEntry)
                <key>ToxlibLauncherProtocol</key><string>p6-execv</string>
                <key>LSMinimumSystemVersion</key><string>11.0</string>
                <key>NSHighResolutionCapable</key><true/>
            </dict>
            </plist>
            """
            try plist.write(toFile: appPath + "/Contents/Info.plist", atomically: true, encoding: .utf8)
            try (installDir + "\n").write(toFile: appPath + "/Contents/Resources/installdir", atomically: true, encoding: .utf8)
            // b-1700 F1（P6）：Contents/MacOS/toxlib-py → <installDir>/.venv/bin/python 软链；
            // 薄壳最终 execv 该软链，进程身份归 Toxlib.app（Dock 显示 toxlib）。缺失只 WARN，
            // 薄壳启动时会尝试自愈，再不行回退旧的 Process spawn。
            let pythonLinkTarget = installDir + "/.venv/bin/python"
            let pythonLink = appPath + "/Contents/MacOS/toxlib-py"
            if fileExists(pythonLinkTarget) {
                try? FileManager.default.removeItem(atPath: pythonLink)
                do {
                    try FileManager.default.createSymbolicLink(atPath: pythonLink, withDestinationPath: pythonLinkTarget)
                } catch {
                    print("[WARN] 创建 toxlib-py 软链失败（薄壳启动时会自愈）：\(error)")
                }
            } else {
                print("[WARN] \(pythonLinkTarget) 不存在，未创建 toxlib-py 软链（薄壳启动时会自愈）")
            }
            if let codesign = firstExecutable(["/usr/bin/codesign"]) {
                let sign = runCommand(codesign, ["--force", "--deep", "--sign", "-", appPath])
                if !sign.ok { print("[WARN] ad-hoc 签名失败（可忽略）：\(tailText(sign.output, lines: 5))") }
            }
            print("[ OK ] 已生成 \(appPath)")
        } catch {
            print("[WARN] 生成 .app 失败：\(error)")
        }
    }

    // MARK: CLI shim

    func stepCliShim() throws {
        section("5/6 CLI shim")
        let sourceShim = installDir + "/tools/mac/toxlib"
        let binDir = NSHomeDirectory() + "/.local/bin"
        let target = binDir + "/toxlib"
        if dryRun {
            plan("chmod +x \(sourceShim)")
            plan("ln -sfn \(sourceShim) \(target)")
            plan("若 ~/.local/bin 不在 PATH，打印提示（不修改 shell 配置）")
            return
        }
        guard fileExists(sourceShim) else {
            throw InstallerError(message: "找不到 CLI shim 源文件：\(sourceShim)")
        }
        try? FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: sourceShim)
        try FileManager.default.createDirectory(atPath: binDir, withIntermediateDirectories: true)

        if isSymlink(target) {
            let resolved = resolveSymlink(target)
            if resolved == canonicalPath(sourceShim) {
                print("[ OK ] CLI shim 已就绪：\(target) → \(sourceShim)")
            } else {
                throw InstallerError(message: "\(target) 已存在且指向 \(resolved ?? "未知")；不覆盖。请先删除或改名。")
            }
        } else if fileExists(target) {
            throw InstallerError(message: "\(target) 已存在且不是软链；不覆盖。请先删除或改名。")
        } else {
            try FileManager.default.createSymbolicLink(atPath: target, withDestinationPath: sourceShim)
            print("[ OK ] CLI shim：\(target) → \(sourceShim)")
        }

        let path = ProcessInfo.processInfo.environment["PATH"] ?? ""
        if !path.split(separator: ":").map(String.init).contains(binDir) {
            print("[WARN] \(binDir) 不在当前 PATH。把下面一行加进 ~/.zshrc（安装器不改 shell 配置）：")
            print("       export PATH=\"$HOME/.local/bin:$PATH\"")
        }
    }

    // MARK: skill 探测（项目级 .claude）

    /// 只读预检：目标冲突 / 共享源形状 / 家目录残留 / 项目根是否可建链。
    /// CLI 用 preflight 子命令打印，GUI 在「开始安装」前用它弹确认。
    func preflightFindings() -> [(level: String, message: String)] {
        var findings: [(level: String, message: String)] = []
        func add(_ level: String, _ message: String) { findings.append((level, message)) }

        if !options.skillOnly {
            let cliTarget = NSHomeDirectory() + "/.local/bin/toxlib"
            if isSymlink(cliTarget) {
                if resolveSymlink(cliTarget) != canonicalPath(installDir + "/tools/mac/toxlib") {
                    add("FAIL", "\(cliTarget) 已指向 \(resolveSymlink(cliTarget) ?? "未知")；安装会在 CLI shim 步骤中止，不覆盖")
                }
            } else if fileExists(cliTarget) {
                add("FAIL", "\(cliTarget) 已存在且不是软链；安装会在 CLI shim 步骤中止，不覆盖")
            }

            // b-1485 M3：只读占用预检（命中 → FAIL，GUI 可见并阻断；安装步骤也会再查一次）。
            if let notice = runningBusyNotice() {
                add("FAIL", notice)
            }

            // b-1485 M1 配套：启动位置 / 隔离属性 / installdir 指针只读提示（只 WARN，不改变 FAIL 语义）。
            if fileExists(appPath) || isSymlink(appPath) {
                let allowedRoots = installerLaunchAllowedRoots(home: NSHomeDirectory(), appDirSetting: appDir)
                let location = evaluateAppLaunchLocation(
                    appPath: appPath, home: NSHomeDirectory(), allowedRoots: allowedRoots
                )
                if location.status == "translocated" {
                    add("WARN", "Toxlib.app 正处于 AppTranslocation 临时目录：请把它移到 ~/Applications 后重新打开")
                } else if location.status != "allowed" {
                    add("WARN", "Toxlib.app 不在允许的启动位置（\(appPath)）；请放到 ~/Applications、/Applications 或配置的 app_dir")
                }
                if let quarantine = quarantineXattr(path: appPath) {
                    add("WARN", "Toxlib.app 带 com.apple.quarantine 隔离属性（\(quarantine)）：首次打开可能被 Gatekeeper 拦，可执行 xattr -dr com.apple.quarantine \"\(appPath)\"")
                }
                if let pointer = installdirPointer(at: appPath),
                   canonicalPath(pointer) != canonicalPath(installDir) {
                    add("WARN", "Toxlib.app 内 installdir 指针（\(pointer)）与当前安装根（\(installDir)）不一致；重装 / 重建应用会修正")
                }
            }
        }

        let shared = skillSourceDir
        if !options.noSkill {
            switch sharedSourceDecision(
                isSymlink: isSymlink(shared),
                exists: fileExists(shared),
                hasSkillMD: fileExists(shared + "/SKILL.md")
            ) {
            case .conflict:
                add("FAIL", "skill 共享源 \(shared) 已存在但不是可刷新的 toxlib skill；请先手动清理")
            case .refresh:
                add("WARN", "skill 共享源 \(shared) 会被刷新为仓库里这份")
            case .copy:
                break
            }

            let homeGlobal = NSHomeDirectory() + "/.claude/skills/toxlib"
            if fileExists(homeGlobal) || isSymlink(homeGlobal) {
                add("WARN", "家目录有 \(homeGlobal)：Personal 级会遮蔽项目级 toxlib（建议删掉）")
            }
        }

        if !fileExists(installDir + "/pyproject.toml") && isDirectory(installDir) && !isDirectoryEmpty(installDir)
            && !options.skillOnly {
            add("WARN", "\(installDir) 非空但没有 pyproject.toml；将继续解包（不删其它文件）")
        }

        if !options.noSkill {
            for root in options.projectRoots.map({ expandPath($0) }) {
                if !isDirectory(root) {
                    add("FAIL", "项目根不存在：\(root)")
                    continue
                }
                if !isDirectory(root + "/.claude") && !options.createClaude {
                    add("FAIL", "\(root) 没有 .claude；勾「新建」或加 --create-claude 才会建")
                    continue
                }
                let destination = root + "/.claude/skills/toxlib"
                if (fileExists(destination) || isSymlink(destination))
                    && skillLinkDecision(source: shared, destination: destination) == .conflict {
                    add("FAIL", "\(destination) 已存在且指向别处；会跳过不覆盖")
                }
            }
        }
        return findings
    }

    func runPreflightCommand() -> Int32 {
        section("preflight（只读预检）")
        let findings = preflightFindings()
        if findings.isEmpty { print("[ OK ] 没有发现冲突") }
        for finding in findings {
            print("[\(finding.level)] \(finding.message)")
        }
        let failures = findings.filter { $0.level == "FAIL" }.count
        return failures == 0 ? 0 : 1
    }

    func stepSkill() -> [String] {
        section("6/6 skill：共享源 + 项目级链接")
        let sourceSkill = installDir + "/tools/mac/skill/toxlib"
        let shared = skillSourceDir

        if options.noSkill {
            print("--no-skill：不复制共享源、不建任何链接")
            return []
        }

        // 家目录残留会按 Personal 级加载并遮蔽项目级（官方优先级 Personal > Project）。
        let homeGlobal = NSHomeDirectory() + "/.claude/skills/toxlib"
        if fileExists(homeGlobal) || isSymlink(homeGlobal) {
            print("[WARN] 家目录存在 \(homeGlobal)：Personal 级优先于 Project 级，会遮蔽项目级 toxlib（建议删掉）")
        }

        if dryRun {
            plan("复制 \(sourceSkill) → \(shared)（复制不是软链：仓库换版本后共享源是独立副本）")
        } else {
            do {
                try installSkillSource(from: sourceSkill, to: shared)
            } catch {
                print("[FAIL] skill 共享源：\(error)")
                return ["skill 共享源：\(error)"]
            }
        }
        config.skillSourceDir = shared
        if dryRun {
            plan("ensure \(installDir)/CLAUDE.md、\(installDir)/AGENTS.md、\(installDir)/.claude/settings.json 与 skill 挂载（用户手改不覆盖）")
        } else {
            ensureAgentHome(shared: shared)
        }

        var failures: [String] = []
        let projectRoots = options.projectRoots.map { expandPath($0) }
        if projectRoots.isEmpty {
            print("未指定 --project：skill 只装到共享源，没有建项目级链接")
            print("       要链接到项目：toxlib-installer install --project <项目根>（可重复）")
        }
        for root in projectRoots {
            if let failure = linkProjectSkill(root: root, shared: shared) {
                failures.append(failure)
            }
        }

        // 旧参数 --skill-target claude 保留为「显式要全局」；默认不建、不推荐。
        if options.skillTargets.contains("claude"), let failure = linkGlobalSkill(shared: shared) {
            failures.append(failure)
        }
        for requested in options.skillTargets where requested != "claude" {
            print("[FAIL] \(requested) 本轮只探测、不建链（各 agent 的 skill 目录约定不同）")
            failures.append("\(requested) 暂未实现")
        }
        return failures
    }

    /// 安装根 Agent 主目录 ensure（b-1310）：CLAUDE.md / AGENTS.md / .claude/settings.json
    /// 与四 provider skill 挂载（b-1390 起含 Hermes 用户级）；哈希清单保护用户手改（冲突只 WARN，不覆盖、不记失败）。
    func ensureAgentHome(shared: String) {
        let root = installDir
        guard isDirectory(root) else {
            print("[WARN] 安装根不存在，跳过 Agent 主目录 ensure：\(root)")
            return
        }
        let manifestPath = root + "/" + kAgentHomeManifestRel
        var manifest: [String: Any] = [
            "schema": kAgentHomeManifestSchema,
            "owner": kAgentHomeManifestOwner,
            "files": [String: Any](),
            "links": [String: Any](),
        ]
        if let data = try? Data(contentsOf: URL(fileURLWithPath: manifestPath)),
           let raw = try? JSONSerialization.jsonObject(with: data),
           let object = raw as? [String: Any],
           let schema = object["schema"] as? String, schema == kAgentHomeManifestSchema {
            manifest["files"] = object["files"] as? [String: Any] ?? [String: Any]()
            manifest["links"] = object["links"] as? [String: Any] ?? [String: Any]()
        }
        var filesRec = manifest["files"] as? [String: Any] ?? [String: Any]()
        var linksRec = manifest["links"] as? [String: Any] ?? [String: Any]()
        let beforeManifest = (try? Data(contentsOf: URL(fileURLWithPath: manifestPath))) ?? Data()

        func sha256Hex(_ data: Data) -> String {
            SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        }

        func writeAtomic(_ path: String, _ data: Data) -> Bool {
            do {
                let parent = (path as NSString).deletingLastPathComponent
                try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
                try data.write(to: URL(fileURLWithPath: path), options: .atomic)
                return true
            } catch {
                print("[WARN] Agent 主目录写入失败：\(path)（\(error)）")
                return false
            }
        }

        let templateData = kAgentHomeClaudeMdTemplate.data(using: .utf8) ?? Data()
        let settingsText = sharedSettingsJSON(root: root)
        let settingsData = settingsText.data(using: .utf8) ?? Data()
        let expected: [(String, Data)] = [
            (kAgentHomeClaudeMdName, templateData),
            (kAgentHomeAgentsMdName, templateData),
            (kAgentHomeSettingsRel, settingsData),
        ]

        for (rel, newData) in expected {
            let path = root + "/" + rel
            let newSha = sha256Hex(newData)
            let rec = filesRec[rel] as? [String: Any]
            let recSha = (rec?["sha256"] as? String) ?? ""
            var isDir: ObjCBool = false
            let exists = FileManager.default.fileExists(atPath: path, isDirectory: &isDir)
            if isSymlink(path) || (exists && isDir.boolValue) {
                print("[WARN] Agent 主目录冲突（保留用户内容，不覆盖）：\(rel)（not-regular-file）")
                continue
            }
            if !exists {
                if writeAtomic(path, newData) {
                    filesRec[rel] = ["sha256": newSha]
                    print("[ OK ] Agent 主目录创建：\(rel)")
                }
                continue
            }
            guard let cur = try? Data(contentsOf: URL(fileURLWithPath: path)) else {
                print("[WARN] Agent 主目录读取失败：\(rel)")
                continue
            }
            let curSha = sha256Hex(cur)
            if !recSha.isEmpty && curSha == recSha {
                if curSha == newSha {
                    print("[ OK ] Agent 主目录已就绪：\(rel)")
                } else if writeAtomic(path, newData) {
                    filesRec[rel] = ["sha256": newSha]
                    print("[ OK ] Agent 主目录更新：\(rel)")
                }
                continue
            }
            if recSha.isEmpty && curSha == newSha {
                print("[ OK ] Agent 主目录已就绪：\(rel)")
                continue
            }
            let reason = recSha.isEmpty ? "no-manifest-record" : "user-modified"
            print("[WARN] Agent 主目录冲突（保留用户内容，不覆盖）：\(rel)（\(reason)）")
        }

        if fileExists(shared + "/SKILL.md") {
            let sharedCanon = canonicalPath(shared)
            for rel in kAgentHomeSkillMountRels {
                let link = root + "/" + rel
                let rec = linksRec[rel] as? [String: Any]
                let recTarget = (rec?["target"] as? String) ?? ""
                let exists = fileExists(link) || isSymlink(link)
                if exists && canonicalPath(link) == sharedCanon {
                    linksRec[rel] = ["target": sharedCanon]
                    print("[ OK ] Agent 主目录已就绪：\(rel)")
                    continue
                }
                if !exists {
                    let parent = (link as NSString).deletingLastPathComponent
                    do {
                        try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
                        try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: shared)
                        linksRec[rel] = ["target": sharedCanon]
                        print("[ OK ] Agent 主目录创建：\(rel) → \(shared)")
                    } catch {
                        print("[WARN] Agent 主目录 link 失败：\(rel)（\(error)）")
                    }
                    continue
                }
                if !recTarget.isEmpty && canonicalPath(link) == canonicalPath(recTarget) {
                    do {
                        try FileManager.default.removeItem(atPath: link)
                        try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: shared)
                        linksRec[rel] = ["target": sharedCanon]
                        print("[ OK ] Agent 主目录更新：\(rel) → \(shared)")
                    } catch {
                        print("[WARN] Agent 主目录 link 更新失败：\(rel)（\(error)）")
                    }
                    continue
                }
                print("[WARN] Agent 主目录冲突（保留用户内容，不覆盖）：\(rel)（link-points-elsewhere）")
            }
            // b-1390：Hermes 用户级 skills（HERMES_HOME 或 ~/.hermes）始终加载；仅在
            // Hermes home 已存在时幂等挂一份，不新建 Hermes home。
            let hermesEnv = (ProcessInfo.processInfo.environment["HERMES_HOME"] ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            let hermesHome = canonicalPath(hermesEnv.isEmpty ? "~/.hermes" : hermesEnv)
            if isDirectory(hermesHome) {
                let skillsDir = hermesHome + "/skills"
                let link = skillsDir + "/toxlib"
                let key = kAgentHomeHermesUserLinkKey
                let rec = linksRec[key] as? [String: Any]
                let recTarget = (rec?["target"] as? String) ?? ""
                let exists = fileExists(link) || isSymlink(link)
                if exists && canonicalPath(link) == sharedCanon {
                    linksRec[key] = ["target": sharedCanon]
                    print("[ OK ] Agent 主目录已就绪：\(link)")
                } else if !exists {
                    do {
                        try FileManager.default.createDirectory(atPath: skillsDir, withIntermediateDirectories: true)
                        try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: shared)
                        linksRec[key] = ["target": sharedCanon]
                        print("[ OK ] Agent 主目录创建：\(link) → \(shared)")
                    } catch {
                        print("[WARN] Agent 主目录 link 失败：\(link)（\(error)）")
                    }
                } else if !recTarget.isEmpty && canonicalPath(link) == canonicalPath(recTarget) {
                    do {
                        try FileManager.default.removeItem(atPath: link)
                        try FileManager.default.createSymbolicLink(atPath: link, withDestinationPath: shared)
                        linksRec[key] = ["target": sharedCanon]
                        print("[ OK ] Agent 主目录更新：\(link) → \(shared)")
                    } catch {
                        print("[WARN] Agent 主目录 link 更新失败：\(link)（\(error)）")
                    }
                } else {
                    print("[WARN] Agent 主目录冲突（保留用户内容，不覆盖）：\(link)（link-points-elsewhere）")
                }
            } else {
                print("[WARN] Hermes home 不存在，跳过 Hermes 用户级 skill 挂载：\(hermesHome)")
            }
        } else {
            print("[WARN] skill 共享源缺 SKILL.md，跳过 Agent 主目录 skill 挂载：\(shared)")
        }

        manifest["files"] = filesRec
        manifest["links"] = linksRec
        // b-1322：manifest 与 Python _dump_manifest 同 canonical 字节（sorted keys + 2 空格 + LF）。
        let manifestText = agentHomeCanonicalJSON(manifest) + "\n"
        if let data = manifestText.data(using: .utf8), data != beforeManifest {
            _ = writeAtomic(manifestPath, data)
        }
    }

    /// .claude/settings.json：最小结构（permissions + env），与 Python 模板同键同值同字节（b-1322）。
    func sharedSettingsJSON(root: String) -> String {
        var env: [String: Any] = [:]
        for key in kAgentHomeEnvKeys {
            env[key] = root
        }
        let permissions: [String: Any] = [
            "defaultMode": kAgentHomePermissionMode,
            "allow": kAgentHomeAllowedTools,
        ]
        let payload: [String: Any] = ["permissions": permissions, "env": env]
        return agentHomeCanonicalJSON(payload) + "\n"
    }

    /// 把 skill 本体复制到共享源。共享源必须是实体副本：项目级软链都指向它，
    /// 仓库换版本时只刷新这一份，链接不需要动。
    func installSkillSource(from source: String, to destination: String) throws {
        guard fileExists(source + "/SKILL.md") else {
            throw InstallerError(message: "找不到 skill 源：\(source)")
        }
        switch sharedSourceDecision(
            isSymlink: isSymlink(destination),
            exists: fileExists(destination),
            hasSkillMD: fileExists(destination + "/SKILL.md")
        ) {
        case .conflict:
            throw InstallerError(message: "\(destination) 已存在但不是可刷新的 toxlib skill（软链或缺 SKILL.md），不覆盖；请先手动清理")
        case .refresh:
            try FileManager.default.removeItem(atPath: destination)
            print("刷新共享源副本：\(destination)")
        case .copy:
            break
        }
        let parent = (destination as NSString).deletingLastPathComponent
        try FileManager.default.createDirectory(atPath: parent, withIntermediateDirectories: true)
        try FileManager.default.copyItem(atPath: source, toPath: destination)
        print("[ OK ] skill 共享源：\(destination)（从 \(source) 复制）")
    }

    /// 在一个项目根下建 `<root>/.claude/skills/toxlib` → 共享源。返回 nil 表示成功。
    func linkProjectSkill(root: String, shared: String) -> String? {
        guard isDirectory(root) else {
            print("[FAIL] 项目根不存在：\(root)")
            return "项目根不存在：\(root)"
        }
        let claudeDir = root + "/.claude"
        let skillsDir = claudeDir + "/skills"
        if !isDirectory(claudeDir) || !isDirectory(skillsDir) {
            if !isDirectory(claudeDir) && !options.createClaude {
                print("[FAIL] \(root) 没有 .claude；勾「新建」或加 --create-claude 才会建")
                return "\(root) 没有 .claude"
            }
            if dryRun {
                plan("新建 \(skillsDir)")
            } else {
                do {
                    try FileManager.default.createDirectory(atPath: skillsDir, withIntermediateDirectories: true)
                } catch {
                    print("[FAIL] 新建 \(skillsDir) 失败：\(error)")
                    return "\(skillsDir)：\(error)"
                }
            }
        }
        let destination = skillsDir + "/toxlib"
        if dryRun {
            plan("ln -sfn \(shared) \(destination)")
            return nil
        }
        switch skillLinkDecision(source: shared, destination: destination) {
        case .create:
            do {
                try FileManager.default.createSymbolicLink(atPath: destination, withDestinationPath: shared)
                print("[ OK ] \(destination) → \(shared)")
            } catch {
                print("[FAIL] 建链失败 \(destination)：\(error)")
                return "\(destination)：\(error)"
            }
        case .alreadyLinked:
            print("[ OK ] 已就绪：\(destination) → \(shared)")
        case .conflict:
            print("[FAIL] \(destination) 已存在且指向别处；不覆盖（请先删除或改名）")
            return "\(destination) 冲突"
        }
        if !config.skillLinks.contains(destination) { config.skillLinks.append(destination) }
        if !config.projectRoots.contains(root) { config.projectRoots.append(root) }
        return nil
    }

    /// 显式要求的全局链接（~/.claude/skills，所有项目都会加载）。默认不做。
    func linkGlobalSkill(shared: String) -> String? {
        let skillsDir = NSHomeDirectory() + "/.claude/skills"
        let destination = skillsDir + "/toxlib"
        if dryRun {
            plan("ln -sfn \(shared) \(destination)（全局：所有项目都会加载）")
            return nil
        }
        do {
            try FileManager.default.createDirectory(atPath: skillsDir, withIntermediateDirectories: true)
        } catch {
            print("[FAIL] 新建 \(skillsDir) 失败：\(error)")
            return "\(skillsDir)：\(error)"
        }
        switch skillLinkDecision(source: shared, destination: destination) {
        case .create:
            do {
                try FileManager.default.createSymbolicLink(atPath: destination, withDestinationPath: shared)
                print("[ OK ] 全局 skill：\(destination) → \(shared)")
            } catch {
                print("[FAIL] 建链失败 \(destination)：\(error)")
                return "\(destination)：\(error)"
            }
        case .alreadyLinked:
            print("[ OK ] 全局 skill 已就绪：\(destination) → \(shared)")
        case .conflict:
            print("[FAIL] \(destination) 已存在且指向别处；不覆盖")
            return "\(destination) 冲突"
        }
        if !config.skillLinks.contains(destination) { config.skillLinks.append(destination) }
        return nil
    }

    func isSymlink(_ path: String) -> Bool {
        if let attributes = try? FileManager.default.attributesOfItem(atPath: path),
           let type = attributes[.type] as? FileAttributeType {
            return type == .typeSymbolicLink
        }
        return (try? FileManager.default.destinationOfSymbolicLink(atPath: path)) != nil
    }

    func resolveSymlink(_ path: String) -> String? {
        guard let destination = try? FileManager.default.destinationOfSymbolicLink(atPath: path) else {
            return nil
        }
        let absolute: String
        if destination.hasPrefix("/") {
            absolute = destination
        } else {
            absolute = (path as NSString).deletingLastPathComponent + "/" + destination
        }
        return canonicalPath(absolute)
    }

    func canonicalPath(_ path: String) -> String {
        URL(fileURLWithPath: expandPath(path)).standardizedFileURL.resolvingSymlinksInPath().path
    }

    // MARK: doctor

    func runDoctor() -> Int32 {
        section("toxlib-installer doctor")
        print("安装器：\(kInstallerVersion)")
        print("发布源：\(source)")
        print("源码目录：\(installDir)")
        print("app 目录：\(appDir)")
        print("数据目录：\(dataDir)")
        print("配置文件：\(configPath())")
        if dryRun { print("--dry-run：doctor 本来就是只读，无额外行为") }

        var failures = 0
        func check(_ name: String, _ ok: Bool, _ detail: String, warnOnly: Bool = false) {
            if ok {
                print("[ OK ] \(name)：\(detail)")
            } else if warnOnly {
                print("[WARN] \(name)：\(detail)")
            } else {
                print("[FAIL] \(name)：\(detail)")
                failures += 1
            }
        }

        check("机型", macArchitecture() == "arm64", "uname -m = \(macArchitecture())")

        let manifestURL = joinURL(base: source, name: kManifestName)
        switch httpGet(manifestURL, timeout: 10, retries: 0) {
        case .failure(let error):
            check("发布源", false, "\(manifestURL)：\(error)")
        case .success(let data):
            switch parseManifest(data) {
            case .failure(let error):
                check("发布源", false, "\(manifestURL)：\(error)")
            case .success(let manifest):
                let names = manifest.assets.map { $0.name }.joined(separator: ", ")
                check("发布源", true, "最新 \(manifest.version)；资产：\(names)")
            }
        }

        check("源码", fileExists(installDir + "/pyproject.toml") && fileExists(installDir + "/adapters/cli/app.py"),
              installDir)
        let venvVersion = pythonVersion(venvPython)
        check("venv", isPython312(venvVersion), venvVersion ?? "\(venvPython) 不存在或不可执行")
        if isPython312(venvVersion) {
            let imports = runCommand(venvPython, ["-c", "import webview, objc, numpy, matplotlib"])
            check("Python 依赖", imports.ok, imports.ok ? "webview / objc / numpy / matplotlib" : tailText(imports.output, lines: 8))
        } else {
            check("Python 依赖", false, "venv 不可用，跳过 import 检查")
        }

        let realR = findRscript(explicit: config.rscriptPath)
        check("R", realR != nil, realR ?? "未找到 Rscript（brew / 框架 / PATH 都没有）")
        if let realR = realR {
            let version = trim(runCommand(realR, ["--vanilla", "-e", "cat(R.version.string)"]).output)
            check("R 版本", !version.isEmpty, version.isEmpty ? "Rscript 无法执行" : version)
        }
        if isExecutable(rShimPath) {
            let verification = verifyPackagesDetailed(rShimPath)
            if let verification = verification, verification.ok {
                let summary = kRTargetPackages.map { "\($0) \(verification.versions[$0] ?? "")" }.joined(separator: ", ")
                check("R 包", true, "\(summary)（\(rShimPath)）")
            } else {
                let diag = verification?.diagnosticsText ?? ""
                let extra = diag.isEmpty ? "" : "；加载错误：\(diag)"
                check("R 包", false, "目标 R 包不全（需 \(kRTargetPackages.joined(separator: ", "))）：\(rShimPath) 加载失败\(extra)")
            }
        } else {
            check("R 包", false, "\(rShimPath) 不存在/不可执行")
        }

        let appExecutable = appPath + "/Contents/MacOS/toxlib"
        check("Toxlib.app", isExecutable(appExecutable), appPath)

        // b-1485 M1 配套 / M3：启动位置、隔离属性、installdir 指针与运行中占用（全只读，仅 WARN）。
        if fileExists(appPath) || isSymlink(appPath) {
            let allowedRoots = installerLaunchAllowedRoots(home: NSHomeDirectory(), appDirSetting: appDir)
            let location = evaluateAppLaunchLocation(
                appPath: appPath, home: NSHomeDirectory(), allowedRoots: allowedRoots
            )
            check(
                "Toxlib.app 启动位置",
                location.status == "allowed",
                "\(appPath)（\(location.status)；允许根：\(allowedRoots.joined(separator: ", "))）",
                warnOnly: true
            )
            if let quarantine = quarantineXattr(path: appPath) {
                check(
                    "Toxlib.app 隔离属性",
                    false,
                    "com.apple.quarantine=\(quarantine)（首次打开可能被 Gatekeeper 拦；xattr -dr com.apple.quarantine \"\(appPath)\"）",
                    warnOnly: true
                )
            } else {
                check("Toxlib.app 隔离属性", true, "无 com.apple.quarantine", warnOnly: true)
            }
            if let pointer = installdirPointer(at: appPath) {
                check(
                    "installdir 指针",
                    canonicalPath(pointer) == canonicalPath(installDir),
                    "\(pointer)（安装根 \(installDir)）",
                    warnOnly: true
                )
            } else {
                check("installdir 指针", false, "\(appPath)/Contents/Resources/installdir 缺失", warnOnly: true)
            }
        }
        let busy = preflightRunningProcesses(installDir: installDir, appPath: appPath)
        check("运行中占用", busy.isEmpty, busy.isEmpty ? "未检测到 toxlib 运行中" : runningToxlibNotice(busy), warnOnly: true)

        let cliTarget = NSHomeDirectory() + "/.local/bin/toxlib"
        let cliOK: Bool
        if isSymlink(cliTarget) {
            cliOK = resolveSymlink(cliTarget) == canonicalPath(installDir + "/tools/mac/toxlib")
        } else {
            cliOK = false
        }
        check("CLI shim", cliOK, cliTarget)

        let sharedSkill = skillSourceDir
        let sharedOK = fileExists(sharedSkill + "/SKILL.md") && !isSymlink(sharedSkill)
        check("skill 共享源", sharedOK, sharedSkill + (isSymlink(sharedSkill) ? "（是软链；共享源应为实体副本）" : ""), warnOnly: true)
        for link in config.skillLinks {
            let ok = isSymlink(link) && resolveSymlink(link) == canonicalPath(sharedSkill)
            check("skill 链接", ok, link, warnOnly: true)
        }
        let homeGlobal = NSHomeDirectory() + "/.claude/skills/toxlib"
        check("skill 家目录残留", !(fileExists(homeGlobal) || isSymlink(homeGlobal)),
              homeGlobal + "（有则 Personal 会遮蔽 Project）", warnOnly: true)

        check("swiftc", swiftCompiler() != nil, swiftCompiler() ?? "没有 Xcode Command Line Tools（xcode-select --install）", warnOnly: true)
        check("brew", findBrew() != nil, findBrew() ?? "没有 Homebrew（装 R 会需要管理员密码）", warnOnly: true)

        print("")
        if failures == 0 {
            print("doctor：没有 FAIL（WARN 不致命）")
            return 0
        }
        print("doctor：\(failures) 项 FAIL")
        return 1
    }

    // MARK: uninstall / list / selftest

    func runUninstall() -> Int32 {
        // b-1487 F1/F2：先校验卸载计划；校验通过前不写日志（非法 installDir 可能指向受保护目录）。
        logSuppressed = true
        section("uninstall（清理 toxlib 安装与数据）")
        let home = NSHomeDirectory()
        let sharedOwned = config.skillSourceExplicit
            || isDefaultSkillSourcePath(skillSourceDir, dataDir: config.dataDir)
            || isDefaultSkillSourcePath(skillSourceDir)
        let planConfigPath = configPath()
        let plan = buildUninstallPlan(
            home: home,
            installDir: installDir,
            appDir: appDir,
            dataDir: dataDir,
            skillSourceDir: skillSourceDir,
            skillSourceOwned: sharedOwned,
            skillLinks: config.skillLinks,
            configPath: planConfigPath,
            settingsPath: defaultSettingsPath(),
            recordedInstallDir: recordedConfigInstallDir(at: planConfigPath)
        )
        if !plan.errors.isEmpty {
            for error in plan.errors {
                print("[FAIL] \(error)")
                logInstaller("[FAIL] \(error)")
            }
            print("卸载中止：存在受保护 / 非法目标，未删除任何文件。")
            return 1
        }
        logSuppressed = false
        logInstaller("== uninstall（清理 toxlib 安装与数据） ==")
        logInstaller("uninstall 开始（installDir=\(installDir)，dataDir=\(dataDir)，dryRun=\(dryRun)，yes=\(options.assumeYes)）")
        if !plan.skipped.isEmpty {
            print("以下路径保留（不删）：")
            for item in plan.skipped {
                print("  [跳过] \(item.path)：\(item.reason)")
                logInstaller("跳过（保留）：\(item.path)（\(item.reason)）")
            }
        }
        if plan.targets.isEmpty {
            print("没有需要清理的 toxlib 安装文件（已干净）。")
            return 0
        }
        print("卸载计划（默认同时删除数据根；不删除用户项目目录或其它非自带文件）：")
        for target in plan.targets {
            let verb = target.kind == "symlink" ? "移除软链" : "删除"
            print("  [\(verb)] \(target.path)  — \(target.label)")
        }
        if dryRun {
            print("\n[dry-run] 只打印卸载计划，未删除任何东西。")
            return 0
        }
        // 保留确认步骤：--yes 免确认；默认要求输入 y，否则取消且不删任何文件。
        if !options.assumeYes {
            print("\n确认执行以上卸载？输入 y 继续，其它任意输入取消：", terminator: "")
            let answer = readLine()?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? ""
            guard answer == "y" || answer == "yes" else {
                print("已取消：未删除任何文件。")
                logInstaller("uninstall 已取消（未确认）")
                return 0
            }
        }
        // b-1485 M3：执行删除前只读占用预检；命中则提示并退出，不删除任何文件、不 kill 进程。
        let busyProcesses = preflightRunningProcesses(installDir: installDir, appPath: appPath)
        if !busyProcesses.isEmpty {
            let notice = runningToxlibNotice(busyProcesses)
            print("[FAIL] \(notice)")
            logInstaller("[FAIL] \(notice)")
            return 1
        }
        var failures = 0
        for target in plan.targets {
            do {
                try FileManager.default.removeItem(atPath: target.path)
                let line = "已删除（\(target.label)）：\(target.path)"
                print("[ OK ] \(line)")
                logInstaller(line)
            } catch {
                failures += 1
                let line = "删除失败：\(target.path)（\(error.localizedDescription)）"
                print("[FAIL] \(line)")
                logInstaller("[FAIL] \(line)")
            }
        }
        if failures == 0 {
            print("\n卸载完成。")
            return 0
        }
        print("\n卸载完成，但有 \(failures) 项删除失败。")
        return 1
    }

    func runListSkillTargets() -> Int32 {
        section("skill 目标（扫描根 \(scanRoot)）")
        let projects = discoverProjectClaudes(scanRoot: scanRoot)
        print("项目级 .claude（判据：目录含 .git / study.toxproj / .claude）：")
        if projects.isEmpty {
            print("  （没有探测到）")
        }
        for info in projects {
            let state = info.hasClaude ? "已有 .claude" : "无 .claude（需 --create-claude）"
            print("  \(info.root)  [\(state)；标记 \(info.markers.isEmpty ? "无" : info.markers.joined(separator: ","))] → \(info.skillsDir)/toxlib")
            for other in info.otherAgentDirs {
                print("      仅探测（不建链）：\(other)")
            }
        }
        let global = NSHomeDirectory() + "/.claude/skills"
        let residue = global + "/toxlib"
        let residueState = (fileExists(residue) || isSymlink(residue)) ? "有 toxlib 残留：会遮蔽项目级" : "无 toxlib"
        print("全局 \(global)：\(residueState)（默认不勾选）")
        print("共享源默认：\(expandPath(defaultSkillSourceDir(for: config.dataDir)))（--skill-source-dir 可改）")
        return 0
    }

    /// 机器可读的项目探测结果；CLI 的 scan-projects 与 GUI 共用这一份。
    func scanProjectsPayload() -> [String: Any] {
        let projects = discoverProjectClaudes(scanRoot: scanRoot)
        let global = NSHomeDirectory() + "/.claude/skills/toxlib"
        return [
            "scan_root": scanRoot,
            "shared_source_default": expandPath(defaultSkillSourceDir(for: config.dataDir)),
            "shared_source_current": skillSourceDir,
            "home_global_path": global,
            "home_global_present": fileExists(global) || isSymlink(global),
            "projects": projects.map { info in
                [
                    "root": info.root,
                    "claude_dir": info.claudeDir,
                    "skills_dir": info.skillsDir,
                    "has_claude": info.hasClaude,
                    "has_skills": info.hasSkills,
                    "markers": info.markers,
                    "other_agent_dirs": info.otherAgentDirs,
                ] as [String: Any]
            },
            "other_agent_project_dirs": kOtherAgentProjectDirs,
        ]
    }

    func runScanProjects() -> Int32 {
        let payload = scanProjectsPayload()
        if options.json {
            if let data = try? JSONSerialization.data(withJSONObject: payload, options: [.prettyPrinted, .sortedKeys]),
               let text = String(data: data, encoding: .utf8) {
                print(text)
                return 0
            }
            FileHandle.standardError.write("scan-projects: JSON 序列化失败\n".data(using: .utf8)!)
            return 1
        }
        section("项目级 .claude 探测（扫描根 \(scanRoot)）")
        let projects = payload["projects"] as? [[String: Any]] ?? []
        if projects.isEmpty { print("  （没有探测到）") }
        for project in projects {
            let root = project["root"] as? String ?? "?"
            let hasClaude = (project["has_claude"] as? Bool) ?? false
            print("  \(root)  [\(hasClaude ? "已有 .claude" : "无 .claude（需 --create-claude）")]")
        }
        print("全局：\(payload["home_global_path"] as? String ?? "?")（默认不勾选）")
        return 0
    }

    func runSelftest() -> Int32 {
        section("selftest（纯函数）")
        var failures = 0
        func expect(_ condition: Bool, _ label: String) {
            print((condition ? "[ OK ] " : "[FAIL] ") + label)
            if !condition { failures += 1 }
        }

        expect(joinURL(base: "http://h:8788/toxlib-dist", name: "a.tgz") == "http://h:8788/toxlib-dist/a.tgz", "joinURL 基本")
        expect(joinURL(base: "http://h:8788/toxlib-dist/", name: "/a.tgz") == "http://h:8788/toxlib-dist/a.tgz", "joinURL 去双斜杠")

        let assets = [
            Asset(name: "x-windows-x64.zip", sha256: "", size: 0, platform: "windows", arch: "x64", browserURL: ""),
            Asset(name: "toxlib-0.1.0-mac-arm64.tar.gz", sha256: "abc", size: 1, platform: "mac", arch: "arm64", browserURL: ""),
        ]
        expect(selectAsset(assets)?.name == "toxlib-0.1.0-mac-arm64.tar.gz", "selectAsset 精确匹配")
        let legacy = [Asset(name: "toxlib-0.1.0-mac-arm64.tar.gz", sha256: "", size: 0, platform: "", arch: "", browserURL: "")]
        expect(selectAsset(legacy)?.name == "toxlib-0.1.0-mac-arm64.tar.gz", "selectAsset 文件名兜底")

        let backup = tryMirrors([
            Mirror(label: "主源", url: "http://bad/a"),
            Mirror(label: "备源", url: "http://good/a"),
        ]) { url in
            url.contains("bad") ? .failure(InstallerError(message: "HTTP 500")) : .success("ok")
        }
        switch backup {
        case .success(let success):
            expect(success.label == "备源" && success.value == "ok", "备源切换")
        case .failure:
            expect(false, "备源切换")
        }
        let allFailed: Result<(label: String, url: String, value: String), AllMirrorsFailed> = tryMirrors([
            Mirror(label: "主源", url: "http://bad/a"),
            Mirror(label: "备源", url: "http://worse/a"),
        ], { _ in .failure(InstallerError(message: "HTTP 503")) })
        if case .failure(let failed) = allFailed {
            expect(failed.failures.count == 2, "全失败时两个源的错误都保留")
        } else {
            expect(false, "全失败时两个源的错误都保留")
        }

        // 软链判定：同源 / 异源 / 不存在各一次（临时目录）。
        let temp = NSTemporaryDirectory() + "toxlib-selftest-\(UUID().uuidString)"
        let source = temp + "/source"
        do {
            try FileManager.default.createDirectory(atPath: source, withIntermediateDirectories: true)
            expect(skillLinkDecision(source: source, destination: temp + "/link") == .create, "软链：不存在 → 建")
            try FileManager.default.createSymbolicLink(atPath: temp + "/link", withDestinationPath: source)
            expect(skillLinkDecision(source: source, destination: temp + "/link") == .alreadyLinked, "软链：同源 → 已就绪")
            try FileManager.default.createDirectory(atPath: temp + "/other", withIntermediateDirectories: true)
            try FileManager.default.createSymbolicLink(atPath: temp + "/link2", withDestinationPath: temp + "/other")
            expect(skillLinkDecision(source: source, destination: temp + "/link2") == .conflict, "软链：异源 → 冲突")
            try? FileManager.default.removeItem(atPath: temp)
        } catch {
            expect(false, "软链自检：\(error)")
        }

        // 共享源三态：不存在 → 复制；已有 skill → 刷新；是软链 → 冲突。
        expect(sharedSourceDecision(isSymlink: false, exists: false, hasSkillMD: false) == .copy, "共享源：不存在 → 复制")
        expect(sharedSourceDecision(isSymlink: false, exists: true, hasSkillMD: true) == .refresh, "共享源：已有 skill → 刷新")
        expect(sharedSourceDecision(isSymlink: true, exists: true, hasSkillMD: true) == .conflict, "共享源：软链 → 冲突")
        expect(sharedSourceDecision(isSymlink: false, exists: true, hasSkillMD: false) == .conflict, "共享源：同名非 skill 目录 → 冲突")

        // b-1084 attempt-3：共享源显式标记与二次改数据根（A→B）跟随。
        expect(
            resolveSkillSourcePath(
                savedPath: "/tmp/dataA/skill-source/toxlib", explicit: false, dataDir: "/tmp/dataB"
            ).path == "/tmp/dataB/skill-source/toxlib",
            "共享源：未显式自定义时二次改数据根跟随"
        )
        expect(
            resolveSkillSourcePath(
                savedPath: "/tmp/custom/skill", explicit: true, dataDir: "/tmp/dataB"
            ).path == "/tmp/custom/skill",
            "共享源：显式自定义不被数据根变更覆盖"
        )
        expect(
            !inferSkillSourceExplicit("/tmp/dataA/skill-source/toxlib", savedDataDir: "/tmp/dataA"),
            "共享源：旧配置默认路径推断为未自定义"
        )

        // 项目级 .claude 探测：.git / study.toxproj / .claude 任一命中即项目根。
        let scan = NSTemporaryDirectory() + "toxlib-scan-\(UUID().uuidString)"
        do {
            let projA = scan + "/projA"
            let projB = scan + "/projB"
            let projC = scan + "/projC"
            try FileManager.default.createDirectory(atPath: projA + "/.git", withIntermediateDirectories: true)
            try FileManager.default.createDirectory(atPath: projA + "/.claude/skills", withIntermediateDirectories: true)
            try FileManager.default.createDirectory(atPath: projB, withIntermediateDirectories: true)
            FileManager.default.createFile(atPath: projB + "/study.toxproj", contents: Data())
            try FileManager.default.createDirectory(atPath: projC, withIntermediateDirectories: true)
            let found = discoverProjectClaudes(scanRoot: scan, maxDepth: 1).map { $0.root }
            expect(found.contains(URL(fileURLWithPath: projA).standardizedFileURL.path), "项目探测：.git + .claude 命中")
            expect(found.contains(URL(fileURLWithPath: projB).standardizedFileURL.path), "项目探测：study.toxproj 命中")
            expect(!found.contains(URL(fileURLWithPath: projC).standardizedFileURL.path), "项目探测：无标记不命中")
            let a = discoverProjectClaudes(scanRoot: scan, maxDepth: 1).first { $0.root.hasSuffix("projA") }
            expect(a?.hasClaude == true && a?.hasSkills == true, "项目探测：已有 .claude/skills")
            try? FileManager.default.removeItem(atPath: scan)
        } catch {
            expect(false, "项目探测自检：\(error)")
        }

        // b-1485 M1/M2/M3 纯函数自检（不依赖真实安装）。
        let trExec = "/private/var/folders/x/AppTranslocation/ABC/d/Toxlib.app/Contents/MacOS/toxlib"
        expect(
            evaluateAppLaunchLocation(appPath: trExec, home: "/Users/u", allowedRoots: ["/Applications"]).status == "translocated",
            "启动位置：AppTranslocation → translocated"
        )
        let tmpHome = NSTemporaryDirectory() + "toxlib-guard-\(UUID().uuidString)"
        let userApps = tmpHome + "/Applications"
        do {
            try FileManager.default.createDirectory(atPath: userApps + "/Toxlib.app", withIntermediateDirectories: true)
            let allowed = evaluateAppLaunchLocation(
                appPath: userApps + "/Toxlib.app", home: tmpHome,
                allowedRoots: installerLaunchAllowedRoots(home: tmpHome, appDirSetting: "~/Applications")
            )
            expect(allowed.status == "allowed", "启动位置：~/Applications 下 → allowed")
            try FileManager.default.createDirectory(atPath: tmpHome + "/Downloads/Toxlib.app", withIntermediateDirectories: true)
            let movable = evaluateAppLaunchLocation(
                appPath: tmpHome + "/Downloads/Toxlib.app", home: tmpHome,
                allowedRoots: [userApps]
            )
            expect(movable.status == "movable", "启动位置：允许根之外 → movable")
            let missingBundle = evaluateAppLaunchLocation(
                appPath: "/Users/u/Toxlib.app/Contents/MacOS/toxlib", home: "/Users/u",
                allowedRoots: ["/Users/u/Applications"]
            )
            expect(missingBundle.status == "rejected", "启动位置：bundle 不存在 / 无法规范化 → rejected")
            let notBundle = evaluateAppLaunchLocation(
                appPath: tmpHome + "/bin/toxlib", home: tmpHome,
                allowedRoots: [userApps]
            )
            expect(notBundle.status == "rejected", "启动位置：无 .app 祖先路径 → rejected")
        } catch {
            expect(false, "启动位置自检：\(error)")
        }
        expect(isProtectedUninstallPath("/", home: "/Users/u"), "卸载保护：/")
        expect(isProtectedUninstallPath("/Users/u", home: "/Users/u"), "卸载保护：$HOME")
        expect(isProtectedUninstallPath("relative/path", home: "/Users/u"), "卸载保护：相对路径")
        expect(isProtectedUninstallPath("/Users/u/../u", home: "/Users/u"), "卸载保护：含 ..")
        expect(isProtectedUninstallPath("/applications", home: "/Users/u"), "卸载保护：大小写变体 /applications")
        expect(isProtectedUninstallPath("/users/u", home: "/Users/u"), "卸载保护：大小写变体 $HOME")
        expect(isProtectedUninstallPath("/Users/u/.toxlib/../.ssh", home: "/Users/u"), "卸载保护：~/.toxlib/../.ssh 含 ..")
        expect(isProtectedUninstallPath("~/toxlib/../victim", home: "/Users/u"), "卸载保护：~ 路径含 ..")
        expect(!isProtectedUninstallPath("/Users/u/toxlib", home: "/Users/u"), "卸载保护：正常安装根放行")
        // b-1489 F1：受保护根子树 / 其它用户家目录 / ~user / 合法目标不误拒。
        for protected in [
            "/Library/Preferences", "/System/Library", "/usr/local",
            "/Applications/Affinity for China.app", "/var/root", "/etc/hosts",
            "/private/etc", "/opt/homebrew", "/Users/other/toxlib", "/home/other/x",
            "/library/preferences", "/SYSTEM/LIBRARY",
        ] {
            expect(isProtectedUninstallPath(protected, home: "/Users/u"), "卸载保护：子树受保护 \(protected)")
        }
        for allowed in ["/Users/u/Applications/Toxlib.app", "/Applications/Toxlib.app"] {
            expect(!isProtectedUninstallPath(allowed, home: "/Users/u"), "卸载保护：合法目标放行 \(allowed)")
        }
        let selftestRealHome = NSHomeDirectory()
        expect(!isProtectedUninstallPath("~/toxlib", home: selftestRealHome), "卸载保护：合法目标放行 ~/toxlib")
        expect(uninstallRawPathIsUnsafe("~root"), "卸载保护：~user 原始检查拒绝 ~root")
        expect(uninstallRawPathIsUnsafe("~lijiarui"), "卸载保护：~user 原始检查拒绝 ~lijiarui")
        expect(isProtectedUninstallPath("~root", home: "/Users/u"), "卸载保护：~root 整体拒绝")
        expect(uninstallOwnsUserConfig(dataDir: "/Users/u/.toxlib", home: "/Users/u", installDir: "/tmp/i", recordedInstallDir: nil),
               "配置归属：默认数据根归本次卸载")
        expect(!uninstallOwnsUserConfig(dataDir: "/tmp/data", home: "/Users/u", installDir: "/tmp/inst", recordedInstallDir: "/Users/u/toxlib"),
               "配置归属：临时目录且记录不匹配 → 不删真实 home 配置")
        expect(uninstallOwnsUserConfig(dataDir: "/tmp/data", home: "/Users/u", installDir: "/tmp/inst", recordedInstallDir: "~/../tmp/inst") == false,
               "配置归属：记录含 .. → 不信任")
        expect(uninstallOwnsUserConfig(dataDir: "/tmp/data", home: "/Users/u", installDir: "/Users/u/toxlib", recordedInstallDir: "/Users/u/toxlib/"),
               "配置归属：记录 install_dir 与本次一致 → 归本次卸载")
        let procLines = [
            "123 \(tmpHome)/toxlib/.venv/bin/python -m adapters.ui",
            "456 /usr/bin/other --flag",
        ]
        expect(parseRunningToxlibPids(procLines.joined(separator: "\n"), installDir: tmpHome + "/toxlib", appPath: "").count == 1,
               "占用预检：只匹配本安装根进程")
        expect(
            installerLogPath(installDir: tmpHome + "/missing", dataDir: tmpHome + "/data") == tmpHome + "/data/cache/" + kFallbackInstallerLogName,
            "日志：安装根不可用回落数据根 cache"
        )
        expect(installerLogEnabled("install", dryRun: false), "日志门控：实际 install 启用")
        expect(installerLogEnabled("uninstall", dryRun: false), "日志门控：实际 uninstall 启用")
        expect(!installerLogEnabled("install", dryRun: true), "日志门控：install --dry-run 不写")
        expect(!installerLogEnabled("uninstall", dryRun: true), "日志门控：uninstall --dry-run 不写")
        for readOnly in ["doctor", "preflight", "selftest", "list-skill-targets", "scan-projects", "scan-dependencies", "update"] {
            expect(!installerLogEnabled(readOnly, dryRun: false), "日志门控：\(readOnly) 只读不写")
        }
        try? FileManager.default.removeItem(atPath: tmpHome)

        print("")
        print(failures == 0 ? "selftest：全部通过" : "selftest：\(failures) 项失败")
        return failures == 0 ? 0 : 1
    }

    func printSummary(_ manifest: Manifest) {
        section("完成")
        print("版本：\(manifest.version)")
        print("源码与 .venv：\(installDir)")
        print("app：\(appPath)（若没有 swiftc 则未生成）")
        print("数据目录：\(dataDir)")
        print("CLI：~/.local/bin/toxlib（需要时把 ~/.local/bin 加进 PATH）")
        print("GUI：open \"\(appPath)\" 或 \(venvPython) -m adapters.ui --open-browser")
        if dryRun { print("（dry-run：以上均为计划，未落盘）") }
    }
}

// MARK: - 软链判定（selftest 与安装共用）

enum SkillLinkDecision: String {
    case create
    case alreadyLinked
    case conflict
}

func skillLinkDecision(source: String, destination: String) -> SkillLinkDecision {
    let manager = FileManager.default
    var isLink = false
    if let attributes = try? manager.attributesOfItem(atPath: destination),
       let type = attributes[.type] as? FileAttributeType {
        isLink = type == .typeSymbolicLink
    }
    if !isLink {
        isLink = (try? manager.destinationOfSymbolicLink(atPath: destination)) != nil
    }
    if !isLink {
        return manager.fileExists(atPath: destination) ? .conflict : .create
    }
    guard let destinationValue = try? manager.destinationOfSymbolicLink(atPath: destination) else {
        return .conflict
    }
    let absolute: String
    if destinationValue.hasPrefix("/") {
        absolute = destinationValue
    } else {
        absolute = (destination as NSString).deletingLastPathComponent + "/" + destinationValue
    }
    let resolved = URL(fileURLWithPath: absolute).standardizedFileURL.resolvingSymlinksInPath().path
    let expected = URL(fileURLWithPath: source).standardizedFileURL.resolvingSymlinksInPath().path
    return resolved == expected ? .alreadyLinked : .conflict
}

// MARK: - 共享源与项目探测（GUI / CLI 共用，b-662）

enum SharedSourceDecision: String {
    case copy
    case refresh
    case conflict
}

/// 共享源目录的三态：不存在 → 复制；已有一份 toxlib skill → 刷新；软链 / 同名非 skill → 冲突。
func sharedSourceDecision(isSymlink: Bool, exists: Bool, hasSkillMD: Bool) -> SharedSourceDecision {
    if isSymlink { return .conflict }
    if exists { return hasSkillMD ? .refresh : .conflict }
    return .copy
}

struct ProjectClaudeInfo {
    let root: String
    let claudeDir: String
    let skillsDir: String
    let hasClaude: Bool
    let hasSkills: Bool
    let markers: [String]
    let otherAgentDirs: [String]
}

/// 项目根判据：目录里有 .git / study.toxproj / .claude 任一。
func projectMarkers(in directory: String) -> [String] {
    kProjectMarkers.filter { fileExists(directory + "/" + $0) }
}

/// 在扫描根下（含根自身，深度 `maxDepth`）探测项目级 .claude 与其它 agent 的
/// 项目级 skill 目录。只探测，不创建任何东西。
func discoverProjectClaudes(scanRoot: String, maxDepth: Int = 2) -> [ProjectClaudeInfo] {
    let root = URL(fileURLWithPath: scanRoot).standardizedFileURL.path
    guard isDirectory(root) else { return [] }
    let home = URL(fileURLWithPath: NSHomeDirectory()).standardizedFileURL.path
    var results: [ProjectClaudeInfo] = []
    var seen = Set<String>()

    func consider(_ directory: String) {
        let normalized = URL(fileURLWithPath: directory).standardizedFileURL.path
        guard normalized != home, !seen.contains(normalized) else { return }
        let markers = projectMarkers(in: normalized)
        let hasClaude = isDirectory(normalized + "/.claude")
        guard !markers.isEmpty || hasClaude else { return }
        seen.insert(normalized)
        results.append(ProjectClaudeInfo(
            root: normalized,
            claudeDir: normalized + "/.claude",
            skillsDir: normalized + "/.claude/skills",
            hasClaude: hasClaude,
            hasSkills: isDirectory(normalized + "/.claude/skills"),
            markers: markers,
            otherAgentDirs: kOtherAgentProjectDirs
                .map { normalized + "/" + $0 }
                .filter { isDirectory($0) }
        ))
    }

    consider(root)
    var frontier = [root]
    var depth = 0
    while depth < maxDepth && !frontier.isEmpty {
        var next: [String] = []
        for parent in frontier {
            guard let entries = try? FileManager.default.contentsOfDirectory(atPath: parent) else { continue }
            for name in entries.sorted() {
                guard !name.hasPrefix("."), !kScanSkipNames.contains(name) else { continue }
                let child = parent + "/" + name
                guard isDirectory(child) else { continue }
                consider(child)
                next.append(child)
            }
        }
        frontier = next
        depth += 1
    }
    return results
}

// MARK: - 入口

/// 双模式判定（b-662）：同一个二进制放进 .app 时，双击（无参数）开图形向导；
/// 带参数或在 bundle 外运行时走 CLI（GUI 也用它把安装逻辑当子进程调）。
func isAppBundleLaunch() -> Bool {
    Bundle.main.bundlePath.hasSuffix(".app")
}

/// 多文件编译时不允许顶层语句，所以入口放进 `@main`（b-662 实测）。
@main
struct InstallerMain {
    static func main() {
        #if canImport(SwiftUI) && canImport(AppKit)
        if isAppBundleLaunch() && CommandLine.arguments.count == 1 {
            exit(runInstallerGUI())
        }
        #endif

        let parsed = parseOptions(CommandLine.arguments)
        switch parsed {
        case .failure(let error):
            FileHandle.standardError.write(("toxlib-installer: \(error)\n").data(using: .utf8)!)
            exit(2)
        case .success(let options):
            if options.showVersion {
                print("toxlib-installer \(kInstallerVersion)（schema \(kConfigSchema)）")
                exit(0)
            }
            if options.showHelp || options.command == nil {
                printHelp()
                exit(options.command == nil && !options.showHelp ? 2 : 0)
            }
            exit(Installer(options: options).run())
        }
    }
}
