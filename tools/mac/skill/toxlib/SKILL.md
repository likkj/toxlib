---
name: toxlib
description: 本机实验项目（项目 / 实验 / 化合物 / 试剂 / 溶液 / 板 / 记录 / run / 规则 / 检测项 / 插件 / 设置 / 外部命令 / 分析 / 环境暴露 / 急性 / 慢性 / qPCR / 更新 / Agent 面板安装与依赖）的客户端规程，唯一入口是 toxlib CLI。凡任务落在「读取或修改本机 toxlib 项目数据」或「查 Agent 面板装了哪些 CLI / 装升级 / 开关 provider」范围内就用它——建项目与多项目管理、把随包示例重置成干净样例、导出/导入项目包（zip，可逐成员勾选）、建实验与设计组、五目的（急性/抗氧化/基因定量/其他/慢性）设计写回、慢性毒性的观察时点、按目的显隐设计与两层试剂引用、建板铺孔挂板改板与板级撤销、录实验记录与长表、记录派生预处理、导酶标仪读数、导 7 列 CSV / xlsx、修订记录、发布不可变 run、删除/恢复实验与回收站、跑统计与剂量效应、跑急性 probit / LC50、解析 qPCR 仪器 .xls 算 ΔΔCt、登记环境暴露基准并换算、查化合物库 / 试剂 / 检测项 / 规则条文、发布溶液产物、装启停卸载插件与查注册表、改本机设置、检查更新、探测本机 Node/npm/Claude/Codex/dsh/Hermes、生成安装计划与查看任务、开关 provider 显示。常见说法：建个项目、这个项目在哪、把示例重置一下、导出一个项目包、新建实验、把设计改成 5 个处理、慢性 28 天怎么记、这块板铺孔、生成组、板改名、导酶标仪数据、录一条记录、把这条记录关联到另一条、预处理公式、跑 t 检验 / ANOVA / 剂量效应、跑 LC50、算相对表达量、登记一条水样基准、查一下这个化合物、查急性 TG 202 判据、发布溶液、装个插件、插件注册表、检查更新、面板里 Claude/Codex/dsh/Hermes 装没装。不要绕开 CLI 直接改项目里的 JSON，也不要去调 GUI 的 HTTP 端点。相邻地盘不要抢：文献检索与入库走 paperflow、Office 文档编辑走 officecli、统计绘图流水线走 tox-figure。
allowed-tools: [Bash, Read, Glob, Grep, Write, Edit, AskUserQuestion]
---

# toxlib —— 本机实验项目的客户端规程

> **版本** 以 `toxlib --version` 为准，本文件不钉版本号（钉了就过期）·
> **CLI** `toxlib` · **权威机械细节** `toxlib <组> <动词> --help`、仓库 `README.md`、
> `docs/architecture/11_CLI契约.md` · **UI↔CLI 对等矩阵** `references/parity.md`

---

## 一、什么时候用 / 不用

**判据**：用户要动的是**这台机器上 toxlib 项目里的数据**，还是别的东西。

