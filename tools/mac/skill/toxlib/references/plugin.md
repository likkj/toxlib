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
| `list` | 已安装插件 + 加载状态（`loaded` / `pending_restart` / 错误）。`--json` 返回体业务在 `data.plugins[]`（每条含插件记录与加载状态），不是顶层 `plugins` |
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

- `ui state`：读本机多窗口 UI 状态。**返回结构**：`--json` 信封是 `{ok, data, error, warnings}`；
  业务在 `data` 里——`data.windows[]` 是窗口条目数组，每个条目形如
  `{window_id, instance_id, …, state:{window, …各视图 provider}}`；`data.front` 是当前选中的**窗口条目**
  （`data.front.window_id` 等），**界面业务状态在 `data.front.state`，不是 `data.front`**
  （例：`data.front.state.records.formOpen`、`data.front.state.records.editingId`、
  `data.front.state.drafts.board`）；`data.front` 为 `null` 表示没有窗口。`ui state` 一次输出整份状态
  （数十 KB，无 `--summary` / `--fields` 瘦身选项），取字段用 python/jq 过滤：

  ```bash
  toxlib ui state --json | python -c "import json,sys; d=json.load(sys.stdin); f=(d.get('data') or {}).get('front') or {}; s=f.get('state') or {}; r=s.get('records') or {}; print(r.get('formOpen'), r.get('editingId'))"
  ```

  `data.front.state` 字段：`project` / `exp` / `plate` / `activeView` /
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
    `formulas` / `rnaRows`，以及 `lc50` 的 `logBase` / `level` / 系列名 / `entryMode`
    （`death` | `survival`）/ `controls`（剂量 0 对照）与宽表 `model`（`columns`/`rows`，
    每行 `ntested` / `ndead` / `nsurvival`）。**`lc50.model` 是 lc50 的权威草稿**；
    `rows` 与 `tables[0].rows` 只是同一批长表行的投影（读快照用，不能写回）。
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
      `E_FORM_NOT_OPEN`；表单已打开但界面未上报草稿（`records.draft` 为空）`E_FORM_DRAFT_EMPTY`
      （文案提示等界面重新上报 ui state 或关闭重开表单）；显式 `window` 不存在 `E_WINDOW_NOT_FOUND`；
      未知键或形状错 `E_PATCH_INVALID`；`kind` 不在当前选项表或结构化字段与当前类型不匹配
      `E_KIND_MISMATCH`；apply 阻塞等界面 ack（`wait_ms` 默认 6000），超时 `E_APPLY_TIMEOUT`。
    - **表单字段 ↔ draft.apply 可写性**（b-1675 起与前端 `DRAFT_SCALAR_FIELDS` 对齐）：

      | 类别 | 字段 | 写回目标 / 说明 |
      |:--|:--|:--|
      | 标量（13） | `date` / `timepoint` / `operator` / `title` / `summary` / `notes` / `method` / `instrument` | 同名输入框（`#records-form-<字段>`；`date` 可写可识别日期文本） |
      | 标量（富文本） | `objective_text` / `materials_text` / `results_text` / `analysis_text` | 对应富文本编辑器 `#records-form-objective-text` 等（纯文本写入会安全转义并保留换行） |
      | 标量（派生） | `purpose` | 是 `objective_text` 的派生纯文本；写回落同一富文本 `#records-form-objective-text`（表单无 `#records-form-purpose` 元素），界面重算后 `draft.purpose` 与 `objective_text` 纯文本一致 |
      | 结构化 | `kind` / `rows` / `tables` / `rnaRows` / `variables` / `formulas` / `lc50` | 整对象 / 整数组替换，约束见下 |
      | 只读 | `photos`（照片）、`refs`（关联板 `plates` / 关联试剂 `reagents` / 关联化合物 `entities` / 关联记录 `records`）、`editingId` / `activeTable` / `experiment` / `qpcr` / `antioxidant` | `E_READ_ONLY_FIELD`，不写回 |

    - **新建记录默认**：新建记录表单（`expected` 的 `editingId` 为 `null`）的「所属实验」默认取 GUI
      当前实验；默认记录类型 `kind` 按实验目的推导——急性实验默认 `lc50`、抗氧化实验默认
      `antioxidant_enzyme`、其余 `general`（从树节点带 `preferredKind` 进入时以该类型为准）。
      `kind` 仍须在当前选项表内才可 patch，否则 `E_KIND_MISMATCH`。
    - 结构化字段约束：`kind` 限当前选项表；`rows` / `tables` / `rnaRows` / `variables` /
      `formulas` 整数组替换（不改表数量，`tables` 数量须与当前一致）；`lc50` 允许
      `logBase/level/ntestedSeries/ndeadSeries/entryMode/controls/model`
      （`model.columns` 不可改；`model.rows` 可增删，至少 1 行、最多 500 行，每行
      `ntested`/`ndead`/`nsurvival` 数组长度须等于 `columns.length`，单元格为空串或非负整数；
      `entryMode` 取 `death`/`survival`；`controls` 每项 `{label,dose,unit,ntested,nsurvival,note}`，
      `label` 必填、`dose` 必须为 0、存活 ≤ 受试）。**lc50 记录上 patch `rows` / `tables`
      仍是 `E_KIND_MISMATCH`**（那是长表投影，写回权威走 `lc50.model`；改行数不改长表结构）。
    - **LC50 两条 patch 示例**（`base` 的 `lc50` 必须取 `ui state` 读到的
      `records.draft.lc50` 当前值；下面只列请求的 `patch` 部分，列数按当前 `model.columns`）：

      ```json
      {"lc50":{"model":{"rows":[{"ntested":["10","20"],"ndead":["1","2"]}]}}}
      {"lc50":{"controls":[{"label":"空白对照","dose":"0","unit":"mg/L","ntested":"10","nsurvival":"10","note":""}]}}
      ```

      宽表 `lc50.model.rows` 每行单元格数组长度须等于当前 `lc50.model.columns.length`（上例为 2 列）；
      对照 `lc50.controls` 的 `dose` 必须为 `0`、`label` 必填、`nsurvival ≤ ntested`。
    - **`refs` / `photos` 只读**：`refs`（关联板 / 关联试剂 / 关联化合物 / 关联记录）不进
      `records.draft` 快照，也不可写回；新建记录要带关联请直接用
      `toxlib record add --plate <板id> --reagent <试剂id> --entity <实体id> --record-ref <记录id>`
      （`record revise` 同名参数可补关联）。`photos`（照片）与 `antioxidant` 只读不可写回。
      写前先用 `ui state --json` 读 `records.draft` 作 `base`；
      成功后 `#records-form-status` 给出提示（不调用保存）。`ui-inspector` 被停用时不注册这些
      动作（报 `E_PLUGIN`）；队列只落本地 `plugin-state/ui-inspector/draft-apply.json`。
      `draft.apply` **只支持 records 表单**，其余视图的 `drafts.*` 只读（见下文视图映射表）。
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

