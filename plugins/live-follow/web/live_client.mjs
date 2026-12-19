/* live-follow 插件前端传输层（b-1187；由 b-1185 live.js 迁入并插件化）。
 *
 * 只读 SSE（原生 EventSource，指向 /api/plugins/live-follow/events）+ 指数退避重连 +
 * 页面隐藏暂停 / 恢复补拉一次 + 自身写入回声抑制 + 编辑态外部修改提示条。
 * 不依赖宿主内部模块、不引入框架；DOM 全部是插件自有 id（live-follow-*）。
 * 顶层不触碰 document / window，node 回归可在无浏览器环境直接 import。
 */

const RETRY_BASE_MS = 1000;
const RETRY_MAX_MS = 15000;
const SELF_WRITE_TTL_MS = 1200;

/** 插件自有事件流地址（宿主不在内置路由表里硬编码）。 */
export const LIVE_EVENTS_PATH = '/api/plugins/live-follow/events';

const live = {
  initialized: false,
  project: null,
  source: null,
  status: 'idle',
  paused: false,
  hidden: false,
  everOpened: false,
  reconnectSync: false,
  pendingResume: false,
  retryDelay: RETRY_BASE_MS,
  retryTimer: null,
  lastRevision: 0,
  selfWrites: [],
  notice: { text: '', onReload: null },
  handlers: {
    onChange: null,
    onTasks: null,
    onStatus: null,
    onSync: null,
  },
  domBound: false,
};

function getDocument() {
  return typeof document !== 'undefined' ? document : null;
}

function notifyStatus() {
  const handler = live.handlers.onStatus;
  if (typeof handler === 'function') {
    try {
      handler(live.status);
    } catch (_) {
      /* 状态回调异常不影响传输层 */
    }
  }
}

function setStatus(kind) {
  if (live.status === kind) return;
  live.status = kind;
  notifyStatus();
}

function parseEventData(event) {
  if (!event || typeof event.data !== 'string') return null;
  try {
    return JSON.parse(event.data);
  } catch (_) {
    return null;
  }
}

function clearRetry() {
  if (live.retryTimer !== null) {
    clearTimeout(live.retryTimer);
    live.retryTimer = null;
  }
}

function closeSource() {
  const source = live.source;
  live.source = null;
  if (source) {
    try {
      source.close();
    } catch (_) {
      /* ignore */
    }
  }
}

function scheduleRetry() {
  if (live.retryTimer !== null || live.paused || !live.project) return;
  const delay = live.retryDelay;
  live.retryDelay = Math.min(live.retryDelay * 2, RETRY_MAX_MS);
  setStatus('reconnecting');
  live.retryTimer = setTimeout(() => {
    live.retryTimer = null;
    if (!live.paused && live.project) openStream();
  }, delay);
}

function pruneSelfWrites() {
  const now = Date.now();
  while (live.selfWrites.length && live.selfWrites[0].until <= now) {
    live.selfWrites.shift();
  }
}

/** 记录界面自身刚写过的变化区，短时间内抑制 SSE 回声重复刷新。 */
export function noteSelfWrite(areas) {
  const list = (Array.isArray(areas) ? areas : [areas]).filter(Boolean).map(String);
  if (!list.length) return;
  pruneSelfWrites();
  live.selfWrites.push({ areas: new Set(list), until: Date.now() + SELF_WRITE_TTL_MS });
}

/** 事件 areas 是否被最近一次自身写入完全覆盖。 */
export function isSelfWriteCovered(areas) {
  const list = (Array.isArray(areas) ? areas : []).map(String);
  if (!list.length) return false;
  pruneSelfWrites();
  const now = Date.now();
  return live.selfWrites.some(
    (entry) => entry.until > now && list.every((area) => entry.areas.has(area)),
  );
}

