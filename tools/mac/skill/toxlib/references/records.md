# 记录（record）与运行（run）

两件事不要混：

- **record** = 实验记录，可修订（只增不改，新版本记 `supersedes`），进 `records/`。
- **run** = 一次「软件跑了一次」的不可变归档，进 `runs/<run_id>/`，发布后不改。

长表的表头逐字是 `group,series,value,unit,replicate,sample,note`；`record` 层的
派生 / 校验实现是 `server.experiment_record_preprocess()`，CLI 与 GUI 走同一套。

## 实验记录

### 写一条

```bash
toxlib record add --project P --exp EXP-1 --kind general --date 2026-12-06 \
  --operator 张三 --purpose "抗氧化指标检测" --summary "按板 1 取样" \
  --method "试剂盒" --instrument "酶标仪" --timepoint 28 --notes "第 28 天观察" \
  --photo photo1.jpg --plate plate-1 --reagent RG-1 --entity CMP-1 --sample S1 \
  --data long.csv --json
```

| 参数 | 说明 |
|:--|:--|
| `--exp` | **必填**，所属实验 |
| `--kind` | `general` / `rna` / `qpcr`（默认 `general`） |
| `--date` | `YYYY-MM-DD`，省略取今天 |
| `--timepoint` | 观察时点，**整数天**。慢性毒性的一篇记录 = 一个观察时点 |
| `--notes` | 备注（自由文本）；与 `--summary` 分开存 |
| `--photo` | 可重复；**复制**进 `assets/records/` 并记 `{path, sha256}` |
| `--data` | 长表文件；`-` 从 stdin 读 |
| `--plate` / `--reagent` / `--entity` / `--sample` | 引用板 / 试剂 / 实体 / 样品，均可重复 |
| `--record-ref` | 关联的**其他实验记录 id**（如「结果录入 → 所属记录」），可重复 |

慢性毒性的观察时点用 `--timepoint` 落成整数天；跨时点分析的 `--group-by group,sample`
见 `references/analysis.md`。软件只**记录与汇总**时点，不替你生成日程。

### 查 / 导 / 修订

```bash
toxlib record list   --project P --exp EXP-1 --kind general --since 2026-12-01 \
                     --until 2026-12-31 --query 关键词 --json
toxlib record list   --project P --exp all --history --json   # 含被修订的旧版本
toxlib record show   --project P REC-1 --json
toxlib record show   --project P REC-1 --preview --json       # 长表只回前若干行
toxlib record export --project P REC-1 --out REC-1.xlsx --json
toxlib record revise --project P REC-1 --summary "改正取样量" --timepoint 28 --notes "复核" --json
```

- `record list` 的 `--exp` 必填，取值是实验 id 或 `all`；默认只列**当前版本**，
  修订过的旧版本要加 `--history`。漏写 `--exp` 会得到 argparse 的 `E_USAGE`（`the following
  arguments are required: --exp`，无 hint），先补上再重试。
- `record show` 支持当前版本与历史版本 id；`--preview` 只回长表首部，省 token。
- `record export` **必须给 `--out`**（`.xlsx`）；按指标分 sheet；目标已存在加 `--force`。
- `record revise`：**只增不改**。没显式给的字段沿用旧版本（含 `--timepoint` / `--notes`）；
  `--data` 重给长表才替换。`--record-ref` 给出时**整体替换**旧关联，省略沿用旧版本。

### 派生 / 预处理（只读）

```bash
toxlib record preprocess --project P --record REC-1 --json
toxlib record preprocess --project P --data long.csv \
  --variables '[{"name":"conc","expr":"value*2"}]' \
  --formulas '{"derived":[{"series":"mean","expr":"value"}]}' --json
```

- 二选一：`--record RECORD_ID` 读已存记录，或 `--data FILE` 读一份长表。
- `--variables` / `--formulas` 接受**内联 JSON 或 JSON 文件**；公式当场校验并返回派生预览。
- **只读**：不写记录目录、不落盘。要落库还是走 `record add` / `record revise --data`。

### 导仪器读数（酶标仪）

```bash
toxlib record import-instrument --project P --exp EXP-1 --plate plate-1 \
  --file /abs/path/Feyond-A300.xlsx --json
```

| 参数 | 说明 |
|:--|:--|
| `--file` | **必填**，仪器导出文件绝对路径；吃 Feyond-A300 `.xlsx` 或原生 JSON |
| `--exp` / `--plate` | **必填**，所属实验与要 join 的板（板必须属于该实验） |
| `--block NAME` | 只导入这些测量块，可重复；省略 = 全部 |
| `--series-override BLOCK=S1,S2` | 改某测量块的指标名（如 `hyx-ros-45min=MDA,SOD`），可重复 |
| `--date` | 实验日期；省略取今天 |

- 导入会把仪器文件复制进 `assets/raw/<exp>/`、按板位 join、写成一条 **`kind=general`**
  的实验记录（`refs.plates` 指向该板，长表 `note` 记孔位 / 文件名 / sha256）。
- **先 `--dry-run`**：只解析并返回每块的 `matched / unmatched / unmapped / missing_in_result`，
  不写盘。板上没分组的孔对不上，先 `plate assign`。
- GUI 记录页的「导入仪器读数」弹层与宽表网格走同一套 parse → commit；CLI 与它同实现。

## 运行（run）

```bash
toxlib run record --project P --exp EXP-1 --payload payload.json --output payload.json --json
toxlib run list   --project P --exp EXP-1 --limit 20 --json
toxlib run show   --project P RUN-1 --json
```

`payload.json` 是对象，常用键：

| 键 | 说明 |
|:--|:--|
| `status` | `running` / `complete` / `failed`（默认 `complete`） |
| `inputs` | 输入相对路径列表（`[{"path": "..."}]` 或字符串数组） |
| `command` / `calc_version` / `error` | 可选溯源信息 |

- `--output FILE` 会把 payload 原文复制进 run 目录当一个产物。
- `run list` 用 `--exp` 过滤、`--limit` 截断；`run show` 返回 manifest 与
  `outputs_available`（`--manifest` / `--outputs` 两个开关保留兼容，当前都返回同一份）。
- 急性毒性目的的实验会额外生成 `acute-design` 产物。
- run 不可变：要改结果就发新 run 或修订 record，不要试图改 run 目录。
- **先 `--dry-run`**：只校验输入存在并返回 `would_write`，不发布。