## 打开工作台标签（b-1611，`ui open`）

```bash
toxlib ui open settings --json
toxlib ui open records --record <record_id> --project <项目根> --json
toxlib ui open records --key record:new --new --project <项目根> --json
toxlib ui open analysis-result --analysis-id <analysis_id> --project <项目根> --json
toxlib ui open board --exp <exp_id> --plate <plate_id> --project <项目根> --json
toxlib ui open overview --exp <exp_id> --project <项目根> --title 概览 --new --json
toxlib ui open settings --project <项目根> --dry-run --json
toxlib ui open settings --no-launch --json
```

- `ui open <view>`：在**运行中**的 toxlib 工作台打开 / 切到指定视图标签（宿主 HTTP 端点
  `/api/ui/open-tab` + SSE `/api/ui/events`；令牌头 `X-Tox-Token` 由 CLI 自动读运行时实例文件
  `<state_home>/run/ui-server-<pid>.json`，agent 不要手调这些端点）。25 个内置视图：`board /
  run / records / analysis-result / design / overview / acute / analysis / qpcr / rna /
  reagent / project / welcome / solution / reagents / assets / entities / reference /
  settings / trash / exposure / exposure-register / exposure-convert / exposure-reference /
  empty`；未知视图 `E_VIEW_UNKNOWN`。
