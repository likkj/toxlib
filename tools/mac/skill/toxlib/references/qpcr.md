# qPCR（qpcr）

qPCR 的输入是仪器导出的 `.xls` + 板设计（板对象 `.json` 或 7 列 `.csv`）。
CLI 只做解析 / join / 聚合 / 投影，不重算；产物默认不落项目，加 `--out` 才写。

## 一条龙（最常用）

```bash
toxlib qpcr run --project P --xls /abs/path/quantstudio.xls \
  --design /abs/path/plate.json --exp EXP-1 --save-record \
  --out analysis/qpcr-1 --json
```

- 顺序是 `parse → join → compute → project`；等价于依次跑四个子命令。
- `--design` 吃**板对象 `.json`** 或 **7 列 `.csv`**。
- `--out DIR` 写四份产物：`qpcr-results.json` + `A_扩增曲线.csv` +
  `B_96孔状态矩阵.csv` + `C_标准曲线.csv`；目标已存在要 `--force`。
- `--save-record` 把结果写成一条 `kind=qpcr` 的实验记录（进 `records/`，不进 `runs/`）；
  此时 `--exp` 必填。
- `--copy-raw` 默认开：把 `.xls` 复制进 `assets/raw/<exp>/` 并登记 `AssetRef`
  （需要 `--exp`）；`--no-copy-raw` 只读原地。

## 分步

```bash
toxlib qpcr parse  --project P --xls in.xls --json                    # 每孔表
toxlib qpcr join   --project P --xls in.xls --design plate.json --json # join 并报 qc 差异
toxlib qpcr compute --project P --xls in.xls --design plate.json --json # ΔCt / ΔΔCt / 相对表达量
toxlib qpcr project --project P --results qpcr-results.json --out analysis/qpcr-1 --json
toxlib qpcr project --project P --results qpcr-results.json --xls in.xls --out DIR --json
```

`qpcr project` 的 `--xls` 可选；给了才能出 A 视图的逐循环曲线。

### 口径参数（compute / run）

| 参数 | 默认 / 取值 |
|:--|:--|
| `--ref-genes` | 内参基因，逗号分隔；默认 `GAPDH,RPL13` |
| `--ref-agg` | 内参聚合口径；只支持 `ct_mean` |
| `--tech-agg` | 技术重复聚合口径；只支持 `ct_then_dct` |
| `--calibrator` | 校准组标签；缺省取板对象里的 `calibrator` 标记 |

`--calibrator` 指向设计里不存在的组 → 退 1 `E_USAGE`（不伪装成「没有校准组」）。

## 准备阶段

```bash
# RNA 测量记录（可附照片）
toxlib qpcr rna add  --project P --exp EXP-1 --sample S1 --conc 120.5 \
  --a260-280 2.0 --a260-230 1.9 --photo rna.jpg --date 2026-12-06 --notes "复测" --json
toxlib qpcr rna list --project P --exp EXP-1 --sample S1 --json

# RNA 稀释到目标浓度并给取液量
toxlib qpcr prep rna --project P --exp EXP-1 --sample S1 --conc 120.5 \
  --target-conc 100 --target-amount 20 --json

# 引物储存液 → 工作液
toxlib qpcr prep primer --stock 100 --working 10 --volume 100 --json

# Master Mix 总量（--overage 默认 2 孔）
toxlib qpcr prep master-mix --wells 96 --overage 2 --json
```

- `qpcr rna add` 的 `--source` 可选 `手打` 等（默认 `手打`）；`--date` 省略取今天，
  `--notes` 记备注；照片复制进 `assets/rna/`。
- `qpcr prep rna` 的 `--target-conc` / `--target-amount` 有默认值；省略用默认。
- `qpcr prep master-mix` 的 `--overage` 是额外富余孔数（默认 2）。
- 准备阶段计算不写项目数据（`rna add` 除外，它写测量记录）。

## 常见坑

- `.xls` 是仪器导出，不是普通 Excel；解析器只认 QuantStudio 形状，别先另存。
- 没给 `--out` 时结果只在信封 `data` 里，不落盘。
- join 的 `qc` 会列 `matched / unmatched / unmapped / missing_in_result`；
  对不上先回板页看分组。
