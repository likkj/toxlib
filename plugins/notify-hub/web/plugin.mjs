/* notify-hub 插件前端入口（b-1261 1.1.0；b-1512 通知中心改挂状态栏右下角）。
 *
 * 通过宿主 /plugin_api.mjs 公开接口接线（不直连 notify-hub 端口、不拼外部 URL）：
 *   - registerSlot：状态栏最右下角内置挂载点 statusbar.end（slot id 'notify-hub.statusbar'）——
 *     铃铛按钮 + 右下角固定弹层（仿 Windows 通知中心，可滚动），按实验分组展示本地历史，
 *     每组默认前 3 条 + 「+N 个通知」展开该组全部；支持刷新与全部清除（POST history/clear）；
 *     弹层打开且页面可见时 5s 轮询，关闭 / 隐藏清理定时器；点击铃铛开合、点击外部或 Esc 关闭；
 *   - registerSettingsPanel：设置左栏「核心插件」→ 通知中心（notify-hub）设置面板（id 'notify-hub.settings'）——
 *     通知来源开关（旁边说明关闭方式）、router 语义开关、可折叠的事件自动通知与连接配置；
 *   - 全部请求走同源 /api/plugins/notify-hub/* 后端代理，只用 createElement /
 *     textContent 渲染，不注入原始 HTML、不用浏览器持久存储、不写静态 DOM id。
 */

import {
  api,
  readOnlyState,
  registerSettingsPanel,
  registerSlot,
  subscribeUiEvents,
} from '/plugin_api.mjs';

const PLUGIN_ID = 'notify-hub';
const SLOT_ID = 'notify-hub.statusbar';
const SLOT_HOST = 'statusbar.end';
const SETTINGS_PANEL_ID = 'notify-hub.settings';
const BASE = '/api/plugins/notify-hub';
const POLL_MS = 5000;
const HISTORY_LIMIT = 50;
const GROUP_PREVIEW = 3;
const UNGROUPED_KEY = '__ungrouped__';

const TOPICS = [
  ['analysis.completed', '分析完成'],
  ['design.changed', '设计更新'],
  ['reagents.changed', '试剂变更'],
  ['compounds.changed', '化合物变更'],
  ['records.changed', '记录更新'],
  ['project.opened', '打开项目'],
];

const KIND_LABELS = {
  ask: '提问',
  task_done: '任务完成',
  event: '事件',
  notice: '提示',
};

const STATUS_LABELS = {
  pending: '待发送',
  delivered: '已送达',
  failed: '投递失败',
  cancelled: '已撤销',
};

const ui = {
  open: false,
  historyStatus: 'loading',
  historyError: '',
  messages: [],
  historySeq: 0,
  pollTimer: null,
  abort: null,
  expandedGroups: new Set(),
  clearing: false,
};

function escapeHtml(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => {
    if (ch === '&') return '&amp;';
    if (ch === '<') return '&lt;';
    if (ch === '>') return '&gt;';
    if (ch === '"') return '&quot;';
    return '&#39;';
  });
}

function pad2(value) {
  return String(value).padStart(2, '0');
}

function formatTime(ts, fallback) {
  const value = Number(ts);
  if (!Number.isFinite(value) || value <= 0) {
    return fallback ? String(fallback) : '';
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return fallback ? String(fallback) : '';
  }
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} ${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
}

function slotRoot() {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return null;
  return document.querySelector('[data-notify-hub-root]');
}

