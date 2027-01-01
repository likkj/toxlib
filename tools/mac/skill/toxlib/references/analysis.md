# 分析（analysis）与外部命令（external）

分析跑在**实验记录的长表**上，产物落 `<项目根>/analysis/<analysis_id>/`；与 `run` 同层、
独立对象，不进 run。外部命令是给受管进程用的，不碰项目数据。

## 分析

### 选方法与图型（先图后方法）

跑分析前先读仓库 `docs/references/analysis_choice_index.md` 按数据形状 × 目标选卡，不要把整库塞进上下文：

1. 读 `docs/references/analysis_choice_index.md`（一页索引：数据形状 × 目标表 + 决策树 + 卡片索引）。
2. 按数据形状（wide/grouped/xy/long/table）、设计（独立/配对/重复/剂量/时间-事件）、结局类型与 n，选出 1–2 个方法卡 id 与对应图表卡 id。
3. **先读图表卡**：仓库 `docs/references/analysis_chart_cards.md` 对应章节（图型、编码、标注、配色、反模式）。
4. **再读方法卡**：仓库 `docs/references/analysis_method_cards.md` 对应章节（前提假设、备选、报告清单、陷阱、refs）。
5. 用卡片的 `toxlib_method` 调 `toxlib analysis run --project <项目根> --method <key> --record <记录ID> --json`；`in_toxlib=false` 的方法族没有 toxlib key，给卡内替代与文献，**不得虚构 `--method`**。
6. 卡片真源是仓库 `docs/references/analysis_cards.json`（方法卡 + 图表卡）与 `docs/references/analysis_graph.json`（知识图谱）；只读需要的 1–2 张卡，禁止把全部卡片或文献清单塞进上下文。`refs[].pdf=false` / `status=no_pdf` 表示该条无 PDF 附件，不得声称可读原文。

```bash
toxlib analysis run --project P --method t_test \
  --record REC-1 --record REC-2 --series 值 --test welch --alpha 0.05 --json

toxlib analysis run --project P --method dose_response \
  --record REC-DOSE --model LL.4 --reference curve1 --timeout 120 --json

# 慢性跨时点：按 组别 × 时点 分组
toxlib analysis run --project P --method multiple_comparison \
  --record REC-28 --series SOD --test tukey --group-by group,sample --json
```

- `--method` 必填；`--record` 至少一条，可重复；多指标记录必须给 `--series`。
- `--exp` 可选：校验这些记录确实属于该实验。
- `--analysis-id` 可指定产物目录名（默认自动生成）；`--no-figure` 不出 SVG。
- `--group-by`：分组列，逗号分隔（默认 `group`；缺省时若所选 series 的行内 sample 有 ≥2 个不同非空值会自动按 group,sample 分组；需要仅按 group 请显式 --group-by group；慢性跨时点用 `group,sample`）。
- `--groups G1,G2`（b-1604 F17③）：只保留这些组（逗号分隔，可重复如 `--groups A --groups B`）。
  过滤发生在派生 / 拆分之后、分析后端之前；`manifest.params.groups` 记录本次选组。
  未知组报 `E_ENTITY_NOT_FOUND`（hint 列可用组）；过滤后不满足方法要求（如 `t_test` 只剩 1 组）
  仍走既有结构化错误 `E_SCHEMA_INVALID`。不给 `--groups` 行为不变。
  典型用法：一条多组记录只要其中两组跑 `t_test`，无需另建记录：
  `toxlib analysis run --project P --method t_test --record REC --series 值 --groups A,B --test welch --json`
  匹配口径同 `--group-by` 的组合标签（缺省时按 group 或自动拆分的 group,sample 组合标签；只按 group 请显式 --group-by group）。
- `--param K=V` 可重复：与 GUI 的 params 等价，值能按 JSON 解析就按 JSON；插件专属参数
  原样转交，内置后端拼错参数会报 `E_USAGE` 并列出可用键。
- 同一 `analysis_id` 目录已存在会拒绝（分析产物不可覆盖）。
- `--dry-run`：完成记录校验、统计与结果拼装后返回预览 `{analysis_id, method, dry_run:true,
  written:false, would_write:["analysis/<id>/"], result, ...}`，**不建 analysis 目录、不写
  task-status**；随后真写同一个 `--analysis-id` 成功。

### 按数据场景选方法（速查；卡片索引见 `docs/references/analysis_choice_index.md`）

- **恰好 2 组**比较：`t_test`（`--test student|welch`，默认 welch）；不满足正态 / 小样本或
  有序数据用 `--test mannwhitney`（或 `rank_test --test mannwhitney`）；配对用
  `--param design=paired`。多组记录只取两组用 `--groups G1,G2`。
- **≥3 组**：先 `normality` + `variance_homogeneity`；正态且方差齐 → `anova`
  （内嵌多重比较 `--param mc_question=all --param mc_test=tukey` / `control`+`--param mc_control=<组>`）；
  方差不齐 → `anova --param equal_var=false`（或 `multiple_comparison --test games_howell`）；
  非正态 → `rank_test --test kruskal` + `multiple_comparison --test dunn`。
- **配对 / 重复测量**：`--param design=paired`（ANOVA 重复测量见下文 `rm_*` 参数）。
- **LC50 死亡数据**：`--method probit`（或 `spss_probit`），必带
  `--param ndead_series=死亡数 --param ntested_series=受试数`；剂量必须为正（剂量 0 的对照不参与）。
- **连续响应—剂量**：`dose_response`（R drc，`--model LL.4` 等）。**标准曲线**：`linear_regression`
  （`group` 为可转数值的浓度）。**qPCR**：`qpcr_figures`（或走 qPCR 视图）。

### method 与参数

