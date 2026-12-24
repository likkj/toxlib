# 插件（plugin）

插件是宿主加载的 Python 代码，装进 `<状态根>/plugins/<plugin_id>/`，启停清单是
`<状态根>/plugins/installed.json`。插件能注册**通用操作**（`action`）与**可替换实现**
（`registrations`），宿主不认识具体工具名。**启停和安装后要重启 GUI 才生效。**

## 命令

```bash
toxlib plugin list          --json
toxlib plugin install       PKG.zip --json
toxlib plugin enable        PLUGIN_ID --json
toxlib plugin disable       PLUGIN_ID --json
toxlib plugin uninstall     PLUGIN_ID --json
toxlib plugin restart       --json
toxlib plugin registrations --json
toxlib plugin action        ACTION_ID --value '{"x":1}' --json
```

| 命令 | 说明 |
|:--|:--|
| `install` | 插件 zip 根目录必须有 `plugin.json`；同 id 已存在**拒绝覆盖**。zip 有文件数/大小上限 |
| `list` | 已安装插件 + 加载状态（`loaded` / `pending_restart` / 错误） |
| `enable` / `disable` | 只写启停清单；已加载的实现继续跑到重启 |
| `uninstall` | 卸载**用户层**插件（`server._post_plugin_uninstall()`）；内置 / 共享层只能停用 |
| `restart` | 显式重载插件清单并报告加载结果。CLI 每次调用本已是新进程，这条把「重启生效」语义显式化，供脚本启停后验证 |
| `registrations` | 列出所有可替换注册表与当前生效 / 候选 / 冲突（`server._get_registrations()`，与 `GET /api/registrations` 同源） |
| `action` | `ACTION_ID` 由插件注册；宿主只负责转发 payload |

- 安装/启停后 `list` 会给出 `pending_restart: true`：让用户从 GUI 主菜单「重启」，
  或重开应用。CLI 不会替你重启 GUI；`plugin restart` 只重载**本进程**的插件面。
- `plugin action` 的 payload 用 `--value JSON` 或 `--payload FILE`；未注册 id 返回
  `E_NOT_FOUND`，`error.details.registered` 列出可用 id——先读它再重试。
- `plugin registrations` 用来查某类实现有哪些候选、当前选的是哪个、有没有冲突；
  切换实现在设置 `registry_choices`（`references/settings.md`）。
- 插件 manifest 的 `host_api_version` 与宿主比 **MAJOR**；MAJOR 不同不会加载。

## 内置外部引擎插件（spss-engine）

`spss-engine` 是内置可停用插件，注册 analysis 后端 `spss_probit`（SPSS production
模式跑 LC50 probit）与插件自有路由 `GET /api/plugins/spss-engine/status`（只读检测
SPSS 可用性：找到路径 / 未找到 / 不可执行）。设置页左栏「核心插件」→「SPSS 引擎设置」
可查看检测结果、点「重新检测」，并以链接形式看到 Windows / Mac 的 SPSS 下载途径
（仅展示网址，不自动下载或抓取）。

- 本机 SPSS 通过环境变量 `TOXLIB_SPSS_EXE` 指定（兼容 `SPSS_EXE`），值为 `stats.exe`
  路径；未设置时按默认安装目录查找。
- 宿主 `adapters/ui`、`core` 不认识 SPSS；SPSS 路径 / 语法 / 进程名全在插件目录。
- 插件停用（重启生效）后 `spss_probit` 与 status 路由都不注册；其余内置分析不受影响。
- `spss_probit` 的参数 / 结果 / 数据口径见 `references/analysis.md` 的「SPSS 外部引擎
  probit（spss_probit）」小节。

## 边界

- 插件目录在**状态根**（`TOXLIB_UI_HOME` > 设置里的 `paths.state_home` > `~/.toxlocal`），
  不在项目里；换项目不影响已装插件。
- 不要手改 `installed.json`；启停走 `enable` / `disable`。
- `plugin` 是本机级命令，不需要 `--project`。

## UI 状态读取 / 截图（b-1187，经 ui-inspector 插件）

