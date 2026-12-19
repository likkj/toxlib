# toxlib

面向毒理学、抗氧化与分子毒理实验室的本地实验工作台。把一次实验从设计 → 96 孔板排板 →
配制溶液 → 做实验与仪器读数 → 记录 → 统计分析、剂量反应与作图 → 导出，放进同一套本机桌面应用；
图形界面、命令行、脚本与 AI 助手读写同一份项目数据。数据默认留在本机项目目录，不依赖云端账号。
当前版本 1.5.0。

## 从一个实验设计到一块 96 孔板

新开一个项目、填好研究背景与实验目的，给 96 孔板排好分组，再把 7 列 CSV 与板图交给实验台——
这是最常见的起点。

- **项目与实验**：项目目录以 `study.toxproj` 为根，一个实验一份文件，板是独立对象（一块板可挂到
  多个实验）。内置五类实验目的——急性毒性、抗氧化能力、qPCR、慢性毒性、其他；设计页按目的逐项
  显隐字段，项目信息（背景 / 立足点 / 化合物关联 / 伦理 / 地点 / 周期）可编辑。
- **96 孔板编辑**：按组别前缀成组（如 `BC`、`BC-A-GAPDH`），支持六种铺孔方向（行优先、列优先、
  行蛇形、列蛇形，及旧别名 `row` / `column`）、生物学 / 技术重复与先后序、板级逐位注释；支持
  Excel 式复制粘贴、板级撤销 / 重做、批量别名（`plate batch-alias`）、按规则生成组
  （`plate generate-group`）、与设计同步（`plate sync-design`）和移出组（`plate unassign`）。
- **导出**：同一块板单向投影出 7 列 CSV（表头逐字 `孔位,组别,基因,稀释度,重复,类型,备注`，
  UTF-8 无 BOM）与板布局 SVG；屏幕网格与导出图同一渲染实现（`plate export seven-column` /
  `plate export svg`）。
- **边界**：板是布局与分组对象，不判断分组在生物学上是否合理。

## 配制溶液与登记试剂、化合物和暴露基准

排完板后，按 BCA / MDA / SOD / GPx / CAT 试剂盒算试剂计划、配母液和工作液，并把用到的化合物、
试剂与环境暴露基准登记下来。

- **试剂计划**：按检测指标（BCA / MDA / SOD / GPx / CAT）分块，含标准 / 背景空白 / 处理 /
  损耗孔与孔位角色（`reagent plan`；可导 md / html）。
- **溶液配制与发布**：母液制备、浓度单位换算、单步或连续多步稀释（`reagent solve` / `convert` /
  `dilute`），界面有溶液配制视图，可从试剂库带出浓度 / 溶剂 / 体积；配好的产物可发布到项目
  `baselines/`（`solution publish`，不写试剂库）。
- **实体库与试剂库**：项目内 → 跨项目共享库 → 内置库三级查找；化合物手动新增、PubChem HTML
  导入（按 InChIKey 幂等，写共享库）、归档 / 恢复（`compound add|list|show|import|archive`）；
  试剂新增、编辑（修改理由必填，修订只增不改，共享 / 内置层只读）、归档与引用快照
  （`reagent add|list|show|update`）。
- **环境暴露基准**：append-only 登记、列表 / 查看 / 引用（到 Study 或某个实验）、单位与介质换算、
  换算记录查询（`exposure baseline-add|baseline-list|baseline-show|baseline-ref|convert|records|record|methods`）。
- **急性毒性判据**：`acute check --exp` 对实验设计跑 TG 202 参考判据，结果全部为 warning、
  可在设计里逐条覆盖，不阻断保存。
- **边界**：急性判据只是参考提示，不替代实验室规范；试剂表 xlsx 未实现（`reagent plan` 导
  md / html）。

## 让仪器读数和实验过程留下可追溯记录

酶标仪跑完板后，把 xlsx 或仪器原生 JSON 读数按孔位对回板、写进实验记录；qPCR 导出 `.xls`
直接与板设计联表算出相对表达量。每条记录、每次运行都留痕，方便回溯。

- **实验记录网格**：一条记录绑定一个实验，内容 = 过程信息 + tidy 长表
  （`group,series,value,unit,replicate,sample,note` 七列）；支持宽表网格录入、剪贴板粘贴、
  逐格单位与百分比换算、照片附件、变量与公式预处理（`record preprocess`）、关联记录 / 试剂 /
  板 / 化合物。
