# 板（plate）

板是**独立对象**（`plates/`），按板 id 操作；一块板可以被多个实验引用，也可以不挂实验。
7 列 CSV 是同一板对象单向投影出来的，不是另一份数据。

**读数导入不在本篇**：酶标仪导出文件的导入走 `record import-instrument`（见
`references/records.md`），宽表录入是 GUI 记录页的网格；板只负责孔位与分组。

## 命令

```bash
toxlib plate list   --project P --json
toxlib plate create --project P --plate plate-1 --name "预实验板" --assay MDA --json
toxlib plate show   --project P --plate plate-1 --json
toxlib plate import --project P --plate plate-1 --input layout.json --json
toxlib plate assign --project P --plate plate-1 --group G1 --wells A1:H1 --alias BC --json
toxlib plate notes  --project P --plate plate-1 --note '{"A1":"背景"}' --json
toxlib plate rename --project P --plate plate-1 --name "BCA 主实验板" --json
toxlib plate export seven-column --project P --plate plate-1 --out board.csv --json
```

### 建板

- `--plate` 是**板 id**（稳定），`--name` 是显示名（可改）。
- `--assay`：`BCA` / `MDA` / `SOD` / `GPx` / `CAT` / `qPCR` / `无关`。
- `plate import` 只吃 JSON 布局（`--input`，兼容旧名 `--file`）；不吃 CSV。

### 铺孔（assign）

```bash
toxlib plate assign --project P --plate plate-1 \
  --group BC-A-GAPDH --wells A1:H1 --direction row_major \
  --type sample --alias BC-A-GAPDH --bio 3 --tech 3 --order tech_first \
  --on-conflict error --json
```

| 参数 | 取值 / 说明 |
|:--|:--|
| `--wells` | `A1,C1` 或 `A1:H1`，可逗号叠加 |
| `--direction` | `row` / `column` / `row_major` / `column_major` / `row_serpentine` / `column_serpentine` |
| `--alias` | 组别前缀，如 `BC` 或 `BC-A-GAPDH` |
| `--bio` / `--tech` / `--order` | 生物学 / 技术重复；`tech_first` / `bio_first` |
| `--on-conflict` | 默认 `error`；`skip` 跳过已占孔；`overwrite` 覆盖 |

冲突策略是**显式**的：不传就报错，不会静默覆盖。`--on-conflict skip` 只跳过冲突孔，
其余照铺——这种部分完成由命令显式定义，按退出码判断。

### 注释 / 改名 / 卸挂

- `plate notes --note <JSON>`：保存板级逐位注释；`--count` 指定前缀位数（默认由组推导）。
- `plate rename`：只改显示名，板 id 不变。
- `experiment add-plate --exp --plate`：把板挂到实验。
- `plate detach --exp --plate`：只从实验的 `plate_ids` 里移除引用，**不删板文件**。

### 导出 7 列 CSV

```bash
toxlib plate export seven-column --project P --plate plate-1 --out board.csv --json
```

表头逐字为 `孔位,组别,基因,稀释度,重复,类型,备注`，UTF-8 **无 BOM**。
`--out` 是全局选项；不给 `--out`（或给 `-`）时 CSV 走 stdout，`--json` 时放在
`data.csv`。给 `--out` 时还会在同目录写一份 labels 侧车文件；目标已存在时退 1
`E_OUTPUT_EXISTS`，加 `--force` 才覆盖。

## 常见坑

- 板 id 不是文件名；一律用 id，别用手改 `plates/*.json`。
- 卸板用 `detach`，删板没有 CLI 动词——真删文件是人工操作，先确认。
- 铺孔前先 `plate show` 看哪些孔被占，避免 `--on-conflict error` 反复失败。
