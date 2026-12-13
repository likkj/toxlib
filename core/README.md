# core/

宿主无关的内核：对象模型、计算器、规则参考与呈现逻辑。不依赖任何具体宿主（CLI / GUI），
core 里不出现 `if type == ...` 的分支，也不 import 平台库。

| 子包 | 内容 | 职责 |
|---|---|---|
| `calculators/` | `count.py`（材料 / 试剂用量）、`solution.py`（母液 / 换算 / 稀释）、`acute.py`（急性 probit / 判据）、`exposure.py`（环境暴露换算）、`qpcr/`（join / 聚合 / 投影 / RNA）、`assays/`（BCA / SOD / GPx / CAT / MDA）、`registry.py`（计算器注册）、`plate/`（板模型 `model.py`、铺孔 `place.py`、组标签 `labels.py`、`ports.py`、单向投影 `adapters/seven_column.py`） | 纯函数计算，可单独测 |
| `design/` | `objects.py`（四层对象）、`ports.py`（`ProjectStore` / `CheckableExperiment` / `EditableExperiment` / `BoardView` 四个 port）、`validation.py`、`assays.py`、`directions.py`、`entity.py`（实体 / 试剂 repository 协议）、`run_outputs.py`、`experiment_types/`（实验目的注册表：`acute_toxicity` / `antioxidant_capacity` / `qpcr` / `other`） | 对象模型与 port 声明，持久化交给 adapters |
| `presentation/` | `reagent_plan.py`、`reagent_export.py` | 与平台无关的呈现逻辑：试剂计划结构与 Markdown / HTML 渲染 |
| `rules/` | 11 份 YAML（10 份外部规范 + `00_general_design.yaml`），共 191 + 7 条 | 领域知识数据，只读参考；不做校验 |

写实现之前先在 `issues/design/` 建议题；core 的改动要能被 CLI 与 GUI 同时消费。

## 变更日志

- 2026-12-04（b-409）：删除「没有实现代码」的旧说法，换成上表四个子包与职责；数字按实测（11 份 YAML / 191+7 条）。