| method | `--test` 取值 | 说明 |
|:--|:--|:--|
| `describe` | —— | 描述统计 |
| `t_test` | `student` / `welch` / `paired` / `lognormal_welch` / `lognormal_t` / `ratio_paired` / `mannwhitney` / `wilcoxon` / `kolmogorov_smirnov` | 两组均值/几何均值/中位数；旧三检验无新参数结果逐字不变 |
| `one_sample_test` | `t` / `wilcoxon` | 单样本与假设值 `pop_mean`（默认 0）比较；`--param pop_mean=...` |
| `rank_test` | `mannwhitney` / `kruskal` | 非参数 |
| `variance_homogeneity` | `levene` / `bartlett` / `fligner` | 方差齐性 |
| `normality` | `shapiro` / `normaltest` / `anderson` | 正态性 |
| `multiple_comparison` | `tukey` / `dunn` / `games_howell` / `dunnett` | Dunnett 要 `--control <组名>` |
| `dose_response` | —— | R 的 drc；`--model` / `--reference` / `--timeout` |
| `probit` | —— | 急性 probit / LCx（LC50 与 Fieller 95% CI） |
| `spss_probit` | —— | 急性 probit / LCx（SPSS 外部引擎，插件 `spss-engine`；逐重复行提交、OXML 读 35 档 LCx 与拟合优度） |
| `correlation` | `pearson` / `spearman` | 多变量两两相关；`--param variables=["X","Y"]` 选列，`--param alternative=...`、`--param exclude_incomplete=false` |
| `contingency` | `chi_square` / `fisher` | 列联表（group=行标签、series=列标签、value 计数）；`--param columns=["A","B"]`、`--param correction=true` |
| `roc_curve` | —— | 两组 ROC：`--param negative_group=Control --param positive_group=Patient`、`--param ci_method=wilson_brown|delong|hanley_mcneil`、`--param report_results_as=percentage|decimal` |
| `bland_altman` | —— | 成对双序列：`--param method_a_series=A --param method_b_series=B --param diff_order=a_minus_b|b_minus_a` |
| `identify_outliers` | `rout` / `grubbs` / `grubbs_multiple` | 逐组离群值；`--param q=1.0`（ROUT Q%，经验近似）、`--param max_iterations=10` |
| `simple_logistic_regression` | —— | group=数值 X、value=0/1 Y；`--param roc_curve=false` 可关预测概率 ROC |
| `deming_regression` | —— | group=数值 X、value=数值 Y；`--param sd_type=equal_sd|ratio|from_replicates`、`x_sd`、`y_sd`、`y_ci=true`、`y_ci_x=0` |

注册表还注册了 `anova`（单因素 ANOVA / 重复测量）、`linear_regression`（线性回归 / 标准曲线）、
`qpcr_figures`（qPCR 三图）与 b-1595 的 P1 七方法（`correlation` / `contingency` / `roc_curve` /
`bland_altman` / `identify_outliers` / `simple_logistic_regression` / `deming_regression`）；
查完整清单用 `analysis methods`。P1 方法的输入选择器：

- `correlation`：多序列宽表（`series` 为变量，按各变量行序对齐；`--param variables` 选子集）。
- `contingency`：`group` 作行标签、`series` 作列标签、`value` 作非负整数计数（缺失格按 0）。
- `roc_curve`：`select_groups`（`series`=指标，`group`=阴性/阳性两组）。
- `bland_altman`：成对双序列（`method_a_series` / `method_b_series`，`replicate` 对齐或行序对齐）。
- `identify_outliers`：`select_groups`（逐组）。
- `simple_logistic_regression` / `deming_regression`：复用 `select_dose_rows` 口径（`group` 为数值 X、`value` 为 Y、`sample` 为曲线）。
- Time-Event 与因子长表选择器（`select_time_event` / `select_factor_long`）已落 `adapters/analysis/rows.py`，供后续 P2/P3 复用。

```bash
# P1 示例：相关、ROC、Deming
toxlib analysis run --project P --method correlation --record REC --series X \
  --param 'variables=["X","Y"]' --test pearson --json
toxlib analysis run --project P --method roc_curve --record REC --series Score \
  --param negative_group=Control --param positive_group=Patient --json
toxlib analysis run --project P --method deming_regression --record REC --series MethodB \
  --param sd_type=equal_sd --json
```

P1 口径注记：【经验近似】项 = ROUT（statsmodels RLM Tukey biweight + BH-FDR）、ROC 阈值表的
敏感度/特异度 Wilson CI、OR/RR 区间（Woolf/log 近似）、Bland–Altman 的 LoA 近似区间与 Deming 的
Y 预测区间；Grubbs / Deming / 主要 AUC Wilson-Brown / 简单逻辑回归 profile CI 与 Prism 样本逐位对齐。

b-1144 阶段二扩展（全部新参数 opt-in；无新参数的旧请求 result / manifest.params 逐字不变）：

- `t_test`：`--param design=unpaired|paired`、`distribution=normal|lognormal|nonparametric`
  （缺省检验按组合解析为 welch/paired/lognormal_welch/ratio_paired/mannwhitney/wilcoxon）、
  `alternative=two-sided|less|greater`、`difference_order=first_minus_second|second_minus_first`、
  `ci=true`（opt-in：仅显式 ci=true 返回 difference/CI；UI 默认不勾，ci=false 或未传时不返回）、
  `effect_sizes=true`、`aicc=true`、`residuals=true`、
  `residual_diagnostics=heteroscedastic,normality`（或 JSON 列表）。新字段：`difference`
  （含 CI，lognormal/ratio 另给 `ratio/ratio_lower/ratio_upper`）、`geometric_means`、
  `effect_sizes`（Cohen d / Hedges g / Glass Δ / R²）、`aicc`、`residuals`（分组标签按原始组序；
  配对差按最终方向 A-B/B-A）、`diagnostics`。
- `one_sample_test`：`--param test=t|wilcoxon --param pop_mean=<μ₀> [--param alternative=...]
  [--param effect_sizes=true] [--param aicc=true] [--param residuals=true]`；单组时顶层镜像
  统计量，多组时结果在 `results`。结果含差值/CI、效应量（Cohen d_z / Hedges g）、AICc、残差诊断。
