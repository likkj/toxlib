# 记录（record）与运行（run）

两件事不要混：

- **record** = 实验记录，可修订（只增不改，新版本记 `supersedes`），进 `records/`。
- **run** = 一次「软件跑了一次」的不可变归档，进 `runs/<run_id>/`，发布后不改。

长表的表头逐字是 `group,series,value,unit,replicate,sample,note`；`record` 层的
派生 / 校验实现是 `server.experiment_record_preprocess()`，CLI 与 GUI 走同一套。

## 实验记录

### 写一条

> **动手写记录 / 设计 / 板前先读 UI 状态**：先跑 `toxlib ui state --json`，看
> `front.state.records.formOpen` / `editingId` / `draft`（以及各视图的 `drafts.*`）——
> 用户可能正在编辑表单，先按 `draft` 里已有的内容继续（或提醒用户），不要默认表单是
> 空白就另建一条。b-1452 起可用 `toxlib plugin action ui-inspector.draft.apply` 把字段
> 写回**当前打开**的记录表单（只填不保存、不落盘；`expected` 的 `editingId` 与逐键 `base`
> 不等即拒绝 `E_CONFLICT` 零部分修改；`photos` 只读不可写回），落库仍走
> `record add/revise`；用法与错误码见 `references/plugin.md`。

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
| `--kind` | `general` / `rna` / `qpcr` / `lc50`（默认 `general`） |
| `--date` | `YYYY-MM-DD`，省略取今天 |
| `--timepoint` | 观察时点，**整数天**。慢性毒性的一篇记录 = 一个观察时点 |
| `--notes` | 备注（自由文本）；与 `--summary` 分开存 |
| `--photo` | 可重复；**复制**进 `assets/records/` 并记 `{path, sha256}`（见下） |
| `--data` | 长表文件；`-` 从 stdin 读 |
| `--plate` / `--reagent` / `--entity` / `--sample` | 引用板 / 试剂 / 实体 / 样品，均可重复 |
| `--record-ref` | 关联的**其他实验记录 id**（如「结果录入 → 所属记录」），可重复 |

慢性毒性的观察时点用 `--timepoint` 落成整数天；跨时点分析的 `--group-by group,sample`
见 `references/analysis.md`。软件只**记录与汇总**时点，不替你生成日程。

**照片路径与去重**：

- GUI 记录表单里上传（选择 / 拖入 / 粘贴）的照片落到项目
  `assets/records/record-<日期>.<后缀>`（如 `assets/records/record-2026-12-23.jpg`），
  `<日期>` 取表单日期、默认今天，并登记进 `study.assets`；记录里只存
  `{path, sha256}`（`path` 是项目内相对路径）。
- CLI `--photo` 传**项目里的实际路径**（刚在 GUI 上传的就传
  `<项目根>/assets/records/record-<日期>.<后缀>`）；落点按源文件后缀复制，默认
  `assets/records/record-<记录日期>.<后缀>`（给 `--sample` 时用首个 sample 替换
  `record`）。
- 去重按 **sha256 + 目标路径**：同内容同路径不会重复复制 / 重复登记；同名不同内容
  加 `-1`、`-2` 后缀另存。同一条记录重复 `--photo` 同一张（同 `path` + `sha256`）也只记一条。
- 当前对话若未自动带照片路径：要按用户照片录记录，先用 `toxlib ui state --json`
  看 `records.photos`（已保存详情/编辑表单）或 `records.draft.photos`（含 `name` / `path` / `sha256`）
  与顶层 `assets`（已登记 study.assets），或去项目
  `assets/records/` 找刚上传的文件，再按上一条把路径交给 `--photo` / 对照录入。

### LC50 记录录入（kind=lc50）

`kind=lc50` 存的是**逐重复**的 7 列长表（表头仍是
`group,series,value,unit,replicate,sample,note`）：

- `group` = 剂量**数值**（不是设计组 id）；`unit` = 剂量单位；`sample` / `note` 留空。
- 宽表第 r 行（0 起）对应 `replicate = String(r+1)`（`'1'`..`'n'`）：同一剂量、同一重复
  出两行——一行 `series=<受试数名>`、`value=` 该重复受试数；一行 `series=<死亡数名>`、
  `value=` 该重复死亡数。默认系列名就是 `受试数` / `死亡数`（GUI 面板里可改，长表
  `series` 跟它一致）。
- 两侧都空的 `(行, 剂量)` 不落行；**只填一侧**（如只填受试数、死亡空）时仍出两行，
  空白侧 `value` 为 `null`（**不按 0 补**）——分析入口对每个 `(dose, replicate)` 校验受试数 /
  死亡数成对出现（缺行或缺值都算缺侧），缺一侧会报错（错误信息带剂量与重复号）。
