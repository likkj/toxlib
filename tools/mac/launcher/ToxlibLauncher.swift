// toxlib 薄壳启动器（b-655，macOS；b-1485 加启动位置守卫；b-1700 F1 P6）。
//
// 为什么是 Swift 编的 Mach-O：macOS Sequoia 起 Launch Constraint 拒绝把 shell 脚本
// 当 .app 的主可执行文件（Apple DTS thread 765950），脚本壳双击会被系统直接拒。
//
// 做的事只有四件：
//   0. 启动位置守卫（b-1485，参照 clash macos_launch_guard.rs）：
//      - 仅在 .app 形态 GUI/Dock 启动时生效；TOXLIB_LAUNCHER 重启链、开发态
//        （非 .app 直接执行）与 TOXLIB_LAUNCH_GUARD=0/off 跳过，不弹窗、不循环；
//      - 路径含 AppTranslocation → osascript 提示移入 ~/Applications 并退出；
//      - 不在允许根（installer.json 的 app_dir + /Applications + ~/Applications，
//        canonical 比较、拒绝 symlink 根）→ 确认后 /usr/bin/ditto 到
//        .<name>.installing-<pid> → 旧 bundle 改名 .backup-<pid> → 换入 →
//        /usr/bin/open -n 重启 → 成功删旧 bundle、失败回滚；
//   1. 找仓库根：$TOXLIB_HOME > app 内 Resources/installdir > ~/toxlib；
//   2. 用 <仓库>/.venv/bin/python 跑 `-m adapters.ui`，命令行参数原样转发；
//      b-1700 F1（P6）：.app 内最终用 execv 直接替换进 bundle 内的 python 软链
//      Contents/MacOS/toxlib-py（指向 resolvePython()），单进程、进程身份归
//      Toxlib.app（Dock 显示 toxlib 而不是 python3.12）；软链缺失先 /bin/ln -sf 自愈，
//      execv 失败则回退旧的 Process spawn 路径；
//   3. 回退路径等子进程退出，用它的退出码退出；SIGINT/SIGTERM 转发成子进程 terminate。
//
// 构建见同目录 build-app.sh（swiftc -O -swift-version 5 -framework Foundation）。

import Darwin
import Foundation

let kTranslocationMarker = "AppTranslocation"
let kLaunchGuardSkipEnv = "TOXLIB_LAUNCH_GUARD"
let kDefaultBundleName = "Toxlib.app"

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(("toxlib: " + message + "\n").data(using: .utf8)!)
    exit(2)
}

// MARK: - 启动位置守卫（b-1485，纯函数 + osascript/ditto/open 流程）

enum LaunchLocation: Equatable {
    case allowed(bundle: String)
    case movable(bundle: String)
    case translocated
    case rejected(reason: String)
}

func expandTildeInPath(_ path: String, home: String) -> String {
    if path == "~" { return home }
    if path.hasPrefix("~/") {
        let rest = String(path.dropFirst(2))
        return home.hasSuffix("/") ? home + rest : home + "/" + rest
    }
    return path
}

func launchIsSymlink(_ path: String) -> Bool {
    if let attrs = try? FileManager.default.attributesOfItem(atPath: path),
       let type = attrs[.type] as? FileAttributeType, type == .typeSymbolicLink {
        return true
    }
    return (try? FileManager.default.destinationOfSymbolicLink(atPath: path)) != nil
}

func launchPathIsWithin(_ path: String, root: String) -> Bool {
    if path == root { return true }
    let prefix = root.hasSuffix("/") ? root : root + "/"
    return path.hasPrefix(prefix)
}

/// 允许根：installer 配置的 app_dir + /Applications + ~/Applications。
/// 读不到 installer.json 或没有 app_dir 时回落 ~/Applications（仍加 /Applications）。
func installerConfiguredAppDir(home: String) -> String? {
    let path = expandTildeInPath("~/.toxlib/installer.json", home: home)
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: path)),
          let raw = try? JSONSerialization.jsonObject(with: data),
          let object = raw as? [String: Any],
          let value = object["app_dir"] as? String else {
        return nil
    }
    let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    return expandTildeInPath(trimmed, home: home)
}

