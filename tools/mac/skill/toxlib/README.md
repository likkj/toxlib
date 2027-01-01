# toxlib skill —— toxlib CLI 的客户端规程

给 Claude runtime 按需加载的**作业规程**，不是终端用户文档。形状照 `paperflow-skill`：
主文件短、细节分篇、机械参数不抄。

## 三层分工

| 层 | 载体 | 装什么 |
|:--|:--|:--|
| **规程层**（本目录） | `SKILL.md` + `references/` | 何时用、走哪条、怎么判、什么时候停 |
| **机械层** | `toxlib` CLI（已装环境的 CLI / shim；开发态源码） | 全部实际读写：项目 / 实验 / 化合物 / 试剂 / 溶液 / 板 / 运行 / 规则 / 检测项 / 插件 / 设置 / 外部命令 / 分析 / 环境暴露 / 急性 / 慢性 / 记录 / qPCR / 更新 |
| **契约层** | `toxlib <组> <动词> --help`、仓库 `README.md`、`docs/architecture/11_CLI契约.md` | 子命令参数、信封字段、错误码、退出码 |

**三条边界**

1. `SKILL.md` 不抄子命令参数——参数以 `--help` 为准，抄了就会过期。
2. 项目数据只经 CLI 读写；规程不另造实现，也不直接调 GUI 端点。
3. 全局硬约束（不手改数据文件、写命令先确认、拿不准就问）以工作区 `CLAUDE.md` 为准，
   本目录只做摘要 + 指回去。

## 安装与加载位置

**默认不装到任何全局目录。** 这份 skill 只对「要操作 toxlib 项目的 agent」有意义，
不是全局常识。形态是**「共享源 + 项目级链接」**：

1. **本体**（`SKILL.md` + `references/`）由安装器**复制**到一份**共享源**目录；
   位置可自定义（`--skill-source-dir`，默认建议 `~/.toxlib/skill-source/toxlib`）。
   用复制而不是软链，是因为仓库可能被换版本，而项目里的链接不该跟着断。
2. 安装器**探测项目级 `.claude` 目录**（扫描根默认 `$HOME`，可改；判据见下），
   把候选列给用户勾选；勾中的项目建
   `<项目>/.claude/skills/toxlib` → 共享源的软链。
3. **全局 `~/.claude/skills` 只列出、默认不勾**（标注「所有项目都会加载」）。
   官方优先级 Personal > Project，家目录有同名 toxlib 会**遮蔽**项目级那份。

### Mac 安装器命令

```text
toxlib-installer install --project <项目根> [--project <项目根>]...
toxlib-installer --dry-run install --project <项目根>
toxlib-installer scan-projects --json        # 探测结果（GUI 也用它）
toxlib-installer preflight --project <项目根> # 只读预检，有 FAIL 退 1
toxlib-installer --skill-only install --project <项目根>  # 只补 skill（不写安装配置）
```

CLI **一律要求显式 `--project`**；不给就只装共享源、不建任何项目链接。
`--skill-target claude` 仍保留，表示**显式要全局链接**（不推荐）。
`--no-skill` 跳过共享源与所有链接。

### Windows 安装步骤

Windows 用打包的 exe 安装器（`toxlib-installer.exe`），显式指定项目根并让安装器顺手建 `.claude/skills/toxlib`：

```powershell
# 1) 安装 app / CLI（安装器会弹项目选择；这里显式给参数跳过交互）
toxlib-installer.exe --project "$env:USERPROFILE\projects\demo" --create-claude

# 2) 只想补 skill（只刷新共享源 + 项目链接；不下载、不写 installer.json）
toxlib-installer.exe --skill-only --project "$env:USERPROFILE\projects\demo" --create-claude

# 3) 已装环境直接跑 CLI（默认安装根 %LOCALAPPDATA%\toxlib，或你自定义的目录）
"$env:LOCALAPPDATA\toxlib\.venv\Scripts\toxlib.exe" --version
```

- `--skill-only`：只跑 skill 共享源刷新（加 `--project` / `--create-claude` 时一并建项目级链接），
  不下载 release、不写 `installer.json`、不碰 venv / 依赖；源取本地已有的
  `<安装根>\tools\mac\skill\toxlib`，不存在时报错退出非 0。与 `--no-skill` 互斥。
- `--create-claude`：目标项目没有 `.claude` 时允许创建 `.claude/skills`（默认只列出，不主动塞目录）。
- 安装器在 `%USERPROFILE%\.local\bin` 创建 `toxlib.cmd`（转调 `<安装根>\.venv\Scripts\toxlib.exe %*`）
  并把该目录幂等追加到用户 PATH；卸载器只移除内容指向本安装 / 带 shim 标记的 `toxlib.cmd`。
