# core/rules · 参考规则（D-36：只参照，不校验）

本目录放**规则 YAML**，供 GUI「参考文档」视图与 `toxlib rules list/show` 只读展示；
core 不执行规则、不做规范校验（D-36 / `06_规则集可行性.md`）。

## 文件组织

一份原规范一个文件（`01` §4.2），目前 10 份外部规范 + 1 份内部约定：

| 文件 | 原规范 | 条目 | source 形态 |
|---|---|---:|---|
| `arrive_2.yaml` | ARRIVE 2.0 | 21 | 1:1 |
| `syrcle.yaml` | SYRCLE RoB tool | 10 | 1:1 |
| `klimisch_1997.yaml` | Klimisch 1997 | 5 | 1:1 |
| `gd34.yaml` | OECD GD 34 | 23 | 1:1 |
| `givimp_2.yaml` | GIVIMP 第 2 版 | 10 | 1:1 |
| `alcoa.yaml` | GIVIMP §10.1 / Table 10.1 | 5 | 1:1 |
| `glp.yaml` | OECD GLP Principles §2.1 | 6 | 1:1 |
| `cred.yaml` | CRED | 91 | 1:1 |
| `ruden.yaml` | Rudén 2016 | 14 | 归纳（`synthesis: true`） |
| `moermond.yaml` | Moermond 2016 | 6 | 归纳（`synthesis: true`） |
| `00_general_design.yaml` | toxlib 内部约定 | 7 | `source: internal` |

合计 191 条外部规范规则 + 7 条内部约定。

## 形状

```yaml
id: arrive_2
title: ARRIVE 2.0
spec: arrive_2
description: 动物在体实验的报告与设计质量清单
source: {doc: "ARRIVE 2.0 (7TBDJHD5)", ref: "10.1371/journal.pbio.3000410"}
sections:
  - title: Essential 10（基本最低要求）
    anchor: essential
    items:
      - id: arrive_1
        message: 写明比较组、对照与实验单元
        description: 中文说明这条要求什么。
        spec: arrive_2
        applicability: animal_study
        severity: warning
        kind: judgement
        rationale: 为什么要求这条。
        check: 可机检表达式，或自然语言检查问句。
        verbatim_safe: true
        clause_text: "仅在 verbatim_safe: true 时出现，且必须是表格级干净文本。"
        fix_hint: 怎么补。
        note: 可选的补充口径。
        source: {doc: "ARRIVE 2.0 (7TBDJHD5)", section: "Essential 10", item: 1}
```

字段约束（`tests/rules/test_rules_yaml.py` 校验）：

- `description` 必填，中文；`rationale`、`check`、`applicability`、`severity`、`kind` 必填。
- `applicability` 枚举：`all` / `animal_study` / `aquatic_ecotox` / `in_vitro` / `in_vivo` /
  `data_integrity` / `method_validation`。
- `severity` 枚举：`blocker` / `warning` / `advice`；`kind` 枚举：`assertion` / `judgement`。
- `verbatim_safe: false` 时**不得**有 `clause_text`；整句 OCR 不可靠的条目只给中文摘要。
- `source` 必须指向原规范位置；归纳型写 `{doc, synthesis: true}` 并在 `note` 标〔推断〕；
  内部约定写 `source: internal`。**参考整理 md 的内部编号（`ARRIVE-1` 之类）不进契约。**

`severity` / `kind` 只用于排序与筛选；数值阈值写进 `description` / `rationale` / `note`，
不写执行表达式（D-36 不做校验）。

## 生成人读版

```powershell
D:\Miniforge\python.exe -m adapters.reference --out <目录>
```

不传 `--out` 时只检查并打印 JSON（目录为空退出码 3）。GUI 视图读的是同一份
`adapters.reference.build_reference()`，所以界面与导出不会漂移。

## 校验

```powershell
python tests/rules/test_rules_yaml.py
```

## 变更日志

- 2026-12-04（b-400）：从空目录扩为 11 个文件、191 条外部规范规则 + 7 条内部约定；
  schema 增 `spec / applicability / rationale / check / clause_text / verbatim_safe`，
  读侧与 CLI / GUI 同步显示。
