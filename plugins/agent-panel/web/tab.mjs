/* agent-panel 右栏「Agent」页签（1.6.0 / b-1244）。
 *
 * 宿主右栏 render(ctx) 不含 api，因此这里用 plugin.mjs configureTab({ api, getUiState })
 * 注入的 api / getUiState（均来自 /plugin_api.mjs），全部请求只走同源
 * `/api/plugins/agent-panel/*`。
 *
 * 生命周期：
 *   - onActivate：ensureStyle → 绑定新 AbortController → 读取 state → 订阅 events SSE；
 *   - 离开页签 / 切换项目 / 切换 provider：停止会话（POST session/stop）、关闭 SSE、
 *     清掉重试与检查定时器；
 *   - 所有动态文本经 textContent / escapeHtml 写入，不使用 innerHTML。
 */

import {
  BASE,
  PERMISSION_MODES,
  PLUGIN_ID,
  PROVIDERS,
  PROVIDER_LABELS,
  TAB_ID,
  buildApprovalReply,
  buildMessagePayload,
  buildStartPayload,
  defaultPermissionFor,
  effectiveEfforts,
  escapeHtml,
  formatError,
  lifecycleAction,
  modelEnablementWarning,
  modelOptionsFor,
  providerSettingsOf,
  providerSwitchNeedsStop,
} from './shared.mjs';

import {
  appendNotice,
  appendUserMessage,
  applyNormalizedEvent,
  applySnapshot,
  collectQuestionDraft,
  createTurnState,
  prependHistoryEvents,
  questionAnswersFromForm,
  renderEventItems,
  resetTurnState,
} from './events.mjs';

import {
  clampLinkedContext,
  deriveLinkedContext,
  linkedContextSummary,
  parseSlashCommand,
} from './context.mjs';

const JSON_HEADERS = { 'Content-Type': 'application/json' };
const CHECK_INTERVAL_MS = 1500;
const SSE_RETRY_MS = 1200;
export const EVENT_TYPES = [
  'snapshot',
  'session_state',
  'text_delta',
  'thinking_delta',
  'tool_started',
  'tool_input',
  'tool_completed',
  'approval_request',
  'question_request',
  'plan_request',
  'plan_delta',
  'plan_resolved',
  'user_message',
  'turn_completed',
  'error',
  'approval_resolved',
  'question_resolved',
  'context',
  'compact_boundary',
  'compact_failed',
];

let hostApi = null;
let readUiState = null;

export function configureTab({ api, getUiState }) {
  hostApi = api;
  readUiState = getUiState;
}

const ui = {
  stateData: null,
  stateError: '',
  loading: false,
  loadSeq: 0,
  provider: '',
  selections: {},
  touched: {},
  models: [],
  sessionId: '',
  session: null,
  status: '',
  turn: createTurnState(),
  notice: '',
  noticeError: false,
  busy: false,
  starting: false,
  startGen: 0,
  startCancelReason: '',
  startProject: '',
  startProvider: '',
  stopping: false,
  questionDrafts: {},
  sending: false,
  abort: null,
  sse: null,
  sseSessionId: '',
  sseRetryTimer: null,
  checkTimer: null,
  lastProject: null,
  linkedContextMode: 'auto',
  linkedContext: null,
  seenTabIds: new Set(),
  lastActiveTabId: '',
  contextUsage: null,
  contextDetail: 'summary',
  contextLoading: false,
  contextError: '',
  contextSeq: 0,
  contextPanelOpen: false,
  historyLoading: false,
  historyNextBefore: null,
  historyExhausted: false,
  historyStatus: '',
  pendingEchoes: [],
  planFeedback: {},
};

function uiState() {
  if (!Array.isArray(ui.pendingEchoes)) ui.pendingEchoes = [];
  if (!ui.planFeedback || typeof ui.planFeedback !== 'object') ui.planFeedback = {};
  if (!(ui.seenTabIds instanceof Set)) ui.seenTabIds = new Set();
  return ui;
}

function currentProject() {
  try {
    const snapshot = readUiState ? readUiState() : null;
    const value = snapshot && snapshot.project;
    return value ? String(value) : '';
  } catch (_) {
    return '';
  }
}

function panelActive() {
  if (typeof document !== 'undefined' && document.hidden) return false;
  try {
    const snapshot = readUiState ? readUiState() : null;
    const layout = (snapshot && snapshot.layout) || {};
    return Boolean(layout.rightPanelOpen) && layout.rightPanelTab === TAB_ID;
  } catch (_) {
    return false;
  }
}

function findTabRoot() {
  if (typeof document === 'undefined' || !document.querySelector) return null;
  return document.querySelector(`[data-right-view="${TAB_ID}"] [data-ap-root]`)
    || document.querySelector('[data-ap-root]');
}

/* ---------------- 上下文关联（chip / 锁定 / 重取） ---------------- */

function readSnapshot() {
  try {
    const snapshot = readUiState ? readUiState() : null;
    return snapshot && typeof snapshot === 'object' ? snapshot : null;
  } catch (_) {
    return null;
  }
}

function activeTabIdFrom(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return '';
  if (snapshot.activeTabId) return String(snapshot.activeTabId);
  if (snapshot.activeTab && typeof snapshot.activeTab === 'object' && snapshot.activeTab.id) {
    return String(snapshot.activeTab.id);
  }
  return '';
}

function snapshotHasMainTab(snapshot) {
  if (!snapshot) return false;
  if (snapshot.activeTab && typeof snapshot.activeTab === 'object') return true;
  return Boolean(activeTabIdFrom(snapshot));
}

function deriveChipContext() {
  const snapshot = readSnapshot();
  if (!snapshot) return { snapshot: null, context: null };
  return { snapshot, context: clampLinkedContext(deriveLinkedContext(snapshot)) };
}

function refreshLinkedContextFromHost() {
  const state = uiState();
  if (state.linkedContextMode === 'locked') return;
  const snapshot = readSnapshot();
  if (!snapshot || !snapshot.project) {
    state.linkedContext = null;
    state.lastActiveTabId = '';
    return;
  }
  const project = String(snapshot.project || '');
  if (!project) {
    state.linkedContext = null;
    return;
  }
  const activeTabId = activeTabIdFrom(snapshot);
  if (!snapshotHasMainTab(snapshot)) {
    if (state.linkedContextMode === 'auto') state.linkedContext = null;
    return;
  }
  if (activeTabId) {
    const isNewTab = !state.seenTabIds.has(activeTabId);
    if (isNewTab) {
      state.seenTabIds.add(activeTabId);
      state.lastActiveTabId = activeTabId;
      if (state.linkedContextMode === 'explicit') state.linkedContextMode = 'auto';
    }
  }
  if (state.linkedContextMode === 'auto') {
    state.linkedContext = clampLinkedContext(deriveLinkedContext(snapshot));
  } else {
    state.linkedContext = null;
  }
}

function resetLinkedContextAuto(options = {}) {
  const state = uiState();
  state.linkedContextMode = 'auto';
  state.linkedContext = null;
  if (options.clearSeen) state.seenTabIds = new Set();
  state.lastActiveTabId = '';
  refreshLinkedContextFromHost();
}

function lockLinkedContext(context) {
  const state = uiState();
  state.linkedContextMode = 'locked';
  state.linkedContext = context && typeof context === 'object'
    ? clampLinkedContext(context)
    : null;
}

function clearLinkedContext() {
  const state = uiState();
  if (state.linkedContextMode === 'locked') return;
  state.linkedContextMode = 'explicit';
  state.linkedContext = null;
  setNotice('已取消自动关联界面上下文（后续事件不再自动重挂）。', false);
  paint();
}

function capabilityEnabled(name) {
  const state = uiState();
  const fromTurn = state.turn && state.turn.capabilities && typeof state.turn.capabilities === 'object'
    ? state.turn.capabilities
    : {};
  const fromSession = state.session && state.session.capabilities
    && typeof state.session.capabilities === 'object'
    ? state.session.capabilities
    : {};
  let value;
  if (Object.prototype.hasOwnProperty.call(fromTurn, name)) value = fromTurn[name];
  else if (Object.prototype.hasOwnProperty.call(fromSession, name)) value = fromSession[name];
  return value !== false;
}

function clearSessionScopedState(options = {}) {
  const state = uiState();
  state.sessionId = '';
  state.session = null;
  state.models = [];
  state.status = '';
  if (!options.keepTurn) resetTurnState(state.turn);
  clearQuestionDrafts();
  state.contextUsage = null;
  state.contextError = '';
  state.contextLoading = false;
  state.contextSeq += 1;
  state.contextDetail = 'summary';
  state.contextPanelOpen = false;
  state.historyLoading = false;
  state.historyNextBefore = null;
  state.historyExhausted = false;
  state.historyStatus = '';
  state.pendingEchoes = [];
  state.planFeedback = {};
}

