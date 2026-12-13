// ToxlibInstaller 的 SwiftUI 图形向导（b-662）。
//
// 与 CLI 同一个二进制：
//   - 双击 ToxlibInstaller.app（无参数）→ 本文件的 runInstallerGUI()；
//   - 带参数 / 在 bundle 外 → 走 ToxlibInstaller.swift 的 CLI。
//
// 关键约束：**安装逻辑只有一份**。GUI 不重写下载 / 解包 / 依赖 / R / 建链，
// 它把本二进制当子进程跑 `install <选项>`，读 stdout 喂日志区与 6 步进度条；
// 预检与项目探测直接调用同模块的 preflightFindings() / scanProjectsPayload()。
//
// 只用系统自带：SwiftUI / AppKit / Foundation。

#if canImport(SwiftUI) && canImport(AppKit)
import SwiftUI
import AppKit
import Combine

// MARK: - 探测结果（与 scanProjectsPayload 的 JSON 对齐）

struct GUIProject: Identifiable, Hashable {
    let root: String
    let claudeDir: String
    let skillsDir: String
    let hasClaude: Bool
    let otherAgentDirs: [String]
    var id: String { root }
}

// MARK: - 模型

final class InstallerWizardModel: ObservableObject {
    @Published var source: String
    @Published var installDir: String
    @Published var appDir: String
    @Published var dataDir: String
    @Published var skillSourceDir: String
    @Published var scanRoot: String

    @Published var installSkill = true
    @Published var createClaude = false
    @Published var globalSkill = false

    @Published var projects: [GUIProject] = []
    @Published var selectedRoots: Set<String> = []
    @Published var homeGlobalPath: String
    @Published var homeGlobalPresent = false

    @Published var sourceStatus = "未检查"
    @Published var log = ""
    @Published var step = 0
    @Published var running = false
    @Published var exitCode: Int32?
    @Published var status = "就绪"
    @Published var issueLines: [String] = []
    @Published var showIssues = false

    private var process: Process?

    init() {
        let config = loadConfig()
        source = config.source
        installDir = config.installDir
        appDir = config.appDir
        dataDir = config.dataDir
        skillSourceDir = config.skillSourceDir
        scanRoot = config.scanRoot
        homeGlobalPath = NSHomeDirectory() + "/.claude/skills/toxlib"
        DispatchQueue.main.async { [weak self] in self?.reloadProjects() }
    }

    // MARK: 子进程 CLI 选项

    func buildOptions(command: String) -> Options {
        var options = Options()
        options.command = command
        options.source = source
        options.installDir = installDir
        options.appDir = appDir
        options.dataDir = dataDir
        options.skillSourceDir = skillSourceDir
        options.scanRoot = scanRoot
        options.projectRoots = selectedRoots.sorted()
        options.createClaude = createClaude
        options.noSkill = !installSkill
        options.assumeYes = true
        if globalSkill { options.skillTargets = ["claude"] }
        return options
    }

    func installArguments() -> [String] {
        var arguments = [
            "install",
            "--source", source,
            "--install-dir", installDir,
            "--app-dir", appDir,
            "--data-dir", dataDir,
            "--skill-source-dir", skillSourceDir,
            "--scan-root", scanRoot,
            "--yes",
        ]
        if !installSkill { arguments.append("--no-skill") }
        if createClaude { arguments.append("--create-claude") }
        if globalSkill { arguments += ["--skill-target", "claude"] }
        for root in selectedRoots.sorted() { arguments += ["--project", root] }
        return arguments
    }

    // MARK: 探测

    func reloadProjects() {
        let options = buildOptions(command: "scan-projects")
        DispatchQueue.global().async { [weak self] in
            let payload = Installer(options: options).scanProjectsPayload()
            DispatchQueue.main.async { self?.applyScan(payload) }
        }
    }

    private func applyScan(_ payload: [String: Any]) {
        homeGlobalPresent = (payload["home_global_present"] as? Bool) ?? false
        if let path = payload["home_global_path"] as? String { homeGlobalPath = path }
        let raw = payload["projects"] as? [[String: Any]] ?? []
        let previous = selectedRoots
        projects = raw.compactMap { item in
            guard let root = item["root"] as? String else { return nil }
            return GUIProject(
                root: root,
                claudeDir: (item["claude_dir"] as? String) ?? root + "/.claude",
                skillsDir: (item["skills_dir"] as? String) ?? root + "/.claude/skills",
                hasClaude: (item["has_claude"] as? Bool) ?? false,
                otherAgentDirs: (item["other_agent_dirs"] as? [String]) ?? []
            )
        }
        // 默认不勾任何项目；保留用户已有的勾选（只保留仍然存在的）。
        selectedRoots = previous.intersection(Set(projects.map { $0.root }))
    }

