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
| `--tables JSON\|FILE` | 多表数组 `[{"name"?, "rows": [...]}]`（b-1692 F6；与 `--data` 互斥） |
| `--variables JSON\|FILE` | 变量数组 `[{"name","value","unit"}]`（b-1692 F6） |
| `--formulas JSON\|FILE` | 公式数组 `[{"name","expression","unit"?,"table"?}]`（b-1692 F6） |
| `--exclusions JSON\|FILE` | 数据剔除标记数组 `[{"table","group","series"?,"replicate"?,"ordinal"?,"reason"?}]`（b-1692 F6） |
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
- **剂量 0 的对照不进 probit**（空白对照 BC / 溶剂对照 VC 无法取 log）：b-1604 F04 起随
  `kind=lc50` 记录存顶层 `lc50.controls`（可序列化数组，每项
  `{label, dose:0, unit?, ntested?, nsurvival?, note?}`；label 必填、dose 必须为 0、存活 ≤ 受试）；
  GUI LC50 面板可新增 / 删除 / 编辑这些对照，**probit 只看正剂量列，controls 不进拟合**。
  旧方案另记 `kind=general` 或用 `--notes` 说明仍兼容。
- **存活数录入模式（b-1604 F04）**：LC50 宽表「录入方式」可选「死亡数」（旧行为）或
  「存活数」——填每皿存活数，界面按 `死亡数 = 受试数 − 存活数` 换算并给出按列求和预览
  （存活不能大于受试、计数须为非负整数）；保存时顶层 `lc50` 可带 `entry_mode: "survival"`，
  但**长表仍只写受试数 / 死亡数**（probit 输入口径不变）。缺 `entry_mode` / `controls` 的旧记录兼容。
- **旧 1 行聚合记录拆分提示（b-1604 F04）**：打开 `kind=lc50` 记录时若设计有
  `replicates.biological > 1` 且长表只还原出 1 行（旧聚合记录），表单顶部提示「按重复拆分」；
  点击只改当前表单草稿（能整除的计数均分、不能整除的置空并提示手工补填），**不静默改原记录**，
  用户保存修订后才以新版本落盘。
- **照片 / 实验本按皿存活数 → LC50（b-1604 F04 约定，与 GUI 一致）**：每张照片或每皿记一个重复，
  宽表**行 = 重复（皿）**；录入方式选「存活数」（`entry_mode: "survival"`）时填每皿存活数，
  按 `死亡数 = 受试数 − 存活数`（受试数来自设计 `animals_per_unit`）换算并给出按列求和预览；
  长表落盘仍是 `受试数` / `死亡数` 两行（probit 输入口径不变）。**BC / VC 等剂量 0 对照不进
  LC50 长表**（`log(0)` 无定义），写记录顶层 `lc50.controls`（`{label, dose:0, unit?, ntested?,
  nsurvival?, note?}`，GUI 可编辑，**不进 probit 拟合**）或用 `--notes` / 另记一条 `kind=general`
  记录说明。旧 1 行聚合记录打开时若设计 `replicates.biological > 1` 会提示「按重复拆分」，
  只改表单草稿、保存修订才落新版本。
- **示例**：随包示例 `SAMPLE-ACUTE-01` 的 24/48/96 h 三条记录
  （`SAMPLE-REC-ACUTE-01-24H / -02-48H / -03-96H`）就是严格 `kind=lc50`：顶层
  `lc50={log_base:10, level:0.5}`，`data.csv` 只含正剂量组逐重复先受试数后死亡数两行
  （`unit=mg/l`、`sample`/`note` 留空），各自配一条 `probit` 分析（`SAMPLE-AN-ACUTE-01-24H` 等）。
  急性毒性实验的记录概览默认筛选与新建记录默认类型都是 `lc50`；旧的 `kind=general` 急性记录
  不自动迁移，仍可读 / 可编辑 / 在急性视图「LC50分析」中跑 probit。