```bash
toxlib ui state --json
toxlib ui state --window WINDOW_ID --json
toxlib ui state --all --json
toxlib ui screenshot --out <已有目录>/shot.png --json
toxlib ui screenshot --out <已有目录>/shot.png --method render --url <协议>://localhost:<端口>/ --json
toxlib ui screenshot --out <已有目录>/shot.png --method window --window WINDOW_ID --json
toxlib plugin action ui-inspector.state --value '{"op":"state"}' --json
toxlib plugin action ui-inspector.screenshot --value '{"op":"screenshot","out":"<已有目录>/shot.png","method":"window"}' --json
```

- `ui state`：读本机多窗口 UI 状态。`front.state` 字段：`project` / `exp` / `plate` / `activeView` /
  `tabs` / `tree` / `selection`（`plateId` / `wells` / `count` / `anchor` / `focusWell`）/ `dialogs` /
  `overlays` / `editing`（含 `board`）/ `layout` / `board`（`board.plates` 含全部板 `id`/`name`/`linked`，
  可直接省掉一次 `plate list`；`board.groups` 含 `id`/`alias`/`type`/`role`/`replicate_count`/`bio`/`tech`/
  `well_count`）/ `records` / `analysis` / `drafts` / `boardState` / `window`。返回 `windows[]` /
  `selected_window_id`（focused && visible 且最新）/ `front` / `ttl_seconds` / `window_count`；状态只落
  `<state_home>/plugin-state/ui-inspector/windows.json`（15s TTL，前端 4s 心跳），草稿值仅本地、不上传。
  - **空窗语义**：`window_count: 0`、`front: null` 且 `ok: true` / 退出码 0 是正常态——GUI 未开、窗口最小化 /
    隐藏、刚启动还没到首次心跳或超过 15s TTL。先看 `window_count` / `front`，把窗口恢复可见并停留 >4s 再读，
    不要反复试 `--window`。`--window ID` 缺失或过期报 `E_WINDOW_NOT_FOUND`。
  - **drafts 范围**：`drafts` 含 `project`（项目信息表单）/ `design`（设计页）/ `analysis`（分析方法与参数）/
    `board`（板编辑器输入：`#group-name` 组别前缀、`#group-bio`、`#group-tech`、复制别名
    `#copy-alias-input`、逐位统一编辑 `.segment-input`（`index`/`value`/`readOnly`）；仅在板视图激活或相关
    弹层打开时出现）。记录表单草稿在 `state.records.draft`（`formOpen` 为真时有值；含 `editingId` /
    `kind` / 日期与文本字段、`rows` / `tables`、`photos`（完整 `{name, path, sha256}`）、`variables` /
    `formulas` / `rnaRows`，以及 `lc50` 的 `logBase` / `level` / 系列名与宽表 `model`（`columns`/`rows`））。
    不采集无关大字段。
  - **写前必查草稿（b-1403）**：动手写记录 / 设计 / 板前先 `toxlib ui state --json` 看
    `formOpen` / `editingId` / `draft`（以及各视图 `drafts.*`）。用户可能正在编辑表单——先按草稿里已有的
    内容继续，别把它当空白另建一条。
  - **草稿写回（b-1452，只填不保存）**：已打开的 records 表单可用插件动作把字段写回 GUI
    （只填**当前打开**的表单，不保存、不落盘、不写项目数据；落库仍要用户点保存或走
    `record add/revise`）：

    ```bash
    toxlib plugin action ui-inspector.draft.apply --value '{"expected":{"editingId":null},"base":{"summary":""},"patch":{"summary":"新摘要"}}' --json
    ```

    - 请求 `{window?, expected:{editingId|null}, base:{<patch键>:旧值}, patch:{非空}, wait_ms?}`：
      `expected` 的 `editingId` 必须等于当前编辑记录（新建为 `null`），否则 `E_RECORD_CHANGED`；
      `base` 每个 patch 键必须给旧值，缺键 `E_PATCH_INVALID`、任一键与当前草稿深比较不等
      `E_CONFLICT`（`details.fields`，无 force、零部分修改）；目标窗口未打开记录表单
      `E_FORM_NOT_OPEN`；显式 `window` 不存在 `E_WINDOW_NOT_FOUND`；`photos` / `editingId` /
      `activeTable` / `experiment` / `refs` / `qpcr` 只读 `E_READ_ONLY_FIELD`；未知键或形状错
      `E_PATCH_INVALID`；`kind` 不在当前选项表或结构化字段与当前类型不匹配
      `E_KIND_MISMATCH`；apply 阻塞等界面 ack（`wait_ms` 默认 6000），超时 `E_APPLY_TIMEOUT`。
    - 白名单：标量 `date/timepoint/operator/purpose/summary/notes/method/instrument`；`kind`
      （限当前选项表）；`rows` / `tables` / `rnaRows` / `variables` / `formulas` 整数组替换
      （不改表数量，`tables` 数量须与当前一致）；`lc50` 允许 `logBase/level/ntestedSeries/ndeadSeries/model`
      （`model.columns` 不可改，行列数须匹配，单元格为空串或非负整数）。
    - **`photos` 只读不可写回**；写前先用 `ui state --json` 读 `records.draft` 作 `base`；
      成功后 `#records-form-status` 给出提示（不调用保存）。`ui-inspector` 被停用时不注册这些
      动作（报 `E_PLUGIN`）；队列只落本地 `plugin-state/ui-inspector/draft-apply.json`。
