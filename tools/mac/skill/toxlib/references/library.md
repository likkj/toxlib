# 库与参考（compound / reagent / solution / asset / assay / rules）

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
  --solvent DMSO --solvent-conc 100 --solvent-unit "vol%" \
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

`reagent add --dry-run` 完成重复编号 / 实体 / 单位校验后只返回 `{dry_run:true, written:false,
would_write:["library/reagents/<id>.json","study.toxproj"]}`，不写文件、随后真写不撞 `E_DUPLICATE`。
`--conc` / `--volume-ml` 必须 > 0；`--unit` 支持 `mg/ml`、`mg/l`、`ug/ml`、`g/l`、
`M`、`mM`、`uM`、`nM`、`pM`、`w/v%`、`wt%`、`vol%`。`--solvent-unit` 用同一套浓度单位：液体助溶剂写
`"vol%"`（不是 `"%"`，`"%"` 报 `E_CALC_INVALID` 未知浓度单位）。`--prepared-on` 省略取今天；
`--expires-on` 记有效期。`reagent update` 的用户类实现是 `server.reagent_update()`。

### 计算器（不写项目数据）

```bash
# 按检测项与处理数估算要多少试剂 / 孔（纯计数模式，无 --exp）
toxlib reagent plan --project P --assay BCA --assay MDA --treatnum 5 --bio 3 --tche 3 --json

# 按实验目的 / 设计出计划（与 GUI「计算试剂」页同源）
toxlib reagent plan --project P --exp SAMPLE-ANTIOX-01 --json
toxlib reagent plan --project P --exp SAMPLE-QPCR-01 --json   # qPCR → qpcr-prep 配液段

# 导出 HTML / Markdown（与 GUI 导出 / 打印同源）
toxlib reagent plan --project P --exp SAMPLE-ANTIOX-01 --format md --out plan.md --json

# 母液配制：由目标浓度与体积算溶质 / 溶剂用量
toxlib reagent solve --conc 10 --unit mM --volume-ml 10 --solute-state solid --mw 220.98 --json

# 浓度单位换算（质量 ↔ 物质的量要 --mw；vol% 参与要 --density）
toxlib reagent convert --value 10 --from mM --to ug/ml --mw 220.98 --json

# 稀释：由母液配目标浓度；--steps 给连续稀释序列（如 1:10,1:100）
toxlib reagent dilute --stock 10 --stock-unit mM --target 100 --target-unit uM \
  --volume-ml 1 --json
```

- 无 `--exp`：纯计数模式（旧行为不变）。`--assay` 可重复（默认 `BCA`）；`--tche` 是技术重复数
  （注意拼写）；`--units` 可给孔数口径；`--include-standard-curve` 默认开，`--no-standard-curve` 关。
- 有 `--exp <EXP_ID>`：按该实验的目的 / 设计计算（与 GUI `/api/reagent/plan` 同一实现）：
  - 目的为 qPCR（配液段 `qpcr-prep`）：**忽略**计数参数，按实验设计出 qpcr-prep 配液段
    （`rna_dilution` / `primer_dilution` / `master_mix`，RNA 稀释取该实验最新 RNA 记录）；
  - `--primer-volume-ul FLOAT`（b-1688）：手填 qPCR **引物工作液体积**（µL，必须 > 0 否则 `E_USAGE`），
    写入 `primer_dilution.final_volume_ul`（`volume_source=manual`），`--format md|html` 导出同一份计划；
    未给时保持按总孔数自动算；仅 qPCR 目的 / 设计路径生效，非 qPCR 实验或无 `--exp` 时给该旗标报 `E_USAGE`；
  - 非 qPCR 且**未给**任何计数参数：按实验设计算（处理数 = 设计组数，生物学 / 技术重复与
    有效指标取自实验设计）；
  - 非 qPCR 且给了任一计数参数（`--assay` / `--treatnum` / `--units` / `--bio` / `--tche` /
    `--include-standard-curve` / `--no-standard-curve`）：走显式计数输入（与 GUI 显式输入同源，
    带实验设计组；缺处理数报 `E_USAGE`）；
  - 实验不存在报 `E_EXP_NOT_FOUND`；设计不足（缺处理数 / 重复 / 指标或目的无试剂计划）报 `E_USAGE`；
  - `--format html` / `--format md` 导出：qPCR 配液段走独立渲染，其余与 GUI 同源。
- `reagent solve` 的 `--solute-state` 取 `solid` / `liquid`；liquid 时 `--density` 必填；
  摩尔浓度必填 `--mw`；`--purity` 默认 100（用量按纯度折算）；助溶剂用 `--cosolvent` /
  `--cosolvent-pct`。
- `reagent dilute` 单步时 `--target` / `--target-unit` 必填；多步 `--steps` 时可省略。

#### 计算试剂页按钮 ↔ CLI 命令