- 顶层可选 `lc50` 对象 `{log_base, level, entry_mode?, controls?}`：`log_base` 是大于 1 的数或 `e`（自然对数），
  `level` 在 (0, 1) 之间（`0.1`=LC10、`0.5`=LC50、`0.9`=LC90）；`entry_mode` 取
  `death`（默认）/ `survival`；`controls` 是剂量 0 对照数组（不进 probit）。GUI LC50 表单新建默认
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

### 结构化字段：变量 / 公式 / 多表 / 剔除标记（b-1692 F6）

`record add` 与 `record revise` 都接受 `--variables` / `--formulas` / `--tables` /
`--exclusions` 四个旗标，值都是**内联 JSON 或 JSON 文件路径**，形状与 server
`experiment_record_add` / `experiment_record_revise`、GUI 记录表单、`record preprocess` 一致
（落盘走同一记录通道 `ExperimentRecordChannel.write/revise`，校验同源）：

| 旗标 | 形状 | 落盘位置 |
|:--|:--|:--|
| `--variables` | 常量数组 `[{"name":"conc","value":10,"unit":"µM"}]`（`value` 是数字、`name` 可作公式变量名） | `record.json` 顶层 `variables` |
| `--formulas` | 数组 `[{"name":"dose_signal","expression":"值/conc","unit":"1/µM","table":1}]`；`table` 是所属表号（缺省 1）；表达式用本表相对引用 `值` / `表N.值` 或变量名 | `record.json` 顶层 `formulas` |
| `--tables` | 多表数组 `[{"name":"甲","rows":[{group,series,value,unit,replicate,sample,note},…]}, …]`（也接受 `{表号: rows}` / 行数组的数组） | 表 1 → `data.csv`，表 N → `data.<N>.csv`；`record.json` 顶层 `tables`（仅 >1 张表时） |
| `--exclusions` | 数组 `[{"table":1,"group":"G1","series":"甲","replicate":"2","ordinal":1,"reason":"离群"}]`；必填 `table`（正整数，缺省 1）与 `group`，其它键可空 | `record.json` 顶层 `exclusions` |

```bash
toxlib record add --project P --exp EXP-1 --summary "F6 四旗标" \
  --tables '[{"name":"甲","rows":[{"group":"G1","series":"甲","value":10,"unit":"g","replicate":"1"}]},
             {"name":"乙","rows":[{"group":"G1","series":"乙","value":30,"unit":"g","replicate":"1"}]}]' \
  --variables '[{"name":"conc","value":2,"unit":"µM"}]' \
  --formulas '[{"name":"dose_signal","expression":"值/conc","unit":"1/µM","table":1}]' \
  --exclusions '[{"table":1,"group":"G1","series":"甲","replicate":"1","reason":"离群"}]' --json
toxlib record revise --project P REC-1 --variables '[{"name":"conc","value":4,"unit":"mM"}]' --json
```

- `record add`：四个旗标**只在给出时才落对应键**，不给保持旧形状（不写空数组 / 空表键）。
  `--tables` 与 `--data` 互斥（`E_USAGE`，二选一：多表用 `--tables`，单表用 `--data`）。
- `record revise`：**省略**某旗标沿用旧记录该字段；**给出则整体替换**对应字段（给空数组 `[]`
  表示清空该字段）。`--tables` 整体替换全部表（含多表记录），与 `--data` 互斥（`E_USAGE`）；
  原来「多表记录给 `--data` 拒绝」的逻辑保留（`--data` 只能替换单张表，要改多表用 `--tables`）。
- 校验与服务端同源（`core.design.preprocess` / `normalize_exclusions`）：坏 JSON → `E_SCHEMA_INVALID`
  （与 `--lc50` / `record preprocess` 同口径）；空串 / `null` / 形状非法 / 未知字段 / 名字冲突 /
  公式引用不存在的表 → `E_USAGE`；公式语法或求值错误 → `E_FORMULA`（hint「检查变量与公式」）。
