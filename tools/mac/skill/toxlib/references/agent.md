# Agent 面板安装与依赖（`toxlib agent`）

> 面板 = 设置 → 插件 → Agent 面板 → **安装与依赖**页。CLI `agent` 组与面板走同一实现、
> 同一状态文件（`plugin_state_dir('agent-panel')`）；全部经 `agent-panel` 插件动作
> `agent-panel.env.*` 薄包装，**不起 HTTP、不直接 import 插件内部**。
> 机械参数以 `toxlib agent <动词> --help` 为准。

## 先过版本守卫

已装的当前发布版可能**还没有** `agent` 组（仓库工作树 / 下一发布版起才有）。先跑：

```bash
toxlib --version
toxlib --help       # 命令树里要能看到 agent 组
```

没有 `agent` 组 → `toxlib agent …` 会报 `E_USAGE`（invalid choice: 'agent'）；别硬用、别改去
调 GUI 的 `/api/...` 端点，改让用户 `toxlib update` / 升级到带 `agent` 组的版本，或走 GUI。

## 四个 provider

面板与会话客户端支持 `claude` / `codex` / `dsh` / `hermes`：

| provider | 要点 |
|:--|:--|
| `claude` / `codex` / `dsh` | 模型 / effort / 权限模式按各自客户端配置（默认权限 `yolo`） |
| `hermes`（第四 provider） | 权限 ACL 三模式 `default` / `accept_edits` / `dont_ask` + `yolo`；**yolo 仅经子进程环境 `HERMES_YOLO_MODE=1` 生效，运行中不可切换**；**不支持 effort**（`effortByModel` 非空被拒）；附件支持图片 png/jpg/jpeg + 文本 txt/md/csv，pdf/xlsx 返回 `E_ATTACHMENT_UNSUPPORTED` |

未核：Hermes 真实模型会话 / 审批往返 / 恢复回放 / 压缩、`HERMES_YOLO_MODE` 实机审批行为。

## 9 个动词

机器读一律加 `--json`（统一信封 `{ok,data,error,warnings}`）。`agent-panel` 插件未启用 /
未加载 → `E_PLUGIN`。

| 动词 | 用法 | 性质 |
|:--|:--|:--|
| `probe` | `toxlib agent probe [--no-fresh]` — 重新探测本机 Node / npm / Claude / Codex / dsh / Hermes / CC Switch；返回 `env` + 公开 `settings`（`--no-fresh` 允许短 TTL 缓存；不含 sessions / secrets） | 只读 |
| `updates` | `toxlib agent updates [--refresh]` — 检查更新；返回 `{schemaVersion, checkedAt, cached, targets, cacheTtlSeconds}`；缓存 TTL 300 秒，**缓存过期可能联网**（`--refresh` 强制忽略缓存重查）；`targets.hermes` 只读不联网（`installedVersion` 有值、`latestVersion: null`、`updateAvailable: false`、`updateCheck: "unknown"`） | 只读（可能联网） |
| `plan` | `toxlib agent plan --target <TARGET> [--action install\|update\|repair] [--source-id ID] [--version V]` — 生成安装 / 升级计划，返回 `InstallPlan`（`planId` / `confirmToken` / `blocked` / `blockedCode` / `steps` / `manual`）；**会把待确认计划落盘** `plugin_state_dir('agent-panel')/plans/<planId>.json`，含明文 `confirmToken`，TTL 900 秒，最多保留 32 个 | 只读预检 + 落盘状态 |
| `start` | `toxlib agent start --plan-id <ID> --confirm-token <TOKEN>` — 按计划二次确认并**同步执行到终态**（`background=false`，CLI 进程退出会杀后台线程）；返回 `{jobId, job}` | **写 / 需人确认** |
| `cancel` | `toxlib agent cancel --job-id <ID>` — 请求取消任务（进程内取消事件，跨进程取消未扩展）；返回 `{cancelled, jobId, job}` | **写 / 需人确认** |
| `job` | `toxlib agent job --job-id <ID>` — 查看任务状态；返回 `{job}` | 只读 |
| `upgrade-all` | `toxlib agent upgrade-all [--execute] [--refresh\|--no-refresh] [--target T]…` — 按依赖顺序（node → npm → dsh → claude → codex；Hermes 更新态 unknown 不自动纳入）为可升级目标生成计划；不带 `--execute` 只生成计划供核对，带 `--execute` 串行同步执行非 blocked 计划；返回 `{refreshedAt, targets, plans, execute, executed}` | 不带 `--execute` 只读生成计划；带 `--execute` **写 / 需人确认** |
| `enable` / `disable` | `toxlib agent enable <provider>` / `toxlib agent disable <provider>` — 开关 provider 显示（等价写 `providers.<provider>.enabled`）；`provider ∈ claude/codex/dsh/hermes`；返回 `{settings}` | **改配置 / 需人确认** |

