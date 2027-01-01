# 环境暴露基准（exposure）与急性判据（acute）

## 环境暴露基准（exposure）

基准是 **append-only** 的文献值（介质 / 浓度 / 单位 / 采样点 / DOI）。换算把基准按
平衡分配 / Koc 经验式换成目标单位与倍数档，并默认落一条换算记录。

```bash
# 登记一条基准（append-only；默认写共享库）
toxlib exposure baseline-add --project P --compound CMP-1 --name "某化合物" \
  --medium sediment --concentration 5 --unit ug/kg --basis dry --site 某河 \
  --sampled-at 2026-10-01 --doi 10.1000/xyz --json

# 查
toxlib exposure baseline-list --project P --q 某 --site 某河 \
  --sampled-after 2026-01-01 --sampled-before 2026-12-31 \
  --layer project --json          # 可选 --layer project|shared，与 baseline-add 对齐
toxlib exposure baseline-show --project P ENV-1 --json
toxlib exposure baseline-ref ENV-1 --project P --exp EXP-1 --json   # 不给 --exp 则引用到 Study
toxlib exposure methods --json                                      # logKoc 经验式与核查状态

# 换算（默认落一条记录；--no-record 不落）
toxlib exposure convert --project P --baseline ENV-1 \
  --f-oc 0.02 --logkow 3.2 --method <formula_id> \
  --out-unit ug/l --multipliers 0.1,1,10,100 --json

# 换算记录
toxlib exposure records --project P --json
toxlib exposure record --project P <record_id> --json
```

- `--medium`：`water` / `sediment` / `pore_water` / `soil` / `biota`；
  `--basis`：`dry` / `wet`（质量比基准；单位后缀 `dw` / `ww` 才区分）。
- `baseline-add` 默认做 DOI 存在性校验；离线加 `--no-doi-check`（verdict 记 null）。
- `convert` 的 `--method` 用 `exposure methods` 列出的 logKoc 经验式 id；
  `--koc` 可直接给 Koc 跳过经验式；DOC 校正（`--doc`）要同时给 `--logkow`。
- **沉积物 / 土壤**（solid media）换算必须给 `--f-oc`，且给 `--koc` 或
  `--logkow` + `--method`；还要能确定干重 / 湿重（`--basis` 或基准自带）。
- `--out-unit` 默认 `ug/l`；`--multipliers` 默认 `0.1,1,10,100`。
- 基准默认写共享库；没设置共享库时加 `--shared PATH` 或 `--layer project`。
- 换算记录是**独立于实验记录**的一类（`exposure records` 查），不进 `records/`。
- `exposure convert --dry-run`：完成校验与换算后只返回预览（`dry_run:true`、`written:false`、
  `would_write:["baselines/"]`），**不落换算记录、不返回 record_id**；随后真跑成功。

## 急性毒性判据（acute）

```bash
toxlib acute check --project P --exp EXP-1 --json
```

- 对实验设计跑 **TG 202 参考判据**；**全部是 warning**，不阻断写入。
- **TG 202 不在 `rules` 内置规则列表里**：`rules list` 查不到、`rules show tg_202` 会报 `E_USAGE`；
  要拿 TG 202 判据（参考判据，不是标准原文）用 `acute check` 的 `findings`（如 `rule_id` / `source` /
  `message`）。
- 全局「默认不适用」规则集在设置 `acute.not_applicable_rules`
  （`toxlib settings set --set acute.not_applicable_rules='["..."]'`），`acute check` 会读它。
- 返回 `findings`、`summary`、`overrides`（设计里的覆盖理由）。
- 实验目的不是 `acute_toxicity` 时仍返回 findings，但额外带 `W_ACUTE_NOT_ACUTE` warning
  （提醒该判据只作参考；急性实验不带这条）。
- 急性设计字段（`route` / `phase` / `observation_hours` / `exposure_mode` /
  `renewal_frequency` / `animals_per_unit` / `vehicle` / `acute_enabled_rules` 等）
  由目的注册表声明，见 `references/experiment.md` 的「按目的显隐」。

### LC50 / probit 在哪

`acute check` **不算 LC50**。出 LC50 走：

- GUI：急性视图「LC50分析」或记录树「LC50结果录入」→ 两块宽表（受试数 / 死亡数）；
- CLI：`toxlib analysis crosscheck-probit --csv triplets.csv`
  （Python 与 R(drc) 互校，不落盘）。

详见 `references/analysis.md` 的「急性 probit / LC50」。