- 对象参数：`--record ID` 仅 `records`（key `record:<ID>`；省略为记录概览）；`--analysis-id ID`
  仅 `analysis-result`（必填，key 由界面按方法 + 记录集计算）；`--run ID` 仅 `run`（必填）；
  `board` 需同时给 `--exp` 与 `--plate`；实验级视图（`design / overview / acute / analysis /
  qpcr / rna / reagent`）可选 `--exp`（省略用界面当前实验）；全局视图不收 `--exp / --plate`。
  `--key K`（未给对象参数时覆盖标签 key；与 `--record / --analysis-id / --run` 互斥）、
  `--title T`（≤200 字符）。
- **新建记录表单**：`toxlib ui open records --key record:new --new --project <项目根> --json`
  打开空白新建记录表单（标签 key 固定 `record:new`，配套 `ui state` 的 `records` 下 `formOpen` /
  `editingId: null` 与 `ui-inspector.draft.apply`）。不带 `--new` 时同 key 已开则切过去、未开则
  打开；同一界面用 Ctrl / 中键多开新建表单时，后续标签 key 依次为 `record:new:<seq>`（界面生成的
  唯一序号）。关闭可用 `ui close --view records --key record:new`。
- **标签语义**：同一 `view + key` 已开 → 切换（`action: switched`）；未开 → 总是新开标签
  （不替换当前活动标签，`action: opened`）；`--new` 即使已存在也强制新开（`action: new`）。
- **跨项目**：目标 `--project` 与界面当前项目不同，或界面未打开项目 → `E_PROJECT_MISMATCH`
  （先在 GUI 打开目标项目再重试；不会自动切换项目）。
- **无界面**：默认自动拉起桌面 GUI（`TOXLIB_LAUNCHER` 优先；macOS 已装 `Toxlib.app` 且本机无
  `TOXLIB_LAUNCHER` 时直接拉起薄壳 `Toxlib.app/Contents/MacOS/toxlib`，由薄壳 `execv` 同目录
  `toxlib-py` 软链，Dock 身份归 toxlib；其余平台或无 `.app` 时 `python -m adapters.ui --project P`，
  不打开浏览器）；拉起
  失败或仅浏览器可用 → `E_LAUNCH_FAILED`（退出码 2，不回退浏览器）；`--no-launch` 跳过拉起，
  返回 `E_NO_WINDOW`；`--launch-timeout-ms` 默认 20000。`--dry-run` 只校验参数 + 发现实例，
  不 POST、不拉起。
- 窗口选择：`--window ID` 指定 SSE 连接的 `window_id`（不存在 `E_WINDOW_NOT_FOUND`）；不带时
  仅 1 个连接发它，多连接优先 ui-inspector 的 front（`focused && visible` 最新窗口），取不到
  用最新连接。`--port N` / `--pid N` 过滤实例；`--wait-ms N`（默认 3000，0–15000）是等连接 +
  等界面确认的总预算：无人连接 `E_NO_WINDOW`，投递后无确认 `E_APPLY_TIMEOUT`（`details` 含
  `command_id / window_id / delivered / wait_ms`）。无界面自动拉起（`--launch`）时生效预算抬到
  `min(15000, max(N, 10000))`（显式更小的 N 也抬到 10000），CLI 客户端超时按生效预算 + 5s
  余量计算；`--dry-run` 返回的 `would_dispatch` 里 `waitMs` 是真实调度的预览：无运行实例且未给
  `--no-launch` 时为生效值 `min(15000, max(N, 10000))`，已有可连接实例或给了 `--no-launch`
  时为请求值（不抬高）。
- 成功 `data`：`{view, key, action, tab:{id,view,key,title}, window_id, delivered,
  switched_project, project, elapsed_ms, command_id, instance:{port,pid,url,project}}`。
  其它错误码：`E_UI_AUTH`（令牌缺失 / 不匹配，界面刚重启时重试即可）、`E_EXP_NOT_FOUND` /
  `E_PLATE_NOT_FOUND` / `E_NOT_FOUND`（记录）/ `E_RUN_NOT_FOUND` / `E_OPEN_FAILED` /
  `E_USAGE`。需要 `ui-inspector` 插件仅是最新窗口优先级；主链路不依赖该插件。

## 关闭 / 重开工作台标签（b-1657，`ui close`）

```bash
toxlib ui close --current --project <项目根> --json
toxlib ui close --tab <tab_id> --project <项目根> --json
toxlib ui close --view records --key record:<record_id> --project <项目根> --json
toxlib ui close --others --project <项目根> --json
toxlib ui close --right --project <项目根> --json
toxlib ui close --reopen --project <项目根> --json
toxlib ui close --current --force --project <项目根> --json
toxlib ui close --current --project <项目根> --dry-run --json
```