- 建链用目录联接（Junction），目标指向共享源副本：

  ```powershell
  New-Item -ItemType Junction -Path "$TARGET\.claude\skills\toxlib" -Target "<共享源>"
  ```

- **加载时机**：项目级 skill 只在**从该项目根或其子目录启动 Claude Code** 时加载；
  装完换到别处启动看不到，这不是装坏了。
- `.claude/skills` 同时被 Cursor 与 OpenCode 兼容读取，项目级装一次对这三家都生效。

### 项目级 `.claude` 怎么探测

扫描根（默认 `$HOME`）下，深度 2 内、名字不以 `.` 开头的目录：

- **项目根判据**：目录里有 `.git`、`study.toxproj`、`.claude` 任一；
- 已有 `.claude` 的 → 可直接勾选建链（`skills` 子目录缺了就补建）；
- 没有 `.claude` 的 → 默认只列出；**用户显式勾「新建」/ 加 `--create-claude`**
  才会创建 `.claude/skills`（不主动往项目里塞目录）。

其它 agent 的项目级目录（`.agents/skills`、`.codex/skills`、`.gemini/skills`、
`.cursor/skills`、`.opencode/skills`、`.continue/skills`）**只探测列出、不建链**；
本轮只实现 Claude。

### 安装根 Agent 主目录（四 provider，b-1310 / b-1390）

侧栏 Agent 默认 cwd 是软件安装根（b-1309）。安装器（Windows `step_skill` / Mac
`stepSkill`）与插件 ensure（`session/start`）会在安装根幂等创建/维护：

- `CLAUDE.md` 与 `AGENTS.md`：**两份都提供且内容相同**（b-1390）。读取矩阵（本机实测口径）：

  | provider | 读哪份指令文件 |
  |:--|:--|
  | Claude Code | 有 `CLAUDE.md` 读 `CLAUDE.md`，没有则读 `AGENTS.md`（`CLAUDE.md` 生效已实测；仅 `AGENTS.md` 时的动态加载未单独实跑〔未核〕） |
  | Codex | 只读 `AGENTS.md`（不读 `CLAUDE.md`） |
  | dsh | `CLAUDE.md` 与 `AGENTS.md` 都读，去重 |
  | Hermes | 优先 `AGENTS.md`，回退 `CLAUDE.md`（first match wins） |

- `.claude/settings.json`：最小结构 `permissions`（`defaultMode: bypassPermissions` +
  `allow` 全工具名；项目级忽略 defaultMode（实测），靠 allow 生效）与
  `env`（`TOXLIB_HOME` / `TOXLIB_INSTALL_DIR` 指向安装根；**不写 `TOXLIB_PROJECT`**，不写 PATH）；
- skill 挂载：`.claude/skills/toxlib`（Claude）与 `.agents/skills/toxlib`（Codex 与 dsh
  实测都读 `.agents/skills`）→ 共享源；Hermes 项目级也读 `.agents/skills`，但**仅当安装根在
  git 仓库内且已 `hermes skills trust`**；另在用户级 `<HERMES_HOME>/skills/toxlib`（默认
  `~/.hermes/skills/toxlib`，Windows `%LOCALAPPDATA%\hermes\skills\toxlib`）幂等挂一份
  （用户级 skill 始终加载、无需信任；Hermes 未安装时跳过）。共享源仍由本目录复制/更新机制维护。

哈希清单 `.claude/toxlib-agent-home.manifest.json` 记录上次自动生成的哈希与链接目标：
只有缺失或内容等于记录哈希才会创建/更新；用户手改过（哈希不符或无记录）一律不覆盖，
只在报告/状态（安装器日志 WARN / 插件 `GET state` 的 `agentHome`）标冲突。
不新建任何项目进度/记忆文件；`CLAUDE.md` 指引 agent 把项目进度/记忆写进项目现有数据。
`tools/pack_dist.py` 与 `tools/make_public_snapshot.py` 排除根 `CLAUDE.md` / `AGENTS.md` /
`.claude/` / `.agents/`；更新器不删除/覆盖这些路径。

### 同名冲突三态（安装器不覆盖）

| 目标状态 | 行为 |
|:--|:--|
| 不存在 | 建软链 → 共享源 |
| 是软链且指向同一共享源 | 「已就绪」，跳过 |
| 普通文件 / 目录 / 指向别处的软链 | **报错，不覆盖**，由用户先改名或删除 |

**家目录残留**：若 `~/.claude/skills/toxlib` 已存在，安装器打印 WARN——
Personal 级会遮蔽项目级，用户会以为「明明装了却不生效」。

### CLI 入口（与 skill 位置无关）

