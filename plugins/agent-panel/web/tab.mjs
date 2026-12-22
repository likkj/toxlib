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
  AGENT_CHAT_TOUR_ID,
  BASE,
  PERMISSION_MODES,
  PLUGIN_ID,
  PROVIDERS,
  PROVIDER_LABELS,
  SETTINGS_PANEL_ID,
  TAB_ID,
  buildApprovalReply,
  buildMessagePayload,
  buildSessionUpdatePayload,
  buildStartPayload,
  defaultPermissionFor,
  effectiveEfforts,
  effortLabel,
  effortSliderIndex,
  escapeHtml,
  formatError,
  lifecycleAction,
  modelEnablementWarning,
  modelOptionsFor,
  modelSupportsEffort,
  providerSettingsOf,
  providerSwitchNeedsStop,
  requestHostSettingsPanel,
  requestHostTour,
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
  'queue_updated',
  'session_updated',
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
  startProvider: '',
  stopping: false,
  interrupting: false,
  questionDrafts: {},
  sending: false,
  sessionEventSeq: 0,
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
  tabs: [],
  activeTabKey: '',
  tabSeq: 0,
  historyDrawerOpen: false,
  /* b-1318：实时更新的序号防旧响应 + Effort 滑块预览档位 */
  liveSeqs: { model: 0, effort: 0, permissionMode: 0 },
  effortLevels: [],
  effortPreview: null,
  modePopOpen: false,
  modelPopOpen: false,
  fitObserver: null,
  inputResizeObserver: null,
};

