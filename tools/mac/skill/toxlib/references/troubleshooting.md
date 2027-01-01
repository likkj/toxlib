# 排障（troubleshooting）

## 先读信封，再猜原因

```bash
toxlib <命令> ... --json
```

stdout 只有一个对象：

```json
{"ok": false, "data": null, "error": {"code": "E_...", "message": "...", "hint": "...", "details": {}}, "warnings": []}
```

- `error.code` **稳定**，按它分支；`message` 只给人看，不承诺措辞。
- `error.hint` 是下一步；`error.details` 是字段级信息（`holder` / `issues` / `registered` / `wells`…）。
- 不要拿人类视图排版做判断。

## 退出码

| 码 | 含义 | 典型 |
|---:|---|---|
| 0 | 成功（可能有 warnings） | 正常 |
| 1 | 用户 / 参数 / 内容错误 | `E_USAGE`、`E_SCHEMA_INVALID`、`E_PROJECT_NOT_FOUND` |
| 2 | 环境错误：锁、IO、权限 | `E_PROJECT_LOCKED`、`E_IO` |
| 3 | 降级 / 部分完成 | `plate assign --on-conflict skip` 跳过了孔 |

「警告多」不等于失败；降级由命令显式定义。

## 高频错误码

| code | 怎么办 |
|:--|:--|
| `E_PROJECT_NOT_FOUND` | 没给 `--project` 或路径不对（必须有 `study.toxproj`）。显式给路径；不要从 cwd 猜 |
| `E_USAGE` | 未知动词 / 缺必填 / 互斥旗标。`toxlib <组> <动词> --help` |
| `E_SCHEMA_INVALID` | JSON 不合法或字段不合法；看 `details.issues`，可用 `--dry-run` 试校验 |
| `E_PROJECT_LOCKED` | **有别的进程在写**。看 `details.holder`；不要重试轰炸；改用只读命令或等人关 GUI。`--dry-run` 也会撞锁 |
| `E_IO` | 权限 / 磁盘满 / rename 失败；退 2 |
| `E_OUTPUT_EXISTS` | `--out` 目标已存在；确认后加 `--force` |
| `E_EXP_NOT_FOUND` / `E_PLATE_NOT_FOUND` | id 写错；先 `experiment list` / `plate list` |
| `E_GROUP_OVERLAP` | 目标孔已被占；看 `details.wells/groups`，或 `plate assign --on-conflict skip/overwrite` |
| `E_STALE_REVISION` | `record revise` 的目标不是当前版本；先 `record show` 拿当前 id 再修订 |
| `E_RUN_IMMUTABLE` | run 发布后不能改；要改结果发新 run 或修订 record |
| `E_NOT_FOUND`（plugin action） | 动作 id 未注册；看 `details.registered` |
| `E_JOB_NOT_FOUND` | `agent job` / `agent cancel` 的 `--job-id` 不存在；用 `agent start` / `agent upgrade-all` 返回的 jobId |
| `E_PLAN_EXPIRED` | `agent start` 的计划不存在 / 已消费 / 过期（TTL 900 秒）；重新 `agent plan` |
| `E_CONFIRM_INVALID` | `agent start` 的 `--confirm-token` 与计划不匹配；重新 `agent plan` 取新的 planId + confirmToken |
| `E_INSTALL_BUSY` | 已有安装 / 升级任务在跑（单任务互斥）；先 `agent job` 看状态，必要时 `agent cancel` |
| `E_HERMES_NOT_FOUND` | 未检测到 Hermes（Hermes 更新计划 blocked / `agent start`）；按面板官网入口安装后再试，不自动安装 |

## 锁（E_PROJECT_LOCKED）

- **写命令**（含 `record add/revise`、`design set`、`plate assign` 等）先取写锁。
- **`--dry-run` 也取写锁**：它要读-校验-报告，锁被占照样退 2；例外是 `analysis run` /
  `reagent add` / `exposure convert` 的 dry-run 走只读会话不取写锁。完整支持矩阵见
  `references/dry-run.md`。
- 锁信息在 `error.details.holder`（哪个进程 / 主机 / 时间）。先确认是不是自己之前的
  GUI 或后台进程；对方释放后重跑即可。**不要写重试循环**。