- **修订只增不改**：历史版本不可再改，并发冲突报 `E_STALE_REVISION`；可按指标分 sheet 导 xlsx
  （`record export`）。
- **酶标仪读数与抗氧化计算**：`record import-instrument` 只读解析酶标仪 xlsx / 原生 JSON
  （parse → 预览 → commit）→ 孔位映射到已绑定的板 → 写入记录长表；BCA / SOD / GPx / CAT / MDA
  五项检测由 `core/calculators/assays/` 的纯函数计算。
- **qPCR**：`.xls` 解析 → 与板设计 join 并报 QC 差异 → ΔCt / ΔΔCt / 相对表达量 → 三份 CSV
  投影与三张图（相对表达量、熔解曲线、扩增曲线）；另有 RNA 测量记录与准备阶段计算
  （RNA 稀释 / 引物工作液 / Master Mix）。
- **运行记录**：每次运行一个不可变 `runs/<run_id>/` 目录；试剂计划可存为 run 产物并导出
  HTML / Markdown。
- **回收站与项目包**：实验移入回收站 / 恢复（`experiment trash` / `restore`、`trash list` /
  `purge`）；项目导出 / 导入 zip 包（`project export` / `import`，可按实验挑成员、映射 ID、
  处理冲突）。
- **边界**：CLI `trash purge` 不加载平台实现，无法把条目送系统回收站（报
  `E_TRASH_SYSTEM_UNAVAILABLE` 并保留条目；在界面「回收站」页删除所选可送系统回收站）；
  导入器只读解析，不改仪器原始文件。

## 在软件内完成常用统计、剂量反应与作图

记录写好之后不必先导出：在分析页选方法和记录，直接跑统计、画图，再把数据表或图交给更专门的工具。

- **内置 Python 统计**：描述统计；t 检验（Student / Welch / 配对，及对数正态、比值配对、
  Mann–Whitney / Wilcoxon 等扩展，支持效应量 / AICc / 残差诊断）；单样本 t / Wilcoxon；
  秩检验（Mann–Whitney / Kruskal–Wallis）；方差齐性（Levene / Bartlett / Fligner）；正态性
  （Shapiro / D'Agostino / Anderson）；多重比较与 FDR（Tukey / Dunn / Games–Howell / Dunnett /
  Bonferroni / Holm–Šidák / BH / BY 等，含紧凑字母标记与效应量）。
- **方差分析**：经典单因素 ANOVA、Welch ANOVA、重复测量 ANOVA（Mauchly 球形检验，
  Greenhouse–Geisser / Huynh–Feldt 校正与事后比较），以及不平衡 / 缺失数据时的混合模型
  （R `lme4` / `lmerTest` / `pbkrtest` / `emmeans`）。
- **回归与剂量效应**：线性回归 / 标准曲线（斜率、截距与置信区间、R²、可按 Y 反推 X 及 95% CI）；
  内置 probit LC50（35 档概率、拟合优度、置信区间，另有 `analysis crosscheck-probit` 与 R
  交叉复核）；R `drc` 剂量反应（LL.4 / LL.3 / W1.4 / BC.5，ED10/50/90、平行性与相对毒力）。
- **作图**：内置分组柱图、剂量反应曲线、qPCR 三图、箱线图、折线图（误差线 SD / SEM 与原始点
  叠加）；可选自动图（残差图 / QQ 图 / 差异 CI 图 / 回归残差图，默认关）；受控重绘——只改格式、
  坐标轴、标注或字母分组，不重算统计、不覆盖旧结果（写新 analysis_id）。
- **导出**：`analysis export` 一次导出 xlsx 数据表、`.prism` 数据表 zip 与 SVG 图；
  `analysis methods` 列当前可用方法。
- **边界**：不替代专用统计软件，也不是通用科学计算器——统计与绘图是可插拔的分析后端。
  内置方法暂不含双向 ANOVA、相关分析、广义线性模型、卡方、生存分析等（以
  `toxlib analysis methods --json` 为准）；`.prism` 只写数据表 zip，不含 analyses / graphs；
  GraphPad Prism / SPSS / toxfig 外部引擎插件尚未内置（`analysis-toolkit` 只按系统文件关联
  打开 Prism）。R 剂量效应与 qPCR 三图不支持受控重绘；R 剂量效应需要本机 R 与 drc 包。