func launchGuardAllowedRoots(home: String, configuredAppDir: String?) -> [String] {
    var roots: [String] = []
    if let configured = configuredAppDir, !configured.isEmpty {
        roots.append(configured)
    }
    roots.append(expandTildeInPath("~/Applications", home: home))
    roots.append("/Applications")
    return roots
}

/// 允许根必须存在、是目录、且自身不是软链（拒绝 symlink 根逃逸），再取 canonical。
func canonicalAllowedRoot(_ raw: String, home: String) -> String? {
    let expanded = expandTildeInPath(raw, home: home)
    guard expanded.hasPrefix("/") else { return nil }
    let manager = FileManager.default
    if launchIsSymlink(expanded) { return nil }
    var isDir: ObjCBool = false
    guard manager.fileExists(atPath: expanded, isDirectory: &isDir), isDir.boolValue else {
        return nil
    }
    return URL(fileURLWithPath: expanded).standardizedFileURL.resolvingSymlinksInPath().path
}

func canonicalBundlePath(_ raw: String, home: String) -> String? {
    let expanded = expandTildeInPath(raw, home: home)
    guard expanded.hasPrefix("/") else { return nil }
    var isDir: ObjCBool = false
    guard FileManager.default.fileExists(atPath: expanded, isDirectory: &isDir), isDir.boolValue else {
        return nil
    }
    return URL(fileURLWithPath: expanded).standardizedFileURL.resolvingSymlinksInPath().path
}

/// 纯函数：判定可执行文件当前位置。
/// ① 路径任一 component 为 AppTranslocation → translocated；
/// ② 向上找 .app ancestor，找不到或 canonicalize 失败 → rejected；
/// ③ 在任一允许根（canonical 后）下 → allowed；否则 → movable。
func evaluateLaunchLocation(executablePath: String, home: String, allowedRoots: [String]) -> LaunchLocation {
    let components = (executablePath as NSString).pathComponents
    if components.contains(kTranslocationMarker) {
        return .translocated
    }
    var bundle: String? = nil
    if executablePath.hasSuffix(".app") {
        bundle = executablePath
    } else {
        var cursor = executablePath
        while true {
            let parent = (cursor as NSString).deletingLastPathComponent
            if parent == cursor || parent.isEmpty || parent == "/" { break }
            if parent.hasSuffix(".app") {
                bundle = parent
                break
            }
            cursor = parent
        }
    }
    guard let bundlePath = bundle else {
        return .rejected(reason: "not-in-app-bundle")
    }
    guard let canonicalBundle = canonicalBundlePath(bundlePath, home: home) else {
        return .rejected(reason: "canonicalize-bundle-failed")
    }
    var canonicalRoots: [String] = []
    for root in allowedRoots {
        if let canonical = canonicalAllowedRoot(root, home: home) {
            canonicalRoots.append(canonical)
        }
    }
    for root in canonicalRoots where launchPathIsWithin(canonicalBundle, root: root) {
        return .allowed(bundle: bundlePath)
    }
    return .movable(bundle: bundlePath)
}

/// b-1487 F3：目标根选择结果。回落根无效时返回 unavailable（提示并退出，不 ditto 不重启），
/// 避免软链 ~/Applications 导致每次启动重复弹窗搬迁。
enum MoveTargetChoice: Equatable {
    case root(String)
    case unavailable(String)
}

