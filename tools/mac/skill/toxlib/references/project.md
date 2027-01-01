# 项目（project）与项目回收站（trash）

一个 toxlib 项目 = 一个目录 + 根下的 `study.toxproj`。实验、板、记录、run、分析都
挂在这个根下；跨项目共享的东西（实体库、内置规则）不在这里。

## 命令

```bash
# 新建（DIR 是位置参数；--study-id 必填）。CLI 建完会把项目登记进多项目注册表
toxlib project init DIR --study-id STUDY-1 --title "某某研究" --purpose "一句话目的" --json

# 列出多项目注册表（<state_home>/projects.json；与 UI 的 /api/projects 同源）
toxlib project list --json
toxlib project list --project DIR --json     # 同时把 DIR 标成 active:true

# 重置随包示例项目（旧示例移进 <state_home>/trash/sample-<utc> 后重拷并登记）
toxlib project reset-sample --json
toxlib project reset-sample --dry-run --json

# 查看 / 修改
toxlib project info --project DIR --json
toxlib project set --project DIR --title "某某研究（修订）" --purpose "一句话目的" \
  --compound-name "受试物" --compound-entity CMP-1 \
  --ethics "2026-A-001" --site "某实验室" \
  --period-start 2026-12-01 --period-end 2026-12-31 \
  --background-json '{"problem":"...","objective":"...","hypothesis":"...","assessment_endpoints":"死亡率、MDA、SOD"}' \
  --json
```

`project init` 会在目录里写 `study.toxproj`、几个子目录和一份 `.gitignore`，并把项目
**登记到本机最近项目列表**（`project_registry.register_project()`）；`--dry-run` 不登记。
`project list` 只读注册表，注册表缺失按空列表处理；`active` 仅当 `--project` /
`TOXLIB_PROJECT` 指向该项时为真。`reset-sample` 只在示例已登记或目标目录已存在时执行
（`project_registry.reset_sample()`）。

### `project set` 的字段

| 参数 | 说明 |
|:--|:--|
| `--study-id` / `--title` / `--purpose` | 研究编号 / 标题 / 目的 |
| `--compound-name` / `--compound-entity` | 受试物名称 / 关联化合物库条目 id（传空串取消关联） |
| `--ethics` / `--site` | 伦理审批号 / 实验地点 |
| `--period-start` / `--period-end` | 研究周期，`YYYY-MM-DD` |
| `--background` / `--background-json` | 研究背景：自由文本，或结构化 JSON（`problem` / `objective` / `hypothesis` / `assessment_endpoints`）；**二选一** |
| `--rationale` / `--rationale-json` | 立足点，子项同 `background`；**二选一** |

- 结构化 JSON 的四个子项（`problem` / `objective` / `hypothesis` / `assessment_endpoints`）**均为字符串**
  （不是数组；如 `"assessment_endpoints":"死亡率、MDA、SOD"`），任一项传数组等非字符串会报
  `E_USAGE`（`background.<子项> 必须是字符串`）。`--rationale-json` 同规则、同子项。

- 一个字段都不给 → `E_USAGE`；写入前校验，失败 `E_SCHEMA_INVALID` 且不落盘。
- `--dry-run` 只返回 `changed` / `would_write`，不写 `study.toxproj`。
- 受试物没关联化合物库条目时给 warning `W_COMPOUND_UNLINKED`（不是失败）。

## 项目包：导出 / 导入

导出把可追溯的成员打包成 zip，导入把 zip 的成员合并进目标项目。两侧共用同一计划
函数（`package.preview_package()` / `package.plan_import()` / `package.commit_import()`），
**依赖闭包自动补齐**。

```bash
# 导出（--out 必需；--dry-run 只读预览，不写 zip）
toxlib project export --project P --out pkg.zip --json
toxlib project export --project P --out pkg.zip --include experiment,plate,record,analysis,asset --json
toxlib project export --project P --out pkg.zip --keys experiment:E1,plate:PL1 --exp E1 --no-assets --json
toxlib project export --project P --dry-run --json          # 成员 / 依赖 / 计数预览

# 导入（需要看冲突计划时先 dry-run；--exp-map 处理实验编号冲突）
toxlib project import --project TARGET --file pkg.zip --dry-run --json
toxlib project import --project TARGET --file pkg.zip --on-conflict rename --json
toxlib project import --project TARGET --file pkg.zip --select experiment:E1 --skip plate:PL9 \
  --exp-map E1=E1-COPY --json
```

- `--include` 取 `project_package.MEMBER_TYPES` 的子集（`experiment` / `plate` / `record` /
  `analysis` / `asset`）；`--keys` 精确到单个成员，优先于 `--include`。`--exp` 只导某实验。
- `--out` 目标已存在加 `--force`；`--dry-run` 不写 `--out`（只返回成员与依赖，见
  `package.preview_package()`）。
- 导入的 `--on-conflict` 取 `ask` / `skip` / `rename`；`--select` / `--skip` 是逗号分隔的
  成员键；`--exp-map SRC=NEW` 改实验编号。被依赖的成员会被自动勾选，不能单独取消。
- 想做「从示例整条复制」，用导出 + 导入两步即可（也可在 GUI 新建实验时「从示例开始」）。

## 项目回收站（trash）

`trash` 是**项目级回收站**（`experiment trash` 的去处），与 `project reset-sample` 用的
`<state_home>/trash/` 不是一层。

```bash
toxlib trash list  --project P --json                 # 列回收站条目
toxlib trash purge --project P <trash_id> --json      # 永久清理（见下方降级说明）
```

- `trash list` 只读，返回 `entries`（含 `trash_id`、种类、原路径、删除时间）。
- `trash purge` 需要把条目送**系统回收站**，但 CLI **不加载平台实现**，必定降级：
  条目仍留在项目回收站，命令退 **2** `E_TRASH_SYSTEM_UNAVAILABLE`。真清理请在 GUI
  「回收站」页勾选后点「删除所选」。恢复走 `experiment restore`（见 `references/experiment.md`）。

## 目录形状（读代码与排障时用）

```
<项目根>/
  study.toxproj            # 项目清单：study_id / 实验索引 / 版本
  experiments/             # 一实验一文件
  plates/                  # 板是独立对象，不跟着实验走
  library/                 # compounds/ reagents/ designs/ 项目层库
  assets/                  # 记录照片等附件
  runs/                    # 每次「运行」一个不可变目录
  records/                 # 实验记录（首次录记录时创建；可修订，只增不改）
  analysis/                # 分析产物（首次分析时创建）：analysis/<analysis_id>/
  .toxlocal/backups/       # 覆盖写之前的备份轮转
  .toxlocal/trash/         # 项目回收站（experiment trash 的去处）
```

- **板独立**：一块板可以挂到多个实验；从实验上移走（`plate detach`）不会删板文件。
- **run 不可变**：发布后不改；修订的是 `record`，不是 run。
- `assets/` 由 `record add --photo` 复制进来并记 sha256。

## 规则

- 项目路径只从 `--project` / `TOXLIB_PROJECT` 来；不存在默认项目。
- 不要手改 `study.toxproj` 或子目录 JSON——重建索引/校验都走 CLI。
- 项目目录可以放任何位置；运行数据不进代码仓。
