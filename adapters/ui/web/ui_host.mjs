/* 宿主 UI 状态 / 事件 / 刷新 hook（b-1187，E2）。
 *
 * 给插件（经 plugin_api.mjs）的公开接口：
 *   - getUiState()：只读 UI 状态快照（活动视图/标签、对话框、选区、编辑态标记与
 *     未保存草稿实际值、布局、窗口信息等；由宿主各模块注册 provider 合并）；
 *   - subscribeUiEvents(handler)：订阅宿主 UI 事件（view.changed / tabs.changed /
 *     dialog.changed / draft.changed / selection.changed / analysis.result /
 *     project.changed / api.write / window.changed），返回取消订阅函数；
 *   - refreshView(viewId, {force}) / refreshCurrentView({areas, force})：带 seq 防乱序
 *     与串行化的公开刷新接口（私有 render/refresh 收敛到宿主注册的 refresher）。
 *
 * 本模块不 import shell / app，避免循环依赖；宿主模块调 registerUiStateProvider /
 * registerViewRefresher / emitUiEvent / installUiHostObservers（这些是宿主内部接口，
 * 不经 plugin_api.mjs 导出）。
 */

const stateProviders = [];
const eventSubscribers = new Set();

let eventSeq = 0;
let refresher = null;
let observersInstalled = false;

const refreshSeq = new Map();
const refreshChains = new Map();

function makeId(prefix) {
  try {
    const cryptoObj = typeof crypto !== 'undefined' ? crypto : null;
    if (cryptoObj && typeof cryptoObj.randomUUID === 'function') {
      return `${prefix}-${cryptoObj.randomUUID().slice(0, 8)}`;
    }
    if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') {
      const bytes = new Uint8Array(6);
      cryptoObj.getRandomValues(bytes);
      return `${prefix}-${Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')}`;
    }
  } catch (_) {
    /* ignore */
  }
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

const INSTANCE_ID = makeId('inst');
let cachedWindowId = null;

function windowId() {
  if (cachedWindowId) return cachedWindowId;
  let stored = null;
  try {
    if (typeof sessionStorage !== 'undefined') {
      stored = sessionStorage.getItem('toxlib.window_id');
      if (!stored) {
        stored = makeId('win');
        sessionStorage.setItem('toxlib.window_id', stored);
      }
    }
  } catch (_) {
    stored = null;
  }
  cachedWindowId = stored || makeId('win');
  return cachedWindowId;
}

function windowSnapshot() {
  const doc = typeof document !== 'undefined' ? document : null;
  const win = typeof window !== 'undefined' ? window : null;
  const visible = doc ? doc.hidden !== true : true;
  let focused = false;
  try {
    focused = doc && typeof doc.hasFocus === 'function' ? Boolean(doc.hasFocus()) : false;
  } catch (_) {
    focused = false;
  }
  const viewport = win && typeof win.innerWidth === 'number'
    ? { width: win.innerWidth, height: win.innerHeight }
    : { width: 0, height: 0 };
  let screenInfo = null;
  try {
    if (win && win.screen) {
      screenInfo = {
        width: Number(win.screen.width) || 0,
        height: Number(win.screen.height) || 0,
        dpr: Number(win.devicePixelRatio) || 1,
      };
    }
  } catch (_) {
    screenInfo = null;
  }
  return {
    id: windowId(),
    instance_id: INSTANCE_ID,
    title: doc ? String(doc.title || '') : '',
    href: win && win.location ? String(win.location.href || '') : '',
    visible,
    focused,
    viewport,
    screen: screenInfo,
    user_agent: typeof navigator !== 'undefined' ? String(navigator.userAgent || '') : '',
  };
}

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function clonePlain(value) {
  if (Array.isArray(value)) return value.map(clonePlain);
  if (isPlainObject(value)) {
    const out = {};
    Object.keys(value).forEach((key) => {
      out[key] = clonePlain(value[key]);
    });
    return out;
  }
  return value;
}

function deepMerge(target, source) {
  if (!isPlainObject(source)) return target;
  Object.keys(source).forEach((key) => {
    const value = source[key];
    if (isPlainObject(value) && isPlainObject(target[key])) {
      deepMerge(target[key], value);
    } else {
      target[key] = clonePlain(value);
    }
  });
  return target;
}

/** 宿主模块注册 UI 状态片段 provider（宿主内部接口，不经 plugin_api 导出）。 */
export function registerUiStateProvider(name, provider) {
  if (typeof name !== 'string' || !name) throw new Error('provider name 必须是非空字符串');
  if (typeof provider !== 'function') throw new Error('provider 必须是函数');
  const index = stateProviders.findIndex((item) => item.name === name);
  const entry = { name, provider };
  if (index >= 0) stateProviders[index] = entry;
  else stateProviders.push(entry);
}

function collectUiState() {
  const state = {
    timestamp: new Date().toISOString(),
    window: windowSnapshot(),
  };
  stateProviders.forEach(({ provider }) => {
    try {
      const chunk = provider();
      if (isPlainObject(chunk)) deepMerge(state, chunk);
    } catch (_) {
      /* 单个 provider 异常不拖垮状态读取 */
    }
  });
  return state;
}

/** 只读 UI 状态快照（深拷贝 / 每次新建；plugin_api 导出）。 */
export function getUiState() {
  installUiHostObservers();
  return collectUiState();
}

/** 订阅宿主 UI 事件；返回取消订阅函数（plugin_api 导出）。 */
export function subscribeUiEvents(handler) {
  if (typeof handler !== 'function') throw new TypeError('subscribeUiEvents 需要函数');
  eventSubscribers.add(handler);
  return () => {
    eventSubscribers.delete(handler);
  };
}