/// 同一套根校验：拒绝软链 / 非目录 / 不可写的候选；不存在时仅当父目录是
/// 非软链、可写的真实目录才放行（首次创建 ~/Applications 用）。
func validateMoveTargetRoot(_ raw: String, home: String) -> MoveTargetChoice {
    let manager = FileManager.default
    let expanded = expandTildeInPath(raw, home: home)
    guard expanded.hasPrefix("/") else {
        return .unavailable("目标根不是绝对路径：\(raw)")
    }
    let normalized = expanded.hasSuffix("/") && expanded.count > 1 ? String(expanded.dropLast()) : expanded
    if launchIsSymlink(normalized) {
        return .unavailable("目标根是软链：\(normalized)")
    }
    var isDir: ObjCBool = false
    if manager.fileExists(atPath: normalized, isDirectory: &isDir) {
        guard isDir.boolValue else {
            return .unavailable("目标根不是目录：\(normalized)")
        }
        guard canonicalAllowedRoot(normalized, home: home) != nil else {
            return .unavailable("目标根无法规范化：\(normalized)")
        }
        guard manager.isWritableFile(atPath: normalized) else {
            return .unavailable("目标根不可写：\(normalized)")
        }
        return .root(normalized)
    }
    let parent = (normalized as NSString).deletingLastPathComponent
    if launchIsSymlink(parent) {
        return .unavailable("目标根的父目录是软链：\(parent)")
    }
    var parentIsDir: ObjCBool = false
    guard manager.fileExists(atPath: parent, isDirectory: &parentIsDir), parentIsDir.boolValue else {
        return .unavailable("目标根的父目录不存在或不是目录：\(parent)")
    }
    guard manager.isWritableFile(atPath: parent) else {
        return .unavailable("目标根的父目录不可写：\(parent)")
    }
    return .root(normalized)
}

/// 目标根选择：优先 installer 配置的自定义 app_dir，否则可写的 /Applications，
/// 再否则校验后的 ~/Applications。三者都必须通过 validateMoveTargetRoot。
func chooseMoveTargetRoot(home: String, configuredAppDir: String?) -> MoveTargetChoice {
    if let raw = configuredAppDir?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
        let expanded = expandTildeInPath(raw, home: home)
        if case .root(let root) = validateMoveTargetRoot(expanded, home: home) {
            return .root(root)
        }
    }
    if case .root(_) = validateMoveTargetRoot("/Applications", home: home) {
        return .root("/Applications")
    }
    return validateMoveTargetRoot(expandTildeInPath("~/Applications", home: home), home: home)
}

/// 是否启用守卫：只在 .app 形态 GUI/Dock 启动时启用。
/// - TOXLIB_LAUNCHER 已设置 → 这是 adapters.ui 的 _spawn_restart 重启链（直接执行本壳），跳过；
/// - TOXLIB_LAUNCH_GUARD=0/off/false/skip → 显式关闭；
/// - 非 .app（开发态 swiftc 产物直接执行）→ 跳过，按原逻辑继续。
func launchGuardEnabled(_ environment: [String: String]) -> Bool {
    if let raw = environment[kLaunchGuardSkipEnv]?.lowercased(),
       ["0", "off", "false", "skip"].contains(raw) {
        return false
    }
    if let launcher = environment["TOXLIB_LAUNCHER"], !launcher.isEmpty {
        return false
    }
    return Bundle.main.bundlePath.hasSuffix(".app")
}

/// AppleScript 字符串字面量转义：反斜杠、双引号、换行。
func escapeAppleScript(_ text: String) -> String {
    var out = ""
    for character in text {
        switch character {
        case "\\": out += "\\\\"
        case "\"": out += "\\\""
        case "\n": out += "\\n"
        case "\r": break
        default: out.append(character)
        }
    }
    return out
}

struct LaunchToolResult {
    let status: Int32
    let output: String
}

func runLaunchTool(_ path: String, _ arguments: [String]) -> LaunchToolResult {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: path)
    process.arguments = arguments
    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    do {
        try process.run()
    } catch {
        return LaunchToolResult(status: 127, output: error.localizedDescription)
    }
    let data = pipe.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    return LaunchToolResult(status: process.terminationStatus, output: String(decoding: data, as: UTF8.self))
}

func shortToolOutput(_ text: String) -> String {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    if trimmed.count <= 400 { return trimmed }
    return String(trimmed.suffix(400))
}