| GUI「计算试剂」页按钮 / 能力 | CLI 等价命令 | 说明 |
|:--|:--|:--|
| 计算 | `toxlib reagent plan --project P --exp EXP --json` | qPCR 目的出 `qpcr-prep`（可加 `--primer-volume-ul FLOAT` 手填引物工作液体积）；非 qPCR 按设计或显式计数参数出 count 计划；无 `--exp` 只能计数模式 |
| 写回实验设计 | `toxlib experiment design set --project P --exp EXP --treatnum N --bio N --tech N --json` | 把处理数 / 生物学重复 / 技术重复写回实验设计（与 GUI 同一实现） |
| 保存为运行记录 | `toxlib run record --project P --exp EXP --payload run.json --json` | payload 带显式计划输入键之一（`assays` / `assay` / `treatnum` / `treat` / `units` / `bio` / `bio_repeats`，即 `RUN_PLAN_KEYS` 七键）或实验有可算设计时，产出 `reagent-plan.json` 或 `qpcr-prep.json`；`repeats` / `tche` / `include_standard_curve` 只在已触发显式路径时生效，单独出现按设计重算；`--output` 的 payload 原文仍保留（manifest `kind=payload`）；`--output` 不得与自动生成的产物同名（`reagent-plan.json` / `qpcr-prep.json` / `acute-design.json`），同名退 1 `E_USAGE` 且不写 run（b-1682；按文件系统等价归一比较：忽略大小写、忽略尾随点/空格，b-1684） |
| 导出 HTML / Markdown / 打印 | `toxlib reagent plan --project P --exp EXP --format md --out FILE` | `--format html` 或 `md`；与 GUI `/api/reagent/export` 同源 |
| 溶液计算器：配制 / 换算 / 稀释 | `toxlib reagent solve` / `convert` / `dilute` | 只算不落盘 |
| 发布产物 | `toxlib solution publish --project P ...` | 见下节：落 `<项目>/baselines/sol-<UTC时间戳>-<6位hex>/` |
| 列出 / 读回已发布产物（「从溶液配制导入」预填来源） | `toxlib solution list --project P --json` / `toxlib solution show --project P RECORD_ID --json` | 只读；`show` 返回 `reagent_prefill` 可对照 `reagent add` 参数；见下节 |

已知缺口：
- 「保存为运行记录」没有独立子命令，用 `run record --payload` 表达；GUI 的 payload 形状见上表。
- `solution publish` 只发布「配制」产物，稀释 / 换算产物仍不落盘；已发布的配制产物用 `solution list` / `solution show` 列出与读回。

### 溶液产物发布（solution）

```bash
toxlib solution publish --project P --conc 10 --unit mM --volume-ml 10 \
  --solute-state solid --mw 220.98 --solvent DMSO --json
toxlib solution list --project P --limit 20 --json
toxlib solution show --project P sol-20270101T000000Z-abc123 --json
```

`solution publish` 计算并落一份**配制产物**（不写试剂库），用户类实现是
`server.solution_publish()`。参数与 `reagent solve` 同形（`--conc` / `--unit` /
`--volume-ml` / `--solute-state` / `--mw` / `--density` / `--solvent-density` / `--purity` /
`--solvent` / `--cosolvent` / `--cosolvent-pct`）。

- 落盘位置：项目内 `baselines/sol-<UTC时间戳>-<6位hex>/`（记录 id 形如 `sol-<UTC时间戳>-<6位hex>`），
  目录内含 `record.json`（`kind=solution_prep`，含输入、结果与试剂预填）与 `manifest.json`
  （artifacts + sha256）。staging → rename 原子落盘后文件设为**只读**。
- `solution list`（b-1688）薄封装 `server.solution_records()`：返回 `{records, total}`，每条含
  `record_id` / `created_at` / `calc_version` / `mode` / `input` / `result` / `reagent_prefill`；
  只列 `mode=prepare` 的产物；`--limit N` 截断（`total` 仍是截断前总数）；空库返回空 `records`、退出 0。
- `solution show <record_id>`（b-1688）读回一条产物（同字段 + `path` / `manifest`）；
  `record_id` 只接受 `baselines/` 下已存在的 `sol-*` 目录名——含路径分隔符 / `..` / 点开头 /
  非 `sol-*` 一律退 1 `E_USAGE`，合法但不存在退 1 `E_NOT_FOUND`。
  对应 GUI「从溶液配制导入」：取 `reagent_prefill` 的 `kind` / `conc` / `unit` / `solvent` /
  `volume_ml`，按需走 `toxlib reagent add` 落试剂库。
- **只读、不进试剂库、不写 `study.toxproj`**：不改 reagents / study；要改就重新发布一份新产物。
- **不支持 `--dry-run`**（没有预览实现，给了报 `E_USAGE`）；先试算请用 `reagent solve`。
- 与 `reagent solve` 的区别：`reagent solve` 只计算、不落盘；`solution publish` 计算后把产物
  落进项目 `baselines/`（`--dry-run` 仅 `reagent plan --format ... --out` 导出分支支持）。

## 素材库（asset，b-1690）

项目素材库 = `study.assets`（AssetRef 登记）+ 项目根 `asset_folders.json`（归类 / 别名 / 移出）。
CLI 与 GUI 素材库视图同一实现（`server.assets_library_upload()` / `assets_folders_post()`，项目写锁 + 原子写）。