    var otherAgentDirs: [String] {
        projects.flatMap { $0.otherAgentDirs }
    }

    func checkSource() {
        sourceStatus = "检查中…"
        let urlString = joinURL(base: normalizeSource(source), name: kManifestName)
        DispatchQueue.global().async { [weak self] in
            let status: String
            switch httpGet(urlString, timeout: 10, retries: 0) {
            case .failure(let error):
                status = "失败：\(error)"
            case .success(let data):
                switch parseManifest(data) {
                case .failure(let error):
                    status = "失败：\(error)"
                case .success(let manifest):
                    status = "OK：\(manifest.version)（\(manifest.assets.count) 个资产）"
                }
            }
            DispatchQueue.main.async { self?.sourceStatus = status }
        }
    }

    // MARK: 安装

    /// 先跑只读预检；有 FAIL → 界面先问清楚，不许半途 exit 1 留半成品。
    func start() {
        guard !running else { return }
        status = "预检中…"
        let options = buildOptions(command: "preflight")
        DispatchQueue.global().async { [weak self] in
            let findings = Installer(options: options).preflightFindings()
            DispatchQueue.main.async {
                guard let self = self else { return }
                if findings.contains(where: { $0.level == "FAIL" }) {
                    self.issueLines = findings.map { "[\($0.level)] \($0.message)" }
                    self.showIssues = true
                    self.status = "预检发现冲突，等你确认"
                } else {
                    self.launch()
                }
            }
        }
    }

    func launch() {
        guard let executable = Bundle.main.executablePath else {
            appendLog("找不到可执行文件，无法启动安装\n")
            return
        }
        log = ""
        step = 0
        exitCode = nil
        running = true
        status = "安装中…"

        let child = Process()
        child.executableURL = URL(fileURLWithPath: executable)
        child.arguments = installArguments()
        let pipe = Pipe()
        child.standardOutput = pipe
        child.standardError = pipe
        process = child

        pipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let data = handle.availableData
            guard !data.isEmpty else { return }
            let text = String(decoding: data, as: UTF8.self)
            DispatchQueue.main.async { self?.appendLog(text) }
        }
        child.terminationHandler = { [weak self] finished in
            DispatchQueue.main.async {
                guard let self = self else { return }
                self.process = nil
                self.running = false
                self.exitCode = finished.terminationStatus
                if finished.terminationStatus == 0 {
                    self.step = 6
                    self.status = "完成"
                } else {
                    self.status = "失败（退出码 \(finished.terminationStatus)）"
                }
                pipe.fileHandleForReading.readabilityHandler = nil
            }
        }

        do {
            try child.run()
        } catch {
            running = false
            process = nil
            appendLog("无法启动安装子进程：\(error)\n")
            status = "启动失败"
        }
    }

    func cancel() {
        guard let process = process, process.isRunning else { return }
        process.terminate()
        status = "已请求取消（当前步骤结束后停止）"
    }

    func appendLog(_ text: String) {
        log += text
        if log.count > 300_000 { log = String(log.suffix(200_000)) }
        // 进度从 CLI 的 "== N/6" 段标题来，与终端同源。
        if let range = text.range(of: "== ([1-6])/6", options: .regularExpression) {
            let digits = text[range].filter { $0.isNumber }
            if let value = Int(digits) { step = max(step, value - 1) }
        }
    }

    func copyLog() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(log, forType: .string)
    }
}

// MARK: - 小控件

func chooseDirectory(start: String) -> String? {
    let panel = NSOpenPanel()
    panel.canChooseDirectories = true
    panel.canChooseFiles = false
    panel.allowsMultipleSelection = false
    panel.canCreateDirectories = true
    panel.directoryURL = URL(fileURLWithPath: expandPath(start))
    return panel.runModal() == .OK ? panel.url?.path : nil
}

struct PathRow: View {
    let title: String
    @Binding var text: String
    let defaultPath: String

    var body: some View {
        HStack(spacing: 8) {
            Text(title)
                .frame(width: 110, alignment: .leading)
            TextField("", text: $text)
                .textFieldStyle(.roundedBorder)
            Button("选择…") {
                if let path = chooseDirectory(start: text) { text = path }
            }
            Button("默认") { text = defaultPath }
        }
    }
}

// MARK: - 视图

struct InstallerWizardView: View {
    @ObservedObject var model: InstallerWizardModel

