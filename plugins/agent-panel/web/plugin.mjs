/* agent-panel 插件前端入口（1.6.0 / b-1244）。
 *
 * 纯插件：只经宿主 /plugin_api.mjs 公开导出与同源后端 E1 路由
 * `/api/plugins/agent-panel/*`（docs/agent-panel-1.6.0-api.md），不直连 CLI / 端口 / 外部源。
 *
 * 1) registerRightPanelTab：右栏「Agent」页签（id 'agent-panel'，order 4）
 *    实现在 ./tab.mjs（会话控制 / 模型-推理强度-权限 / events SSE 归一化事件渲染 /
 *    审批问答 interaction/reply / 每 tab 独立状态与单活动 SSE / 离开页签与窗口隐藏只 detach 后台保活）。
 * 2) registerSettingsPanel：设置 → 插件 →「Agent 面板设置」（id 'agent-panel.settings'，
 *    order 20）实现在 ./settings_panel.mjs（b-1516 起顶层页签 通用 / 提供商 / 安装与依赖，
 *    「提供商」页内切换 Claude / Codex / dsh / Hermes；保存设置；来源候选；plan→确认框→start→进度/取消/错误指引）。
 *    模块顶层与设置面板 render/mounted 首行 ensureStyle() 加载 web/style.css（b-1516）。
 *
 * 右栏 render(ctx) 不含 api，所以用导入的 api / getUiState 注入给 tab 模块。
 */

import {
  api,
  createPluginViewState,
  getUiState,
  registerRightPanelTab,
  registerSettingsPanel,
  subscribeUiEvents,
} from '/plugin_api.mjs';

import {
  PLUGIN_ID,
  SETTINGS_PANEL_ID,
  SETTINGS_PANEL_TITLE,
  TAB_ID,
} from './shared.mjs';
import {
  activateTab,
  configureTab,
  ensureStyle,
  onDocumentVisibility,
  onHostUiEvent,
  onPageHide,
  renderTab,
} from './tab.mjs';
import {
  bindSettingsPanel,
  releaseSettingsUi,
  renderSettingsPanel,
} from './settings_panel.mjs';

/* b-1516：模块加载即注入插件 style.css（幂等）——设置页首次进入不必先激活右栏 Agent 页签。 */
ensureStyle();

/* b-1359：标签持久化走宿主 createPluginViewState（只能在入口顶层调用）。 */
const viewState = createPluginViewState();
configureTab({ api, getUiState, viewState });

/* ---------------- 注册（入口顶层，带插件来源上下文） ---------------- */
registerRightPanelTab({
  id: TAB_ID,
  label: 'Agent',
  order: 4,
  render: renderTab,
  onActivate: activateTab,
});

registerSettingsPanel({
  id: SETTINGS_PANEL_ID,
  title: SETTINGS_PANEL_TITLE,
  order: 20,
  render: renderSettingsPanel,
  mounted: bindSettingsPanel,
  cleanup: releaseSettingsUi,
});

/* 宿主 UI 事件：离开页签 / tabs.changed 只 detach（关闭活动 SSE），不停止后台会话（b-1362）。 */
subscribeUiEvents(onHostUiEvent);

if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('visibilitychange', onDocumentVisibility);
}
if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('pagehide', onPageHide);
}

export { PLUGIN_ID, TAB_ID, SETTINGS_PANEL_ID };