function resetAfterSessionEnd() {
  clearSessionScopedState();
  resetLinkedContextAuto();
}

function ensureStyle() {
  if (typeof document === 'undefined' || !document.head) return;
  if (document.querySelector('link[data-agent-panel-css]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = `/plugins/${PLUGIN_ID}/web/style.css`;
  link.dataset.agentPanelCss = '';
  document.head.appendChild(link);
}

function setNotice(text, isError) {
  ui.notice = String(text || '');
  ui.noticeError = Boolean(isError);
  const root = findTabRoot();
  const node = root ? root.querySelector('[data-ap-notice]') : null;
  if (node) {
    node.textContent = ui.notice;
    node.dataset.kind = ui.noticeError ? 'error' : 'info';
  }
}

function currentSettings() {
  return (ui.stateData && ui.stateData.settings) || {};
}

function clearQuestionDrafts() {
  ui.questionDrafts = {};
}

function currentEnv() {
  return (ui.stateData && ui.stateData.env) || {};
}

function selectionFor(provider) {
  const cfg = providerSettingsOf(currentSettings(), provider);
  if (!ui.selections[provider]) {
    const model = String(cfg.defaultModel || '');
    const effortMap = cfg.effortByModel && typeof cfg.effortByModel === 'object' ? cfg.effortByModel : {};
    ui.selections[provider] = {
      model,
      effort: model ? String(effortMap[model] || '') : '',
      permissionMode: String(cfg.permissionMode || defaultPermissionFor(provider)),
    };
  }
  return ui.selections[provider];
}

function syncSelectionsFromSettings() {
  PROVIDERS.forEach((provider) => {
    if (!ui.touched[provider]) delete ui.selections[provider];
  });
}

/* ---------------- 渲染骨架 / 下拉填充 ---------------- */

export function renderTab() {
  const providerOptions = PROVIDERS
    .map((provider) => `<option value="${escapeHtml(provider)}">${escapeHtml(PROVIDER_LABELS[provider])}</option>`)
    .join('');
  return `<div class="agent-panel-root" data-ap-root>
  <section class="agent-panel-card" aria-label="会话控制">
    <div class="agent-panel-row agent-panel-row-between">
      <h4 class="agent-panel-title">Agent</h4>
      <button type="button" class="agent-panel-btn" data-ap-action="refresh-state">刷新状态</button>
    </div>
    <div class="agent-panel-meta" data-ap-project></div>
    <div class="agent-panel-meta" data-ap-env></div>
    <div class="agent-panel-warn" data-ap-unconfigured hidden></div>
    <div class="agent-panel-warn agent-panel-model-warning" data-ap-model-warning hidden></div>
    <div class="agent-panel-row">
      <label class="agent-panel-field">Provider
        <select class="agent-panel-input" data-ap-provider>${providerOptions}</select>
      </label>
      <label class="agent-panel-field">模型
        <select class="agent-panel-input" data-ap-model></select>
      </label>
    </div>
    <div class="agent-panel-row">
      <label class="agent-panel-field">推理强度
        <select class="agent-panel-input" data-ap-effort></select>
      </label>
      <label class="agent-panel-field">权限模式
        <select class="agent-panel-input" data-ap-permission></select>
      </label>
    </div>
    <div class="agent-panel-row">
      <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-action="start">开始会话</button>
      <button type="button" class="agent-panel-btn agent-panel-btn-danger" data-ap-action="stop" disabled>停止会话</button>
      <span class="agent-panel-badge" data-ap-status data-state="idle">未开始</span>
    </div>
  </section>
  <section class="agent-panel-card agent-panel-sessions" data-ap-sessions aria-label="历史会话">
    <div class="agent-panel-row agent-panel-row-between">
      <h4 class="agent-panel-title">历史会话（<span class="agent-panel-meta" data-ap-session-count>0</span>）</h4>
    </div>
    <div class="agent-panel-sessions-list" data-ap-sessions-list></div>
  </section>
  <details class="agent-panel-card agent-panel-context" data-ap-context-panel>
    <summary class="agent-panel-context-head">
      <span class="agent-panel-card-title">上下文用量</span>
      <span class="agent-panel-meta" data-ap-context-metric>—</span>
    </summary>
    <div class="agent-panel-context-body">
      <div class="agent-panel-row">
        <button type="button" class="agent-panel-btn" data-ap-action="context-refresh" data-ap-context-detail="summary">刷新（summary）</button>
        <button type="button" class="agent-panel-btn" data-ap-action="context-refresh" data-ap-context-detail="full">刷新（full）</button>
      </div>
      <div class="agent-panel-context-content" data-ap-context-content></div>
    </div>
  </details>
  <section class="agent-panel-events" data-ap-events aria-live="polite" aria-label="事件流"></section>
  <div class="agent-panel-row agent-panel-history-bar">
    <button type="button" class="agent-panel-btn" data-ap-action="history-earlier" disabled>加载更早历史</button>
    <span class="agent-panel-meta" data-ap-history-status></span>
  </div>
  <section class="agent-panel-card" aria-label="消息输入">
    <div class="agent-panel-chip" data-ap-chip data-ap-mode="auto" hidden></div>
    <label class="agent-panel-field">消息
      <textarea class="agent-panel-input agent-panel-textarea" data-ap-input rows="3" placeholder="输入消息：Ctrl/⌘+Enter 发送，Enter 换行"></textarea>
    </label>
    <div class="agent-panel-row">
      <label class="agent-panel-field">发送方式
        <select class="agent-panel-input" data-ap-mode>
          <option value="queue">queue（排队）</option>
          <option value="steer">steer（插话 / 引导）</option>
        </select>
      </label>
      <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-action="send" disabled>发送</button>
      <button type="button" class="agent-panel-btn" data-ap-action="steer" disabled>Steer 插话</button>
    </div>
    <div class="agent-panel-notice" data-ap-notice role="status" aria-live="polite"></div>
  </section>
</div>`;
}

function fillSelect(select, options, value) {
  if (!select) return;
  const doc = select.ownerDocument || document;
  while (select.firstChild) select.removeChild(select.firstChild);
  const list = Array.isArray(options) ? options.slice() : [];
  const current = String(value == null ? '' : value);
  if (!list.some((opt) => String(opt.value) === current)) {
    list.push({ value: current, label: current || '（默认）' });
  }
  list.forEach((opt) => {
    const node = doc.createElement('option');
    node.value = String(opt.value);
    node.textContent = String(opt.label);
    select.appendChild(node);
  });
  select.value = current;
}

function envSummaryText() {
  if (!ui.stateData) {
    return ui.stateError ? `状态读取失败：${ui.stateError}` : '正在读取环境状态…';
  }
  const env = currentEnv();
  const node = env.node || {};
  const npm = env.npm || {};
  const clis = Array.isArray(env.clis) ? env.clis : [];
  const nodePart = `Node ${node.found ? node.version : '未检测到'}${node.found && !node.satisfies_dsh ? '（不满足 dsh 引擎要求）' : ''}`;
  const npmPart = `npm ${npm.found ? npm.version : '未检测到'}`;
  const cliPart = clis
    .map((item) => `${item.id} ${item.found ? item.version : '未检测到'}${item.id === 'dsh' && item.found && !item.pinned_ok ? '（版本非固定 pin）' : ''}`)
    .join(' · ');
  return `${nodePart} · ${npmPart} · ${cliPart}`;
}

function unconfiguredHint(provider) {
  if (!ui.stateData) return '';
  const cfg = providerSettingsOf(currentSettings(), provider);
  const env = currentEnv();
  const hints = [];
  if (cfg.enabled === false) {
    hints.push(`${PROVIDER_LABELS[provider]} 已在设置中停用。`);
  }
  const clis = Array.isArray(env.clis) ? env.clis : [];
  const cli = clis.find((item) => item && item.id === provider) || {};
  if (!cli.found) {
    hints.push(`未检测到 ${PROVIDER_LABELS[provider]} CLI：可在 设置 → 左侧栏「第三方插件」→ Agent 面板（Claude / Codex / dsh）→ ${PROVIDER_LABELS[provider]} 填写 CLI 路径，或到「安装与依赖」安装。`);
  } else if (provider === 'dsh' && !cli.pinned_ok) {
    hints.push(`dsh 版本 ${cli.version || '未知'} 不是固定 pin 0.3.0-rc.4，请到「安装与依赖」安装固定版本。`);
  }
  if (provider === 'dsh') {
    const node = env.node || {};
    if (!node.satisfies_dsh) {
      hints.push(`Node ${node.version || '未安装'} 不满足 dsh 引擎要求 ${node.engine_required || '^24.22.3 || >=26.13.1'}。`);
    }
  }
  return hints.join(' ');
}

/* ---------------- 渲染：chip / 上下文面板 / 会话列表 / 历史 ---------------- */

function makeNode(doc, tag, className, text) {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clearNode(node) {
  if (!node) return;
  while (node.firstChild) node.removeChild(node.firstChild);
}

function paintLinkedContextChip(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const chip = root.querySelector('[data-ap-chip]');
  if (!chip) return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  const snapshot = readSnapshot();
  const project = snapshot && snapshot.project ? String(snapshot.project) : '';
  const viewId = snapshot && snapshot.view && typeof snapshot.view === 'object'
    ? String(snapshot.view.id || '') : String((snapshot && snapshot.activeView) || '');
  const hasMainTab = snapshotHasMainTab(snapshot);
  const baseHidden = !project || viewId === 'welcome' || viewId === 'empty' || !hasMainTab;
  const mode = ui.linkedContextMode;
  const context = ui.linkedContext && typeof ui.linkedContext === 'object' ? ui.linkedContext : null;
  let hidden = baseHidden;
  let summaryText = '';
  let badgeText = '';
  let showClear = false;
  if (mode === 'locked') {
    if (!context) {
      hidden = true;
    } else {
      summaryText = `界面上下文（已锁定）：${linkedContextSummary(context)}`;
      badgeText = '已锁定';
    }
  } else if (mode === 'explicit') {
    if (!baseHidden) {
      summaryText = '未关联界面上下文';
      badgeText = '已取消自动关联';
    }
  } else if (context) {
    summaryText = `界面上下文：${linkedContextSummary(context)}`;
    badgeText = '自动关联';
    showClear = true;
  } else {
    hidden = true;
  }
  const sig = JSON.stringify([hidden, summaryText, badgeText, showClear, mode]);
  if (chip.__apChipSig === sig) return;
  chip.__apChipSig = sig;
  chip.hidden = hidden;
  chip.dataset.apMode = mode;
  chip.dataset.apState = context ? 'linked' : 'empty';
  if (!doc) return;
  clearNode(chip);
  if (hidden) return;
  chip.appendChild(makeNode(doc, 'span', 'agent-panel-chip-text', summaryText));
  if (badgeText) chip.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-chip-badge', badgeText));
  if (showClear) {
    const clearBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-chip-clear', '×');
    clearBtn.type = 'button';
    clearBtn.dataset.apChipClear = '';
    clearBtn.setAttribute('aria-label', '取消自动关联上下文');
    chip.appendChild(clearBtn);
  }
}

function renderContextContent(doc, content, usage) {
  clearNode(content);
  if (!doc || !usage || typeof usage !== 'object') return;
  const appendKv = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    const row = makeNode(doc, 'div', 'agent-panel-kv');
    row.appendChild(makeNode(doc, 'span', 'agent-panel-kv-label', label));
    row.appendChild(makeNode(doc, 'span', 'agent-panel-kv-value', String(value)));
    content.appendChild(row);
  };
  const appendList = (title, lines) => {
    if (!Array.isArray(lines) || !lines.length) return;
    content.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', title));
    const box = makeNode(doc, 'div', 'agent-panel-context-list');
    lines.forEach((line) => box.appendChild(makeNode(doc, 'div', 'agent-panel-context-item', line)));
    content.appendChild(box);
  };
  const appendNotes = () => {
    if (!Array.isArray(usage.notes) || !usage.notes.length) return;
    const box = makeNode(doc, 'div', 'agent-panel-context-notes');
    usage.notes.forEach((note) => box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', String(note))));
    content.appendChild(box);
  };
  if (usage.available === false) {
    content.appendChild(makeNode(
      doc, 'div', 'agent-panel-warn agent-panel-context-unavailable',
      '当前拿不到可靠用量（不显示伪造的 0%）。',
    ));
    appendKv('来源', usage.source);
    appendKv('模型', usage.model);
    appendNotes();
    return;
  }
  appendKv('模型', usage.model);
  const tokensText = (typeof usage.usedTokens === 'number' || typeof usage.maxTokens === 'number')
    ? `${typeof usage.usedTokens === 'number' ? usage.usedTokens : '?'} / ${typeof usage.maxTokens === 'number' ? usage.maxTokens : '?'} tokens`
    : '';
  appendKv('已用 / 上限', tokensText);
  if (typeof usage.percentage === 'number') {
    appendKv('百分比', `${usage.percentage}%${usage.exact === false ? '（估算/近似）' : '（精确）'}`);
  } else {
    appendKv('百分比', usage.exact === false ? '不可得（估算口径）' : '不可得');
  }
  if (typeof usage.freeTokens === 'number') appendKv('剩余', `${usage.freeTokens} tokens`);
  appendKv('精确度', usage.exact === true ? 'exact=true（精确）' : 'exact=false（估算/近似）');
  appendKv('来源', usage.source);
  const categories = Array.isArray(usage.categories) ? usage.categories : [];
  appendList('分类', categories.map((cat) => {
    const c = cat && typeof cat === 'object' ? cat : {};
    const bits = [String(c.name || '未命名'), `${c.tokens == null ? '?' : c.tokens} tokens`];
    if (typeof c.percent === 'number') bits.push(`${c.percent}%`);
    if (c.approx) bits.push('估算');
    if (c.isDeferred) bits.push('deferred');
    return bits.join(' · ');
  }));
  const memoryFiles = Array.isArray(usage.memoryFiles) ? usage.memoryFiles : [];
  appendList('Memory files', memoryFiles.map((item) => {
    const m = item && typeof item === 'object' ? item : {};
    return `${String(m.path || '')} · ${String(m.type || '')} · ${m.tokens == null ? '?' : m.tokens} tokens`;
  }));
  const agents = Array.isArray(usage.agents) ? usage.agents : [];
  appendList('Agents', agents.map((item) => {
    const a = item && typeof item === 'object' ? item : {};
    return `${String(a.agentType || '')} · ${String(a.source || '')} · ${a.tokens == null ? '?' : a.tokens} tokens`;
  }));
  if (usage.truncated) content.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '列表已截断（truncated=true）'));
  appendNotes();
}

function bindContextPanelToggle(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const panel = root.querySelector('[data-ap-context-panel]');
  if (!panel || typeof panel.addEventListener !== 'function') return;
  if (panel.__apContextToggleBound) return;
  panel.__apContextToggleBound = true;
  // b-1290 F3：跟随用户展开/收起 <details>，重绘不再把已收起的面板强制展开
  panel.addEventListener('toggle', (event) => {
    const target = (event && event.target) || panel;
    ui.contextPanelOpen = Boolean(target && target.open);
  });
}

function paintContextPanel(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const panel = root.querySelector('[data-ap-context-panel]');
  if (!panel) return;
  bindContextPanelToggle(root);
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (ui.contextPanelOpen && !panel.open) panel.open = true;
  const metricEl = root.querySelector('[data-ap-context-metric]');
  const content = root.querySelector('[data-ap-context-content]');
  const hasSession = Boolean(ui.sessionId);
  const contextCap = capabilityEnabled('context');
  let metricText = '—';
  let message = '';
  let state = 'idle';
  if (!hasSession) {
    message = '未开始会话，暂无上下文用量。';
    state = 'no-session';
  } else if (!contextCap) {
    metricText = '不支持';
    message = '当前 provider 未声明 context 能力，无法读取上下文用量。';
    state = 'unsupported';
  } else if (ui.contextError) {
    metricText = '读取失败';
    message = `上下文用量读取失败：${ui.contextError}`;
    state = 'error';
  } else if (ui.contextUsage && typeof ui.contextUsage === 'object') {
    const usage = ui.contextUsage;
    state = 'usage';
    if (usage.available === false) {
      metricText = '不可用';
    } else if (typeof usage.percentage === 'number') {
      metricText = `${usage.percentage}%${usage.exact === false ? '（估算）' : ''}`;
    } else if (typeof usage.usedTokens === 'number') {
      metricText = '已用（无百分比）';
    } else {
      metricText = '可用';
    }
  } else if (ui.contextLoading) {
    metricText = '读取中…';
    message = '正在读取上下文用量…';
    state = 'loading';
  } else {
    message = '点击「刷新」读取上下文用量（summary / full）。';
    state = 'empty';
  }
  if (metricEl) metricEl.textContent = metricText;
  if (content && doc) {
    const sig = JSON.stringify([state, message, ui.contextDetail, ui.contextError, ui.contextLoading, ui.contextUsage]);
    if (content.__apContextSig !== sig) {
      content.__apContextSig = sig;
      content.dataset.apState = state;
      if (state === 'usage') {
        renderContextContent(doc, content, ui.contextUsage);
      } else {
        clearNode(content);
        content.appendChild(makeNode(
          doc, 'div',
          state === 'error' ? 'agent-panel-error' : 'agent-panel-meta',
          message,
        ));
      }
    }
  }
  if (typeof root.querySelectorAll === 'function') {
    const disabled = !hasSession || !contextCap || ui.contextLoading;
    const buttons = root.querySelectorAll('[data-ap-action="context-refresh"]');
    Array.from(buttons || []).forEach((btn) => { btn.disabled = disabled; });
  }
}

async function refreshContext(detail, options = {}) {
  const state = uiState();
  const sid = state.sessionId;
  const chosen = detail === 'full' ? 'full' : 'summary';
  if (options.openPanel) {
    state.contextPanelOpen = true;
    state.contextDetail = chosen;
  }
  if (!sid) {
    state.contextError = '未开始会话，无法读取上下文用量。';
    paint();
    return false;
  }
  if (!capabilityEnabled('context')) {
    state.contextError = '当前 provider 不支持读取上下文用量。';
    paint();
    return false;
  }
  const seq = ++state.contextSeq;
  state.contextLoading = true;
  state.contextError = '';
  state.contextDetail = chosen;
  paint();
  try {
    const body = await hostApi(`${BASE}/context?sessionId=${encodeURIComponent(sid)}&detail=${chosen}`);
    if (seq !== state.contextSeq || state.sessionId !== sid) return false;
    const data = (body && body.data) || null;
    state.contextUsage = data && typeof data === 'object' ? data : null;
    if (state.contextUsage && state.contextUsage.detail) {
      state.contextDetail = String(state.contextUsage.detail);
    }
    state.contextError = '';
    return true;
  } catch (error) {
    if (seq !== state.contextSeq || state.sessionId !== sid) return false;
    state.contextError = formatError(error);
    setNotice(`读取上下文用量失败：${formatError(error)}`, true);
    return false;
  } finally {
    if (seq === state.contextSeq && state.sessionId === sid) {
      state.contextLoading = false;
      paint();
    }
  }
}

function loadContextForSession(detail) {
  if (!ui.sessionId || !capabilityEnabled('context')) return;
  refreshContext(detail || ui.contextDetail || 'summary');
}

function paintHistoryBar(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const button = root.querySelector('[data-ap-action="history-earlier"]');
  const statusEl = root.querySelector('[data-ap-history-status]');
  const hasSession = Boolean(ui.sessionId);
  if (button) {
    button.disabled = !hasSession || ui.historyLoading || ui.historyExhausted;
  }
  if (statusEl) {
    let text = ui.historyStatus || '';
    if (ui.historyLoading) text = '正在加载更早历史…';
    else if (!hasSession) text = '';
    else if (!text) text = '可加载更早历史（GET history 分页）';
    statusEl.textContent = text;
  }
}

async function loadEarlierHistory() {
  const state = uiState();
  if (!state.sessionId || state.historyLoading) return;
  const sid = state.sessionId;
  const before = state.historyNextBefore || (state.turn && state.turn.firstSeq) || null;
  state.historyLoading = true;
  state.historyStatus = '';
  paint();
  try {
    let url = `${BASE}/history?sessionId=${encodeURIComponent(sid)}&limit=50`;
    if (before !== null && before !== undefined) url += `&before=${encodeURIComponent(String(before))}`;
    const body = await hostApi(url);
    if (state.sessionId !== sid) return;
    const data = (body && body.data) || {};
    const events = Array.isArray(data.events) ? data.events : [];
    const added = prependHistoryEvents(state.turn, events);
    state.historyNextBefore = data.nextBefore == null ? null : data.nextBefore;
    state.historyExhausted = data.hasMore === false;
    if (events.length) {
      const minSeq = Math.min(...events.map((item) => (
        item && Number.isInteger(item.seq) ? item.seq : Number.MAX_SAFE_INTEGER
      )));
      if (Number.isFinite(minSeq) && minSeq < Number.MAX_SAFE_INTEGER) {
        if (state.historyNextBefore === null && data.hasMore === true) {
          state.historyNextBefore = minSeq;
        }
      }
    }
    if (added) {
      state.historyStatus = `已加载 ${added} 条更早事件${state.historyExhausted ? '（已到最早）' : ''}`;
    } else if (state.historyExhausted) {
      state.historyStatus = '没有更早历史';
    } else {
      state.historyStatus = '本页没有更早事件';
    }
  } catch (error) {
    if (state.sessionId !== sid) return;
    state.historyStatus = `加载历史失败：${formatError(error)}`;
    setNotice(`加载历史失败：${formatError(error)}`, true);
  } finally {
    if (state.sessionId === sid) {
      state.historyLoading = false;
      paint();
    }
  }
}

function upsertSessionRecord(record) {
  if (!record || typeof record !== 'object' || !record.id) return;
  if (!ui.stateData || typeof ui.stateData !== 'object') ui.stateData = { sessions: [] };
  if (!Array.isArray(ui.stateData.sessions)) ui.stateData.sessions = [];
  const list = ui.stateData.sessions.filter((item) => item && item.id !== record.id);
  list.unshift(record);
  ui.stateData.sessions = list;
}

function paintSessions(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  const listEl = root.querySelector('[data-ap-sessions-list]');
  const countEl = root.querySelector('[data-ap-session-count]');
  const sessions = ui.stateData && Array.isArray(ui.stateData.sessions)
    ? ui.stateData.sessions : [];
  if (countEl) countEl.textContent = String(sessions.length);
  if (!listEl || !doc) return;
  const sig = JSON.stringify([
    ui.sessionId, ui.starting, ui.stopping, sessions.map((item) => item && [
      item.id, item.title, item.provider, item.status, item.historyCount, item.updatedAt,
      item.linkedContext ? 1 : 0, item.contextInjected ? 1 : 0,
    ]),
  ]);
  if (listEl.__apSessionsSig === sig) return;
  listEl.__apSessionsSig = sig;
  clearNode(listEl);
  if (!sessions.length) {
    listEl.appendChild(makeNode(doc, 'div', 'agent-panel-empty', '暂无历史会话。'));
    return;
  }
  sessions.forEach((record) => {
    if (!record || typeof record !== 'object' || !record.id) return;
    const sid = String(record.id);
    const row = makeNode(doc, 'div', 'agent-panel-session-row');
    row.dataset.apSessionId = sid;
    const main = makeNode(doc, 'div', 'agent-panel-session-main');
    const title = String(record.title || sid);
    main.appendChild(makeNode(doc, 'div', 'agent-panel-session-title', title));
    const metaBits = [
      String(record.provider || ''),
      String(record.status || ''),
      `历史 ${Number.isFinite(Number(record.historyCount)) ? Number(record.historyCount) : 0} 条`,
    ];
    if (record.linkedContext) metaBits.push('已冻结上下文');
    if (record.contextInjected) metaBits.push('上下文已注入');
    main.appendChild(makeNode(doc, 'div', 'agent-panel-meta', metaBits.filter(Boolean).join(' · ')));
    row.appendChild(main);
    const resumeBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '恢复');
    resumeBtn.type = 'button';
    resumeBtn.dataset.apSessionResume = sid;
    if (sid === ui.sessionId) {
      resumeBtn.textContent = '当前';
      resumeBtn.disabled = true;
    } else if (ui.starting || ui.stopping) {
      resumeBtn.disabled = true;
    }
    row.appendChild(resumeBtn);
    listEl.appendChild(row);
  });
}

