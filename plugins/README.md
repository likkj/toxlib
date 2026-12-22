# plugins/

- `demo-overview/`：随软件分发的示例插件（只读来源），演示后端 calculator 注册与前端 slot 附注。
- `analysis-toolkit/`：内置分析插件，提供 Python 统计与 R 剂量效应（`drc`）后端，并注册分析页的 slot 操作（1.4.0）。
- `plot-toolkit/`：内置绘图插件，提供箱线图（`boxplot`）与折线图（`line_chart`，可选误差线 SD/SEM 与原始点叠加），并支持图格式 / 坐标轴 / 标注覆盖（0.2.0）。
- `live-follow/`：内置可停用插件（1.5.0）：只读 SSE 实时跟随（`/api/plugins/live-follow/events`）与跨进程任务进度（`/api/plugins/live-follow/tasks`），插件自有状态栏 / 提示条 / 任务浮层 DOM。
- `ui-inspector/`：内置可停用插件（1.5.0；1.6.0 b-1234 修复）：采集多窗口 UI 状态（含 `drafts.board` 板编辑器草稿）写 `<state_home>/plugin-state/ui-inspector/windows.json`，并提供 `toxlib ui state` / `toxlib ui screenshot` 的插件动作（Windows 窗口进程过滤、无头 render 轮询落盘）。
- `notify-hub/`：1.6.0 纯插件：后端 4 条 E1 路由（`state` / `config` / `send` / `messages`）代理 notify-hub HTTP 与可选 Windows 本地 CLI，默认 `info` 手动发送、外发型需确认、事件自动通知默认关且固定 `info`、本地复用 opt-in、Mac 只走远端 HTTP；前端 `web/plugin.mjs` 注册右栏「通知」页签与设置面板「通知设置」。
- `agent-panel/`：1.6.0 纯插件：后端提供环境探测/来源/下载校验/一键安装任务、设置与独立凭据（掩码/脱敏）、Claude/Codex/dsh 协议客户端、会话与 SSE 路由；前端 `web/plugin.mjs` 注册右栏 Agent 页签（会话控制/事件流/审批与问答）与「Agent 面板设置」（通用/Claude/Codex/dsh/安装与依赖子页签、只写凭据与安装确认流程）。API 契约见 [`docs/agent-panel-1.6.0-api.md`](../docs/agent-panel-1.6.0-api.md)。
- 制作插件请看 [`docs/插件制作指南.md`](../docs/插件制作指南.md)。
