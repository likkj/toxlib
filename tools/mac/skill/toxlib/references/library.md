# 库与参考（compound / reagent / solution / assay / rules）

这几组命令服务**项目内库与共享参考数据**；它们不碰实验记录本身，写操作仍走项目锁与备份。

## 化合物库（compound）

```bash
# 手工新建（只写项目内 library/compounds/）
toxlib compound add --project P --name "敌敌畏" --name-en "Dichlorvos" \
  --cas 62-73-7 --formula "C4H7Cl2O4P" --mw 220.98 --iupac "..." --json

# 查（项目库 + 共享库合并；--query 匹配名称 / CAS / InChIKey / 分子式）
toxlib compound list --project P --query 敌敌畏 --json
toxlib compound list --project P --include-archived --json
toxlib compound show --project P CMP-1 --json

# 从 PubChem 导出的 HTML 批量导入（默认写共享库）
toxlib compound import --project P page1.html page2.html --json
toxlib compound import --project P page.html --layer project --json   # 只写项目内

# 归档 / 取消归档（软删除，只改 archived 标志）
toxlib compound archive --project P --id CMP-1 --json
toxlib compound archive --project P --id CMP-1 --unarchive --json
```

- `compound add` 的 `--name` 必填；`--name-en` / `--cas` / `--formula` / `--mw` /
  `--density` / `--iupac` 可选。
- `compound import` 吃 **PubChem 导出的 HTML**，可多个；`--overwrite` 冲突时用文件值覆盖。
  `--layer` 取 `shared`（默认）/ `project`；默认写跨项目共享库，没设置共享库时退 1
  `E_SHARED_LIBRARY_UNSET`：加 `--shared <路径>` 或 `--layer project`。
- `compound list` / `show` 可加 `--shared <路径>` 临时指定共享库；`--include-archived`
  才会列出已归档条目。
- `compound archive --id` 是软删除（不删文件）；`--unarchive` 撤销。

## 试剂（reagent）

```bash
# 新建一瓶（只写项目内 library/reagents/）
toxlib reagent add --project P RG-1 --kind stock --conc 10 --unit mM \
  --solvent DMSO --solvent-conc 100 --solvent-unit "%" \
  --volume-ml 10 --batch B01 --prepared-on 2026-12-01 --entity CMP-1 --json

toxlib reagent list --project P --query RG-1 --json
toxlib reagent show --project P RG-1 --json

# 编辑（ALCOA：必须给 --reason；未给的字段沿用旧值，旧值进 revisions[]）
toxlib reagent update --project P RG-1 --reason "复核浓度" --conc 12 --volume-ml 8 --json
```

| `--kind` | 含义 |
|:--|:--|
| `stock` | 母液 |
| `working` | 工作液 |
| `kit` | 试剂盒 |
| `buffer` | 缓冲液 |

`--conc` / `--volume-ml` 必须 > 0；`--unit` 支持 `mg/ml`、`mg/l`、`ug/ml`、`g/l`、
`M`、`mM`、`uM`、`nM`、`pM`、`w/v%`、`wt%`、`vol%`。`--prepared-on` 省略取今天；
`--expires-on` 记有效期。`reagent update` 的用户类实现是 `server.reagent_update()`。

### 计算器（不写项目数据）

```bash
# 按检测项与处理数估算要多少试剂 / 孔
toxlib reagent plan --project P --assay BCA --assay MDA --treatnum 5 --bio 3 --tche 3 --json

# 母液配制：由目标浓度与体积算溶质 / 溶剂用量
toxlib reagent solve --conc 10 --unit mM --volume-ml 10 --solute-state solid --mw 220.98 --json

# 浓度单位换算（质量 ↔ 物质的量要 --mw；vol% 参与要 --density）
toxlib reagent convert --value 10 --from mM --to ug/ml --mw 220.98 --json

# 稀释：由母液配目标浓度；--steps 给连续稀释序列（如 1:10,1:100）
toxlib reagent dilute --stock 10 --stock-unit mM --target 100 --target-unit uM \
  --volume-ml 1 --json
```

- `reagent plan` 的 `--assay` 可重复（默认 `BCA`）；`--tche` 是技术重复数（注意拼写）；
  `--units` 可给孔数口径；`--include-standard-curve` 默认开，`--no-standard-curve` 关。
- `reagent solve` 的 `--solute-state` 取 `solid` / `liquid`；liquid 时 `--density` 必填；
  摩尔浓度必填 `--mw`；`--purity` 默认 100（用量按纯度折算）；助溶剂用 `--cosolvent` /
  `--cosolvent-pct`。
- `reagent dilute` 单步时 `--target` / `--target-unit` 必填；多步 `--steps` 时可省略。

### 溶液产物发布（solution）

```bash
toxlib solution publish --project P --conc 10 --unit mM --volume-ml 10 \
  --solute-state solid --mw 220.98 --solvent DMSO --json
```

`solution publish` 计算并落一份**配制产物**（不写试剂库），用户类实现是
`server.solution_publish()`。参数与 `reagent solve` 同形（`--conc` / `--unit` /
`--volume-ml` / `--solute-state` / `--mw` / `--density` / `--solvent-density` / `--purity` /
`--solvent` / `--cosolvent` / `--cosolvent-pct`）。

## 检测项（assay，只查）

```bash
toxlib assay list --json          # 当前注册的检测项 + 能力位 + 目的归属
toxlib assay types --json         # 按实验目的列出可选 / 必测指标
```

运行期读注册表，插件注册的新检测项立即出现；与本机设置无关，不需要 `--project`。

## 规则参考（rules，只查不校验）

```bash
toxlib rules list --json
toxlib rules show RULE-ID --json
```

只读条文参考，**不执行校验**；`rules list` 的内置规则里**没有 TG 202 条目**，查
`rules show tg_202` 会报 `E_USAGE`（规则不存在）。急性 TG 202 判据走 `acute check`
（见 `references/exposure-acute.md`，返回参考判据 findings，不是标准原文）。