- `anova` 重复测量：`--param design=paired`（API 也接受 `matched` 别名）走 RM 路径；受试配对复用
  `repeated_r.prepare_repeated_rows`（`sample`→`replicate` 列优先，否则行序等 n）。混合模型可处理
  缺失/不平衡数据（`allow_unbalanced=True`，受试者集合可不一致；无受试者列时仍按行序且须等 n 并给
  中文错误）。`rm_method=it_depends|glm|mixed`
  （默认 it_depends：平衡完整用 GLM，缺失/不平衡自动转混合模型）、`assume_sphericity=false`（配
  `sphericity_correction=gg|hf`）、
  `rm_post_hoc=true` + `rm_post_hoc_adjust=tukey|holm|bonferroni|sidak|none`、`rm_df=satterthwaite|kenward_roger|asymptotic|legacy`
  （后两者近似映射 Satterthwaite 并 warning）、`rm_variance=restrict`（其余 warning）、`rm_initial=true`（warning）。
  GLM 返回 F/df、`uncorrected`、`sphericity.mauchly`、`epsilon_gg/hf`、`ss_*/ms_*`、`post_hoc`、RM 残差与诊断；
  混合模型经 `repeated_r` 返回 `packages`（实际 R 包版本）、`pairing`、`post_hoc`、`statistic/df_between/df_within/p_value`，
  缺 R/缺包报 `AnalysisUnavailable`（`E_ANALYSIS_UNAVAILABLE`，中文提示含缺包清单），不静默降级。
- 未核细节（lognormal/ratio 报告字段、Hedges 精确式、Glass Δ 对照、非参数中位数差 CI、KS Lilliefors、
  Mauchly/GG/HF 与 RM 默认值、post hoc 细节）均标经验近似（非 Prism 官方确认）；仅参考独立开源实现
  （不复制源码，参考日期 2026-12-18）：scipy（BSD-3-Clause，github.com/scipy/scipy）、
  statsmodels（BSD-3-Clause，github.com/statsmodels/statsmodels）、scikit-posthocs（MIT，
  github.com/maximtrp/scikit-posthocs）、effectsize（MIT，github.com/easystats/effectsize）、
  pingouin（GPL-3.0，仅公式参考，github.com/raphaelvallat/pingouin）、rstatix（GPL-2，
  github.com/kassambara/rstatix）、lme4（GPL-2|3，github.com/lme4/lme4）、lmerTest
  （GPL-2，github.com/runehaubo/lmerTestR）、pbkrtest（GPL-2，github.com/cran/pbkrtest）、
  emmeans（GPL-2|3，github.com/rvlenth/emmeans）；不新增 Python 依赖。`analysis run --method`
接受任何已注册键，CLI 透传
`--series / --group-by / --groups / --test / --control / --model / --reference / --alpha / --timeout /
--param`；qPCR 出图走 qPCR 视图，probit 的入口见下。

b-1112 起多重比较可并入 ANOVA 一次运行：`--method anova --param mc_question=all
--param mc_test=tukey`（`all` 缺省 `mc_test` 随 `equal_var` 联动：true→tukey、false→
games_howell，显式 `tukey` + `equal_var=false` 不执行并进 `warnings`；`control` 须
`equal_var` 为真，`--param mc_control=<组名>` 留空 = 第一组）。结果顶层多
`multiple_comparisons`，失败只进 `warnings`。独立 `--method multiple_comparison`
仍可用（GUI 左侧不再列出它，`library=false`）。

b-1149 起新增图规格 / 格式 / 显著性 / 自动图参数（opt-in，旧请求逐字不变；CLI 用
`--param K=<JSON>` 传入）：`graph_specs`（按逻辑图名 `method`/`figure` 的 `toxlib.graph/1`
规格，写入 `manifest.graph_specs`）、`format_graph`、`format_axes`、`format_pairwise`、
`format_cld`、`cld_sort=legacy|semantic`（自研 CLD 语义排序 opt-in）、`auto_graphs`
（`true` 或 `{"residual_plot":true,"qq_plot":true,"difference_ci":true,
"regression_residuals":true}`；显示残差 / QQ / ANOVA 差异 CI / 回归残差图，缺数据降级
warning）。CLI 仅在显式 `auto_graphs` 时把多图落成 `figures/<名>.svg`（方法图为 `method`），
不改变既有 CLI 多图通道行为。受控重绘走 API `POST /api/analysis/rerender`
（`{path, analysis_id, analysis_id_new?, graph_specs?, format_*, ...}`）：不重算统计
（新 `stats.json` 是源逐字拷贝）、不覆写旧目录、写新 `analysis_id` 并回读同形结果。

b-1153 起 GUI 结果页（`#view-analysis-result`）接入阶段三后端契约：工具栏 6 个入口
（Format Graph / Format Axes / Format Pairwise / Format CLD / Change Graph Type /
Create New Graph）+ 4 个自动图开关（`residual_plot` / `qq_plot` / `difference_ci` /
`regression_residuals`）。对话框字段全部来自 `graph_meta_schema.mjs` 单一真源；Apply 调
`POST /api/analysis/rerender`，顶层只允许 `path` / `analysis_id` / `analysis_id_new` /
`params` + `graph_specs` / `format_graph` / `format_axes` / `format_pairwise` /
`format_cld` / `cld_sort` / `auto_graphs` / `p_style` / `p_digits` / `alpha`（未知键如
`test` 返回 `E_SCHEMA_INVALID` 且不写新目录；成功写新 analysis_id，旧目录 sha256 不变，
错误时界面保留当前结果）。Create/Change 只开放已核 Column 三子类型、XY 基础与
`legacy_alias` 渲染目标，未核族/未核 plot 占位禁用并标经验近似；Pairwise/CLD 只在本结果
有 pairs / letters 且方法支持图上标注时可点。自动图图题来自 `options.json`
`analysis.figure.captions`（残差图 / Q-Q 图 / 差异置信区间图 / 回归残差图），缺数据只写
warning 不造图。b-1155 起 rerender 的 `auto_graphs` 与源 `params.auto_graphs` 逐键合并：
线性回归等无图源分析显式开启 `regression_residuals` 会落
`figures/regression_residuals.svg`（缺残差/失败写 warning、不静默）；对应键 `false` 的源
自动图不重绘/不出现在新结果；结果页自动图开关对不可产出项禁用并显示原因，Apply 后请求键
未产出时状态栏提示 warning 且保留当前结果。分析对话框/术语定义的参考标注在 UI 层
折叠为 `<details>`「开源参考（N）」，项目名为点击跳转 GitHub 的链接（数据仍为项目名 +
URL + license + 参考日期 2026-12-18）。