async function resumeSession(sessionId) {
  const state = uiState();
  const sid = String(sessionId || '');
  if (!sid || state.starting || state.stopping) return;
  const sessions = state.stateData && Array.isArray(state.stateData.sessions)
    ? state.stateData.sessions : [];
  const record = sessions.find((item) => item && item.id === sid);
  if (!record) {
    setNotice('未找到该会话记录。', true);
    paint();
    return;
  }
  if (state.sessionId === sid) {
    setNotice('该会话已是当前会话。', false);
    paint();
    return;
  }
  const oldSid = state.sessionId;
  closeEventStream();
  if (oldSid) await postSessionStop(oldSid);
  closeEventStream();
  clearSessionScopedState();
  const provider = PROVIDERS.includes(record.provider) ? record.provider : state.provider;
  state.provider = provider;
  const selection = selectionFor(provider);
  if (record.model) selection.model = String(record.model);
  if (record.effort) selection.effort = String(record.effort);
  if (record.permissionMode) selection.permissionMode = String(record.permissionMode);
  state.touched[provider] = true;
  const linked = record.linkedContext && typeof record.linkedContext === 'object'
    ? clampLinkedContext(record.linkedContext)
    : null;
  const nativeSessionId = String(record.nativeSessionId || '').trim();
  await startSession({
    // b-1290 F1：resumeSessionId 只用旧记录的 nativeSessionId（Claude --resume）；
    // 旧面板会话 id 通过 resumeFromSessionId 交给后端继承历史，禁止把 sess-... 当 --resume。
    resumeSessionId: nativeSessionId,
    resumeFromSessionId: sid,
    linkedContext: linked || undefined,
    cwd: record.cwd || currentProject(),
    provider,
  });
}