- 公式求值校验（b-1715 F4）与 `record preprocess` 同一份 `compute_derived_rows`：给出公式时
  `record add` / `record revise` 的 `--dry-run` 与真实写入都先求值，GUI / API
  `experiment_record_add` / `experiment_record_revise` 走同一写入层同样拦截。未知变量（如
  `值/nope`）、除零（如 `值/0`）、未知字面量（如 `value/2`）→ `E_FORMULA`，失败零落盘
  （不建 `records/<id>/`、不改 `study.toxproj` 与归类）；**本表当前格为空只记 warning 跳过、
  不拒绝**，跨表 / 绝对引用指向空格或不存在的格才报 `E_FORMULA`。无公式不触发求值。
- `--dry-run` 同样校验这些旗标但不落盘；`record show --json` 回读 `record` 里的
  `variables` / `formulas` / `exclusions` 与 `tables[]`（每表 `index` / `name` / `rows` / `row_count`）。

### 查 / 导 / 修订

```bash
toxlib record list   --project P --exp EXP-1 --kind general --since 2026-12-01 \
                     --until 2026-12-31 --query 关键词 --json
toxlib record list   --project P --exp all --history --json   # 含被修订的旧版本
toxlib record show   --project P REC-1 --json
toxlib record show   --project P REC-1 --preview 5 --json     # 长表只回前 5 行（--preview 是整数）
toxlib record export --project P REC-1 --out REC-1.xlsx --json
toxlib record revise --project P REC-1 --summary "改正取样量" --timepoint 28 --notes "复核" --json
```

- `record list` 的 `--exp` 必填，取值是实验 id 或 `all`；默认只列**当前版本**，
  修订过的旧版本要加 `--history`。漏写 `--exp` 会得到 argparse 的 `E_USAGE`（`the following
  arguments are required: --exp`，无 hint），先补上再重试。
- `record show` 支持当前版本与历史版本 id；`--preview N` 是**整数**（默认 10，须写成
  `--preview 5`；裸 `--preview` 会触发 argparse `E_USAGE`），只回长表首部，省 token。
- `record show --json` 附带归类信息 `group_id` 与 `group`（归类名；未归类为空串），与 GUI 记录树同一份
  `record_groups.json`（`assignments[record_id] → 归类名`，b-1690）。`record list` 输出保持与 GUI
  `GET /api/records` 逐字段一致（不加归类键）；批量归属用 `record group list --json` 的 `assignments`。
- `record export` **必须给 `--out`**（`.xlsx`）；按指标分 sheet；目标已存在且没给 `--force`
  退 1 `E_OUTPUT_EXISTS`（与 `plate export` 一致）。
- `record revise`：**只增不改**。修订会生成**新的 `record_id`**，新版本记录里 `supersedes`
  指向旧 id，旧版本不删；`record show --json` 顶层返回 `supersedes`（来自 `manifest`；首版 `null`，
  修订版为旧 id，与 `record list --history` 同源），`record revise` 返回字段名仍是 `revises`；
  GUI `GET /api/record` 目前不含 `supersedes`（查修订链用 CLI `record show` 或 `record list --history`）。
  没显式给的字段沿用旧版本（含 `--timepoint` / `--notes`）；
  `--data` 重给长表才替换。`--record-ref` 给出时**整体替换**旧关联，省略沿用旧版本。
  b-1692 F6 起 `--variables` / `--formulas` / `--tables` / `--exclusions` 同样「省略沿用、
  给出整体替换」（详见上文「结构化字段」小节）。
  `record list` 默认只列当前版本（旧版不出现），要查旧版加 `--history` 或用旧 id `record show`。
  CLI 修订不会改动已打开的 GUI 记录表单：`ui state` 里 `records` 的 `formOpen` / `editingId`
  （以及 GUI 标签 key）仍停在旧 id、草稿仍是旧内容——修订后请提醒用户关闭并重新打开该记录，
  避免旧草稿保存后再写一条回退版本。

