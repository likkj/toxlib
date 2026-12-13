# 项目（project）

一个 toxlib 项目 = 一个目录 + 根下的 `study.toxproj`。实验、板、记录、run、分析都
挂在这个根下；跨项目共享的东西（实体库、内置规则）不在这里。

## 命令

```bash
# 新建（DIR 是位置参数；--study-id 必填）
toxlib project init DIR --study-id STUDY-1 --title "某某研究" --purpose "一句话目的" --json

# 查看
toxlib project info --project DIR --json

# 修改项目级字段（至少给一个；与 GUI 项目页同一白名单）
toxlib project set --project DIR --title "某某研究（修订）" --purpose "一句话目的" \
  --compound-name "受试物" --compound-entity CMP-1 \
  --ethics "2026-A-001" --site "某实验室" \
  --period-start 2026-12-01 --period-end 2026-12-31 \
  --background-json '{"problem":"...","objective":"...","hypothesis":"...","assessment_endpoints":["MDA"]}' \
  --json
```

`project init` 会在目录里写 `study.toxproj`、几个子目录和一份 `.gitignore`，
并把项目登记到本机最近项目列表（GUI 用；CLI **不**依赖它）。

### `project set` 的字段

| 参数 | 说明 |
|:--|:--|
| `--study-id` / `--title` / `--purpose` | 研究编号 / 标题 / 目的 |
| `--compound-name` / `--compound-entity` | 受试物名称 / 关联化合物库条目 id（传空串取消关联） |
| `--ethics` / `--site` | 伦理审批号 / 实验地点 |
| `--period-start` / `--period-end` | 研究周期，`YYYY-MM-DD` |
| `--background` / `--background-json` | 研究背景：自由文本，或结构化 JSON（`problem` / `objective` / `hypothesis` / `assessment_endpoints`）；**二选一** |
| `--rationale` / `--rationale-json` | 立足点，子项同 `background`；**二选一** |

- 一个字段都不给 → `E_USAGE`；写入前校验，失败 `E_SCHEMA_INVALID` 且不落盘。
- `--dry-run` 只返回 `changed` / `would_write`，不写 `study.toxproj`。
- 受试物没关联化合物库条目时给 warning `W_COMPOUND_UNLINKED`（不是失败）。

## 目录形状（读代码与排障时用）

```
<项目根>/
  study.toxproj            # 项目清单：study_id / 实验索引 / 版本
  experiments/             # 一实验一文件
  plates/                  # 板是独立对象，不跟着实验走
  library/                 # compounds/ reagents/ designs/ 项目层库
  assets/                  # 记录照片等附件
  runs/                    # 每次「运行」一个不可变目录
  records/                 # 实验记录（首次录记录时创建；可修订，只增不改）
  analysis/                # 分析产物（首次分析时创建）：analysis/<analysis_id>/
  .toxlocal/backups/       # 覆盖写之前的备份轮转
```

- **板独立**：一块板可以挂到多个实验；从实验上移走（`plate detach`）不会删板文件。
- **run 不可变**：发布后不改；修订的是 `record`，不是 run。
- `assets/` 由 `record add --photo` 复制进来并记 sha256。

## 规则

- 项目路径只从 `--project` / `TOXLIB_PROJECT` 来；不存在默认项目。
- 不要手改 `study.toxproj` 或子目录 JSON——重建索引/校验都走 CLI。
- 项目目录可以放任何位置；运行数据不进代码仓。
