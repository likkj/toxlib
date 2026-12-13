# P6b 交接清单（b-532 / P6a 后端半段 → P6b 前端半段）

每一条写「现在是什么状态 / P6b 要动哪里」。P6a **不做**以下任何一项。

## 1. 前端 3 套 JS replace（view / command / slot）

- 现状：`adapters/ui/web/view_registry.mjs`、`command_registry.mjs`、`slot_registry.mjs`
  全部「显式 Map + 重复 key 抛错」，函数签名没有 `replace`；P6a 规定不改
  `adapters/ui/web/**`。分类表已登记：`view=host_ui`（插件不可声明），
  `command=extension_point`、`slot=extension_point`（插件可声明）。
- P6b：给三个 `register*` 加可选 `replace`（默认 false，重复 key 仍抛错）；
  `command` / `slot` 的 replace 供插件覆盖；`view` 即使内部支持 replace，
  manifest 校验器仍按 host_ui 拒绝插件声明（除非用户另行拍板）。
  同步 `tests/ui/test_*_registry*` 的重复 key 断言。

## 2. 静态服务扩展（5 处 + 连带 3 段测试断言）

- 现状：`adapters/ui/server.py`（行号会漂，以符号名为准）
  - `WEB_DIR`（当前 `:204`）= 宿主 web 目录，只认它；
  - `_STATIC_TYPES`（当前 `:301-306`）= 后缀 → MIME 白名单，插件文件类型不在表里；
  - `_resolve_static` 的裸文件名判断（当前 `:319`，`name != Path(name).name`）；
  - `_resolve_static` 的 `target.relative_to(WEB_DIR.resolve())`（当前 `:323`）——
    插件目录不在 WEB_DIR 之下，直接拒绝；
  - `_Handler._serve_static`（当前 `:5170-5184`，含 index.html 构建戳注入分支）。
- P6b：让静态服务在「宿主 web 目录」之外还能按前缀服务插件前端文件，
  扩展 `_STATIC_TYPES` 的查找顺序与逃逸校验；连带改 3 段测试断言
  （静态文件白名单 / index 注入 / 404 行为）。

## 3. 动态 import 通道

- 现状：生产代码 0 处动态 `import()`（`grep "import("` 只在测试里）。前端插件
  目前没有加载通道。
- P6b：在 `app.js` / `shell.js` 的启动序列里按 `/api/plugins` 的 `entry.frontend`
  动态 `import()` 插件模块；失败隔离（一个插件 import 失败不阻断壳启动）。

## 4. 插件 API 模块

- 现状：没有独立的插件 API 模块；插件能拿到的符号散落在各 `.mjs` 导出里。
- P6b：建一个显式的插件 API 模块（如 `plugin_api.mjs`），只 re-export 允许的
  符号（`registerView` / `registerCommand` / `registerSlot` /
  `registerRightPanelTab` 之外的宿主能力、`term` / `navigate` / `readOnlyState`、
  `ctx` 等），并写进插件制作文档。

## 5. shell.js 导出面收窄

- 现状：`shell.js` 导出面较宽；`tests/ui/test_slot.py:25-39` 的
  `SHELL_EXPORTS_BASELINE` 记录当前导出集合。
- P6b：删掉 `runAction` / `runCommand` / `handleNodeActivate` / `renderRightTerms` /
  `updateStatusCenter` 的导出；**保留 `setRightPanelTab` 导出但排除出插件 API**；
  同步 `SHELL_EXPORTS_BASELINE`。

## 6. 设置页装卸 UI + 重启按钮

- 现状：后端已有 `GET /api/plugins`、`POST /api/plugins/<id>/enable|disable`、
  `POST /api/plugins/restart`；设置页没有插件区。
- P6b：在设置页加插件列表（id / 名称 / 版本 / 来源 / 状态 / 错误）、启停开关、
  上传 zip（若做 UI 安装）、重启按钮；重启后前端轮询
  `/api/health` + `location.reload()`（后端重启约 1 秒不可用）。

## 7. 端到端 demo 插件

- 现状：只有测试里临时构造的插件（calculator / assay）。
- P6b：在 `plugins/`（包内只读目录，P6a 刻意为空）放一个 demo 插件包，演示
  后端 register + 前端视图 / 命令 / slot + 设置页启停，作为插件制作文档的样例。

## 8. browser_check 的 slot 用例

- 现状：`tests/ui/browser_check.py` 的 `run()` 调用列表里还没有 slot 用例；
  `check_right_panel` 之后是插入点。
- P6b：在 `run()` 的 `check_right_panel` 之后补 slot 用例（插件画进 static /
  refill 挂载点、重新 render 后 DOM 保留）。**457 checks 是运行期累计基线，
  补用例后必然变化，需要重新记录新基线**，不能继续拿 457 当门槛。

## 9. manifest 契约的前端字段

- 现状：`core/plugins/manifest.py` **拒绝未知字段**；`entry` 支持
  `backend` / `frontend` 两个方向，`provides` 的 registry 枚举已含 `command` / `slot`。
- P6b：若前端插件需要新字段（如注入顺序、显示位置），必须同步
  `core/plugins/manifest.py`、`contracts/plugin.manifest.schema.json` 与测试；
  否则新写法会被校验器拒绝。

## 10. P6a 已定的两条加载语义（P6b 不要假设热更新）

1. **同进程内热覆盖 / 热重装不生效，必须重启。** 已经成功加载过的 `plugin_id`，
   即使磁盘上的 `plugin.py` / 目录被换掉（原地覆盖，或删目录后同 id 重装），
   本进程也不会重新 import；`GET /api/plugins` 与 `toxlib plugin list` 会给出
   `pending_restart: true`，旧实现继续可用。只有新进程（重启）才加载新副本。
   原因：用户已拍板装卸 = 重启生效，且不允许 unregister / 热卸载。
2. **插件入口必须先完成全部校验再注册。** 不要在「可能抛异常」的流程里边走边
   `register_*`；失败后下一次 `load_plugins` 会重试，已经把同 key 注册进去的插件
   会在重试时因重复注册再失败（P6a 不做事务回滚）。推荐的入口形状：
   先构造 / 校验全部描述符与依赖，最后一次性调用 `register_*(..., replace=True)`。