- 只读命令（`list` / `show` / `info` / `export`）不取写锁，可用来继续调查。

## Agent 面板 / `toxlib agent`（b-1391）

- `toxlib agent` 报 `E_USAGE: argument group: invalid choice: 'agent'`：已装 toxlib 版本旧，
  还没有 `agent` 组。先 `toxlib --version` / `toxlib --help` 确认；别继续试，也别改去调 GUI
  的 `/api/...` 端点——让用户 `toxlib update` 或升级到带 `agent` 组的版本，或走 GUI。
- `toxlib settings set` 写 `providers` / `ui` / `install` / `systemPrompt` **静默无效**
  （返回 ok 但值被忽略）：白名单只有 general / paths / server / acute / update / network /
  dependencies。provider 配置（模型 / 权限 / env / 默认模型等）目前只能走 GUI 设置页，或让
  用户按复制提示词路径操作。
- `agent plan` 过期 / 被消费：TTL 900 秒，过期后 `agent start` 报 `E_PLAN_EXPIRED` → 重新
  plan；计划落盘 `plugin_state_dir('agent-panel')/plans/<planId>.json`，含明文 `confirmToken`，
  别泄露、别跨人复用、别不经用户同意就 start。
- `agent updates` 缓存 300 秒，缓存过期可能联网（`--refresh` 强制重查）；`targets.hermes`
  只读不联网（`updateCheck: "unknown"`、无 `latestVersion`），不是失败。
- `agent start` 与 `agent upgrade-all --execute` 是**同步执行到终态**（CLI 进程退出会杀后台
  线程），跑得久是正常，不要当卡死反复重试。
- `agent plan --target hermes --action install` → `E_USAGE`：Hermes 只支持 update 计划；
  未安装时计划 `blocked: true` + `blockedCode: "E_HERMES_NOT_FOUND"`，`manual.url` 为官网。

## R 与目标 R 包（剂量效应 + 混合模型）

表现与处理：

| 现象 | 含义 | 处理 |
|:--|:--|:--|
| `E_ANALYSIS_UNAVAILABLE`，消息「未找到 Rscript」 | 这台机器没装 R 或 PATH / 候选路径都找不到 | 装 R（macOS：`brew install r`；或官方 pkg）；或设 `TOXLIB_RSCRIPT` / `TOXLIB_R_HOME` |
| `E_ANALYSIS_UNAVAILABLE`，消息「找到 Rscript（…）但 drc 不可用」 | R 在，但这个 R 的 library 里没有 drc | 给这个 R 装 drc（见安装文档 R 段），或指到带 drc 的 R |
| `E_ANALYSIS_UNAVAILABLE`，消息「混合模型依赖不可用：缺少 R 包：…」 | R 在，但缺 `lme4` / `pbkrtest` / `lmerTest` / `emmeans` 之一 | 重跑安装器或更新器（b-1140 更新后自动补装缺失目标包）；或按下文自查命令确认缺哪个 |
| `E_ANALYSIS_FAILED` | R 起来了、drc 也在，但**分析本身**失败（输入 / 拟合 / 输出） | 看 `details` 与 R stderr；先检查长表（≥4 个有限浓度点、模型合法） |

目标 R 包（b-1140）：`drc`（剂量效应）+ `lme4` / `pbkrtest` / `lmerTest` / `emmeans`（混合模型栈）。
更新器（updater）在更新成功后会逐包检测，只对缺失包跑 `install.packages` 补装到既有
`r_portable/library`（只增不改；失败只记 warning）。

自查命令（注意 R 4.6 里 `cat(packageVersion("drc"))` 会报错，要套 `as.character`）：

```bash
Rscript --vanilla -e 'for (p in c("drc","lme4","pbkrtest","lmerTest","emmeans")) { ok <- suppressWarnings(suppressPackageStartupMessages(requireNamespace(p, quietly=TRUE))); cat(p, if (ok) as.character(packageVersion(p)) else "missing", "\n") }'
```

macOS 私有 library 形态：`<状态根>/r_portable/bin/Rscript` 是一个 sh shim（导出
`R_LIBS=<状态根>/r_portable/library` 后 exec 真 Rscript）。**可执行位丢了**
`locate_rscript` 会直接判不可用——`chmod +x` 后重试。