function paint() {
  if (typeof document === 'undefined') return;
  const root = findTabRoot();
  if (!root) return;
  const settings = currentSettings();
  const project = currentProject();
  const projectEl = root.querySelector('[data-ap-project]');
  if (projectEl) {
    projectEl.textContent = project
      ? `项目根：${project}`
      : '未打开项目：请先打开 toxlib 项目（welcome 时无法开始会话）。';
  }
  const envEl = root.querySelector('[data-ap-env]');
  if (envEl) envEl.textContent = envSummaryText();

  if (!ui.provider) {
    const def = settings && settings.ui && settings.ui.defaultProvider;
    ui.provider = PROVIDERS.includes(def) ? def : 'claude';
  }
  const providerSelect = root.querySelector('[data-ap-provider]');
  if (providerSelect && providerSelect.value !== ui.provider) providerSelect.value = ui.provider;
  const provider = ui.provider;
  const selection = selectionFor(provider);

  const models = modelOptionsFor(provider, settings, ui.models);
  const defaultModel = String(providerSettingsOf(settings, provider).defaultModel || '');
  const modelChoices = [{ value: '', label: defaultModel ? `默认（${defaultModel}）` : '（默认）' }]
    .concat(models.map((item) => ({
      value: item.id,
      label: item.available === false ? `${item.label}（不可用）` : item.label,
    })));
  fillSelect(root.querySelector('[data-ap-model]'), modelChoices, selection.model);

  const efforts = effectiveEfforts(provider, selection.model, settings, ui.models);
  const effortChoices = [{ value: '', label: '（默认）' }]
    .concat(efforts.map((value) => ({ value, label: value })));
  fillSelect(root.querySelector('[data-ap-effort]'), effortChoices, selection.effort);

  const permChoices = (PERMISSION_MODES[provider] || []).map((item) => ({ value: item.value, label: item.label }));
  fillSelect(root.querySelector('[data-ap-permission]'), permChoices, selection.permissionMode);

  const unconfiguredEl = root.querySelector('[data-ap-unconfigured]');
  if (unconfiguredEl) {
    const hint = unconfiguredHint(provider);
    unconfiguredEl.textContent = hint;
    unconfiguredEl.hidden = !hint;
  }
  const modelWarningEl = root.querySelector('[data-ap-model-warning]');
  if (modelWarningEl) {
    const warning = modelEnablementWarning(provider, settings, ui.models);
    modelWarningEl.textContent = warning;
    modelWarningEl.hidden = !warning;
  }

  const hasSession = Boolean(ui.sessionId);
  const startBtn = root.querySelector('[data-ap-action="start"]');
  const stopBtn = root.querySelector('[data-ap-action="stop"]');
  const sendBtn = root.querySelector('[data-ap-action="send"]');
  const steerBtn = root.querySelector('[data-ap-action="steer"]');
  if (startBtn) startBtn.disabled = !project || ui.busy || hasSession;
  if (stopBtn) stopBtn.disabled = !(hasSession || ui.starting) || ui.stopping;
  const canSend = hasSession && !ui.sending && !ui.busy;
  if (sendBtn) sendBtn.disabled = !canSend;
  if (steerBtn) steerBtn.disabled = !canSend;

  const statusEl = root.querySelector('[data-ap-status]');
  if (statusEl) {
    const parts = [ui.status || '未开始'];
    if (ui.sessionId) parts.push(ui.sessionId);
    if (ui.turn.model) parts.push(ui.turn.model);
    if (ui.turn.version) parts.push(`v${ui.turn.version}`);
    statusEl.textContent = parts.join(' · ');
    statusEl.dataset.state = ui.status || 'idle';
  }

  renderEventItems(root.querySelector('[data-ap-events]'), ui.turn, document, ui.questionDrafts);

  paintLinkedContextChip(root);
  paintSessions(root);
  paintContextPanel(root);
  paintHistoryBar(root);

  const noticeEl = root.querySelector('[data-ap-notice]');
  if (noticeEl) {
    noticeEl.textContent = ui.notice;
    noticeEl.dataset.kind = ui.noticeError ? 'error' : 'info';
  }
}