function uiState() {
  if (!Array.isArray(ui.pendingEchoes)) ui.pendingEchoes = [];
  if (!ui.planFeedback || typeof ui.planFeedback !== 'object') ui.planFeedback = {};
  if (!(ui.seenTabIds instanceof Set)) ui.seenTabIds = new Set();
  if (!Array.isArray(ui.tabs)) ui.tabs = [];
  if (typeof ui.activeTabKey !== 'string') ui.activeTabKey = '';
  if (!Number.isFinite(ui.tabSeq)) ui.tabSeq = 0;
  if (typeof ui.historyDrawerOpen !== 'boolean') ui.historyDrawerOpen = false;
  if (typeof ui.modePopOpen !== 'boolean') ui.modePopOpen = false;
  if (typeof ui.modelPopOpen !== 'boolean') ui.modelPopOpen = false;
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
  closeContextDialog();
  state.interrupting = false;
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
  return `<div class="agent-panel-root agent-panel-chat" data-ap-root data-tour="tour-agent-root">
  <header class="agent-panel-chat-header" data-tour="tour-agent-header">
    <div class="agent-panel-chat-tabs" data-ap-tabs role="tablist" aria-label="会话标签" data-tour="tour-agent-tabs"></div>
    <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="new-session" title="新建会话" aria-label="新建会话" data-tour="tour-agent-new-session">＋</button>
    <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="toggle-history" title="历史会话" aria-label="历史会话" data-tour="tour-agent-history">☰</button>
    <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="refresh-state" title="刷新状态" aria-label="刷新状态">↻</button>
    <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="open-tour" title="新手引导" aria-label="新手引导" data-tour="tour-agent-guide">?</button>
    <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="open-settings" title="Agent 设置" aria-label="Agent 设置" data-tour="tour-agent-settings-entry">⚙</button>
  </header>
  <section class="agent-panel-sessions agent-panel-chat-drawer" data-ap-sessions hidden aria-label="历史会话" data-tour="tour-agent-sessions">
    <div class="agent-panel-chat-drawer-head">
      <span class="agent-panel-card-title">历史会话（<span class="agent-panel-meta" data-ap-session-count>0</span>）</span>
      <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="toggle-history" title="关闭" aria-label="关闭历史会话">✕</button>
    </div>
    <div class="agent-panel-sessions-list" data-ap-sessions-list></div>
  </section>
  <div class="agent-panel-chat-banner" data-tour="tour-agent-banner">
    <div class="agent-panel-warn" data-ap-unconfigured hidden></div>
    <div class="agent-panel-warn agent-panel-model-warning" data-ap-model-warning hidden></div>
    <div class="agent-panel-meta agent-panel-chat-project" data-ap-project></div>
    <div class="agent-panel-meta agent-panel-chat-env" data-ap-env></div>
  </div>
  <main class="agent-panel-chat-main">
    <section class="agent-panel-events" data-ap-events aria-live="polite" aria-label="消息" data-tour="tour-agent-events"></section>
    <div class="agent-panel-row agent-panel-history-bar">
      <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="history-earlier" disabled>加载更早历史</button>
      <span class="agent-panel-meta" data-ap-history-status></span>
    </div>
  </main>
  <footer class="agent-panel-chat-footer">
    <div class="agent-panel-chip" data-ap-chip data-ap-mode="auto" hidden data-tour="tour-agent-linked-context"></div>
    <div class="agent-panel-chat-popover" data-ap-mode-popover data-ap-popover hidden data-tour="tour-agent-mode-popover">
      <div class="agent-panel-chat-mode-head"><span>MODES</span><span class="agent-panel-chat-mode-hint">⇧ + Tab to switch（Shift+Tab）</span></div>
      <div class="agent-panel-chat-mode-list" data-ap-permission-list data-tour="tour-agent-permission-list"></div>
      <div class="agent-panel-chat-pop-sep"></div>
      <div class="agent-panel-chat-effort-box" data-ap-effort-box data-tour="tour-agent-effort-box">
        <div class="agent-panel-chat-effort-head">Effort <b data-ap-effort-name>默认</b></div>
        <div class="agent-panel-chat-effort-row">
          <span>Faster</span>
          <input type="range" class="agent-panel-chat-effort-range" data-ap-effort data-tour="tour-agent-effort-range" min="0" max="4" step="1" value="2" aria-label="Effort">
          <span>Smarter</span>
        </div>
      </div>
      <div class="agent-panel-meta agent-panel-chat-effort-unsupported" data-ap-effort-unsupported hidden>该模型不支持</div>
    </div>
    <div class="agent-panel-chat-popover" data-ap-model-popover data-ap-popover hidden data-tour="tour-agent-model-popover">
      <div class="agent-panel-chat-pop-title" data-ap-model-pop-title>CLAUDE CODE</div>
      <label class="agent-panel-field">Provider
        <select class="agent-panel-input" data-ap-provider data-tour="tour-agent-provider">${providerOptions}</select>
      </label>
      <div class="agent-panel-chat-model-list" data-ap-model data-ap-model-list role="listbox" aria-label="模型" data-tour="tour-agent-model-list"></div>
      <div class="agent-panel-meta">选择实时应用到当前会话；无活跃会话时用于下一个新建标签。</div>
    </div>
    <div class="agent-panel-chat-composer-bar">
      <span class="agent-panel-dot" data-ap-dot data-state="idle" aria-hidden="true"></span>
      <span class="agent-panel-chat-meta" data-ap-status data-ap-meta data-state="idle">就绪</span>
      <span class="agent-panel-chat-spacer"></span>
      <button type="button" class="agent-panel-chat-chip-btn agent-panel-context-trigger" data-ap-action="open-context" aria-haspopup="dialog" aria-label="上下文用量" title="上下文用量" data-tour="tour-agent-context-trigger">
        <svg class="agent-panel-context-ring" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" data-ap-context-ring data-state="empty">
          <circle class="agent-panel-context-ring-bg" cx="8" cy="8" r="7"></circle>
          <circle class="agent-panel-context-ring-fg" cx="8" cy="8" r="7" data-ap-context-ring-fg transform="rotate(-90 8 8)"></circle>
        </svg>
        <span class="agent-panel-meta" data-ap-context-metric>—</span>
      </button>
      <button type="button" class="agent-panel-chat-chip-btn" data-ap-action="toggle-mode-pop" data-ap-mode-chip aria-expanded="false" title="权限模式（Shift+Tab 切换）" data-tour="tour-agent-mode-chip">auto</button>
      <button type="button" class="agent-panel-chat-chip-btn agent-panel-chat-model-btn" data-ap-action="toggle-model-pop" aria-expanded="false" title="模型与推理强度" data-tour="tour-agent-model-chip">
        <span class="agent-panel-chat-star">✳</span>
        <span class="agent-panel-chat-model-label" data-ap-model-label>默认模型</span>
        <span class="agent-panel-chat-effort-chip" data-ap-effort-label hidden></span>
      </button>
    </div>
    <div class="agent-panel-chat-composer-input">
      <textarea class="agent-panel-input agent-panel-textarea agent-panel-chat-textarea" data-ap-input data-tour="tour-agent-input" rows="1" placeholder="问点什么…（Ctrl/⌘+Enter 发送，Enter 换行，Shift+Tab 切模式）" title="问点什么…（Ctrl/⌘+Enter 发送，Enter 换行，Shift+Tab 切模式）" aria-label="消息输入（Ctrl/⌘+Enter 发送，Enter 换行，Shift+Tab 切模式）"></textarea>
      <div class="agent-panel-chat-actions">
        <button type="button" class="agent-panel-btn agent-panel-chat-stop-btn" data-ap-action="stop" hidden data-tour="tour-agent-stop">停止</button>
        <button type="button" class="agent-panel-btn agent-panel-btn-primary agent-panel-chat-send-btn" data-ap-action="send" disabled data-tour="tour-agent-send">发送</button>
      </div>
    </div>
    <div class="agent-panel-notice" data-ap-notice role="status" aria-live="polite" hidden></div>
  </footer>
  <dialog class="dialog agent-panel-context-dialog" data-ap-context-panel aria-label="上下文用量" data-tour="tour-agent-context-dialog">
    <h2 class="agent-panel-context-dialog-title">上下文用量</h2>
    <div class="agent-panel-row">
      <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="context-refresh" data-ap-context-detail="summary">刷新（summary）</button>
      <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="context-refresh" data-ap-context-detail="full">刷新（full）</button>
    </div>
    <div class="agent-panel-context-content" data-ap-context-content></div>
  </dialog>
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

/* ---------------- 会话标签页（内存态：新建即会话 / 切换 / 关闭停止） ---------------- */

const TAB_STATE_FIELDS = [
  'sessionId',
  'session',
  'models',
  'status',
  'turn',
  'questionDrafts',
  'contextUsage',
  'contextDetail',
  'contextLoading',
  'contextError',
  'contextSeq',
  'contextPanelOpen',
  'interrupting',
  'historyLoading',
  'historyNextBefore',
  'historyExhausted',
  'historyStatus',
  'pendingEchoes',
  'planFeedback',
  'linkedContextMode',
  'linkedContext',
  'lastActiveTabId',
];

function shortProviderLabel(provider) {
  if (provider === 'claude') return 'Claude';
  if (provider === 'codex') return 'Codex';
  if (provider === 'dsh') return 'dsh';
  return PROVIDER_LABELS[provider] || String(provider || '');
}

function permissionModeLabel(provider, value) {
  const item = (PERMISSION_MODES[provider] || []).find((mode) => mode.value === value);
  if (!item) return String(value || '');
  if (item.short) return String(item.short);
  return String(item.label || item.value).split('（')[0];
}

function permissionModeDesc(provider, value) {
  const item = (PERMISSION_MODES[provider] || []).find((mode) => mode.value === value);
  if (!item) return '';
  if (item.desc) return String(item.desc);
  const label = String(item.label || '');
  const idx = label.indexOf('（');
  if (idx < 0) return '';
  return label.slice(idx).replace(/^（/, '').replace(/）$/, '');
}

function permissionModeIcon(provider, value) {
  const item = (PERMISSION_MODES[provider] || []).find((mode) => mode.value === value);
  return item && item.icon ? String(item.icon) : '';
}

const PROVIDER_POP_TITLES = {
  claude: 'CLAUDE CODE',
  codex: 'CODEX',
  dsh: 'DSH',
};

function clearActiveForTab() {
  const state = uiState();
  state.sessionId = '';
  state.session = null;
  state.models = [];
  state.status = '';
  resetTurnState(state.turn);
  clearQuestionDrafts();
  state.contextUsage = null;
  state.contextDetail = 'summary';
  state.contextLoading = false;
  state.contextError = '';
  state.contextSeq += 1;
  state.contextPanelOpen = false;
  closeContextDialog();
  state.interrupting = false;
  state.historyLoading = false;
  state.historyNextBefore = null;
  state.historyExhausted = false;
  state.historyStatus = '';
  state.pendingEchoes = [];
  state.planFeedback = {};
  resetLinkedContextAuto();
}

function snapshotActiveState() {
  const snap = {};
  TAB_STATE_FIELDS.forEach((key) => { snap[key] = ui[key]; });
  snap.questionDrafts = { ...(ui.questionDrafts || {}) };
  snap.planFeedback = { ...(ui.planFeedback || {}) };
  snap.pendingEchoes = Array.isArray(ui.pendingEchoes) ? ui.pendingEchoes.slice() : [];
  // 迁移 turn 引用，避免随后清理/重置活跃状态时改写快照里的对话记录
  ui.turn = createTurnState();
  return snap;
}

function applyTabSnapshot(snap) {
  if (!snap || typeof snap !== 'object') return;
  TAB_STATE_FIELDS.forEach((key) => {
    if (Object.prototype.hasOwnProperty.call(snap, key)) ui[key] = snap[key];
  });
  if (!ui.turn) ui.turn = createTurnState();
  if (!ui.questionDrafts || typeof ui.questionDrafts !== 'object') ui.questionDrafts = {};
  if (!ui.planFeedback || typeof ui.planFeedback !== 'object') ui.planFeedback = {};
  if (!Array.isArray(ui.pendingEchoes)) ui.pendingEchoes = [];
  if (!ui.contextDetail) ui.contextDetail = 'summary';
}

function createTabRecord(provider, title) {
  const state = uiState();
  state.tabSeq += 1;
  return {
    key: `ap-tab-${state.tabSeq}`,
    title: String(title || '新会话'),
    provider: PROVIDERS.includes(provider) ? provider : 'claude',
    status: 'idle',
    sessionId: '',
    snapshot: null,
  };
}

function syncActiveTabRecord() {
  const state = uiState();
  const tab = state.tabs.find((item) => item.key === state.activeTabKey);
  if (!tab) return;
  tab.sessionId = state.sessionId || '';
  tab.provider = PROVIDERS.includes(state.provider) ? state.provider : tab.provider;
  tab.status = state.starting ? 'starting' : (state.status || '');
  if (state.session && state.session.title) tab.title = String(state.session.title);
}

function restoreTabRecord(tab) {
  const state = uiState();
  if (!tab) return;
  state.provider = PROVIDERS.includes(tab.provider) ? tab.provider : state.provider;
  if (tab.snapshot && typeof tab.snapshot === 'object') {
    applyTabSnapshot(tab.snapshot);
  } else {
    clearActiveForTab();
  }
  if (!state.sessionId && tab.sessionId) state.sessionId = tab.sessionId;
  state.starting = false;
  state.stopping = false;
  state.busy = false;
  state.sending = false;
  state.interrupting = false;
}

function ensureActiveStream() {
  const state = uiState();
  if (state.sessionId && !state.sse && state.status !== 'stopped' && state.status !== 'error') {
    openEventStream(state.sessionId);
  }
  if (state.sessionId && capabilityEnabled('context') && !state.contextUsage && !state.contextLoading) {
    loadContextForSession(state.contextDetail || 'summary');
  }
}

function newSessionTab() {
  const state = uiState();
  if (state.starting || state.stopping || state.sending) {
    setNotice('当前会话正在启动/停止/发送，请稍候再新建会话。', false);
    paint();
    return;
  }
  if (!PROVIDERS.includes(state.provider)) {
    const def = currentSettings().ui && currentSettings().ui.defaultProvider;
    state.provider = PROVIDERS.includes(def) ? def : 'claude';
  }
  if (providerSettingsOf(currentSettings(), state.provider).enabled === false) {
    setNotice(`${PROVIDER_LABELS[state.provider] || state.provider} 已在设置中停用，请先在「Agent 面板设置」启用后再新建会话。`, true);
    paint();
    return;
  }
  const current = state.tabs.find((item) => item.key === state.activeTabKey);
  if (current) {
    current.sessionId = state.sessionId || '';
    current.provider = state.provider || current.provider;
    current.status = state.status || '';
    if (state.session && state.session.title) current.title = String(state.session.title);
    current.snapshot = snapshotActiveState();
  }
  closeEventStream();
  const tab = createTabRecord(state.provider, '新会话');
  state.tabs.push(tab);
  state.activeTabKey = tab.key;
  state.historyDrawerOpen = false;
  state.modePopOpen = false;
  state.modelPopOpen = false;
  clearActiveForTab();
  paint();
  startSession({ provider: state.provider, skipLinkedContext: true });
}

function switchSessionTab(key) {
  const state = uiState();
  if (state.starting || state.stopping || state.sending) {
    setNotice('当前会话正在启动/停止/发送，请稍候再切换标签。', false);
    paint();
    return;
  }
  const target = state.tabs.find((item) => item.key === key);
  if (!target || key === state.activeTabKey) return;
  const current = state.tabs.find((item) => item.key === state.activeTabKey);
  if (current) {
    current.sessionId = state.sessionId || '';
    current.provider = state.provider || current.provider;
    current.status = state.status || '';
    if (state.session && state.session.title) current.title = String(state.session.title);
    current.snapshot = snapshotActiveState();
  }
  closeEventStream();
  state.activeTabKey = target.key;
  state.modePopOpen = false;
  state.modelPopOpen = false;
  state.historyDrawerOpen = false;
  restoreTabRecord(target);
  paint();
  autosizeComposer(findTabRoot());
  ensureActiveStream();
}

async function closeSessionTab(key) {
  const state = uiState();
  if (state.starting || state.stopping || state.sending) {
    setNotice('当前会话正在启动/停止/发送，请稍候再关闭标签。', false);
    paint();
    return;
  }
  const index = state.tabs.findIndex((item) => item.key === key);
  if (index < 0) return;
  const record = state.tabs[index];
  if (key === state.activeTabKey) {
    const sid = state.sessionId || record.sessionId || '';
    closeEventStream();
    if (sid) {
      state.stopping = true;
      paint();
      await postSessionStop(sid);
      state.stopping = false;
      state.busy = false;
    }
    state.tabs.splice(index, 1);
    const next = state.tabs[Math.min(index, state.tabs.length - 1)] || null;
    if (next) {
      state.activeTabKey = next.key;
      restoreTabRecord(next);
      paint();
      autosizeComposer(findTabRoot());
      ensureActiveStream();
    } else {
      state.activeTabKey = '';
      stopCheckTimer();
      clearActiveForTab();
      state.notice = '';
      state.noticeError = false;
      paint();
      autosizeComposer(findTabRoot());
    }
    return;
  }
  const sid = record.sessionId || (record.snapshot && record.snapshot.sessionId) || '';
  state.tabs.splice(index, 1);
  if (sid) await postSessionStop(sid);
  paint();
}

function stopInactiveTabSessions() {
  const state = uiState();
  const ids = [];
  state.tabs.forEach((tab) => {
    if (tab.key === state.activeTabKey) return;
    const sid = tab.sessionId || (tab.snapshot && tab.snapshot.sessionId) || '';
    if (sid) ids.push(sid);
    tab.sessionId = '';
    tab.status = 'stopped';
    if (tab.snapshot) {
      tab.snapshot.sessionId = '';
      tab.snapshot.status = 'stopped';
    }
  });
  ids.forEach((sid) => { postSessionStop(sid); });
}

function paintTabs(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const box = root.querySelector('[data-ap-tabs]');
  if (!box) return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc) return;
  const sig = JSON.stringify([
    ui.activeTabKey,
    ui.tabs.map((tab) => [tab.key, tab.title, tab.status, tab.sessionId ? 1 : 0, tab.provider]),
  ]);
  if (box.__apTabsSig === sig) return;
  box.__apTabsSig = sig;
  clearNode(box);
  ui.tabs.forEach((tab) => {
    const active = tab.key === ui.activeTabKey;
    const running = tab.status === 'running' || tab.status === 'starting';
    const wrap = makeNode(doc, 'div', `agent-panel-chat-tab${active ? ' on' : ''}${running ? ' running' : ''}`);
    const mainBtn = makeNode(doc, 'button', 'agent-panel-chat-tab-btn');
    mainBtn.type = 'button';
    mainBtn.dataset.apTab = tab.key;
    mainBtn.setAttribute('role', 'tab');
    mainBtn.setAttribute('aria-selected', active ? 'true' : 'false');
    mainBtn.title = tab.title || '新会话';
    mainBtn.appendChild(makeNode(doc, 'span', 'agent-panel-chat-tab-dot'));
    mainBtn.appendChild(makeNode(doc, 'span', 'agent-panel-chat-tab-title', tab.title || '新会话'));
    const closeBtn = makeNode(doc, 'button', 'agent-panel-chat-tab-x', '×');
    closeBtn.type = 'button';
    closeBtn.dataset.apTabClose = tab.key;
    closeBtn.title = '关闭标签（停止并清理该会话）';
    closeBtn.setAttribute('aria-label', `关闭标签 ${tab.title || '新会话'}`);
    wrap.appendChild(mainBtn);
    wrap.appendChild(closeBtn);
    box.appendChild(wrap);
  });
}

function paintPermissionList(root, provider, selection) {
  if (!root || typeof root.querySelector !== 'function') return;
  const box = root.querySelector('[data-ap-permission-list]');
  if (!box) return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc) return;
  const modes = PERMISSION_MODES[provider] || [];
  const sig = JSON.stringify([provider, selection.permissionMode, modes]);
  if (box.__apPermSig === sig) return;
  box.__apPermSig = sig;
  clearNode(box);
  modes.forEach((mode) => {
    const on = mode.value === selection.permissionMode;
    const row = makeNode(doc, 'button', `agent-panel-chat-mode-row${on ? ' on' : ''}`);
    row.type = 'button';
    row.dataset.apPermissionOption = mode.value;
    row.setAttribute('aria-pressed', on ? 'true' : 'false');
    const icon = makeNode(doc, 'span', 'agent-panel-chat-mode-icon', permissionModeIcon(provider, mode.value));
    row.appendChild(icon);
    const textWrap = makeNode(doc, 'span', 'agent-panel-chat-mode-text');
    textWrap.appendChild(makeNode(doc, 'span', 'agent-panel-chat-mode-name', permissionModeLabel(provider, mode.value)));
    const desc = permissionModeDesc(provider, mode.value);
    if (desc) textWrap.appendChild(makeNode(doc, 'span', 'agent-panel-chat-mode-desc', desc));
    row.appendChild(textWrap);
    const check = makeNode(doc, 'span', 'agent-panel-chat-mode-check', '✓');
    row.appendChild(check);
    box.appendChild(row);
  });
}

function paintModelList(root, provider, selection, modelChoices, defaultModel) {
  if (!root || typeof root.querySelector !== 'function') return;
  const box = root.querySelector('[data-ap-model-list]') || root.querySelector('[data-ap-model]');
  if (!box) return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc) return;
  const current = String(selection.model || '');
  const rows = [{ value: '', label: '跟随 CLI 默认', available: true }].concat(
    modelChoices.map((item) => ({
      value: item.value,
      label: item.label,
      available: item.available !== false,
    })),
  );
  const sig = JSON.stringify([provider, current, defaultModel || '', rows]);
  if (box.__apModelSig === sig) return;
  box.__apModelSig = sig;
  clearNode(box);
  rows.forEach((item) => {
    const on = String(item.value || '') === current;
    const disabled = item.available === false;
    const row = makeNode(
      doc,
      'button',
      `agent-panel-chat-model-row${on ? ' on' : ''}${disabled ? ' unavailable' : ''}`,
    );
    row.type = 'button';
    row.dataset.apModelOption = item.value;
    row.disabled = disabled;
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', on ? 'true' : 'false');
    row.appendChild(makeNode(doc, 'span', 'agent-panel-chat-m-star', '✳'));
    row.appendChild(makeNode(
      doc,
      'span',
      'agent-panel-chat-m-name',
      disabled ? `${item.label}（不可用）` : item.label,
    ));
    row.appendChild(makeNode(doc, 'span', 'agent-panel-chat-m-check', '✓'));
    box.appendChild(row);
  });
}

/* ---------------- b-1318：运行中会话实时更新（乐观 + 序号防旧响应 + 失败回滚） ---------------- */

function currentModeSelection() {
  return selectionFor(ui.provider);
}

function nextLiveSeqs(fields) {
  const seqs = {};
  fields.forEach((field) => {
    const next = (Number(ui.liveSeqs && ui.liveSeqs[field]) || 0) + 1;
    if (!ui.liveSeqs) ui.liveSeqs = {};
    ui.liveSeqs[field] = next;
    seqs[field] = next;
  });
  return seqs;
}

async function applyLivePatch(patch, rollback) {
  const provider = ui.provider;
  const selection = selectionFor(provider);
  const fields = Object.keys(patch || {});
  if (!fields.length) return false;
  const seqs = nextLiveSeqs(fields);
  const sid = ui.sessionId;
  if (!sid) {
    ui.touched[provider] = true;
    return true;
  }
  let body;
  try {
    body = buildSessionUpdatePayload(patch);
  } catch (error) {
    setNotice(`更新会话失败：${formatError(error)}`, true);
    paint();
    return false;
  }
  try {
    const response = await hostApi(`${BASE}/session/update`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid, ...body }),
    });
    if (ui.sessionId !== sid) return false;
    const fresh = fields.some((field) => ui.liveSeqs[field] === seqs[field]);
    if (!fresh) return false;
    const data = (response && response.data) || {};
    if (data.session && typeof data.session === 'object') {
      ui.session = { ...(ui.session && typeof ui.session === 'object' ? ui.session : {}), ...data.session };
    }
    if (typeof ui.sessionEventSeq === 'number') ui.sessionEventSeq += 1;
    setNotice('', false);
    paint();
    return true;
  } catch (error) {
    if (ui.sessionId !== sid) return false;
    let rolled = false;
    fields.forEach((field) => {
      if (ui.liveSeqs[field] !== seqs[field]) return;
      if (rollback && Object.prototype.hasOwnProperty.call(rollback, field)) {
        selection[field] = rollback[field];
        rolled = true;
      }
    });
    if (rolled) {
      if (ui.liveSeqs) {
        // 保留新序号：失败后旧响应/重复失败不会把状态再打回
      }
      setNotice(`更新会话失败：${formatError(error)}`, true);
      paint();
    }
    return false;
  }
}

function selectModelValue(value) {
  const provider = ui.provider;
  const selection = selectionFor(provider);
  const nextModel = String(value || '');
  if (selection.model === nextModel) {
    ui.modelPopOpen = false;
    paint();
    return;
  }
  const cfg = providerSettingsOf(currentSettings(), provider);
  const effortMap = cfg.effortByModel && typeof cfg.effortByModel === 'object' ? cfg.effortByModel : {};
  const prev = { model: selection.model, effort: selection.effort };
  const nextEffort = nextModel ? String(effortMap[nextModel] || '') : '';
  const patch = { model: nextModel };
  const rollback = { model: prev.model, effort: prev.effort };
  selection.model = nextModel;
  if (nextEffort !== prev.effort) {
    selection.effort = nextEffort;
    patch.effort = nextEffort;
  }
  ui.modelPopOpen = false;
  ui.touched[provider] = true;
  ui.effortPreview = null;
  applyLivePatch(patch, rollback);
  paint();
}

function selectEffortValue(value) {
  const provider = ui.provider;
  const selection = selectionFor(provider);
  const nextEffort = String(value || '');
  if (selection.effort === nextEffort) {
    paint();
    return;
  }
  const prev = selection.effort;
  selection.effort = nextEffort;
  ui.touched[provider] = true;
  ui.effortPreview = null;
  applyLivePatch({ effort: nextEffort }, { effort: prev });
  paint();
}

function selectPermissionValue(value) {
  const provider = ui.provider;
  const selection = selectionFor(provider);
  const modes = PERMISSION_MODES[provider] || [];
  if (!modes.some((item) => item.value === value)) return;
  const prev = selection.permissionMode;
  if (prev === value) {
    ui.modePopOpen = false;
    paint();
    return;
  }
  selection.permissionMode = value;
  ui.modePopOpen = false;
  ui.touched[provider] = true;
  applyLivePatch({ permissionMode: value }, { permissionMode: prev });
  paint();
}

function cyclePermissionMode() {
  const provider = ui.provider;
  const modes = PERMISSION_MODES[provider] || [];
  if (!modes.length) return;
  const selection = selectionFor(provider);
  const idx = modes.findIndex((item) => item.value === selection.permissionMode);
  const next = modes[(idx + 1) % modes.length];
  if (!next) return;
  const prev = selection.permissionMode;
  selection.permissionMode = next.value;
  ui.modePopOpen = false;
  ui.touched[provider] = true;
  applyLivePatch({ permissionMode: next.value }, { permissionMode: prev });
  paint();
}

function autosizeInput(input, options = {}) {
  if (!input || !input.style) return;
  const MIN_H = 44;
  const MAX_H = 160;
  try {
    input.__apAutoSizing = true;
    const value = String(input.value == null ? '' : input.value);
    const reset = options.reset === true || !value.trim();
    if (reset) input.__apManualHeight = 0;
    const manual = Number(input.__apManualHeight) || 0;
    input.style.height = 'auto';
    const measured = Number(input.scrollHeight) || 0;
    let target;
    if (!value.trim()) {
      target = MIN_H;
    } else {
      const natural = measured > 0 ? measured : MIN_H;
      target = Math.max(MIN_H, Math.min(MAX_H, natural));
      if (manual > 0) target = Math.max(target, Math.min(MAX_H, Math.max(MIN_H, manual)));
    }
    input.style.height = `${target}px`;
    input.__apAutoHeight = target;
  } catch (_) {
    /* ignore */
  } finally {
    if (input) input.__apAutoSizing = false;
  }
}

function observeComposerResize(root) {
  if (ui.inputResizeObserver) {
    try { ui.inputResizeObserver.disconnect(); } catch (_) { /* ignore */ }
    ui.inputResizeObserver = null;
  }
  if (typeof ResizeObserver !== 'function' || !root || typeof root.querySelector !== 'function') return;
  const input = root.querySelector('[data-ap-input]');
  if (!input) return;
  try {
    ui.inputResizeObserver = new ResizeObserver(() => {
      if (input.__apAutoSizing) return;
      const current = Number(input.offsetHeight || input.clientHeight || 0);
      const auto = Number(input.__apAutoHeight || 0);
      if (current > 0 && auto > 0 && Math.abs(current - auto) >= 2) {
        input.__apManualHeight = current;
      }
    });
    ui.inputResizeObserver.observe(input);
  } catch (_) {
    ui.inputResizeObserver = null;
  }
}

function autosizeComposer(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const input = root.querySelector('[data-ap-input]');
  if (input) autosizeInput(input);
}

function copyCodeBlock(button) {
  const wrap = button && typeof button.closest === 'function' ? button.closest('.agent-panel-code-wrap') : null;
  const code = wrap && typeof wrap.querySelector === 'function' ? wrap.querySelector('code') : null;
  const text = code ? String(code.textContent || '') : '';
  if (!text) return;
  const restore = () => {
    setTimeout(() => {
      button.textContent = button.dataset.apCopyLabel || '复制';
    }, 1200);
  };
  if (!button.dataset.apCopyLabel) button.dataset.apCopyLabel = String(button.textContent || '复制');
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(text).then(() => {
        button.textContent = '已复制';
        restore();
      }).catch(() => {});
    }
  } catch (_) {
    /* ignore */
  }
}

function fitRootHeight(root) {
  if (!root || !root.style || typeof root.closest !== 'function') return;
  let body = null;
  try {
    body = root.closest('.right-panel-body');
  } catch (_) {
    body = null;
  }
  if (!body) return;
  const height = Number(body.clientHeight);
  if (!Number.isFinite(height) || height <= 0) return;
  // 抵消宿主 .right-panel-body 的 padding: 6px 10px；负 margin 让根节点铺满整个右栏且不撑出外层滚动条。
  root.style.marginTop = '-6px';
  root.style.marginLeft = '-10px';
  root.style.marginRight = '-10px';
  root.style.marginBottom = '-12px';
  root.style.width = '';
  root.style.height = `${height}px`;
  root.dataset.apFit = 'measured';
}

function setupRootFit(root, signal) {
  if (!root) return;
  fitRootHeight(root);
  if (typeof ResizeObserver === 'function') {
    let body = null;
    try {
      body = typeof root.closest === 'function' ? root.closest('.right-panel-body') : null;
    } catch (_) {
      body = null;
    }
    if (body) {
      if (ui.fitObserver) {
        try { ui.fitObserver.disconnect(); } catch (_) { /* ignore */ }
      }
      ui.fitObserver = new ResizeObserver(() => fitRootHeight(root));
      ui.fitObserver.observe(body);
    }
  }
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function' && signal) {
    window.addEventListener('resize', () => fitRootHeight(root), { signal });
  }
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
  const isNum = (value) => typeof value === 'number' && Number.isFinite(value);
  const appendKv = (label, value) => {
    if (value === undefined || value === null || value === '') return;
    const row = makeNode(doc, 'div', 'agent-panel-kv');
    row.appendChild(makeNode(doc, 'span', 'agent-panel-kv-label', label));
    row.appendChild(makeNode(doc, 'span', 'agent-panel-kv-value', String(value)));
    content.appendChild(row);
  };
  const appendSection = (title, render) => {
    content.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', title));
    render();
  };
  const appendList = (title, lines) => {
    if (!Array.isArray(lines) || !lines.length) return;
    appendSection(title, () => {
      const box = makeNode(doc, 'div', 'agent-panel-context-list');
      lines.forEach((line) => box.appendChild(makeNode(doc, 'div', 'agent-panel-context-item', line)));
      content.appendChild(box);
    });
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
    appendKv('模型', String(usage.model || '—'));
    appendNotes();
    return;
  }
  appendKv('模型', String(usage.model || '—'));
  const used = isNum(usage.usedTokens) ? usage.usedTokens : null;
  const max = isNum(usage.maxTokens) ? usage.maxTokens : null;
  appendKv('已用 / 上限', `${used == null ? '—' : used} / ${max == null ? '—' : max} tokens`);
  let pct = null;
  let approx = usage.exact === false;
  if (isNum(usage.percentage)) {
    pct = usage.percentage;
  } else if (used != null && max != null && max > 0) {
    pct = (used / max) * 100;
    approx = true;
  }
  const hasFinitePercentage = isNum(usage.percentage);
  if (pct == null) {
    appendKv('百分比', '—');
  } else {
    const clamped = Math.max(0, Math.min(100, pct));
    const rounded = Math.round(clamped);
    appendKv('百分比', `${approx ? '≈' : ''}${rounded}%${approx ? '（估算）' : '（精确）'}`);
    if (hasFinitePercentage) {
      const bar = makeNode(doc, 'div', 'agent-panel-context-progress');
      bar.dataset.apContextProgress = '';
      bar.setAttribute('role', 'progressbar');
      bar.setAttribute('aria-valuemin', '0');
      bar.setAttribute('aria-valuemax', '100');
      bar.setAttribute('aria-valuenow', String(rounded));
      const fill = makeNode(doc, 'div', 'agent-panel-context-progress-fill');
      fill.style.width = `${clamped}%`;
      bar.appendChild(fill);
      content.appendChild(bar);
    }
  }
  const categories = Array.isArray(usage.categories) ? usage.categories : [];
  if (categories.length) {
    appendSection('CATEGORY · TOKENS · %', () => {
      const table = makeNode(doc, 'table', 'agent-panel-context-table');
      const head = makeNode(doc, 'thead', 'agent-panel-context-table-head');
      const headRow = makeNode(doc, 'tr', 'agent-panel-context-table-row');
      ['CATEGORY', 'TOKENS', '%'].forEach((label) => {
        headRow.appendChild(makeNode(doc, 'th', 'agent-panel-context-table-th', label));
      });
      head.appendChild(headRow);
      table.appendChild(head);
      const body = makeNode(doc, 'tbody', 'agent-panel-context-table-body');
      categories.forEach((cat) => {
        const c = cat && typeof cat === 'object' ? cat : {};
        const row = makeNode(doc, 'tr', 'agent-panel-context-table-row');
        let name = String(c.name || '未命名');
        if (c.isDeferred) name += ' (deferred)';
        row.appendChild(makeNode(doc, 'td', 'agent-panel-context-table-td', name));
        row.appendChild(makeNode(doc, 'td', 'agent-panel-context-table-td', c.tokens == null ? '—' : String(c.tokens)));
        const pctText = isNum(c.percent)
          ? `${c.approx ? '≈' : ''}${c.percent}%`
          : '—';
        row.appendChild(makeNode(doc, 'td', 'agent-panel-context-table-td', pctText));
        body.appendChild(row);
      });
      table.appendChild(body);
      content.appendChild(table);
    });
  }
  const memoryFiles = Array.isArray(usage.memoryFiles) ? usage.memoryFiles : [];
  appendList('MEMORY FILES', memoryFiles.map((item) => {
    const m = item && typeof item === 'object' ? item : {};
    const bits = [String(m.path || '—')];
    if (m.type) bits.push(String(m.type));
    bits.push(`${m.tokens == null ? '—' : m.tokens} tokens`);
    return bits.join(' · ');
  }));
  const agents = Array.isArray(usage.agents) ? usage.agents : [];
  appendList('CUSTOM AGENTS', agents.map((item) => {
    const a = item && typeof item === 'object' ? item : {};
    const bits = [String(a.agentType || '—')];
    if (a.source) bits.push(String(a.source));
    bits.push(`${a.tokens == null ? '—' : a.tokens} tokens`);
    return bits.join(' · ');
  }));
  if (usage.truncated) content.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '列表已截断（truncated=true）'));
  appendNotes();
}

function openContextDialogNode(panel) {
  if (!panel || panel.open) return;
  if (typeof panel.showModal === 'function') {
    try {
      panel.showModal();
      return;
    } catch (_) {
      /* fallback to open attribute */
    }
  }
  if (typeof panel.setAttribute === 'function') panel.setAttribute('open', '');
  try {
    panel.open = true;
  } catch (_) {
    /* ignore */
  }
}

function closeContextDialogNode(panel) {
  if (!panel || !panel.open) return;
  if (typeof panel.close === 'function') {
    try {
      panel.close();
      return;
    } catch (_) {
      /* fallback */
    }
  }
  if (typeof panel.removeAttribute === 'function') panel.removeAttribute('open');
  try {
    panel.open = false;
  } catch (_) {
    /* ignore */
  }
}

function closeContextDialog() {
  if (typeof document === 'undefined' || !document || typeof document.querySelector !== 'function') return;
  const root = findTabRoot();
  const panel = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-context-panel]')
    : null;
  if (panel && panel.open) closeContextDialogNode(panel);
}

function bindContextPanelEvents(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const panel = root.querySelector('[data-ap-context-panel]');
  if (!panel || typeof panel.addEventListener !== 'function') return;
  if (panel.__apContextEventsBound) return;
  panel.__apContextEventsBound = true;
  const markClosed = () => {
    if (!ui.contextPanelOpen) return;
    ui.contextPanelOpen = false;
    paint();
  };
  panel.addEventListener('close', markClosed);
  panel.addEventListener('cancel', markClosed);
}

function contextMetricInfo() {
  const hasSession = Boolean(ui.sessionId);
  const contextCap = capabilityEnabled('context');
  if (!hasSession) {
    return { state: 'no-session', metricText: '—', ringPct: null, message: '未开始会话，暂无上下文用量。', dialogTitle: '上下文用量' };
  }
  if (!contextCap) {
    return { state: 'unsupported', metricText: '—', ringPct: null, message: '当前 provider 未声明 context 能力，无法读取上下文用量。', dialogTitle: '上下文用量' };
  }
  if (ui.contextError) {
    return { state: 'error', metricText: '—', ringPct: null, message: `上下文用量读取失败：${ui.contextError}`, dialogTitle: '上下文用量' };
  }
  if (ui.contextUsage && typeof ui.contextUsage === 'object') {
    const usage = ui.contextUsage;
    if (usage.available === false) {
      return { state: 'usage', metricText: '—', ringPct: null, dialogTitle: '上下文用量不可用' };
    }
    const isNum = (value) => typeof value === 'number' && Number.isFinite(value);
    let pct = null;
    let approx = usage.exact === false;
    if (isNum(usage.percentage)) pct = usage.percentage;
    else if (isNum(usage.usedTokens) && isNum(usage.maxTokens) && usage.maxTokens > 0) {
      pct = (usage.usedTokens / usage.maxTokens) * 100;
      approx = true;
    }
    if (pct === null) {
      return { state: 'usage', metricText: '—', ringPct: null, dialogTitle: '上下文用量不可得' };
    }
    const clamped = Math.max(0, Math.min(100, pct));
    const rounded = Math.round(clamped);
    const text = `${approx ? '≈' : ''}${rounded}%`;
    return {
      state: 'usage',
      metricText: text,
      ringPct: clamped,
      dialogTitle: `上下文用量 ${text}（${approx ? '估算' : '精确'}）`,
    };
  }
  if (ui.contextLoading) {
    return { state: 'loading', metricText: '—', ringPct: null, message: '正在读取上下文用量…', dialogTitle: '上下文用量读取中' };
  }
  return { state: 'empty', metricText: '—', ringPct: null, message: '点击「刷新」读取上下文用量（summary / full）。', dialogTitle: '上下文用量' };
}

function paintContextPanel(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const panel = root.querySelector('[data-ap-context-panel]');
  if (!panel) return;
  bindContextPanelEvents(root);
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (ui.contextPanelOpen && !panel.open) openContextDialogNode(panel);
  else if (!ui.contextPanelOpen && panel.open) closeContextDialogNode(panel);
  const info = contextMetricInfo();
  const metricEl = root.querySelector('[data-ap-context-metric]');
  if (metricEl) metricEl.textContent = info.metricText;
  const triggerBtn = root.querySelector('[data-ap-action="open-context"]');
  if (triggerBtn && typeof triggerBtn.setAttribute === 'function') {
    triggerBtn.setAttribute('title', info.dialogTitle || '上下文用量');
  }
  const ring = root.querySelector('[data-ap-context-ring]');
  const ringFg = root.querySelector('[data-ap-context-ring-fg]');
  const circumference = 2 * Math.PI * 7;
  if (ring && ringFg) {
    if (info.ringPct != null) {
      ring.dataset.state = info.ringPct > 80 ? 'warn' : 'ok';
      ringFg.setAttribute('stroke-dasharray', `${circumference.toFixed(2)} ${circumference.toFixed(2)}`);
      ringFg.setAttribute('stroke-dashoffset', `${(circumference * (1 - info.ringPct / 100)).toFixed(2)}`);
    } else {
      ring.dataset.state = 'empty';
      ringFg.setAttribute('stroke-dasharray', '0 0');
      ringFg.setAttribute('stroke-dashoffset', circumference.toFixed(2));
    }
  }
  const content = root.querySelector('[data-ap-context-content]');
  if (content && doc) {
    const state = info.state;
    const message = info.message || '';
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
    const disabled = !ui.sessionId || !capabilityEnabled('context') || ui.contextLoading;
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
  if (!sid || state.starting || state.stopping || state.sending) return;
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
  const existing = state.tabs.find((tab) => tab.key !== state.activeTabKey
    && (tab.sessionId === sid || (tab.snapshot && tab.snapshot.sessionId === sid)));
  if (existing) {
    switchSessionTab(existing.key);
    return;
  }
  const oldSid = state.sessionId;
  closeEventStream();
  if (oldSid) await postSessionStop(oldSid);
  closeEventStream();
  const current = state.tabs.find((item) => item.key === state.activeTabKey);
  if (current) {
    current.snapshot = snapshotActiveState();
    current.sessionId = '';
    current.status = 'stopped';
    if (current.snapshot) {
      current.snapshot.sessionId = '';
      current.snapshot.status = 'stopped';
    }
  }
  clearSessionScopedState();
  resetTurnState(state.turn);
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
  const tab = createTabRecord(provider, String(record.title || '恢复的会话'));
  state.tabs.push(tab);
  state.activeTabKey = tab.key;
  state.historyDrawerOpen = false;
  paint();
  await startSession({
    // b-1290 F1：resumeSessionId 只用旧记录的 nativeSessionId（Claude --resume）；
    // 旧面板会话 id 通过 resumeFromSessionId 交给后端继承历史，禁止把 sess-... 当 --resume。
    resumeSessionId: nativeSessionId,
    resumeFromSessionId: sid,
    linkedContext: linked || undefined,
    cwd: record.cwd || '',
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
      : '未打开项目（全局 Agent 仍可用，默认工作目录为软件安装根）';
  }
  const envEl = root.querySelector('[data-ap-env]');
  if (envEl) envEl.textContent = envSummaryText();

  if (!ui.provider) {
    const def = settings && settings.ui && settings.ui.defaultProvider;
    ui.provider = PROVIDERS.includes(def) ? def : 'claude';
  }
  const provider = ui.provider;
  const providerSelect = root.querySelector('[data-ap-provider]');
  if (providerSelect && providerSelect.value !== ui.provider) providerSelect.value = ui.provider;
  const selection = selectionFor(provider);

  const models = modelOptionsFor(provider, settings, ui.models);
  const defaultModel = String(providerSettingsOf(settings, provider).defaultModel || '');
  const modelChoices = models.map((item) => ({
    value: item.id,
    label: item.label,
    available: item.available !== false,
  }));
  paintModelList(root, provider, selection, modelChoices, defaultModel);

  const resolvedModel = String(selection.model || defaultModel || (modelChoices[0] && modelChoices[0].value) || '');
  const efforts = effectiveEfforts(provider, resolvedModel, settings, ui.models);
  const supportsEffort = Boolean(efforts.length)
    && modelSupportsEffort(provider, resolvedModel, settings, ui.models);
  ui.effortLevels = supportsEffort ? efforts : [];
  const effortBoxEl = root.querySelector('[data-ap-effort-box]');
  if (effortBoxEl) effortBoxEl.hidden = !supportsEffort;
  const effortUnsupportedEl = root.querySelector('[data-ap-effort-unsupported]');
  if (effortUnsupportedEl) {
    effortUnsupportedEl.textContent = '该模型不支持';
    effortUnsupportedEl.hidden = supportsEffort;
  }
  const effortNameEl = root.querySelector('[data-ap-effort-name]');
  const effortRangeEl = root.querySelector('[data-ap-effort]');
  if (effortRangeEl) {
    const maxIdx = Math.max(0, ui.effortLevels.length - 1);
    effortRangeEl.max = String(maxIdx);
    const idx = effortSliderIndex(ui.effortLevels, selection.effort);
    effortRangeEl.value = String(idx >= 0 ? idx : 0);
    effortRangeEl.disabled = !ui.effortLevels.length;
  }
  if (effortNameEl) {
    if (!supportsEffort) {
      effortNameEl.textContent = '该模型不支持';
    } else if (Number.isInteger(ui.effortPreview) && ui.effortLevels[ui.effortPreview] != null) {
      effortNameEl.textContent = effortLabel(ui.effortLevels[ui.effortPreview]);
    } else {
      effortNameEl.textContent = effortLabel(selection.effort);
    }
  }

  paintPermissionList(root, provider, selection);

  const popTitleEl = root.querySelector('[data-ap-model-pop-title]');
  if (popTitleEl) {
    popTitleEl.textContent = PROVIDER_POP_TITLES[provider] || shortProviderLabel(provider).toUpperCase();
  }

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
  const running = sessionRunning();
  const newBtn = root.querySelector('[data-ap-action="new-session"]');
  const stopBtn = root.querySelector('[data-ap-action="stop"]');
  const sendBtn = root.querySelector('[data-ap-action="send"]');
  const providerDisabled = providerSettingsOf(settings, provider).enabled === false;
  if (newBtn) newBtn.disabled = providerDisabled || ui.busy || ui.starting || ui.stopping;
  if (stopBtn) {
    const showStop = ui.starting || running;
    stopBtn.hidden = !showStop;
    stopBtn.disabled = !showStop || ui.stopping || ui.interrupting;
  }
  const canSend = hasSession && !ui.sending && !ui.busy;
  if (sendBtn) sendBtn.disabled = !canSend;

  const modelLabelEl = root.querySelector('[data-ap-model-label]');
  if (modelLabelEl) {
    const selected = modelChoices.find((choice) => choice.value === selection.model);
    const modelText = selected
      ? selected.label
      : (defaultModel ? `默认（${defaultModel}）` : '跟随 CLI 默认');
    modelLabelEl.textContent = `${shortProviderLabel(provider)} · ${modelText}`;
  }
  const effortLabelEl = root.querySelector('[data-ap-effort-label]');
  if (effortLabelEl) {
    effortLabelEl.textContent = selection.effort ? effortLabel(selection.effort) : '';
    effortLabelEl.hidden = !selection.effort || !supportsEffort;
  }
  const modeChip = root.querySelector('[data-ap-mode-chip]');
  if (modeChip) {
    const modeText = permissionModeLabel(provider, selection.permissionMode) || 'mode';
    modeChip.textContent = modeText;
    modeChip.title = `权限模式：${modeText}（点击或 Shift+Tab 切换）`;
  }

  const modePop = root.querySelector('[data-ap-mode-popover]');
  if (modePop) modePop.hidden = !ui.modePopOpen;
  const modelPop = root.querySelector('[data-ap-model-popover]');
  if (modelPop) modelPop.hidden = !ui.modelPopOpen;
  const modeChipBtn = root.querySelector('[data-ap-action="toggle-mode-pop"]');
  if (modeChipBtn) modeChipBtn.setAttribute('aria-expanded', ui.modePopOpen ? 'true' : 'false');
  const modelChipBtn = root.querySelector('[data-ap-action="toggle-model-pop"]');
  if (modelChipBtn) modelChipBtn.setAttribute('aria-expanded', ui.modelPopOpen ? 'true' : 'false');

  const statusEl = root.querySelector('[data-ap-status]');
  if (statusEl) {
    const parts = [];
    if (ui.starting) parts.push('启动中…');
    else if (ui.stopping) parts.push('停止中…');
    else if (ui.interrupting) parts.push('中断中…');
    else if (ui.sending) parts.push('发送中…');
    else if (ui.status === 'running') parts.push('运行中…');
    else if (ui.status === 'error') parts.push('出错');
    else if (hasSession) parts.push('就绪');
    else if (ui.status === 'stopped') parts.push('已停止');
    else parts.push('就绪');
    if (ui.turn && ui.turn.model) parts.push(ui.turn.model);
    if (ui.turn && ui.turn.version) parts.push(`v${ui.turn.version}`);
    statusEl.textContent = parts.join(' · ');
    statusEl.dataset.state = ui.status === 'error' ? 'error'
      : (ui.status === 'running' || ui.starting || ui.sending ? 'running' : 'idle');
  }
  const dotEl = root.querySelector('[data-ap-dot]');
  if (dotEl) {
    dotEl.dataset.state = ui.status === 'error' ? 'error'
      : (ui.status === 'running' || ui.starting || ui.sending ? 'running' : 'idle');
  }

  syncActiveTabRecord();
  paintTabs(root);
  const historyDrawer = root.querySelector('[data-ap-sessions]');
  if (historyDrawer) historyDrawer.hidden = !ui.historyDrawerOpen;

  renderEventItems(root.querySelector('[data-ap-events]'), ui.turn, document, ui.questionDrafts);

  paintLinkedContextChip(root);
  paintSessions(root);
  paintContextPanel(root);
  paintHistoryBar(root);

  const noticeEl = root.querySelector('[data-ap-notice]');
  if (noticeEl) {
    noticeEl.textContent = ui.notice;
    noticeEl.dataset.kind = ui.noticeError ? 'error' : 'info';
    noticeEl.hidden = !ui.notice;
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

/** 在途 session/start 的取消判定（离开页签 / 切 provider / 显式停止 / 代次失效）。
 * b-1309：cwd 与当前项目解绑，切换项目不再取消或停止会话。 */
function pendingStartCancelReason(gen, provider) {
  if (ui.startGen !== gen) return '已取消';
  if (ui.startCancelReason) return ui.startCancelReason;
  if (ui.provider !== provider) return '切换 provider';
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
  closeContextDialog();
  state.interrupting = false;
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
  const freshSession = options.freshSession === true;
  if (freshSession) {
    if (session && session.linkedContext && typeof session.linkedContext === 'object') {
      lockLinkedContext(session.linkedContext);
    } else {
      // b-1303：新建会话启动不锁定上下文；首条正常消息发送前随当前视图刷新
      resetLinkedContextAuto();
    }
  } else if (session && Object.prototype.hasOwnProperty.call(session, 'linkedContext')) {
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
  // b-1309：只有显式 cwd（如旧会话恢复 record.cwd）才传；否则省略让后端用软件安装根
  const cwdOverride = String(opts.cwd || '').trim();
  const provider = PROVIDERS.includes(opts.provider) ? opts.provider : ui.provider;
  if (ui.provider !== provider) ui.provider = provider;
  const selection = selectionFor(provider);
  const resuming = Boolean(opts.resumeSessionId || opts.resumeFromSessionId);
  const linkedForStart = opts.skipLinkedContext
    ? null
    : (Object.prototype.hasOwnProperty.call(opts, 'linkedContext')
      ? (opts.linkedContext || null)
      : (ui.linkedContextMode !== 'explicit' && ui.linkedContext ? ui.linkedContext : null));
  let payload;
  try {
    payload = buildStartPayload({
      provider,
      cwd: cwdOverride,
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
  ui.startProvider = provider;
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
    const cancelReason = pendingStartCancelReason(gen, provider);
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
    adoptSessionData(data, { fallbackLinkedContext: linkedForStart, freshSession: !resuming });
    appendNotice(
      ui.turn,
      `${(opts.resumeSessionId || opts.resumeFromSessionId) ? '会话已恢复' : '会话已启动'}：${PROVIDER_LABELS[provider] || provider} · ${ui.sessionId}`,
    );
    ui.lastProject = currentProject();
    if (ui.sessionId) openEventStream(ui.sessionId);
    if (ui.sessionId && capabilityEnabled('context')) loadContextForSession('summary');
  } catch (error) {
    const cancelReason = pendingStartCancelReason(gen, provider);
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
      ui.startProvider = '';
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
  const clearInput = () => {
    if (!input) return;
    input.value = '';
    autosizeInput(input, { reset: true });
  };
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
      adoptSessionData(data, { fallbackLinkedContext: state.linkedContext, freshSession: false });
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

function sessionRunning() {
  const state = uiState();
  return state.status === 'running'
    || Boolean(state.turn && state.turn.state === 'running')
    || Boolean(state.session && typeof state.session === 'object' && state.session.status === 'running');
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
  const running = sessionRunning();
  const mode = (modeArg === 'steer' || modeArg === 'queue')
    ? modeArg
    : (running ? 'steer' : 'queue');
  const firstUnfrozen = Boolean(
    state.session
    && !state.session.linkedContext
    && !state.session.contextInjected
    && !(state.turn && state.turn.contextInjected)
    && !(state.turn && Array.isArray(state.turn.items)
      && state.turn.items.some((item) => item && item.kind === 'user' && !item.command)),
  );
  const sendingLinkedContext = Boolean(
    firstUnfrozen
    && state.linkedContextMode === 'auto'
    && state.linkedContext
    && typeof state.linkedContext === 'object',
  );
  const linkedContext = sendingLinkedContext ? state.linkedContext : undefined;
  state.sending = true;
  const echo = { text, seen: false, localAppended: false, resolved: false };
  state.pendingEchoes.push(echo);
  paint();
  try {
    const payload = buildMessagePayload(state.sessionId, text, mode, linkedContext);
    const body = await hostApi(`${BASE}/session/message`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify(payload),
    });
    const data = body && body.data && typeof body.data === 'object' ? body.data : {};
    const queued = data.queued === true;
    const responseMode = String(data.mode || mode);
    echo.mode = responseMode;
    echo.queued = queued;
    echo.queueId = String(data.queueId || '');
    echo.steered = data.steered === true;
    if (sendingLinkedContext) {
      const frozen = clampLinkedContext(linkedContext);
      if (frozen) {
        if (state.linkedContextMode !== 'explicit') lockLinkedContext(frozen);
        if (state.turn) {
          state.turn.linkedContext = frozen;
          state.turn.contextInjected = data.contextInjected !== false;
        }
        if (state.session && typeof state.session === 'object') {
          state.session.linkedContext = frozen;
          state.session.contextInjected = data.contextInjected !== false;
        }
      }
    } else if (firstUnfrozen && state.linkedContextMode === 'auto') {
      // 首条正常消息未携带上下文：冻结为空，避免后续视图变化再带 linkedContext 触发 E_USAGE
      lockLinkedContext(null);
      if (state.session && typeof state.session === 'object') {
        state.session.contextInjected = data.contextInjected === true;
      }
    }
    if (!echo.seen && !echo.resolved) {
      appendUserMessage(state.turn, text, {
        provider: state.session && state.session.provider,
        mode: responseMode,
        queued,
        queueId: data.queueId,
        steered: data.steered === true,
      });
      echo.localAppended = true;
    }
    if (echo.seen) removePendingEcho(echo);
    if (input) {
      input.value = '';
      autosizeInput(input, { reset: true });
    }
    if (queued) {
      const pos = Number.isFinite(Number(data.queuePosition)) ? `（第 ${data.queuePosition} 位）` : '';
      setNotice(`消息已排队${pos}，当前轮结束后按顺序自动发送。`, false);
    } else if (data.steered === true) {
      setNotice('已尝试插话发送，等待模型响应。', false);
    } else {
      setNotice('', false);
    }
  } catch (error) {
    echo.resolved = true;
    removePendingEcho(echo);
    setNotice(`发送失败：${formatError(error)}`, true);
    if (input) autosizeInput(input);
  } finally {
    state.sending = false;
    paint();
  }
}

async function interruptSession(reason) {
  const state = uiState();
  if (state.interrupting || state.stopping) return;
  if (state.starting) {
    state.startCancelReason = reason || '手动停止';
    paint();
    return;
  }
  const sid = state.sessionId;
  if (!sid) return;
  const seqBefore = Number(state.sessionEventSeq) || 0;
  state.interrupting = true;
  paint();
  try {
    const body = await hostApi(`${BASE}/session/interrupt`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid }),
    });
    const data = (body && body.data) || {};
    if (state.sessionId === sid && data.interrupted !== false
      && (Number(state.sessionEventSeq) || 0) === seqBefore) {
      state.status = 'idle';
      if (state.turn && state.turn.state === 'running') state.turn.state = 'idle';
      if (state.session && typeof state.session === 'object') state.session.status = 'idle';
    }
    setNotice(reason ? `已中断当前轮（${reason}），会话保留可继续发送。` : '已中断当前轮，会话保留可继续发送。', false);
  } catch (error) {
    setNotice(`中断当前轮失败：${formatError(error)}`, true);
  } finally {
    state.interrupting = false;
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

function syncSessionLinkedContextFromEvent(event) {
  if (!event || event.type !== 'user_message' || event.command) return;
  if (!event.linkedContext || typeof event.linkedContext !== 'object' || !event.contextInjected) return;
  const state = uiState();
  const frozen = clampLinkedContext(event.linkedContext) || event.linkedContext;
  if (state.session && typeof state.session === 'object') {
    state.session.linkedContext = frozen;
    state.session.contextInjected = true;
  }
  if (state.turn) {
    state.turn.linkedContext = frozen;
    state.turn.contextInjected = true;
  }
  if (state.linkedContextMode !== 'explicit') lockLinkedContext(frozen);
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
      const hasCtx = session.linkedContext && typeof session.linkedContext === 'object';
      const hasUserItem = state.turn.items.some((item) => item && item.kind === 'user' && !item.command);
      if (hasCtx) {
        lockLinkedContext(session.linkedContext);
      } else if (Object.prototype.hasOwnProperty.call(session, 'linkedContext')
        && (session.contextInjected === true || hasUserItem)) {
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
          appendUserMessage(state.turn, echo.text, {
            mode: echo.mode || '', queued: Boolean(echo.queued), queueId: echo.queueId || '',
          });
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
          target.queued = Boolean(event.queued);
          target.queueId = String(event.queueId || target.queueId || '');
          target.steered = Boolean(event.steered);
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
      syncSessionLinkedContextFromEvent(event);
      echo.resolved = true;
      removePendingEcho(echo);
      paint();
      return;
    }
  }
  syncSessionLinkedContextFromEvent(event);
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
  if (event.type === 'session_updated') {
    state.sessionEventSeq = (Number(state.sessionEventSeq) || 0) + 1;
    if (state.session && typeof state.session === 'object') {
      if (typeof event.model === 'string') state.session.model = event.model;
      if (typeof event.effort === 'string') state.session.effort = event.effort;
      if (typeof event.permissionMode === 'string') state.session.permissionMode = event.permissionMode;
      if (event.permissionPreset != null) state.session.permissionPreset = String(event.permissionPreset || '');
    }
    if (state.turn && typeof state.turn === 'object') {
      if (typeof event.model === 'string') state.turn.model = event.model;
      if (typeof event.permissionMode === 'string') state.turn.permissionMode = event.permissionMode;
      if (typeof event.effort === 'string') state.turn.effort = event.effort;
    }
    paint();
    return;
  }
  if (event.type === 'session_state') {
    state.sessionEventSeq = (Number(state.sessionEventSeq) || 0) + 1;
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
  stopInactiveTabSessions();
}

function enforceLifecycle() {
  const active = panelActive();
  const project = currentProject();
  if (ui.starting) {
    const cancelReason = pendingStartCancelReason(ui.startGen, ui.startProvider);
    if (cancelReason) {
      if (project !== ui.lastProject) ui.lastProject = project;
      teardownSession(cancelReason);
      return;
    }
  }
  const action = lifecycleAction({
    panelActive: active,
    hasSession: Boolean(ui.sessionId),
  });
  if (action === 'stop:left-tab') {
    stopCheckTimer();
    teardownSession('离开页签');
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

function isSendKey(event) {
  if (!event || event.key !== 'Enter' || event.isComposing || event.keyCode === 229) return false;
  if (event.altKey || event.shiftKey) return false;
  return Boolean(event.ctrlKey) !== Boolean(event.metaKey);
}

function bindTabControls(root, signal) {
  const opts = { signal };
  bindContextPanelEvents(root);
  root.addEventListener('click', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabClose = target.closest('[data-ap-tab-close]');
    if (tabClose) {
      closeSessionTab(String(tabClose.dataset.apTabClose || ''));
      return;
    }
    const tabSwitch = target.closest('[data-ap-tab]');
    if (tabSwitch) {
      switchSessionTab(String(tabSwitch.dataset.apTab || ''));
      return;
    }
    const permOption = target.closest('[data-ap-permission-option]');
    if (permOption && !permOption.disabled) {
      const value = String(permOption.dataset.apPermissionOption || '');
      selectPermissionValue(value);
      return;
    }
    const modelOption = target.closest('[data-ap-model-option]');
    if (modelOption && !modelOption.disabled) {
      selectModelValue(String(modelOption.dataset.apModelOption || ''));
      return;
    }
    const codeCopy = target.closest('[data-ap-code-copy]');
    if (codeCopy) {
      copyCodeBlock(codeCopy);
      return;
    }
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
    const insidePop = target.closest('[data-ap-popover]');
    const toggleMode = target.closest('[data-ap-action="toggle-mode-pop"]');
    const toggleModel = target.closest('[data-ap-action="toggle-model-pop"]');
    if (!insidePop && !toggleMode && !toggleModel && (ui.modePopOpen || ui.modelPopOpen)) {
      ui.modePopOpen = false;
      ui.modelPopOpen = false;
      paint();
    }
    const actionBtn = target.closest('[data-ap-action]');
    if (!actionBtn || actionBtn.disabled) return;
    const action = String(actionBtn.dataset.apAction || '');
    if (action === 'refresh-state') refreshState(true);
    else if (action === 'new-session' || action === 'start') newSessionTab();
    else if (action === 'open-tour') requestHostTour(AGENT_CHAT_TOUR_ID);
    else if (action === 'open-settings') requestHostSettingsPanel(SETTINGS_PANEL_ID);
    else if (action === 'toggle-history') {
      ui.historyDrawerOpen = !ui.historyDrawerOpen;
      paint();
    } else if (action === 'toggle-mode-pop') {
      ui.modePopOpen = !ui.modePopOpen;
      ui.modelPopOpen = false;
      paint();
    } else if (action === 'toggle-model-pop') {
      ui.modelPopOpen = !ui.modelPopOpen;
      ui.modePopOpen = false;
      paint();
    } else if (action === 'stop') {
      if (ui.starting) stopSession('手动停止');
      else if (sessionRunning()) interruptSession('手动停止');
      else stopSession('手动停止');
    } else if (action === 'send') sendMessage();
    else if (action === 'open-context') {
      ui.contextPanelOpen = true;
      paint();
      if (ui.sessionId && capabilityEnabled('context') && !ui.contextUsage && !ui.contextLoading) {
        refreshContext(ui.contextDetail || 'summary', { openPanel: true });
      }
    } else if (action === 'context-refresh') {
      refreshContext(
        String(actionBtn.dataset.apContextDetail || ui.contextDetail || 'summary'),
        { openPanel: true },
      );
    } else if (action === 'history-earlier') loadEarlierHistory();
  }, opts);

  root.addEventListener('input', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.matches && target.matches('[data-ap-input]')) autosizeInput(target);
    if (target.matches && target.matches('[data-ap-effort]')) {
      const levels = ui.effortLevels || [];
      const idx = Number(target.value);
      if (Number.isInteger(idx) && levels[idx] != null) {
        ui.effortPreview = idx;
        const nameEl = root.querySelector('[data-ap-effort-name]');
        if (nameEl) nameEl.textContent = effortLabel(levels[idx]);
      }
      return;
    }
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
    if (target.matches('[data-ap-effort]')) {
      const levels = ui.effortLevels || [];
      const idx = Number(target.value);
      const value = Number.isInteger(idx) && levels[idx] != null ? levels[idx] : '';
      selectEffortValue(value);
    }
  }, opts);

  root.addEventListener('keydown', (event) => {
    const target = event.target;
    const isInput = Boolean(target && target.matches && target.matches('[data-ap-input]'));
    if (!isInput) {
      if (event.key === 'Escape' && (ui.modePopOpen || ui.modelPopOpen)) {
        event.preventDefault();
        ui.modePopOpen = false;
        ui.modelPopOpen = false;
        paint();
      }
      return;
    }
    if (event.isComposing || event.keyCode === 229) return;
    if (event.key === 'Tab' && event.shiftKey) {
      event.preventDefault();
      cyclePermissionMode();
      return;
    }
    if (event.key === 'Escape' && (ui.modePopOpen || ui.modelPopOpen)) {
      event.preventDefault();
      ui.modePopOpen = false;
      ui.modelPopOpen = false;
      paint();
      return;
    }
    if (event.key === 'Escape' && (ui.sessionId || ui.starting)) {
      event.preventDefault();
      if (sessionRunning() && !ui.starting) interruptSession('手动停止');
      else stopSession('手动停止');
      return;
    }
    if (isSendKey(event)) {
      event.preventDefault();
      sendMessage();
    }
  }, opts);

  const trackManualResize = (event) => {
    const target = event && event.target;
    if (!target || !target.matches || !target.matches('[data-ap-input]')) return;
    const current = Number(target.offsetHeight || target.clientHeight || 0);
    const auto = Number(target.__apAutoHeight || 0);
    if (current > 0 && auto > 0 && Math.abs(current - auto) >= 2) {
      target.__apManualHeight = current;
    }
  };
  root.addEventListener('pointerup', trackManualResize, opts);
  root.addEventListener('mouseup', trackManualResize, opts);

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
  if (root) {
    setupRootFit(root, ui.abort.signal);
    bindTabControls(root, ui.abort.signal);
    observeComposerResize(root);
  }
  refreshLinkedContextFromHost();
  if (!ui.stateData && !ui.loading) refreshState(false);
  paint();
  autosizeComposer(root);
  startCheckTimer();
  ensureActiveStream();
}

/* 供离线测试读取内部状态（不参与宿主契约） */
export const __tabState = ui;