| 用户这样说 | 走哪条 | 读哪篇 |
|:--|:--|:--|
| 「建个项目」「这项目里有什么」「改项目标题 / 目的 / 受试物」 | `project init` / `info` / `set` | `references/project.md` |
| 「有哪些项目」「切到另一个项目」「把示例重置一下」 | `project list` / `reset-sample` | `references/project.md` |
| 「导出一个项目包」「把项目包导进来」「只挑几个成员」 | `project export` / `import` | `references/project.md` |
| 「删除实验」「回收站里有什么」「恢复实验」 | `experiment trash` / `trash list` / `experiment restore` | `references/project.md` / `references/experiment.md` |
| 「查一下这个化合物」「把 PubChem 的化合物导进来」「归档化合物」 | `compound …` | `references/library.md` |
| 「建一条试剂」「配母液」「稀释到 10 µM」「mg/L 换成 µM」「改一条试剂」 | `reagent …` | `references/library.md` |
| 「发布一份溶液产物」「列出 / 读回已发布的溶液产物」 | `solution publish` / `solution list` / `solution show` | `references/library.md` |
| 「上传素材 / 新建素材归类 / 改别名 / 移出素材库」 | `asset list` / `add` / `folder` / `alias` / `remove` | `references/library.md` |
| 「有哪些检测项」「这个实验目的该测哪些指标」 | `assay …` / `rules …` | `references/library.md` |
| 「这个急性设计合不合 TG 202 判据」「TG 202 怎么说」 | `acute check`（`acute check --project P --exp EXP-ID`） | `references/exposure-acute.md`（`rules list` 无 TG 202 条目，`rules show tg_202` 会 `E_USAGE`） |
| 「新建实验」「把设计改成 5 个处理」「慢性 28 天怎么配」「母液 / 工作液怎么挂」 | `experiment …` / `experiment design set` | `references/experiment.md` |
| 「撤销设计」「重做设计」 | `experiment design undo` | `references/experiment.md` |
| 「建一块板」「铺孔」「生成组」「批量别名」「同步设计」「板改名」「撤销板操作」「导 7 列 CSV / SVG」 | `plate …` | `references/plate.md` |
| 「录一条记录」「录 LC50」「慢性第 28 天记一条」「把这批长表录进去」「导 xlsx」「修订记录」 | `record add` / `list` / `revise`（`record list` 必填 `--exp <id>|all`，缺了会吃 argparse `E_USAGE` 且无 hint） | `references/records.md` |
| 「建记录归类」「把记录归入 / 移出归类」「归类改名 / 删除 / 排序」 | `record group list` / `create` / `rename` / `delete` / `assign` / `reorder` | `references/records.md` |
| 「预处理 / 公式校验 / 派生预览」 | `record preprocess` | `references/records.md` |
| 「导酶标仪数据」「把仪器读数录成实验记录」 | `record import-instrument` | `references/records.md` |
| 「发布一次 run」「这条记录关联到另一条」「看 run 产物 / 计划产物」 | `run record` / `run show`（`--outputs` / `--output` / `--plan`）/ `record --record-ref` | `references/records.md` |
| 「跑 qPCR」「仪器 .xls 跟板设计 join」「算 ΔΔCt / 相对表达量」「录 RNA / 配引物 / 算 Master Mix」 | `qpcr …` | `references/qpcr.md` |
| 「跑 t 检验 / ANOVA / 剂量效应」「按组×时点分组」「传分析参数」「重绘分析图参数 / 自动图」 | `analysis run` / `analysis rerender` | `references/analysis.md` |
| 「有哪些分析方法」「把记录投成数据表」「导出分析数据表 / 图（xlsx / prism / svg）」 | `analysis methods` / `analysis table` / `analysis export` | `references/analysis.md` |
| 「跑 LC50 / probit」「查急性设计合不合 TG 202」 | `analysis crosscheck-probit` / `acute check` | `references/analysis.md` / `references/exposure-acute.md` |
| 「登记一条环境暴露基准」「按基准换算浓度」 | `exposure …` | `references/exposure-acute.md` |
| 「装插件」「启停插件」「卸载插件」「重启插件」「看注册表」「调插件动作」 | `plugin …` | `references/plugin.md` |
| 「看界面状态」「截一张界面图」「写前先看用户正在编辑的草稿」「把记录草稿字段写回当前打开的记录表单（只填不保存）」 | `ui state` / `ui screenshot` / `plugin action ui-inspector.draft.apply`（写记录 / 设计 / 板前先跑 `ui state --json` 看 `draft`；返回业务在 `data.front.state`，不是 `data.front`；**draft.apply 仅支持 records 表单**，project/design/analysis/board 的 `drafts.*` 只读，改数据走对应 CLI） | `references/plugin.md` / `references/parity.md` |
| 「在界面里打开某个视图 / 记录 / 分析结果 / 运行 / 板」「打开新建记录表单」「把工作台切到某标签」「没开界面就帮我把界面拉起来」 | `ui open <view>`（默认无界面自动拉起桌面 GUI；`--no-launch` 只报 `E_NO_WINDOW`；新建记录表单：`ui open records --key record:new --new`，同界面多开用 `record:new:<seq>`） | `references/plugin.md` |
| 「关掉当前 / 指定 / 某个视图的标签」「关闭其他 / 关闭右侧标签」「重新打开刚关掉的标签」 | `ui close`（`--tab` / `--current` / `--view`+`--key` / `--others` / `--right` / `--reopen`；GUI 关闭含未保存草稿的标签会弹确认弹窗：可保存的单标签给「保存并关闭 / 不保存关闭 / 取消」，不可保存或批量只给「不保存关闭 / 取消」；CLI 默认拒绝 `E_UNSAVED_DRAFT`，加 `--force` 按不保存关闭；`--dry-run` 只预览 `would_dispatch` 与 `draft_guard`） | `references/plugin.md` / `references/parity.md` |
| 「改本机设置」「备份保留几天」「换端口」 | `settings set`（白名单不含 `providers` / `ui` / `install`，写这些节静默无效） | `references/settings.md` |
| 「面板里 Claude/Codex/dsh/Hermes 装没装」「检查更新」「装/升级/修依赖」「看安装任务」「开关 provider 显示」 | `agent …`（probe / updates / plan / start / cancel / job / upgrade-all / enable / disable） | `references/agent.md` |
| 「提交反馈」「看反馈列表」「标记已解决」「导出反馈 zip」 | `feedback submit` / `list` / `resolve` / `export` | `references/settings.md` |
| 「检查更新」「更新到新版」「重建应用」 | `update` | `references/settings.md` |
| 「某个 UI 操作 CLI 能不能做」 | 查对等矩阵 | `references/parity.md` |
| 报错 / 读不懂错误码 / 卡在锁 / 图里中文方框 | —— | `references/troubleshooting.md` |

