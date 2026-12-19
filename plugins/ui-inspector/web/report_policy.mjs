/* ui-inspector 上报策略与调度（b-1191 从 plugin.mjs 拆出，便于 node 回归）。
 *
 * 自触发循环根因（b-1189 C1）：上报经宿主 api() POST /api/plugin-action，宿主对每个非
 * GET 请求前后 emit api.write；若订阅者对所有 UI 事件都 scheduleReport，就会把自身 POST
 * 的 api.write 当变化事件再次上报（约 4Hz 循环、windows.json 持续重写）。
 * shouldScheduleReportForEvent 只过滤自身 POST（/api/plugin-action）的回声，真实 UI 事件
 * 与宿主其他写请求照常按 250ms 防抖上报；空闲时只靠 4s 心跳。
 */

export const DEBOUNCE_MS = 250;
export const HEARTBEAT_MS = 4000;
export const PLUGIN_ACTION_PATH = '/api/plugin-action';

function urlPath(url) {
  const text = String(url || '');
  const schemeAt = text.indexOf('://');
  if (schemeAt < 0) return text;
  const rest = text.slice(schemeAt + 3);
  const slash = rest.indexOf('/');
  return slash < 0 ? '/' : rest.slice(slash);
}

/** 是否是本插件自身上报 POST 产生的 api.write 回声。 */
export function isSelfReportWriteEvent(event) {
  if (!event || event.kind !== 'api.write') return false;
  const path = urlPath(event.url).split('?')[0].split('#')[0];
  return path === PLUGIN_ACTION_PATH;
}

/** 该 UI 事件是否应触发一次（防抖后的）状态上报。 */
export function shouldScheduleReportForEvent(event) {
  return !isSelfReportWriteEvent(event);
}

/**
 * 创建上报器（依赖注入，便于 node 单测驱动假定时器与假网络）。
 * - 真实 UI 事件 → 250ms 防抖上报；
 * - 自身 POST /api/plugin-action 的 api.write 回声 → 忽略；
 * - 空闲 → 仅 4s 心跳（每次心跳 1 次 POST）。
 */
export function createReporter(options = {}) {
  const {
    send,
    getState = () => ({}),
    subscribe = null,
    windowObj = null,
    documentObj = null,
    setTimeoutFn = (fn, ms) => setTimeout(fn, ms),
    clearTimeoutFn = (id) => clearTimeout(id),
    setIntervalFn = (fn, ms) => setInterval(fn, ms),
    clearIntervalFn = (id) => clearInterval(id),
    debounceMs = DEBOUNCE_MS,
    heartbeatMs = HEARTBEAT_MS,
    nowIso = () => new Date().toISOString(),
  } = options;
  if (typeof send !== 'function') throw new TypeError('createReporter 需要 send 函数');

  let debounceTimer = null;
  let heartbeatTimer = null;
  let inFlight = false;
  let queued = false;
  let started = false;

  function buildReportState() {
    const state = getState() || {};
    const copy = { ...state };
    copy.reported_at = nowIso();
    return copy;
  }

  async function sendReport() {
    if (inFlight) {
      queued = true;
      return;
    }
    inFlight = true;
    try {
      await send(buildReportState());
    } catch (_) {
      /* 上报失败（服务暂不可达等）不打断界面；下一次心跳会重试。 */
    } finally {
      inFlight = false;
      if (queued) {
        queued = false;
        scheduleReport(0);
      }
    }
  }

  function scheduleReport(delay = debounceMs) {
    if (debounceTimer !== null) clearTimeoutFn(debounceTimer);
    debounceTimer = setTimeoutFn(() => {
      debounceTimer = null;
      sendReport();
    }, delay);
  }

  function handleUiEvent(event) {
    if (!shouldScheduleReportForEvent(event)) return;
    scheduleReport(debounceMs);
  }

  function start() {
    if (started) return;
    started = true;
    if (typeof subscribe === 'function') subscribe(handleUiEvent);
    if (windowObj && typeof windowObj.addEventListener === 'function') {
      ['focus', 'blur', 'resize'].forEach((type) => {
        windowObj.addEventListener(type, () => scheduleReport(60));
      });
    }
    if (documentObj && typeof documentObj.addEventListener === 'function') {
      documentObj.addEventListener('visibilitychange', () => scheduleReport(60));
    }
    if (typeof setIntervalFn === 'function') {
      heartbeatTimer = setIntervalFn(() => scheduleReport(0), heartbeatMs);
    }
    scheduleReport(0);
  }

  function stop() {
    if (debounceTimer !== null) {
      clearTimeoutFn(debounceTimer);
      debounceTimer = null;
    }
    if (heartbeatTimer !== null) {
      if (typeof clearIntervalFn === 'function') clearIntervalFn(heartbeatTimer);
      heartbeatTimer = null;
    }
    started = false;
  }

  return {
    start,
    stop,
    scheduleReport,
    sendReport,
    handleUiEvent,
    buildReportState,
  };
}
