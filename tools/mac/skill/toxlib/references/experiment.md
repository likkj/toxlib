# 实验（experiment）

实验属于一个项目；一个实验一个文件（`experiments/`），由 `study.toxproj` 索引。
板是独立对象，通过 `experiment add-plate` 建立引用。

## 命令

```bash
toxlib experiment init  --project P --exp EXP-1 --purpose chronic_toxicity --title "..." --json
toxlib experiment list  --project P --json
toxlib experiment show  --project P EXP-1 --json   # EXP_ID 是位置参数（没有 --id，传 --id 会 E_USAGE）
toxlib experiment rename --project P --exp EXP-1 --title "慢性 28 天" --json
toxlib experiment add-plate --project P --exp EXP-1 --plate plate-1 --json
```

- `--purpose`：`acute_toxicity` / `antioxidant_capacity` / `qpcr` / `other` / **`chronic_toxicity`**。
- `--type` 是**弃用**入口，会自动映射成 purpose + assays；新代码不要用。
- `--assays` 逗号分隔（如 `MDA,SOD`）；BCA 由目的派生。`chronic_toxicity` 不选指标。
- `--phase` 只对急性毒性有意义：`range_finding` / `definitive`，可空。
- `rename` 只改人读标题；`exp_id` 与文件名不变，同时更新项目索引。

## 设计写回（AI 全控的关键动词）

`design set` 与 GUI 设计编辑器**同一实现**（`server.design_write()`）：先过
`validation.validate_experiment()`，失败返回 `E_SCHEMA_INVALID` 与逐条 issues，不落盘；
成功写备份并记一条撤销快照。

### 方式 A：按处理数同步（现有组不够就补）

```bash
toxlib experiment design set --project P --exp EXP-1 \
  --treatnum 5 --bio 3 --tech 3 --json
```

保留已有组的 id / label / 剂量，只调整组数与重复数。

### 方式 B：完整组列表（推荐 AI 用）

```bash
toxlib experiment design set --project P --exp EXP-1 --value '{
  "groups": [
    {"id": "C",  "label": "对照",   "role": "control", "dose": null, "dose_unit": null},
    {"id": "T1", "label": "低剂量", "role": "test",    "dose": 1,    "dose_unit": "mg/L"},
    {"id": "T2", "label": "高剂量", "role": "test",    "dose": 10,   "dose_unit": "mg/L"}
  ],
  "biological": 3,
  "technical": 3,
  "period": "subchronic_28d",
  "dosing_frequency": "每日一次",
  "observation_timepoints": [0, 7, 14, 21, 28],
  "endpoints": [{"name": "SOD", "unit": "U/mg", "timepoints": [28]}]
}' --json
```

组字段（缺省有安全默认）：

| 字段 | 说明 |
|:--|:--|
| `id` | **必填**，组标识 |
| `label` | 显示名，缺省「组 N」 |
| `role` | `control` / `test`（默认 `test`） |
| `dose` / `dose_unit` | 剂量数字 / 单位；对照留空 |
| `animals_per_group` | 组内动物数；旧字段 `n` 仍可读；缺省取生物学重复数 |
| `control_type` | `blank` / `solvent` 或留空 |
| `uses_vehicle` / `vehicle_concentration` | 溶剂对照用 |

约束：`--treatnum` 与 `groups` 同时给时必须等于组数；`groups` 不能为空；
`biological` / `technical` 必须是正整数。需要预览时可先 `--dry-run` 看 `issues` 与
`written:false`（不预览时直接执行，失败零落盘）。

### 撤销 / 重做

```bash
toxlib experiment design undo --project P --exp EXP-1 --mode undo --json
toxlib experiment design undo --project P --exp EXP-1 --mode redo --json
```

`--mode` 取 `undo` / `redo`（默认 `undo`）；`--dry-run` 只预览能否回退。撤销栈由
设置 `general.design_undo_limit`（1–10）控制保留层数。

## 按目的显隐

实验目的注册表（`experiment_types.REGISTRY`）声明每个目的**可编辑的设计字段**
（`design_fields`）与**必填子集**（`required_design_fields`，读取用
`experiment_types.design_fields_for()`）。CLI 写回不做显隐，但知道哪些键属于哪个目的，
能避免把不适用的字段硬塞进 payload：