function openStream() {
  if (!live.project || live.paused) return;
  const ES = typeof EventSource !== 'undefined' ? EventSource : null;
  if (typeof ES !== 'function') {
    setStatus('error');
    return;
  }
  closeSource();
  const url = `${LIVE_EVENTS_PATH}?path=${encodeURIComponent(live.project)}`;
  let es;
  try {
    es = new ES(url);
  } catch (_) {
    live.reconnectSync = true;
    scheduleRetry();
    return;
  }
  live.source = es;
  setStatus('connecting');

  es.addEventListener('hello', (event) => {
    if (live.source !== es) return;
    const data = parseEventData(event) || {};
    const wasReopen = live.everOpened;
    live.everOpened = true;
    live.retryDelay = RETRY_BASE_MS;
    clearRetry();
    live.lastRevision = Number(data.revision) || 0;
    setStatus('connected');
    if (Array.isArray(data.tasks) && typeof live.handlers.onTasks === 'function') {
      try {
        live.handlers.onTasks(data.tasks);
      } catch (_) {
        /* ignore */
      }
    }
    const needsSync = live.pendingResume || live.reconnectSync || wasReopen;
    if (needsSync) {
      const reason = live.pendingResume ? 'resume' : 'reconnect';
      live.pendingResume = false;
      live.reconnectSync = false;
      if (typeof live.handlers.onSync === 'function') {
        try {
          live.handlers.onSync({ reason });
        } catch (_) {
          /* ignore */
        }
      }
    }
  });

  es.addEventListener('change', (event) => {
    if (live.source !== es) return;
    const data = parseEventData(event);
    if (!data) return;
    const revision = Number(data.revision) || 0;
    if (revision && revision <= live.lastRevision) return;
    if (revision) live.lastRevision = revision;
    if (Array.isArray(data.tasks) && typeof live.handlers.onTasks === 'function') {
      try {
        live.handlers.onTasks(data.tasks);
      } catch (_) {
        /* ignore */
      }
    }
    const areas = Array.isArray(data.areas) ? data.areas.map(String) : [];
    if (!areas.length) return;
    if (isSelfWriteCovered(areas)) return;
    if (typeof live.handlers.onChange === 'function') {
      try {
        live.handlers.onChange({ ...data, areas });
      } catch (_) {
        /* 视图刷新异常不影响事件流 */
      }
    }
  });

  es.onerror = () => {
    if (live.source !== es) return;
    closeSource();
    if (live.paused) return;
    if (live.everOpened) live.reconnectSync = true;
    scheduleRetry();
  };
}

function bindDom() {
  if (live.domBound) return;
  const doc = getDocument();
  if (!doc) return;
  live.domBound = true;
  if (typeof doc.addEventListener === 'function') {
    doc.addEventListener('visibilitychange', () => {
      if (doc.hidden) pauseLive();
      else resumeLive();
    });
  }
  const reload = doc.getElementById('live-follow-notice-reload');
  if (reload && typeof reload.addEventListener === 'function') {
    reload.addEventListener('click', () => {
      const callback = live.notice.onReload;
      hideLiveNotice();
      if (typeof callback === 'function') callback();
    });
  }
  const dismiss = doc.getElementById('live-follow-notice-dismiss');
  if (dismiss && typeof dismiss.addEventListener === 'function') {
    dismiss.addEventListener('click', () => hideLiveNotice());
  }
  if (doc.hidden) live.hidden = true;
}

/** 初始化（只调一次）：保存宿主回调并绑定可见性 / 提示条按钮。 */
export function initLive(handlers) {
  if (handlers && typeof handlers === 'object') {
    Object.keys(live.handlers).forEach((key) => {
      if (typeof handlers[key] === 'function') live.handlers[key] = handlers[key];
    });
  }
  if (live.initialized) return;
  live.initialized = true;
  bindDom();
  notifyStatus();
}

/** 宿主环境开关：浏览器验收里可用 __TOXLIB_LIVE_DISABLED__ 暂停自动连接，
 *  URL `?live=1` 显式开启（生产环境默认连接，不受影响）。 */
function hostDisablesLive() {
  try {
    if (typeof location !== 'undefined' && location.search) {
      const params = new URLSearchParams(location.search);
      if (params.get('live') === '1') return false;
    }
  } catch (_) {
    /* ignore */
  }
  return Boolean(globalThis.__TOXLIB_LIVE_DISABLED__);
}

/** 连接某个项目的只读事件流（切换项目时先断开旧连接）。 */
export function connectLive(project) {
  const target = project ? String(project) : '';
  if (!target) {
    disconnectLive();
    return;
  }
  if (hostDisablesLive()) {
    live.project = null;
    setStatus('idle');
    return;
  }
  if (live.project === target && (live.source || live.paused)) return;
  closeSource();
  clearRetry();
  live.project = target;
  live.lastRevision = 0;
  live.everOpened = false;
  live.reconnectSync = false;
  live.pendingResume = false;
  live.retryDelay = RETRY_BASE_MS;
  live.paused = false;
  live.selfWrites = [];
  const doc = getDocument();
  if (doc && doc.hidden) {
    live.hidden = true;
    live.paused = true;
    setStatus('paused');
    return;
  }
  live.hidden = false;
  openStream();
}