function ensureStyle() {
  if (typeof document === 'undefined' || !document.head || typeof document.querySelector !== 'function') return;
  if (document.querySelector('link[data-notify-hub-css]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = '/plugins/notify-hub/web/style.css';
  link.setAttribute('data-notify-hub-css', '1');
  document.head.appendChild(link);
}

/* 设置面板与状态栏通知中心共用插件样式：模块加载即注入（幂等）。 */
ensureStyle();

/* ---------------- 状态栏右下角通知中心：铃铛 + 固定弹层 ---------------- */
function renderStatusbar() {
  return `<div class="notify-hub-panel notify-hub-statusbar" data-notify-hub-root>
  <button type="button" class="notify-hub-bell" data-notify-hub-action="toggle" aria-label="通知" title="通知" aria-expanded="false" aria-haspopup="dialog"><svg class="notify-hub-bell-icon" viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" focusable="false"><path fill="currentColor" d="M12 22a2.5 2.5 0 0 0 2.45-2h-4.9A2.5 2.5 0 0 0 12 22Zm7-6v-5a7 7 0 0 0-5.5-6.84V3a1.5 1.5 0 0 0-3 0v1.16A7 7 0 0 0 5 11v5l-2 2v1h18v-1l-2-2Z"/></svg></button>
  <section class="notify-hub-popover" data-notify-hub-popover role="dialog" aria-label="通知" hidden>
    <div class="notify-hub-popover-head">
      <h4 class="notify-hub-title">通知</h4>
      <div class="notify-hub-popover-actions">
        <button type="button" class="notify-hub-btn" data-notify-hub-action="refresh">刷新</button>
        <button type="button" class="notify-hub-btn" data-notify-hub-action="clear">全部清除</button>
      </div>
    </div>
    <div class="notify-hub-meta" data-notify-hub-summary>最近 ${HISTORY_LIMIT} 条本地通知（按实验分组）</div>
    <div class="notify-hub-list" data-notify-hub-list role="list" aria-live="polite"></div>
  </section>
</div>`;
}

function isPanelActive() {
  if (!ui.open) return false;
  if (typeof document !== 'undefined' && document.hidden) return false;
  return true;
}

function stopPolling() {
  if (ui.pollTimer !== null) {
    clearInterval(ui.pollTimer);
    ui.pollTimer = null;
  }
}

function startPolling() {
  stopPolling();
  ui.pollTimer = setInterval(() => {
    if (!isPanelActive()) {
      stopPolling();
      return;
    }
    refreshHistory(false);
  }, POLL_MS);
}

function experimentLabel(expId) {
  if (!expId) return '未分组';
  try {
    const snapshot = readOnlyState();
    const exps = (snapshot && snapshot.exps) || [];
    const hit = exps.find((item) => item && item.exp_id === expId);
    if (hit && (hit.title || hit.exp_id)) return String(hit.title || hit.exp_id);
  } catch (_) {
    /* 只读快照不可用时回退 exp_id */
  }
  return String(expId);
}

function groupMessages(messages) {
  const groups = [];
  const index = new Map();
  messages.forEach((msg) => {
    const expId = msg && msg.exp_id ? String(msg.exp_id) : '';
    const key = expId || UNGROUPED_KEY;
    if (!index.has(key)) {
      index.set(key, groups.length);
      groups.push({ key, expId, items: [] });
    }
    groups[index.get(key)].items.push(msg);
  });
  return groups;
}

function renderMessage(doc, msg) {
  const item = doc.createElement('div');
  item.className = 'notify-hub-msg notify-hub-msg-card';
  const head = doc.createElement('div');
  head.className = 'notify-hub-msg-head';
  const kindLabel = KIND_LABELS[msg.kind] || String(msg.kind || '通知');
  head.textContent = `[${kindLabel} · ${msg.type || 'info'}] ${msg.title || '(无标题)'}`;
  const body = doc.createElement('div');
  body.className = 'notify-hub-msg-body';
  body.textContent = msg.body || '';
  const meta = doc.createElement('div');
  meta.className = 'notify-hub-msg-time';
  const source = msg.source || msg.component || 'toxlib';
  const status = STATUS_LABELS[msg.status] || String(msg.status || '');
  meta.textContent = `${formatTime(msg.ts, msg.created_at)} · ${source} · ${status}`;
  item.appendChild(head);
  item.appendChild(body);
  item.appendChild(meta);
  return item;
}

function renderGroup(doc, group) {
  const wrap = doc.createElement('div');
  wrap.className = 'notify-hub-group';
  wrap.setAttribute('data-notify-hub-group', group.key);
  const head = doc.createElement('div');
  head.className = 'notify-hub-group-head';
  const title = doc.createElement('span');
  title.className = 'notify-hub-group-title';
  title.textContent = experimentLabel(group.expId);
  const count = doc.createElement('span');
  count.className = 'notify-hub-group-count';
  count.textContent = `${group.items.length} 条`;
  head.appendChild(title);
  head.appendChild(count);
  wrap.appendChild(head);
  const expanded = ui.expandedGroups.has(group.key);
  const visible = expanded ? group.items : group.items.slice(0, GROUP_PREVIEW);
  visible.forEach((msg) => wrap.appendChild(renderMessage(doc, msg)));
  if (group.items.length > GROUP_PREVIEW) {
    const more = doc.createElement('button');
    more.type = 'button';
    more.className = 'notify-hub-btn notify-hub-more';
    more.setAttribute('data-notify-hub-action', 'expand-group');
    more.setAttribute('data-notify-hub-group', group.key);
    more.textContent = expanded
      ? '收起'
      : `+${group.items.length - GROUP_PREVIEW} 个通知`;
    wrap.appendChild(more);
  }
  return wrap;
}

function paintHistory() {
  const root = slotRoot();
  if (!root) return;
  const list = root.querySelector('[data-notify-hub-list]');
  if (!list) return;
  const doc = list.ownerDocument || document;
  while (list.firstChild) list.removeChild(list.firstChild);
  const summary = root.querySelector('[data-notify-hub-summary]');
  if (summary) {
    summary.textContent = ui.messages.length
      ? `最近 ${ui.messages.length} 条本地通知（按实验分组）`
      : `最近 ${HISTORY_LIMIT} 条本地通知（按实验分组）`;
  }
  const appendState = (text, extraClass) => {
    const item = doc.createElement('div');
    item.className = `notify-hub-meta${extraClass ? ` ${extraClass}` : ''}`;
    item.textContent = text;
    list.appendChild(item);
  };
  if (ui.historyStatus === 'loading') {
    appendState('加载中…');
    return;
  }
  if (ui.historyStatus === 'error') {
    appendState(`最近消息读取失败：${ui.historyError || '未知错误'}`, 'notify-hub-error');
    return;
  }
  if (!ui.messages.length) {
    appendState('暂无通知');
    return;
  }
  groupMessages(ui.messages).forEach((group) => {
    list.appendChild(renderGroup(doc, group));
  });
}

function syncPopover() {
  const root = slotRoot();
  if (!root) return;
  const popover = root.querySelector('[data-notify-hub-popover]');
  const bell = root.querySelector('[data-notify-hub-action="toggle"]');
  if (popover) popover.hidden = !ui.open;
  if (bell) bell.setAttribute('aria-expanded', ui.open ? 'true' : 'false');
}

async function refreshHistory(showLoading) {
  const seq = ++ui.historySeq;
  if (showLoading) {
    ui.historyStatus = 'loading';
    ui.historyError = '';
    paintHistory();
  }
  try {
    const body = await api(`${BASE}/history?limit=${HISTORY_LIMIT}`);
    if (seq !== ui.historySeq) return;
    const data = (body && body.data) || {};
    ui.messages = Array.isArray(data.messages) ? data.messages : [];
    ui.historyStatus = ui.messages.length ? 'ok' : 'empty';
    ui.historyError = '';
    paintHistory();
  } catch (error) {
    if (seq !== ui.historySeq) return;
    ui.messages = [];
    ui.historyStatus = 'error';
    ui.historyError = error && error.message ? error.message : String(error);
    paintHistory();
  }
}

async function clearHistory() {
  if (ui.clearing) return;
  ui.clearing = true;
  try {
    await api(`${BASE}/history/clear`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    });
    ui.expandedGroups.clear();
    await refreshHistory(false);
  } catch (error) {
    ui.historyStatus = 'error';
    ui.historyError = error && error.message ? error.message : String(error);
    paintHistory();
  } finally {
    ui.clearing = false;
  }
}

function openNoticePanel() {
  ui.open = true;
  syncPopover();
  refreshHistory(true);
  startPolling();
}

function closeNoticePanel() {
  ui.open = false;
  stopPolling();
  syncPopover();
}

function toggleNoticePanel() {
  if (ui.open) closeNoticePanel();
  else openNoticePanel();
}

function bindStatusbarControls(el) {
  ensureStyle();
  if (ui.abort) ui.abort.abort();
  const controller = new AbortController();
  ui.abort = controller;
  const opts = { signal: controller.signal };
  const root = (el && typeof el.querySelector === 'function'
    && el.querySelector('[data-notify-hub-root]')) || el || slotRoot();
  if (!root) return;
  root.addEventListener('click', (event) => {
    const target = event.target && typeof event.target.closest === 'function'
      ? event.target.closest('[data-notify-hub-action]')
      : null;
    if (!target) return;
    const action = target.getAttribute('data-notify-hub-action');
    if (action === 'toggle') toggleNoticePanel();
    else if (action === 'refresh') refreshHistory(true);
    else if (action === 'clear') clearHistory();
    else if (action === 'expand-group') {
      const key = target.getAttribute('data-notify-hub-group') || '';
      if (ui.expandedGroups.has(key)) ui.expandedGroups.delete(key);
      else ui.expandedGroups.add(key);
      paintHistory();
    }
  }, opts);
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('pointerdown', (event) => {
      if (!ui.open) return;
      if (root.contains(event.target)) return;
      closeNoticePanel();
    }, opts);
    /* Esc 关闭弹层：捕获阶段监听，避免焦点所在元素的按键处理在冒泡阶段吞掉事件。 */
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && ui.open) closeNoticePanel();
    }, { capture: true, signal: controller.signal });
  }
  syncPopover();
  paintHistory();
}