/* ---------------- 状态读取 ---------------- */

async function refreshState(fresh) {
  const seq = ++ui.loadSeq;
  ui.loading = true;
  paint();
  try {
    const body = await hostApi(`${BASE}/state${fresh ? '?fresh=1' : ''}`);
    if (seq !== ui.loadSeq) return;
    ui.stateData = (body && body.data) || null;
    ui.stateError = '';
    syncSelectionsFromSettings();
    if (!ui.provider) {
      const def = ui.stateData && ui.stateData.settings && ui.stateData.settings.ui
        && ui.stateData.settings.ui.defaultProvider;
      ui.provider = PROVIDERS.includes(def) ? def : 'claude';
    }
  } catch (error) {
    if (seq !== ui.loadSeq) return;
    ui.stateError = formatError(error);
  } finally {
    if (seq === ui.loadSeq) {
      ui.loading = false;
      paint();
    }
  }
}

/* ---------------- 会话：启动 / 消息 / 停止 ---------------- */

async function postSessionStop(sid) {
  try {
    await hostApi(`${BASE}/session/stop`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid }),
    });
    return '';
  } catch (error) {
    return formatError(error);
  }
}

/** 在途 session/start 的取消判定（离开页签 / 切项目 / 切 provider / 显式停止 / 代次失效）。 */
function pendingStartCancelReason(gen, provider, project) {
  if (ui.startGen !== gen) return '已取消';
  if (ui.startCancelReason) return ui.startCancelReason;
  if (ui.provider !== provider) return '切换 provider';
  if (project && !ui.startCwdOverride && currentProject() !== project) return '项目已切换';
  if (!panelActive()) return '离开页签';
  return '';
}

function adoptSessionData(data, options = {}) {
  const state = uiState();
  const payload = data && typeof data === 'object' ? data : {};
  const session = payload.session && typeof payload.session === 'object' ? payload.session : null;
  const sessionId = String(
    payload.sessionId || (session && (session.id || session.sessionId)) || '',
  );
  state.sessionId = sessionId;
  state.session = session;
  state.models = Array.isArray(payload.models)
    ? payload.models
    : ((session && session.models) || []);
  state.status = String((session && session.status) || 'starting');
  resetTurnState(state.turn);
  clearQuestionDrafts();
  state.pendingEchoes = [];
  state.planFeedback = {};
  state.contextUsage = null;
  state.contextError = '';
  state.contextLoading = false;
  state.contextSeq += 1;
  state.contextDetail = 'summary';
  state.contextPanelOpen = false;
  state.historyLoading = false;
  state.historyNextBefore = null;
  state.historyExhausted = false;
  state.historyStatus = '';
  (Array.isArray(payload.recentEvents) ? payload.recentEvents : []).forEach((event) => {
    applyNormalizedEvent(state.turn, event);
  });
  (Array.isArray(payload.pendingInteractions) ? payload.pendingInteractions : []).forEach((event) => {
    applyNormalizedEvent(state.turn, event);
  });
  if (session) {
    if (session.model) state.turn.model = String(session.model);
    if (session.version) state.turn.version = String(session.version);
    if (session.status) state.turn.state = String(session.status);
    if (session.provider) state.turn.provider = String(session.provider);
    if (session.permissionMode) state.turn.permissionMode = String(session.permissionMode);
    if (Array.isArray(session.commands)) state.turn.commands = session.commands.slice();
    if (session.capabilities && typeof session.capabilities === 'object') {
      state.turn.capabilities = { ...session.capabilities };
    }
    if (session.linkedContext && typeof session.linkedContext === 'object') {
      state.turn.linkedContext = session.linkedContext;
    }
    if (typeof session.contextInjected === 'boolean') {
      state.turn.contextInjected = session.contextInjected;
    }
  }
  if (session && Object.prototype.hasOwnProperty.call(session, 'linkedContext')) {
    lockLinkedContext(session.linkedContext);
  } else if (options.fallbackLinkedContext) {
    lockLinkedContext(options.fallbackLinkedContext);
  } else {
    lockLinkedContext(null);
  }
  if (session && session.id) upsertSessionRecord(session);
  return sessionId;
}