## 图里中文是方框

症状：终端/日志出现 `Glyph 25968 (\N{...}) missing from font(s) DejaVu Sans.`，
SVG 里中文是方框。

- 内建字体栈已含 Windows（微软雅黑 / 黑体）与 macOS（苹方 / 冬青黑体），
  正常安装的系统都能命中。
- 自查：

  ```bash
  python3 -c "from matplotlib import font_manager as f; print(f.findfont(f.FontProperties(family=['PingFang SC','Hiragino Sans GB','Microsoft YaHei']), fallback_to_default=False))"
  ```

- 全都不命中 → 装一个中文字体（或把已装字体名加进字体栈），不要忽略 warning。
- 剂量效应图由 R 的 `svg()` 画（cairo 转 path），不受 matplotlib 字体影响。

## 怎么更新 toxlib（b-663）

更新内置在主体 app 里，只有一份 Python 实现（`adapters/updater.py`）。

| 入口 | 用法 |
|:--|:--|
| GUI | `Toxlib.app` → 设置 → 关于 → 「检查更新」→「立即更新」 |
| CLI | `toxlib update`（有新版就更新）；`toxlib update --check-only` 只查版 |
| 换源 | `toxlib update --source URL`（默认读 `~/.toxlib/installer.json`） |

- **更新会重启才生效**：更新完成后退出并重新打开 `Toxlib.app`。
- **就地覆写、不保留旧版整目录、不重建 `.venv`**：更新只把新版本源码集覆写进
  `<install-dir>`，所有更新目录都在安装根内 `<install-dir>/.toxlib-update/`：
  - `staging/<版本>/`：准备阶段解包 + 校验清单，应用成功后清掉；
  - `backup/<stamp>/`：应用前备份的受影响旧文件与 `manifest.json`（`files` 列出相对路径
    与 `existed`）；应用成功后清掉，失败（含回滚失败）时保留供排查与手工恢复；
  - `rollback/`：成功后保留的上一版压缩包（zip）一份，供手动回滚（首个迁移版本或缓存已清
    时无旧包、不报错）；
  - `applied-manifest.json`：上次成功应用的文件集清单（应用失败时回滚到旧内容）。
- **更新失败会自动回滚**到旧版，报 `E_UPDATE_INSTALL`。只有回滚也失败才报
  `E_UPDATE_ROLLBACK`（`details.backup_dir` 指向保留的备份目录）——此时按
  `<install-dir>/.toxlib-update/backup/<stamp>/manifest.json` 的 `files` 手工恢复：
  `existed=true` 的从 `backup/<stamp>/<相对路径>` 拷回 `<install-dir>/<相对路径>`，
  `existed=false` 的新增文件删掉；`manifest.json` 的 `rollback_errors` 列出未恢复项。
- **手动回到上一版**：把 `<install-dir>/.toxlib-update/rollback/` 里的上一版 zip 解包，
  将包内源码文件覆写回 `<install-dir>`（`.venv` / `.python` / `r_portable` 等运行时不动；
  更新成功后只向 `r_portable/library` 补装缺失的 R 目标包，失败不拖垮更新）。
- **skill 自动刷新与冲突处理**：更新提交后会把新版 `tools/mac/skill/toxlib` 同步到共享源
  （默认 `~/.toxlib/skill-source/toxlib`），刷新前旧目录备份到
  `~/.toxlib/skill-source/.backup/toxlib-<时间戳>/`；新版本启动时（UI / CLI）再幂等校验一次。
  共享源是软链 / junction 或缺 `SKILL.md` 时只 warning 不改；项目级复制回退副本只有在内容
  仍等于刷新前共享源时才覆盖，手改过的副本保留并 warning。junction / 软链无需重链。
  需要手工补刷时（不下载、不写 `installer.json`）：Windows 跑 `toxlib-installer.exe --skill-only`
  （可加 `--project` / `--create-claude`），Mac 跑 `toxlib-installer --skill-only install`；
  源取本地已装目录的 `tools/mac/skill/toxlib`，不存在会报错退出。

- 安装器的 `update` 子命令已停用（只打印提示）；它仍负责首次安装 / doctor / uninstall。

