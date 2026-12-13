# 分析（analysis）与外部命令（external）

分析跑在**实验记录的长表**上，产物落 `<项目根>/analysis/<analysis_id>/`；与 `run` 同层、
独立对象，不进 run。外部命令是给受管进程用的，不碰项目数据。

## 分析

```bash
toxlib analysis run --project P --method t_test \
  --record REC-1 --record REC-2 --series 值 --test welch --alpha 0.05 --json

toxlib analysis run --project P --method dose_response \
  --record REC-DOSE --model LL.4 --reference curve1 --timeout 120 --json
```

- `--method` 必填；`--record` 至少一条，可重复；多指标记录必须给 `--series`。
- `--exp` 可选：校验这些记录确实属于该实验。
- `--analysis-id` 可指定产物目录名（默认自动生成）；`--no-figure` 不出 SVG。
- 同一 `analysis_id` 目录已存在会拒绝（分析产物不可覆盖）。

### method 与参数

| method | `--test` 取值 | 说明 |
|:--|:--|:--|
| `describe` | —— | 描述统计 |
| `t_test` | `student` / `welch` / `paired` | 两组均值 |
| `rank_test` | `mannwhitney` / `kruskal` | 非参数 |
| `variance_homogeneity` | `levene` / `bartlett` / `fligner` | 方差齐性 |
| `normality` | `shapiro` / `normaltest` / `anderson` | 正态性 |
| `multiple_comparison` | `tukey` / `dunn` / `games_howell` / `dunnett` | Dunnett 要 `--control <组名>` |
| `dose_response` | —— | R 的 drc；`--model` / `--reference` / `--timeout` |
| `probit` | —— | 急性 probit / LCx（LC50 与 Fieller 95% CI）；输入是 `(dose, ntested, ndead)` 三元组 |

注册表还注册了 `anova`（单因素 ANOVA）、`linear_regression`（线性回归 / 标准曲线）、
`qpcr_figures`（qPCR 三图）；GUI 分组见 `adapters/ui/web/analysis.js:86-90`。
`analysis run --method` 接受任何已注册键，但 CLI 只透传
`--series / --test / --control / --model / --reference / --alpha / --timeout`；
qPCR 出图走 qPCR 视图，probit 的入口见下。

统计方法的输出在 `data` 里（统计量、p 值、检验名）；除 `describe` 外通常还带
柱状图 SVG（`figure`）。

### 剂量效应（R + drc）

- 模型：`LL.4` / `LL.3` / `W1.4` / `BC.5`；`--reference` 是相对毒力的参考曲线。
- 输出含 `parameters`、`ed`（ED10/50/90、SE、区间）、`parallelism`、`relative_potency`，
  以及剂量-反应 SVG。
- **R 定位顺序**：`TOXLIB_RSCRIPT` → `TOXLIB_R_HOME` / `R_HOME` 下的 `bin/Rscript` →
  随包/状态根 `r_portable/bin/Rscript` → macOS 常见路径（Homebrew / R.framework）→ PATH。
- 每次分析先跑一个**依赖探针**：Rscript 找得到但 `library(drc)` 失败 → 抛
  `AnalysisUnavailable`，CLI 归 `E_ANALYSIS_UNAVAILABLE`（退 1），**不是** `E_ANALYSIS_FAILED`。
  按 `references/troubleshooting.md` 的「R / drc」一节处理。

### 急性 probit / LC50

后端键 `probit`（`adapters/analysis/backends.py:322`）：对 dose 取对数后拟合二项 probit，
输出 `lcx`（35 档）+ `lc50` + 拟合系数 / 优度，CI 用 Fieller。

- **GUI 入口**：急性视图「LC50分析」或记录树「LC50结果录入」→ 两块宽表
  （受试数表 + 死亡数表），可挂一篇同实验记录（`refs.records`）。
- **CLI 入口**：`toxlib analysis crosscheck-probit`——给含 `dose,ntested,ndead`
  三列的 CSV，同时跑 Python 主实现与 R(drc) 并互校：

  ```bash
  toxlib analysis crosscheck-probit --csv triplets.csv --log-base 10 --level 0.5 --alpha 0.05 --json
  ```

  `--log-base` 取 `10`（默认）或 `e`；`--level` 是 LCx 的概率档（默认 0.5）。
  **不落盘、不是分析后端**，返回 Python 与 R 两套结果。
- 〔事实〕`analysis run --method probit` 在 CLI 上喂不进数据：`build_stats_input` 只保留
  7 列长表（`core/design/experiment_record.py:307-310` 拒绝未知列），而 CLI 不透传 probit 需要的
  `ndead_series` / `ntested_series`。要出 LC50 用上面两条入口。

### 导出（GUI）

分析页只有一个「导出」按钮（b-757 把原七个动作合并），点开**两段弹窗**：

1. 选格式与位置：`xlsx`（Excel 工作簿）、`prism`（`.prism` 数据表工程）、`svg`
   （当前分析已落盘的图，没有图时禁用并给原因）；位置用宿主「另存为」对话框，可存到任意位置。
2. 成功后二选一：「在 Prism 里打开」（仅 `prism`）或「定位文件」。

**没有 `.pzfx`、没有复制 TSV**——旧的兼容 XML 格式与剪贴板已在 b-757 下线
（`plugins/analysis-toolkit/analysis_toolkit_export.py:18`、`:49-50`）。
这是 GUI 插件动作，不是 CLI 子命令；CLI 侧只有 `analysis run` 落盘 SVG 与
`record export` 导 xlsx。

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
`status` 与输出尾部；**不要只看退出码**。

`external run` 不需要 `--project`（不读写项目数据）。