async function startSession(options = {}) {
  if (ui.busy || ui.starting || ui.sessionId) return;
  const opts = options && typeof options === 'object' ? options : {};
  const project = opts.cwd || currentProject();
  if (!project) {
    setNotice('请先打开项目（welcome / 未打开项目时无法开始会话）。', true);
    paint();
    return;
  }
  const provider = PROVIDERS.includes(opts.provider) ? opts.provider : ui.provider;
  if (ui.provider !== provider) ui.provider = provider;
  const selection = selectionFor(provider);
  const linkedForStart = Object.prototype.hasOwnProperty.call(opts, 'linkedContext')
    ? (opts.linkedContext || null)
    : (ui.linkedContextMode !== 'explicit' && ui.linkedContext ? ui.linkedContext : null);
  let payload;
  try {
    payload = buildStartPayload({
      provider,
      cwd: project,
      model: selection.model,
      effort: selection.effort,
      permissionMode: selection.permissionMode,
      settings: currentSettings(),
      linkedContext: linkedForStart,
      resumeSessionId: opts.resumeSessionId || '',
      resumeFromSessionId: opts.resumeFromSessionId || '',
    });
  } catch (error) {
    setNotice(`启动会话失败：${formatError(error)}`, true);
    paint();
    return;
  }
  const gen = ++ui.startGen;
  ui.starting = true;
  ui.startCancelReason = '';
  ui.startProject = project;
  ui.startProvider = provider;
  ui.startCwdOverride = opts.cwd && opts.cwd !== currentProject() ? project : '';
  ui.busy = true;
  if (panelActive() && ui.checkTimer === null) startCheckTimer();
  setNotice('', false);
  paint();
  try {
    const body = await hostApi(`${BASE}/session/start`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    });
    const data = (body && body.data) || {};
    const cancelReason = pendingStartCancelReason(gen, provider, project);
    if (cancelReason) {
      const sid = String(data.sessionId || '');
      closeEventStream();
      let stopError = '';
      if (sid) stopError = await postSessionStop(sid);
      if (gen === ui.startGen) {
        ui.sessionId = '';
        ui.session = null;
        ui.models = [];
        ui.status = 'stopped';
        clearQuestionDrafts();
      }
      setNotice(
        stopError
          ? `会话已取消启动（${cancelReason}），但自动停止失败：${stopError}`
          : `会话已取消启动（${cancelReason}）。`,
        Boolean(stopError),
      );
      return;
    }
    adoptSessionData(data, { fallbackLinkedContext: linkedForStart });
    appendNotice(
      ui.turn,
      `${(opts.resumeSessionId || opts.resumeFromSessionId) ? '会话已恢复' : '会话已启动'}：${PROVIDER_LABELS[provider] || provider} · ${ui.sessionId}`,
    );
    ui.lastProject = project;
    if (ui.sessionId) openEventStream(ui.sessionId);
    if (ui.sessionId && capabilityEnabled('context')) loadContextForSession('summary');
  } catch (error) {
    const cancelReason = pendingStartCancelReason(gen, provider, project);
    if (cancelReason) {
      closeEventStream();
      if (gen === ui.startGen) {
        ui.sessionId = '';
        ui.session = null;
        ui.models = [];
        ui.status = 'stopped';
        clearQuestionDrafts();
      }
      setNotice(`会话已取消启动（${cancelReason}）。`, false);
    } else {
      ui.sessionId = '';
      ui.session = null;
      ui.status = '';
      setNotice(`启动会话失败：${formatError(error)}`, true);
    }
  } finally {
    if (gen === ui.startGen) {
      ui.starting = false;
      ui.busy = false;
      ui.startCancelReason = '';
      ui.startProject = '';
      ui.startProvider = '';
      ui.startCwdOverride = '';
      if (!ui.sessionId) stopCheckTimer();
      paint();
    }
  }
}

function removePendingEcho(echo) {
  const state = uiState();
  const index = state.pendingEchoes.indexOf(echo);
  if (index >= 0) state.pendingEchoes.splice(index, 1);
}

async function handleSlashCommand(slash, input) {
  const state = uiState();
  const clearInput = () => { if (input) input.value = ''; };
  if (!slash || !slash.name) return;
  if (slash.name === 'context') {
    clearInput();
    if (!state.sessionId) {
      setNotice('请先开始会话。', true);
      paint();
      return;
    }
    setNotice('', false);
    await refreshContext(slash.detail || 'summary', { openPanel: true });
    return;
  }
  if (slash.name === 'compact') {
    if (!state.sessionId) {
      setNotice('请先开始会话。', true);
      paint();
      return;
    }
    if (!capabilityEnabled('compact')) {
      setNotice('当前 provider 不支持手动压缩上下文。', true);
      paint();
      return;
    }
    if (state.sending) return;
    state.sending = true;
    paint();
    try {
      const body = await hostApi(`${BASE}/session/compact`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ sessionId: state.sessionId }),
      });
      clearInput();
      const data = (body && body.data) || {};
      setNotice(
        data.accepted === false ? '压缩上下文请求未被接受。' : '已请求压缩上下文（结果见事件流）。',
        data.accepted === false,
      );
    } catch (error) {
      setNotice(`压缩上下文失败：${formatError(error)}`, true);
    } finally {
      state.sending = false;
      paint();
    }
    return;
  }
  if (slash.name === 'fork') {
    if (!state.sessionId) {
      setNotice('请先开始会话。', true);
      paint();
      return;
    }
    if (!capabilityEnabled('fork')) {
      setNotice('当前 provider 不支持整会话分叉。', true);
      paint();
      return;
    }
    if (state.sending) return;
    state.sending = true;
    paint();
    try {
      const body = await hostApi(`${BASE}/session/fork`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ sessionId: state.sessionId }),
      });
      const data = (body && body.data) || {};
      if (!data.sessionId) {
        setNotice('分叉会话失败：后端未返回新 sessionId。', true);
        return;
      }
      const oldSid = state.sessionId;
      closeEventStream();
      let stopError = '';
      if (oldSid) stopError = await postSessionStop(oldSid);
      adoptSessionData(data, { fallbackLinkedContext: state.linkedContext });
      appendNotice(
        state.turn,
        `会话已分叉：${state.sessionId}${data.forkedFrom ? `（来自 ${data.forkedFrom}）` : ''}`,
      );
      state.lastProject = currentProject() || state.lastProject;
      clearInput();
      setNotice(stopError ? `旧会话停止失败：${stopError}` : '会话已分叉并切换。', Boolean(stopError));
      if (state.sessionId) openEventStream(state.sessionId);
      if (state.sessionId && capabilityEnabled('context')) loadContextForSession('summary');
    } catch (error) {
      setNotice(`分叉会话失败：${formatError(error)}`, true);
    } finally {
      state.sending = false;
      paint();
    }
  }
}

async function sendMessage(modeArg) {
  const state = uiState();
  const root = findTabRoot();
  const input = root ? root.querySelector('[data-ap-input]') : null;
  const text = input ? String(input.value || '') : '';
  if (!text.trim()) {
    setNotice('消息内容不能为空。', true);
    paint();
    return;
  }
  const slash = parseSlashCommand(text);
  if (slash) {
    if (slash.error) {
      setNotice(slash.error, true);
      paint();
      return;
    }
    if (state.sending) return;
    await handleSlashCommand(slash, input);
    if (slash.name === 'context' && state.contextError && !state.contextUsage) {
      setNotice(state.contextError, true);
      paint();
    }
    return;
  }
  if (!state.sessionId) {
    setNotice('请先开始会话。', true);
    paint();
    return;
  }
  if (state.sending) return;
  const modeSelect = root ? root.querySelector('[data-ap-mode]') : null;
  const mode = modeArg || (modeSelect ? modeSelect.value : 'queue');
  state.sending = true;
  const echo = { text, seen: false, localAppended: false, resolved: false };
  state.pendingEchoes.push(echo);
  paint();
  try {
    let linkedContext;
    if (state.linkedContext && state.linkedContextMode !== 'explicit'
      && state.session && !state.session.linkedContext && !state.session.contextInjected
      && !(state.turn && state.turn.contextInjected)) {
      linkedContext = state.linkedContext;
    }
    const payload = buildMessagePayload(state.sessionId, text, mode, linkedContext);
    await hostApi(`${BASE}/session/message`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    });
    if (!echo.seen && !echo.resolved) {
      appendUserMessage(state.turn, text);
      echo.localAppended = true;
    }
    if (echo.seen) removePendingEcho(echo);
    if (input) input.value = '';
    setNotice('', false);
  } catch (error) {
    echo.resolved = true;
    removePendingEcho(echo);
    setNotice(`发送失败：${formatError(error)}`, true);
  } finally {
    state.sending = false;
    paint();
  }
}

