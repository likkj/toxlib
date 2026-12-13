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

## 界面形态（六区）

标题栏 + 菜单栏 / 活动栏 / 资源管理器 / 多标签主区 / 底部面板 / 状态栏，外加欢迎视图。

- 导航主轴是项目对象树：`项目信息 / 实验 / 试剂 / 素材`，实验下挂 `设计 / [计算试剂] / 板 / 实验记录 / 分析`（qPCR 目的的实验记录下另有「RNA 测量录入 / qPCR结果录入」，分析下有「qPCR 分析」）。
- 主区多标签按对象开：欢迎、板编辑器、项目信息、实验概览、实验设计、运行记录、试剂计划、参考文档、化合物库、设置。
- 设置面板五个页签：通用 / 快捷键 / 存储位置 / 运行 / 关于；注册 27 条命令（`commands.json`）。
- `labels.json` 是界面中文的唯一来源（当前 822 条，含 `glossary.*` 名词解释）；可见文本不出现英文代码词。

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
| `exposure.js` | 环境暴露视图 |
| `view_*.mjs` | 各视图纯函数（design / records / analysis / qpcr / acute / exposure / …；与 `node --test` 共用） |
| `tree.js` | 树模型（纯函数）与 DOM 渲染 |
| `settings.js` | 设置面板五页签 |
| `views.mjs` | 视图纯函数（与 `node --test tests/ui/views.test.mjs` 共用） |
| `selection.mjs` | 板选区纯函数（与 `tests/ui/selection.test.mjs` 共用） |
| `solution.js` | 溶液配制视图（母液 / 换算 / 稀释） |
| `unit_field.js` | 通用单位控件（单位跟在数字后面选） |
| `style.css` | 样式（原生 CSS，无构建链） |

数据文件：`commands.json`（命令注册表）、`labels.json`（术语表）、`reagent_catalog.json`（内置试剂目录）。

API 只做参数解析与调用 `core/` / `adapters/`，不重算、不另绘。

## 变更日志

- 2026-12-07（b-680）：命令注册表 23 → 27 条（`commands.json` 实测）。
- 2026-12-04（b-409）：补六区外壳、设置面板五页签、端口顺延与旧实例接管、启动方式、静态资源清单；
  术语表条目数按实测写 334（原文按约 120 记）。
