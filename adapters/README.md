# adapters/

宿主适配层：把 `core/` 的抽象接到具体入口、存储与外界输入上。适配器只调用 core，不复制公式、
不另写口径。

| 子目录 / 文件 | 入口 | 职责 |
|---|---|---|
| `cli/` | 命令行 | `app.py`（argparse 命令树，17 组）、`format_text.py`（人类视图）、`__main__.py` |
| `ui/` | 图形 / 网页界面 | 六区工作台：`server.py`（HTTP + JSON API + 静态页）、`web/`（原生 HTML/JS/CSS）、`settings.py`、`commands.json`、`labels.json` |
| `storage/dir_manifest/` | 持久化 | `ProjectStore` 与实体 / 试剂 / 环境 / 实验记录 repository：`atomic.py`、`lock.py`、`store.py`、`schema.py`、`compounds.py`、`reagents.py`、`experiment_records.py`、`runlog.py`、`paths.py` |
| `importers/pubchem_html/` | 外界输入 → 实体 | PubChem HTML 解析器（`parser.py`） |
| `analysis/` | 分析 | 内置 Python 统计后端、R 剂量效应引擎（`r_engine.py`）、图与结果存储 |
| `citation/` | 引用 | DOI 辅助（`doi.py`） |
| `export/` | 导出 | 实验记录 → xlsx（`record_xlsx.py`） |
| `external/` | 外部命令 | 受管工作目录、超时与产物检查（`runner.py`） |
| `platform/` | 宿主能力 | 平台端口实现：`windows.py`、`macos.py`、`linux.py`、`tkdialog.py` |
| `plugins/` | 插件 | 安装 / 启停 / 加载（`manager.py`） |
| `miniyaml.py` / `json_safe.py` / `resource_paths.py` / `updater.py` | — | YAML 子集解析、JSON 安全序列化、冻结感知资源定位、更新器 |
| `plate_labels.py` / `reagent_view.py` / `reference.py` / `solution_view.py` / `exposure_view.py` / `run_publish.py` | — | CLI 与 GUI 共用的数据视图 / 投影 / 发布辅助 |

两个出口（`cli/`、`ui/`）各自独立启动；唯一例外是 CLI 的 6 个写动词（`design set` /
`plate rename` / `plate detach` / `settings set` / `plugin action` / `record import-instrument`）懒 import
`adapters.ui.server` 里的既有实现，避免复制一份（见 `cli/app.py` 的 `_shared_write`）。
存储与导入器都可被两者共用。

## 变更日志

- 2026-12-07（b-680）：命令树七组 → 17 组；表格补 `analysis/`、`citation/`、`export/`、`external/`、
  `platform/`、`plugins/` 与根级 `json_safe.py` / `resource_paths.py` / `updater.py` / `*_view.py`。
- 2026-12-04（b-409）：删除「两个子目录都只有 README」的旧说法，补 `storage/`、`importers/` 与根级辅助文件，
  职责按实际模块写。
