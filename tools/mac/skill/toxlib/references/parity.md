# UI ↔ CLI 对等矩阵（parity）

> 本表是「GUI 能做的操作，CLI 有没有对等入口」的唯一底稿。基线两份合并去重：
> b-965 的 UI→CLI 全量矩阵（125 条 `/api` 路由、29 个 `data-action`、27 条
> `commands.json` 合并，去重后 ~76 项）＋ b-984 的新批次 19 项
> （多项目 / 示例 / 项目包）。**b-969 之后已补的 CLI 一律记为 parity，不再写成缺失。**

## 状态图例

| 状态 | 含义 |
|:--|:--|
| `parity` | CLI 有对等命令，数据能力一致 |
| `partial` | CLI 有入口但不等价（降级 / 组合两步 / 待插件化） |
| `missing-cli` | UI 能做、CLI 完全没实现（列进 CLI 待办） |
| `missing-skill` | CLI 有命令、skill 没写（本次重写后应为 0） |
| `defer` | 明确不做 CLI，理由与代价见下 |
| `exempt` | 纯交互 / 会话态 / OS 原生，不构成数据能力缺口 |

CLI 等价列里的 `toxlib <组> <动词>` 由 `tools/skill_audit.py` 的 A6 逐条对 parser 校验；
状态列只允许上面 6 个值。

## 主表