    private let stepLabels = ["安装包", "Python 3.12", "R + drc", "薄壳 .app", "CLI shim", "skill"]

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("toxlib 安装向导")
                .font(.title2).bold()
            Text("安装逻辑只有一份：下面的日志与进度来自同一个 CLI 子进程。")
                .font(.caption).foregroundColor(.secondary)

            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    sourceBox
                    locationBox
                    skillBox
                }
                .padding(.trailing, 6)
            }
            .frame(maxHeight: .infinity)

            progressBox
            logBox
            buttonBar
        }
        .padding(14)
        .frame(minWidth: 860, minHeight: 760)
        .sheet(isPresented: $model.showIssues) { issueSheet }
    }

    private var sourceBox: some View {
        GroupBox("来源") {
            HStack(spacing: 8) {
                Text("发布源").frame(width: 110, alignment: .leading)
                TextField("http://…/toxlib-dist", text: $model.source)
                    .textFieldStyle(.roundedBorder)
                Button("检查") { model.checkSource() }
                Text(model.sourceStatus)
                    .foregroundColor(model.sourceStatus.hasPrefix("OK") ? .green : .secondary)
                    .lineLimit(1)
            }
            .padding(.vertical, 4)
        }
    }

    private var locationBox: some View {
        GroupBox("位置（都可自定义）") {
            VStack(alignment: .leading, spacing: 6) {
                PathRow(title: "仓库目录", text: $model.installDir, defaultPath: kDefaultInstallDir)
                PathRow(title: ".app 目录", text: $model.appDir, defaultPath: kDefaultAppDir)
                PathRow(title: "数据目录", text: $model.dataDir, defaultPath: kDefaultDataDir)
                PathRow(title: "skill 共享源", text: $model.skillSourceDir, defaultPath: kDefaultSkillSourceDir)
                PathRow(title: "探测根", text: $model.scanRoot, defaultPath: kDefaultScanRoot)
            }
            .padding(.vertical, 4)
        }
    }

    private var skillBox: some View {
        GroupBox("skill 链接") {
            VStack(alignment: .leading, spacing: 6) {
                Toggle("安装 skill（复制本体到共享源）", isOn: $model.installSkill)
                Toggle("允许在选中项目里新建 .claude", isOn: $model.createClaude)
                Toggle("全局 ~/.claude/skills/toxlib —— 所有项目都会加载（不推荐）", isOn: $model.globalSkill)

                if model.homeGlobalPresent {
                    Label("家目录已有 \(model.homeGlobalPath)：Personal 级会遮蔽项目级，建议移除",
                          systemImage: "exclamationmark.triangle.fill")
                        .font(.caption)
                        .foregroundColor(.orange)
                }

                Divider()
                HStack {
                    Text("项目级 .claude（勾选后建 <项目>/.claude/skills/toxlib → 共享源）")
                        .font(.caption).bold()
                    Spacer()
                    Button("重新探测") { model.reloadProjects() }
                }
                if model.projects.isEmpty {
                    Text("（没有探测到项目；改「探测根」后重试）")
                        .font(.caption).foregroundColor(.secondary)
                }
                ForEach(model.projects) { project in
                    VStack(alignment: .leading, spacing: 1) {
                        Toggle(isOn: binding(for: project.root)) {
                            Text(project.root).font(.system(size: 12, design: .monospaced))
                        }
                        .disabled(!project.hasClaude && !model.createClaude)
                        if !project.hasClaude {
                            Text("无 .claude：需开启「允许新建」")
                                .font(.caption2).foregroundColor(.secondary)
                                .padding(.leading, 20)
                        }
                    }
                }
                if !model.otherAgentDirs.isEmpty {
                    Divider()
                    Text("其它 agent 的项目级目录（仅探测，不建链）")
                        .font(.caption).bold()
                    ForEach(model.otherAgentDirs, id: \.self) { path in
                        Text(path).font(.system(size: 11, design: .monospaced))
                            .foregroundColor(.secondary)
                    }
                }
            }
            .padding(.vertical, 4)
        }
    }

    private func binding(for root: String) -> Binding<Bool> {
        Binding(
            get: { model.selectedRoots.contains(root) },
            set: { on in
                if on { model.selectedRoots.insert(root) } else { model.selectedRoots.remove(root) }
            }
        )
    }

    private var progressBox: some View {
        VStack(alignment: .leading, spacing: 4) {
            ProgressView(value: Double(min(model.step, 6)), total: 6)
            HStack {
                Text("\(min(model.step, 6))/6")
                    .font(.caption).monospacedDigit()
                Text(stepLabels[min(max(model.step - 1, 0), stepLabels.count - 1)])
                    .font(.caption).foregroundColor(.secondary)
                Spacer()
                Text(model.status)
                    .font(.caption)
                    .foregroundColor(model.status.contains("失败") ? .red : .secondary)
            }
        }
    }

    private var logBox: some View {
        ScrollViewReader { proxy in
            ScrollView {
                Text(model.log.isEmpty ? "（日志会显示在这里）" : model.log)
                    .font(.system(size: 11, design: .monospaced))
                    .textSelection(.enabled)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(6)
                    .id("logEnd")
            }
            .frame(height: 220)
            .background(Color(nsColor: .textBackgroundColor))
            .cornerRadius(6)
            .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color.gray.opacity(0.3)))
            .onChange(of: model.log) { _ in
                proxy.scrollTo("logEnd", anchor: .bottom)
            }
        }
    }

    private var buttonBar: some View {
        HStack(spacing: 10) {
            Button(model.running ? "安装中…" : "开始安装") { model.start() }
                .keyboardShortcut(.defaultAction)
                .disabled(model.running)
            Button("取消") { model.cancel() }
                .disabled(!model.running)
            Spacer()
            if let code = model.exitCode {
                Text(code == 0 ? "成功（退出码 0）" : "退出码 \(code)")
                    .font(.caption)
                    .foregroundColor(code == 0 ? .green : .red)
            }
            Button("复制日志") { model.copyLog() }
                .disabled(model.log.isEmpty)
        }
    }

    private var issueSheet: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("预检发现冲突").font(.headline)
            Text("下面这些项会失败或被跳过。继续可能留下半成品；建议先处理。")
                .font(.caption).foregroundColor(.secondary)
            ScrollView {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(model.issueLines, id: \.self) { line in
                        Text(line)
                            .font(.system(size: 12, design: .monospaced))
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
            }
            HStack {
                Spacer()
                Button("取消") { model.showIssues = false }
                Button("仍然开始") {
                    model.showIssues = false
                    model.launch()
                }
                .keyboardShortcut(.defaultAction)
            }
        }
        .padding(16)
        .frame(width: 660, height: 420)
    }
}

