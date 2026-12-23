# plugins/

- `demo-overview/`：随软件分发的示例插件（只读来源），演示后端 calculator 注册与前端 slot 附注。
- `analysis-toolkit/`：内置分析插件，提供 Python 统计与 R 剂量效应（`drc`）后端，并注册分析页的 slot 操作（1.4.0）。
- `plot-toolkit/`：内置绘图插件，提供箱线图（`boxplot`）与折线图（`line_chart`，可选误差线 SD/SEM 与原始点叠加），并支持图格式 / 坐标轴 / 标注覆盖（0.2.0）。
- `live-follow/`：内置可停用插件（1.5.0）：只读 SSE 实时跟随（`/api/plugins/live-follow/events`）与跨进程任务进度（`/api/plugins/live-follow/tasks`），插件自有状态栏 / 提示条 / 任务浮层 DOM。
- `ui-inspector/`：内置可停用插件（1.5.0；1.6.0 b-1234 修复）：采集多窗口 UI 状态（含 `drafts.board` 板编辑器草稿）写 `<state_home>/plugin-state/ui-inspector/windows.json`，并提供 `toxlib ui state` / `toxlib ui screenshot` 的插件动作（Windows 窗口进程过滤、无头 render 轮询落盘）。
- `notify-hub/`：1.1.0 纯插件（宿主 API 1.7.0）：后端 3 条 E1 路由（`state` / `config` / `history`）与 `notify.broker` 服务，代理 notify-hub HTTP 与可选 Windows 本地 CLI、本地 `history.json`（最近 5 条只读）；默认仅本机 `info` 通知、router 语义默认关、事件自动通知默认关且固定 `info`、本地复用 opt-in、Mac 只走远端 HTTP；前端 `web/plugin.mjs` 注册右栏「通知」页签（只读最近 5 条 + 5s 轮询）与设置面板「通知设置」（顶部说明 + 分区卡片 + 自绘开关 + 粘底保存条）；插件样式在模块加载 / 设置面板渲染即经 `ensureStyle()` 幂等注入。
- `agent-panel/`：1.6.0 纯插件：后端提供环境探测/来源/下载校验/一键安装任务、设置与独立凭据（掩码/脱敏）、Claude/Codex/dsh/Hermes 四协议客户端、会话与 SSE 路由；前端 `web/plugin.mjs` 注册右栏 Agent 页签（会话控制/事件流/审批与问答/附件上传与图片预览/标签与历史管理）与「Agent 面板设置」（通用/Claude/Codex/dsh/Hermes/安装与依赖子页签、复制提示词与安装确认流程）。b-1310 / b-1390：安装根 Agent 主目录 ensure（`CLAUDE.md` / `AGENTS.md` / `.claude/settings.json` / 四 provider skill 挂载含 Hermes 用户级 `skills/toxlib`，哈希清单保护用户手改不覆盖）。b-1318：右栏 Chat UI 对齐 dashboard 模型菜单（首项「跟随 CLI 默认」+ 勾选/不可用禁用）、Effort 滑块（Faster—Smarter/该模型不支持）与权限 MODES 行（icon/desc/check、Shift+Tab），新增 `POST session/update` 与 `session_updated` 事件把 model/effort/permissionMode 实时应用到运行中会话（乐观更新 + 序号防旧响应 + 失败回滚；四 provider 合法枚举与协议限制见 API 文档）。API 契约见 [`docs/agent-panel-1.6.0-api.md`](../docs/agent-panel-1.6.0-api.md)。
- 制作插件请看 [`docs/插件制作指南.md`](../docs/插件制作指南.md)。