- `ui screenshot`：显式触发截图；`--out` **必填**且父目录必须已存在（不自动创建，缺报
  `E_OUTPUT_DIR_NOT_FOUND`）；`--method auto|window|render`；`--window <id|标题串>`（`--method window`：
  可传 `ui state` 的 `window_id` 或含 `toxlib` 的标题串；省略按 toxlib 窗口匹配）；`--url URL`
  （`--method render` 打开的页面；默认读设置里的服务端口 8765，**不跟随启动参数 `--port`**——实际端口不是
  8765 时必须显式传 `--url <协议>://localhost:<实际端口>/`）。临时文件与浏览器 profile 在 `finally` 清理；
  错误码 `E_WINDOW_NOT_FOUND` / `E_CAPTURE_DENIED` / `E_BROWSER_UNAVAILABLE` / `E_SCREENSHOT_FAILED` /
  `E_OUTPUT_DIR_NOT_FOUND` / `E_USAGE`。`--out` 由薄包装放进插件 payload（宿主不转发顶层 `--out`）。
  - `window`（Windows）：按窗口标题含 `toxlib` **且属于 toxlib 自身进程（python / pythonw / python3 /
    toxlib）** 选取；浏览器 / 编辑器等其它进程的窗口即使标题含 `toxlib` 也不会入选；最小化窗口跳过；多个
    toxlib 窗口时优先精确标题、前台、面积最大。仍建议先 `ui state` 确认窗口可见并用 `--window <window_id>`
    指定；最小化窗口先恢复。没有可见候选报 `E_WINDOW_NOT_FOUND`。
  - `render`：本机 Chrome / Edge 无头重渲染，**不含未保存草稿与打开中的对话框**；输出文件会轮询等待异步
    落盘（Windows Edge 启动器会先返回），超时或未产出报 `E_SCREENSHOT_FAILED`。`--out` 的父目录必须已存在
    （Windows 不要写 `/tmp/...` 这类当前盘根路径，先用已存在的目录）。
  - Mac 预期：`render` 只认 `/Applications` 下的 Chrome / Edge，未装时报 `E_BROWSER_UNAVAILABLE`；`window`
    走 System Events + `screencapture`，需要辅助功能 / 屏幕录制权限，否则 `E_CAPTURE_DENIED`。两种失败都
    可预期，降级为先读 `ui state`，不要反复重试。
- 两者都要求 `ui-inspector` 插件已启用并加载；停用 / 未加载给可读 `E_PLUGIN`。内置 `live-follow`
  （实时跟随 / 任务进度）与 `ui-inspector` 默认启用，可在设置 → 插件停用（重启生效）；停用
  `live-follow` 后无实时端点 / 无实时刷新 / 无任务 UI。**live-follow 没有 CLI 命令或插件 action**，只有 GUI
  使用的 HTTP/SSE 端点（agent 不要直调）；是否加载看 `toxlib plugin list --json`（`loaded: true` 即已加载），
  SSE 连接态不在 `ui state` 字段里。详见 `docs/插件制作指南.md` 的插件路由 / 状态目录 / UI hook / CLI 与隐私各小节。