/** 发 UI 事件（宿主内部接口；插件只能订阅）。 */
export function emitUiEvent(kind, detail) {
  if (!kind) return null;
  const event = {
    kind: String(kind),
    seq: ++eventSeq,
    ts: new Date().toISOString(),
    ...(isPlainObject(detail) ? detail : {}),
  };
  for (const handler of Array.from(eventSubscribers)) {
    try {
      handler(event);
    } catch (_) {
      /* 订阅者异常隔离；不影响其它订阅者与宿主 */
    }
  }
  return event;
}

/** 宿主注册实际刷新实现（shell.js 调用；不导出给插件）。 */
export function registerViewRefresher(fn) {
  if (typeof fn !== 'function') throw new TypeError('refresher 必须是函数');
  refresher = fn;
}

function scheduleRefresh(key, runner) {
  const seq = (refreshSeq.get(key) || 0) + 1;
  refreshSeq.set(key, seq);
  const run = async () => {
    if (refreshSeq.get(key) !== seq) {
      return { seq, skipped: true, applied: false };
    }
    const result = await runner();
    return { seq, applied: refreshSeq.get(key) === seq, result };
  };
  const previous = refreshChains.get(key) || Promise.resolve();
  const next = previous.then(run, run);
  refreshChains.set(key, next.catch(() => {}));
  return next;
}

function activeViewId() {
  const state = collectUiState();
  return state.activeView || state.view && state.view.id || '';
}

/** 刷新指定视图；同一视图并发调用按 seq 防乱序（后发先至 / 旧调用被跳过）。 */
export function refreshView(viewId, options) {
  if (!refresher) {
    return Promise.reject(new Error('宿主尚未注册视图刷新接口'));
  }
  const view = String(viewId || activeViewId() || '');
  if (!view) return Promise.reject(new Error('refreshView 需要 viewId'));
  return scheduleRefresh(`view:${view}`, () => refresher('view', view, options || {}));
}

/** 刷新当前视图（可带 areas 变化区 / force）；按 seq 串行化防乱序。 */
export function refreshCurrentView(options) {
  if (!refresher) {
    return Promise.reject(new Error('宿主尚未注册视图刷新接口'));
  }
  const opts = { ...(options || {}) };
  if (opts.areas && !Array.isArray(opts.areas)) {
    try {
      opts.areas = Array.from(opts.areas).map(String);
    } catch (_) {
      opts.areas = null;
    }
  }
  return scheduleRefresh('current', () => refresher('current', null, opts));
}

/** 仅宿主排障用：取当前刷新序号（不导出到 plugin_api）。 */
export function refreshSequence(viewId) {
  return refreshSeq.get(`view:${viewId}`) || 0;
}

/* ---------------- 宿主通用 DOM 观察者 ---------------- */
function draftAreaOf(target) {
  if (!target || typeof target.closest !== 'function') return null;
  if (target.closest('#project-form')) return 'project';
  if (target.closest('#design-content')) return 'design';
  if (target.closest('#records-form')) return 'records';
  if (target.closest('#analysis-dialog') || target.closest('#view-analysis')) return 'analysis';
  if (target.closest('#view-board')) return 'board';
  if (target.closest('#group-info-dialog')) return 'board';
  if (target.closest('#right-panel')) return 'layout';
  return null;
}

/** 安装通用观察者：输入 / 可见性 / 窗口焦点 / 原生 dialog 开合 / 确认浮层显隐。 */
export function installUiHostObservers() {
  if (observersInstalled) return;
  observersInstalled = true;
  if (typeof document === 'undefined' || typeof document.addEventListener !== 'function') {
    return;
  }
  const onInput = (event) => {
    const target = event && event.target;
    const area = draftAreaOf(target);
    if (area) {
      emitUiEvent('draft.changed', {
        area,
        targetId: target && target.id ? String(target.id) : '',
      });
    }
  };
  document.addEventListener('input', onInput, true);
  document.addEventListener('change', onInput, true);
  document.addEventListener('visibilitychange', () => {
    emitUiEvent('window.changed', { visible: !document.hidden });
  });
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    ['focus', 'blur', 'resize'].forEach((type) => {
      window.addEventListener(type, () => emitUiEvent('window.changed', {}));
    });
  }
  try {
    const proto = typeof HTMLDialogElement !== 'undefined' ? HTMLDialogElement.prototype : null;
    if (proto) {
      ['showModal', 'show', 'close'].forEach((method) => {
        const original = proto[method];
        if (typeof original !== 'function' || original.__toxlibWrapped) return;
        const wrapped = function wrappedDialogMethod(...args) {
          const result = original.apply(this, args);
          emitUiEvent('dialog.changed', {
            id: this && this.id ? String(this.id) : '',
            open: Boolean(this && this.open),
          });
          return result;
        };
        wrapped.__toxlibWrapped = true;
        proto[method] = wrapped;
      });
    }
  } catch (_) {
    /* 原型不可写时仅依赖显式事件 */
  }
  try {
    if (typeof MutationObserver !== 'undefined' && document.getElementById) {
      ['confirm-panel', 'copy-alias-panel', 'conflict-panel'].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        const observer = new MutationObserver(() => {
          emitUiEvent('dialog.changed', { id, open: !el.hidden });
        });
        observer.observe(el, { attributes: true, attributeFilter: ['hidden'] });
      });
    }
  } catch (_) {
    /* ignore */
  }
}

/** 测试辅助：重置刷新序号 / 订阅者 / provider（不用于生产）。 */
export function _resetUiHostForTests() {
  refreshSeq.clear();
  refreshChains.clear();
  eventSubscribers.clear();
  stateProviders.length = 0;
  eventSeq = 0;
  refresher = null;
  observersInstalled = false;
}