## 在同一个项目上与命令行、脚本或 AI 助手协作

你可以自己在界面里点，也可以让脚本或 AI 助手用命令行操作同一个项目：界面会跟随外部写入自动
刷新，也能被显式读取当前状态或截图。

- **同一份数据的两种入口**：图形界面是六区工作台（标题栏 + 菜单栏 / 活动栏 / 资源管理器 /
  多标签主区 / 底部面板 / 状态栏，外加欢迎视图）；命令行 `toxlib`（或 `python -m adapters.cli`）
  共 21 组、104 个叶子命令。
- **CLI 约定**：全局选项 `--project PATH`（或环境变量 `TOXLIB_PROJECT`）、`--json`、`--out`、
  `--quiet`、`--dry-run`、`--force`、`--format {json,md,html,csv,png}`、`--version`；统一输出
  `{ok, data, error, warnings}` 信封；退出码 0 成功 / 1 业务或闸门失败 / 2 用法错误。
  `--project` 必填，CLI 不从当前目录猜项目。
- **21 组命令**：`project` / `experiment` / `trash` / `compound` / `reagent` / `solution` /
  `plate` / `run` / `rules` / `assay` / `plugin` / `ui` / `settings` / `external` /
  `analysis` / `feedback` / `exposure` / `acute` / `record` / `qpcr` / `update`。
  典型调用：

```bash
python -m adapters.cli project init demo --study-id demo --purpose "示例研究"
python -m adapters.cli experiment init --project demo --exp exp-qpcr-01 --purpose qpcr
python -m adapters.cli plate create --project demo --plate p1 --assay qPCR
python -m adapters.cli plate assign --project demo --plate p1 --group G1 --wells A1,A2,A3 --alias BC
python -m adapters.cli plate export seven-column --project demo --plate p1 --out assets/plate-001.csv
python -m adapters.cli reagent plan --assay BCA --treatnum 3 --bio 3 --format md
python -m adapters.cli record add --project demo --exp exp-qpcr-01 --data long.csv --summary "第一次测量"
python -m adapters.cli analysis run --project demo --method describe --record rec-abc123
```

- **实时跟随与任务进度**（内置插件 `live-follow`，默认启用、可停用）：界面经只读 SSE
  `GET /api/plugins/live-follow/events` 亚秒级跟随同一项目里其他进程（CLI / AI）的写入，自动
  刷新树 / 实验列表 / 右栏运行记录 / 当前视图（板、概览、设计、记录、分析历史、项目信息）；
  编辑态不会被静默覆盖，只提示「外部有修改，点击重新载入」。写命令与 `analysis run` 把任务
  状态写进 `.toxlocal/task-status/<task_id>.json`，右下角任务浮层显示运行中与最近完成 / 失败。
- **读取界面状态与截图**（内置插件 `ui-inspector`，默认启用、可停用）：`toxlib ui state --json`
  返回多窗口 `windows[]` / `selected_window_id`，含未保存草稿的实际值（支持 `--window ID` /
  `--all`）；`toxlib ui screenshot --out PATH --json` 显式截图（`--method auto|window|render`；
  Windows OS 窗口实测、无头 Chrome / Edge render；macOS `screencapture` 路径已实现但未实机核验）。
  状态与截图只落本机状态目录、显式触发、不自动上传。
- **外部命令与反馈**：`toxlib external run -- CMD…` 在受管工作目录跑外部 CLI（可设 `--timeout`、
  `--expect`、`--workdir`、`--keep`）；`toxlib feedback submit / list / resolve / export` 在本机
  记录、标记与打包使用反馈。
- **设置**：8 个页签——通用 / 快捷键 / 存储位置 / 依赖与环境 / 运行 / 网络 / 插件 / 关于；
  35 条命令注册表可改键、导入导出；存储位置迁移只复制不删除旧目录。
- **边界**：实时跟随是单向只读展示，不是双向协同编辑，也不做版本合并；保存冲突仍是
  last-writer-wins（靠 `.toxlocal/backups` 兜底）。本机服务无 token 鉴权（仅回环 + POST 同源
  校验，本机信任模型），不要暴露到公网。右侧栏 Agent 面板暂不实现。

