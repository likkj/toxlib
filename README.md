# toxlib

**面向毒理学、抗氧化与分子毒理实验室的本地实验工作台：把一次实验从设计、排板、配液、记录、读数到统计作图，放进同一套本机桌面应用。**

96 孔板与 7 列 CSV · 试剂与溶液 · 仪器读数与 qPCR · 统计、剂量反应与作图 · CLI 与 AI 助手协作 · 插件扩展

当前版本 1.8.3 · Windows 11 x64 / macOS arm64 · 本地优先，数据留在本机项目目录 · GPL-3.0

[核心流程](#核心流程) · [核心能力](#核心能力) · [插件生态](#插件生态) · [快速开始](#快速开始) · [进阶使用](#进阶使用) · [技术栈](#技术栈) · [数据与限制](#数据与限制) · [文档与许可](#文档与许可)

---

## 核心流程

从新开项目到拿到 7 列板图、统计结果或 SVG 图，全部在本机完成；图形界面、命令行、脚本与 AI 助手读写同一份项目数据。

<table>
<tr>
<td width="50%" valign="top">
<strong>从一个实验设计到一块 96 孔板</strong><br />
选实验目的（急性毒性 / 抗氧化能力 / qPCR / 慢性毒性 / 其他），给 96 孔板排好组别、重复与注释，导出 7 列 CSV 与板布局 SVG 交给实验台。
</td>
<td width="50%" valign="top">
<strong>配制溶液、登记试剂与暴露基准</strong><br />
按 BCA / MDA / SOD / GPx / CAT 生成试剂计划，算母液与单步 / 连续稀释；化合物、试剂与环境暴露基准统一登记，可三级查找与引用。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>让仪器读数和实验过程留下记录</strong><br />
把酶标仪 xlsx / 原生 JSON 读数按孔位对回板并写入实验记录；qPCR .xls 直接与板设计联表算出相对表达量；每次运行留一个不可变目录。
</td>
<td width="50%" valign="top">
<strong>在软件内完成统计、剂量反应与作图</strong><br />
选好方法与记录直接跑统计、画图；受控重绘只改格式、不重算统计；一次导出 xlsx 数据表、.prism 数据表 zip 与 SVG 图。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>与命令行、脚本或 AI 助手协作</strong><br />
界面与 CLI 读写同一份项目数据；界面经只读 SSE 亚秒级跟随外部写入，也能读取多窗口状态或显式截图。
</td>
<td width="50%" valign="top">
<strong>装到自己电脑上并保持更新</strong><br />
Windows 11 x64 与 Apple 芯片 Mac 首装向导；软件内校验 sha256 更新、三档代理与本地版本包离线更新。
</td>
</tr>
</table>

---

## 核心能力

能力按实验主线分成 6 组卡片，命令行清单、设置页签与插件扩展点折叠在下方。

<table>
<tr>
<td width="50%" valign="top">

**实验设计与 96 孔板**

- 五类实验目的（急性毒性 / 抗氧化能力 / qPCR / 慢性毒性 / 其他），设计页按目的显隐字段；项目信息（背景 / 立足点 / 化合物关联 / 伦理 / 地点 / 周期）可编辑。
- 项目目录以 `study.toxproj` 为根，一实验一文件，板是独立对象（一块板可挂多个实验）。
- 组别前缀成组（如 `BC`、`BC-A-GAPDH`），六种铺孔方向（行优先、列优先、行蛇形、列蛇形及旧别名 `row` / `column`）。
- 生物 / 技术重复与先后序、板级逐位注释、Excel 式复制粘贴、板级撤销 / 重做；`plate batch-alias` / `generate-group` / `sync-design` / `unassign`。
- 同一块板单向投影 7 列 CSV（表头逐字 `孔位,组别,基因,稀释度,重复,类型,备注`，UTF-8 无 BOM）与板布局 SVG，屏幕网格与导出图同一渲染（`plate export seven-column` / `svg`）。

</td>
<td width="50%" valign="top">

**试剂、溶液、实体库与暴露基准**

- 试剂计划按 BCA / MDA / SOD / GPx / CAT 分块，含标准 / 背景空白 / 处理 / 损耗孔与孔位角色（`reagent plan`，可导 md / html）。
- 母液制备、浓度单位换算、单步或连续多步稀释（`reagent solve` / `convert` / `dilute`）；溶液产物可发布到项目 `baselines/`（`solution publish`，不写试剂库）。
- 化合物 `add` / `list` / `show` / `import` / `archive`：PubChem HTML 按 InChIKey 幂等导入、写共享库。
- 试剂 `add` / `list` / `show` / `update`：修改理由必填、修订只增不改、共享 / 内置层只读、归档与引用快照；项目内 → 跨项目共享库 → 内置库三级查找。
- 环境暴露基准 append-only 登记、列表 / 查看 / 引用 / 单位与介质换算 / 换算记录（`exposure baseline-add|baseline-list|baseline-show|baseline-ref|convert|records|record|methods`）；`acute check --exp` 跑 TG 202 参考判据（全部 warning、可逐条覆盖、不阻断保存）。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**实验记录、读数、qPCR 与运行**

- 记录 = 过程信息 + tidy 长表七列 `group,series,value,unit,replicate,sample,note`；宽表网格录入、剪贴板粘贴、逐格单位与百分比换算、照片附件、变量与公式预处理（`record preprocess`）、关联记录 / 试剂 / 板 / 化合物。LC50 宽表默认 1 行（设计有生物重复数时取该值），宽表按行逐重复落盘（第 r 行 → `replicate=r+1`，两侧都空的剂量格不出行、只填一侧不按 0 补）；分析入口对每个 `(剂量, 重复)` 成对校验后按剂量聚合，旧按列求和记录结果不变。CLI `record add` / `revise` 支持 `--log-base` / `--level` / `--lc50`（仅 `--kind lc50`，`--lc50` 与 `--log-base`/`--level` 互斥，只写记录不自动跑分析），`--photo` 对同一张照片（同 path + sha256）去重。
- 修订只增不改，并发冲突报 `E_STALE_REVISION`；可按指标分 sheet 导 xlsx（`record export`）。
- `record import-instrument` 只读解析酶标仪 xlsx / 原生 JSON（parse → 预览 → commit），不改仪器原始文件 → 孔位映射到已绑定板 → 写记录长表；BCA / SOD / GPx / CAT / MDA 五项由 `core/calculators/assays/` 纯函数计算。
- qPCR：`.xls` 解析 → 与板设计 join 并报 QC 差异 → ΔCt / ΔΔCt / 相对表达量 → 三份 CSV 与三图（相对表达量、熔解曲线、扩增曲线）+ RNA 测量记录与准备阶段计算（RNA 稀释 / 引物工作液 / Master Mix）。
- 每次运行一个不可变 `runs/<run_id>/` 目录，试剂计划可存为 run 产物并导 HTML / Markdown；`experiment trash` / `restore`、`trash list` / `purge`；`project export` / `import`（挑成员、映射 ID、处理冲突）。

</td>
<td width="50%" valign="top">

**统计、剂量反应与作图**

- 描述统计；t 检验（Student / Welch / 配对及对数正态、比值配对、Mann–Whitney / Wilcoxon 等扩展，效应量 / AICc / 残差诊断）；单样本 t / Wilcoxon；秩检验 Mann–Whitney / Kruskal–Wallis；方差齐性 Levene / Bartlett / Fligner；正态性 Shapiro / D'Agostino / Anderson；多重比较与 FDR Tukey / Dunn / Games–Howell / Dunnett / Bonferroni / Holm–Šidák / BH / BY（含紧凑字母标记与效应量）。
- 相关分析（Pearson / Spearman 矩阵）；列联表（卡方 / Fisher 精确，2×2 效应量）；ROC 曲线（AUC / 阈值表 / CI）；Bland–Altman 一致性；离群值识别（ROUT / Grubbs / 迭代 Grubbs）；简单逻辑回归（OR / 伪 R² / ROC）；Deming 回归（闭式 + jackknife CI）。
- ANOVA：经典单因素、Welch、重复测量（Mauchly 球形检验，Greenhouse–Geisser / Huynh–Feldt 校正与事后比较）、混合模型（R `lme4` / `lmerTest` / `pbkrtest` / `emmeans`）。
- 线性回归 / 标准曲线（斜率、截距与置信区间、R²、按 Y 反推 X 及 95% CI）；内置 probit LC50（35 档概率、拟合优度、置信区间；`analysis crosscheck-probit` 与 R 交叉复核）；内置插件 `spss-engine` 另提供 `spss_probit`（调用本机 SPSS production 模式，逐重复行提交，OXML 读 35 档 LCx 与拟合优度，需本机安装 SPSS）；R `drc` 剂量反应（LL.4 / LL.3 / W1.4 / BC.5，ED10/50/90、平行性与相对毒力）。
- 作图：分组柱图、剂量反应曲线、qPCR 三图、箱线图、折线图（误差线 SD / SEM 与原始点叠加）；自动图（残差图 / QQ 图 / 差异 CI 图 / 回归残差图，默认关）；受控重绘只改格式 / 坐标轴 / 标注 / 字母分组，不重算统计、不覆盖旧结果（写新 `analysis_id`）。
- `analysis export` 一次导出 xlsx 数据表、`.prism` 数据表 zip 与 SVG 图；`analysis methods` 列当前可用方法。
- 分析结果页「进入 Prism 修改图」（build-prism）不计划实现（已取消），不再作为延后项；需要数据表可用 `analysis export --format prism` 导出 `.prism` 数据表 zip（不含 analyses / graphs）。结果页顶部标签超长时在展示层单行省略（悬停看全文，页内 h2 与状态栏保留完整标题）；结果页新手教程覆盖结果标签 / 内容 / 工具栏 / 自动建图与应用等步骤。

</td>
</tr>
<tr>
<td width="50%" valign="top">

**命令行与自动化**

- 图形界面是六区工作台（标题栏 + 菜单栏 / 活动栏 / 资源管理器 / 多标签主区 / 底部面板 / 状态栏，外加欢迎视图）；命令行 `toxlib`（或 `python -m adapters.cli`）共 23 组、119 个叶子命令（含安装与依赖 CLI 化的 `agent` 组与风格包 `theme` 组），两者读写同一份项目数据。
- 1.8.0 起界面按 lap 风格设计系统重做（三层背景、低对比分隔线、`--tox-*` 语义 token、宿主统一 lucide 图标），六区外框尺寸 / 25 视图 / 8 设置页签不变；右侧栏只保留「本页信息 + Agent」两页签，底栏含 问题 / 输出 / 运行记录 三页签，通知中心为状态栏最右下角铃铛弹层（按实验分组、全部清除），状态栏极简，实验概览为树中实验子节点，设置左栏与左侧资源管理器均可拖拽并持久化；报错统一在底部问题面板标红并按类别引导（bug 类可一键打开预填反馈对话框）；导览卡片放大并分段。
- 全局选项 `--project PATH`（或环境变量 `TOXLIB_PROJECT`，必填，CLI 不从当前目录猜项目）、`--json`、`--out`、`--quiet`、`--dry-run`、`--force`、`--format {json,md,html,csv,png}`、`--version`。
- 统一输出 `{ok, data, error, warnings}` 信封；退出码 0 成功 / 1 业务或闸门失败 / 2 用法错误。
- `external run -- CMD…` 在受管工作目录跑外部 CLI（`--timeout` / `--expect` / `--workdir` / `--keep`）；`feedback submit` / `list` / `resolve` / `export` 本机记录、标记与打包使用反馈。

</td>
<td width="50%" valign="top">

**实时跟随、界面状态与插件**

- `live-follow`（内置默认启用、可停用）：经只读 SSE `GET /api/plugins/live-follow/events` 亚秒级跟随同项目其他进程（CLI / AI）写入，自动刷新树 / 实验列表 / 右栏运行记录 / 当前视图；编辑态不被静默覆盖，只提示「外部有修改，点击重新载入」。
- 任务进度：写命令与 `analysis run` 写 `.toxlocal/task-status/<task_id>.json`，右下角任务浮层显示运行中与最近完成 / 失败。
- `ui-inspector`（内置默认启用、可停用）：`toxlib ui state --json` 返回多窗口 `windows[]` / `selected_window_id`，含未保存草稿实际值（`--window ID` / `--all`；`records.draft` 只读字段含 `lc50.model` 宽表与 `photos{name,path,sha256}`，无草稿写回通道）；`toxlib ui screenshot --out PATH --json` 显式截图（`--method auto|window|render`），只落本机状态目录、显式触发、不自动上传。
- 8 个内置插件：`demo-overview`（示例：概览附注与注册表示例）、`analysis-toolkit`（内置分析与 xlsx / prism / svg 导出）、`plot-toolkit`（箱线图 / 折线图）、`live-follow`、`ui-inspector`、`agent-panel`（右侧栏 Agent 面板）、`notify-hub`（通知中心）、`spss-engine`（SPSS LC50 probit 外部引擎与设置页可用性检测）。

</td>
</tr>
</table>

<details>
<summary>23 组命令清单与典型调用</summary>

`project` / `experiment` / `trash` / `compound` / `reagent` / `solution` / `plate` / `run` / `rules` / `assay` / `plugin` / `theme` / `ui` / `agent` / `settings` / `external` / `analysis` / `feedback` / `exposure` / `acute` / `record` / `qpcr` / `update`。

```bash
python -m adapters.cli project init demo --study-id demo --purpose "示例研究"
python -m adapters.cli experiment init --project demo --exp exp-qpcr-01 --purpose qpcr
python -m adapters.cli plate create --project demo --plate p1 --assay qPCR
python -m adapters.cli plate assign --project demo --plate p1 --group G1 --wells A1,A2,A3 --alias BC
```

</details>

<details>
<summary>8 个设置页签</summary>

通用 / 快捷键 / 存储位置 / 依赖与环境 / 运行 / 网络 / 插件 / 关于。35 条命令注册表可改键、导入导出；「存储位置」迁移只复制不删除旧目录。

</details>

<details>
<summary>插件扩展点</summary>

- 后端扩展点：`analysis`（分析后端）、`figure_renderer`（图渲染）、`external_tool`（外部工具）、`service`（服务）、`register_plugin_action`（插件后端动作）、`http_route`（宿主 HTTP/SSE 路由，挂 `/api/plugins/<plugin_id>/…`，停用不注册）。
- 前端扩展：`plugin_api` 的 `getUiState` / `subscribeUiEvents` / `refreshView` / `refreshCurrentView` / `createPluginViewState`（插件视图状态持久化，宿主路由 `/api/plugin-view-state/<plugin_id>`）与 7 类 `contributions` 声明。
- 状态目录：`plugin_state_dir` = `<state_home>/plugin-state/<plugin_id>/`，只存本机。

</details>

> [!NOTE]
> 统计与绘图是可插拔的分析后端，不替代专用统计软件，也不是通用科学计算器。内置方法已含相关、列联表、ROC、Bland–Altman、离群值、简单逻辑回归与 Deming 回归；暂不含双向 / 三因素 ANOVA、广义线性模型、生存分析、PCA 等（以 `toxlib analysis methods --json` 为准）；R 剂量效应需要本机 R 与 `drc` 包；R 剂量效应与 qPCR 三图不支持受控重绘；`analysis export` 的 `.prism` 只写数据表 zip，不含 analyses / graphs；结果页「进入 Prism 修改图」（build-prism）不计划实现（已取消），可改用 `analysis export --format prism` 导出数据表 zip。

---

## 插件生态

内置统计和界面不够时，可以用插件扩展分析后端、绘图与前端界面；软件自带 8 个插件，也能从 zip 安装自己的插件。

- **`demo-overview`** — 示例插件：概览附注与注册表示例。
- **`analysis-toolkit`** — 内置分析与 xlsx / prism / svg 导出（结果页「进入 Prism 修改图」不计划实现（已取消），数据表可用 `analysis export --format prism` 导出数据表 zip）。
- **`plot-toolkit`** — 箱线图 / 折线图。
- **`live-follow`** — 只读实时跟随与任务进度，默认启用、可停用。
- **`ui-inspector`** — 界面状态与截图，默认启用、可停用。
- **`agent-panel`** — 右侧栏 Agent 面板：Claude / Codex / dsh / Hermes 四 provider 会话（Hermes 走 ACP over stdio）、会话附件上传与图片粘贴 / 预览、会话标签与历史管理、复制提示词、环境探测与一键安装（另有 `toxlib agent` 命令行组同能力），默认启用、可停用。
- **`notify-hub`** — 通知中心：注册 `notify.broker` 服务供其它插件投递本机通知，保留本地历史，默认启用、可停用。
- **`spss-engine`** — SPSS 引擎（LC50 probit）：调用本机 SPSS `stats.exe` 的 production 模式跑 `spss_probit`（逐重复行提交、从 OXML 读 35 档 LCx 与 Pearson 拟合优度），设置页「SPSS 引擎设置」只读检测 SPSS 可用性并以链接展示下载途径（不自动下载 / 抓取），默认启用、可停用。

**管理与生命周期**：`plugin install <zip>` / `list` / `enable` / `disable` / `uninstall` / `restart` / `registrations` / `action`；安装、启用、停用与卸载写清单，重启进程后生效（`plugin restart` 触发重启）；用户插件在 `<state_home>/plugins/<id>/`，随包插件目录只读；manifest 严格校验，zip 限制文件数与体积、拒绝路径穿越与符号链接。

**信任模型**：插件后端与宿主同进程运行——不是安全沙箱，可读写文件与网络，只安装可信来源的插件。扩展点与状态目录见「核心能力」折叠块；制作方法见《插件制作指南》。

> [!WARNING]
> 插件更新尚无后端；Prism / toxfig 外部引擎插件尚未内置，SPSS 仅内置 `spss-engine` 的 LC50 probit（`spss_probit`）与可用性检测，通用 SPSS 分析未接（`analysis-toolkit` 的「进入 Prism 修改图」不计划实现（已取消），数据表可用 `analysis export --format prism` 导出数据表 zip；toxfig 表投影目前只有定义与测试，未接导出）。

---

## 快速开始

在 Windows 11 或 Apple 芯片 Mac 上装好 toxlib，之后在软件内检查更新、配置代理，或用本地版本包离线更新。

### Windows 11 x64 首装

`toxlib-installer.exe` 提供 tkinter 向导与 `--yes` 非交互入口；扫描本机 Python / R 并给出三态依赖选择——自动选择 / 按来源分组的候选 / 下载官方；安装 Python 环境与 uv、R 与目标 R 包（`drc` / `lme4` / `pbkrtest` / `lmerTest` / `emmeans`，以可加载性验收，失败按 CRAN 镜像回退）、薄壳、CLI 与 skill，并写 `installer.json`。详细步骤见《Windows 首装下载器》。

### macOS（Apple 芯片）首装

下载 `ToxlibInstaller.app.zip`，解压后打开 `ToxlibInstaller.app`。应用为 ad-hoc 签名、未公证，浏览器下载首次打开会被 Gatekeeper 拦截：在终端执行 `xattr -dr com.apple.quarantine /Applications/Toxlib.app`（安装器同理），或在系统设置里选择「仍要打开」。安装结果是薄壳 `.app` + 下载器 + CLI shim + skill，带 R（`drc`）与 `r_portable`。

### 从源码运行

```bash
python -m pip install -e .
python -m adapters.ui --port 8765 --open-browser   # 图形界面；Windows 也可双击 start-ui.bat
toxlib --help                                      # 命令行；也可 python -m adapters.cli --help
```

需要 Python ≥ 3.10；运行期第三方依赖只有 `xlrd>=2.0.1`（读 `.xls`）与 `openpyxl>=3.1`（记录导出 xlsx）。R 仅在使用 R 剂量效应 / 混合模型时需要。

### 软件内更新

读取 GitHub Releases 的 `versions.json`（`https://github.com/likkj/toxlib/releases/latest/download/versions.json`），校验 sha256 后暂存并就地覆写源码，重启生效，失败保留上一版可回滚；若 `pyproject.toml` 依赖变化会增量 `uv pip install`，更新后补装缺失的 R 目标包。代理支持「关闭 / 默认模式（只填端口）/ 高级模式（HTTP(S) 地址与可选认证）」，不支持 socks5；也可在「设置 → 关于」指定本地版本包（目录或单个 zip / tar.gz）离线更新。详见《网络代理与本地版本包说明》。

> [!WARNING]
> 首次安装的安装器下载、DOI 校验与插件自身网络请求不读取「设置 → 网络」里的代理；Mac 原生文件选择面板、安装流程与 R 包实机运行未手测。

---

## 进阶使用

图形界面之外，命令行、实时跟随、界面状态与反馈接口让脚本、AI 助手和排障工具都能操作同一个项目。

### 命令行与脚本

`toxlib` 与 `python -m adapters.cli` 读写同一份项目数据。先用 `--project` 指向项目根（或设置环境变量 `TOXLIB_PROJECT`），需要机器可读结果时加 `--json`（统一 `{ok, data, error, warnings}` 信封；退出码 0 成功 / 1 业务或闸门失败 / 2 用法错误）。接着前面的典型调用，继续导出板图、生成试剂计划、写入记录并跑统计：

```bash
python -m adapters.cli plate export seven-column --project demo --plate p1 --out assets/plate-001.csv
python -m adapters.cli reagent plan --assay BCA --treatnum 3 --bio 3 --format md
python -m adapters.cli record add --project demo --exp exp-qpcr-01 --data long.csv --summary "第一次测量"
python -m adapters.cli analysis run --project demo --method describe --record rec-abc123
```

### 实时跟随与任务进度

`live-follow` 插件默认启用：界面经只读 SSE `GET /api/plugins/live-follow/events` 亚秒级跟随同一项目里其他进程（CLI / AI）的写入，自动刷新树 / 实验列表 / 右栏运行记录 / 当前视图（板、概览、设计、记录、分析历史、项目信息）；编辑态不会被静默覆盖，只提示「外部有修改，点击重新载入」。写命令与 `analysis run` 把任务状态写进 `.toxlocal/task-status/<task_id>.json`，右下角任务浮层显示运行中与最近完成 / 失败。

### 界面状态与截图

`ui-inspector` 插件默认启用：`toxlib ui state --json` 返回多窗口 `windows[]` / `selected_window_id`，含未保存草稿的实际值（支持 `--window ID` / `--all`；`records.draft` 含只读 `lc50.model` 宽表与完整 `photos{name,path,sha256}` 对象，并提供 `ui-inspector.draft.apply` / `ui-inspector.draft.ack` 插件动作把 patch 写回当前打开的 records 表单——只填不保存、逐键 base 冲突校验、photos 等只读；skill 文档同步 LC50 录入、照片落点与去重、写前先读 ui state 草稿）；`toxlib ui screenshot --out PATH --json` 显式截图（`--method auto|window|render`；Windows OS 窗口实测、无头 Chrome / Edge render；macOS `screencapture` 路径已实现但未实机核验）。状态与截图只落本机状态目录、显式触发、不自动上传。

### Agent 面板与 `toxlib agent`

右侧栏 Agent（内置插件 `agent-panel`）支持 Claude / Codex / dsh / Hermes 四种会话后端：模型 / 权限 / Effort 选择与会话内实时更新、消息附件（`pdf / txt / md / csv / xlsx / png / jpg / jpeg`，单文件 ≤10MB、每条 ≤5 个；图片可 Ctrl+V 粘贴、缩略图与预览弹窗缩放 / 下载；附件只落本机插件状态目录，各后端不支持的类型会明确报错）、会话标签（重命名 / 拖动排序 / 右键菜单 / 中键关闭）、历史搜索与归档置顶、对话目录与悬浮导航、Ask 问答 dock、队列三操作（立即引导 / 编辑 / 丢弃）、上下文用量与手动压缩 / 整会话分叉、新手引导与「复制提示词」（设置页安装与依赖卡片可一键复制给已安装的 agent 配置）。1.7.1 起工具调用卡与思考过程默认折叠（思考过程流式输出并在折叠标题显示进展），b-1459 起 Claude TodoWrite 调用渲染为常显待办清单卡片（逐次调用各一张，标题「待办」+ 已完成/总数，非折叠工具卡），插话不再误报回合出错且手动中断显示「已中断」，AskUserQuestion 对齐 dashboard（显式工具清单、选项预览、必答校验、多选字符串回传、停止结算 pending），上下文用量在回合结束与打开弹窗时刷新，置顶 user 条随视口聚焦消息切换并可点击跳转，界面上下文带入当前记录照片路径与项目素材；1.7.2 起输入框输入 `/` 弹出 slash 命令补全菜单（`/context` `/compact` `/fork`，键盘 / 鼠标选中只插入命令不自动发送）。1.7.3 起：正文可选文字（`.editor-views` 选区弹出浮动工具条 / 右键菜单：在名词索引中搜索 / 引用到 Agent / 复制），引用到 Agent 冻结为 `quote` 上下文快照（chip 标「已引用」可取消，切页回落实时；不自动预填 / 发送）；历史会话面板对齐 claudian（状态中文、当前 / 已打开 / 运行中标注、待输入徽标、行主区点击恢复、hover 在新标签打开、非 live 恢复自动加载历史、复用原会话不重复建行、限高紧凑单行副标题与标签序号、右上角删除小叉、已归档行取消归档）；1.8.0 起 Agent 面板设置页按 Claudian 重排为 通用 / 提供商 / 安装与依赖 顶层页签（提供商页内单色图标切换 Claude / Codex / dsh / Hermes，各 provider 头卡 / 安装方式 / 模型 / 权限 / 环境变量 / 保存），样式在模块加载即注入；新手引导扩为 12 步（第 6 步真实选中文字示范回填名词索引）；Claude `--permission-prompt-tool=stdio` 恢复 AskUserQuestion、`CLAUDE_CODE_ENABLE_TASKS=0` 暴露 TodoWrite。安装与依赖页只读检测 Node / npm / Claude / Codex / dsh / Hermes / CC Switch；建议先生成只读计划、核对确认后再执行。同样的探测、检查更新、计划与任务操作可用 `toxlib agent probe|updates|plan|start|cancel|job|upgrade-all|enable|disable`（对应插件动作，先 `toxlib --help` 确认本版含 `agent` 组）。

### 外部命令与反馈

**外部命令**：`toxlib external run -- CMD…` 在受管工作目录跑外部 CLI，可设 `--timeout`、`--expect`、`--workdir`、`--keep`。
**反馈**：`toxlib feedback submit` / `list` / `resolve` / `export` 在本机记录、标记与打包使用反馈。

### 设置与网络

8 个页签——通用 / 快捷键 / 存储位置 / 依赖与环境 / 运行 / 网络 / 插件 / 关于；通用页含风格包「主题管理」（列出内建 / 预置 / 用户主题并支持切换、导入 zip、删除预置与用户主题，内建不可删）；随包预置主题 Shimmering Focus（MIT）与 Primary（GPL-3.0）首次启动时 seed 到用户主题目录（可删且不复活；已 seed 的旧副本不会自动覆盖，需重新导入 zip）；35 条命令注册表可改键、导入导出；存储位置迁移只复制不删除旧目录。本机服务无 token 鉴权（仅回环 + POST 同源校验，本机信任模型），不要暴露到公网；右侧栏 Agent 面板由内置插件 `agent-panel` 提供（默认启用、可停用）。

> [!NOTE]
> 实时跟随是单向只读展示，不是双向协同编辑，也不做版本合并；保存冲突仍是 last-writer-wins（靠 `.toxlocal/backups` 兜底）；多标签页各自连接（流式并发上限 16）；自身写约 1.2 秒回声抑制可能少刷新一次同区外部写入。

> [!WARNING]
> UI 状态草稿值与截图可能含敏感信息，只落本地且必须显式命令触发。多窗口 front 是启发式，状态 TTL 15s；Windows 窗口匹配依赖标题含 `toxlib` 且窗口可见非最小化，DPI / 多屏 / 缩放组合未穷举；无头 render 只能还原磁盘态，不含未保存草稿与打开中的对话框；macOS `screencapture` 路径未实机核验。

---

## 技术栈

toxlib 以 Python 实现、界面为原生前端，运行期第三方依赖只有两个包，在本机即可运行。

- **语言与版本**：Python ≥ 3.10。
- **运行期依赖**：第三方包只有 `xlrd>=2.0.1`（读 `.xls`）与 `openpyxl>=3.1`（记录导出 xlsx）。
- **可选 R**：仅在使用 R 剂量效应 / 混合模型时需要，涉及 `drc` / `lme4` / `lmerTest` / `pbkrtest` / `emmeans`。
- **服务与前端**：本机回环 HTTP 服务 + 只读 SSE；原生前端，无构建链。
- **安装器**：tkinter 向导，支持 `--yes` 非交互。

---

## 数据与限制

默认情况下实验数据只在本机项目目录与状态目录里，不需要账号或网络；了解它做什么、不做什么，有助于正确使用。

**适合谁**
- 毒理学、抗氧化与分子毒理实验室里，想把设计、排板、配液、记录、统计与出图放在同一个本机项目里的人。
- 想用命令行、脚本或 AI 助手操作同一份项目数据的人。

**数据放在哪里**
- 项目目录由你自选，根是 `study.toxproj`，旁边是 `experiments/`、`plates/`、`records/`、`runs/`（每次运行不可变）、`analysis/`、`library/`、`assets/`。
- `.toxlocal/` 放本机私有状态（最近项目、UI 态、锁、撤销与备份、`task-status/`）。
- 跨项目共享库、本机状态目录、缓存目录可在「设置 → 存储位置」指定；插件状态只写 `<state_home>/plugin-state/<plugin_id>/`。
- 仓库里只放代码与文档，运行数据不写进仓库。

**本地优先**
- 本机回环 HTTP 服务 + 原生前端（无构建链）；不做云同步、多用户、协作或账号权限，没有遥测上传。

**不替代什么**
- 不替代实验室操作与安全规范，不替代仪器软件，不替代专用统计软件，也不是通用科学计算器；不做生物学结论解释，计算结果与判据需使用者自行判断。

**已知限制**

| 方面 | 已知限制 |
|---|---|
| 内置统计 | 已含相关、列联表、ROC、Bland–Altman、离群值、简单逻辑回归与 Deming 回归；暂不含双向 / 三因素 ANOVA、广义线性模型、生存分析、PCA 等；当前方法清单以 `toxlib analysis methods --json` 为准。 |
| 分析与导出 | `analysis export` 的 `.prism` 只写数据表 zip，不含 analyses / graphs；结果页「进入 Prism 修改图」（build-prism）不计划实现（已取消），可改用 `analysis export --format prism` 导出数据表 zip；R 剂量效应与 qPCR 三图不支持受控重绘；R 剂量效应需本机 R 与 `drc` 包。 |
| 外部引擎插件 | 内置 `spss-engine` 仅覆盖 LC50 probit（需本机已装 SPSS，通过 `TOXLIB_SPSS_EXE` 或默认路径定位，通用 SPSS 分析未接）；Prism / toxfig 外部引擎插件尚未内置（「进入 Prism 修改图」不计划实现（已取消），数据表可用 `analysis export --format prism` 导出；toxfig 表投影目前只有定义与测试，未接导出）。 |
| 回收站与试剂导出 | CLI `trash purge` 无法把条目送系统回收站（报 `E_TRASH_SYSTEM_UNAVAILABLE` 并保留条目；界面「回收站」页删除所选可送系统回收站）；试剂表 xlsx 未实现（`reagent plan` 可导 md / html）。 |
| 插件 | 插件后端与宿主同进程运行（非沙箱，可读写文件 / 网络），只安装可信来源的插件；插件更新尚无后端。 |
| 实时跟随 | 单向只读展示，不是双向协同编辑，也不做版本合并；保存冲突为 last-writer-wins（靠 `.toxlocal/backups` 兜底）；多标签页各自连接（流式并发上限 16）；自身写约 1.2 秒回声抑制可能少刷新一次同区外部写入。 |
| UI 状态与截图 | 草稿值与截图可能含敏感信息，只落本地且必须显式命令触发；多窗口 front 是启发式，状态 TTL 15s；Windows 窗口匹配依赖标题含 `toxlib` 且窗口可见非最小化，DPI / 多屏 / 缩放组合未穷举；无头 render 只能还原磁盘态（不含未保存草稿与打开中的对话框）；macOS `screencapture` 路径未实机核验。 |
| 安装与平台 | 重建应用仅 macOS GUI 提供；Mac 原生文件选择面板 / 安装流程 / R 包实机运行未手测；首次安装的安装器下载、DOI 校验与插件自身网络请求不读取「设置 → 网络」里的代理。 |
| 本机服务与界面 | 本机服务无 token 鉴权（仅回环 + POST 同源校验，本机信任模型），不要暴露到公网；右侧栏 Agent 面板由内置插件 `agent-panel` 提供，不自管凭据，会话依赖本机已安装并登录的 Claude / Codex / dsh / Hermes CLI（真实 CLI 登录会话、附件发送、Hermes 真实模型会话、真实 Claude 2.1.354 的插话 / 思考流式 / AskUserQuestion（b-1455 已按探针补 `--permission-prompt-tool=stdio`、b-1457 默认注入 `CLAUDE_CODE_ENABLE_TASKS=0` 以暴露 TodoWrite，工具暴露与 can_use_tool 协议经 mock 探针验证、用户真机确认工具可调用，真实 GUI 端到端与 auto 模式仍未核）、b-1459 TodoWrite 待办清单卡片（离线事件序列检查已过，真实 GUI/浏览器观感与实时 SSE partial 次序未核〔未核〕）、1.7.3 文字选中浮动工具条 / 右键菜单与历史会话面板（真实 pywebview 窗口与窄栏观感、真实后端 / CLI 下 `reuseFromSessionId` 端到端时序未核〔未核〕）/ 上下文用量增长与真实浏览器剪贴板粘贴 / 拖拽 / 预览弹窗 / 置顶条滚动观感与读屏播报未纳入自动化验证或未人工实测）。 |

> [!TIP]
> 换机或备份时可用 `project export` / `import` 迁出 / 迁入项目包（可挑成员、映射 ID、处理冲突）；项目数据与私有状态都留在本机，不会自动上传。

---

## 文档与许可

公开仓库随附 5 份文档与许可证，按需查阅。

- **插件制作** — [插件制作指南](docs/插件制作指南.md)：插件 manifest、后端 / 前端扩展点、HTTP/SSE 路由、状态目录与测试示例。
- **主题制作** — [主题（风格包）制作指南](docs/主题制作指南.md)：风格包 manifest / CSS token 与亮暗、校验与安全边界、zip 安装 / 预置主题 / Obsidian 主题转换。
- **化合物库导入** — [化合物库 PubChem 导入引导](docs/architecture/化合物库PubChem导入引导.md)：从 PubChem 导出并导入化合物库的分平台步骤（含截图）。
- **代理与离线更新** — [网络代理与本地版本包说明](docs/architecture/网络代理与本地版本包说明.md)：设置 → 网络三档代理、本地版本包与手动下载更新。
- **Windows 安装** — [Windows 首装下载器](docs/architecture/29_Windows首装下载器.md)：Windows 首装下载器、依赖选择、R 包验收与软件内更新。

本项目以 GNU General Public License v3.0（GPL-3.0）发布，全文见 [LICENSE](LICENSE)。
