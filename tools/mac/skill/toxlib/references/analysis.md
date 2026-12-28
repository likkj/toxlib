# 分析（analysis）与外部命令（external）

分析跑在**实验记录的长表**上，产物落 `<项目根>/analysis/<analysis_id>/`；与 `run` 同层、
独立对象，不进 run。外部命令是给受管进程用的，不碰项目数据。

## 分析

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
- `--group-by`：分组列，逗号分隔（默认 `group`；慢性跨时点用 `group,sample`）。
- `--param K=V` 可重复：与 GUI 的 params 等价，值能按 JSON 解析就按 JSON；插件专属参数
  原样转交，内置后端拼错参数会报 `E_USAGE` 并列出可用键。
- 同一 `analysis_id` 目录已存在会拒绝（分析产物不可覆盖）。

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

注册表还注册了 `anova`（单因素 ANOVA / 重复测量）、`linear_regression`（线性回归 / 标准曲线）、
`qpcr_figures`（qPCR 三图）；查完整清单用 `analysis methods`。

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
接受任何已注册键，但 CLI 只透传
`--series / --group-by / --test / --control / --model / --reference / --alpha / --timeout /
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

### 列表 / 查看 / 方法 / 数据表

```bash
toxlib analysis list  --project P --json                     # 时间倒序
toxlib analysis list  --project P --experiment EXP-1 --json  # 只列某实验
toxlib analysis show  --project P ANALYSIS_ID --json         # 含结果与图路径
toxlib analysis methods --json                               # 可用分析后端清单（含插件注册）
toxlib analysis table --project P --record REC-1 --record REC-2 --series SOD --shape wide --json
toxlib analysis table --project P --record REC-1 --shape xy --json
```

- `analysis methods` 读 `server.analysis_methods_endpoint()`（与 `/api/analysis/methods`
  同源）；已加载插件注册的后端同样出现。
- `analysis table` 把记录投成分析数据表（`server.analysis_table()`）；`--shape` 取
  `wide` / `xy` / `grouped`，表型不可用不报错（返回空表）。`--record` 可重复，`--exp`
  限定归属，`--series` 选指标。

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

- **GUI 入口**：记录表单「记录类型 = LC50」→ 两块宽表（受试数表 + 死亡数表），
  保存生成 `kind=lc50` 记录后自动跑 probit 并打开结果标签页；也可在急性视图
  「LC50分析」选已存记录跑 probit。宽表第 r 行落成 `replicate=r+1`（逐重复保存）；
  分析入口 `triplets_from_long_rows` 对每个 `(dose, replicate)` 校验受试数 / 死亡数
  两侧 series 成对出现（缺一侧报错、**不按 0 补**），再按剂量累加聚合；旧记录
  `replicate` 缺失 / `'1'` 归为 `'1'`，与逐重复记录结果一致。GOF 仍是按剂量汇总
  结构（df=剂量档数−2），不是逐重复 SPSS 原文的 df（见 `references/records.md`
  的「LC50 记录录入」）。
- **CLI 入口**：`toxlib analysis crosscheck-probit`——给含 `dose,ntested,ndead`
  三列的 CSV，同时跑 Python 主实现与 R(drc) 并互校：

  ```bash
  toxlib analysis crosscheck-probit --csv triplets.csv --log-base 10 --level 0.5 --alpha 0.05 --json
  ```

  `--log-base` 取 `10`（默认）或 `e`；`--level` 是 LCx 的概率档（默认 0.5）。
  **不落盘、不是分析后端**，返回 Python 与 R 两套结果。
- 〔事实〕`analysis run --method probit` 在 CLI 上喂不进数据：长表构造
  （`stats_input.build_stats_input()`）只保留 7 列长表并拒绝未知列，而 CLI 不透传 probit 需要的
  `ndead_series` / `ntested_series`。要出 LC50 用上面两条入口。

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
toxlib external run --timeout 60 --expect out.json --workdir /tmp/job -- \
  python3 job.py --in data.csv
```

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