/// osascript 提示（单按钮；非交互环境立即报错返回，不阻塞重启链）。
func showLaunchGuardMessage(_ message: String) -> Bool {
    let escaped = escapeAppleScript(message)
    let script = "display dialog \"\(escaped)\" buttons {\"好\"} default button \"好\" with title \"toxlib\" with icon caution giving up after 120"
    let result = runLaunchTool("/usr/bin/osascript", ["-e", script])
    if result.status != 0 {
        FileHandle.standardError.write(("toxlib: " + message + "\n").data(using: .utf8)!)
        return false
    }
    return true
}

/// osascript 两按钮确认：只有明确点到「移动并重启」才返回 true。
func confirmLaunchGuardMove(_ message: String) -> Bool {
    let escaped = escapeAppleScript(message)
    let confirmLabel = "移动并重启"
    let cancelLabel = "取消"
    let script = "display dialog \"\(escaped)\" buttons {\"\(cancelLabel)\", \"\(confirmLabel)\"} default button \"\(confirmLabel)\" cancel button \"\(cancelLabel)\" with title \"toxlib\" with icon caution"
    let result = runLaunchTool("/usr/bin/osascript", ["-e", script])
    guard result.status == 0 else {
        if !result.output.isEmpty {
            FileHandle.standardError.write(("toxlib: " + shortToolOutput(result.output) + "\n").data(using: .utf8)!)
        }
        return false
    }
    return result.output.contains("button returned:\(confirmLabel)")
}

struct LaunchGuardError: Error, CustomStringConvertible {
    let message: String
    var description: String { message }
}

/// staging → destination 的原子替换：校验 staging 非软链且是目录；旧 bundle 先改名 backup；
/// 换入失败时把 backup 换回。
func activateStagedBundle(staging: String, destination: String, backup: String) -> Result<Void, LaunchGuardError> {
    let manager = FileManager.default
    if launchIsSymlink(staging) {
        return .failure(LaunchGuardError(message: "暂存副本是软链，拒绝替换"))
    }
    var isDir: ObjCBool = false
    guard manager.fileExists(atPath: staging, isDirectory: &isDir), isDir.boolValue else {
        return .failure(LaunchGuardError(message: "暂存副本不是目录：\(staging)"))
    }
    var hadBackup = false
    if manager.fileExists(atPath: destination) || launchIsSymlink(destination) {
        do {
            try? manager.removeItem(atPath: backup)
            try manager.moveItem(atPath: destination, toPath: backup)
            hadBackup = true
        } catch {
            return .failure(LaunchGuardError(message: "备份旧应用失败：\(error.localizedDescription)"))
        }
    }
    do {
        try manager.moveItem(atPath: staging, toPath: destination)
    } catch {
        if hadBackup {
            _ = try? manager.moveItem(atPath: backup, toPath: destination)
        }
        return .failure(LaunchGuardError(message: "换入新应用失败：\(error.localizedDescription)"))
    }
    return .success(())
}