统计方法的输出在 `data` 里（统计量、p 值、检验名）；除 `describe` 外通常还带
柱状图 SVG（`figure`）。

### 列表 / 查看 / 方法 / 数据表 / 受控重绘

```bash
toxlib analysis list  --project P --json                     # 时间倒序
toxlib analysis list  --project P --experiment EXP-1 --json  # 只列某实验
toxlib analysis show  --project P ANALYSIS_ID --json         # 含结果与图路径
toxlib analysis methods --json                               # 可用分析后端清单（含插件注册）
toxlib analysis table --project P --record REC-1 --record REC-2 --series SOD --shape wide --json
toxlib analysis table --project P --record REC-1 --shape xy --json
toxlib analysis rerender --project P --analysis-id ANALYSIS_ID --analysis-id-new NEW_ID \
  --param p_style=apa --format-graph '{"font_size": 11}' --json
toxlib analysis rerender --project P --analysis-id ANALYSIS_ID --auto-graphs '{"residual_plot": true}' --json
```

- `analysis methods` 读 `server.analysis_methods_endpoint()`（与 `/api/analysis/methods`
  同源）；已加载插件注册的后端同样出现。
- `analysis table` 把记录投成分析数据表（`server.analysis_table()`）；`--shape` 取
  `wide` / `xy` / `grouped`，表型不可用不报错（返回空表）。`--record` 可重复，`--exp`
  限定归属，`--series` 选指标。
- `analysis rerender`（b-1688）薄封装 `server.analysis_rerender()`（与 GUI 结果页 Apply 的
  `POST /api/analysis/rerender` 同源）：**不重算统计**（新 `stats.json` 是源逐字拷贝）、
  **不覆写旧目录**，写新 `analysis_id` 并返回新 `analysis_id`、`figure_names` 与 `rerendered_from`。
  - 参数：`--analysis-id`（源，必填）、`--analysis-id-new`（省略自动生成，不能与源相同）、
    `--param K=V`（可重复，与 `analysis run --param` 同规则，汇入 `payload.params`）、
    `--graph-specs` / `--format-graph` / `--format-axes` / `--format-pairwise` / `--format-cld` /
    `--auto-graphs`（内联 JSON、文件路径或 `@FILE`）、`--p-style gp|apa|nejm`、`--cld-sort legacy|semantic`、
    `--p-digits N`、`--alpha F`。
  - 顶层或 `params` 出现白名单外键（如统计口径键 `test` / `method`）→ `E_SCHEMA_INVALID` 且不写新目录；
    源分析不存在 → `E_NOT_FOUND`；不支持 `--dry-run`（`E_USAGE`）。

#### 受控重绘字段速查（真源 `adapters/ui/web/graph_meta_schema.mjs`）

字段 / 枚举 / 默认值的**唯一真源**是 `adapters/ui/web/graph_meta_schema.mjs` 的
`GRAPH_META_SCHEMA`（后端 `adapters/analysis/graph_meta.py` 同源解析，CLI 与 GUI 共用）。
口径：`verified: true` = 字段 / 枚举有已核依据；`verified: false` + `approx: true` = **经验近似**
（命名、默认值或几何细节未经官方确认）。`format` 段与各 `defaults` 整体标 `verified:false /
approx:true`，`axes` / `pairwise` / `cld` 字段多为 verified，`auto_graphs` 整体为 approx。

**CLI 写法（b-1688）**：`toxlib analysis rerender` 用专用旗标或 `--param K=<JSON>` 传同一份对象——
`--format-graph` ↔ `format_graph`、`--format-axes` ↔ `format_axes`、`--format-pairwise` ↔
`format_pairwise`、`--format-cld` ↔ `format_cld`、`--auto-graphs` ↔ `auto_graphs`、`--graph-specs` ↔
`graph_specs`（例 `--param format_pairwise='{"display":"numeric"}'`）；`analysis run --param` 接受
同样的键。JSON 接受内联、文件路径或 `@FILE`；未知字段由校验器报 `E_SCHEMA_INVALID`。

**`format_graph`（`format` 段，approx）**

| 字段 | 类型 / 取值（`GRAPH_META_SCHEMA.format.fields`） |
|:--|:--|
| `palette` | 字符串列表 |
| `title` / `xlabel` / `ylabel` | 字符串 |
| `font_size` / `title_size` | 数字 |
| `error_bar` | 对象：`type`（`sd` / `sem` / `ci95` / `range` / `none`）、`capsize`、`linewidth`、`color` |
| `symbol` | 对象：`shape`、`size`、`color`、`alpha`、`overlay`（bool） |
| `bar` | 对象：`color`、`edgecolor`、`linewidth`、`alpha`、`width` |
| `box` | 对象：`facecolor`、`alpha`、`linewidth`、`show_outliers`（bool）、`outlier_size`、`overlay`（bool） |
| `line` | 对象：`width`、`style`（`solid` / `dashed` / `dotted` / `dashdot`）、`marker_size`、`color`、`connect`（`straight` / `staircase`） |
| `grid` | 对象：`show_y` / `show_x`（bool）、`color`、`linewidth` |
| `legend` | 对象：`show`（bool）、`font_size` |
| `axes_spines` | 对象：`top` / `right`（bool） |