/** 断开连接并清空项目（关闭项目时调用）。 */
export function disconnectLive() {
  clearRetry();
  closeSource();
  live.project = null;
  live.paused = false;
  live.lastRevision = 0;
  live.everOpened = false;
  live.reconnectSync = false;
  live.pendingResume = false;
  live.retryDelay = RETRY_BASE_MS;
  live.selfWrites = [];
  hideLiveNotice();
  setStatus('idle');
}

/** 页面隐藏：暂停连接，不再重试。 */
export function pauseLive() {
  if (!live.project || live.paused) return;
  live.paused = true;
  live.hidden = true;
  clearRetry();
  closeSource();
  setStatus('paused');
}

/** 页面恢复可见：重连并让宿主补拉一次（hello 后触发 onSync）。 */
export function resumeLive() {
  live.hidden = false;
  if (!live.project) return;
  if (!live.paused && live.source) return;
  live.paused = false;
  live.retryDelay = RETRY_BASE_MS;
  live.pendingResume = true;
  clearRetry();
  openStream();
}

/** 手动重连（重新载入入口）：立即重连并补拉一次。 */
export function reconnectLive() {
  if (!live.project) return;
  clearRetry();
  closeSource();
  live.paused = false;
  live.retryDelay = RETRY_BASE_MS;
  live.reconnectSync = true;
  openStream();
}

/** 只读跟随刷新决策（纯函数，node 回归可直接断言）：
 *  - 当前视图与变化区无关 → ``skip``；
 *  - 有对话框/确认浮层，或视图处于编辑态（脏表单 / 草稿 / 选区 / 自动保存中）→ ``defer``；
 *  - 只读或空闲视图 → ``refresh``。
 */
export function decideLiveRefresh({ affected = false, overlay = false, editing = false } = {}) {
  if (!affected) return 'skip';
  if (overlay || editing) return 'defer';
  return 'refresh';
}

export function liveState() {
  return {
    status: live.status,
    project: live.project,
    paused: live.paused,
    retryDelay: live.retryDelay,
    lastRevision: live.lastRevision,
    connected: Boolean(live.source),
  };
}

/** 显示外部修改提示条（带重新载入回调）。 */
export function showLiveNotice(text, onReload) {
  live.notice = { text: String(text || ''), onReload: typeof onReload === 'function' ? onReload : null };
  const doc = getDocument();
  if (!doc) return;
  const box = doc.getElementById('live-follow-notice');
  const label = doc.getElementById('live-follow-notice-text');
  if (label) label.textContent = live.notice.text;
  if (box) box.hidden = false;
}

export function hideLiveNotice() {
  live.notice = { text: '', onReload: null };
  const doc = getDocument();
  if (!doc) return;
  const box = doc.getElementById('live-follow-notice');
  if (box) box.hidden = true;
}

export function liveNoticeVisible() {
  const doc = getDocument();
  if (!doc) return false;
  const box = doc.getElementById('live-follow-notice');
  return Boolean(box && !box.hidden);
}

/** 测试用：重置模块内部状态（不影响 DOM 绑定标记的重新初始化）。 */
export function _resetLiveForTests() {
  clearRetry();
  closeSource();
  live.project = null;
  live.status = 'idle';
  live.paused = false;
  live.hidden = false;
  live.everOpened = false;
  live.reconnectSync = false;
  live.pendingResume = false;
  live.retryDelay = RETRY_BASE_MS;
  live.lastRevision = 0;
  live.selfWrites = [];
  live.notice = { text: '', onReload: null };
  live.handlers = { onChange: null, onTasks: null, onStatus: null, onSync: null };
  live.domBound = false;
  live.initialized = false;
}

export const LIVE_RETRY_BASE_MS = RETRY_BASE_MS;
export const LIVE_RETRY_MAX_MS = RETRY_MAX_MS;
export const LIVE_SELF_WRITE_TTL_MS = SELF_WRITE_TTL_MS;