- `ui close`：关闭运行中工作台的标签（`--tab ID` / `--current` / `--view VIEW [--key KEY]` /
  `--others` / `--right`，一次只能选一个），或 `--reopen` 重新打开最近关闭的标签（与关闭
  选择器互斥，`--force` 不能与 `--reopen` 同用）。复用 `ui open` 的实例发现 / 令牌 /
  `--window` / `--port` / `--pid` / `--wait-ms` / `--launch` / `--no-launch` /
  `--launch-timeout-ms` / `--dry-run` / `--project` 语义（宿主端点仍是 `/api/ui/open-tab`，
  动作 `action=close-tab` / `reopen-tab`，同一 SSE `/api/ui/events` 与 ack）。
- 选择器口径：`--tab` 按标签 id（来自 `ui state` 的 `tabs[].id`）；`--current` 关当前活动
  标签；`--view` 关闭所有 `view` 相同且 `key` 相同（省略 `--key` 即 key 为空）的标签，未知
  视图 `E_VIEW_UNKNOWN`；`--others` 同 GUI「关闭其他」——保留当前活动标签与欢迎页；
  `--right` 同 GUI「关闭右侧」——关闭当前活动标签右侧全部标签（含欢迎页）。
- **草稿保护**：GUI 关闭标签（标签 × / Ctrl+W / 「其他选项」/ 标签右键 / 记录表单「关闭标签」）
  遇到含未保存草稿或编辑中内容的标签会弹草稿确认弹窗（`#tab-close-confirm-dialog`）：可保存的
  单标签（活动 `records` 表单 / `project` / `design`）给「保存并关闭 / 不保存关闭 / 取消」，
  不可保存的（`analysis` / `board` / 后台 `records` 草稿）只给「不保存关闭 / 取消」并说明原因，
  批量关闭（关闭其他 / 关闭右侧）只给「不保存关闭（N 个）/ 取消」并列出脏标签标题；无脏标签
  直接关闭零弹窗。CLI 默认对含未保存草稿或编辑中内容的目标标签**整单拒绝**
  `E_UNSAVED_DRAFT`（`details.blocked[]` 列 `{id, view, key, title, reason}`，一个都不关）。
  判定口径：记录标签有内存草稿（打开中的记录表单或切走缓存的未保存快照）；`project` 标签
  有未保存修改（与 GUI 切项目确认同一基线比较）；`design` 有保存中 / 输入焦点；`analysis`
  有编辑中的输入或打开的对话框；`board` 有输入焦点 / 待落盘粘贴或编辑态。确认放弃时显式加
  全局 `--force`（同 GUI 不保存关闭）。`--others` / `--right` 中任一目标被拦同样整单拒绝。
- `--dry-run`：不 POST、不拉起界面；返回 `dry_run:true` / `written:false` / `would_dispatch`
  （动作载荷 + 生效 `waitMs`，规则同 `ui open`）/ `instance` / `launched`；关闭类另给
  `mode` / `force` / `draft_guard`（未给 `--force` 为 `enforce`，给了为 `bypass`——预览是否
  启用草稿保护，不 POST 无法读实时草稿）。
- 成功 `data`：`{action, tab, closed, closed_ids, reopened, reopened_id, mode, force,
  window_id, delivered, switched_project, project, elapsed_ms, command_id,
  instance:{port,pid,url,project}}`。关闭 `action:"closed"`，`tab` 是关后活动标签快照（全关
  完为 `null`），`closed[]` 为被关标签 `{id, view, key, title}`；重开 `action:"reopened"`，
  `reopened` 为恢复的标签快照（无已关闭标签 `E_NO_CLOSED_TAB`）。
- 其它错误码：`E_TAB_NOT_FOUND`（`--tab` / `--view` 未命中）、`E_NO_ACTIVE_TAB`（`--current` /
  `--right` 无活动标签）、`E_UNSAVED_DRAFT`（草稿保护，加 `--force` 重试）、
  `E_NO_CLOSED_TAB`（`--reopen` 没有可重开的已关闭标签）、`E_CLOSE_FAILED` /
  `E_REOPEN_FAILED`、以及复用 `E_UI_AUTH` / `E_NO_WINDOW` / `E_PROJECT_MISMATCH` /
  `E_WINDOW_NOT_FOUND` / `E_APPLY_TIMEOUT` / `E_LAUNCH_FAILED` / `E_USAGE`。关闭历史只在
  当前界面会话内存里（`tabHistory.closed`），刷新页面即清空。

