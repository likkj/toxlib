/* notify-hub 插件前端入口（b-1261，1.1.0）。
 *
 * 通过宿主 /plugin_api.mjs 公开接口接线（不直连 notify-hub 端口、不拼外部 URL）：
 *   - registerRightPanelTab：右栏「通知」页签（id 'notify-hub'，order 3）——只读展示
 *     最近 5 条本地历史与时间戳（加载中 / 暂无通知 / 读取失败三态）；激活且可见时
 *     5s 轮询，隐藏或切走页签不轮询并清理定时器；无发送表单 / 测试提醒入口；
 *   - registerSettingsPanel：设置左栏「核心插件」→ 通知中心（notify-hub）设置面板（id 'notify-hub.settings'）——
 *     通知来源开关（旁边说明关闭方式）、router 语义开关、可折叠的事件自动通知与连接配置；
 *   - 全部请求走同源 /api/plugins/notify-hub/* 后端代理，只用 createElement /
 *     textContent 渲染，不注入原始 HTML、不用浏览器持久存储、不写静态 DOM id。
 */

import {
  api,
  getUiState,
  registerRightPanelTab,
  registerSettingsPanel,
  subscribeUiEvents,
} from '/plugin_api.mjs';

const PLUGIN_ID = 'notify-hub';
const TAB_ID = 'notify-hub';
const SETTINGS_PANEL_ID = 'notify-hub.settings';
const BASE = '/api/plugins/notify-hub';
const POLL_MS = 5000;
const HISTORY_LIMIT = 5;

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
  historyStatus: 'loading',
  historyError: '',
  messages: [],
  historySeq: 0,
  pollTimer: null,
  tabAbort: null,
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

function tabRoot() {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return null;
  const scoped = document.querySelector('[data-right-view="notify-hub"] [data-notify-hub-root]');
  return scoped || document.querySelector('[data-notify-hub-root]');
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

/* 设置面板与右栏页签共用插件样式：模块加载即注入（幂等），不依赖先访问右栏「通知」页签。 */
ensureStyle();

/* ---------------- 右栏「通知」页签：只读最近 5 条历史 ---------------- */
function renderTab() {
  return `<div class="notify-hub-panel" data-notify-hub-root>
  <section class="notify-hub-card" aria-label="最近通知">
    <div class="notify-hub-row notify-hub-row-between">
      <h4 class="notify-hub-title">最近通知</h4>
      <button type="button" class="notify-hub-btn" data-notify-hub-action="refresh">刷新</button>
    </div>
    <div class="notify-hub-meta" data-notify-hub-summary>最近 ${HISTORY_LIMIT} 条本地通知（含时间戳）</div>
    <ul class="notify-hub-messages" data-notify-hub-list role="list" aria-live="polite"></ul>
  </section>
  <div class="notify-hub-meta" data-notify-hub-hint>通知来源与关闭方式：设置 → 左侧栏「核心插件」→ 通知中心（notify-hub）（来源开关旁可关闭）。</div>
</div>`;
}

function isPanelActive() {
  if (typeof document !== 'undefined' && document.hidden) return false;
  try {
    const snapshot = getUiState();
    const layout = (snapshot && snapshot.layout) || {};
    return Boolean(layout.rightPanelOpen) && layout.rightPanelTab === TAB_ID;
  } catch (_) {
    return false;
  }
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

function renderMessage(doc, msg) {
  const item = doc.createElement('li');
  item.className = 'notify-hub-msg';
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
  meta.textContent = `${source} · ${formatTime(msg.ts, msg.created_at)} · ${status}`;
  item.appendChild(head);
  item.appendChild(body);
  item.appendChild(meta);
  return item;
}

function paintHistory() {
  const root = tabRoot();
  if (!root) return;
  const list = root.querySelector('[data-notify-hub-list]');
  if (!list) return;
  const doc = list.ownerDocument || document;
  while (list.firstChild) list.removeChild(list.firstChild);
  const appendState = (text, extraClass) => {
    const item = doc.createElement('li');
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
  ui.messages.forEach((msg) => {
    list.appendChild(renderMessage(doc, msg));
  });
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

function bindTabControls() {
  if (ui.tabAbort) ui.tabAbort.abort();
  const controller = new AbortController();
  ui.tabAbort = controller;
  const root = tabRoot();
  if (!root) return;
  const refreshBtn = root.querySelector('[data-notify-hub-action="refresh"]');
  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => refreshHistory(true), {
      signal: controller.signal,
    });
  }
}

function activateTab() {
  ensureStyle();
  bindTabControls();
  refreshHistory(true);
  startPolling();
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
registerRightPanelTab({
  id: TAB_ID,
  label: '通知',
  order: 3,
  render: renderTab,
  onActivate: activateTab,
});

registerSettingsPanel({
  id: SETTINGS_PANEL_ID,
  title: '通知设置',
  order: 10,
  render: renderSettingsPanel,
  mounted: bindSettingsPanel,
});

/* 宿主 UI 事件：窗口 / 视图变化时若右栏已切走或关闭，立刻清理轮询定时器。 */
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

export { PLUGIN_ID, TAB_ID, SETTINGS_PANEL_ID, POLL_MS, HISTORY_LIMIT, TOPICS };
