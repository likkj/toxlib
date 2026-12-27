# contracts/ — 文件格式契约（v1.0）

字段级契约的可执行版本。**唯一依据**：`docs/architecture/08_契约与文件格式.md`（板模型补充见
`09_对象模型与板模型.md` §4）。本目录只放 schema / 示例 / 表头，不放实现。

## 文件对照

| 文件 | 对应 08 章节 | 说明 |
|---|---|---|
| `study.toxproj.schema.json` | §2 | 项目清单：元数据 + 实验索引 + 资产索引 + 试剂引用 |
| `experiment.toxj.schema.json` | §3、§4 | 一个实验一个文件；`plate` 为**单板对象**（内联等价副本） |
| `plate.schema.json` | §4、09 §4 | 单板对象独立 schema；`experiment` 内联了同一形状 |
| `run.manifest.schema.json` | §5 | `runs/<run_id>/manifest.json`，不可变 |
| `entity.schema.json` | §7.1 | `library/compounds/<id>.json`，含 `archived`（默认 `false`） |
| `reagent.schema.json` | §7.2 | `library/reagents/<id>.json` |
| `environment.schema.json` | §7.3 | `library/environments/<id>.json`，环境暴露基准（append-only） |
| `experiment.record.schema.json` | 21 | `records/<record_id>/record.json`：过程信息 + 长表描述；绑定一个 experiment，**不进 `runs/`** |
| `experiment.data.schema.json` | 21 | 实验记录长表（`data.csv` 的逻辑形态；前 3 列 `group,series,value` 与 toxfig `series_long` 对齐） |
| `analysis.manifest.schema.json` | — | `analysis/<analysis_id>/manifest.json`：分析产物的方法 / 输入记录 / 产物 sha256（b-735；真源 `adapters/analysis/storage.py::write_analysis`） |
| `trash.manifest.schema.json` | §9 | `trash/<trash_id>/trash.json`：一次实验删除的回收站清单（原路径 + trash 内路径都显式写出；b-799；真源 `adapters/storage/dir_manifest/trash.py`） |
| `plugin.manifest.schema.json` | — | 插件包根目录 `plugin.json`（P6a；真源 `core/plugins/manifest.py`，不是数据文件契约） |
| `theme.manifest.schema.json` | — | 风格包根目录 `theme.json`（b-1493；真源 `core/themes/manifest.py`，与插件分目录、独立命名空间，不是数据文件契约） |
| `seven-column.header.txt` | §6 | 7 列 CSV 逐字表头（UTF-8 无 BOM，末尾一个 LF） |

`schema_version` 不是三类文件同一个版本：`study.toxproj` / `run.manifest` 为 **`"1.0"`**；
`experiment.toxj` 自 b-387 起为 **`"2.0"`**（新增 `purpose` + `assays` 两层，旧 `type` 为 deprecated 别名）——
读侧兼容 1.0、写回升级为 2.0（`MAJOR.MINOR`，见 08 §1.1）。JSON Schema 使用
**draft 2020-12**（`$schema` 固定 `https://json-schema.org/draft/2020-12/schema`）。

## 示例

`examples/` 下按契约给合法示例；`experiment.record` / `experiment.data` 目前只有 schema、
无单独示例（记录示例见 `tests/` 里的 fixture）。命名规则：`<schema 名>.schema.json` ↔
`<schema 名>.example.json`（`plate.example.json` 对应 `plate.schema.json`）。
示例用于校验脚本自测与对接参考，值取 08 原文（sha256 用合法 64 hex 占位）。

## 校验

```bash
python tests/contracts/check_schemas.py
```

- 读取全部 `contracts/*.schema.json` 与 `examples/*.json`。
- 有 `jsonschema` → `Draft202012Validator` 逐份校验（并 `check_schema` 自检）；
  没有 → 退化为内置最小校验（required / type / enum / pattern / const / 范围），输出带
  `[minimal validator]` 标记。**不安装新依赖**。
- 全部通过：`contracts OK (13 schemas, 10 examples)`，退出码 0；失败逐条打印路径与错误，退出码 1。
  其中 `experiment.toxj.v1.example.json` 是旧 schema 1.0 样例（b-387 兼容读入回归）。

## 不变量（schema 无法表达，实现侧负责）

- `plate.groups[].replicate_count` 须等于 `len(members)`（09 §4.3）。
- `groups[].members` 与 `wells[].group_id` 描述同一条边；一个孔至多属一个组（09 §4.2）。
- 7 列 CSV 是板对象的**单向投影**；`重复` = `replicate_index` 组内序号，不落盘（08 §4、09 §4.4）。

## 变更日志

- 2026-12-26（b-1493）：新增 `theme.manifest.schema.json` —— 风格包（主题）`theme.json` 契约
  （真源 `core/themes/manifest.py`；未知字段拒绝、`id` 与目录名一致、`entry` 为包内相对 `.css`、
  `hostThemeApiVersion` MAJOR 兼容）；计数 12 → 13 schemas（示例仍 10）。

- 2026-12-08（b-799）：新增 `trash.manifest.schema.json` + `examples/trash.manifest.example.json`
  ——实验删除的回收站清单（`kind: "trash_entry"`；原路径 `path` 与 trash 内路径 `trashed`
  都显式写出）。计数改为 12 schemas / 10 examples。additive：不改 `study.toxproj`，
  回收站是可丢弃的派生态（靠扫描 `trash/*/trash.json` 列举，索引里不留删除态）。

- 2026-12-08（b-794）：`entity.schema.json` 的 `provenance` 新增**可选** `source_path`
  （实体源文件在共享库内的副本路径，相对共享库根）；示例同步补该字段。计数不变
  （11 schemas / 9 examples）。additive：不改 `required`，旧实体读侧兼容缺失。
- 2026-12-07（b-735）：新增 `analysis.manifest.schema.json`（分析产物清单）；计数改为 11 schemas / 9 examples。
- 2026-12-07（b-680）：计数改为 10 schemas / 9 examples；文件表补 `experiment.record.schema.json`
  与 `experiment.data.schema.json`（实验记录，b-583 起）。
- 2026-12-05（b-455）：`plate.schema.json` 的 `groups[]` 新增可选布尔 `calibrator`（qPCR ΔΔCt 校准组标记，缺省 false）；示例文件未改。additive：不改 `required`，旧文件与 7 列 CSV 表头不变。
- 2026-12-04（b-409）：`schema_version` 由「三类文件均为 1.0」改为按文件区分（study/run = 1.0，experiment = 2.0，读侧兼容 1.0）。