- 默认值（approx）：`error_bar` `{type: sd, capsize: 4, linewidth: 0.9}`；`symbol` `{size: 18, alpha: 0.55}`；
  `box` `{alpha: 0.72, show_outliers: true, outlier_size: 3}`；`line` `{width: 1.5, style: solid,
  marker_size: 4.5}`；`grid` `{show_y: true, color: "#DDDDDD", linewidth: 0.6}`。
- `format_graph` 接受平铺字段，或 `{"global": {...}, "datasets": {"<数据集名>": {...}}}`；
  合并优先级 `schema_defaults` → `legacy_params` → `spec.format.global` → `spec.format.datasets[dataset]`。

**`format_axes`（`axes` 段；字段 verified，默认值多为 approx）**

页签（已核）：`frame_and_origin` / `x_axis` / `left_y_axis` / `right_y_axis` / `titles_and_fonts`。

- `x`：`scale`（`linear` / `log`）、`auto_range`（bool）、`min` / `max` / `major_interval` /
  `minor_intervals`、`minor_log`（bool）、`number_format`（`decimal` / `scientific` / `power_of_10` /
  `antilog` / `row_titles` / `column_titles` / `row_numbers` / `elapsed_time` / `date`）、`decimals`、
  `prefix` / `suffix` / `thousands` / `period`、`tick_direction`（`out` / `in` / `inout` / `none`）、
  `tick_length`（`short` / `normal` / `long`）、`label_angle`、`show_ticks`（bool）、`grid`（bool）、
  `title`（`show` / `text` / `rotation`（`horizontal` / `vertical_up` / `vertical_down`）/ `fontsize` / `location`）
- `y_left`：同 `x`（无 `label_angle`；`number_format` 取 `decimal` / `scientific` / `power_of_10` /
  `antilog`；`title.location` 取 `left_centered` / `above_center` / `above_right`）
- `y_right`：`enabled`（bool）、`gaps_direction`（`no_right_axis` / `standard` / `reverse` /
  `two_segments` / `three_segments`）、`scale`、`auto_range`、`min` / `max` / `major_interval`、
  `number_format`、`decimals`、`prefix` / `suffix` / `thousands`、`tick_direction`、`show_ticks`、
  `grid`、`title`（`show` / `text` / `rotation` / `fontsize`）
- `frame`：`origin`（`auto` / `manual`）、`origin_x` / `origin_y`、`shape`（`wide` / `square` / `tall`）、
  `width` / `height`、`axes_thickness`、`axes_color` / `plot_area_color` / `page_background`、
  `frame_style`（`none` / `axis` / `box`）、`hide_axes`（`none` / `hide_x` / `hide_y` / `hide_both`）、
  `show_scale_bar`（bool）、`major_grid`（`show` / `color` / `linewidth`）
- `titles`：`x` / `y_left` / `y_right` / `graph` 四个对象，各含 `show` / `text` / `rotation` /
  `fontsize`（`y_left` 另有 `location`；`graph` 不含 `rotation`）

**`format_pairwise`（`pairwise` 段）**

| 字段 | 取值 | 口径 / 默认 |
|:--|:--|:--|
| `display` | `stars` / `numeric` | verified；默认 `stars` |
| `prefix` | 字符串 | verified；默认 `""` |
| `threshold_mode` | `all` / `le` | verified；默认 `all` |
| `threshold` | 0–1 数字 | verified；默认 `0.05` |
| `bracket_style` | `full_bracket` / `capped_bracket` / `center_tick` | **approx**（官方名称未核）；默认 `full_bracket` |
| `thickness` | 数字 | verified；默认 `1.0` |
| `color` | 字符串 | verified；默认 `#222222` |
| `style` | `solid` / `dashed` / `dotted` | verified；默认 `solid` |
| `label_direction` | `auto` / `horizontal` / `vertical_up` / `vertical_down` | verified；默认 `auto` |
| `label_font_size` | 数字 | **approx**；默认 `10` |
| `asterisk_size` | 数字 | verified；默认 `10` |
| `distance_cm` | ≥0 数字 | verified；默认 `0.15` |
| `comparisons` | any | verified；自定义比较列表 |

**`format_cld`（`cld` 段）**

| 字段 | 取值 | 口径 / 默认 |
|:--|:--|:--|
| `location` | `above` / `outside` | verified；默认 `above` |
| `direction` | `horizontal` / `vertical_up` / `vertical_down` / `stacked` | verified；默认 `horizontal` |
| `identifier` | `upper` / `lower` / `numbers` | verified；默认 `upper` |
| `font_size` | 数字 | verified |
| `auto_size` | bool | verified；默认 `true` |
| `color` | 字符串 | verified |
| `label_font` | 字符串 | verified |
| `order` | `legacy` / `semantic` | **approx**；默认 `legacy`（顶层也可用 `--cld-sort legacy|semantic`） |
| `label_formatting` | 字符串 | verified |
| `letters` | 对象（组名 → 字母） | 可选；`graph_specs` / `annotations` 路径同用 |

**`auto_graphs`（approx）**

| 键 | 自动图 |
|:--|:--|
| `residual_plot` | 残差图 |
| `qq_plot` | Q-Q 图 |
| `difference_ci` | ANOVA 差异置信区间图 |
| `regression_residuals` | 回归残差图 |

- 值取 `true`（全部开启）、对象（逐键布尔）或 `false`；默认 `false`；未知键 / 非布尔值报
  `E_SCHEMA_INVALID`。缺数据降级 warning、不造图。`rerender` 的 `auto_graphs` 与源
  `params.auto_graphs` 逐键合并，键 `false` 的源自动图不重绘；`--param auto_graphs=true` 等价。