## 视图 ↔ ui open ↔ 数据 CLI ↔ 草稿写回（b-1675）

| 视图 | 打开（`ui open`） | 数据读写 CLI | 草稿写回 |
|:--|:--|:--|:--|
| `project` | `toxlib ui open project` | `toxlib project info` / `toxlib project set` | 只读（`drafts.project` 快照） |
| `design` | `toxlib ui open design` | `toxlib experiment design set` / `toxlib experiment design undo` | 只读（`drafts.design` 快照） |
| `records` | `toxlib ui open records --record <record_id>` 或 `toxlib ui open records --key record:new --new` | `toxlib record add` / `toxlib record revise`（含 `--variables` / `--formulas` / `--tables` / `--exclusions`，b-1692 F6）/ `toxlib record list` / `toxlib record show` / `toxlib record group list`（及 `create` / `rename` / `delete` / `assign` / `reorder`，b-1690 F7） | **唯一支持 `ui-inspector.draft.apply`**（只填当前打开的记录表单，不保存） |
| `board` | `toxlib ui open board` | `toxlib plate assign` / `toxlib plate generate-group` / `toxlib plate batch-alias` / `toxlib plate notes` / `toxlib plate rename` / `toxlib plate unassign` / `toxlib plate sync-design` / `toxlib plate undo` | 只读（`drafts.board`，仅板视图激活或弹层打开时上报） |
| `reagent` | `toxlib ui open reagent` | `toxlib reagent plan` / `toxlib reagent solve` / `toxlib reagent convert` / `toxlib reagent dilute` | 无草稿写回 |
| `solution` | `toxlib ui open solution` | `toxlib solution publish` / `toxlib solution list` / `toxlib solution show` | 无草稿写回 |
| `analysis` | `toxlib ui open analysis` | `toxlib analysis run` / `toxlib analysis methods` | 只读（`drafts.analysis` 快照） |
| `analysis-result` | `toxlib ui open analysis-result` | `toxlib analysis show` / `toxlib analysis table` / `toxlib analysis export` / `toxlib analysis rerender` | 无草稿写回（「进入 Prism 修改图」的 build-prism 仅 GUI，CLI 不计划实现（已取消），见下文） |
| `run` | `toxlib ui open run` | `toxlib run record` / `toxlib run list` / `toxlib run show` | 无草稿写回 |
| 实验级其它（`overview` / `acute` / `qpcr` / `rna`） | `toxlib ui open overview` 等 | `toxlib experiment show` / `toxlib analysis crosscheck-probit` / `toxlib qpcr parse` / `toxlib qpcr rna add` / `toxlib qpcr prep rna` | 无草稿写回 |
| 全局视图（`reagents` / `entities` / `assets` / `reference` / `exposure*` / `settings` / `trash` / `welcome` / `empty`） | `toxlib ui open reagents` 等 | `toxlib reagent add` / `toxlib reagent update` / `toxlib compound add` / `toxlib compound archive` / `toxlib asset list` / `toxlib asset add` / `toxlib asset folder create` / `toxlib asset alias` / `toxlib asset remove` / `toxlib exposure convert` / `toxlib settings set` / `toxlib trash list` | 无草稿写回（`settings` 页仅 GUI 能力与其余缺口见下节） |

- 对象参数同上文 `ui open` 小节：`board` 需同时给 `--exp` 与 `--plate`；实验级视图可选 `--exp`；
  `records` 用 `--record`（或 `--key record:new --new` 开新建表单）；`analysis-result` 用
  `--analysis-id`；`run` 用 `--run`。
- **草稿写回仅限 records**：`ui state` 里的 `drafts.project` / `drafts.design` /
  `drafts.analysis` / `drafts.board` 是**只读快照**，`ui-inspector.draft.apply` 对它们不生效
  （记录表单未打开报 `E_FORM_NOT_OPEN`；patch 字段不在 records 白名单报 `E_PATCH_INVALID`）。
  要改 project / design / board / analysis 的数据请走「数据读写 CLI」列，CLI 写入成功后 GUI
  自动刷新，也可再跑 `ui state` 复核。