### 记录归类（record group，b-1690）

记录归类文件夹存在项目根 `record_groups.json`（单层、按实验作用域；记录本身不可变，归类不进
`record.json`）。CLI 与 GUI 记录树同一实现（`server.record_groups_post()`，项目写锁 + 原子写），
不再需要手改这个 sidecar 文件。

```bash
toxlib record group list --project P --json
toxlib record group create --project P --exp EXP-1 --name "第一批" --json
toxlib record group rename --project P --id g-xxxx --name "新名称" --json
toxlib record group assign --project P --record REC-1 --group g-xxxx --json
toxlib record group assign --project P --record REC-1 --clear --json
toxlib record group reorder --project P --exp EXP-1 --ids g-bbb,g-aaa --json
toxlib record group delete --project P --id g-xxxx --json
```

- `group list` 返回 `{schema_version, groups, assignments}`（`groups[]` 每项
  `{id, experiment, name, order}`；`assignments` 是 `记录 id → 归类 id`）；文件缺失 / 坏文件按空归类处理。
- `group create` 必须给 `--exp` 与 `--name`（名称 ≤100 字；空名 / 缺实验 `E_USAGE`），
  实验不存在报 `E_NOT_FOUND`（带 exp id；不写 `record_groups.json`，文件不存在时不创建），
  校验通过后把归类加到该实验末尾。同实验下归类**不允许重名**（去空白后比较）→ `E_USAGE`，
  失败不写盘；不同实验可以同名。
- `group rename` / `group delete` 用 `--id`；归类不存在报 `E_USAGE`。`rename` 同样拒绝同实验
  同名（改成自己旧名视为不变，允许）。删除归类时其内记录回未分类（对应 `assignments` 清除），
  记录本身不动；删除后**同实验剩余归类按原相对顺序重排 `order` 0..n-1**（其他实验不动）。
- `group assign` 用 `--record` + `--group`（或 `--clear` 移出归类，两者互斥必选其一）：
  - 记录不存在报 `E_NOT_FOUND`；归类不存在报 `E_USAGE`；
  - 归类与记录必须同实验（跨实验 `E_USAGE`，hint「只能把记录归入同一实验的归类」）；
  - 修订（revise）产生新记录 id 时归类由服务端自动继承给新 id。
- `group reorder` 要 `--exp` 与 `--ids`（该实验全部归类 id 的一个排列，逗号分隔，可重复给 `--ids`；
  漏项 / 重复 / 含其他实验归类报 `E_USAGE`，不改文件）。
- 写动作不支持 `--dry-run`（给了报 `E_USAGE`，不写盘）。`record show --json` 读侧附带 `group_id` /
  `group`（未归类为空串）；`record list` 不加归类键（与 GUI 列表逐字段一致），批量归属看 `group list`
  返回的 `assignments`。

### 仅 GUI / 延后项（b-1694 F1 核对）

记录相关能力里 CLI **已覆盖**的（别再当成缺口）：记录新增 / 修订（含 `--variables` /
`--formulas` / `--tables` / `--exclusions` 结构化字段，b-1692 F6，见上文「结构化字段」小节）、
记录归类（`record group`，b-1690，见上文「记录归类」小节）、素材库（`asset`，见
`references/library.md` 的「素材库」小节）、溶液产物列出 / 读回（`solution list` /
`solution show`，见 `references/library.md` 的「溶液产物发布」小节）。

下面几项仍是 **仅 GUI / 不做 / 延后**，不要在 CLI 里找等价命令：

