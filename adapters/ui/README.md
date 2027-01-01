# adapters/ui/

界面适配器（六区工作台，设计见 `docs/architecture/13_GUI壳与工作台.md` §12）。

## 启动

```bash
python -m adapters.ui --port 8765 --open-browser
```

- 也可双击仓库根的 `start-ui.bat`（同上）。
- 默认端口 `8765`；被旧 toxlib 实例占用时先尝试接管，关不掉或被其它程序占用则顺延到后 20 个空闲端口，
  全部占用才报错退出。
- 启动后优先自动打开最近项目；没有最近项目显示欢迎视图。

## 服务端

- `server.py` — 标准库 `http.server`：JSON API + 静态页，统一 `{ok,data,error,warnings}` 信封。
- `render_svg.py` — 板 → SVG 的唯一渲染实现；屏幕网格与导出同源（G-9）。
- `__main__.py` — `python -m adapters.ui` 入口：选端口、起服务、有 pywebview 就开窗口，没有就打开浏览器。
- `settings.py` — 设置读写与有效值的合并（本机配置 / 项目 / 内置默认）。
- `theme_store.py` — 风格包发现 / 校验 / 选择 / zip 安装卸载（`<repo>/themes/<id>/` 只读 + `<state_home>/themes/<id>/` 可写；
  选择存 `ui-state.json` 的 `theme` / `appearance`，缺包回退 `classic`；见 `docs/主题制作指南.md`）。

## 界面形态（六区）

标题栏 + 菜单栏 / 活动栏 / 资源管理器 / 多标签主区 / 底部面板 / 状态栏，外加欢迎视图。

- 导航主轴是项目对象树：`项目信息 / 实验 / 试剂 / 素材`，实验下挂 `设计 / [计算试剂] / 板 / 实验记录 / 分析`（qPCR 目的的实验记录下另有「RNA 测量录入 / qPCR结果录入」，分析下有「qPCR 分析」）；项目根同级还有顶层共享入口「化合物库」（`shared:entities`）与「环境暴露」分组（`shared:exposure`，默认展开、可折叠持久化，下挂登记 / 数据库 / 换算 / 引用 4 个叶节点）。
- 主区多标签按对象开：欢迎、板编辑器、项目信息、实验概览、实验设计、运行记录、试剂计划、溶液配制、环境暴露登记 / 数据库 / 换算 / 引用、参考文档、化合物库、设置。
- 设置面板 8 个页签：通用 / 快捷键 / 存储位置 / 依赖与环境 / 运行 / 网络 / 插件 / 关于
  （`data-settings-tab`：`general` / `shortcuts` / `storage` / `dependencies` / `run` / `network` / `plugins` / `about`）；
  「通用」页签内含「界面主题」「外观」两个下拉（`data-theme-select` / `data-appearance-select`，b-1493）；
  注册 35 条命令（`commands.json`）。
- `labels.json` 是界面中文的唯一来源（当前 1895 条，含 `glossary.*` 名词解释）；可见文本不出现英文代码词。

## 静态资源（`web/`）

| 文件 | 作用 |
|---|---|
| `index.html` | 六区骨架与各视图静态结构 |
| `app.js` | 板编辑器与既有 API 绑定（选区状态机、手势） |
| `shell.js` | 标签、菜单、活动栏、欢迎 / 最近项目、面板、状态栏、UI 态 |
| `records.js` | 实验记录视图（列表 / 详情 / 表单 / 仪器读数导入入口） |
| `record_grid.mjs` | 记录宽表网格纯函数（推断形状 / 粘贴 / 校验） |
| `analysis.js` | 分析视图（数据表 / 分析对话框 / 结果标签） |
| `qpcr.js` | qPCR 结果视图（导入 → 计算 → 投影三图） |
| `acute.js` | 急性设计 / 判据视图 |
| `exposure.js` | 环境暴露四视图：登记 / 数据库 / 换算 / 引用（`openRegister` / `open` / `openConvert` / `openReference`） |
| `view_*.mjs` | 各视图描述符（design / records / analysis / qpcr / acute / exposure / exposure_register / exposure_convert / exposure_reference / …；注册到 `views_all.mjs`） |
| `tree.js` | 树模型（纯函数）与 DOM 渲染 |
| `settings.js` | 设置面板 8 个页签 |
| `views.mjs` | 视图纯函数（与 `node --test tests/ui/views.test.mjs` 共用） |
| `habits_data.mjs` | 右栏操作习惯纯数据与渲染（`GLOBAL_HABIT_CODES` / `habitsHtml`：通用习惯与视图描述符 `habits` 的本页习惯） |
| `selection.mjs` | 板选区纯函数（与 `tests/ui/selection.test.mjs` 共用） |
| `solution.js` | 溶液配制视图（母液 / 换算 / 稀释） |
| `unit_field.js` | 通用单位控件（单位跟在数字后面选） |
| `style.css` | 样式（原生 CSS，无构建链；b-1493 起 token 分层：8 个宿主变量映射到 `--tox-*`，主题包 `themes/<id>/theme.css` 覆盖 light/dark 两套） |