**归邻居，不要抢**：文献检索与入库 → `paperflow`；docx/xlsx/pptx 常规编辑 → `officecli`；
跨项目的统计绘图流水线 → `tox-figure`。toxlib 只管**本项目的数据与内建分析**。

**不要碰的地方**：GUI 的 HTTP/JSON 端点（`/api/…`）不是给 AI 的入口；项目里的
`study.toxproj`、实验/板/记录 JSON 也不要手改——CLI 与 GUI 走同一实现、同一把锁、
同一份备份，手改会绕过校验与撤销快照。

---

## 二、硬规则（每次都适用）

| # | 规则 | 为什么 / 怎么表现 |
|:--:|:--|:--|
| 1 | **项目命令一律显式 `--project <项目根>`**（或先设 `TOXLIB_PROJECT`） | CLI **不读 GUI 上次打开的项目**，也不从 cwd 向上找 `study.toxproj`；没给就退 1 `E_PROJECT_NOT_FOUND`。不存在「默认项目」，先确认路径，别猜。`project list` / `settings` / `plugin` / `update` / `external` / `ui` / `feedback` / `assay` / `rules` 是本机级命令，不需要项目；`project list` 给了 `--project` 只用来标 `active`。 |
| 2 | **机器读一律 `--json`**，stdout 只有一个 `{ok,data,error,warnings}` 信封 | 人读格式会变，信封字段不会。用 `data`，别解析人类视图。 |
| 3 | **看退出码分支**：`0` 成功 / `1` 用户或参数错误 / `2` 环境错误（锁、IO、权限）/ `3` 降级或部分完成 | 仅 warning 不算失败仍退 0；降级由命令显式定义。`error.code` 稳定，`error.message` 不承诺稳定。 |
| 4 | **写命令默认直接执行**（正式命令自身会在写入前校验，失败零落盘）；仅在以下情况先 `--dry-run`：(a) 需要先看预览再决策（将要写入的 outputs/inputs/冲突计划/would_dispatch/草稿保护）；(b) 覆盖已存在文件、批量、删除、导入迁移等低可逆操作前要用户确认；(c) 只想校验/试算而不产生任何写入；(d) 不确定是否会冲突（如 `--out` 已存在、`run --output` 与自动产物同名）想先看计划。 | 支持矩阵见 `references/dry-run.md`（按第 1/2/3/4 类列支持 / 拒绝 / 只读 / 未实现）。多数预览命令仍取写锁（锁被占时 dry-run 也退 2）；`analysis run` / `reagent add` / `exposure convert` 的 dry-run 走只读校验、不建目录不写 task-status。个别命令没有预览实现（如 `plate undo --mode record`、`experiment rename`、`plate unassign`）会**直接拒绝** `E_USAGE`，不静默写盘；还有少数写命令未实现 dry-run（矩阵里单列），不要以为加了 `--dry-run` 就不写。 |
| 5 | **不手改项目文件**；所有写操作走 CLI | 校验、锁、备份轮转、撤销快照都在这条路上。 |
| 6 | **撞锁不重试**：退 2 `E_PROJECT_LOCKED` 就是有人正在写 | 不要循环重试轰炸。`error.details` 里有持有者信息；改用只读命令，或等人关掉 GUI。 |
| 7 | **动手写记录 / 设计 / 板前先读 UI 状态**：`toxlib ui state --json` 看 `formOpen` / `editingId` / `draft`（及各视图 `drafts.*`） | 用户可能正在编辑表单，先按草稿内容继续（或提醒用户），别把表单当空白另建一条。b-1452 起可用 `toxlib plugin action ui-inspector.draft.apply` 只填**当前打开的 records 记录表单**（**仅 records**，其余视图的 `drafts.*` 只读；不保存、不落盘；标量含 `title` / `objective_text` 等 13 项，`purpose` 写回同一 `objective_text` 富文本；`base` 不等拒绝 `E_CONFLICT` 零部分修改；`photos` / `refs` / `antioxidant` 只读；`lc50` 不改 `columns`）。字段与错误码见 `references/plugin.md` 与 `references/records.md`。 |

