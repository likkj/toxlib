# 板（plate）

板是**独立对象**（`plates/`），按板 id 操作；一块板可以被多个实验引用，也可以不挂实验。
7 列 CSV 是同一板对象单向投影出来的，不是另一份数据。

**读数导入不在本篇**：酶标仪导出文件的导入走 `record import-instrument`（见
`references/records.md`），宽表录入是 GUI 记录页的网格；板只负责孔位与分组。

## 命令

```bash
toxlib plate list    --project P --json
toxlib plate create  --project P --plate plate-1 --name "预实验板" --assay MDA --json
toxlib plate show    --project P --plate plate-1 --json
toxlib plate import  --project P --plate plate-1 --input layout.json --json
toxlib plate assign  --project P --plate plate-1 --group G1 --wells A1:H1 --alias BC --json
toxlib plate notes   --project P --plate plate-1 --note '{"A1":"背景"}' --json
toxlib plate rename  --project P --plate plate-1 --name "BCA 主实验板" --json
toxlib plate detach  --project P --exp EXP-1 --plate plate-1 --json
toxlib plate unassign --project P --plate plate-1 --wells A1:H1 --json
toxlib plate generate-group --project P --exp EXP-1 --plate plate-1 \
  --group T1 --alias T1 --bio 3 --tech 3 --wells A1:F1 --json
toxlib plate batch-alias --project P --exp EXP-1 --plate plate-1 \
  --value '[{"alias":"A","wells":["A1","A2"]},{"alias":"B","wells":["B1","B2"]}]' --json
toxlib plate sync-design --project P --exp EXP-1 --plate plate-1 --json
toxlib plate undo    --project P --plate plate-1 --mode undo --json
toxlib plate export seven-column --project P --plate plate-1 --out board.csv --json
toxlib plate export svg --project P --plate plate-1 --paper A4 --out board.svg --json
```

### 建板

- `--plate` 是**板 id**（稳定），`--name` 是显示名（可改）。
- `--assay`：`BCA` / `MDA` / `SOD` / `GPx` / `CAT` / `qPCR` / `无关`（运行期读注册表校验）。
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

### 移出 / 生成组 / 批量别名 / 同步设计

- `plate unassign --wells`：把孔移出组（`server.plate_unassign()`）；组因此变空则删组。
- `plate generate-group`：按组别名 + `--bio`/`--tech` 生成两层组（选区孔数 = bio × tech，
  见 `server.plate_generate_group()`）；`--on-conflict` 取 `ask` / `skip` / `overwrite` / `error`。
- `plate batch-alias --value`：整批改组别前缀，payload 是 `[{alias, wells}]`（`server.plate_batch_alias()`）。
- `plate sync-design`：把板组同步为当前实验设计（清空板组后按设计组 auto_fill，
  `server.plate_sync_design()`）。

### 撤销 / 重做

```bash
toxlib plate undo --project P --plate plate-1 --mode undo --json
toxlib plate undo --project P --plate plate-1 --mode redo --json
toxlib plate undo --project P --plate plate-1 --exp EXP-1 --mode record --json
```

`--mode` 取 `record`（把当前板压进撤销栈，纯写）/ `undo` / `redo`（`server.plate_undo()`）。
`undo` / `redo` 可加 `--dry-run` 预览；`record` 没有预览实现，**拒绝 `--dry-run`**（不静默写盘）。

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

### 导出板图 SVG

```bash
toxlib plate export svg --project P --plate plate-1 --paper A4 --out board.svg --json
toxlib plate export svg --project P --exp EXP-1 --plate plate-1 --mode export --json
```

- 与界面 `GET /api/board.svg` 同源（`render_plate_svg`，纯 Python 无界面依赖）：
  `--exp` 走与界面相同的取板 + 渲染路径；只给 `--plate` 直接读板对象渲染。
- `--plate` / `--exp` 至少给一个；`--exp` 不给 `--plate` 时取该实验第一块板。
- `--mode` 默认 `export`（纸面自适应；`screen` 为固定 40px 网格）；`--paper` 取
  `A5/A4/A3/A2/A1/Letter`，`--orientation` 取 `portrait/landscape`，`--font-pt` 3–24；
  这些纸面 / 字号参数只在 `mode=export` 生效，原样透传渲染层。
- 不给 `--out`（或 `-`）时 SVG 文本写 stdout、`--json` 放 `data.svg`；给 `--out` 写 UTF-8
  文件（已存在需 `--force`，否则 `E_OUTPUT_EXISTS`；`--dry-run` 只回 `would_write`）。
- 非法纸张 / 方向 / 字号 / 缺 `--plate` 与 `--exp` → `E_USAGE`。

## 常见坑

- 板 id 不是文件名；一律用 id，别用手改 `plates/*.json`。
- 卸板用 `detach`，删板没有 CLI 动词——真删文件是人工操作，先确认。
- 铺孔前先 `plate show` 看哪些孔被占，避免 `--on-conflict error` 反复失败。
- `plate undo --mode record` 与 `--dry-run` 互斥：要预览就别 record。