- `rerender` 的 warnings 按语义重建（b-1709 F2；b-1711 C1 起两种文案同等识别）：本次重算
  产生的 warning 优先；源 `manifest.warnings` 里的自动图类——rerender 自己产出的
  「自动图 <key> …」与 `analysis run` / GUI 结果页写入源 manifest 的
  「差异 CI 图（difference_ci）未生成：…」「残差图（residual_plot）生成失败：…」
  「Q-Q 图（qq_plot）生成失败：…」「回归残差图（regression_residuals）生成失败：…」
  （及不带键名的「差异 CI 图未生成：…」「残差图未生成：…」）——都按 `auto_graphs` 键归并：
  在该键关闭（新 `auto_graphs` 为 `false`）或本次已重算该键（无论成败）时丢弃，未重算且
  仍开启才保留；非自动图类源 warning 本次未复现才保留；按规范化文本去重保序，输出顺序为
  「保留的源 warning + 本次 warning」，同一份写入新 `manifest.warnings` 与读回 `warnings`。
  链式 rerender 同键不重复；重新开启并成功生成后旧 warning 消失；只改 `graph_specs` /
  `format_*` 不动 warnings。非自动图 warning（如「混合模型路径暂不返回残差数据…」
  「源记录读取失败」「沿用源图」）不按自动图归并。
- b-1713 C1：共享文案「残差图未生成：…」（`analysis run` 对 `residual_plot` 与 `qq_plot`
  请求共用同一条）按候选键集合 `{residual_plot, qq_plot}` 判断：至少一个候选键在新
  `auto_graphs` 中仍开启且本次未重算 → 保留；全部候选键关闭或全部已重算 → 丢弃（本次只
  重算其中一个而另一个仍开启未重算时仍保留）；带键名的「残差图（residual_plot）生成失败」
  等文案仍只归该单键。
- 整体 `verified:false / approx:true`：官方仅举回归残差图与 ANOVA 差异 CI 图两例，本实现是 opt-in
  经验近似子集。

**`graph_specs`（`toxlib.graph/1`）**

顶层 `{图名: 图规格}`，图名只允许字母数字与 `._-`（逻辑图名如 `method` / `figure`）。单条规格字段：
`schema`（固定 `toxlib.graph/1`）、`family`（8 族：`xy` / `column` / `grouped` / `contingency` /
`survival` / `parts_of_whole` / `multiple_variables` / `nested`）、`subtype`（可选，须是该族已核子类型）、
`plot`（可选字符串）、`data` / `meta`（可选对象）、`format`（同 `format_graph` 字段）、`axes`（同
`format_axes` 字段）、`annotations`（可选，只允许 `pairwise` / `cld` / `letters`）。未知字段或非法
枚举报 `E_SCHEMA_INVALID`。规格写入新分析 `manifest.graph_specs`。

**可复制示例（3 个）**

```bash
# 1) Format Graph / Format Axes / Pairwise / CLD（常用外观与标注）
toxlib analysis rerender --project P --analysis-id SRC --analysis-id-new DST \
  --format-graph '{"palette": ["#4C72B0", "#DD8452"], "title": "相对表达量", "ylabel": "Relative expression", "font_size": 11, "error_bar": {"type": "sem", "capsize": 4}, "grid": {"show_y": true}, "axes_spines": {"top": false, "right": false}}' \
  --format-axes '{"y_left": {"min": 0, "max": 2, "major_interval": 0.5}}' \
  --format-pairwise '{"display": "stars", "threshold_mode": "le", "threshold": 0.05, "bracket_style": "full_bracket"}' \
  --format-cld '{"location": "above", "direction": "horizontal", "identifier": "upper", "auto_size": true}' --json
```

```bash
# 2) Auto graphs（逐键开关；等价写法 --param auto_graphs=true）
toxlib analysis rerender --project P --analysis-id SRC --analysis-id-new DST \
  --auto-graphs '{"residual_plot": true, "qq_plot": true, "difference_ci": false, "regression_residuals": false}' --json
```

```bash
# 3) graph_specs（按逻辑图名给 method / figure 各自的规格与标注）
toxlib analysis rerender --project P --analysis-id SRC --analysis-id-new DST \
  --graph-specs '{"method": {"schema": "toxlib.graph/1", "family": "column", "subtype": "mean_median_error", "plot": "bar_with_error_bars", "format": {"title": "受控重绘", "palette": ["#112233"], "error_bar": {"type": "sd"}}, "axes": {"y_left": {"min": 0, "max": 20, "major_interval": 5}}, "annotations": {"pairwise": {"display": "numeric", "prefix": "p=", "threshold_mode": "all"}, "cld": {"location": "above", "identifier": "lower"}}}, "figure": {"schema": "toxlib.graph/1", "family": "xy", "subtype": "points", "plot": "points_and_connecting_lines", "format": {"xlabel": "时间 (h)", "ylabel": "抑制率 (%)"}}}' --json
```

### 剂量效应（R + drc）

- 模型：`LL.4` / `LL.3` / `W1.4` / `BC.5`；`--reference` 是相对毒力的参考曲线。
- 输出含 `parameters`、`ed`（ED10/50/90、SE、区间）、`parallelism`、`relative_potency`，
  以及剂量-反应 SVG。
- **R 定位顺序**：`TOXLIB_RSCRIPT` → `TOXLIB_R_HOME` / `R_HOME` 下的 `bin/Rscript` →
  随包/状态根 `r_portable/bin/Rscript` → macOS 常见路径（Homebrew / R.framework）→ PATH。
  解析函数是 `r_engine.locate_rscript()`。
- 每次分析先跑一个**依赖探针**：Rscript 找得到但 `library(drc)` 失败 → 抛
  `AnalysisUnavailable`，CLI 归 `E_ANALYSIS_UNAVAILABLE`（退 1），**不是** `E_ANALYSIS_FAILED`。
  按 `references/troubleshooting.md` 的「R 与目标 R 包」一节处理。
