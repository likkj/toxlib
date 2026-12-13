// toxlib 薄壳启动器（b-655，macOS）。
//
// 为什么是 Swift 编的 Mach-O：macOS Sequoia 起 Launch Constraint 拒绝把 shell 脚本
// 当 .app 的主可执行文件（Apple DTS thread 765950），脚本壳双击会被系统直接拒。
//
// 做的事只有三件：
//   1. 找仓库根：$TOXLIB_HOME > app 内 Resources/installdir > ~/toxlib；
//   2. 用 <仓库>/.venv/bin/python 跑 `-m adapters.ui`，命令行参数原样转发；
//   3. 等子进程退出，用它的退出码退出；SIGINT/SIGTERM 转发成子进程 terminate。
//
// 构建见同目录 build-app.sh（swiftc -O -swift-version 5 -framework Foundation）。

import Foundation

func fail(_ message: String) -> Never {
    FileHandle.standardError.write(("toxlib: " + message + "\n").data(using: .utf8)!)
    exit(2)
}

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

let python = environment["TOXLIB_PYTHON"] ?? root + "/.venv/bin/python"
guard FileManager.default.isExecutableFile(atPath: python) else {
    fail("找不到 Python 解释器 \(python)；按《23_Mac安装与更新》建 .venv，或设 TOXLIB_PYTHON")
}

let process = Process()
process.executableURL = URL(fileURLWithPath: python)
process.arguments = ["-m", "adapters.ui"] + Array(CommandLine.arguments.dropFirst())
process.currentDirectoryURL = URL(fileURLWithPath: root)

var childEnvironment = environment
// 不依赖 argv[0] 的形态：重启（/api/plugins/restart）直接重新拉起本壳。
childEnvironment["TOXLIB_LAUNCHER"] = Bundle.main.executablePath ?? CommandLine.arguments[0]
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