| 目的 | 设计字段要点 | 必填 |
|:--|:--|:--|
| `acute_toxicity` | 通用组字段 + `route` / `phase` / `observation_hours` / `observation` / `exposure_mode` / `renewal_frequency` / `animals_per_unit` / `vehicle` / `acute_enabled_rules` / `control_type` / `uses_vehicle` / `vehicle_concentration` / `vehicle_unit` + `reagent_refs` | `groups` + `replicates` |
| `antioxidant_capacity` | 通用组字段 + `reagent_refs` | `groups` + `replicates` |
| `qpcr` | 同 `antioxidant_capacity` | `groups` + `replicates` |
| `other` | 通用组字段（最小集） | `groups` + `replicates` |
| `chronic_toxicity` | 通用组字段 + `route` + `reagent_refs` + `period` / `dosing_frequency` / `observation_timepoints` / `endpoints` / `duration_days` / `protocol` | `groups` + `replicates` |

- **慢性专用键**：`period`（闭集 `subchronic_28d` / `subchronic_90d` / `chronic`）、
  `dosing_frequency`（自由文本）、`observation_timepoints`（整数天列表）、
  `endpoints`（`[{name, unit, timepoints}]`，`name` 与记录 `series` 字字对齐）、
  `duration_days` / `protocol`。软件只存结构、不自动展开日程、不判合规。
- 这是**声明层 / GUI 显隐**：`design_write` 按固定键读 payload，未知顶层键被忽略；
  写回前仍走 `validate_experiment`，需要预览时用 `--dry-run` 看 `issues`。

## 两层试剂引用

设计可以引用试剂库里的瓶，分两层：

- **实验级** `reagent_refs`：母液（stock）通常挂这里；
- **组级** `groups[].reagent_refs`：工作液 / 试剂盒 / 缓冲液通常挂组级，
  用 `parent_id` 指向实验级母液。

```json
{
  "groups": [
    {"id": "C", "label": "对照", "role": "control",
     "reagent_refs": [{"id": "RG-2", "name": "MDA 工作液", "parent_id": "RG-1"}]}
  ],
  "reagent_refs": [
    {"id": "RG-1", "name": "MDA 母液", "target_conc": 10, "target_unit": "mM", "batch": "B01"}
  ],
  "biological": 3,
  "technical": 3
}
```

- 元素可以只给 `{"id": "RG-1"}`（先引用、后补快照），但 **`id` 必填**；其余字段
  （`name` / `target_conc` / `target_unit` / `solvent` / `batch`）是**引用时刻的快照**。
- 两层不是硬绑：契约层不禁止任何层放任何 `reagent_type`；`parent_id` 只在组级有意义。
- **缺键保留旧值，空数组清空**：没提交 `reagent_refs` 的编辑器不会抹掉另一个入口
  写过的引用。

## 回收站：删除 / 恢复

实验删除是**可撤销**的：`experiment trash` 把实验本体与勾选的关联项移进
`<项目根>/.toxlocal/trash/`，`experiment restore` 按 `trash_id` 放回原位。

```bash
# 删除（默认记撤销快照；--plates 指定要一并删除的板，逗号分隔或重复）
toxlib experiment trash --project P --exp EXP-1 --records all --runs --analysis --json
toxlib experiment trash --project P --exp EXP-1 --records current --plates plate-1,plate-2 --no-undo --json

# 恢复（位置参数：一个或多个 trash_id）
toxlib experiment restore --project P <trash_id> --json
toxlib experiment restore --project P <trash_id-1> <trash_id-2> --json
```

- `--plates` 给出时连同这些板一起移入回收站；`--records` **必填且带值**（`current` 只带当前版本 /
  `all` 带当前与历史版本 / `none` 不带记录）；`--runs` / `--analysis` / `--assets` 是勾选开关，
  分别带走 run、分析、附件。`--records --runs` 这种不给值的写法会触发 argparse `E_USAGE`。
- `experiment show` 的 `EXP_ID` 是位置参数（`--project P EXP-1`），没有 `--id` 选项。
- `--no-undo` 不记撤销快照（默认记）。
- 恢复时目标路径已被占用 → 该条进 `conflicts`，其余照常恢复，warning `W_TRASH_CONFLICT`。
- 回收站的**列表 / 永久清理**是顶层 `trash` 组，见 `references/project.md`。

## 常见坑

- 实验 id 与文件名不是一回事：用 `exp_id` 操作，文件位置由清单 `file` 字段决定。
- `add-plate` 只建引用；板文件仍在 `plates/`。
- 设计写回会做板-设计一致性检查，`data.plate_board_drift` 非空时是 warning，不是失败。