| id | UI 操作 | UI 入口 | CLI 等价 | 状态 | 备注与批次 |
|---:|:--|:--|:--|:--|:--|
| 1 | 新建项目 | 文件菜单 / 新建项目 | `toxlib project init` | parity | b-994 起 init 自动注册进多项目表 |
| 2 | 项目信息保存 | 项目页 → 保存 | `toxlib project set` | parity | |
| 3 | 打开文件夹 / 打开项目 | 文件菜单 | — | exempt | 会话态；CLI 每条命令用 `--project` 指定 |
| 4 | 关闭项目 | 文件菜单 | — | exempt | 会话态 |
| 5 | 在文件夹中显示 | 项目右键 | — | exempt | OS 原生能力 |
| 6 | 最近项目 | 文件菜单 | — | exempt | 会话态；注册表内容可由 `toxlib project list` 查 |
| 7 | 多项目森林树列注册项目 | 左侧项目树 | `toxlib project list` | parity | b-976 / b-994 |
| 8 | 切换非活动项目节点 | 点项目树节点 | — | exempt | 会话态；等价于对另一路径执行命令 |
| 9 | 新建 / 打开即写注册表 | 服务端钩子 | `toxlib project init` | parity | 新建即注册；「打开即注册」属会话态 |
| 10 | 注册任意路径（API） | `POST /api/projects/add` | — | exempt | 仅后端 API、前端零调用，非用户可见操作（b-984 U7） |
| 11 | 从注册表移除（API） | `POST /api/projects/remove` | — | exempt | 仅后端 API；用户决定不做 register/unregister（b-993） |
| 12 | 重置示例项目 | 帮助菜单 → 重置示例项目 | `toxlib project reset-sample` | parity | b-976 / b-994 |
| 13 | 首启自动复制示例 | 服务启动钩子 | — | exempt | 无用户操作 |
| 14 | 新建实验 | 实验页 → 新建 | `toxlib experiment init` | parity | |
| 15 | 重命名实验 | 实验页 → 重命名 | `toxlib experiment rename` | parity | b-969 |
| 16 | 删除实验 → 回收站 | 实验页 → 删除 | `toxlib experiment trash` | parity | b-799 |
| 17 | 实验概览 / 查看 | 实验页 | `toxlib experiment show` | parity | |
| 18 | 实验附件查看 | 实验页附件 | `toxlib experiment show` | partial | 返回实验对象；无专用附件清单子命令 |
| 19 | 回收站恢复 | 回收站页 → 恢复 | `toxlib experiment restore` | parity | b-799 |
| 20 | 回收站列表 | 回收站页 | `toxlib trash list` | parity | |
| 21 | 回收站清空 | 回收站页 → 删除所选 | `toxlib trash purge` | partial | CLI 不加载平台实现，退 2 `E_TRASH_SYSTEM_UNAVAILABLE` |
| 22 | 设计保存 | 设计页 → 保存 | `toxlib experiment design set` | parity | |
| 23 | 设计撤销 / 重做 | 设计页 / 快捷键 | `toxlib experiment design undo` | parity | b-969 |
| 24 | 从示例整条复制实验 | 新建实验 → 从示例开始 | — | partial | 导出 + 导入两步可达成；无一步 `experiment copy` |
| 25 | 项目包导出预览 | 导出弹窗 | `toxlib project export --dry-run` | parity | b-988 |
| 26 | 逐成员导出勾选 | 导出弹窗勾选 | `toxlib project export --keys` | parity | b-988 |
| 27 | 宿主另存为写 zip | 另存为对话框 | `toxlib project export --out` | exempt | `--out` 等价指定路径 |
| 28 | 浏览器选 zip 上传 scan | 文件选择框 | `toxlib project import --file` | exempt | `--file` 等价 |
| 29 | 导入目标项目下拉 | 导入弹窗 | `toxlib project import --project` | parity | |
| 30 | 被依赖项自动勾选 / 禁取消 | 导入弹窗 | `toxlib project import` | parity | `package.plan_import()` 依赖闭包 |
| 31 | 冲突逐项改名 / 跳过 | 导入弹窗 prompt | `toxlib project import --on-conflict` | parity | `--exp-map` 改实验编号 |
| 32 | 确认落盘 | 导入弹窗 → 确定 | `toxlib project import` | parity | |
| 33 | 新建板 | 板页 → 新建 | `toxlib plate create` | parity | |
| 34 | 铺孔 assign | 板页 → 铺孔 | `toxlib plate assign` | parity | |
| 35 | 移出选中孔 | 板页 → 移出 | `toxlib plate unassign` | parity | b-969 |
| 36 | 生成组 | 板页 → 生成组 | `toxlib plate generate-group` | parity | b-969 |
| 37 | 批量别名 | 板页 → 批量别名 | `toxlib plate batch-alias` | parity | b-969 |
| 38 | 同步设计 | 板页 → 同步设计 | `toxlib plate sync-design` | parity | b-969 |
| 39 | 逐位注释 | 板页 → 注释 | `toxlib plate notes` | parity | |
| 40 | 板撤销 / 重做 | 板页 / 快捷键 | `toxlib plate undo` | parity | b-969 / b-981 |
| 41 | 板改名 | 板页 → 改名 | `toxlib plate rename` | parity | |
| 42 | 从实验移出 | 实验 → 板 → 移出 | `toxlib plate detach` | parity | |
| 43 | 挂到实验 | 实验 → 挂板 | `toxlib experiment add-plate` | parity | |
| 44 | 导出 7 列 CSV | 板页 → 导出 CSV | `toxlib plate export seven-column` | parity | |
| 45 | 导出 SVG | 板页 → 导出 SVG | `toxlib plate export svg` | parity | b-1181：与 GUI `/api/board.svg` 同源 `render_plate_svg`；支持 `--plate/--exp`、`--out`、`--paper/--orientation/--font-pt` |
| 46 | 导出标签映射 | 板页 → 导出标签 | `toxlib plate export seven-column --out` | parity | 侧车 labels 文件 |
| 47 | 清空选区 / 选中网格 | 板页交互 | — | exempt | 纯交互 |
| 48 | 新建试剂 | 试剂页 → 新建 | `toxlib reagent add` | parity | |
| 49 | 编辑试剂 | 试剂页 → 编辑 | `toxlib reagent update` | parity | b-969；ALCOA 强制 `--reason` |
| 50 | 导出试剂 | 试剂页 → 导出 | `toxlib reagent plan` | parity | b-1181 校正：GUI 导出仅 HTML / Markdown（`/api/reagent/export` 只收 html / md），CLI `reagent plan --format md --out` / `--format html --out` 与 GUI 同源已覆盖；**无 xlsx 实现（不是遗漏）**，要加需先定义导出对象 |
| 51 | 试剂计划 / 计算试剂 | 试剂页 → 计划 | `toxlib reagent plan` | parity | |
| 52 | 溶液配制 / 换算 / 稀释 | 试剂页 → 计算器 | `toxlib reagent solve` / `convert` / `dilute` | parity | |
| 53 | 溶液产物发布 | 试剂页 → 发布产物 | `toxlib solution publish` | partial | b-969 已实现；待插件化，原生 `server.solution_publish()` |
| 54 | 化合物新增 / 导入 | 库页 → 新增 / 导入 | `toxlib compound add` / `import` | parity | |
| 55 | 化合物归档 | 库页 → 归档 | `toxlib compound archive` | parity | b-969 |
| 56 | 打开化合物源文件 | 库页 → 打开 | — | exempt | OS 原生 |
| 57 | 记录新增 | 记录页 → 新增 | `toxlib record add` | parity | |
| 58 | 记录修订 | 记录页 → 修订 | `toxlib record revise` | parity | |
| 59 | 公式校验 / 派生预览 | 记录页 → 预处理 | `toxlib record preprocess` | parity | b-969 |
| 60 | 记录照片 | 记录页 → 照片 | `toxlib record add` / `revise --photo` | parity | 随记录写 |
| 61 | 记录导出 xlsx | 记录页 → 导出 | `toxlib record export --out` | parity | |
| 62 | 导入仪器读数 | 记录页 → 导入仪器 | `toxlib record import-instrument` | parity | |
| 63 | 记录列表 / 查看 | 记录页 | `toxlib record list` / `show` | parity | |
| 64 | 运行分析 | 分析页 → 运行 | `toxlib analysis run` | parity | |
| 65 | 分析列表 / 查看 | 分析页 | `toxlib analysis list` / `show` | parity | |
| 66 | 分析数据表 | 分析页 → 数据表 | `toxlib analysis table` | partial | b-969 已实现；待插件化，原生 `server.analysis_table()` |
| 67 | 分析导出 xlsx/prism/svg | 分析页 → 导出 | `toxlib analysis export` | parity | b-1181：复用插件动作 `analysis-toolkit.export`；xlsx / prism 导出投影数据表（非统计结果表；`.prism` 只写数据表 zip 不写 analyses/graphs），svg 读已落盘图；默认落项目 `assets/exports`，`--out` 复制主文件 |
| 68 | 分析方法清单 | 分析页 → 方法 | `toxlib analysis methods` | parity | b-969 |
| 69 | LC50 录入 / 计算 | 急性视图 / 记录树 | `toxlib analysis crosscheck-probit` | parity | 口径部分，详见 `analysis.md` |
| 70 | qPCR 解析 / 聚合 / 投影 | qPCR 页 | `toxlib qpcr parse` / `join` / `compute` / `project` | parity | |
| 71 | RNA 记录 | qPCR 页 → RNA | `toxlib qpcr rna add` / `rna list` | parity | |
| 72 | qPCR 准备计算 | qPCR 页 → 准备 | `toxlib qpcr prep rna` / `prep primer` / `prep master-mix` | parity | |
| 73 | qPCR 板载入 | qPCR 页 → 板 | `toxlib qpcr project` | parity | 输出 96 孔状态矩阵 |
| 74 | 发布 run | run 页 → 发布 | `toxlib run record` | parity | |
| 75 | run 列表 / 查看 | run 页 | `toxlib run list` / `show` | parity | |
| 76 | run 产物下载 | run 页 → 下载 | `toxlib run show` | partial | 只回 `outputs_available`，无下载子命令 |
| 77 | 插件安装 | 设置 → 插件 → 安装 | `toxlib plugin install` | parity | |
| 78 | 插件启用 / 禁用 | 设置 → 插件 → 开关 | `toxlib plugin enable` / `disable` | parity | |
| 79 | 插件卸载 | 设置 → 插件 → 卸载 | `toxlib plugin uninstall` | parity | b-969 |
| 80 | 插件重启服务 | 设置 → 插件 → 重启 | `toxlib plugin restart` | parity | b-969；重载本进程插件面 |
| 81 | 插件动作 | 插件面板 | `toxlib plugin action` | parity | |
| 82 | 插件制作指南下载 | 设置 / 参考栏 | — | exempt | 静态资料 |
| 83 | 插件更新 | 设置 → 插件 | — | missing-cli | UI 无独立更新；`install` 拒绝同 id，CLI 待办 |
| 84 | 注册表查看（registrations） | 设置 → 注册表 | `toxlib plugin registrations` | parity | b-987 |
| 85 | 设置保存 | 设置页 → 保存 | `toxlib settings set` | parity | |
| 86 | 重置 UI 状态 | 设置页 | — | exempt | 纯 UI 状态 |
| 87 | 检查更新 / 立即更新 | 设置 → 关于 | `toxlib update` | parity | `--check-only` 只查版 |
| 88 | 重建应用 | 设置 → 关于 | — | defer | 仅 GUI（`updater.rebuild_app()`，需 swiftc） |
| 89 | 反馈提交 / 列表 / 解决 / 导出 | 反馈菜单 | `toxlib feedback submit` / `list` / `resolve` / `export` | parity | b-1181：复用 `server.feedback_*` 纯逻辑，不起 HTTP；state_home 与 `settings` 同源；`export --out` 写 zip |
| 90 | 关于 / 快捷键 / 欢迎 | 帮助菜单 | — | exempt | 纯交互 |
| 91 | 参考文档（规范 / PubChem） | 参考栏 | — | exempt | 静态资料 |
| 92 | external run | 外部命令 | `toxlib external run` | parity | |
| 93 | external cancel | 外部命令 | — | defer | CLI 靠 `--timeout` 杀进程树 |
| 94 | 应用图标自定义 | 设置 → 关于 | — | exempt | 纯 GUI 交互（`GET/POST /api/app/icon`、`POST /api/app/icon/shortcut`）；b-1033 |
| 95 | 只读实时跟随刷新（树 / 运行记录 / 当前视图 / 分析结果） | 插件状态栏 + 自动刷新 | — | exempt | b-1185 / b-1187：迁入内置可停用插件 `live-follow`（插件 SSE `/api/plugins/live-follow/events`）；纯只读 UI 展示，不新增 CLI 写能力，停用插件即无实时 |
| 96 | 任务进度展示（运行中 / 最近完成或失败） | 插件任务浮层 | — | exempt | b-1185 / b-1187：内部进度元数据 `.toxlocal/task-status/`（CLI 写命令自动写、best-effort，无独立 CLI 命令）；`GET /api/plugins/live-follow/tasks` 同源 |
| 97 | 手动重新载入（重拉当前视图与数据） | 插件状态栏 `#live-follow-refresh` | — | exempt | b-1185 / b-1187：纯 UI 重拉；CLI 无会话态 |
| 98 | UI 状态读取（多窗口 / 含草稿实际值）与草稿写回 | 插件 `ui-inspector` 采集上报 + 草稿写回动作 | `toxlib ui state` / `toxlib plugin action ui-inspector.draft.apply` | parity | b-1187：`toxlib ui state [--window ID 或 --all] --json` 薄包装调 `ui-inspector.state`，等价 `toxlib plugin action ui-inspector.state`；状态只落本地 `plugin-state/ui-inspector/windows.json`（15s TTL），停用插件给 `E_PLUGIN`；`window_count:0` + `ok:true` 是正常空窗态；`front.state` 含 `board.plates[]` / `board.groups[]` / `records` / `analysis` / `drafts`（project / design / analysis / board 板编辑器输入）与 `records.draft`（b-1403：含 `photos{name,path,sha256}` 与 `lc50.model` 宽表，只读；动手写记录 / 设计 / 板前先读它看 `formOpen`/`editingId`/`draft`）。b-1452：`toxlib plugin action ui-inspector.draft.apply --value '{...}' --json`（配 `ui-inspector.draft.ack`，无独立 CLI 子命令）把 patch 写回**当前打开**的 records 表单（只填不保存、不落盘；`expected` 的 `editingId` 与逐键 `base` 深比较，不等 `E_CONFLICT` 零部分修改；`photos`/`editingId`/`activeTable`/`experiment`/`refs`/`qpcr` 只读 `E_READ_ONLY_FIELD`；`lc50.model.columns` 不可改；队列 `plugin-state/ui-inspector/draft-apply.json` 30s TTL，apply 阻塞等 ack 超时 `E_APPLY_TIMEOUT`） |
| 99 | 界面截图（toxlib 自身窗口 / 无头渲染） | 显式命令（无 UI 按钮） | `toxlib ui screenshot` | parity | b-1187：`toxlib ui screenshot --out PATH --json [--method auto / window / render] [--window ID] [--url URL]` 薄包装调 `ui-inspector.screenshot`；`--out` 必填、目录不自动创建；Windows window 仅选 toxlib 进程的可见非最小化窗口（排除标题含 toxlib 的浏览器等）；render 轮询异步落盘、默认端口不跟 `--port` 需 `--url`；Mac 无 Chrome/Edge 或未授权时按预期报 `E_BROWSER_UNAVAILABLE` / `E_CAPTURE_DENIED` 并降级 `ui state` |
| 100 | 安装与依赖页（探测 / 更新检查 / 安装计划与任务 / provider 显示开关） | 设置 → 插件 → Agent 面板 → 安装与依赖 | `toxlib agent probe` / `updates` / `plan` / `start` / `cancel` / `job` / `upgrade-all` / `enable` / `disable` | parity | b-1391：`agent` 组 9 动词为 `agent-panel.env.*` 插件动作薄包装（b-1385 / b-1386，四 provider 含 Hermes）；打开官网入口 / 模型发现 / provider 配置保存仍仅 GUI（`toxlib settings set` 白名单不含 `providers` / `ui` / `install`，写了静默无效）；`agent plan` 落盘 `plans/<planId>.json`（明文 `confirmToken`，TTL 900 秒） |