- 目标 R 包（b-1140，安装器 / updater 自动装，不 pin 版本，记录实际版本）：
  `drc`、`lme4`、`pbkrtest`、`lmerTest`、`emmeans`（+ `estimability` 随闭包）。
  `r_engine.probe_packages()` 逐个探测并返回实际版本；混合模型（REML lmer +
  lmerTest Satterthwaite / pbkrtest KRmodcomp + emmeans post hoc）的 R 桥在
  `adapters/analysis/repeated_r.py`，已由 2c-stats-ui（b-1144）接入 ANOVA 的
  `design=paired` + `rm_method=mixed|it_depends` 路径。

### 急性 probit / LC50

后端键 `probit`：对 dose 取对数后拟合二项 probit，输出 `lcx`（35 档）+ `lc50` +
拟合系数 / 优度，CI 用 Fieller。

- **GUI 入口**：记录表单「记录类型 = LC50」→ 宽表（受试数表 + 结果表；录入方式可选
  「死亡数」直接填，或「存活数」填每皿存活数并自动换算 `死亡数 = 受试数 − 存活数`，
  带换算预览，保存后长表仍只写受试数 / 死亡数）；**BC / VC 等剂量 0 对照**存记录顶层
  `lc50.controls`（可显示编辑，**不进 probit**）；旧 1 行聚合记录打开且设计有
  `replicates.biological > 1` 时提示可按重复拆分（只改表单草稿，保存后才以新版本落盘）。
  保存生成 `kind=lc50` 记录后自动跑 probit 并打开结果标签页；也可在急性视图
  「LC50分析」选已存记录跑 probit。宽表第 r 行落成 `replicate=r+1`（逐重复保存）；
  分析入口 `triplets_from_long_rows` 对每个 `(dose, replicate)` 校验受试数 / 死亡数
  两侧 series 成对出现（缺一侧报错、**不按 0 补**），再按剂量累加聚合；旧记录
  `replicate` 缺失 / `'1'` 归为 `'1'`，与逐重复记录结果一致。GOF 仍是按剂量汇总
  结构（df=剂量档数−2），不是逐重复 SPSS 原文的 df（见 `references/records.md`
  的「LC50 记录录入」）。
- **CLI 入口 1：`analysis run --method probit`**——对 `kind=lc50` 记录（或带受试数 /
  死亡数 series 的记录）经 `--param` 传 series 映射即可算（b-1604 更正旧说明）：

  ```bash
  toxlib analysis run --project P --method probit --record REC-LC50 \
    --param ndead_series=死亡数 --param ntested_series=受试数 --json
  ```

  可选 `--param dose_column=group --param log_base=10 --param level=0.5`；至少 3 个正剂量档、
  剂量 > 0；`lc50.controls` 里的剂量 0 对照不参与拟合。
- **CLI 入口 2：`toxlib analysis crosscheck-probit`**——给含 `dose,ntested,ndead`
  三列的 CSV，同时跑 Python 主实现与 R(drc) 并互校：

  ```bash
  toxlib analysis crosscheck-probit --csv triplets.csv --log-base 10 --level 0.5 --alpha 0.05 --json
  ```

  `--log-base` 取 `10`（默认）或 `e`；`--level` 是 LCx 的概率档（默认 0.5）。
  **不落盘、不是分析后端**，返回 Python 与 R 两套结果。

### SPSS 外部引擎 probit（spss_probit）

内置插件 `spss-engine` 注册的 analysis key `spss_probit`：用本机 SPSS
`stats.exe -production silent job.spj` 跑 `PROBIT ndead OF ntested WITH dose`，
OXML 读 35 档 `Confidence Limits`、`ChiSquareTests` 拟合优度与 `Parameter Estimates`。

- **输入口径**：从记录的逐重复长表取数（`kind=lc50` 记录，如示例 SAMPLE-ACUTE-01 的 24/48/96 h
  三条记录；旧的带受试数 / 死亡数 series 且剂量写在数值列的 `kind=general` 记录仍兼容读取），
  按 `(dose, replicate)` 校验
  受试数 / 死亡数两侧 series 成对（缺一侧报 `E_SCHEMA_INVALID`，**不按 0 补**），
  每个 replicate 一行提交 SPSS（**不按剂量汇总**，与 toxfig 一致；因此 GOF 的 df
  是逐重复行数 − 2，与内置 `probit` 的按档汇总 df 不同）。至少 3 个剂量档；
  剂量必须为正（剂量 0 的对照不参与 LC50）。
- **参数**：`ndead_series`（死亡数 series 名）、`ntested_series`（受试数 series 名；
  或 `ntested_constant`，两者只能给一个）、`dose_column`（默认 `group`）、`log_base`（默认 `10`；
  `e` 会换算为数学常数 e 传给 `/LOG`）、`level`（默认 0.5，取最接近的 35 档概率行）、
  `timeout`（默认 180 秒，上限 600）、`figure`（默认 true）。
- **GUI 用法**：分析视图「分析…」通用对话框 → 目的分组「剂量反应」选 `spss_probit`
  （b-1438 方案 B：宿主 schema 已含该方法的参数控件；方法显示名来自后端
  `description` / `methodLabel`）。选项页填死亡数系列（默认 `死亡数`）、受试数系列
  （默认 `受试数`；填「每档受试数」后以常数替代系列）、剂量列（默认 `group`，数值剂量
  / `sample`）、对数底（默认 `log10`，可改 `ln`）、LC 水平（默认 0.5）、超时秒数
  （默认 180）；报告页「绘制剂量反应图」默认勾选。
