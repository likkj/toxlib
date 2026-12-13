// toxlib-fetcher（b-655，macOS）：用 Swift 编的 Mach-O 下载器。
//
// 为什么不用 shell 脚本 + curl：安装 / 更新流程里的可执行文件一律走 swiftc 编的
// Mach-O（脚本壳在 Sequoia 起会被 Launch Constraint / Gatekeeper 拿捏）。
// 只用系统自带的 Foundation / URLSession / CryptoKit，不引第三方依赖。
//
// 用法：
//   toxlib-fetcher --url URL --sha256 HEX --dest PATH [--timeout SECONDS]
//
// 行为：整包下载到内存 → 校验 sha256 → 原子写入 dest（已存在则覆盖）。
// 退出码：0 成功；2 参数错误；3 网络 / HTTP 错误；4 sha256 不匹配；5 写盘失败。

import CryptoKit
import Foundation

func fail(_ message: String, code: Int32) -> Never {
    FileHandle.standardError.write(("toxlib-fetcher: " + message + "\n").data(using: .utf8)!)
    exit(code)
}

let arguments = CommandLine.arguments
var options: [String: String] = [:]
var index = 1
while index < arguments.count {
    let flag = arguments[index]
    guard flag.hasPrefix("--"), index + 1 < arguments.count else {
        fail("参数格式错误：\(flag)（应为 --name value）", code: 2)
    }
    options[String(flag.dropFirst(2))] = arguments[index + 1]
    index += 2
}

guard let urlText = options["url"], let url = URL(string: urlText) else {
    fail("缺少合法的 --url", code: 2)
}
guard let expected = options["sha256"]?.lowercased(), expected.count == 64 else {
    fail("缺少 --sha256（64 位十六进制）", code: 2)
}
guard let destText = options["dest"], !destText.isEmpty else {
    fail("缺少 --dest", code: 2)
}
let timeout = Double(options["timeout"] ?? "120") ?? 120

let configuration = URLSessionConfiguration.ephemeral
configuration.timeoutIntervalForRequest = timeout
configuration.timeoutIntervalForResource = timeout * 2
let session = URLSession(configuration: configuration)

let semaphore = DispatchSemaphore(value: 0)
var downloaded: Data?
var downloadError: String?

let task = session.dataTask(with: url) { data, response, error in
    defer { semaphore.signal() }
    if let error = error {
        downloadError = "网络错误：\(error.localizedDescription)"
        return
    }
    guard let http = response as? HTTPURLResponse else {
        downloadError = "不是 HTTP 响应"
        return
    }
    guard http.statusCode == 200 else {
        downloadError = "HTTP \(http.statusCode)"
        return
    }
    guard let body = data else {
        downloadError = "响应为空"
        return
    }
    downloaded = body
}
task.resume()

if semaphore.wait(timeout: .now() + timeout * 2 + 30) == .timedOut {
    task.cancel()
    fail("下载超时（\(Int(timeout))s）", code: 3)
}

guard let body = downloaded else {
    fail(downloadError ?? "下载失败", code: 3)
}

let actual = SHA256.hash(data: body).map { String(format: "%02x", $0) }.joined()
guard actual == expected else {
    fail("sha256 不匹配：期望 \(expected)，实际 \(actual)", code: 4)
}

let destination = URL(fileURLWithPath: NSString(string: destText).expandingTildeInPath)
do {
    try body.write(to: destination, options: .atomic)
} catch {
    fail("写盘失败 \(destination.path)：\(error.localizedDescription)", code: 5)
}

FileHandle.standardOutput.write((destination.path + "\n").data(using: .utf8)!)