/* ---------------- 设置左栏「核心插件」→ 通知中心（notify-hub）设置面板 ---------------- */
function renderSettingsPanel() {
  ensureStyle();
  const topicRows = TOPICS.map(
    ([topic, label]) => `
      <label class="notify-hub-check">
        <input type="checkbox" data-notify-hub-topic="${escapeHtml(topic)}" disabled>
        <span class="notify-hub-topic-label">${escapeHtml(label)} <span class="notify-hub-muted">${escapeHtml(topic)}</span></span>
      </label>`,
  ).join('');
  return `<div class="notify-hub-settings" data-notify-hub-settings>
  <div class="notify-hub-head">
    <h3 class="notify-hub-head-title">通知设置</h3>
    <div class="notify-hub-desc">按分区调整通知来源、通知方式、事件自动通知与高级连接配置；修改后点击底部「保存」生效。</div>
  </div>
  <section class="notify-hub-card" aria-label="通知来源">
    <h4 class="notify-hub-title">通知来源</h4>
    <div class="notify-hub-meta">关闭方式：取消勾选对应来源并保存即可关闭；通知正文也会附关闭指引（设置 → 左侧栏「核心插件」→ 通知中心（notify-hub））。agent-panel 的提问与任务完成默认开启；未知第三方插件来源默认开启（仅本机 info 通知），在本区下方「其他来源」中可见并可关闭。</div>
    <div class="notify-hub-source-list">
      <label class="notify-hub-toggle">
        <span class="notify-hub-switch">
          <input type="checkbox" data-notify-hub-source data-notify-hub-caller="agent-panel" data-notify-hub-kind="ask">
          <span class="notify-hub-switch-track" aria-hidden="true"></span>
        </span>
        <span class="notify-hub-toggle-text">
          <span class="notify-hub-toggle-title">agent-panel · 提问（ask）</span>
          <span class="notify-hub-meta">延迟 62 秒，回答后自动撤销</span>
        </span>
      </label>
      <label class="notify-hub-toggle">
        <span class="notify-hub-switch">
          <input type="checkbox" data-notify-hub-source data-notify-hub-caller="agent-panel" data-notify-hub-kind="task_done">
          <span class="notify-hub-switch-track" aria-hidden="true"></span>
        </span>
        <span class="notify-hub-toggle-text">
          <span class="notify-hub-toggle-title">agent-panel · 任务完成（task_done）</span>
        </span>
      </label>
    </div>
    <div class="notify-hub-subhead">其他来源</div>
    <div class="notify-hub-source-list" data-notify-hub-dynamic-sources></div>
  </section>
  <section class="notify-hub-card" aria-label="通知方式">
    <h4 class="notify-hub-title">通知方式</h4>
    <label class="notify-hub-toggle">
      <span class="notify-hub-switch">
        <input type="checkbox" data-notify-hub-set="router_semantics">
        <span class="notify-hub-switch-track" aria-hidden="true"></span>
      </span>
      <span class="notify-hub-toggle-text">
        <span class="notify-hub-toggle-title">使用 router 语义</span>
        <span class="notify-hub-meta">ask → ask_user、task_done → task_done；会走外部 Apprise 渠道；默认关闭，仅本机 info 通知</span>
      </span>
    </label>
  </section>
  <details class="notify-hub-details">
    <summary class="notify-hub-summary">事件自动通知（默认关闭，6 个主题）</summary>
    <div class="notify-hub-meta">仅覆盖 toxlib UI 进程内发生的操作，CLI 操作不触发；无历史回放。事件固定为 info（不走外部渠道）。开启后默认不勾选任何主题。</div>
    <label class="notify-hub-toggle">
      <span class="notify-hub-switch">
        <input type="checkbox" data-notify-hub-set="events.enabled">
        <span class="notify-hub-switch-track" aria-hidden="true"></span>
      </span>
      <span class="notify-hub-toggle-text">
        <span class="notify-hub-toggle-title">开启事件自动通知</span>
      </span>
    </label>
    <div class="notify-hub-topic-grid">${topicRows}</div>
    <div class="notify-hub-field-row">
      <label class="notify-hub-field">最小间隔（秒）
        <input class="notify-hub-input notify-hub-input-num" type="number" min="0" max="3600" step="1" data-notify-hub-set="events.min_interval_sec" disabled>
      </label>
      <label class="notify-hub-field">每日上限
        <input class="notify-hub-input notify-hub-input-num" type="number" min="0" max="200" step="1" data-notify-hub-set="events.daily_max" disabled>
      </label>
    </div>
  </details>
  <details class="notify-hub-details">
    <summary class="notify-hub-summary">连接配置（高级）</summary>
    <label class="notify-hub-field">hub_url
      <input class="notify-hub-input" type="text" autocomplete="off" placeholder="留空 = 自动（Windows 默认本机 hub）" data-notify-hub-set="hub_url">
    </label>
    <label class="notify-hub-field">传输方式
      <select class="notify-hub-input" data-notify-hub-set="transport_pref">
        <option value="auto">auto（先走 HTTP hub，不可达时按 local_reuse 回退）</option>
        <option value="http">http（只走 HTTP hub）</option>
        <option value="local_cli">local_cli（仅 Windows 本机 CLI）</option>
      </select>
    </label>
    <label class="notify-hub-toggle" data-notify-hub-local-row>
      <span class="notify-hub-switch">
        <input type="checkbox" data-notify-hub-set="local_reuse">
        <span class="notify-hub-switch-track" aria-hidden="true"></span>
      </span>
      <span class="notify-hub-toggle-text">
        <span class="notify-hub-toggle-title">允许本地复用本机 notify-hub CLI</span>
        <span class="notify-hub-meta">仅 Windows；hub 不可达时回退</span>
      </span>
    </label>
    <label class="notify-hub-toggle">
      <span class="notify-hub-switch">
        <input type="checkbox" data-notify-hub-set="read_mac_client_config">
        <span class="notify-hub-switch-track" aria-hidden="true"></span>
      </span>
      <span class="notify-hub-toggle-text">
        <span class="notify-hub-toggle-title">在 macOS 上读取 notify-client.json 的 hub_url</span>
        <span class="notify-hub-meta">默认关；只取 hub_url</span>
      </span>
    </label>
  </details>
  <div class="notify-hub-savebar">
    <div class="notify-hub-savebar-info">
      <span class="notify-hub-dirty" data-notify-hub-dirty></span>
      <div class="notify-hub-notice" data-notify-hub-set-notice role="status" aria-live="polite"></div>
    </div>
    <div class="notify-hub-savebar-actions">
      <button type="button" class="notify-hub-btn" data-notify-hub-action="retry" hidden>重试读取</button>
      <button type="button" class="notify-hub-btn notify-hub-btn-primary" data-notify-hub-action="save" disabled>保存</button>
    </div>
  </div>
</div>`;
}

