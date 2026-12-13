---
name: toxlib
description: 本机实验项目（项目 / 实验 / 化合物 / 试剂 / 板 / 记录 / run / 规则 / 检测项 / 插件 / 设置 / 外部命令 / 分析 / 环境暴露 / 急性 / qPCR / 更新）的客户端规程，唯一入口是 toxlib CLI。凡任务落在「读取或修改本机 toxlib 项目数据」范围内就用它——建项目、建实验、写设计组、按目的显隐设计与两层试剂引用、建板铺孔挂板改板、录实验记录与长表、导酶标仪读数、导 7 列 CSV / xlsx、修订记录、发布不可变 run、跑统计与剂量效应、跑急性 probit / LC50、解析 qPCR 仪器 .xls 算 ΔΔCt、登记环境暴露基准并换算、查化合物库 / 试剂 / 检测项 / 规则条文、装启停插件、改本机设置、检查更新。常见说法：建个项目、新建实验、把设计改成 5 个处理、这块板铺孔、板改名、导酶标仪数据、录一条记录、把这条记录关联到另一条、跑 t 检验 / ANOVA / 剂量效应、跑 LC50、算相对表达量、登记一条水样基准、查一下这个化合物、查 TG 202 怎么说、检查更新。不要绕开 CLI 直接改项目里的 JSON，也不要去调 GUI 的 HTTP 端点。相邻地盘不要抢：文献检索与入库走 paperflow、Office 文档编辑走 officecli、统计绘图流水线走 tox-figure。
allowed-tools: [Bash, Read, Glob, Grep, Write, Edit, AskUserQuestion]
---

# toxlib —— 本机实验项目的客户端规程

> **版本** v0.2.0（2026-12-08，b-786 把 0.4.0 / 0.5.0 的能力补进 Mac 说明书：
> 酶标仪读数导入、qPCR、probit / LC50、环境暴露基准、化合物 / 试剂 / 检测项 / 规则、
> 更新与重建应用；主文件仍只放地图）·
> **CLI** `toxlib`（版本以 `toxlib --version` 为准，不在这里钉死）·
> **权威机械细节** `toxlib <组> <动词> --help`、仓库 `README.md`、`docs/architecture/11_CLI契约.md`

---

## 一、什么时候用 / 不用

**判据**：用户要动的是**这台机器上 toxlib 项目里的数据**，还是别的东西。

| 用户这样说 | 走哪条 | 读哪篇 |
|:--|:--|:--|
| 「建个项目」「这项目里有什么」「改项目标题 / 目的 / 受试物」 | `project init` / `info` / `set` | `references/project.md` |
| 「查一下这个化合物」「把 PubChem 的化合物导进来」「这个 CAS / 分子量是多少」 | `compound …` | `references/library.md` |
| 「建一条试剂」「配母液」「稀释到 10 µM」「mg/L 换成 µM」「按板算要多少试剂」 | `reagent …` | `references/library.md` |
| 「有哪些检测项」「这个实验目的该测哪些指标」「TG 202 的原文怎么说」 | `assay …` / `rules …` | `references/library.md` |
| 「新建实验」「把设计改成 5 个处理」「哪些设计字段该填」「母液 / 工作液怎么挂」 | `experiment …` / `experiment design set` | `references/experiment.md` |
| 「建一块板」「铺孔」「板改名」「从实验里移出」「导 7 列 CSV」 | `plate …` | `references/plate.md` |
| 「录一条记录」「把这批长表录进去」「导 xlsx」「修订记录」「发布一次 run」「把这条记录关联到另一条」 | `record …` / `run record` | `references/records.md` |
| 「导酶标仪数据」「把仪器读数录成实验记录」 | `record import-instrument` | `references/records.md` |
| 「跑 qPCR」「仪器 .xls 跟板设计 join」「算 ΔΔCt / 相对表达量」「录 RNA / 配引物 / 算 Master Mix」 | `qpcr …` | `references/qpcr.md` |
| 「跑 t 检验 / ANOVA / 剂量效应」「出柱状图」「调外部命令」 | `analysis …` / `external run` | `references/analysis.md` |
| 「跑 LC50 / probit」「查急性设计合不合 TG 202」 | `analysis …` / `acute check` | `references/analysis.md` / `references/exposure-acute.md` |
| 「登记一条环境暴露基准」「按基准换算浓度」 | `exposure …` | `references/exposure-acute.md` |
| 「装插件」「启停插件」「调插件动作」 | `plugin …` | `references/plugin.md` |
| 「改本机设置」「备份保留几天」「换端口」 | `settings set` | `references/settings.md` |
| 「检查更新」「更新到新版」「重建应用」 | `update` | `references/settings.md` |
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
| 1 | **项目命令一律显式 `--project <项目根>`**（或先设 `TOXLIB_PROJECT`） | CLI **不读 GUI 上次打开的项目**，也不从 cwd 向上找 `study.toxproj`；没给就退 1 `E_PROJECT_NOT_FOUND`。不存在「默认项目」，先确认路径，别猜。`settings` / `plugin` / `update` / `external` 是本机级命令，不需要项目。 |
| 2 | **机器读一律 `--json`**，stdout 只有一个 `{ok,data,error,warnings}` 信封 | 人读格式会变，信封字段不会。用 `data`，别解析人类视图。 |
| 3 | **看退出码分支**：`0` 成功 / `1` 用户或参数错误 / `2` 环境错误（锁、IO、权限）/ `3` 降级或部分完成 | 仅 warning 不算失败仍退 0；降级由命令显式定义。`error.code` 稳定，`error.message` 不承诺稳定。 |
| 4 | **写命令先 `--dry-run`**：只校验、返回 `written:false` / `would_write` | **dry-run 也会取写锁**（写实现先拿锁再校验）。锁被别人占着时 dry-run 一样退 2，不代表命令写坏了。 |
| 5 | **不手改项目文件**；所有写操作走 CLI | 校验、锁、备份轮转、撤销快照都在这条路上。 |
| 6 | **撞锁不重试**：退 2 `E_PROJECT_LOCKED` 就是有人正在写 | 不要循环重试轰炸。`error.details` 里有持有者信息；改用只读命令，或等人关掉 GUI。 |