## 装到自己的电脑上并保持更新

在 Windows 11 或 Apple 芯片 Mac 上装好 toxlib，之后在软件内检查更新、配置代理，或用本地版本包
离线更新。

- **系统要求**：Windows 11 x64；macOS arm64（Apple 芯片）。
- **Windows 首装**：`toxlib-installer.exe` 提供 tkinter 向导与 `--yes` 非交互入口；扫描本机
  Python / R 并给出三态依赖选择——自动选择 / 按来源分组的候选 / 下载官方；安装 Python 环境与
  uv、R 与目标 R 包（`drc` / `lme4` / `pbkrtest` / `lmerTest` / `emmeans`，以可加载性验收，
  失败按 CRAN 镜像回退）、薄壳、CLI 与 skill，写 `installer.json`。详见
  [Windows 首装下载器](docs/architecture/29_Windows首装下载器.md)。
- **macOS 首装**：下载 `ToxlibInstaller.app.zip`，解压后打开 `ToxlibInstaller.app`。应用为
  ad-hoc 签名、未公证，浏览器下载首次打开会被 Gatekeeper 拦截：在终端执行
  `xattr -dr com.apple.quarantine /Applications/Toxlib.app`（安装器同理），或在系统设置里选择
  「仍要打开」。安装结果是薄壳 `.app` + 下载器 + CLI shim + skill，带 R（`drc`）与
  `r_portable`。
- **软件内更新**：读取 GitHub Releases 的 `versions.json`
  （`https://github.com/likkj/toxlib/releases/latest/download/versions.json`），校验 sha256 后
  暂存并就地覆写源码，重启生效，失败保留上一版可回滚；若 `pyproject.toml` 依赖变化会增量
  `uv pip install`，更新后补装缺失的 R 目标包。代理支持「关闭 / 默认模式（只填端口）/ 高级模式
  （HTTP(S) 地址与可选认证）」，不支持 socks5；也可在「设置 → 关于」指定本地版本包（目录或单个
  zip / tar.gz）离线更新。详见
  [网络代理与本地版本包说明](docs/architecture/网络代理与本地版本包说明.md)。
- **从源码运行**：

```bash
python -m pip install -e .
python -m adapters.ui --port 8765 --open-browser   # 图形界面；Windows 也可双击 start-ui.bat
toxlib --help                                      # 命令行；也可 python -m adapters.cli --help
```

  需要 Python ≥ 3.10；运行期第三方依赖只有 `xlrd>=2.0.1`（读 `.xls`）与 `openpyxl>=3.1`
  （记录导出 xlsx）。R 仅在使用 R 剂量效应 / 混合模型时需要。
- **边界**：重建应用仅 macOS GUI 提供；Mac 原生文件选择面板 / 安装流程 / R 包实机运行未手测；
  首次安装的安装器下载、DOI 校验与插件自身网络请求不读取「设置 → 网络」里的代理。

## 用插件扩展分析、绘图与界面

内置统计和界面还不够时，可以用插件扩展分析后端、绘图与前端界面；软件自带 5 个插件，也能从
zip 安装自己的插件。

- **内置 5 个插件**：`demo-overview`（示例插件：概览附注与注册表示例）、`analysis-toolkit`
  （内置分析与 xlsx / prism / svg 导出）、`plot-toolkit`（箱线图 / 折线图）、`live-follow`
  （只读实时跟随与任务进度，默认启用可停用）、`ui-inspector`（界面状态与截图，默认启用可停用）。
- **管理与生命周期**：`plugin install <zip>` / `list` / `enable` / `disable` / `uninstall` /
  `restart` / `registrations` / `action`；安装、启用、停用与卸载写清单，重启进程后生效
  （`plugin restart` 触发重启）；用户插件在 `<state_home>/plugins/<id>/`，随包插件目录只读；
  manifest 严格校验，zip 限制文件数与体积、拒绝路径穿越与符号链接。
- **扩展点**：分析后端 `analysis`、图渲染 `figure_renderer`、外部工具 `external_tool`、服务
  `service`、插件后端动作 `register_plugin_action`；宿主 HTTP/SSE 路由 `http_route`（挂
  `/api/plugins/<plugin_id>/…`，停用不注册）；前端 `plugin_api` 的 `getUiState` /
  `subscribeUiEvents` / `refreshView` / `refreshCurrentView` 与 7 类 `contributions` 声明；
  插件状态目录 `plugin_state_dir`（`<state_home>/plugin-state/<id>/`，只存本机）。