/// 把 movable 的 .app 复制到目标根、换入并重启；成功返回 0，失败返回 1。
func moveAndRelaunch(bundle: String, home: String, configuredAppDir: String?) -> Int32 {
    let manager = FileManager.default
    let bundleName = (bundle as NSString).lastPathComponent
    let targetRoot: String
    switch chooseMoveTargetRoot(home: home, configuredAppDir: configuredAppDir) {
    case .unavailable(let reason):
        let message = "无法自动搬迁 Toxlib.app：\(reason)。\n请把 Toxlib.app 手动移到 ~/Applications 或 /Applications 后重新打开。"
        _ = showLaunchGuardMessage(message)
        FileHandle.standardError.write(("toxlib: " + message.replacingOccurrences(of: "\n", with: " ") + "\n").data(using: .utf8)!)
        return 1
    case .root(let root):
        targetRoot = root
    }
    let destination = targetRoot + "/" + bundleName
    let message = "Toxlib.app 当前不在允许的运行位置：\n  当前：\(bundle)\n  目标：\(destination)\n\n将把 Toxlib.app 复制到目标位置并重新启动（原位置会删除）。继续？"
    guard confirmLaunchGuardMove(message) else {
        FileHandle.standardError.write("toxlib: 已取消移动 Toxlib.app；未移动。\n".data(using: .utf8)!)
        return 0
    }
    do {
        try manager.createDirectory(atPath: targetRoot, withIntermediateDirectories: true)
    } catch {
        _ = showLaunchGuardMessage("无法创建目标目录 \(targetRoot)：\(error.localizedDescription)。\n请手动把 Toxlib.app 移到 ~/Applications 后重新打开。")
        return 1
    }
    let pid = ProcessInfo.processInfo.processIdentifier
    let staging = targetRoot + "/." + bundleName + ".installing-\(pid)"
    let backup = targetRoot + "/." + bundleName + ".backup-\(pid)"
    try? manager.removeItem(atPath: staging)
    try? manager.removeItem(atPath: backup)

    let copy = runLaunchTool("/usr/bin/ditto", [bundle, staging])
    guard copy.status == 0 else {
        try? manager.removeItem(atPath: staging)
        _ = showLaunchGuardMessage("复制 Toxlib.app 到 \(targetRoot) 失败：\(shortToolOutput(copy.output))。\n请手动把 Toxlib.app 移到 ~/Applications 后重新打开。")
        return 1
    }
    switch activateStagedBundle(staging: staging, destination: destination, backup: backup) {
    case .failure(let error):
        try? manager.removeItem(atPath: staging)
        _ = showLaunchGuardMessage("替换 Toxlib.app 失败：\(error.description)。原应用未改动，请手动把 Toxlib.app 移到 ~/Applications 后重新打开。")
        return 1
    case .success:
        break
    }
    let launch = runLaunchTool("/usr/bin/open", ["-n", destination])
    if launch.status != 0 {
        // 回滚：把新换入的 destination 换回 staging，再让 backup 回到 destination，删 staging。
        if manager.fileExists(atPath: backup) {
            try? manager.removeItem(atPath: staging)
            if (try? manager.moveItem(atPath: destination, toPath: staging)) != nil {
                _ = try? manager.moveItem(atPath: backup, toPath: destination)
            }
        }
        try? manager.removeItem(atPath: staging)
        _ = showLaunchGuardMessage("已把 Toxlib.app 复制到 \(destination)，但重新启动失败：\(shortToolOutput(launch.output))。\n请手动打开 \(destination)。")
        return 1
    }
    // 成功：删备份与旧 bundle（源路径与目标是同一 canonical 路径时不动源）。
    try? manager.removeItem(atPath: backup)
    let sourceCanonical = URL(fileURLWithPath: bundle).standardizedFileURL.resolvingSymlinksInPath().path
    let destCanonical = URL(fileURLWithPath: destination).standardizedFileURL.resolvingSymlinksInPath().path
    if sourceCanonical != destCanonical {
        try? manager.removeItem(atPath: bundle)
    }
    return 0
}

/// 守卫入口：返回 nil 表示继续正常启动，返回 Int32 表示应退出（已提示/已重启）。
func runLaunchGuard(environment: [String: String]) -> Int32? {
    guard launchGuardEnabled(environment) else { return nil }
    let executablePath = Bundle.main.executablePath ?? CommandLine.arguments[0]
    let home = NSHomeDirectory()
    let configuredAppDir = installerConfiguredAppDir(home: home)
    let allowedRoots = launchGuardAllowedRoots(home: home, configuredAppDir: configuredAppDir)
    switch evaluateLaunchLocation(executablePath: executablePath, home: home, allowedRoots: allowedRoots) {
    case .allowed:
        return nil
    case .translocated:
        _ = showLaunchGuardMessage("Toxlib.app 正在 macOS 的 AppTranslocation 临时目录中运行（通常是从下载目录直接打开）。\n请把 Toxlib.app 移到 ~/Applications 后重新打开。\n\n当前路径：\(executablePath)")
        return 0
    case .rejected(let reason):
        let detail = reason == "not-in-app-bundle" ? "不在 .app 应用包内" : "应用包路径无法规范化（可能不存在）"
        _ = showLaunchGuardMessage("无法确认 Toxlib.app 的启动位置：\(detail)。\n请把 Toxlib.app 移到 ~/Applications 或 /Applications 后重新打开。")
        return 0
    case .movable(let bundle):
        return moveAndRelaunch(bundle: bundle, home: home, configuredAppDir: configuredAppDir)
    }
}