---

## 三、项目路径怎么拿（唯一允许的两种来源）

1. 用户明确给了项目目录 → 原样传 `--project`。
2. 环境里已有 `TOXLIB_PROJECT` → 可以不重复传（脚本里显式传更稳）。

两条都没有 → **停下来问用户**，不要从 cwd、最近项目、设置里猜。
项目根的特征是目录里有 `study.toxproj`；`project info --project <根> --json` 能先确认。

---

## 四、调用方式

Claude 的 Bash 是 **non-interactive shell**，不加载 shell 配置。两种入口任选：

```bash
# 已装 CLI shim（Mac 安装器装到 ~/.local/bin/toxlib；Windows 可 pip install -e .）
toxlib project info --project "$TOXLIB_PROJECT" --json

# 源码直跑（仓库根在 $HOME/toxlib；PYTHONPATH 指仓库根）
PYTHONPATH="$HOME/toxlib" python3 -m adapters.cli project info --project "$TOXLIB_PROJECT" --json
```

`TOXLIB_PROJECT` 是**占位符不是 shell 变量**——用前先 `echo "$TOXLIB_PROJECT"` 或
`Read` 一次环境，拿到字面值再拼命令。

**skill 与 CLI 一起交付**：本目录（`SKILL.md` + `references/`）由安装器**复制**到
一份可自定义的**共享源**（默认建议 `~/.toxlib/skill-source/toxlib`），再在用户勾选的
**项目级** `.claude/skills/toxlib` 建软链指向共享源；**不默认装到任何全局目录**。
项目级 skill 只在从该项目根或其子目录启动时加载；`~/.claude/skills/toxlib` 是显式
可选的全局项（Personal 会遮蔽 Project），不是默认值。探测判据、冲突三态与命令见同目录
`README.md` 的「安装与加载位置」。

---

## 五、按需读 references

| 场景 | 读这个 |
|:--|:--|
| 建项目 / 看项目信息 / **改项目字段** / 目录布局 | `references/project.md` |
| 化合物库 / 试剂（母液、稀释、换算）/ 检测项 / 规则条文 | `references/library.md` |
| 实验生命周期 / **设计写回** / **按目的显隐** / **两层试剂引用** | `references/experiment.md` |
| 板：建 / 铺孔 / 注释 / 改名 / 挂卸 / 7 列 CSV | `references/plate.md` |
| 实验记录（长表、照片、xlsx、修订、**仪器读数导入**）与不可变 run | `references/records.md` |
| 分析（统计 / 剂量效应 / **probit** / 导出）与外部命令 | `references/analysis.md` |
| qPCR：解析 / join / ΔΔCt / 三份 CSV / RNA / 引物 / Master Mix | `references/qpcr.md` |
| 环境暴露基准与换算 / 急性 TG 202 判据 | `references/exposure-acute.md` |
| 插件安装 / 启停 / 调动作 | `references/plugin.md` |
| 本机设置（端口、路径迁移、备份保留）/ **更新与重建应用** | `references/settings.md` |
| **报错、锁、R/drc、中文方框** | `references/troubleshooting.md` |

> 本 skill 不抄子命令参数——参数以 `toxlib <组> <动词> --help` 为准，抄了就会过期。