### plan → start 流程

```bash
# 1) 生成计划（只读预检 + 落盘；记下 planId 与 confirmToken）
toxlib agent plan --target node --action update --json

# 2) 把 planId / 步骤 / 是否需要管理员等给用户看，拿到明确同意后再执行
toxlib agent start --plan-id <ID> --confirm-token <TOKEN> --json

# 3) 查任务 / 取消
toxlib agent job --job-id <ID> --json
toxlib agent cancel --job-id <ID> --json
```

- `plan` 的目标：`TARGET ∈ node/npm/dsh/claude/codex/hermes`；`--action` 缺省 `install`。
- **Hermes** 只支持 `--action update`：已安装生成 `hermes update --yes` 步骤；未安装计划
  `blocked: true`、`blockedCode: "E_HERMES_NOT_FOUND"`、`manual.url` 指向官网
  `Hermes-Setup.exe`（`--action install|repair` → `E_USAGE`）。不会静默自动安装。
- `confirmToken` 明文只在这份计划里；别贴进日志 / 别跨人复用 / 别替用户去 `start`。计划过期
  （TTL 900 秒）或已被消费 → `E_PLAN_EXPIRED`，重新 `plan`。

## 只读 vs 需人确认

| 动作 | 类别 | 做法 |
|:--|:--|:--|
| `agent probe` / `agent updates` / `agent plan` / `agent job` / `agent upgrade-all`（不带 `--execute`） | 只读 / 预检（`plan` 落盘状态文件、`updates` 缓存过期可能联网） | 可直接跑；结果给用户看，不擅自推进 |
| `agent start` / `agent upgrade-all --execute` / `agent enable` / `agent disable` | 安装 / 升级 / 改配置 | **先向用户说明并拿到明确同意** |

全局同口径：`toxlib update`、带 `--force` 的命令、`toxlib plugin install` 等也需先确认。

## 错误码

| code | 中文含义 / 怎么办 |
|:--|:--|
| `E_JOB_NOT_FOUND` | 任务 id 不存在（`agent job` / `agent cancel` 给了未知 `--job-id`）；用 `agent start` / `agent upgrade-all` 返回的 jobId，别猜 |
| `E_PLAN_EXPIRED` | 计划不存在、已被消费或超过 TTL 900 秒（`agent start`）；重新 `agent plan` |
| `E_CONFIRM_INVALID` | `confirmToken` 与计划不匹配（抄错 / 跨计划复用）；重新 `agent plan` 拿新的 planId + confirmToken 对 |
| `E_INSTALL_BUSY` | 已有安装 / 升级任务在跑（单任务互斥）；先 `agent job` 等它结束，必要时 `agent cancel` |
| `E_HERMES_NOT_FOUND` | 未检测到 Hermes，无法执行更新（blocked 计划 / `agent start` 或升级）；按面板官网入口安装 Hermes 后再试，不静默自动安装 |
| `E_PLUGIN` | `agent-panel` 插件未启用 / 未加载；启用插件或重启进程 |
| `E_USAGE` | 缺参 / 未知字段 / 不支持的目标或动作（如 `toxlib agent plan --target hermes --action install`）/ 未知命令组（版本旧） |
| 插件既有安装错误码 | 计划 `blockedCode` 或执行失败原样透传，按 `code` 分支不解析 `message` |

## 面板有而 CLI 无（或只能走 GUI）的能力

- **打开官网入口**（`open-external`：CC Switch / Hermes 下载页）、**来源候选**（`sources`）、
  **模型发现**（`models` / `GET models`，`provider ∈ claude/codex/dsh/hermes` 用各自客户端初始化列模型）与全部
  `session/*` 会话路由：**没有对应 CLI 子命令**；`agent probe` 也不含 sessions / secrets。
- **provider 配置**（模型可见性 / `defaultModel` / `permissionMode` / `cliPath` / `env` /
  界面页签顺序 `tabOrder` / 安装来源等）目前**没有 CLI 写入口**：只能走 GUI 设置页，或让用户按
  `GET state.copyPrompt` 的提示词路径在界面逐项配置。
- **不要用 `toxlib settings set` 改 Agent 面板配置**：白名单只有 general / paths / server /
  acute / update / network / dependencies；写 `providers` / `ui` / `install` /
  `systemPrompt` 会被**静默忽略且仍返回 ok**。
- Hermes 行在面板：未检测到 → 主操作「安装（打开官网）」；已安装 → 显示版本 + 「升级」
  （走 `hermes update --yes` 计划）。
- 安装计划 / 任务状态在数据根 `plugin-state/agent-panel/` 下（`plans/`、`settings.json`、
  `updates.json` 等）：是本机私有状态，不要手改。