// MARK: - 入口

func runInstallerGUI() -> Int32 {
    let app = NSApplication.shared
    app.setActivationPolicy(.regular)

    // 仅便于无屏幕录制权限的自动验证（b-662）：设置 TOXLIB_GUI_SNAPSHOT=/x.png
    // 时把窗口内容渲染成 PNG 后退出；正常双击不设该变量，不生效。
    let environment = ProcessInfo.processInfo.environment
    if environment["TOXLIB_GUI_SNAPSHOT"] != nil {
        // cacheDisplay 不带窗口背景，固定浅色外观避免深色文字被压掉。
        app.appearance = NSAppearance(named: .aqua)
    }

    // 最小菜单：没有它 Cmd+Q 不生效。
    let mainMenu = NSMenu()
    let appItem = NSMenuItem()
    mainMenu.addItem(appItem)
    let appMenu = NSMenu()
    appItem.submenu = appMenu
    appMenu.addItem(withTitle: "退出 toxlib 安装向导",
                    action: #selector(NSApplication.terminate(_:)),
                    keyEquivalent: "q")
    app.mainMenu = mainMenu

    let model = InstallerWizardModel()
    let window = NSWindow(
        contentRect: NSRect(x: 0, y: 0, width: 980, height: 900),
        styleMask: [.titled, .closable, .miniaturizable, .resizable],
        backing: .buffered,
        defer: false
    )
    window.title = "toxlib 安装向导"
    window.contentView = NSHostingView(rootView: InstallerWizardView(model: model))
    window.center()
    window.makeKeyAndOrderFront(nil)
    app.activate(ignoringOtherApps: true)

    // cacheDisplay 不画窗口背景，固定用浅色外观避免深色文字被压掉。
    if let snapshot = environment["TOXLIB_GUI_SNAPSHOT"] {
        window.appearance = NSAppearance(named: .aqua)
        DispatchQueue.main.asyncAfter(deadline: .now() + 2.0) {
            if let view = window.contentView,
               let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) {
                view.cacheDisplay(in: view.bounds, to: bitmap)
                if let data = bitmap.representation(using: .png, properties: [:]) {
                    try? data.write(to: URL(fileURLWithPath: snapshot))
                }
            }
            if environment["TOXLIB_GUI_SNAPSHOT_EXIT"] == "1" {
                NSApplication.shared.terminate(nil)
            }
        }
    }

    app.run()
    return 0
}
#endif