数据文件：`commands.json`（命令注册表）、`labels.json`（术语表）、`reagent_catalog.json`（内置试剂目录）。

API 只做参数解析与调用 `core/` / `adapters/`，不重算、不另绘。

## 变更日志

- 2026-12-26（b-1493）：新增 `theme_store.py`；`/themes/<id>/<rel>` 白名单静态路由、`GET /api/themes`、
  `POST /api/themes/use|install|uninstall`；`ui-state.json` 新增 `theme` / `appearance` 两键；首屏把
  `data-theme` / `data-appearance` 与主题 `<link data-theme-link>` 注入 index.html；`style.css` token 分层并修复未定义
  `--panel`；设置 → 通用页签内新增主题 / 外观下拉（只用 `data-*`，不加静态 id / 页签 / 菜单项）；`labels.json` 实测 1895 条。

- 2026-12-20（b-1197）：设置面板旧表述「五个页签」对齐为现行 8 个页签（通用 / 快捷键 / 存储位置 /
  依赖与环境 / 运行 / 网络 / 插件 / 关于，按 `web/index.html` 的 `data-settings-tab` 实测）；
  仅文档修正，不改代码与 DOM。
- 2026-12-15（b-1057）：命令注册表 34 → 35 条（新增 `open-tab`，默认 `Ctrl+T`，新开欢迎标签页；
  浏览器模式可能被浏览器占用，可在设置改键）；左树行左键长按 ≥100ms 拖到主编辑区在新标签页打开
  （pointer events，无库）；`labels.json` 实测 1403 条（新增 4 条 `habit.global.*` 标签页习惯，
  右栏通用习惯 13 → 17）；左键点按仍按 b-432 策略覆盖 / 切回；板内 Ctrl+左键自 b-1617 起只切换选孔（toggle），
  逐位统一编辑用右键选中孔菜单「属性」或 Ctrl/Cmd+E。
- 2026-12-15（b-1054）：命令注册表 27 → 34 条（`commands.json` 实测；新增 open-help / open-feedback /
  open-about / open-shortcuts / open-welcome 与 view:records 的 records-new）；
  `labels.json` 实测 1399 条（新增 `habit.*` / `shell.habits.*` / 快捷键分组标题）；静态资源表补
  `habits_data.mjs`（右栏通用习惯 / 本页习惯纯函数）。
- 2026-12-07（b-680）：命令注册表 23 → 27 条（`commands.json` 实测）。
- 2026-12-04（b-409）：补六区外壳、设置面板五页签、端口顺延与旧实例接管、启动方式、静态资源清单；
  术语表条目数按实测写 334（原文按约 120 记）。
- 2026-12-15（b-1051）：环境暴露拆为 `view_exposure_register` / `view_exposure`（数据库，保留旧 id）/
  `view_exposure_convert` / `view_exposure_reference` 4 个单一职责视图；左树顶层新增化合物库与环境暴露
  分组入口；`labels.json` 补 `shell.view.exposure_*` / `shell.tree.*` / `exposure.action.*` 等条目（1361 条）。


## b-1554 抗氧化酶活性多导入面板

- `#records-antiox-wrap` 内为 `#records-antiox-list` / `#records-antiox-add` / `#records-antiox-empty`；项级元素用 `data-antiox-item` / `data-antiox-role`，不再有项级静态 id。
- 每项独立解析/计算（`/api/records/import-instrument/parse|compute`）；结果板由 `POST /api/records/import-instrument/board` 生成，孔内显示每孔酶活性数值 + 状态底色；空白对照只从板上组选择（无手填 OD）。
- 保存提交 `imports[]` 由服务端重算；已存记录默认全部收起，展开懒加载两板/孔详情/分组结果表并只读。