async function stopSession(reason) {
  if (ui.stopping) return;
  if (ui.starting) {
    /* start 在途：记录取消原因，start 返回后立即 POST session/stop 并清理 */
    ui.startCancelReason = reason || '手动停止';
    paint();
    return;
  }
  const sid = ui.sessionId;
  closeEventStream();
  if (!sid) {
    paint();
    return;
  }
  ui.stopping = true;
  ui.busy = true;
  paint();
  try {
    await hostApi(`${BASE}/session/stop`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid }),
    });
  } catch (error) {
    setNotice(`停止会话失败：${formatError(error)}`, true);
  } finally {
    if (ui.sessionId === sid) {
      ui.sessionId = '';
      ui.session = null;
      ui.models = [];
      ui.status = 'stopped';
      clearQuestionDrafts();
      applyNormalizedEvent(ui.turn, { type: 'session_state', state: 'stopped' });
      appendNotice(ui.turn, reason ? `会话已停止（${reason}）` : '会话已停止');
      clearSessionScopedState({ keepTurn: true });
      resetLinkedContextAuto();
    }
    ui.stopping = false;
    if (!ui.starting) ui.busy = false;
    paint();
  }
}

async function switchProvider(next) {
  if (!PROVIDERS.includes(next) || next === ui.provider) return;
  if (ui.starting || providerSwitchNeedsStop(ui.provider, next, Boolean(ui.sessionId))) {
    await stopSession('切换 provider');
  }
  ui.provider = next;
  resetTurnState(ui.turn);
  clearQuestionDrafts();
  resetLinkedContextAuto();
  setNotice('', false);
  paint();
}

/* ---------------- SSE 事件流 ---------------- */

function closeEventStream() {
  if (ui.sse) {
    try {
      ui.sse.close();
    } catch (_) {
      /* ignore */
    }
    ui.sse = null;
  }
  ui.sseSessionId = '';
  if (ui.sseRetryTimer !== null) {
    clearTimeout(ui.sseRetryTimer);
    ui.sseRetryTimer = null;
  }
}

function handleStreamMessage(sessionId, message) {
  if (!message || typeof message !== 'object') return;
  const state = uiState();
  if (state.sessionId !== sessionId) return;
  const payload = message.event && typeof message.event === 'object' ? message.event : null;
  if (message.type === 'snapshot' && payload) {
    applySnapshot(state.turn, payload);
    Object.keys(state.questionDrafts).forEach((interactionId) => {
      if (!state.turn.pending[interactionId]) delete state.questionDrafts[interactionId];
    });
    const session = payload.session && typeof payload.session === 'object' ? payload.session : null;
    if (session) {
      state.session = session;
      if (session.linkedContext && typeof session.linkedContext === 'object') {
        lockLinkedContext(session.linkedContext);
      } else if (Object.prototype.hasOwnProperty.call(session, 'linkedContext')) {
        lockLinkedContext(session.linkedContext);
      }
      if (Array.isArray(session.commands)) state.turn.commands = session.commands.slice();
      if (session.capabilities && typeof session.capabilities === 'object') {
        state.turn.capabilities = { ...session.capabilities };
      }
      if (typeof session.contextInjected === 'boolean') {
        state.turn.contextInjected = session.contextInjected;
      }
    }
    if (state.turn.state) state.status = state.turn.state;
    if (Array.isArray(state.turn.models) && state.turn.models.length) state.models = state.turn.models.slice();
    if (state.turn.lastContext && typeof state.turn.lastContext === 'object') {
      const summary = state.turn.lastContext;
      state.contextUsage = {
        ...(state.contextUsage && typeof state.contextUsage === 'object' ? state.contextUsage : {}),
        ...summary,
        detail: state.contextDetail,
      };
    }
    state.pendingEchoes.slice().forEach((echo) => {
      const replayed = state.turn.items.some((item) => (
        item && item.kind === 'user' && !item.command && item.text === echo.text
      ));
      if (echo.localAppended) {
        if (replayed) {
          echo.resolved = true;
          removePendingEcho(echo);
        } else {
          appendUserMessage(state.turn, echo.text);
        }
      } else if (replayed) {
        echo.seen = true;
        echo.resolved = true;
        removePendingEcho(echo);
      }
    });
    paint();
    return;
  }
  const event = payload || message;
  if (event.type === 'user_message' && !event.command) {
    const text = String(event.text == null ? '' : event.text);
    const echo = state.pendingEchoes.find((entry) => !entry.resolved && entry.text === text);
    if (echo) {
      if (echo.localAppended) {
        let target = null;
        for (let i = state.turn.items.length - 1; i >= 0; i -= 1) {
          const item = state.turn.items[i];
          if (item && item.kind === 'user' && !item.command && item.text === text) {
            target = item;
            break;
          }
        }
        if (target) {
          target.provider = String(event.provider || target.provider || '');
          target.mode = String(event.mode || target.mode || '');
          target.linkedContext = event.linkedContext && typeof event.linkedContext === 'object'
            ? event.linkedContext : null;
          target.contextInjected = Boolean(event.contextInjected);
        } else {
          applyNormalizedEvent(state.turn, event);
        }
      } else {
        echo.seen = true;
        echo.resolved = true;
        removePendingEcho(echo);
        applyNormalizedEvent(state.turn, event);
      }
      echo.resolved = true;
      removePendingEcho(echo);
      paint();
      return;
    }
  }
  applyNormalizedEvent(state.turn, event);
  if (event.type === 'question_resolved') {
    delete state.questionDrafts[String(event.interactionId || '')];
  }
  if (event.type === 'plan_resolved') {
    delete state.planFeedback[String(event.interactionId || '')];
  }
  if (event.type === 'context') {
    state.contextError = '';
    state.contextUsage = {
      ...(state.contextUsage && typeof state.contextUsage === 'object' ? state.contextUsage : {}),
      ...event,
      detail: state.contextDetail,
    };
  }
  if (event.type === 'session_state') {
    if (event.state) state.status = String(event.state);
    if (Array.isArray(event.models) && event.models.length) state.models = event.models.slice();
    if (state.session && typeof state.session === 'object') {
      if (event.state) state.session.status = String(event.state);
      if (Array.isArray(event.models)) state.session.models = event.models.slice();
      if (Array.isArray(event.commands)) state.session.commands = event.commands.slice();
      if (event.capabilities && typeof event.capabilities === 'object') {
        state.session.capabilities = { ...event.capabilities };
      }
    }
    if (state.status === 'stopped') {
      closeEventStream();
      appendNotice(state.turn, '会话已停止');
      clearSessionScopedState({ keepTurn: true });
      resetLinkedContextAuto();
      paint();
      return;
    }
  }
  paint();
  if (event.type === 'compact_boundary' && state.sessionId && capabilityEnabled('context')) {
    refreshContext(state.contextDetail || 'summary');
  }
}

function openEventStream(sessionId) {
  closeEventStream();
  if (!sessionId) return;
  if (typeof EventSource === 'undefined') {
    setNotice('当前环境不支持 EventSource，无法订阅会话事件流。', true);
    paint();
    return;
  }
  let source;
  try {
    source = new EventSource(`${BASE}/events?sessionId=${encodeURIComponent(sessionId)}`);
  } catch (error) {
    setNotice(`事件流连接失败：${formatError(error)}`, true);
    paint();
    return;
  }
  ui.sse = source;
  ui.sseSessionId = sessionId;
  const onMessage = (message) => {
    if (ui.sse !== source) return;
    let parsed;
    try {
      parsed = JSON.parse(message.data);
    } catch (_) {
      return;
    }
    handleStreamMessage(sessionId, parsed);
  };
  EVENT_TYPES.forEach((type) => source.addEventListener(type, onMessage));
  source.onerror = () => {
    if (ui.sse !== source) return;
    if (ui.status === 'stopped' || ui.sessionId !== sessionId) {
      closeEventStream();
      return;
    }
    if (source.readyState === 2) {
      closeEventStream();
      setNotice('事件流已断开，正在重连…', false);
      paint();
      ui.sseRetryTimer = setTimeout(() => {
        ui.sseRetryTimer = null;
        if (ui.sessionId === sessionId && panelActive() && ui.status !== 'stopped') {
          openEventStream(sessionId);
        }
      }, SSE_RETRY_MS);
    } else {
      setNotice('事件流连接中断，浏览器正在自动重连…', false);
      paint();
    }
  };
}

/* ---------------- 交互回复：审批 / 问答 ---------------- */

async function replyApproval(interactionId, decision) {
  if (!ui.sessionId || !interactionId) return;
  const state = uiState();
  const item = state.turn.items.find((it) => (it.kind === 'approval' || (it.kind === 'plan' && !it.readOnly))
    && it.interactionId === interactionId);
  if (item && item.state !== 'pending') return;
  const isPlan = Boolean(item && item.kind === 'plan');
  const feedback = isPlan
    ? String(item.feedbackDraft || state.planFeedback[interactionId] || '')
    : '';
  if (item) item.state = 'resolving';
  paint();
  try {
    const payload = isPlan
      ? buildApprovalReply(state.sessionId, interactionId, decision, '', { plan: true, feedback })
      : buildApprovalReply(state.sessionId, interactionId, decision);
    await hostApi(`${BASE}/interaction/reply`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    });
    if (item) {
      item.state = 'resolved';
      item.resolvedDecision = isPlan
        ? ({ allow: '已允许', deny: '已拒绝', cancel: '已取消' }[decision] || decision)
        : ({
          allow: '已允许',
          allow_always: '已永久允许（本会话）',
          deny: '已拒绝',
          cancel: '已取消',
        }[decision] || decision);
      if (isPlan) {
        if (feedback) item.feedback = feedback;
        delete item.feedbackDraft;
        delete state.planFeedback[interactionId];
      }
    }
    delete state.turn.pending[interactionId];
    setNotice('', false);
  } catch (error) {
    if (item && item.state === 'resolving') item.state = 'pending';
    setNotice(`审批回复失败：${formatError(error)}`, true);
  } finally {
    paint();
  }
}