- **边界**：插件后端与宿主同进程运行（非沙箱，可读写文件 / 网络），只安装可信来源的插件；
  插件更新尚无后端；Prism / SPSS / toxfig 外部引擎插件尚未内置（toxfig 表投影目前只有定义与
  测试，未接导出）。插件制作方法见 [插件制作指南](docs/插件制作指南.md)。

## 数据放在哪里，以及什么时候不该用它

默认情况下你的实验数据只在本机项目目录与状态目录里，不需要账号或网络；了解它不做什么，能少走
弯路。

- **位置**：项目目录由你自选，根是 `study.toxproj`，旁边是 `experiments/`、`plates/`、
  `records/`、`runs/`（每次运行不可变）、`analysis/`、`library/`、`assets/`；`.toxlocal/` 放
  本机私有状态（最近项目、UI 态、锁、撤销与备份、`task-status/`）；跨项目共享库、本机状态目录、
  缓存目录可在「设置 → 存储位置」指定；插件状态只写 `<state_home>/plugin-state/<plugin_id>/`。
  仓库里只放代码与文档，运行数据不写进仓库。
- **本地优先**：本机回环 HTTP 服务 + 原生前端（无构建链）；不做云同步、多用户、协作或账号权限，
  没有遥测上传。
- **不替代什么**：不替代实验室操作与安全规范，不替代仪器软件，不替代专用统计软件，也不是通用
  科学计算器；不做生物学结论解释，计算结果与判据需使用者自行判断。
- **已知限制（如实说明）**：
  - 内置统计暂不含双向 ANOVA、相关分析、广义线性模型、卡方、生存分析等，当前方法清单以
    `toxlib analysis methods --json` 为准。
  - `analysis export` 的 `.prism` 只含数据表 zip（不含 analyses / graphs）；R 剂量效应与 qPCR
    三图不支持受控重绘。
  - CLI `trash purge` 不送系统回收站（界面「回收站」页删除所选可送系统回收站）；试剂表 xlsx
    未实现（`reagent plan` 可导 md / html）。
  - 插件更新无后端；重建应用仅 macOS GUI 提供；Mac 原生文件选择面板 / 安装流程 / R 包实机运行
    未手测。
  - 实时跟随为单向只读，保存冲突 last-writer-wins（靠 `.toxlocal/backups` 兜底）；多标签页各自
    连接（流式并发上限 16）；自身写约 1.2 秒内回声抑制可能少刷新一次同区外部写入。
  - UI 状态草稿值与截图可能含敏感信息，只落本地且必须显式命令触发；多窗口 front 是启发式，状态
    TTL 15s；Windows 窗口匹配依赖标题含 `toxlib` 且窗口可见非最小化，DPI / 多屏 / 缩放组合未
    穷举；无头 render 只能还原磁盘态，不含未保存草稿与打开中的对话框；macOS `screencapture`
    路径未实机核验。
  - 右侧栏 Agent 面板暂不实现；Prism / SPSS / toxfig 外部引擎插件尚未内置。
  - 本机服务无 token 鉴权（仅回环 + POST 同源校验，本机信任模型）。

## 继续阅读

公开仓库随附的 4 份文档与许可证：

- [插件制作指南](docs/插件制作指南.md) — 插件 manifest、后端 / 前端扩展点、HTTP/SSE 路由、
  状态目录与测试示例。
- [化合物库 PubChem 导入引导](docs/architecture/化合物库PubChem导入引导.md) — 从 PubChem 导出
  并导入化合物库的分平台步骤（含截图）。
- [网络代理与本地版本包说明](docs/architecture/网络代理与本地版本包说明.md) — 设置 → 网络三档
  代理、本地版本包与手动下载更新。
- [Windows 首装下载器](docs/architecture/29_Windows首装下载器.md) — Windows 首装下载器、依赖
  选择、R 包验收与软件内更新。
- [许可证](LICENSE) — GNU General Public License v3.0 全文。

## 许可证

本项目以 GNU General Public License v3.0（GPL-3.0）发布，全文见 [LICENSE](LICENSE)。