```bash
# 列表（三类素材 / 归类 / 别名 / 已移出）
toxlib asset list --project P --json

# 上传 / 登记（落 assets/library/<类别>/，登记 study.assets；可上传后直接归入归类）
toxlib asset add --project P --file /abs/path/数据.xlsx --folder af-xxxx --json
toxlib asset add --project P --data-base64 "$B64" --filename 数据.csv --json

# 归类文件夹（按素材类别作用域：image / excel / other）
toxlib asset folder create --project P --category excel --name "酶活" --json
toxlib asset folder rename --project P --id af-xxxx --name "酶活改名" --json
toxlib asset folder assign --project P --asset assets/library/excel/BCA.xlsx --folder af-xxxx --json
toxlib asset folder assign --project P --asset assets/library/excel/BCA.xlsx --clear --json
toxlib asset folder reorder --project P --category excel --ids af-bbb,af-aaa --json
toxlib asset folder delete --project P --id af-xxxx --json

# 别名（只改显示名，不改盘上文件名；空串清除）与移出素材库
toxlib asset alias --project P --asset assets/library/excel/BCA.xlsx --alias "BCA标准曲线" --json
toxlib asset remove --project P --asset assets/library/excel/BCA.xlsx --json
```

- **类别由扩展名派生**（不落盘覆盖）：`image`（png / jpg / jpeg / gif / webp / bmp / svg）、
  `excel`（xls / xlsx / xlsm / csv / tsv）、`other`（其余）。上传文件落到
  `assets/library/<类别>/<原文件名>`；同名同 sha256 复用不重写，同名不同内容加 `-1` / `-2` 后缀，绝不覆盖。
- `asset add` 二选一：`--file PATH`（**源文件绝对路径**；相对路径 `E_USAGE`，不存在 `E_IO` 退 2）
  或 `--data-base64 B64 --filename NAME`（缺 `--filename` / 非法 base64 `E_USAGE`）；两者同时给 `E_USAGE`。
  大小上限 64MB（超限 `E_USAGE`，空文件拒收）；可选 `--folder FOLDER_ID` 上传后直接归入归类——
  归类不存在或**类别与扩展名派生类别不一致**报 `E_USAGE`。成功返回
  `{asset: {path, name, alias, display_name, sha256, kind, added_at, category, folder_id}, copied, folder_id}`。
- `asset list` 返回 `{assets, folders, categories, removed}`：`assets[]` 每项
  `{path, name, alias, display_name, category, folder_id, sha256, kind, added_at}`
  （`study.assets` 减去已移出；`path` 是项目内相对路径，也是其他 asset 命令的 `--asset` 取值）；
  `folders[]` 每项 `{id, name, category, order}`；`categories` 是三类 `{id, label}`；`removed` 是已移出路径列表。
  读侧按 `study.assets` 过滤历史脏条目（未登记路径的归属 / 别名 / 已移出不再透出，不因旧脏数据报错）。
- `--asset` 合法取值（b-1715 F5）：项目内相对路径、位于 `assets/` 下、不含 `..` 段、已登记在
  `study.assets` 且磁盘文件存在（即 `asset list` 的 `assets[].path`）。空串 / 绝对路径 /
  含 `..` / 越出项目根 / 不在 `assets/` 下 → `E_USAGE`；合法形状但未登记或磁盘不存在 →
  `E_NOT_FOUND`；校验失败 `asset_folders.json` 字节不变、不落盘。
- `asset folder create` 的 `--category` 取 `image` / `excel` / `other`（闭集，其他值 `E_USAGE`）；
  `rename` / `delete` 用 `--id`（归类不存在 `E_USAGE`）；删除归类时其内素材回未分类，素材本身不动。
- `asset folder assign` 用 `--asset` + `--folder`（或 `--clear` 移出归类，两者互斥必选其一）：
  只能把素材归入**同类别**的归类，跨类别 / 归类不存在 / 素材已移出报 `E_USAGE`。
- `asset folder reorder` 要 `--category` 与 `--ids`（该类别全部归类 id 的一个排列，逗号分隔，可重复给
  `--ids`；漏项 / 重复 / 跨类别报 `E_USAGE`）。
- `asset alias` 的 `--alias` 只改显示名（`display_name = alias or name`），盘上文件名与记录引用不变；
  `--alias ""` 清除别名；已移出素材库的素材报 `E_USAGE`（与 assign 同口径）。
- `asset remove` 只把素材记入 `asset_folders.json` 的 `removed`（隐藏于库视图，清归属 / 别名），
  **不删磁盘文件、不从 `study.assets` 注销**，已引用它的记录保持可用；已移出素材不能再 assign（`E_USAGE`），
  再次 remove 同一已移出素材幂等返回成功。
  **可逆**：再次 `asset add --file <库内该文件绝对路径>` 即恢复（同 sha256 复用，`copied:false`，不重复登记 `study.assets`）。
- 写动作（`add` / `folder` 各动词 / `alias` / `remove`）不支持 `--dry-run`（给了报 `E_USAGE`，不写盘）。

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