async function handleQuestionSubmit(form) {
  const interactionId = String(form.dataset.apInteraction || '');
  const item = ui.turn.items.find((it) => it.kind === 'question' && it.interactionId === interactionId);
  if (!ui.sessionId || !interactionId || !item || item.state !== 'pending') return;
  item.draft = collectQuestionDraft(form, item.questions);
  ui.questionDrafts[interactionId] = item.draft;
  const answers = questionAnswersFromForm(form, item.questions);
  item.state = 'resolving';
  paint();
  try {
    await hostApi(`${BASE}/interaction/reply`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: ui.sessionId, interactionId, answers }),
    });
    item.state = 'resolved';
    item.resolvedDecision = '已回答';
    delete item.draft;
    delete ui.questionDrafts[interactionId];
    delete ui.turn.pending[interactionId];
    setNotice('', false);
  } catch (error) {
    item.state = 'pending';
    setNotice(`提交答案失败：${formatError(error)}`, true);
  } finally {
    paint();
  }
}

/* ---------------- 宿主事件 / 生命周期清理 ---------------- */

function stopCheckTimer() {
  if (ui.checkTimer !== null) {
    clearInterval(ui.checkTimer);
    ui.checkTimer = null;
  }
}

function startCheckTimer() {
  stopCheckTimer();
  ui.checkTimer = setInterval(() => {
    enforceLifecycle();
  }, CHECK_INTERVAL_MS);
}

function teardownSession(reason) {
  closeEventStream();
  stopCheckTimer();
  if (ui.starting) {
    if (!ui.startCancelReason) ui.startCancelReason = reason || '离开页签';
  }
  if (ui.sessionId) {
    stopSession(reason);
  } else {
    ui.status = 'stopped';
    paint();
  }
}

function enforceLifecycle() {
  const active = panelActive();
  const project = currentProject();
  if (ui.starting) {
    const cancelReason = pendingStartCancelReason(ui.startGen, ui.startProvider, ui.startProject);
    if (cancelReason) {
      if (project !== ui.lastProject) ui.lastProject = project;
      teardownSession(cancelReason);
      return;
    }
  }
  const action = lifecycleAction({
    panelActive: active,
    project,
    lastProject: ui.lastProject,
    hasSession: Boolean(ui.sessionId),
  });
  if (action === 'stop:left-tab') {
    stopCheckTimer();
    teardownSession('离开页签');
    return;
  }
  if (action === 'stop:project-changed') {
    ui.lastProject = project;
    teardownSession('项目已切换');
    return;
  }
  if (!active) {
    stopCheckTimer();
  } else if (ui.checkTimer === null) {
    startCheckTimer();
  }
  if (project !== ui.lastProject) {
    ui.lastProject = project;
    paint();
  }
}

export function onHostUiEvent(event) {
  if (!event || !event.kind) return;
  const kind = String(event.kind);
  if (kind === 'project.changed' || kind === 'view.changed'
    || kind === 'tabs.changed' || kind === 'window.changed') {
    const beforeProject = ui.lastProject;
    enforceLifecycle();
    if (kind === 'project.changed') {
      const now = currentProject();
      if (now !== beforeProject) resetLinkedContextAuto({ clearSeen: true });
    }
  }
  if (kind === 'tabs.changed' || kind === 'view.changed' || kind === 'selection.changed'
    || kind === 'project.changed' || kind === 'window.changed') {
    refreshLinkedContextFromHost();
    if (panelActive()) paint();
  }
}

export function onDocumentVisibility() {
  if (typeof document !== 'undefined' && document.hidden) {
    enforceLifecycle();
  }
}

/* ---------------- 绑定 / 激活 ---------------- */

function bindTabControls(root, signal) {
  const opts = { signal };
  bindContextPanelToggle(root);
  root.addEventListener('click', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const chipClear = target.closest('[data-ap-chip-clear]');
    if (chipClear) {
      clearLinkedContext();
      return;
    }
    const resumeBtn = target.closest('[data-ap-session-resume]');
    if (resumeBtn) {
      if (resumeBtn.disabled) return;
      resumeSession(String(resumeBtn.dataset.apSessionResume || ''));
      return;
    }
    const approvalBtn = target.closest('[data-ap-approval]');
    if (approvalBtn) {
      if (approvalBtn.disabled) return;
      replyApproval(
        String(approvalBtn.dataset.apInteraction || ''),
        String(approvalBtn.dataset.apApproval || ''),
      );
      return;
    }
    const actionBtn = target.closest('[data-ap-action]');
    if (!actionBtn || actionBtn.disabled) return;
    const action = String(actionBtn.dataset.apAction || '');
    if (action === 'refresh-state') refreshState(true);
    else if (action === 'start') startSession();
    else if (action === 'stop') stopSession('手动停止');
    else if (action === 'send') sendMessage('queue');
    else if (action === 'steer') sendMessage('steer');
    else if (action === 'context-refresh') {
      refreshContext(
        String(actionBtn.dataset.apContextDetail || ui.contextDetail || 'summary'),
        { openPanel: true },
      );
    } else if (action === 'history-earlier') loadEarlierHistory();
  }, opts);

  root.addEventListener('input', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const feedback = target.closest('[data-ap-plan-feedback]');
    if (!feedback) return;
    const card = target.closest('[data-ap-plan-card]');
    const interactionId = card && card.dataset ? String(card.dataset.apPlanCard || '') : '';
    if (!interactionId) return;
    const state = uiState();
    const value = String(feedback.value || '');
    state.planFeedback[interactionId] = value;
    const item = state.turn.items.find((it) => it.kind === 'plan' && !it.readOnly
      && it.interactionId === interactionId);
    if (item) item.feedbackDraft = value;
  }, opts);

  root.addEventListener('change', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.matches('[data-ap-provider]')) {
      switchProvider(String(target.value || ''));
      return;
    }
    const provider = ui.provider;
    const selection = selectionFor(provider);
    if (target.matches('[data-ap-model]')) {
      ui.touched[provider] = true;
      selection.model = String(target.value || '');
      const cfg = providerSettingsOf(currentSettings(), provider);
      const effortMap = cfg.effortByModel && typeof cfg.effortByModel === 'object' ? cfg.effortByModel : {};
      selection.effort = selection.model ? String(effortMap[selection.model] || '') : '';
      paint();
    } else if (target.matches('[data-ap-effort]')) {
      ui.touched[provider] = true;
      selection.effort = String(target.value || '');
    } else if (target.matches('[data-ap-permission]')) {
      ui.touched[provider] = true;
      selection.permissionMode = String(target.value || '');
    }
  }, opts);

  root.addEventListener('keydown', (event) => {
    const target = event.target;
    if (!target || !target.matches || !target.matches('[data-ap-input]')) return;
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      const modeSelect = root.querySelector('[data-ap-mode]');
      sendMessage((modeSelect && modeSelect.value) || 'queue');
    }
  }, opts);

  root.addEventListener('submit', (event) => {
    const target = event.target;
    const form = target && typeof target.closest === 'function'
      ? target.closest('[data-ap-question-form]')
      : null;
    if (!form) return;
    event.preventDefault();
    handleQuestionSubmit(form);
  }, opts);
}

export function activateTab() {
  ensureStyle();
  ui.lastProject = currentProject();
  if (ui.abort) {
    try {
      ui.abort.abort();
    } catch (_) {
      /* ignore */
    }
  }
  ui.abort = new AbortController();
  const root = findTabRoot();
  if (root) bindTabControls(root, ui.abort.signal);
  refreshLinkedContextFromHost();
  if (!ui.stateData && !ui.loading) refreshState(false);
  paint();
  startCheckTimer();
  if (ui.sessionId && !ui.sse && ui.status !== 'stopped' && ui.status !== 'error') {
    openEventStream(ui.sessionId);
  }
  if (ui.sessionId && capabilityEnabled('context') && !ui.contextUsage && !ui.contextLoading) {
    loadContextForSession(ui.contextDetail || 'summary');
  }
}

/* 供离线测试读取内部状态（不参与宿主契约） */
export const __tabState = ui;