// MARK: - 启动

func bundledInstallDir() -> String? {
    guard let url = Bundle.main.resourceURL?.appendingPathComponent("installdir") else {
        return nil
    }
    guard let text = try? String(contentsOf: url, encoding: .utf8) else {
        return nil
    }
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.isEmpty ? nil : trimmed
}

let environment = ProcessInfo.processInfo.environment

// b-1485：启动最早（读取 installdir 之前）执行位置守卫。
if let guardExit = runLaunchGuard(environment: environment) {
    exit(guardExit)
}

var candidates: [String] = []
if let home = environment["TOXLIB_HOME"], !home.isEmpty {
    candidates.append(home)
}
if let dir = bundledInstallDir() {
    candidates.append(dir)
}
candidates.append("~/toxlib")

var repoRoot: String? = nil
for candidate in candidates {
    let expanded = NSString(string: candidate).expandingTildeInPath
    if FileManager.default.fileExists(atPath: expanded + "/adapters/ui/server.py") {
        repoRoot = expanded
        break
    }
}

guard let root = repoRoot else {
    fail("找不到 toxlib 源码目录（试过 TOXLIB_HOME / app 内 installdir / ~/toxlib）")
}

func settingsPath() -> String {
    if let raw = ProcessInfo.processInfo.environment["TOXLIB_SETTINGS"], !raw.isEmpty {
        return NSString(string: raw).expandingTildeInPath
    }
    return NSHomeDirectory() + "/Library/Application Support/toxlib/settings.json"
}

func selectedPython() -> String? {
    guard let data = try? Data(contentsOf: URL(fileURLWithPath: settingsPath())),
          let raw = try? JSONSerialization.jsonObject(with: data),
          let root = raw as? [String: Any],
          let deps = root["dependencies"] as? [String: Any],
          let value = deps["python"] as? String, !value.isEmpty else {
        return nil
    }
    let path = NSString(string: value).expandingTildeInPath
    return FileManager.default.fileExists(atPath: path) ? path : nil
}

func resolvePython() -> String? {
    if let override = environment["TOXLIB_PYTHON"], !override.isEmpty {
        return FileManager.default.fileExists(atPath: override) ? override : nil
    }
    let venv = root + "/.venv/bin/python"
    if FileManager.default.isExecutableFile(atPath: venv) { return venv }
    if let selected = selectedPython() { return selected }
    let bundled = root + "/.python/bin/python3"
    return FileManager.default.isExecutableFile(atPath: bundled) ? bundled : nil
}

guard let python = resolvePython() else {
    fail("找不到 Python 解释器 \(root)/.venv/bin/python；按《23_Mac安装与更新》建 .venv，或设 TOXLIB_PYTHON")
}

// MARK: - 最终启动（b-1700 F1 P6：execv bundle 内 python 软链）

/// 薄壳同目录的 python 软链名（P6）：CFBundleExecutable 仍是 toxlib，最终 execv
/// 该软链 → 进程身份归 Toxlib.app，Dock 显示 toxlib 而不是 python3.12。
let kPythonLinkName = "toxlib-py"

func launcherExecutablePath() -> String {
    return Bundle.main.executablePath ?? CommandLine.arguments[0]
}