- 旧记录（每剂量两行、`replicate=1` 或缺失）按 `'1'` 归并；分析时与逐重复记录一样按
  剂量聚合（同 dose 的受试数 / 死亡数分别累加），LC50 / CI / GOF 与旧聚合口径一致。
- **跨版本前向不兼容（先升级）**：逐重复（`replicate` 为 `'1'`..`'n'`）的 LC50 记录由
  **支持逐重复的新版 toxlib** 写入。不支持逐重复的旧客户端打开这类记录会丢重复（旧
  `wideTableFromRows` 回填只认前序重复，编辑保存会丢行）或分析报错（旧
  `triplets_from_long_rows` 遇同剂量多行报「出现多次」）。Windows / Mac 共用同一项目、
  两端版本不一致时，先升级到支持逐重复的版本再打开。
- **剂量 0 的对照不进 LC50 记录**（空白对照 BC / 溶剂对照 VC 无法取 log）：它们另记
  `kind=general`（或用 `--notes` 说明）；probit 只吃正剂量。
- **示例**：随包示例 `SAMPLE-ACUTE-01` 的 24/48/96 h 三条记录
  （`SAMPLE-REC-ACUTE-01-24H / -02-48H / -03-96H`）就是严格 `kind=lc50`：顶层
  `lc50={log_base:10, level:0.5}`，`data.csv` 只含正剂量组逐重复先受试数后死亡数两行
  （`unit=mg/l`、`sample`/`note` 留空），各自配一条 `probit` 分析（`SAMPLE-AN-ACUTE-01-24H` 等）。
  急性毒性实验的记录概览默认筛选与新建记录默认类型都是 `lc50`；旧的 `kind=general` 急性记录
  不自动迁移，仍可读 / 可编辑 / 在急性视图「LC50分析」中跑 probit。
- 顶层可选 `lc50` 对象 `{log_base, level}`：`log_base` 是大于 1 的数或 `e`（自然对数），
  `level` 在 (0, 1) 之间（`0.1`=LC10、`0.5`=LC50、`0.9`=LC90）。GUI LC50 表单新建默认
  **10 / 0.5**，改后随记录保存并在编辑时回填；GUI 保存后会顺手跑 probit 并打开结果标签页。
- **CLI 旗标（092249）**：`record add` 与 `record revise` 都有 `--log-base` / `--level` /
  `--lc50`：
  - 仅 `--kind lc50` 可用；给其他 kind 报 `E_USAGE`；
  - `--log-base` 取 `10`（默认）/ `e`（也接受 `ln` / `natural`）/ 大于 1 的数；
    `--level` 必须在 (0, 1) 内；非法值报 `E_USAGE`；
  - `--lc50` 接受整个对象的内联 JSON 或 JSON 文件，与 `--log-base` / `--level` 互斥
    （坏 JSON 报 `E_SCHEMA_INVALID`，结构 / 取值非法报 `E_USAGE`）；缺字段按默认 10 / 0.5 补齐；
  - 不给旗标：`add` 不写顶层 `lc50`（读侧回落 10 / 0.5），`revise` 沿用旧 `lc50`；
    `revise` 只给 `--log-base` / `--level` 时以旧 `lc50` 为底、显式旗标覆盖；`--lc50` 整体替换；
  - `--dry-run` 也校验但不落盘；CLI 只写记录、**不自动跑分析**。
- `--timepoint` 只收**非负整数天**，可省略（不写就是 `null`）。仓库没有给「急性 24h」
  单独定义枚举：想标 24h 填 `1`（天）或省略，按项目习惯统一即可；probit / LC50 分析不读
  `timepoint`，也不会按它筛记录。

```bash
# 逐重复 LC50 记录（每剂量 × 每重复两行，replicate=1..n；旧聚合记录仍兼容）
cat > lc50.csv <<'CSV'
group,series,value,unit,replicate,sample,note
0.1,受试数,15,mg/l,1,,
0.1,死亡数,1,mg/l,1,,
0.1,受试数,15,mg/l,2,,
0.1,死亡数,1,mg/l,2,,
1,受试数,15,mg/l,1,,
1,死亡数,4,mg/l,1,,
1,受试数,15,mg/l,2,,
1,死亡数,4,mg/l,2,,
10,受试数,15,mg/l,1,,
10,死亡数,14,mg/l,1,,
10,受试数,15,mg/l,2,,
10,死亡数,13,mg/l,2,,
CSV
toxlib record add --project P --exp EXP-1 --kind lc50 --date 2026-12-06 \
  --summary "急性 LC50" --data lc50.csv --log-base e --level 0.1 --json
toxlib record revise --project P REC-1 --level 0.9 --json
```

CLI 只写记录、不自动跑分析；要出 LC50 用 `toxlib analysis crosscheck-probit`
（见 `references/analysis.md`），或把记录带回 GUI LC50 表单查看。只填一侧（受试数 /
死亡数缺一行）的长表会在分析入口被成对校验拦下（不按 0 补）。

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