function bindSettingsPanel(el, ctx) {
  ensureStyle();
  const controller = new AbortController();
  const opts = { signal: controller.signal };
  const find = (selector) => (el && typeof el.querySelector === 'function' ? el.querySelector(selector) : null);
  const all = (selector) => (el && typeof el.querySelectorAll === 'function' ? Array.from(el.querySelectorAll(selector)) : []);
  const doc = (el && el.ownerDocument) || document;
  let loading = false;
  let saving = false;
  let loaded = false;

  const notice = (text, isError) => {
    const node = find('[data-notify-hub-set-notice]');
    if (!node) return;
    node.textContent = String(text || '');
    node.dataset.kind = isError ? 'error' : 'info';
  };

  const setDirty = (value) => {
    const node = find('[data-notify-hub-dirty]');
    if (node) node.textContent = value ? '有未保存修改' : '';
  };

  const syncButtons = () => {
    const saveBtn = find('[data-notify-hub-action="save"]');
    if (saveBtn) saveBtn.disabled = loading || saving || !loaded;
    const retryBtn = find('[data-notify-hub-action="retry"]');
    if (retryBtn) retryBtn.hidden = loading || saving || loaded;
  };

  const syncEventControls = () => {
    const enabledEl = find('[data-notify-hub-set="events.enabled"]');
    const on = Boolean(enabledEl && enabledEl.checked);
    all('[data-notify-hub-topic]').forEach((box) => { box.disabled = !on; });
    ['events.min_interval_sec', 'events.daily_max'].forEach((key) => {
      const input = find(`[data-notify-hub-set="${key}"]`);
      if (input) input.disabled = !on;
    });
  };

  const eventsEnabledEl = find('[data-notify-hub-set="events.enabled"]');
  if (eventsEnabledEl) {
    eventsEnabledEl.addEventListener('change', syncEventControls, opts);
    syncEventControls();
  }

  if (el && typeof el.addEventListener === 'function') {
    const markDirty = () => {
      if (loading || saving || controller.signal.aborted) return;
      setDirty(true);
    };
    el.addEventListener('change', markDirty, opts);
    el.addEventListener('input', markDirty, opts);
  }

  const sourceBox = (caller, kind) =>
    find(`[data-notify-hub-source][data-notify-hub-caller="${caller}"][data-notify-hub-kind="${kind}"]`);

  const buildDynamicSources = (sourcesList) => {
    const host = find('[data-notify-hub-dynamic-sources]');
    if (!host) return;
    while (host.firstChild) host.removeChild(host.firstChild);
    const list = Array.isArray(sourcesList) ? sourcesList : [];
    list.forEach((src) => {
      const caller = String((src && src.caller) || '');
      if (!caller || caller === 'agent-panel') return;
      const kinds = (src && src.kinds) || {};
      Object.keys(kinds).forEach((kind) => {
        const label = doc.createElement('label');
        label.className = 'notify-hub-toggle';
        const sw = doc.createElement('span');
        sw.className = 'notify-hub-switch';
        const box = doc.createElement('input');
        box.type = 'checkbox';
        box.setAttribute('data-notify-hub-source', '');
        box.setAttribute('data-notify-hub-caller', caller);
        box.setAttribute('data-notify-hub-kind', kind);
        const cfg = kinds[kind] || {};
        box.checked = cfg.enabled !== false;
        const track = doc.createElement('span');
        track.className = 'notify-hub-switch-track';
        track.setAttribute('aria-hidden', 'true');
        sw.appendChild(box);
        sw.appendChild(track);
        const text = doc.createElement('span');
        text.className = 'notify-hub-toggle-text';
        const title = doc.createElement('span');
        title.className = 'notify-hub-toggle-title';
        title.textContent = `其他来源：${caller} · ${KIND_LABELS[kind] || kind}`;
        const meta = doc.createElement('span');
        meta.className = 'notify-hub-meta';
        meta.textContent = String((src && src.source) || '');
        text.appendChild(title);
        text.appendChild(meta);
        label.appendChild(sw);
        label.appendChild(text);
        host.appendChild(label);
      });
    });
  };

  const load = async (silent) => {
    if (controller.signal.aborted) return;
    loading = true;
    syncButtons();
    if (!silent) notice('正在读取配置…', false);
    try {
      const body = await ctx.api(`${BASE}/state`);
      if (controller.signal.aborted) return;
      const data = (body && body.data) || {};
      const cfg = data.config || {};
      const events = cfg.events || {};
      const topics = events.topics || {};
      const sources = cfg.sources || {};
      const getValue = (key) => {
        const node = find(`[data-notify-hub-set="${key}"]`);
        return node ? node.value : '';
      };
      const setValue = (key, value) => {
        const node = find(`[data-notify-hub-set="${key}"]`);
        if (node) node.value = value == null ? '' : String(value);
      };
      const setChecked = (key, value) => {
        const node = find(`[data-notify-hub-set="${key}"]`);
        if (node) node.checked = value === true;
      };
      setValue('hub_url', cfg.hub_url || '');
      setValue('transport_pref', cfg.transport_pref || 'auto');
      setChecked('local_reuse', cfg.local_reuse === true);
      setChecked('read_mac_client_config', cfg.read_mac_client_config === true);
      setChecked('router_semantics', cfg.router_semantics === true);
      setChecked('events.enabled', events.enabled === true);
      setValue('events.min_interval_sec', events.min_interval_sec ?? 10);
      setValue('events.daily_max', events.daily_max ?? 20);
      all('[data-notify-hub-topic]').forEach((box) => {
        box.checked = topics[box.getAttribute('data-notify-hub-topic')] === true;
      });
      const panelSources = sources['agent-panel'] || {};
      const askBox = sourceBox('agent-panel', 'ask');
      if (askBox) askBox.checked = (panelSources.ask || {}).enabled !== false;
      const doneBox = sourceBox('agent-panel', 'task_done');
      if (doneBox) doneBox.checked = (panelSources.task_done || {}).enabled !== false;

      const knownSources = (data.broker && Array.isArray(data.broker.sources)) ? data.broker.sources : [];
      buildDynamicSources(knownSources);
      knownSources.forEach((src) => {
        const caller = String((src && src.caller) || '');
        if (!caller || caller === 'agent-panel') return;
        const callerCfg = sources[caller] || {};
        Object.keys((src && src.kinds) || {}).forEach((kind) => {
          const explicit = callerCfg[kind];
          if (explicit && typeof explicit.enabled === 'boolean') {
            const box = sourceBox(caller, kind);
            if (box) box.checked = explicit.enabled;
          }
        });
      });

      const localRow = find('[data-notify-hub-local-row]');
      if (localRow) localRow.hidden = data.platform !== 'windows';
      syncEventControls();
      loaded = true;
      setDirty(false);
      if (!silent) {
        const noticeNode = find('[data-notify-hub-set-notice]');
        if (noticeNode && noticeNode.textContent === '正在读取配置…') notice('', false);
      }
    } catch (error) {
      if (controller.signal.aborted) return;
      loaded = false;
      notice(`配置读取失败：${error && error.message ? error.message : error}`, true);
    } finally {
      if (!controller.signal.aborted) {
        loading = false;
        syncButtons();
      }
    }
  };

  const collectSources = () => {
    const patch = {};
    all('[data-notify-hub-source]').forEach((box) => {
      const caller = box.getAttribute('data-notify-hub-caller');
      const kind = box.getAttribute('data-notify-hub-kind');
      if (!caller || !kind) return;
      if (!patch[caller]) patch[caller] = {};
      patch[caller][kind] = { enabled: Boolean(box.checked) };
    });
    return patch;
  };

  const retryBtn = find('[data-notify-hub-action="retry"]');
  if (retryBtn) {
    retryBtn.addEventListener('click', () => {
      load(false);
    }, opts);
  }

  const saveBtn = find('[data-notify-hub-action="save"]');
  if (saveBtn) {
    saveBtn.addEventListener('click', async () => {
      if (saving || loading || controller.signal.aborted) return;
      const topicPatch = {};
      all('[data-notify-hub-topic]').forEach((box) => {
        topicPatch[box.getAttribute('data-notify-hub-topic')] = Boolean(box.checked);
      });
      const parseOr = (key, fallback) => {
        const input = find(`[data-notify-hub-set="${key}"]`);
        if (!input) return fallback;
        const parsed = Number.parseInt(String(input.value), 10);
        return Number.isFinite(parsed) ? parsed : fallback;
      };
      const getValue = (key) => {
        const node = find(`[data-notify-hub-set="${key}"]`);
        return node ? node.value : '';
      };
      const isChecked = (key) => {
        const node = find(`[data-notify-hub-set="${key}"]`);
        return Boolean(node && node.checked);
      };
      const payload = {
        hub_url: String(getValue('hub_url') || ''),
        transport_pref: String(getValue('transport_pref') || 'auto'),
        local_reuse: isChecked('local_reuse'),
        read_mac_client_config: isChecked('read_mac_client_config'),
        router_semantics: isChecked('router_semantics'),
        events: {
          enabled: isChecked('events.enabled'),
          topics: topicPatch,
          min_interval_sec: parseOr('events.min_interval_sec', 10),
          daily_max: parseOr('events.daily_max', 20),
        },
        sources: collectSources(),
      };
      saving = true;
      saveBtn.textContent = '保存中…';
      saveBtn.setAttribute('aria-busy', 'true');
      syncButtons();
      try {
        await ctx.api(`${BASE}/config`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        });
        if (controller.signal.aborted) return;
        notice('已保存通知设置', false);
        setDirty(false);
        saving = false;
        saveBtn.textContent = '保存';
        saveBtn.removeAttribute('aria-busy');
        await load(true);
      } catch (error) {
        if (controller.signal.aborted) return;
        const code = error && error.body && error.body.error && error.body.error.code;
        notice(`保存失败${code ? `（${code}）` : ''}：${error && error.message ? error.message : error}`, true);
        saving = false;
        saveBtn.textContent = '保存';
        saveBtn.removeAttribute('aria-busy');
        syncButtons();
      }
    }, opts);
  }

  syncButtons();
  load(false);
  return () => {
    controller.abort();
  };
}

/* ---------------- 注册（入口顶层，带插件来源上下文） ---------------- */
registerSlot({
  id: SLOT_ID,
  host: SLOT_HOST,
  render: renderStatusbar,
  mounted: bindStatusbarControls,
});

registerSettingsPanel({
  id: SETTINGS_PANEL_ID,
  title: '通知设置',
  order: 10,
  render: renderSettingsPanel,
  mounted: bindSettingsPanel,
});

/* 宿主 UI 事件：窗口 / 视图变化时若弹层已关闭或页面隐藏，立刻清理轮询定时器。 */
subscribeUiEvents((event) => {
  if (!event || !event.kind) return;
  if (event.kind === 'window.changed' || event.kind === 'view.changed') {
    if (!isPanelActive()) stopPolling();
  }
});

if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopPolling();
    } else if (isPanelActive()) {
      startPolling();
    }
  });
}

export { PLUGIN_ID, SLOT_ID, SETTINGS_PANEL_ID, POLL_MS, HISTORY_LIMIT, TOPICS };