/// 软链路径：与薄壳（Bundle.main.executablePath）同目录的 Contents/MacOS/toxlib-py。
func pythonLinkPath(launcherPath: String) -> String {
    let directory = (launcherPath as NSString).deletingLastPathComponent
    return directory + "/" + kPythonLinkName
}

/// 软链缺失 / 悬空 / 指向别处时用 /bin/ln -sf 自愈（目标 resolvePython() 的结果）。
func ensurePythonLink(linkPath: String, target: String) -> Bool {
    let manager = FileManager.default
    if manager.isExecutableFile(atPath: linkPath) { return true }
    let result = runLaunchTool("/bin/ln", ["-sf", target, linkPath])
    if result.status != 0 {
        FileHandle.standardError.write(
            ("toxlib: 创建软链 \(linkPath) 失败：" + shortToolOutput(result.output) + "\n").data(using: .utf8)!
        )
    }
    return manager.isExecutableFile(atPath: linkPath)
}

/// C argv（末位 nil），供 execv 使用；execv 成功不返回。
func makeCArguments(_ arguments: [String]) -> [UnsafeMutablePointer<CChar>?] {
    var result: [UnsafeMutablePointer<CChar>?] = arguments.map { strdup($0) }
    result.append(nil)
    return result
}

let launcherPath = launcherExecutablePath()
let pythonArguments = ["-m", "adapters.ui"] + Array(CommandLine.arguments.dropFirst())

// P6：只在 .app 形态启用 execv（开发态直接执行 swiftc 产物时不碰软链）。
if Bundle.main.bundlePath.hasSuffix(".app") {
    let linkPath = pythonLinkPath(launcherPath: launcherPath)
    if ensurePythonLink(linkPath: linkPath, target: python) {
        // execv 继承环境：把 TOXLIB_LAUNCHER 指向本薄壳（重启链直接重新拉起薄壳）。
        setenv("TOXLIB_LAUNCHER", launcherPath, 1)
        if FileManager.default.changeCurrentDirectoryPath(root) {
            // b-1702（b-1701 C1）：execv 的 kernel 执行路径保持 linkPath（LaunchServices 身份仍归
            // Toxlib.app），但 argv[0] 必须是 resolvePython() 的 venv python 路径：CPython 3.12
            // getpath.py 在 POSIX/macOS 用 argv[0] 定位 executable，再在 dirname(dirname(argv[0]))
            // 找 pyvenv.cfg；argv[0]=linkPath 时 venv 不激活，sys.prefix 回落 <install>/.python。
            let argv = [python] + pythonArguments
            let cArguments = makeCArguments(argv)
            _ = execv(linkPath, cArguments)
            FileHandle.standardError.write(
                "toxlib: execv \(linkPath) 失败，回退子进程启动\n".data(using: .utf8)!
            )
        }
    }
}

// 回退旧路径：Process 启动外部 python（缺软链 / execv 失败时仍可用）。
let process = Process()
process.executableURL = URL(fileURLWithPath: python)
process.arguments = pythonArguments
process.currentDirectoryURL = URL(fileURLWithPath: root)

var childEnvironment = environment
// 不依赖 argv[0] 的形态：重启（/api/plugins/restart）直接重新拉起本壳。
childEnvironment["TOXLIB_LAUNCHER"] = launcherPath
process.environment = childEnvironment

// 在后台队列接 SIGINT/SIGTERM：主线程在 waitUntilExit 阻塞，主队列收不到事件。
let signalQueue = DispatchQueue(label: "toxlib.launcher.signals")
let signalSources: [DispatchSourceSignal] = [SIGINT, SIGTERM].map { sig in
    signal(sig, SIG_IGN)
    let source = DispatchSource.makeSignalSource(signal: sig, queue: signalQueue)
    source.setEventHandler {
        if process.isRunning {
            process.terminate()
        }
    }
    source.resume()
    return source
}
_ = signalSources  // 保持存活

do {
    try process.run()
} catch {
    fail("启动失败：\(error.localizedDescription)")
}

process.waitUntilExit()
exit(process.terminationStatus)