| 能力 | 现状 | 说明 |
|:--|:--|:--|
| 关联 `refs` 写回（关联板 / 关联试剂 / 关联化合物 / 关联记录） | **N3 延后** | `ui-inspector.draft.apply` 对 `refs` 只读（`E_READ_ONLY_FIELD`）；落库走 `record add` / `record revise` 的 `--plate` / `--reagent` / `--entity` / `--record-ref`（见 `references/plugin.md`） |
| 四视图草稿写回（`drafts.project` / `drafts.design` / `drafts.analysis` / `drafts.board`） | **N8 延后** | `ui state` 里的 `drafts.*` 是只读快照；改数据走对应视图的数据 CLI（视图映射表见 `references/plugin.md`） |
| 「进入 Prism 修改图」（`analysis-toolkit.build-prism`） | **F10 不计划实现（已取消）**，仅 GUI | 目前仅 GUI 另存为；CLI 用 `analysis export --format prism` 只导出数据表 zip（不含分析节点，见 `references/analysis.md`） |

### 派生 / 预处理（只读）

```bash
toxlib record preprocess --project P --record REC-1 --json
toxlib record preprocess --project P --data long.csv \
  --variables '[{"name":"conc","value":10,"unit":"µM"}]' \
  --formulas '[{"name":"dose_signal","expression":"值/conc","unit":"1/µM","table":1}]' --json
```

- 二选一：`--record RECORD_ID` 读已存记录，或 `--data FILE` 读一份长表。
- `--variables` 形状是**常量数组** `[{"name":"conc","value":10,"unit":"µM"}]`（`value` 是数字，
  不是表达式；`name` 可作公式变量名）。
- `--formulas` 形状是**数组** `[{"name":"...","expression":"...","unit":"...","table":1}]`
  （没有 `derived` 包裹、没有 `series`/`expr` 键；`table` 缺省 1）。表达式用本表相对引用
  `值` / `表N.值`（如 `表1.值`、`表2.值`）或变量名，**不是**英文 `value`；写 `value` 会被当未知变量。
- `--variables` / `--formulas` 接受**内联 JSON 或 JSON 文件**；公式当场校验并返回派生预览。
  公式形状 / 语法错不会改退出码为 1（服务端仍 200、错误在 `data.error_code=E_FORMULA`），
  需要看 `data.error_code` 判断是否通过。
- **只读**：不写记录目录、不落盘。要落库用 `record add` / `record revise` 的
  `--variables` / `--formulas`（以及 `--tables` / `--exclusions`）旗标（b-1692 F6，见上文
  「结构化字段」小节）；本命令只做校验与派生预览。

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
- **需要预览时先 `--dry-run`**：只解析并返回每块的 `matched / unmatched / unmapped / missing_in_result`
  （`data.qc`）与完整告警码（`warnings[]`：`W_INSTRUMENT_UNMATCHED` / `W_ANTIOXIDANT` /
  `W_INSTRUMENT_UNMAPPED` 等），不写盘。板上没分组的孔对不上，先 `plate assign`。
- 示例项目里 `assets/library/excel/酶活性检测原始数据.xlsx` 是通用 96 孔 A450 演示文件，
  与 BCA 板 `SAMPLE-PLATE-ANTIOX`（A562、42 孔）**不配套**：拿它导入会在预览/提交都报
  `W_ANTIOXIDANT`（负浓度）与 `W_INSTRUMENT_UNMATCHED`（54 孔不在板上）。配套示例文件是
  `BCA吸光度原始数据.xlsx`（`SAMPLE-PLATE-ANTIOX`）以及 `SOD/MDA/CAT/GPx吸光度原始数据.xlsx`
  对应各自的 `SAMPLE-PLATE-ANTIOX-*` 板。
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
| `command` / `calc_version` / `error` | 可选溯源信息；**`calc_version` 必须是对象**（键值均字符串，如 `{"core":"<版本号>"}`）；传字符串等非对象形状退 1 `E_SCHEMA_INVALID`，`hint` 给示例 `{"core":"<版本号>"}` |
| `assays` / `assay`、`treatnum` / `treat`、`units`、`bio` / `bio_repeats`（即 `RUN_PLAN_KEYS` 七键） | 试剂计划的显式输入（与 GUI「保存为运行记录」同形）；这 7 键里带任一键才触发显式输入路径，按输入计算并产出 `reagent-plan.json`（kind=`reagent-plan`）。`repeats` / `tche`、`include_standard_curve` 只是显式路径的修饰参数：仅在已由上述 7 键之一触发显式路径时生效；单独出现（不含 7 键之一）按实验设计重算，不触发显式路径。若实验目的为 qPCR 且未带显式键，按设计产出 `qpcr-prep.json`（kind=`qpcr-prep`） |

