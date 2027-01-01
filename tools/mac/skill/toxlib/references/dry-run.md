# `--dry-run` 支持矩阵（b-1598 实测口径）

`--dry-run` 是所有子命令都接受的通用选项，是**预览 / 确认能力**，不是所有写命令的强制前置
（硬规则 #4：写命令默认直接执行，正式命令自身会在写入前校验、失败零落盘；按需预览）。
以当前代码为准，命令按「支持 / 拒绝 / 只读 / 未实现」分四类：

## 1. 支持预览（只校验 / 计算，不写目标数据）

通常返回 `written:false` 或 `dry_run:true` + `would_write:[...]`（个别命令只给
`would_write` / `dry_run`）；`analysis run` / `reagent add` / `exposure convert` / `qpcr run` 的
dry-run 走只读会话，不建目录、不写 task-status。

| 命令 | dry-run 返回要点 |
|:--|:--|
| `project init` / `reset-sample` / `set` / `export` / `import` | `would_write` 或不落盘预览（导入给冲突计划） |
| `experiment init` / `experiment design set` / `design undo` / `add-plate` | `would_write` 或 `dry_run:true`；不写实验/设计 |
| `compound add` | `dry_run:true` + `would_write`；不写条目 |
| `reagent add` | `dry_run:true` / `written:false` / `would_write:[reagent, study.toxproj]` |
| `plate create` / `import` / `assign` / `notes` / `rename` / `detach` | `written:false` + `would_write`（或 `dry_run:true`） |
| `plate export seven-column` / `plate export svg` | 只回 `would_write`，不写 `--out` |
| `plate undo --mode undo\|redo` | 预览能否回退（`--mode record` 拒绝，见第 2 类） |
| `run record` | 校验 payload/输入后 `would_write:["runs/"]`，不发布 |
| `record add` / `record revise` | `written:false` + `would_write:["records/"]`（revise 同口径）；b-1692 F6 起 `--variables` / `--formulas` / `--tables` / `--exclusions` 同样校验（公式错 `E_FORMULA`）但不落盘；b-1715 F4 起有公式时与 `record preprocess` 同源求值（未知变量 / 除零 `E_FORMULA`），失败不落盘 |
| `record import-instrument` | 解析 + join + 计算预览，返回 `qc` 与完整 `warnings[]`，不写记录 |
| `qpcr rna add` | `written:false` + `would_write`，不写 RNA 记录 |
| `analysis run` | `dry_run:true` / `written:false` / `would_write:["analysis/<id>/"]`，不建目录、不写 task-status |
| `qpcr run` | `dry_run:true` / `written:false` / `would_write`（`--out` 四件产物 + `records/` + `assets/raw/<exp>/<xls>`）；仍做 `--out` 冲突（`E_OUTPUT_EXISTS`）与 `--exp`/实验存在性校验，不复制 raw、不写记录/产物（b-1655 F8） |
| `exposure convert` | `dry_run:true` / `written:false` / `would_write:["baselines/"]`（`--no-record` 时 `[]`），不落换算记录 |
| `feedback export` | 只回 `would_write`，不写 zip |
| `theme install` / `use` / `uninstall` | `dry_run:true` 或预览字段，不改主题/不写状态 |
| `settings set` | 预览合并结果，不写 `settings.json` |
| `ui open <view>` | `dry_run:true` / `written:false` / `would_dispatch`（含生效 `waitMs`），不 POST、不拉起界面（b-1611 / b-1618） |
| `ui close` | `dry_run:true` / `written:false` / `would_dispatch`（关闭 / 重开动作载荷 + 生效 `waitMs`）与 `draft_guard: enforce / bypass`（关闭类：未给 `--force` 预览会被草稿保护拦，给了为绕过），不 POST、不拉起界面（b-1657） |

## 2. 明确拒绝 `--dry-run`（退 1 `E_USAGE`，不静默写盘）

- `experiment rename`
- `plate unassign`
- `plate generate-group`
- `plate batch-alias`
- `plate sync-design`
- `plate undo --mode record`
- `reagent update`
- `solution publish`
- `compound archive`
- `analysis export`
- `analysis rerender`（b-1717 F1）：报 `E_USAGE`「analysis rerender 不支持 --dry-run」；无预览实现——替代：直接执行（不重算统计，写新 `analysis_id`，源目录不覆写），再用 `analysis show` 对比新旧结果
- `feedback submit`
- `feedback resolve`
- `record group create` / `rename` / `delete` / `assign` / `reorder`（b-1690）
- `asset add` / `asset folder create` / `rename` / `delete` / `assign` / `reorder` / `asset alias` / `asset remove`（b-1690）

## 3. 只读命令（`--dry-run` 无额外效果，本来就不写项目）

`project list` / `info`、`experiment list` / `show`、`compound list` / `show`、
`reagent list` / `show` / `solve` / `convert` / `dilute`、`plate list` / `show`、
`rules list` / `show`、`assay list` / `types`、`plugin list` / `registrations`、
`run list` / `show`、`trash list`、`analysis list` / `show` / `table` / `methods` /
`crosscheck-probit`、`solution list` / `solution show`（b-1688；`solution publish` 见第 2 类）、
`exposure baseline-list` / `baseline-show` / `records` /
`record` / `methods`、`record list` / `show` / `preprocess`、`record group list`（b-1690）、
`asset list`（b-1690）、`qpcr parse` / `join` /
`compute`（**带 `--exp` 会复制 raw 资产，见第 4 类**）、`qpcr prep rna` / `primer` /
`master-mix`、`qpcr rna list`、`acute check`、`feedback list`、`theme list` /
`current` / `validate`、`ui state`、`settings` 只读查看类。

## 4. 未实现 `--dry-run` 的写命令（会照常执行；勿以为加了就不写）

- `experiment trash` / `experiment restore`
- `exposure baseline-add` / `baseline-ref`
- `compound import`
- `plugin install` / `enable` / `disable` / `uninstall` / `action`（插件动作可写状态）
- `record export`（目标已存在且无 `--force` → `E_OUTPUT_EXISTS`）
- `trash purge`
- `ui screenshot`（`--out` 仍会写截图）
- `update`、`agent start` / `enable` / `disable` / `upgrade-all` / `plan`
- `external run`（会真的执行外部命令）
- `qpcr parse` / `join` / `compute` 在给 `--exp` 时仍会复制 raw 到 `assets/raw/<exp>/`
- `qpcr project`（仍会写 `--out` 三份 CSV）

> 锁口径：多数预览命令通过写会话取锁（锁被别人占着时 dry-run 也退 2 `E_PROJECT_LOCKED`）；
> `analysis run` / `reagent add` / `exposure convert` / `qpcr run` 的 dry-run 不取写锁、不建 `.toxlocal/`。