**需人明确确认后才做**：安装 / 升级 / 改配置类动作（`toxlib agent start`、
`toxlib agent upgrade-all --execute`、`toxlib agent enable|disable`、`toxlib update`、带 `--force`
的命令、`toxlib plugin install` 等）先向用户说明并拿到明确同意，不要替用户拍板。只读查询
（`agent probe` / `updates` / `plan` / `job`）可直接跑，但 `agent plan` 会把待确认计划落盘
（含**明文 `confirmToken`**，TTL 900 秒），别泄露、别跨人复用，也别拿计划擅自 `start`。
`toxlib settings set` 改不了 Agent 面板 provider 配置（白名单只有 general / paths / server /
acute / update / network / dependencies；写 `providers` / `ui` / `install` / `systemPrompt`
被静默忽略仍返回 ok）。

---

## 三、项目路径怎么拿（唯一允许的两种来源）

1. 用户明确给了项目目录 → 原样传 `--project`。
2. 环境里已有 `TOXLIB_PROJECT` → 可以不重复传（脚本里显式传更稳）。

两条都没有 → **停下来问用户**，不要从 cwd、最近项目、设置里猜。
项目根的特征是目录里有 `study.toxproj`；`project info --project <根> --json` 能先确认。
不确定路径时，`project list --json` 只读列出已登记的项目。

---

## 四、调用方式

Claude 的 Bash 是 **non-interactive shell**，不加载 shell 配置；**不要假设 `toxlib` 已在 PATH 里**
（Mac 的 `~/.local/bin` 往往只在交互 shell 的配置里才进 PATH）。按平台用实际入口：

```bash
# Mac：安装器软链到 ~/.local/bin/toxlib（非交互直接用这个路径）
~/.local/bin/toxlib project info --project "$TOXLIB_PROJECT" --json

# Windows：先读 ~/.toxlib/installer.json 的 install_dir（可能是自定义路径，不一定是
# 默认 %LOCALAPPDATA%\toxlib），再拼 <install_dir>\.venv\Scripts\toxlib.exe；
# 不要假设 toxlib 在 PATH 里，也不要假设 %USERPROFILE%\.local\bin\toxlib.cmd 一定存在。
"<install_dir>\.venv\Scripts\toxlib.exe" project info --project "$TOXLIB_PROJECT" --json

# 开发态源码直跑（仓库根；仅开发用，不是已装用户入口）
PYTHONPATH="<仓库根>" python3 -m adapters.cli project info --project "$TOXLIB_PROJECT" --json
```

- **Windows 找 CLI 的顺序**：① `Read` / `cat` `~/.toxlib/installer.json` 取 `install_dir` →
  拼 `<install_dir>\.venv\Scripts\toxlib.exe`；② 若安装器确实建了 shim 且文件存在，才可用
  `%USERPROFILE%\.local\bin\toxlib.cmd`；③ 两者都不存在再用开发态源码直跑。部分旧实装没有
  shim，跳过原文件猜测可省掉 `command not found` / 路径不存在的往返。
- **Mac 找 CLI**：`~/.local/bin/toxlib` 软链（`installer.json` 的 `install_dir` 可定位源码根）；
  非交互 shell 的 PATH 通常不含 `~/.local/bin`，显式写路径。

`TOXLIB_PROJECT` 是**占位符不是 shell 变量**——用前先 `echo "$TOXLIB_PROJECT"` 或
`Read` 一次环境，拿到字面值再拼命令。

**skill 与 CLI 一起交付**：本目录（`SKILL.md` + `references/`）由安装器**复制**到
一份可自定义的**共享源**（默认建议 `~/.toxlib/skill-source/toxlib`），再在用户勾选的
**项目级** `.claude/skills/toxlib` 建软链指向共享源；**不默认装到任何全局目录**。
项目级 skill 只在从该项目根或其子目录启动时加载；`~/.claude/skills/toxlib` 是显式
可选的全局项（Personal 会遮蔽 Project），不是默认值。Windows / Mac 安装命令见同目录
`README.md` 的「安装与加载位置」。

**更新自动刷新**：应用内更新与 `toxlib update` 成功后会同步共享源（刷新前旧目录备份到
`skill-source/.backup/`），并在新版本启动时再做一次幂等校验；项目级复制回退副本仅在
内容未被手改时一并刷新，junction / 软链跟随共享源无需重链。详见 `references/settings.md`。

