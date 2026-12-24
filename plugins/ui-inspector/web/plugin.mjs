/* ui-inspector 插件前端（b-1187；b-1191 修自触发上报循环；b-1452 草稿写回桥）。
 *
 * 事件驱动采集宿主 UI 状态（通过 plugin_api.getUiState / subscribeUiEvents）：
 *   - 250ms 防抖上报 + 3–5s 心跳（默认 4s）；
 *   - 自身 POST /api/plugin-action 产生的 api.write 回声被忽略（不再次触发上报），
 *     否则会形成约 4Hz 的持续上报 / 重写 windows.json 循环；真实 UI 事件照常上报；
 *   - 视口 / 焦点 / 可见性 / 输入 / 对话框 / 视图切换后尽快上报；
 *   - 经插件操作 POST /api/plugin-action {action: 'ui-inspector.report', payload:{state}}
 *     交给后端按 window_id 加锁原子合并到 <state_home>/plugin-state/ui-inspector/windows.json；
 *   - b-1452：report 响应若捎带 pending_apply（后端 ui-inspector.draft.apply 入队的
 *     写回命令），交给 draft_bridge 派发宿主 DOM 事件 toxlib:records-draft-apply 并把
 *     界面回填的 response 经 ui-inspector.draft.ack 回传；不新增轮询 / 心跳；
 *   - 草稿实际值只随状态留在本地 state_home，不自动上传任何外部服务。
 * 停用插件（重启后）前端入口不加载，无任何上报。
 */

import { api, getUiState, subscribeUiEvents } from '/plugin_api.mjs';
import { createReporter } from './report_policy.mjs';
import { DRAFT_APPLY_EVENT, createDraftBridge } from './draft_bridge.mjs';

function postPluginAction(action, payload) {
  return api('/api/plugin-action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action, payload }),
  });
}

const draftBridge = createDraftBridge({
  dispatchDetail: (detail) => {
    if (typeof document === 'undefined' || typeof CustomEvent !== 'function') return;
    document.dispatchEvent(new CustomEvent(DRAFT_APPLY_EVENT, { detail }));
  },
  postAck: (ack) => postPluginAction('ui-inspector.draft.ack', ack),
});

const reporter = createReporter({
  send: async (state) => {
    const body = await postPluginAction('ui-inspector.report', { state });
    await draftBridge.handleReportResponse(body);
    return body;
  },
  getState: getUiState,
  subscribe: subscribeUiEvents,
  windowObj: typeof window !== 'undefined' ? window : null,
  documentObj: typeof document !== 'undefined' ? document : null,
});

function buildReportState() {
  return reporter.buildReportState();
}

function sendReport() {
  return reporter.sendReport();
}

function disabledByHost() {
  try {
    if (typeof location !== 'undefined' && location.search) {
      const params = new URLSearchParams(location.search);
      if (params.get('inspect') === '1' || params.get('live') === '1') return false;
    }
  } catch (_) {
    /* ignore */
  }
  return Boolean(globalThis.__TOXLIB_INSPECTOR_DISABLED__);
}

if (!disabledByHost()) {
  reporter.start();
}

export { buildReportState, sendReport };