- `--output FILE` 会把 payload 原文复制进 run 目录当一个产物（与计划产物并存）；它在 manifest `outputs[].kind` 里始终标 `payload`，不随计划产物的 kind 改变。`--output` 的文件名（basename）**不得与自动生成的产物同名**（`reagent-plan.json` / `qpcr-prep.json` / `acute-design.json`）：同名会退 1 `E_USAGE`（hint 提示换名）且不写 run（b-1682）。同名按文件系统等价归一比较：忽略大小写、忽略尾随点/空格，子目录写法取 basename（b-1684）。
- 计划产物（与 GUI「保存为运行记录」同一实现）：
  - payload 带上述 7 个显式计划输入键之一 → 落 `reagent-plan.json`（或 qPCR 目的按设计落 `qpcr-prep.json`）；
  - payload 不带计划输入键但实验设计可算 → 按实验设计重算，计数目的落 `reagent-plan.json`，
    qPCR 目的落 `qpcr-prep.json`；
  - 都没有（无设计 / 目的无试剂计划）→ 维持 payload 原样分支，无计划产物（`output_kind=payload`）。
- `run list` 用 `--exp` 过滤、`--limit` 截断；`run show` 默认返回 manifest 与 `outputs_available`。
  - `--manifest` 只返回 manifest（不含 `outputs_available`）；`--outputs` 只返回产物清单列表
    （每项 `name`（basename）/ `path` / `size` / `sha256` / `kind` / `available` / `text`；
    `kind` 取 manifest `outputs[].kind`，缺省 / 泛型 `output` 时按产物名推断：`reagent-plan.json` →
    `reagent-plan`、`qpcr-prep.json` → `qpcr-prep`、`acute-design.json` → `acute-design`，其余按后缀）。
    `--manifest` 与 `--outputs` 同时给退 1 `E_USAGE`。
  - `run show <run_id> --project P --output NAME [--out FILE] [--force] --json`（b-1688）：查看 / 导出单个产物。
    `NAME` 必须是 run outputs 里的 basename（含路径分隔符 / `..` / 空退 1 `E_USAGE`；合法名但不在 run 里退 1 `E_NOT_FOUND`）。
    不给 `--out` 时把文本内容写 stdout（`--json` 放在 `data.content`，附 `name` / `size` / `sha256`）；
    非 UTF-8 产物要求 `--out`，否则退 1 `E_USAGE`。给 `--out` 时复制原始字节，返回
    `{name, out, size, sha256}`（目标已存在需 `--force`，否则 `E_OUTPUT_EXISTS`）。
  - `run show <run_id> --project P --plan --json`：返回本次 run 的计划产物列表（每项 `name` / `kind` / `content`，
    只取 `kind ∈ {reagent-plan, qpcr-prep}`），没有计划产物退 1 `E_NOT_FOUND`。
  - 错误码：`run_id` 格式不合法 → 退 1 `E_USAGE`；格式合法但不存在 → 退 1 `E_RUN_NOT_FOUND`。
- 急性毒性目的的实验会额外生成 `acute-design` 产物。
- run 不可变：要改结果就发新 run 或修订 record，不要试图改 run 目录。
- **需要预览时先 `--dry-run`**：校验输入文件存在与计划输入合法性（非法计划输入同样报错），返回
  `would_write` 与将产出的 `outputs`，不发布、不写盘。