- **写后 GUI 实时刷新**：CLI 写命令落盘后，启用中的 `live-follow` 插件经项目事件流（SSE）通知
  界面重拉当前视图 / 树 / 运行记录 / 分析结果；`ui-inspector.draft.apply` 只填表单、不落盘，
  不触发数据刷新。停用 `live-follow`（重启生效）后界面不再自动刷新，需用户在界面手动刷新或
  重开标签；`ui state` 是 15s TTL 快照（前端 4s 心跳），不是实时推送。

### CLI 可做 vs 仅 GUI / 延后项（b-1694 F1）

**已可 CLI**（此前各批已落地，不再算缺口；细节见对应 references）：

- **素材库**（`assets` 视图，b-1690 F8）：`toxlib asset list` / `toxlib asset add` /
  `toxlib asset folder create` / `toxlib asset folder rename` / `toxlib asset folder delete` /
  `toxlib asset folder assign` / `toxlib asset folder reorder` / `toxlib asset alias` /
  `toxlib asset remove`（见 `references/library.md` 的「素材库」小节）。
- **记录归类**（`records` 视图，b-1690 F7）：`toxlib record group list` / `create` / `rename` /
  `delete` / `assign` / `reorder`；`record show --json` 附带 `group_id` / `group`（见
  `references/records.md` 的「记录归类」小节）。
- **记录结构化字段**（b-1692 F6）：`record add` / `record revise` 的
  `--variables` / `--formulas` / `--tables` / `--exclusions` 可把变量、公式、多表、数据剔除
  标记落盘（不再是「只能 GUI 保存」；见 `references/records.md` 的「结构化字段」小节）。
- **溶液产物列出 / 读回**（b-1688 F5）：`toxlib solution list` / `toxlib solution show`
  （`show` 返回 `reagent_prefill`，即 GUI「从溶液配制导入」的预填来源；见 `references/library.md`）。
- **受控重绘**（分析结果页图参数 / 自动图，b-1688 F11）：`toxlib analysis rerender`
  （字段速查与示例见 `references/analysis.md`）。

**仅 GUI / 延后（CLI 缺口，口径与 `references/parity.md` 一致）**：

| 能力 | 现状 | 说明 |
|:--|:--|:--|
| 设置页：重置 UI 状态 | exempt（**F4 拍板保持**，不补 CLI） | 纯 UI 状态（parity #86） |
| 设置页：重建应用 | defer（**F4 拍板保持**，不补 CLI） | 仅 GUI（`updater.rebuild_app()`，需 swiftc，parity #88） |
| 设置页：应用图标自定义 / 快捷方式 | exempt（**F4 拍板保持**，不补 CLI） | 纯 GUI 交互（`GET/POST /api/app/icon`、`POST /api/app/icon/shortcut`，parity #94）；细节见 `references/settings.md` |
| Agent provider 配置（模型 / 权限 / env 等） | 仅 GUI | `toxlib settings set` 白名单只含 general / paths / server / acute / update / network / dependencies；写 `providers` / `ui` / `install` / `systemPrompt` 被静默忽略（parity #100） |
| 记录 `refs` 写回（关联板 / 试剂 / 化合物 / 记录） | **N3 延后** | `ui-inspector.draft.apply` 对 `refs` 只读（`E_READ_ONLY_FIELD`）；落库走 `toxlib record add --plate … --reagent … --entity … --record-ref …`（`record revise` 同名参数可补关联） |
| 四视图草稿写回（`drafts.project` / `drafts.design` / `drafts.analysis` / `drafts.board`） | **N8 延后** | `ui state` 里的 `drafts.*` 是只读快照；改数据走对应视图的「数据读写 CLI」列 |
| 「进入 Prism 修改图」（`analysis-toolkit.build-prism`） | **F10 不计划实现（已取消）**，仅 GUI | GUI 经「另存为」令牌注入 `_save_path`；CLI `plugin action` 无另存目标，报 `E_PRISM_BUILD_FAILED`（`reason_code=MISSING_SAVE_PATH`）。眼下 CLI 只能 `toxlib analysis export --format prism` 导出数据表 zip（不含分析节点，见 `references/analysis.md`） |