## 待办与降级（按状态归拢）

- **missing-cli（CLI 待办，1 项）**：#83 插件更新。没有后端实现（`plugin install` 拒绝同 id、
  UI 也无独立更新入口），需要先定义版本比较 / 替换 / 回滚与数据迁移语义，另立功能项。
- **partial（6 项）**：#18 实验附件查看（只有 `experiment show`）、#21 `trash purge`
  降级（不送系统回收站，退 2）、#24 从示例整条复制（导出+导入两步）、#53 solution publish
  与 #66 analysis table 已实现但**待插件化**（原生后端 `server.solution_publish()` /
  `server.analysis_table()`）、#76 run 产物下载（只列不下载）。
- **defer（2 项）**：#88 重建应用、#93 external cancel。
  - 理由：#88 依赖 macOS `swiftc`、Windows 侧无对等物；#93 CLI 无长驻进程，取消靠 `--timeout`。
  - 注：b-1181 起 #45 板图 SVG、#67 分析导出、#89 反馈已补 CLI，不再是 defer；试剂表 xlsx
    在 GUI 与 CLI 都不存在（#50 已由 `reagent plan` HTML/MD 覆盖）。
- **exempt（20 项）**：纯交互、会话态、OS 原生或仅后端 API，不属于数据能力缺口；b-1187 起 #95–#97 为 live-follow 插件自有能力（停用即无实时）；#98–#99 新增 ui-inspector 状态 / 截图 CLI 对等入口；
  底层数据能力已在其余行判定。

## 防过时

`tools/skill_audit.py` 的 A6 会解析本表：每行必须 6 列、状态必须在上面的闭集内、
`parity` 行的 CLI 列必须含可被 parser 解析的 `toxlib` 命令。表与 CLI 漂移时审计会红。
新增 UI 操作或 CLI 子命令后，同步改本表并跑 `python tools/skill_audit.py`。
