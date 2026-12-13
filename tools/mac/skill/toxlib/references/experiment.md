# 实验（experiment）

实验属于一个项目；一个实验一个文件（`experiments/`），由 `study.toxproj` 索引。
板是独立对象，通过 `experiment add-plate` 建立引用。

## 命令

```bash
toxlib experiment init  --project P --exp EXP-1 --purpose antioxidant_capacity --assays MDA,SOD --title "..." --json
toxlib experiment list  --project P --json
toxlib experiment show  --project P EXP-1 --json
toxlib experiment add-plate --project P --exp EXP-1 --plate plate-1 --json
```

- `--purpose`：`acute_toxicity` / `antioxidant_capacity` / `qpcr` / `other`。
- `--type` 是**弃用**入口，会自动映射成 purpose + assays；新代码不要用。
- `--assays` 逗号分隔（如 `MDA,SOD`）；BCA 由目的派生。
- `--phase` 只对急性毒性有意义：`range_finding` / `definitive`，可空。

## 设计写回（AI 全控的关键动词）

`design set` 与 GUI 设计编辑器**同一实现**：先过 `validate_experiment`，失败返回
`E_SCHEMA_INVALID` 与逐条 issues，不落盘；成功写备份并记一条撤销快照。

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
  "phase": "range_finding"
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

顶层还可给 `phase`、`observation_hours`、`animals_per_unit`、`exposure_mode`、
`renewal_frequency` 等设计字段（完整列表见 `toxlib experiment design set --help`）。

约束：`--treatnum` 与 `groups` 同时给时必须等于组数；`groups` 不能为空；
`biological` / `technical` 必须是正整数。**先 `--dry-run`** 看 `issues` 与
`written:false`，再真写。

## 按目的显隐（0.5.0）

实验目的注册表声明每个目的**可编辑的设计字段**（`design_fields`）与**必填子集**
（`required_design_fields`）。CLI 写回不做显隐，但知道哪些键属于哪个目的，能避免把
不适用的字段硬塞进 payload：

| 目的 | `design_fields` | 必填 |
|:--|:--|:--|
| `acute_toxicity` | 通用组字段 + `route` / `phase` / `observation_hours` / `observation` / `exposure_mode` / `renewal_frequency` / `animals_per_unit` / `vehicle` / `acute_enabled_rules` / `control_type` / `uses_vehicle` / `vehicle_concentration` / `vehicle_unit` | `groups` + `replicates` |
| `antioxidant_capacity` | 通用组字段（`groups` / `animals_per_group` / `role` / `dose` / `dose_unit` / `replicates`）+ `reagent_refs` | `groups` + `replicates` |
| `qpcr` | 同 `antioxidant_capacity` | `groups` + `replicates` |
| `other` | 通用组字段（最小集） | `groups` + `replicates` |

- 声明在 `core/design/experiment_types/__init__.py:199-257`，读取函数 `:356-363`；
  GUI 经 `/api/experiment-types` 拿到 `design_fields` / `required_design_fields`
  （`adapters/ui/server.py:1253-1254`）决定设计页显示哪些列。
- 这是**声明层 / GUI 显隐**，不是 CLI 的校验门：`design_write` 按固定键读 payload
  （`adapters/ui/server.py:4326-4369`），未知顶层键被忽略；给不属于该目的的字段不会报错，
  但 GUI 看不到。写回前仍走 `validate_experiment`，**先 `--dry-run` 看 `issues`**。

## 两层试剂引用（0.5.0，b-762 / b-768）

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
  写过的引用（`adapters/ui/server.py:4008-4013`、`:4104-4120`）。
- 只有目的声明了 `reagent_refs`（`antioxidant_capacity` / `qpcr`）GUI 才显示该块；
  CLI 的 `--value` 可直接带顶层与组级 `reagent_refs`。

## 常见坑

- 实验 id 与文件名不是一回事：用 `exp_id` 操作，文件位置由清单 `file` 字段决定。
- `add-plate` 只建引用；板文件仍在 `plates/`。
- 设计写回会做板-设计一致性检查，`data.plate_board_drift` 非空时是 warning，不是失败。
