# adapters/cli/

命令行适配器：把 `core/` 的能力包成 `toxlib` 子命令。只调用 core / adapters，不写公式、不另排序。

- `app.py` — argparse 命令树（17 组），命令定义与 `--help` 的唯一来源。
- `format_text.py` — 人类视图渲染（`render_human` / `render_solution` / `render_plan_md` / `render_plan_html`）。
- `__main__.py` — `python -m adapters.cli` 入口。

## 命令树

```text
toxlib [--project PATH] [--json] [--out PATH] [--quiet] [--dry-run] [--force]
       [--format {json,md,html,csv,png}] [--version] <组> <动词> [参数]

project       init / info / set
experiment    init / list / show / add-plate / design set
compound      add / list / show / import
reagent       add / list / show / plan / solve / convert / dilute
plate         list / create / show / import / assign / notes / rename / detach / export seven-column
run           list / show / record
rules         list / show
assay         list / types
plugin        install / list / enable / disable / action
settings      set
external      run -- CMD…
analysis      run / list / show / crosscheck-probit
exposure      baseline-add / baseline-list / baseline-show / baseline-ref / convert / records / record / methods
acute         check
record        add / list / show / export / revise / import-instrument
qpcr          parse / join / compute / project / run / rna add|list / prep rna|primer|master-mix
update        （无动词，直接 update；--source / --check-only）
```

组名一律单数；`--exp` / `--run` 之类只在无位置参数的命令上出现。完整参数以各组 `--help` 为准：

```bash
python -m adapters.cli --help
python -m adapters.cli plate assign --help
```

## 输出与退出码

- 统一信封（`--json` 时 stdout 只输出它）：成功 `{ok:true,data,error:null,warnings:[]}`，
  失败 `{ok:false,data:null,error:{code,message,hint,details},warnings:[]}`。
- 人类视图由 `format_text.py` 从同一份 `data` 渲染，不另算。
- 退出码：`0` 成功（含幂等 / `--dry-run`）；`1` 用户错误（参数、对象、冲突、项目缺失）；
  `2` 环境错误（锁、IO、权限）；`3` 降级 / 部分完成（`ok=true` + warnings）。

## 变更日志

- 2026-12-07（b-680）：命令树七组 → 17 组，补 `assay / plugin / settings / external / analysis /
  exposure / acute / record / qpcr / update`；`plate` 补 `rename` / `detach`，`experiment` 补 `design set`。
- 2026-12-04（b-409）：删除「现在为空、没有实现代码」的旧说法，补实测命令树、JSON 信封与退出码。
  命令清单以当前 `--help` 为准（`reagent` 已有 add/list/show/plan/solve/convert/dilute；`plate` 无 auto-fill/render）。