- **结果**：沿用 `probit` 形状 —— `lcx[{probability,estimate,ci_low,ci_high}]`（35 档）、
  `lc50{estimate,ci_low,ci_high,level,probability}`、`goodness_of_fit{chi_square,df,p}`、
  `coefficients`、`iterations`、`converged`、`doses_used`，并加 `engine='spss'`。
  产物落 `<项目根>/analysis/<analysis_id>/`（复用宿主 storage），图由
  `get_figure_renderer().dose_response` 绘制。
- **引擎定位**：环境变量 `TOXLIB_SPSS_EXE`（兼容 `SPSS_EXE`）指向 `stats.exe`；
  未设置时按默认安装目录查找。缺失 / 不可执行报 `E_ANALYSIS_UNAVAILABLE`；
  超时（只杀本次启动的进程树）、缺 `result.html` / `result.xml` 空 / 缺
  `Confidence Limits` pivot（SPSS production 退出码恒 0，不作成功判据）报
  `E_ANALYSIS_FAILED`。
- **CLI 用法**：`analysis run --method spss_probit` 需要把 series 映射通过 `--param`
  传入（长表来自记录里的 `kind=lc50` 行），例如
  `--param ndead_series=死亡数 --param ntested_series=受试数 --param log_base=e --param level=0.5`。
- **设置页**：GUI 设置左栏「核心插件」→「SPSS 引擎设置」显示可用性检测结果（可用 /
  未找到 / 不可执行）并提供重新检测；下载途径只以链接展示，不自动下载或抓取。

### 导出（GUI 与 CLI）

分析页只有一个「导出」按钮，点开**两段弹窗**：

1. 选格式与位置：`xlsx`（Excel 工作簿）、`prism`（`.prism` 数据表工程）、`svg`
   （当前分析已落盘的图，没有图时禁用并给原因）；位置用宿主「另存为」对话框，可存到任意位置。
2. 成功后二选一：「在 Prism 里打开」（仅 `prism`）或「定位文件」。

**没有 `.pzfx`、没有复制 TSV**——旧的兼容 XML 格式与剪贴板已下线。

CLI 一等命令 `analysis export` 复用同一个插件动作（`analysis-toolkit.export`），
插件格式与默认落盘语义不变：

```bash
toxlib analysis export --project P --format xlsx --record REC-1 --exp EXP-1 --out data.xlsx --json
toxlib analysis export --project P --format prism --analysis-id an-... --json
toxlib analysis export --project P --format svg --analysis-id an-... --out figure.svg --json
```

| 旗标 | 说明 |
|:--|:--|
| `--format` | 插件校验：`xlsx` / `prism` / `svg`（非法值插件报 `E_USAGE` 并列出可用格式） |
| `--analysis-id` | 已落盘分析 id：数据表导出据此取该分析的 `record_ids`；`svg` 必需 |
| `--record` | 记录 id，可重复（按 `/api/record` 同口径取记录 `rows`）；与 `--rows` 二选一 |
| `--rows` | 长表行 JSON 数组文件（直接给插件 `rows`） |
| `--exp` / `--shape` / `--series` / `--title` | 可选：实验归属、表型 `wide/xy/grouped`、指标名、标题 |
| `--directory` | 项目内相对导出目录（默认 `assets/exports`；绝对路径 / 盘符 → `E_USAGE`） |
| `--out` | 可选：把主产物复制到指定文件 / 目录（旁注 `.json` 留在项目内导出目录）；已存在需 `--force` |

- `xlsx` / `prism` 导出的是**分析投影数据表**（行=重复、列=组别），不是统计结果表；
  `.prism` 只写数据表条目的 zip，不写 analyses/graphs。
- `svg` 读 `analysis/<analysis_id>/figures/` 已落盘的图（校验 sha256 后原样落盘）。
- `--dry-run` 无预览实现，直接拒绝（`E_USAGE`）；输出已存在 → `E_OUTPUT_EXISTS`；
  分析不存在 → `E_NOT_FOUND`。

### 图里中文方框

内建 SVG 图的字体栈是
`Microsoft YaHei → SimHei → PingFang SC → Hiragino Sans GB → Noto Sans CJK SC → DejaVu Sans`。
macOS 命中苹方/冬青黑体；如果你看到 `Glyph ... missing from font(s) DejaVu Sans`，
说明整条栈都没命中——先确认系统字体，再按 troubleshooting 处理。

## 外部命令

```bash
toxlib external run --json --timeout 60 --expect out.json --workdir /tmp/job -- \
  python3 job.py --in data.csv
```

- **`--json` 必须放在 `--` 之前**：`--` 之后的全部参数都会原样传给被调命令。
  `toxlib external run ... -- cmd --json` 会把 `--json` 传给 `cmd`，宿主输出退回人读文本；
  全局 `--json` 放在 `external run` 之后（`toxlib external run --json ... -- cmd`）或写在
  `toxlib` 前面（`toxlib --json external run ... -- cmd`）都行，但绝不能放到 `--` 后面。

| 参数 | 说明 |
|:--|:--|
| `--` 之后的 `CMD...` | 要跑的命令与参数；`--` 用来和 toxlib 自己的旗标分开 |
| `--timeout` | 秒；到点杀**进程树**（默认 60） |
| `--expect REL` | 期望产物（工作目录内相对 POSIX 路径，可重复）；退出码 0 但缺失 → `E_EXTERNAL_ARTIFACT_MISSING` |
| `--workdir` | 显式工作目录；省略则建临时目录并在结束后删除 |
| `--keep` | 保留临时工作目录 |
| `--limit` | stdout/stderr 只回传尾部字节数（默认 4096） |

四种失败**分开**：`E_EXTERNAL_EXIT` / `E_EXTERNAL_TIMEOUT` / `E_EXTERNAL_CANCELLED` /
`E_EXTERNAL_ARTIFACT_MISSING`，另有 `E_EXTERNAL_SPAWN`（根本没起来）。返回体始终带
`status` 与输出尾部；**不要只看退出码**。CLI 没有 `external cancel`，取消靠 `--timeout`。

`external run` 不需要 `--project`（不读写项目数据）。