**安装根 Agent 主目录（b-1310 / b-1390）**：侧栏 Agent 默认 cwd = 软件安装根；安装器与插件
ensure 会在安装根维护 `CLAUDE.md`（`AGENTS.md` 内容相同，两份都保留）、`.claude/settings.json`
与 skill 挂载（Claude `.claude/skills/toxlib`；Codex / dsh `.agents/skills/toxlib`；Hermes
项目级 `.agents/skills/toxlib` 仅当安装根在 git 仓库内且已 `hermes skills trust`，另在用户级
`HERMES_HOME/skills/toxlib`（默认 `~/.hermes/skills/toxlib`）幂等挂一份）。settings 的 `env`
只写 `TOXLIB_HOME` / `TOXLIB_INSTALL_DIR`（不写 `TOXLIB_PROJECT`）；手改由哈希清单
`.claude/toxlib-agent-home.manifest.json` 保护不被覆盖。

**四个 provider（面板 / 会话客户端）**：`claude` / `codex` / `dsh` / `hermes`。Hermes（第四
provider）权限 ACL 三模式 `default` / `accept_edits` / `dont_ask` + `yolo`（yolo 经子进程环境
`HERMES_YOLO_MODE=1` 生效，运行中不可切）、**不支持 effort**、附件支持图片（png/jpg/jpeg）与
文本（txt/md/csv），pdf/xlsx 返回 `E_ATTACHMENT_UNSUPPORTED`。

**Agent 面板安装与依赖（`toxlib agent` 组）**：管 Node / npm / Claude / Codex / dsh / Hermes /
CC Switch 的探测、更新检查、安装计划与任务、provider 显示开关；动词 `probe` / `updates` /
`plan` / `start` / `cancel` / `job` / `upgrade-all` / `enable` / `disable`。
**版本守卫**：已装的当前发布版可能还没有 `agent` 组（下一发布版起才有）——先跑
`toxlib --version` 与 `toxlib --help` 确认命令树里有 `agent` 组；没有就别用这组命令（未知组
报 `E_USAGE`），让用户更新 toxlib 或走 GUI。细节见 `references/agent.md`。

---

## 五、按需读 references

| 场景 | 读这个 |
|:--|:--|
| 建项目 / 看项目 / **多项目列表** / **示例重置** / **项目包导出导入** / **回收站** / 目录布局 | `references/project.md` |
| 化合物库 / 试剂（母液、稀释、换算、编辑）/ 溶液发布 / 素材库（上传、归类、别名、移出）/ 检测项 / 规则条文 | `references/library.md` |
| 实验生命周期 / **五目的** / **设计写回** / **撤销重做** / **慢性时点** / **两层试剂引用** / **删除恢复** | `references/experiment.md` |
| 板：建 / 铺孔 / **移出** / **生成组** / **批量别名** / **同步设计** / **撤销** / 注释 / 改名 / 卸挂 / 7 列 CSV | `references/plate.md` |
| 实验记录（长表、**时点**、备注、照片、xlsx、修订、**预处理**、**记录归类**、仪器读数导入）与不可变 run | `references/records.md` |
| 分析（统计 / **分组** / **参数** / **方法清单** / **数据表** / 剂量效应 / **probit** / 导出）与外部命令 | `references/analysis.md` |
| 选统计方法与图型（**先图后方法**）：读 `analysis_choice_index` → 数据形状×目标选 1–2 张卡 → 先读图表卡、再读方法卡 → `toxlib analysis run --method <key>`（无 key 族 `in_toxlib=false`） | `references/analysis.md` |
| qPCR：解析 / join / ΔΔCt / 三份 CSV / RNA / 引物 / Master Mix | `references/qpcr.md` |
| 环境暴露基准与换算 / 急性 TG 202 判据 | `references/exposure-acute.md` |
| 插件安装 / 启停 / **卸载** / **重启** / **注册表** / 调动作 / **UI 状态读取与截图** | `references/plugin.md` |
| 本机设置（端口、路径迁移、备份保留）/ 本机反馈（提交 / 列表 / 解决 / 导出）/ **更新与重建应用** | `references/settings.md` |
| **Agent 面板安装与依赖**（`agent` 组 9 动词 / 四 provider 含 Hermes / 计划 confirmToken / 需人确认边界 / 错误码） | `references/agent.md` |
| **UI 操作 ↔ CLI 对等矩阵**（6 状态、豁免与 defer 理由；含 `ui state` / `ui screenshot` / `ui open` / `ui close`） | `references/parity.md` |
| **报错、锁、R/drc、中文方框** | `references/troubleshooting.md` |

> 本 skill 不抄子命令参数——参数以 `toxlib <组> <动词> --help` 为准，抄了就会过期。
> 内容与 CLI 漂移时跑 `python tools/skill_audit.py` 自查。
