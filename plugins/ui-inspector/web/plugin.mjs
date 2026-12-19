/* ui-inspector 插件前端（b-1187；b-1191 修自触发上报循环）。
 *
 * 事件驱动采集宿主 UI 状态（通过 plugin_api.getUiState / subscribeUiEvents）：
 *   - 250ms 防抖上报 + 3–5s 心跳（默认 4s）；
 *   - 自身 POST /api/plugin-action 产生的 api.write 回声被忽略（不再次触发上报），
 *     否则会形成约 4Hz 的持续上报 / 重写 windows.json 循环；真实 UI 事件照常上报；
 *   - 视口 / 焦点 / 可见性 / 输入 / 对话框 / 视图切换后尽快上报；
 *   - 经插件操作 POST /api/plugin-action {action: 'ui-inspector.report', payload:{state}}
 *     交给后端按 window_id 加锁原子合并到 <state_home>/plugin-state/ui-inspector/windows.json；
 *   - 草稿实际值只随状态留在本地 state_home，不自动上传任何外部服务。
 * 停用插件（重启后）前端入口不加载，无任何上报。
 */

import { api, getUiState, subscribeUiEvents } from '/plugin_api.mjs';
import { createReporter } from './report_policy.mjs';

const reporter = createReporter({
  send: (state) => api('/api/plugin-action', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      action: 'ui-inspector.report',
      payload: { state },
    }),
  }),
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