| 平台 | 已装用户入口 | 说明 |
|:--|:--|:--|
| Mac | `~/.local/bin/toxlib` | 安装器建的软链；**non-interactive Bash 不读 zshrc，直接用这个绝对路径** |
| Windows | `<安装根>\.venv\Scripts\toxlib.exe` 或 `~/.local/bin/toxlib.cmd` | 安装器把 `%USERPROFILE%\.local\bin` 追加到用户 PATH 并建 `toxlib.cmd` shim，新开终端后可直接 `toxlib` |
| 开发态 | `PYTHONPATH=<仓库根> python -m adapters.cli …` | 只用于开发调试；不是已装用户的首选入口（Windows 不再以 `pip install -e .` 作首选） |

skill 装不装、装给谁，都不影响 CLI 本身。

**更新会自动刷新 skill**：应用内更新 / `toxlib update` 成功后会同步共享源（刷新前旧目录备份到
`~/.toxlib/skill-source/.backup/`），新版本启动时再做一次幂等校验；项目级复制回退副本仅在内容
未被手改时刷新，冲突或软链 / junction 只 warning 不改。手工补刷见 `references/settings.md` 与
`references/troubleshooting.md`。

## 文件

| 文件 | 内容 |
|:--|:--|
| `SKILL.md` | 触发与边界、6 条硬规则、项目路径来源、调用方式、references 索引、parity 入口 |
| `references/project.md` | 项目建/查/改、**多项目列表**、**示例重置**、**项目包导出导入**、**回收站**、目录形状 |
| `references/experiment.md` | 实验生命周期、**五目的**、**设计写回**与约束、**撤销重做**、**慢性时点**、两层试剂引用、**删除/恢复** |
| `references/plate.md` | 板建/铺孔/注释/改名/卸挂、**移出/生成组/批量别名/同步设计/撤销**、7 列 CSV 与侧车 |
| `references/records.md` | record（长表、**时点/备注**、照片、xlsx、修订、**预处理**、**记录归类**、仪器读数导入）与不可变 run |
| `references/analysis.md` | 分析方法与参数、**方法清单**、**数据表**、**分组**、R+drc 剂量效应、probit 互校、external run |
| `references/qpcr.md` | 解析 / join / ΔΔCt / 三份 CSV / RNA / 引物 / Master Mix |
| `references/exposure-acute.md` | 环境暴露基准与换算、急性 TG 202 判据 |
| `references/library.md` | 化合物 / 试剂（含**编辑**）/ **溶液发布** / **素材库（上传、归类、别名、移出）** / 检测项 / 规则条文 |
| `references/plugin.md` | 安装/启停/**卸载**/**重启**/**注册表**/action、pending_restart、host_api_version |
| `references/settings.md` | 可写节、路径 copy 迁移、校验范围、**更新与重建应用** |
| `references/agent.md` | Agent 面板安装与依赖（`agent` 组 9 动词、四 provider 含 Hermes、`plan` 落盘 `confirmToken`、需人确认边界、错误码、GUI-only 能力） |
| `references/parity.md` | **UI 操作 ↔ CLI 对等矩阵**（6 列 6 状态；parity / partial / missing-cli / missing-skill / defer / exempt） |
| `references/troubleshooting.md` | 信封与退出码、锁、R/drc、中文方框、更新与回滚 |
| `references/dry-run.md` | `--dry-run` 支持矩阵：预览 / 明确拒绝 / 只读 / 未实现（按当前代码实测口径） |

## 维护

- 内容与 CLI 漂移时，跑静态审计：`python tools/skill_audit.py`（文本）或 `--json`。
  它只读 `build_parser` 与文件、不启 UI、不跑子进程；A1-A7 覆盖命令 / 参数 / 反向覆盖 /
  禁写项 / 符号 / parity 一致性 / 索引同步。退出码 0 全过、1 任一 FAIL、2 环境错。
- 改规程前先看 CLI `--help` 与 `11_CLI契约` 有没有更新；机械细节以那边为准。
- 新增 UI 操作或 CLI 子命令后，同步改 `references/parity.md`，否则 A6 会红。
- 本仓直接 `git commit`；**不钉版本号**（以 `toxlib --version` 为准）。
- 改动 `SKILL.md` / `README.md` / `references/` 后运行 `python tools/sync_skill_manifest.py --write`
  重写 `skill-manifest.json`（版本 + 逐文件 sha256）；`python tools/sync_skill_manifest.py` 默认校验。
- **不搬进来**：全局铁律、子命令参数表、实现细节。

## 姊妹

| 仓 | 关系 |
|:--|:--|
| `paperflow-skill` | 本 skill 的**形状先例**（frontmatter、主文件 + references、README 分工） |
| `tox-figure` / `toxfig` | 跨项目统计绘图流水线；toxlib 的内建分析只服务本项目记录 |