与更新相关的错误码：

| code | 怎么办 |
|:--|:--|
| `E_UPDATE_MANIFEST` | 取不到 `versions.json`：检查网络与 `--source` |
| `E_UPDATE_ASSET` | 清单没有本平台资产：联系发布者 |
| `E_UPDATE_DOWNLOAD` | 下载失败：检查网络后重试 |
| `E_UPDATE_CHECKSUM` | 包损坏：删除 `<状态根>/cache` 里同名文件后重试 |
| `E_UPDATE_ARCHIVE` | 安装包不是合法 tar / 含不安全路径 |
| `E_UPDATE_INSTALL` | 解包 / 覆写源码 / 增量装依赖失败，**已回滚**；看 `details` 后重试 |
| `E_UPDATE_ROLLBACK` | 回滚失败：按上面「更新失败会自动回滚」条手工恢复 |
| `E_UPDATE_NOT_INSTALLED` | 还没首次安装：先跑安装器 |

## 不要做的三件事

1. 不要手改项目里的 JSON 来「修数据」——会绕过校验、锁、备份与撤销快照。
2. 不要在锁冲突时循环重试；也不要删锁文件（可能删掉别人正在用的锁）。
3. 不要解析 `message` 文本做分支；用 `code` 与退出码。

## 任务状态文件（写命令自动生成，b-1185）

CLI 写命令（含 `analysis run`）会在项目内 `.toxlocal/task-status/` 下每任务写一份 JSON 状态
（running / done / failed、步骤与进度、来源 cli / ui、pid / host、时间），供界面实时展示任务进度。
它**不改变**命令的 stdout / `--json` 信封 / 退出码，写失败静默忽略（best-effort），`--dry-run` 不写。
该目录是本机私有状态，不要手改，可安全删除；读侧会把 pid 不存在或超过 5 分钟未更新的 running 任务
标为过期，并在该目录内清理超过 24 小时或超出最近 50 条的旧文件。

## 界面状态 / 截图命令报错（b-1187，ui-inspector 插件）

- `toxlib ui state` / `toxlib ui screenshot` 报 `E_PLUGIN`：`ui-inspector` 插件未启用或未加载；
  `toxlib plugin enable ui-inspector` 后重启界面 / 进程再试；内置 `live-follow` / `ui-inspector`
  默认启用，可在设置 → 插件停用。
- `ui state` 返回 `ok: true`、`window_count: 0`、`front: null`（退出码 0）不是报错：GUI 未开、窗口
  最小化 / 隐藏、刚启动还没到首次心跳（4s）或超过 15s TTL。先把窗口恢复可见并停留 >4s 再读，别反复
  试 `--window`。
- `ui state --window ID` 报 `E_WINDOW_NOT_FOUND`：该窗口未上报或已超过 15s TTL；保持界面打开稍等
  心跳（4s）或省略 `--window` 读当前 front（`focused && visible && updated_at` 最新）。
- `ui screenshot` 报 `E_OUTPUT_DIR_NOT_FOUND`：`--out` 的父目录必须已存在（工具不自动创建）；
  `E_BROWSER_UNAVAILABLE`：`--method render` 找不到 Chrome / Edge（设 `TOXLIB_BROWSER` 或用
  `--method window`；Mac 只认 `/Applications` 的 Chrome / Edge，只有 Safari 时这是预期失败）；
  `E_WINDOW_NOT_FOUND`：没有属于 toxlib 自身进程（python / pythonw / python3 / toxlib）、标题含
  `toxlib` 的可见非最小化窗口（最小化窗口会被跳过，先把窗口恢复可见；标题含 toxlib 的浏览器 / 编辑器
  不会入选）；`E_CAPTURE_DENIED`：桌面会话不足，或 Mac 未给 System Events 辅助功能 / 屏幕录制权限；
  `E_SCREENSHOT_FAILED`：其它失败（含 render 轮询超时未产出文件）。render 默认读设置端口 8765，不跟随
  启动参数 `--port`，实际端口不同时必须传 `--url <协议>://localhost:<实际端口>/`。草稿实际值与截图只落
  本地 / 显式 `--out`，不自动上传；Mac 上截图两路失败可预期，降级为只读 `ui state`。
