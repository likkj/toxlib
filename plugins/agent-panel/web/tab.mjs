/* agent-panel 右栏「Agent」页签（1.6.0 / b-1244）。
 *
 * 宿主右栏 render(ctx) 不含 api，因此这里用 plugin.mjs configureTab({ api, getUiState })
 * 注入的 api / getUiState（均来自 /plugin_api.mjs），全部请求只走同源
 * `/api/plugins/agent-panel/*`。
 *
 * 生命周期（b-1362）：
 *   - 每 tab 独立会话状态/事件游标（快照存于 tab.snapshot），始终仅一条活动 SSE（ui.sse + ui.sseTabKey）；
 *   - 切换标签/关闭标签/离开页签不再停止会话，改做前端 detach（关闭活动 SSE、后台保活）；
 *   - 退出应用由后端 atexit stop_all 收尾，后台空闲由后端 TTL 回收、总活跃上限 8 由 E_SESSION_LIMIT 提示；
 *   - 所有动态文本经 textContent / escapeHtml 写入，不使用 innerHTML。
 */

import { agentIcon } from './icons.mjs';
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
  errorInfo,
  escapeHtml,
  formatError,
  isImageAttachment,
  lifecycleAction,
  modelEnablementWarning,
  modelOptionsFor,
  modelSupportsEffort,
  normalizeAttachmentMeta,
  providerSettingsOf,
  providerSwitchNeedsStop,
  requestHostSettingsPanel,
  requestHostTour,
} from './shared.mjs';

import {
  activateQueuedItem,
  appendNotice,
  appendUserMessage,
  applyNormalizedEvent,
  applyQueueSettled,
  applySnapshot,
  buildConversationDirectory,
  collectQuestionDraft,
  createTurnState,
  findOmittedGap,
  isHiddenQueueItem,
  prependHistoryEvents,
  questionAnswersFromForm,
  questionDraftComplete,
  queueSettledPatch,
  reconcileQueueFromSnapshot,
  recordQueueSettled,
  renderAskDock,
  renderEventItems,
  resetTurnState,
  restoreOmittedHistory,
  settlePendingInteractions,
  settlePendingQuestions,
  syncQuestionFormState,
} from './events.mjs';

import {
  clampLinkedContext,
  deriveLinkedContext,
  linkedContextChipSummary,
  linkedContextSummary,
  parseSlashCommand,
} from './context.mjs';

const JSON_HEADERS = { 'Content-Type': 'application/json' };
const CHECK_INTERVAL_MS = 1500;
const SSE_RETRY_MS = 1200;
/* b-1401 093011：turn_completed 后紧邻 session_state idle 只触发一次刷新 */
let lastTurnCompletedAt = 0;
/* b-1359：标签系统常量（命名与 b-1349 蓝图一致；持久化经宿主 createPluginViewState 注入的 viewState） */
export const MAX_OPEN_TABS = 8;
export const TAB_LABEL_MAX_LENGTH = 32;
export const TAB_UNDO_MS = 8000;
export const MAX_CLOSED_TABS = 10;
export const TAB_SAVE_DEBOUNCE_MS = 300;
export const WIDE_LAYOUT_WIDTH_RATIO = 0.5;
export const VIEW_STATE_VERSION = 1;
/* b-1358：历史管理（搜索防抖 / 项目分组 / 行操作） */
export const SESSION_SEARCH_DEBOUNCE_MS = 300;
export const SESSION_TITLE_MAX_LENGTH = 200;
/* b-1435：历史行状态展示层中文化（枚举 key 保持后端英文不变）。 */
export const SESSION_STATUS_LABELS = {
  starting: '启动中',
  ready: '就绪',
  running: '运行中',
  idle: '空闲',
  stopped: '已停止',
  error: '出错',
  interrupted: '已中断',
};
export function sessionStatusLabel(status) {
  const key = String(status == null ? '' : status).trim();
  if (!key) return '';
  return SESSION_STATUS_LABELS[key] || key;
}

/* b-1448：历史行中文副标题（单行）——待输入优先；否则 状态中文 · 打开态/日期。 */
function formatSessionSubtitleDate(value) {
  const ts = Number(value);
  if (!Number.isFinite(ts) || ts <= 0) return '';
  const date = new Date(ts);
  if (Number.isNaN(date.getTime())) return '';
  const now = new Date();
  const sameDay = date.getFullYear() === now.getFullYear()
    && date.getMonth() === now.getMonth()
    && date.getDate() === now.getDate();
  if (sameDay) {
    const hh = String(date.getHours()).padStart(2, '0');
    const mm = String(date.getMinutes()).padStart(2, '0');
    return `${hh}:${mm}`;
  }
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

export function formatSessionSubtitle(record, state) {
  const rec = record && typeof record === 'object' ? record : {};
  const ctx = state && typeof state === 'object' ? state : {};
  const sid = String(rec.id || rec.sessionId || '');
  const tabs = Array.isArray(ctx.tabs) ? ctx.tabs : [];
  const activeKey = String(ctx.activeTabKey || '');
  const activeIndex = tabs.findIndex((tab) => tab && tab.key === activeKey);
  const activeTab = activeIndex >= 0 ? tabs[activeIndex] : null;
  const stateSid = String(ctx.sessionId || '');
  let openState = 'closed';
  let openIndex = -1;
  if (sid && (sid === stateSid || (activeTab && tabSessionId(activeTab) === sid))) {
    openState = 'current';
    openIndex = activeIndex;
  } else {
    const idx = tabs.findIndex((tab) => tab && tab.key !== activeKey && tabSessionId(tab) === sid);
    if (idx >= 0) {
      openState = 'open';
      openIndex = idx;
    }
  }
  let needsInput = false;
  if (openState === 'current') {
    needsInput = Boolean(ctx.turn && ctx.turn.pending && Object.keys(ctx.turn.pending).length > 0);
  } else if (openState === 'open') {
    const openTab = tabs[openIndex] || null;
    if (typeof rec.needsInput === 'boolean') needsInput = rec.needsInput === true;
    else needsInput = Boolean(openTab && openTab.needsInput === true);
  } else {
    needsInput = rec.needsInput === true;
  }
  if (needsInput) return SESSION_ATTENTION_LABEL;
  const live = rec.live === true;
  let statusText = '';
  const attention = rec.attention && typeof rec.attention === 'object' ? rec.attention : null;
  if (rec.status === 'error' || (attention && (attention.kind === 'error' || attention.outcome === 'error'))) {
    statusText = SESSION_INDICATOR_LABELS.error;
  } else if (attention && attention.kind !== 'error' && attention.outcome !== 'error') {
    statusText = SESSION_INDICATOR_LABELS.unread;
  } else if (live) statusText = rec.background === true ? '后台运行中' : '运行中';
  else if (rec.status) statusText = sessionStatusLabel(rec.status);
  const parts = [];
  if (statusText) parts.push(statusText);
  if (openState === 'current') {
    parts.push(openIndex >= 0 ? `当前标签 ${openIndex + 1}` : '当前标签');
  } else if (openState === 'open') {
    parts.push(openIndex >= 0 ? `在标签 ${openIndex + 1} 中打开` : '在标签中打开');
  } else if (!live) {
    const rawTs = rec.updatedAt != null ? rec.updatedAt : rec.createdAt;
    const dateText = formatSessionSubtitleDate(rawTs);
    if (dateText) parts.push(dateText);
  }
  return parts.join(' · ');
}
/* b-1435：attention 统一用词（claudian zh），语义同 action-required。 */
export const SESSION_ATTENTION_LABEL = '需要你输入';
/* E4 F01：claudian 四档会话状态（优先级 action-required > running > error > unread），
 * 纯图标/色边呈现，文案用 claudian zh。 */
export const SESSION_INDICATOR_KINDS = ['action-required', 'running', 'error', 'unread'];
export const SESSION_INDICATOR_LABELS = {
  'action-required': '需要你输入',
  running: '处理中',
  error: '因错误而停止，可供查看',
  unread: '已完成，可供查看',
};
export const SESSION_INDICATOR_GLYPHS = {
  'action-required': '!',
  running: '◐',
  error: '✕',
  unread: '•',
};
export function pickSessionIndicatorKind(kinds) {
  const list = Array.isArray(kinds) ? kinds : [kinds];
  for (const kind of SESSION_INDICATOR_KINDS) {
    if (list.includes(kind)) return kind;
  }
  return null;
}
export function sessionIndicatorKind(record, ctx = {}) {
  const rec = record && typeof record === 'object' ? record : {};
  const opts = ctx && typeof ctx === 'object' ? ctx : {};
  const kinds = [];
  if (opts.needsInput === true || rec.needsInput === true) kinds.push('action-required');
  const status = String(opts.status != null ? opts.status : (rec.status || ''));
  if (opts.running === true
    || (rec.live === true && (status === 'running' || status === 'starting'))) {
    kinds.push('running');
  }
  const attention = rec.attention && typeof rec.attention === 'object' ? rec.attention : null;
  if (status === 'error' || (attention && (attention.kind === 'error' || attention.outcome === 'error'))) {
    kinds.push('error');
  }
  if (attention && attention.kind !== 'error' && attention.outcome !== 'error') kinds.push('unread');
  return pickSessionIndicatorKind(kinds);
}
export function groupIndicatorKind(records, ctx = {}) {
  const kinds = [];
  (Array.isArray(records) ? records : []).forEach((record) => {
    const kind = sessionIndicatorKind(record, ctx);
    if (kind) kinds.push(kind);
  });
  return pickSessionIndicatorKind(kinds);
}
/* E4 F01：新会话/新标签默认标题（claudian 空白标题固定 New Chat），新 tab 默认展开标题。 */
export const NEW_CHAT_TITLE = 'New Chat';
/* b-1365：队列条预览按码点截断（避免拆 surrogate） */
export const QUEUE_PREVIEW_MAX = 40;
const SESSION_ID_RE = /^sess-[a-f0-9]{8,32}$/;
const PERSIST_TITLE_MAX = 60;
/* b-1380：对话附件前端约束（与后端 attachments.py 对齐：单文件 ≤10MB、单条消息 ≤5 个） */
export const MAX_ATTACHMENTS_PER_MESSAGE = 5;
export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
export const ATTACHMENT_ACCEPT = '.pdf,.txt,.md,.csv,.xlsx,.png,.jpg,.jpeg';
/* b-1383：Ctrl+V 粘贴图片优先（仅 png / jpeg 进入附件上传，其余剪贴板内容保持默认粘贴） */
export const PASTE_IMAGE_TYPES = ['image/png', 'image/jpeg'];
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

/* viewState：可选（plugin.mjs 顶层用 createPluginViewState() 创建后注入；缺省时禁用持久化）。 */
export function configureTab({ api, getUiState, viewState } = {}) {
  hostApi = api;
  readUiState = getUiState;
  ui.viewState = viewState && typeof viewState === 'object' ? viewState : null;
  if (ui.saveTimer !== null) {
    clearTimeout(ui.saveTimer);
    ui.saveTimer = null;
  }
  ui.hydrateAttempted = false;
  ui.hydrating = false;
  ui.persistDeferred = false;
  if (typeof bootRestoreTimer !== 'undefined' && bootRestoreTimer !== null) {
    try { clearTimeout(bootRestoreTimer); } catch (_) { /* ignore */ }
    bootRestoreTimer = null;
  }
  bootRestoreTicks = 0;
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
  resumingSid: '',
  questionDrafts: {},
  sending: false,
  /* b-1380：附件草稿（仅元数据）/ Ask dock 收起态（仅内存） */
  attachments: [],
  askDockCollapsed: false,
  /* b-1383：上传在途计数 / 标签右键菜单 / 图片预览弹窗 / 预览请求序号 */
  uploadingAttachments: 0,
  tabMenu: null,
  preview: null,
  previewSeq: 0,
  sessionEventSeq: 0,
  abort: null,
  sse: null,
  sseSessionId: '',
  sseTabKey: '',
  sseRetryTimer: null,
  checkTimer: null,
  detached: false,
  lastProject: null,
  linkedContext: null,
  /* b-1395：本会话暂停附带界面上下文（内存态，不落盘） */
  linkedContextPaused: false,
  /* b-1432：选中引用态（点「引用到 Agent」后冻结完整上下文快照；切宿主页清空） */
  quotedContext: null,
  quotedTabId: '',
  quotedView: '',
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
  expandedTitleTabIds: [],
  closedTabs: [],
  backgroundSessions: {},
  tabUndo: null,
  tabUndoTimer: null,
  renamingTabKey: '',
  dragTabKey: '',
  viewState: null,
  hydrateAttempted: false,
  hydrating: false,
  persistDeferred: false,
  saveTimer: null,
  historyDrawerOpen: false,
  /* b-1358：历史管理状态（搜索 / 筛选 / 项目分组 / 弹窗） */
  sessionSearchQuery: '',
  sessionSearchResults: [],
  sessionSearchMeta: null,
  sessionSearchLoading: false,
  sessionSearchError: '',
  sessionSearchSeq: 0,
  sessionSearchAbort: null,
  sessionSearchTimer: null,
  sessionSearchComposing: false,
  sessionSearchVersion: 0,
  sessionListScope: 'active',
  sessionGroupByProject: false,
  sessionMetaTargetId: '',
  sessionMetaError: '',
  sessionDeleteTargetId: '',
  sessionActionBusy: false,
  /* b-1348：对话目录悬浮导航组状态 */
  navTocOpen: false,
  directoryEntries: [],
  directoryLoading: false,
  directoryMessage: '',
  /* b-1318：实时更新的序号防旧响应 + Effort 滑块预览档位 */
  liveSeqs: { model: 0, effort: 0, permissionMode: 0 },
  effortLevels: [],
  effortPreview: null,
  modePopOpen: false,
  modelPopOpen: false,
  /* b-1415：斜杠命令补全菜单（纯前端内存态；不落盘、不跨标签复用） */
  slashOpen: false,
  slashQuery: '',
  slashItems: [],
  slashIndex: 0,
  /* b-1365：队列条动作在途禁用态（防抖；随 tab 快照保留） */
  queueBusyId: '',
  queueBusyAction: '',
  fitObserver: null,
  inputResizeObserver: null,
};

function uiState() {
  if (!Array.isArray(ui.pendingEchoes)) ui.pendingEchoes = [];
  if (ui.quotedContext && typeof ui.quotedContext !== 'object') ui.quotedContext = null;
  if (ui.quotedContext === undefined) ui.quotedContext = null;
  if (typeof ui.quotedTabId !== 'string') ui.quotedTabId = '';
  if (typeof ui.quotedView !== 'string') ui.quotedView = '';
  if (!ui.planFeedback || typeof ui.planFeedback !== 'object') ui.planFeedback = {};
  if (!Array.isArray(ui.tabs)) ui.tabs = [];
  if (typeof ui.activeTabKey !== 'string') ui.activeTabKey = '';
  if (!Number.isFinite(ui.tabSeq)) ui.tabSeq = 0;
  if (!Array.isArray(ui.expandedTitleTabIds)) ui.expandedTitleTabIds = [];
  if (!Array.isArray(ui.closedTabs)) ui.closedTabs = [];
  if (!ui.backgroundSessions || typeof ui.backgroundSessions !== 'object') ui.backgroundSessions = {};
  if (typeof ui.renamingTabKey !== 'string') ui.renamingTabKey = '';
  if (typeof ui.dragTabKey !== 'string') ui.dragTabKey = '';
  if (typeof ui.sseTabKey !== 'string') ui.sseTabKey = '';
  if (typeof ui.detached !== 'boolean') ui.detached = false;
  if (typeof ui.historyDrawerOpen !== 'boolean') ui.historyDrawerOpen = false;
  if (typeof ui.sessionSearchQuery !== 'string') ui.sessionSearchQuery = '';
  if (!Array.isArray(ui.sessionSearchResults)) ui.sessionSearchResults = [];
  if (typeof ui.sessionSearchLoading !== 'boolean') ui.sessionSearchLoading = false;
  if (typeof ui.sessionSearchError !== 'string') ui.sessionSearchError = '';
  if (typeof ui.sessionListScope !== 'string') ui.sessionListScope = 'active';
  if (typeof ui.sessionGroupByProject !== 'boolean') ui.sessionGroupByProject = false;
  if (typeof ui.sessionMetaTargetId !== 'string') ui.sessionMetaTargetId = '';
  if (typeof ui.sessionDeleteTargetId !== 'string') ui.sessionDeleteTargetId = '';
  if (typeof ui.sessionActionBusy !== 'boolean') ui.sessionActionBusy = false;
  if (typeof ui.navTocOpen !== 'boolean') ui.navTocOpen = false;
  if (!Array.isArray(ui.directoryEntries)) ui.directoryEntries = [];
  if (typeof ui.directoryLoading !== 'boolean') ui.directoryLoading = false;
  if (typeof ui.directoryMessage !== 'string') ui.directoryMessage = '';
  if (typeof ui.modePopOpen !== 'boolean') ui.modePopOpen = false;
  if (typeof ui.modelPopOpen !== 'boolean') ui.modelPopOpen = false;
  if (typeof ui.slashOpen !== 'boolean') ui.slashOpen = false;
  if (typeof ui.slashQuery !== 'string') ui.slashQuery = '';
  if (!Array.isArray(ui.slashItems)) ui.slashItems = [];
  if (!Number.isInteger(ui.slashIndex) || ui.slashIndex < 0) ui.slashIndex = 0;
  if (typeof ui.queueBusyId !== 'string') ui.queueBusyId = '';
  if (typeof ui.queueBusyAction !== 'string') ui.queueBusyAction = '';
  if (!Array.isArray(ui.attachments)) ui.attachments = [];
  if (typeof ui.askDockCollapsed !== 'boolean') ui.askDockCollapsed = false;
  if (!Number.isFinite(Number(ui.uploadingAttachments)) || Number(ui.uploadingAttachments) < 0) ui.uploadingAttachments = 0;
  if (ui.tabMenu && typeof ui.tabMenu !== 'object') ui.tabMenu = null;
  if (ui.preview === undefined) ui.preview = null;
  if (!Number.isFinite(Number(ui.previewSeq))) ui.previewSeq = 0;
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
  if (state.quotedContext && typeof state.quotedContext === 'object') {
    state.linkedContext = clampLinkedContext(state.quotedContext);
    return;
  }
  const snapshot = readSnapshot();
  if (!snapshot || !snapshot.project || !snapshotHasMainTab(snapshot)) {
    state.linkedContext = null;
    return;
  }
  state.linkedContext = clampLinkedContext(deriveLinkedContext(snapshot));
}

function resetLinkedContextPaused() {
  const state = uiState();
  state.linkedContextPaused = false;
  state.linkedContext = null;
  state.quotedContext = null;
  state.quotedTabId = '';
  state.quotedView = '';
  refreshLinkedContextFromHost();
}

function snapshotViewId(snapshot) {
  if (!snapshot || typeof snapshot !== 'object') return '';
  if (snapshot.view && typeof snapshot.view === 'object' && snapshot.view.id) {
    return String(snapshot.view.id);
  }
  return String(snapshot.activeView || '');
}

function clearQuotedContext() {
  const state = uiState();
  state.quotedContext = null;
  state.quotedTabId = '';
  state.quotedView = '';
  refreshLinkedContextFromHost();
  if (panelActive()) paint();
}

function quotedPageChanged() {
  const state = uiState();
  if (!state.quotedContext || typeof state.quotedContext !== 'object') return false;
  const snapshot = readSnapshot();
  if (!snapshot || !snapshot.project) return true;
  const quotedProject = state.quotedContext.project ? String(state.quotedContext.project) : '';
  if (quotedProject && String(snapshot.project) !== quotedProject) return true;
  const snapTab = activeTabIdFrom(snapshot);
  if (state.quotedTabId && snapTab && snapTab !== state.quotedTabId) return true;
  const snapView = snapshotViewId(snapshot);
  if (state.quotedView && snapView && snapView !== state.quotedView) return true;
  return false;
}

function applyTextQuote(event) {
  const state = uiState();
  const snapshot = readSnapshot();
  if (!snapshot || !snapshot.project || !snapshotHasMainTab(snapshot)) return;
  const selection = snapshot.textSelection && typeof snapshot.textSelection === 'object'
    ? snapshot.textSelection
    : null;
  const rawQuote = event && typeof event.text === 'string' && event.text
    ? event.text
    : (selection && typeof selection.text === 'string' ? selection.text : '');
  const quote = String(rawQuote || '').replace(/[\x00-\x1f\x7f]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!quote) return;
  const context = clampLinkedContext(deriveLinkedContext(snapshot, { quote }));
  if (!context) return;
  state.quotedContext = context;
  state.quotedTabId = String((event && event.tabId) || activeTabIdFrom(snapshot) || '');
  state.quotedView = String((event && event.view) || snapshotViewId(snapshot) || '');
  state.linkedContext = context;
  state.linkedContextPaused = false;
  if (panelActive()) paint();
}

function pauseLinkedContext() {
  const state = uiState();
  state.linkedContextPaused = true;
  setNotice('已暂停附带界面上下文：本会话后续消息不再带入，可点「恢复」重新附带。', false);
  paint();
}

function resumeLinkedContext() {
  const state = uiState();
  state.linkedContextPaused = false;
  refreshLinkedContextFromHost();
  setNotice('已恢复附带界面上下文。', false);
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

/* ---------------- b-1415：斜杠命令补全菜单（纯前端，只列面板支持的 3 条命令） ---------------- */

const SLASH_COMMANDS = [
  { name: 'context', aliases: [], argumentHint: '[summary|full]', description: '查看或刷新上下文用量' },
  { name: 'compact', aliases: [], argumentHint: '', description: '压缩当前会话上下文' },
  { name: 'fork', aliases: [], argumentHint: '', description: '从当前会话分叉新会话' },
];

/** 按 capabilityEnabled 门控后的菜单命令目录；无 commands 目录的 provider（如 Codex）同样内置这 3 条兜底。 */
export function slashCommandCatalog() {
  return SLASH_COMMANDS
    .filter((cmd) => capabilityEnabled(cmd.name))
    .map((cmd) => ({ ...cmd, aliases: cmd.aliases.slice() }));
}

/** 匹配与排序：按 name/aliases/description 包含匹配；exact name > name startsWith > name includes > 其它，再按名称长度/字典序。 */
export function matchSlashCommands(query, commands) {
  const term = String(query == null ? '' : query).replace(/^\//, '').toLowerCase();
  const list = Array.isArray(commands) ? commands : [];
  const scoreOf = (cmd) => {
    const name = String(cmd && cmd.name ? cmd.name : '').toLowerCase();
    if (!name) return 0;
    if (name === term) return 4;
    if (name.startsWith(term)) return 3;
    if (name.includes(term)) return 2;
    const aliases = Array.isArray(cmd.aliases) ? cmd.aliases : [];
    const desc = String(cmd.description || '').toLowerCase();
    if (aliases.some((alias) => String(alias).toLowerCase().includes(term))) return 1;
    if (desc.includes(term)) return 1;
    return 0;
  };
  return list
    .map((cmd) => ({ cmd, score: scoreOf(cmd) }))
    .filter((entry) => entry.score > 0)
    .sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      const an = String(a.cmd && a.cmd.name ? a.cmd.name : '').toLowerCase();
      const bn = String(b.cmd && b.cmd.name ? b.cmd.name : '').toLowerCase();
      if (an.length !== bn.length) return an.length - bn.length;
      if (an < bn) return -1;
      if (an > bn) return 1;
      return 0;
    })
    .map((entry) => entry.cmd);
}

function resetSlashMenuState() {
  ui.slashOpen = false;
  ui.slashQuery = '';
  ui.slashItems = [];
  ui.slashIndex = 0;
}

/** 光标前文本匹配 ^/[^\s]*$ 时返回 { query }；多行/光标不在开头/已有空白均不触发。 */
function slashTokenBefore(input) {
  const value = String(input && input.value != null ? input.value : '');
  const sel = input && typeof input.selectionStart === 'number'
    ? input.selectionStart
    : value.length;
  const before = value.slice(0, Math.max(0, Math.min(sel, value.length)));
  if (!/^\/[^\s]*$/.test(before)) return null;
  return { query: before.slice(1) };
}

function renderSlashMenu(root) {
  const scope = root || findTabRoot();
  if (!scope || typeof scope.querySelector !== 'function') return;
  const menu = scope.querySelector('[data-ap-slash-menu]');
  if (!menu) return;
  clearNode(menu);
  menu.hidden = !ui.slashOpen;
  if (!ui.slashOpen) return;
  const items = Array.isArray(ui.slashItems) ? ui.slashItems : [];
  const doc = menu.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc || typeof doc.createElement !== 'function') return;
  if (!items.length) {
    const empty = doc.createElement('div');
    empty.className = 'agent-panel-slash-empty';
    empty.dataset.apSlashEmpty = '';
    empty.textContent = '没有匹配的命令';
    menu.appendChild(empty);
    return;
  }
  items.forEach((cmd, index) => {
    const active = index === ui.slashIndex;
    const item = doc.createElement('button');
    item.type = 'button';
    item.className = `agent-panel-slash-item${active ? ' on' : ''}`;
    item.dataset.apSlashItem = String(index);
    if (active) item.dataset.apSlashActive = '';
    if (typeof item.setAttribute === 'function') {
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', active ? 'true' : 'false');
    }
    const main = doc.createElement('span');
    main.className = 'agent-panel-slash-main';
    const name = doc.createElement('span');
    name.className = 'agent-panel-slash-name';
    name.textContent = `/${cmd.name}`;
    main.appendChild(name);
    if (cmd.argumentHint) {
      const hint = doc.createElement('span');
      hint.className = 'agent-panel-slash-hint';
      hint.textContent = ` ${cmd.argumentHint}`;
      main.appendChild(hint);
    }
    const desc = doc.createElement('span');
    desc.className = 'agent-panel-slash-desc';
    desc.textContent = String(cmd.description || '');
    item.appendChild(main);
    item.appendChild(desc);
    menu.appendChild(item);
  });
  const activeNode = typeof menu.querySelector === 'function'
    ? menu.querySelector('[data-ap-slash-active]')
    : null;
  if (activeNode && typeof activeNode.scrollIntoView === 'function') {
    activeNode.scrollIntoView({ block: 'nearest' });
  }
}

function updateSlashMenu(root, input) {
  const token = slashTokenBefore(input);
  if (!token) {
    resetSlashMenuState();
    renderSlashMenu(root);
    return;
  }
  const items = matchSlashCommands(token.query, slashCommandCatalog());
  ui.slashOpen = true;
  ui.slashQuery = token.query;
  ui.slashItems = items;
  ui.slashIndex = 0;
  renderSlashMenu(root);
}

function closeSlashMenu(root) {
  if (!ui.slashOpen) return false;
  resetSlashMenuState();
  renderSlashMenu(root);
  return true;
}

/** 选中当前项：只把 slash token 替换为 '/name ' 并放好光标，不自动发送、不改 dirty 逻辑。 */
function selectSlashCommand(root, index) {
  const items = Array.isArray(ui.slashItems) ? ui.slashItems : [];
  const idx = Number.isInteger(index) ? index : ui.slashIndex;
  const cmd = items[idx];
  if (!cmd) return false;
  const scope = root || findTabRoot();
  const target = scope && typeof scope.querySelector === 'function'
    ? scope.querySelector('[data-ap-input]')
    : null;
  if (!target) return false;
  const value = String(target.value != null ? target.value : '');
  const rest = value.replace(/^\/[^\s]*/, '').replace(/^[ \t]+/, '');
  const insert = `/${cmd.name} `;
  target.value = insert + rest;
  try {
    target.selectionStart = insert.length;
    target.selectionEnd = insert.length;
  } catch (_) {
    /* ignore */
  }
  if (typeof target.setSelectionRange === 'function') {
    try {
      target.setSelectionRange(insert.length, insert.length);
    } catch (_) {
      /* ignore */
    }
  }
  resetSlashMenuState();
  renderSlashMenu(scope);
  autosizeInput(target);
  paintComposerActions(scope);
  focusNode(target);
  return true;
}

function clearSessionScopedState(options = {}) {
  const state = uiState();
  state.sessionId = '';
  state.session = null;
  state.models = [];
  state.status = '';
  state.sessionEventSeq = 0;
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
  state.queueBusyId = '';
  state.queueBusyAction = '';
  state.historyLoading = false;
  state.historyNextBefore = null;
  state.historyExhausted = false;
  state.historyStatus = '';
  state.navTocOpen = false;
  state.directoryEntries = [];
  state.directoryLoading = false;
  state.directoryMessage = '';
  state.pendingEchoes = [];
  state.planFeedback = {};
  resetSlashMenuState();
}

function resetAfterSessionEnd() {
  clearSessionScopedState();
  resetLinkedContextPaused();
}

export function ensureStyle() {
  if (typeof document === 'undefined' || !document.head) return;
  if (typeof document.querySelector === 'function' && document.querySelector('link[data-agent-panel-css]')) return;
  if (typeof document.createElement !== 'function' || typeof document.head.appendChild !== 'function') return;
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

/* b-1348：右侧悬浮导航 5 按钮图标（claudian NavigationSidebar 同序：chevrons-up / chevron-up /
 * list-tree / chevron-down / chevrons-down），静态内联 SVG，不依赖外部图标库。 */
const NAV_ICONS = {
  top: '<svg class="agent-panel-nav-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m17 11-5-5-5 5"/><path d="m17 18-5-5-5 5"/></svg>',
  prev: '<svg class="agent-panel-nav-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m18 15-6-6-6 6"/></svg>',
  toc: '<svg class="agent-panel-nav-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 6H8"/><path d="M21 12h-8"/><path d="M21 18h-8"/><path d="M3 6v4c0 1.1.9 2 2 2h3"/><path d="M3 10v6c0 1.1.9 2 2 2h3"/></svg>',
  next: '<svg class="agent-panel-nav-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>',
  bottom: '<svg class="agent-panel-nav-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m7 6 5 5 5-5"/><path d="m7 13 5 5 5-5"/></svg>',
};

export function renderTab() {
  const providerOptions = PROVIDERS
    .map((provider) => `<option value="${escapeHtml(provider)}">${escapeHtml(PROVIDER_LABELS[provider])}</option>`)
    .join('');
  return `<div class="agent-panel-root agent-panel-chat" data-ap-root data-tour="tour-agent-root">
  <header class="agent-panel-chat-header" data-tour="tour-agent-header">
    <div class="agent-panel-chat-statusline">
      <span class="agent-panel-dot" data-ap-dot data-state="idle" aria-hidden="true"></span>
      <span class="agent-panel-chat-meta" data-ap-status data-ap-meta data-state="idle">就绪</span>
    </div>
    <div class="agent-panel-chip" data-ap-chip data-ap-mode="live" hidden data-tour="tour-agent-linked-context"></div>
    <div class="agent-panel-chat-header-actions">
      <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="refresh-state" title="刷新状态" aria-label="刷新状态">${agentIcon('refresh-cw')}</button>
      <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="open-tour" title="新手引导" aria-label="新手引导" data-tour="tour-agent-guide">${agentIcon('circle-help')}</button>
      <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="open-settings" title="Agent 设置" aria-label="Agent 设置" data-tour="tour-agent-settings-entry">${agentIcon('settings')}</button>
    </div>
  </header>
  <section class="agent-panel-sessions agent-panel-chat-drawer" data-ap-sessions hidden aria-label="历史会话" data-tour="tour-agent-sessions">
    <div class="agent-panel-chat-drawer-head">
      <span class="agent-panel-card-title">历史会话（<span class="agent-panel-meta" data-ap-session-count>0</span>）</span>
      <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="toggle-history" title="关闭" aria-label="关闭历史会话" aria-expanded="false">${agentIcon('x')}</button>
    </div>
    <div class="agent-panel-session-toolbar" data-ap-session-toolbar>
      <div class="agent-panel-session-search-wrap">
        <input type="search" class="agent-panel-input agent-panel-session-search" data-ap-session-search placeholder="搜索会话" aria-label="搜索会话" autocomplete="off">
        <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-session-search-clear" data-ap-session-search-clear title="清空搜索" aria-label="清空搜索">${agentIcon('x', 14)}</button>
      </div>
      <div class="agent-panel-session-filters" role="group" aria-label="会话筛选">
        <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-session-filter" data-ap-session-filter="active" aria-pressed="true">全部会话</button>
        <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-session-filter" data-ap-session-filter="archived" aria-pressed="false">已归档</button>
        <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-session-filter" data-ap-session-filter="pinned" aria-pressed="false">已置顶</button>
        <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-session-group-toggle" data-ap-session-group-toggle aria-pressed="false">按项目分组</button>
      </div>
    </div>
    <div class="agent-panel-sessions-list" data-ap-sessions-list></div>
  </section>
  <div class="agent-panel-chat-banner" data-ap-banner data-tour="tour-agent-banner">
    <div class="agent-panel-warn" data-ap-unconfigured hidden></div>
    <div class="agent-panel-warn agent-panel-model-warning" data-ap-model-warning hidden></div>
  </div>
  <main class="agent-panel-chat-main">
    <div class="agent-panel-events-wrap" data-ap-events-wrap>
      <section class="agent-panel-events" data-ap-events aria-live="polite" aria-label="消息" data-tour="tour-agent-events"><div class="agent-panel-chat-sticky-user" data-ap-sticky-user aria-hidden="true" hidden></div></section>
      <nav class="agent-panel-nav-sidebar" data-ap-nav aria-label="会话导航">
        <button type="button" class="agent-panel-nav-btn" data-ap-action="nav-top" title="滚动到顶部" aria-label="滚动到顶部">${NAV_ICONS.top}</button>
        <button type="button" class="agent-panel-nav-btn" data-ap-action="nav-prev" title="上一条提问" aria-label="上一条提问">${NAV_ICONS.prev}</button>
        <button type="button" class="agent-panel-nav-btn" data-ap-action="nav-toc" title="对话目录" aria-label="对话目录" aria-expanded="false">${NAV_ICONS.toc}</button>
        <button type="button" class="agent-panel-nav-btn" data-ap-action="nav-next" title="下一条提问" aria-label="下一条提问">${NAV_ICONS.next}</button>
        <button type="button" class="agent-panel-nav-btn" data-ap-action="nav-bottom" title="滚动到底部" aria-label="滚动到底部">${NAV_ICONS.bottom}</button>
      </nav>
      <div class="agent-panel-nav-toc-popover" data-ap-toc-popover role="dialog" aria-label="对话目录" hidden>
        <div class="agent-panel-nav-toc-title">对话目录</div>
        <div class="agent-panel-nav-toc-list" data-ap-toc-list></div>
        <div class="agent-panel-nav-toc-status agent-panel-meta" data-ap-toc-status></div>
      </div>
    </div>
  </main>
  <footer class="agent-panel-chat-footer">
    <div class="agent-panel-chat-popover" data-ap-mode-popover data-ap-popover role="dialog" aria-label="权限模式" hidden data-tour="tour-agent-mode-popover">
      <div class="agent-panel-chat-mode-head"><span>权限模式</span><span class="agent-panel-chat-mode-hint">Shift+Tab 切换权限模式</span></div>
      <div class="agent-panel-chat-mode-list" data-ap-permission-list data-tour="tour-agent-permission-list"></div>
      <div class="agent-panel-chat-pop-sep"></div>
      <div class="agent-panel-chat-effort-box" data-ap-effort-box data-tour="tour-agent-effort-box">
        <div class="agent-panel-chat-effort-head">思考强度 <b data-ap-effort-name>默认</b></div>
        <div class="agent-panel-chat-effort-row">
          <span>更快</span>
          <input type="range" class="agent-panel-chat-effort-range" data-ap-effort data-tour="tour-agent-effort-range" min="0" max="4" step="1" value="2" aria-label="思考强度">
          <span>更深</span>
        </div>
      </div>
      <div class="agent-panel-meta agent-panel-chat-effort-unsupported" data-ap-effort-unsupported hidden>该模型不支持</div>
    </div>
    <div class="agent-panel-chat-popover" data-ap-model-popover data-ap-popover role="dialog" aria-label="模型选项" hidden data-tour="tour-agent-model-popover">
      <div class="agent-panel-chat-pop-title" data-ap-model-pop-title>CLAUDE CODE</div>
      <label class="agent-panel-field">提供商
        <select class="agent-panel-input" data-ap-provider data-tour="tour-agent-provider">${providerOptions}</select>
      </label>
      <div class="agent-panel-chat-model-list" data-ap-model data-ap-model-list role="listbox" aria-label="模型" data-tour="tour-agent-model-list"></div>
      <div class="agent-panel-meta">选择实时应用到当前会话；无活跃会话时用于下一个新建标签。</div>
    </div>
    <div class="agent-panel-chat-tab-row" data-ap-tab-row role="toolbar" aria-label="会话导航">
      <div class="agent-panel-chat-tabs" data-ap-tabs role="tablist" aria-label="会话标签" data-tour="tour-agent-tabs" hidden></div>
      <div class="agent-panel-chat-tab-actions">
        <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="new-session" title="新建标签页" aria-label="新建标签页" data-tour="tour-agent-new-session">${agentIcon('plus')}</button>
        <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="new-conversation" title="新建对话" aria-label="新建对话">${agentIcon('pencil')}</button>
        <button type="button" class="agent-panel-chat-icon-btn" data-ap-action="toggle-history" title="历史会话" aria-label="历史会话" aria-haspopup="dialog" aria-expanded="false" data-tour="tour-agent-history">${agentIcon('menu')}</button>
      </div>
    </div>
    <div class="agent-panel-chat-queue-strip" data-ap-queue-strip role="region" aria-label="排队中的消息" hidden><div class="agent-panel-chat-queue-list" data-ap-queue-list></div></div>
    <div class="agent-panel-chat-ask-dock" data-ap-ask-dock hidden></div>
    <div class="agent-panel-chat-composer" data-ap-composer>
      <div class="agent-panel-slash-menu" data-ap-slash-menu role="listbox" aria-label="斜杠命令" hidden></div>
      <div class="agent-panel-chat-attachments" data-ap-attachments hidden></div>
      <textarea class="agent-panel-input agent-panel-textarea agent-panel-chat-textarea" data-ap-input data-tour="tour-agent-input" rows="1" placeholder="问点什么…（Ctrl/⌘+Enter 发送，Ctrl/⌘+Shift+Enter 引导，Enter 换行，Shift+Tab 切权限模式）" title="问点什么…（Ctrl/⌘+Enter 发送，Ctrl/⌘+Shift+Enter 引导，Enter 换行，Shift+Tab 切权限模式）" aria-label="消息输入（Ctrl/⌘+Enter 发送，Ctrl/⌘+Shift+Enter 引导，Enter 换行，Shift+Tab 切权限模式）"></textarea>
      <div class="agent-panel-chat-composer-bar">
        <button type="button" class="agent-panel-chat-chip-btn" data-ap-action="attach-file" title="添加附件" aria-label="添加附件">${agentIcon('plus')}</button>
        <button type="button" class="agent-panel-chat-chip-btn agent-panel-context-trigger" data-ap-action="open-context" aria-haspopup="dialog" aria-label="上下文用量" title="上下文用量" data-tour="tour-agent-context-trigger">
          <svg class="agent-panel-context-ring" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" data-ap-context-ring data-state="empty">
            <circle class="agent-panel-context-ring-bg" cx="8" cy="8" r="7"></circle>
            <circle class="agent-panel-context-ring-fg" cx="8" cy="8" r="7" data-ap-context-ring-fg transform="rotate(-90 8 8)"></circle>
          </svg>
          <span class="agent-panel-meta" data-ap-context-metric>—</span>
        </button>
        <button type="button" class="agent-panel-chat-chip-btn" data-ap-action="toggle-mode-pop" data-ap-mode-chip aria-haspopup="dialog" aria-expanded="false" title="权限模式（Shift+Tab 切换）" data-tour="tour-agent-mode-chip">自动</button>
        <button type="button" class="agent-panel-chat-chip-btn agent-panel-chat-model-btn" data-ap-action="toggle-model-pop" aria-haspopup="dialog" aria-expanded="false" title="模型与思考强度" data-tour="tour-agent-model-chip">
          <span class="agent-panel-chat-star">✳</span>
          <span class="agent-panel-chat-model-label" data-ap-model-label>默认模型</span>
          <span class="agent-panel-chat-effort-chip" data-ap-effort-label hidden></span>
        </button>
        <span class="agent-panel-chat-spacer"></span>
        <div class="agent-panel-chat-actions">
          <button type="button" class="agent-panel-chat-icon-btn agent-panel-chat-stop-btn" data-ap-action="stop" title="停止" aria-label="停止" hidden>${agentIcon('square')}</button>
          <button type="button" class="agent-panel-chat-icon-btn agent-panel-chat-send-btn" data-ap-action="send" title="发送" aria-label="发送" disabled><svg class="agent-panel-chat-send-icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg></button>
        </div>
      </div>
    </div>
    <div class="agent-panel-tab-undo" data-ap-tab-undo hidden role="status" aria-live="polite">
      <span class="agent-panel-tab-undo-text" data-ap-tab-undo-text></span>
      <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-tab-undo-btn" data-ap-action="undo-close-tab" title="撤销关闭" aria-label="撤销关闭">撤销关闭</button>
    </div>
    <div class="agent-panel-notice" data-ap-notice role="status" aria-live="polite" hidden></div>
    <div class="agent-panel-tab-menu" data-ap-tab-menu role="menu" aria-label="标签操作菜单" hidden></div>
  </footer>
  <dialog class="dialog agent-panel-context-dialog" data-ap-context-panel aria-label="上下文用量" data-tour="tour-agent-context-dialog">
    <h2 class="agent-panel-context-dialog-title">上下文用量</h2>
    <div class="agent-panel-row">
      <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="context-refresh" data-ap-context-detail="summary">刷新（摘要）</button>
      <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="context-refresh" data-ap-context-detail="full">刷新（完整）</button>
    </div>
    <div class="agent-panel-context-content" data-ap-context-content></div>
  </dialog>
  <dialog class="dialog agent-panel-preview-dialog" data-ap-preview-dialog aria-label="图片预览" hidden>
    <div class="agent-panel-preview-head">
      <span class="agent-panel-preview-title" data-ap-preview-title></span>
      <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-preview-zoom" data-ap-action="preview-zoom" data-ap-preview-zoom title="切换缩放比例" aria-label="切换缩放比例">适应窗口</button>
      <a class="agent-panel-btn agent-panel-btn-small agent-panel-preview-download" data-ap-preview-download download aria-disabled="true" title="下载图片" aria-label="下载图片">下载</a>
      <button type="button" class="agent-panel-btn agent-panel-btn-small agent-panel-preview-close" data-ap-preview-close title="关闭预览" aria-label="关闭图片预览">关闭</button>
    </div>
    <div class="agent-panel-preview-body" data-ap-preview-body>
      <div class="agent-panel-preview-status agent-panel-meta" data-ap-preview-status></div>
      <img class="agent-panel-preview-img" data-ap-preview-img alt="" hidden>
    </div>
  </dialog>
  <dialog class="dialog agent-panel-confirm" data-ap-session-meta-dialog aria-label="重命名会话">
    <h2 class="agent-panel-title agent-panel-confirm-title">重命名会话</h2>
    <label class="agent-panel-row agent-panel-session-meta-field">
      <span class="agent-panel-meta">会话标题</span>
      <input type="text" class="agent-panel-input" data-ap-session-meta-title aria-label="会话标题" autocomplete="off">
    </label>
    <div class="agent-panel-error agent-panel-confirm-error" data-ap-session-meta-error role="alert" hidden></div>
    <div class="agent-panel-row agent-panel-confirm-actions">
      <button type="button" class="agent-panel-btn" data-ap-session-meta-cancel>取消</button>
      <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-session-meta-save>保存</button>
    </div>
  </dialog>
  <dialog class="dialog agent-panel-confirm" data-ap-session-delete-confirm aria-label="删除会话">
    <h2 class="agent-panel-title agent-panel-confirm-title">删除会话</h2>
    <div class="agent-panel-session-delete-text" data-ap-session-delete-text></div>
    <div class="agent-panel-row agent-panel-confirm-actions">
      <button type="button" class="agent-panel-btn" data-ap-session-delete-cancel>取消</button>
      <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-session-delete-confirm-ok>删除</button>
    </div>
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
    const providerList = PROVIDERS.map((item) => PROVIDER_LABELS[item] || item).join(' / ');
    hints.push(`未检测到 ${PROVIDER_LABELS[provider]} CLI：可在 设置 → 左侧栏「第三方插件」→ Agent 面板（${providerList}）→ ${PROVIDER_LABELS[provider]} 填写 CLI 路径，或到「安装与依赖」安装。`);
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

/* ---------------- 会话标签页（b-1359：草稿/覆盖两新建模式 + 徽标/重命名/拖拽/关闭撤销 + viewState 持久化） ---------------- */

function codePoints(value) {
  return Array.from(String(value == null ? '' : value));
}

/** 标签自定义名：trim、按 Unicode 码点上限 32、空串清为 null（与 claudian normalizeTabLabel 同口径）。 */
export function normalizeTabLabel(value) {
  const label = codePoints(String(value == null ? '' : value).trim())
    .slice(0, TAB_LABEL_MAX_LENGTH)
    .join('')
    .trim();
  return label.length > 0 ? label : null;
}

/** 展开标题截断：>32 码点时前 29 码点 + "..."（claudian EXPANDED_TITLE_MAX_LENGTH 同口径）。 */
export function truncateExpandedTitle(title) {
  const chars = codePoints(title == null ? '' : String(title));
  if (chars.length <= TAB_LABEL_MAX_LENGTH) return chars.join('');
  return `${chars.slice(0, TAB_LABEL_MAX_LENGTH - 3).join('')}...`;
}

/** 宽屏判定（用户拍板）：layout.rightPanelWidth / window.innerWidth ≥ 0.5；缺省按窄屏。 */
function isWideLayout() {
  const snapshot = readSnapshot();
  const layout = (snapshot && snapshot.layout) || {};
  const panelWidth = Number(layout.rightPanelWidth);
  if (!Number.isFinite(panelWidth) || panelWidth <= 0) return false;
  let windowWidth = 0;
  if (typeof window !== 'undefined' && Number.isFinite(Number(window.innerWidth))) {
    windowWidth = Number(window.innerWidth);
  }
  if ((!Number.isFinite(windowWidth) || windowWidth <= 0)
    && snapshot && snapshot.window && Number.isFinite(Number(snapshot.window.width))) {
    windowWidth = Number(snapshot.window.width);
  }
  if (!Number.isFinite(windowWidth) || windowWidth <= 0) return false;
  return (panelWidth / windowWidth) >= WIDE_LAYOUT_WIDTH_RATIO;
}

/** 标签条显隐：至少 2 个标签且非宽屏。 */
export function isTabBarVisible() {
  return uiState().tabs.length >= 2 && !isWideLayout();
}

function persistableTitle(title) {
  const chars = codePoints(title || '新会话');
  return chars.length > PERSIST_TITLE_MAX
    ? chars.slice(0, PERSIST_TITLE_MAX).join('')
    : chars.join('');
}

function buildPersistedViewState() {
  const tabs = ui.tabs.slice(0, MAX_OPEN_TABS).map((tab) => ({
    tabKey: String(tab.key || ''),
    title: persistableTitle(tab.title),
    label: tab.label ? normalizeTabLabel(tab.label) : null,
    provider: PROVIDERS.includes(tab.provider) ? tab.provider : 'claude',
    sessionId: tab.sessionId && SESSION_ID_RE.test(String(tab.sessionId)) ? String(tab.sessionId) : '',
    draft: Boolean(tab.draft || !tab.sessionId),
  })).filter((tab) => tab.tabKey);
  const expanded = ui.tabs
    .slice(0, MAX_OPEN_TABS)
    .filter((tab) => tab.expandedTitle !== false)
    .map((tab) => String(tab.key || ''))
    .filter((key) => tabs.some((item) => item.tabKey === key));
  ui.expandedTitleTabIds = expanded.slice();
  return {
    version: VIEW_STATE_VERSION,
    openTabs: tabs,
    activeTabKey: tabs.some((item) => item.tabKey === ui.activeTabKey)
      ? ui.activeTabKey
      : (tabs[0] ? tabs[0].tabKey : null),
    expandedTitleTabIds: expanded,
    nextTabSeq: Number.isFinite(Number(ui.tabSeq)) ? Math.max(0, Math.floor(Number(ui.tabSeq))) : 0,
    updatedAt: new Date().toISOString(),
  };
}

function cancelPersistTimer() {
  if (ui.saveTimer !== null) {
    clearTimeout(ui.saveTimer);
    ui.saveTimer = null;
  }
}

function schedulePersist(delay = TAB_SAVE_DEBOUNCE_MS) {
  const state = uiState();
  if (!state.viewState) return;
  if (state.hydrating) {
    /* hydrating 期间不保存；等恢复结束再补一次 debounce 保存，避免恢复期间的用户操作丢失 */
    state.persistDeferred = true;
    return;
  }
  cancelPersistTimer();
  ui.saveTimer = setTimeout(() => {
    ui.saveTimer = null;
    flushPersist();
  }, delay);
}

async function flushPersist() {
  const state = uiState();
  if (!state.viewState || state.hydrating) {
    cancelPersistTimer();
    return null;
  }
  cancelPersistTimer();
  const payload = buildPersistedViewState();
  try {
    await state.viewState.save(payload);
  } catch (error) {
    setNotice(`保存标签状态失败：${formatError(error)}`, true);
  }
  return payload;
}

function flushPersistNow() {
  if (!ui.viewState || ui.hydrating) return null;
  return flushPersist();
}

function decodePersistedTabs(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  if (raw.version !== VIEW_STATE_VERSION) return null;
  if (!Array.isArray(raw.openTabs)) return null;
  if (raw.openTabs.length > MAX_OPEN_TABS) return null;
  const expandedIds = Array.isArray(raw.expandedTitleTabIds)
    ? raw.expandedTitleTabIds.filter((id) => typeof id === 'string')
    : null;
  const expandedSet = expandedIds ? new Set(expandedIds) : null;
  const seen = new Set();
  const tabs = [];
  for (const item of raw.openTabs) {
    if (!item || typeof item !== 'object' || Array.isArray(item)) continue;
    const key = typeof item.tabKey === 'string' ? item.tabKey.trim() : '';
    if (!key || key.length > 64 || seen.has(key)) continue;
    if (!PROVIDERS.includes(item.provider)) continue;
    const rawSid = item.sessionId == null ? '' : String(item.sessionId);
    if (rawSid && !SESSION_ID_RE.test(rawSid)) continue;
    const label = typeof item.label === 'string' ? normalizeTabLabel(item.label) : null;
    const title = typeof item.title === 'string' && item.title.trim() ? item.title : NEW_CHAT_TITLE;
    seen.add(key);
    const hasSid = Boolean(rawSid);
    tabs.push({
      key,
      title,
      label,
      provider: item.provider,
      status: hasSid ? 'restored' : 'idle',
      sessionId: hasSid ? rawSid : '',
      draft: !hasSid,
      expandedTitle: expandedSet ? expandedSet.has(key) : false,
      snapshot: null,
      restored: hasSid,
      live: false,
    });
  }
  if (!tabs.length) return null;
  const activeRaw = typeof raw.activeTabKey === 'string' ? raw.activeTabKey : '';
  const activeTabKey = tabs.some((tab) => tab.key === activeRaw) ? activeRaw : tabs[0].key;
  let maxSeq = 0;
  tabs.forEach((tab) => {
    const match = /^ap-tab-(\d+)$/.exec(tab.key);
    if (match) maxSeq = Math.max(maxSeq, Number(match[1]) || 0);
  });
  const nextSeqRaw = Number(raw.nextTabSeq);
  const tabSeq = Number.isFinite(nextSeqRaw) ? Math.max(Math.floor(nextSeqRaw), maxSeq) : maxSeq;
  return {
    tabs,
    activeTabKey,
    tabSeq,
    expandedTitleTabIds: tabs.filter((tab) => tab.expandedTitle).map((tab) => tab.key),
  };
}

async function verifyRestoredSession(tab) {
  if (!tab.sessionId) return;
  let data = null;
  try {
    const body = await hostApi(`${BASE}/history?sessionId=${encodeURIComponent(tab.sessionId)}&limit=1`);
    data = body && body.data ? body.data : null;
  } catch (_) {
    data = null;
  }
  if (data && String(data.sessionId || '') === tab.sessionId) {
    tab.restored = true;
    tab.live = data.live === true;
    tab.status = tab.live ? 'inactive' : 'restored';
  } else {
    tab.sessionId = '';
    tab.draft = true;
    tab.restored = false;
    tab.live = false;
    tab.status = 'idle';
  }
}

async function hydrateTabsOnce() {
  const state = uiState();
  if (state.hydrateAttempted) return;
  state.hydrateAttempted = true;
  if (!state.viewState || typeof state.viewState.get !== 'function') return;
  if (state.tabs.length) return;
  state.hydrating = true;
  try {
    let envelope = null;
    try {
      envelope = await state.viewState.get();
    } catch (_) {
      envelope = null;
    }
    if (state.tabs.length) return;
    const raw = envelope && typeof envelope === 'object' && !Array.isArray(envelope)
      && Object.prototype.hasOwnProperty.call(envelope, 'state')
      ? envelope.state
      : envelope;
    const decoded = decodePersistedTabs(raw);
    if (!decoded) return;
    await Promise.all(decoded.tabs.map((tab) => verifyRestoredSession(tab)));
    if (state.tabs.length) return;
    state.tabs = decoded.tabs;
    state.tabSeq = Math.max(Number(state.tabSeq) || 0, decoded.tabSeq);
    state.expandedTitleTabIds = decoded.tabs.filter((tab) => tab.expandedTitle).map((tab) => tab.key);
    state.activeTabKey = decoded.activeTabKey;
    const active = decoded.tabs.find((tab) => tab.key === decoded.activeTabKey) || decoded.tabs[0];
    if (active) {
      state.activeTabKey = active.key;
      restoreTabRecord(active);
    }
    paint();
    autosizeComposer(findTabRoot());
    ensureActiveStream();
  } finally {
    state.hydrating = false;
    if (state.persistDeferred) {
      state.persistDeferred = false;
      schedulePersist();
    }
  }
  bootRestoreTicks = 0;
  try {
    await syncRestoredTabsLive();
  } catch (_) {
    /* ignore */
  }
}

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
  'queueBusyId',
  'queueBusyAction',
  /* b-1445：historyLoading 是在途瞬时态，不进 tab 快照（见 restoredHistoryInflight）。 */
  'historyNextBefore',
  'historyExhausted',
  'historyStatus',
  'navTocOpen',
  'directoryEntries',
  'directoryLoading',
  'directoryMessage',
  'pendingEchoes',
  'planFeedback',
  'linkedContext',
  'linkedContextPaused',
  'quotedContext',
  'quotedTabId',
  'quotedView',
  'sessionEventSeq',
];

function shortProviderLabel(provider) {
  if (provider === 'claude') return 'Claude';
  if (provider === 'codex') return 'Codex';
  if (provider === 'dsh') return 'dsh';
  if (provider === 'hermes') return 'Hermes';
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
  hermes: 'HERMES',
};

function clearActiveForTab() {
  const state = uiState();
  state.sessionId = '';
  state.session = null;
  state.models = [];
  state.status = '';
  state.sessionEventSeq = 0;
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
  state.queueBusyId = '';
  state.queueBusyAction = '';
  state.historyLoading = false;
  state.historyNextBefore = null;
  state.historyExhausted = false;
  state.historyStatus = '';
  state.navTocOpen = false;
  state.directoryEntries = [];
  state.directoryLoading = false;
  state.directoryMessage = '';
  state.pendingEchoes = [];
  state.planFeedback = {};
  resetSlashMenuState();
  resetLinkedContextPaused();
}

function snapshotActiveState() {
  const snap = {};
  TAB_STATE_FIELDS.forEach((key) => { snap[key] = ui[key]; });
  snap.questionDrafts = { ...(ui.questionDrafts || {}) };
  snap.planFeedback = { ...(ui.planFeedback || {}) };
  snap.pendingEchoes = Array.isArray(ui.pendingEchoes) ? ui.pendingEchoes.slice() : [];
  snap.directoryEntries = Array.isArray(ui.directoryEntries) ? ui.directoryEntries.slice() : [];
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
  if (!Array.isArray(ui.directoryEntries)) ui.directoryEntries = [];
  if (typeof ui.navTocOpen !== 'boolean') ui.navTocOpen = false;
  if (typeof ui.directoryLoading !== 'boolean') ui.directoryLoading = false;
  if (typeof ui.directoryMessage !== 'string') ui.directoryMessage = '';
  if (!ui.contextDetail) ui.contextDetail = 'summary';
  if (!ui.quotedContext || typeof ui.quotedContext !== 'object') ui.quotedContext = null;
  if (typeof ui.quotedTabId !== 'string') ui.quotedTabId = '';
  if (typeof ui.quotedView !== 'string') ui.quotedView = '';
  /* b-1445：在途 loading 状态不信任快照，按当前 sessionId 是否仍有首屏历史请求在途推导。 */
  ui.historyLoading = restoredHistoryInflight.has(String(ui.sessionId || ''));
}

function createTabRecord(provider, title) {
  const state = uiState();
  state.tabSeq += 1;
  return {
    key: `ap-tab-${state.tabSeq}`,
    title: String(title || NEW_CHAT_TITLE),
    label: null,
    provider: PROVIDERS.includes(provider) ? provider : 'claude',
    status: 'idle',
    sessionId: '',
    draft: false,
    expandedTitle: false,
    snapshot: null,
  };
}

function createDraftTabRecord(provider) {
  const tab = createTabRecord(provider, NEW_CHAT_TITLE);
  tab.draft = true;
  tab.sessionId = '';
  tab.label = null;
  /* E4 F01：新标签默认展开标题（claudian showTabTitlesByDefault），旧持久化标签保持原 expandedTitle。 */
  tab.expandedTitle = true;
  tab.snapshot = null;
  return tab;
}

function syncExpandedTitleIds() {
  const state = uiState();
  if (!Array.isArray(state.tabs)) return;
  state.expandedTitleTabIds = state.tabs
    .filter((tab) => tab && tab.expandedTitle !== false)
    .map((tab) => tab.key);
}

function syncActiveTabRecord() {
  const state = uiState();
  const tab = state.tabs.find((item) => item.key === state.activeTabKey);
  if (!tab) return;
  const before = JSON.stringify([
    tab.sessionId, tab.provider, tab.status, tab.title, tab.draft ? 1 : 0,
  ]);
  tab.sessionId = state.sessionId || '';
  if (state.sessionId) tab.draft = false;
  tab.provider = PROVIDERS.includes(state.provider) ? state.provider : tab.provider;
  tab.status = state.starting ? 'starting' : (state.status || '');
  if (state.session && state.session.title) tab.title = String(state.session.title);
  const after = JSON.stringify([
    tab.sessionId, tab.provider, tab.status, tab.title, tab.draft ? 1 : 0,
  ]);
  if (before !== after) schedulePersist();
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
  if (!state.sessionId && tab.sessionId) {
    state.sessionId = tab.sessionId;
    if (tab.restored) state.status = tab.status || (tab.live ? 'inactive' : 'restored');
  }
  /* b-1445：切回仍在途的恢复历史请求时保持 loading，否则解除（不沿用快照里的旧值）。 */
  state.historyLoading = restoredHistoryInflight.has(String(state.sessionId || ''));
  state.starting = false;
  state.stopping = false;
  state.busy = false;
  state.sending = false;
  state.interrupting = false;
}

function ensureActiveStream() {
  const state = uiState();
  if (!panelActive()) return;
  const active = state.tabs.find((item) => item.key === state.activeTabKey) || null;
  /* 恢复出的非 live 会话只保留引用，不自动开 SSE；live===true 才允许无 start 订阅 */
  const sseAllowed = !active || !active.restored || active.live === true;
  if (sseAllowed && state.sessionId && !state.sse && state.status !== 'stopped'
    && state.status !== 'error' && state.status !== 'restored') {
    openEventStream(state.sessionId, active ? active.key : state.activeTabKey);
  }
  if (sseAllowed && state.sessionId && capabilityEnabled('context')
    && !state.contextUsage && !state.contextLoading) {
    loadContextForSession(state.contextDetail || 'summary');
  }
  /* b-1443：非 live 恢复的当前标签只读最新一页历史填满消息区（不 start、不开 SSE）。 */
  if (!sseAllowed) maybeLoadRestoredHistory(active);
}

/* b-1443：恢复非 live 当前标签的首屏历史页大小（后端兼容范围 1..200）。 */
const RESTORED_HISTORY_LIMIT = 50;

/* b-1445：首屏恢复历史请求按 sessionId 记录在途；不随 tab 快照持久化，
 * 避免切走后响应被丢弃、快照里的 historyLoading=true 又永久挡住切回后的自动加载。 */
const restoredHistoryInflight = new Map();

function turnHasVisibleItems(turn) {
  return Boolean(turn && Array.isArray(turn.items) && turn.items.length > 0);
}

function maybeLoadRestoredHistory(active) {
  const state = uiState();
  if (!panelActive() || !active) return;
  if (active.restored !== true || active.live === true) return;
  const sid = String(state.sessionId || '');
  if (!sid) return;
  if (state.status !== 'restored') return;
  if (turnHasVisibleItems(state.turn)) return;
  if (state.historyNextBefore != null) return;
  if (state.historyExhausted || state.historyLoading || restoredHistoryInflight.has(sid)) return;
  void loadRestoredHistoryPage(sid);
}

async function loadRestoredHistoryPage(sid) {
  const state = uiState();
  if (state.historyLoading || restoredHistoryInflight.has(sid)) return;
  const request = { sid };
  restoredHistoryInflight.set(sid, request);
  state.historyLoading = true;
  state.historyStatus = '';
  paint();
  try {
    const body = await hostApi(
      `${BASE}/history?sessionId=${encodeURIComponent(sid)}&limit=${RESTORED_HISTORY_LIMIT}`,
    );
    if (state.sessionId !== sid) return;
    const data = (body && body.data) || {};
    const { events } = applyHistoryPage(state, data);
    if (!events.length && state.historyNextBefore == null) state.historyExhausted = true;
  } catch (error) {
    if (state.sessionId !== sid) return;
    /* 保守处理：失败不自动 start / 不抛错，置位 exhausted 防止反复重试。 */
    state.historyExhausted = true;
    state.historyStatus = `加载历史失败：${formatError(error)}`;
  } finally {
    if (restoredHistoryInflight.get(sid) === request) restoredHistoryInflight.delete(sid);
    if (state.sessionId === sid) {
      state.historyLoading = restoredHistoryInflight.has(sid);
      paint();
    }
  }
}

/* E4 F07③：后端启动恢复线程把上次退出时 live 的会话异步恢复为 live；前端 hydrate /
 * refreshState 后把 restored 非 live 标签同步为 live 并接上 SSE（短轮询最多 15s）。 */
let bootRestoreTimer = null;
let bootRestoreTicks = 0;

export async function syncRestoredTabsLive() {
  const state = uiState();
  let changed = false;
  for (const tab of state.tabs) {
    if (!tab || tab.restored !== true || tab.live === true) continue;
    const sid = tabSessionId(tab);
    if (!sid) continue;
    const live = await fetchSessionLive(sid);
    if (!live) continue;
    tab.live = true;
    tab.status = 'inactive';
    tab.restored = true;
    forgetBackgroundSession(sid);
    const record = findSessionRecord(sid);
    if (record) {
      record.live = true;
      record.background = false;
    }
    changed = true;
  }
  if (changed) {
    const active = state.tabs.find((item) => item.key === state.activeTabKey) || null;
    if (active && active.restored === true && active.live === true
      && tabSessionId(active) === String(state.sessionId || '')) {
      if (!state.sse && (state.status === 'restored' || state.status === 'inactive')) {
        state.status = 'inactive';
        ensureActiveStream();
      }
    }
    paint();
  }
  scheduleBootRestorePoll();
  return changed;
}

function scheduleBootRestorePoll() {
  const state = uiState();
  if (bootRestoreTimer !== null) return;
  const pending = state.tabs.some((tab) => tab && tab.restored === true && tab.live !== true && tabSessionId(tab));
  if (!pending || bootRestoreTicks >= 15) return;
  bootRestoreTimer = setTimeout(async () => {
    bootRestoreTimer = null;
    bootRestoreTicks += 1;
    try {
      await syncRestoredTabsLive();
    } catch (_) {
      /* ignore */
    }
  }, 1000);
  if (bootRestoreTimer && typeof bootRestoreTimer.unref === 'function') bootRestoreTimer.unref();
}

/* b-1362：关闭/覆盖标签后旧会话转入后台（不 stop）；有 sessionId 的才登记，避免无跟踪孤儿。 */
function registerBackgroundSession(sid, tab, source = 'closed') {
  const state = uiState();
  const sessionId = String(sid || '');
  if (!sessionId) return null;
  const now = Date.now();
  const entry = {
    sessionId,
    provider: PROVIDERS.includes(tab && tab.provider) ? tab.provider : (state.provider || 'claude'),
    title: String((tab && tab.title) || '新会话'),
    closedAt: now,
    at: now,
    source,
  };
  state.backgroundSessions[sessionId] = entry;
  return entry;
}

function forgetBackgroundSession(sid) {
  const sessionId = String(sid || '');
  if (!sessionId) return;
  if (ui.backgroundSessions && Object.prototype.hasOwnProperty.call(ui.backgroundSessions, sessionId)) {
    delete ui.backgroundSessions[sessionId];
  }
}

function markSessionStoppedInState(sid) {
  const state = uiState();
  const sessionId = String(sid || '');
  if (!sessionId) return;
  const sessions = state.stateData && Array.isArray(state.stateData.sessions)
    ? state.stateData.sessions : [];
  sessions.forEach((record) => {
    if (!record || String(record.id) !== sessionId) return;
    record.live = false;
    record.background = false;
    record.status = 'stopped';
  });
  state.tabs.forEach((tab) => {
    if (!tab || tabSessionId(tab) !== sessionId) return;
    tab.live = false;
    tab.status = 'stopped';
    if (tab.snapshot) tab.snapshot.status = 'stopped';
  });
}

function tabSessionId(tab) {
  if (!tab) return '';
  return String(tab.sessionId || (tab.snapshot && tab.snapshot.sessionId) || '');
}

async function fetchSessionLive(sid) {
  const sessionId = String(sid || '');
  if (!sessionId) return false;
  try {
    const body = await hostApi(`${BASE}/history?sessionId=${encodeURIComponent(sessionId)}&limit=1`);
    const data = body && body.data;
    return Boolean(data && String(data.sessionId || '') === sessionId && data.live === true);
  } catch (_) {
    return false;
  }
}

function ensureProviderReadyForNewTab(verb) {
  const state = uiState();
  if (!PROVIDERS.includes(state.provider)) {
    const def = currentSettings().ui && currentSettings().ui.defaultProvider;
    state.provider = PROVIDERS.includes(def) ? def : 'claude';
  }
  if (providerSettingsOf(currentSettings(), state.provider).enabled === false) {
    setNotice(`${PROVIDER_LABELS[state.provider] || state.provider} 已在设置中停用，请先在「Agent 面板设置」启用后再${verb || '新建'}。`, true);
    paint();
    return false;
  }
  return true;
}

function stashActiveTabSnapshot() {
  const state = uiState();
  const current = state.tabs.find((item) => item.key === state.activeTabKey);
  if (!current) return;
  current.sessionId = state.sessionId || '';
  if (state.sessionId) current.draft = false;
  current.provider = state.provider || current.provider;
  current.status = state.status || '';
  current.needsInput = activePendingInput();
  if (state.session && state.session.title) current.title = String(state.session.title);
  current.snapshot = snapshotActiveState();
}

/* 新建标签页（data-ap-action="new-session"）：空白草稿 tab，首条消息发送时才 start（不 POST start）。 */
function newSessionTab() {
  const state = uiState();
  if (state.starting || state.stopping || state.sending) {
    setNotice('当前会话正在启动/停止/发送，请稍候再新建标签页。', false);
    paint();
    return;
  }
  if (!ensureProviderReadyForNewTab('新建标签页')) return;
  if (state.tabs.length >= MAX_OPEN_TABS) {
    setNotice(`最多同时打开 ${MAX_OPEN_TABS} 个标签页，请先关闭一些标签。`, true);
    paint();
    return;
  }
  stashActiveTabSnapshot();
  closeEventStream();
  const tab = createDraftTabRecord(state.provider);
  state.tabs.push(tab);
  state.activeTabKey = tab.key;
  state.historyDrawerOpen = false;
  state.modePopOpen = false;
  state.modelPopOpen = false;
  resetSlashMenuState();
  clearActiveForTab();
  syncExpandedTitleIds();
  paint();
  autosizeComposer(findTabRoot());
  focusComposer(findTabRoot());
  schedulePersist();
}

/* 新建对话（data-ap-action="new-conversation"）：当前 tab 就地 rebind 空白草稿；旧会话不 stop，登记 backgroundSessions。 */
function newConversationInCurrentTab() {
  const state = uiState();
  if (state.starting || state.stopping || state.sending) {
    setNotice('当前会话正在启动/停止/发送，请稍候再新建对话。', false);
    paint();
    return;
  }
  if (!ensureProviderReadyForNewTab('新建对话')) return;
  let tab = state.tabs.find((item) => item.key === state.activeTabKey) || null;
  if (!tab) {
    if (state.tabs.length >= MAX_OPEN_TABS) {
      setNotice(`最多同时打开 ${MAX_OPEN_TABS} 个标签页，请先关闭一些标签。`, true);
      paint();
      return;
    }
    closeEventStream();
    tab = createDraftTabRecord(state.provider);
    state.tabs.push(tab);
    state.activeTabKey = tab.key;
    clearActiveForTab();
    syncExpandedTitleIds();
    paint();
    autosizeComposer(findTabRoot());
    focusComposer(findTabRoot());
    schedulePersist();
    return;
  }
  const oldSid = String(state.sessionId || tab.sessionId || '');
  if (oldSid) {
    registerBackgroundSession(oldSid, tab, 'overwritten');
  }
  closeEventStream();
  tab.sessionId = '';
  tab.draft = true;
  tab.status = 'idle';
  tab.title = NEW_CHAT_TITLE;
  tab.label = null;
  tab.snapshot = null;
  tab.restored = false;
  tab.live = false;
  tab.expandedTitle = true;
  state.modePopOpen = false;
  state.modelPopOpen = false;
  state.historyDrawerOpen = false;
  resetSlashMenuState();
  clearActiveForTab();
  syncExpandedTitleIds();
  paint();
  autosizeComposer(findTabRoot());
  focusComposer(findTabRoot());
  schedulePersist();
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
  stashActiveTabSnapshot();
  closeEventStream();
  state.activeTabKey = target.key;
  state.modePopOpen = false;
  state.modelPopOpen = false;
  state.historyDrawerOpen = false;
  resetSlashMenuState();
  restoreTabRecord(target);
  paint();
  autosizeComposer(findTabRoot());
  focusComposer(findTabRoot());
  ensureActiveStream();
  schedulePersist();
}

function pushClosedTab(tab, index, wasOnlyTab) {
  const state = uiState();
  state.closedTabs.push({
    tabKey: tab.key,
    index,
    label: tab.label || null,
    wasOnlyTab: Boolean(wasOnlyTab),
    sessionId: tab.sessionId || '',
    title: tab.title || '新会话',
    provider: tab.provider || 'claude',
    draft: Boolean(tab.draft),
    tab: { ...tab, snapshot: tab.snapshot || null },
  });
  while (state.closedTabs.length > MAX_CLOSED_TABS) state.closedTabs.shift();
}

function clearTabUndoTimer() {
  if (ui.tabUndoTimer !== null) {
    clearTimeout(ui.tabUndoTimer);
    ui.tabUndoTimer = null;
  }
}

function startTabUndoTimer() {
  clearTabUndoTimer();
  if (!ui.tabUndo) return;
  const remaining = Math.max(0, Number(ui.tabUndo.remainingMs) || 0);
  ui.tabUndo.deadline = Date.now() + remaining;
  ui.tabUndoTimer = setTimeout(() => {
    ui.tabUndoTimer = null;
    ui.tabUndo = null;
    paint();
  }, remaining);
}

function hideTabUndo() {
  clearTabUndoTimer();
  ui.tabUndo = null;
  paint();
}

function showTabUndo() {
  const state = uiState();
  const pending = state.closedTabs.length ? state.closedTabs[state.closedTabs.length - 1] : null;
  if (!pending) {
    hideTabUndo();
    return;
  }
  ui.tabUndo = {
    tabKey: pending.tabKey,
    remainingMs: TAB_UNDO_MS,
    deadline: Date.now() + TAB_UNDO_MS,
    hovered: false,
    focused: false,
  };
  startTabUndoTimer();
  paint();
}

function syncTabUndoPause() {
  if (!ui.tabUndo) return;
  const paused = ui.tabUndo.hovered || ui.tabUndo.focused;
  if (paused) {
    if (ui.tabUndoTimer !== null) {
      ui.tabUndo.remainingMs = Math.max(0, ui.tabUndo.deadline - Date.now());
      clearTabUndoTimer();
    }
  } else if (ui.tabUndoTimer === null) {
    startTabUndoTimer();
  }
}

function setTabUndoHover(value) {
  if (!ui.tabUndo) return;
  ui.tabUndo.hovered = Boolean(value);
  syncTabUndoPause();
}

function setTabUndoFocus(value) {
  if (!ui.tabUndo) return;
  ui.tabUndo.focused = Boolean(value);
  syncTabUndoPause();
}

async function undoLatestClosedTab() {
  const state = uiState();
  const entry = state.closedTabs.pop();
  if (!entry) {
    hideTabUndo();
    return;
  }
  if (state.tabs.some((tab) => tab.key === entry.tabKey)) {
    hideTabUndo();
    return;
  }
  if (state.tabs.length >= MAX_OPEN_TABS) {
    state.closedTabs.push(entry);
    setNotice(`最多同时打开 ${MAX_OPEN_TABS} 个标签页，请先关闭一些标签。`, true);
    paint();
    return;
  }
  const restoredTab = entry.tab && typeof entry.tab === 'object' ? { ...entry.tab } : null;
  if (!restoredTab) {
    hideTabUndo();
    return;
  }
  /* b-1362：撤销关闭时若会话仍 live，直接绑定同 sessionId 重开 SSE（不新建会话）；
   * 已非 live 则恢复引用/草稿并提示；草稿标签直接恢复，不发请求。 */
  let live = false;
  let sessionGone = false;
  if (restoredTab.sessionId) {
    live = await fetchSessionLive(restoredTab.sessionId);
    if (state.tabs.some((tab) => tab.key === entry.tabKey)) {
      hideTabUndo();
      return;
    }
    if (state.tabs.length >= MAX_OPEN_TABS) {
      state.closedTabs.push(entry);
      setNotice(`最多同时打开 ${MAX_OPEN_TABS} 个标签页，请先关闭一些标签。`, true);
      paint();
      return;
    }
    if (live) {
      restoredTab.restored = true;
      restoredTab.live = true;
      restoredTab.status = 'inactive';
      restoredTab.draft = false;
      forgetBackgroundSession(restoredTab.sessionId);
    } else {
      sessionGone = true;
      restoredTab.restored = true;
      restoredTab.live = false;
      restoredTab.status = 'restored';
      restoredTab.draft = false;
      forgetBackgroundSession(restoredTab.sessionId);
    }
  } else {
    restoredTab.draft = true;
    restoredTab.restored = false;
    restoredTab.live = false;
    restoredTab.status = 'idle';
  }
  const at = Math.max(0, Math.min(Number(entry.index) || 0, state.tabs.length));
  state.tabs.splice(at, 0, restoredTab);
  let becameActive = false;
  if (!state.activeTabKey || !state.tabs.some((tab) => tab.key === state.activeTabKey)) {
    state.activeTabKey = restoredTab.key;
    restoreTabRecord(restoredTab);
    becameActive = true;
  }
  syncExpandedTitleIds();
  hideTabUndo();
  if (becameActive) ensureActiveStream();
  if (sessionGone) {
    setNotice('会话已不在后台运行，已恢复标签引用。', false);
    paint();
  }
  schedulePersist();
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
  const wasOnlyTab = state.tabs.length === 1;
  if (key === state.activeTabKey) {
    record.sessionId = state.sessionId || record.sessionId || '';
    record.snapshot = snapshotActiveState();
    const sid = state.sessionId || record.sessionId || '';
    pushClosedTab(record, index, wasOnlyTab);
    /* b-1362：关闭标签只解绑，不 POST session/stop；旧会话留后台并登记 backgroundSessions。 */
    if (sid) registerBackgroundSession(sid, record, 'closed');
    closeEventStream();
    /* b-1421：关闭活动标签并切换/清空到目标标签前重置 slash 菜单状态（与 switchSessionTab 对齐），
     * 避免中键关闭（auxclick 不触发 root click 的外部关闭）把旧菜单泄漏到新标签。 */
    resetSlashMenuState();
    state.tabs.splice(index, 1);
    const next = state.tabs[Math.min(index, state.tabs.length - 1)] || null;
    if (next) {
      state.activeTabKey = next.key;
      restoreTabRecord(next);
      paint();
      autosizeComposer(findTabRoot());
      focusComposer(findTabRoot());
      ensureActiveStream();
    } else {
      state.activeTabKey = '';
      stopCheckTimer();
      clearActiveForTab();
      state.notice = '';
      state.noticeError = false;
      paint();
      autosizeComposer(findTabRoot());
      focusComposer(findTabRoot());
    }
    syncExpandedTitleIds();
    showTabUndo();
    schedulePersist();
    return;
  }
  pushClosedTab(record, index, wasOnlyTab);
  const sid = tabSessionId(record);
  state.tabs.splice(index, 1);
  if (sid) registerBackgroundSession(sid, record, 'closed');
  syncExpandedTitleIds();
  showTabUndo();
  paint();
  focusComposer(findTabRoot());
  schedulePersist();
}

function beginTabRename(tabKey) {
  const state = uiState();
  if (!state.tabs.some((tab) => tab.key === tabKey)) return;
  state.renamingTabKey = tabKey;
  paint();
  const root = findTabRoot();
  if (root && typeof root.querySelector === 'function') {
    const input = root.querySelector(`[data-ap-tab-label-input="${tabKey}"]`);
    if (input && typeof input.focus === 'function') input.focus();
    if (input && typeof input.select === 'function') input.select();
  }
}

function commitTabRename(tabKey, value) {
  const state = uiState();
  const tab = state.tabs.find((item) => item.key === tabKey);
  if (!tab) {
    state.renamingTabKey = '';
    paint();
    return;
  }
  tab.label = normalizeTabLabel(value);
  if (state.renamingTabKey === tabKey) state.renamingTabKey = '';
  paint();
  schedulePersist();
}

function cancelTabRename() {
  ui.renamingTabKey = '';
  paint();
}

function toggleTabExpanded(tabKey) {
  const state = uiState();
  const tab = state.tabs.find((item) => item.key === tabKey);
  if (!tab) return;
  tab.expandedTitle = tab.expandedTitle === false;
  syncExpandedTitleIds();
  paint();
  schedulePersist();
}

export function moveTab(tabKey, beforeKey) {
  const state = uiState();
  const from = state.tabs.findIndex((tab) => tab.key === tabKey);
  if (from < 0) return false;
  if (beforeKey === tabKey) return false;
  const item = state.tabs[from];
  const rest = state.tabs.filter((_, index) => index !== from);
  let insertAt = -1;
  if (beforeKey) insertAt = rest.findIndex((tab) => tab.key === beforeKey);
  if (insertAt < 0) insertAt = rest.length;
  rest.splice(insertAt, 0, item);
  state.tabs = rest;
  paint();
  schedulePersist();
  return true;
}

function paintTabUndo(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const toast = root.querySelector('[data-ap-tab-undo]');
  if (!toast) return;
  const pending = ui.closedTabs.length ? ui.closedTabs[ui.closedTabs.length - 1] : null;
  const show = Boolean(ui.tabUndo && pending && pending.tabKey === ui.tabUndo.tabKey);
  toast.hidden = !show;
  const textEl = root.querySelector('[data-ap-tab-undo-text]');
  if (textEl) {
    textEl.textContent = show
      ? `已关闭标签「${pending.label || pending.title || '新会话'}」`
      : '';
  }
}

/* E4 F01：tab 状态（四档枚举 action-required > running > error > unread）。 */
export function tabIndicatorKind(tab) {
  if (!tab) return null;
  const active = tab.key === ui.activeTabKey;
  const kinds = [];
  if (tabNeedsInput(tab)) kinds.push('action-required');
  if (active) {
    if (ui.starting || sessionRunning()) kinds.push('running');
    if (ui.status === 'error') kinds.push('error');
    return pickSessionIndicatorKind(kinds);
  }
  const sid = tabSessionId(tab);
  const record = findSessionRecord(sid) || {};
  if (tab.status === 'running' || tab.status === 'starting') kinds.push('running');
  if (record.live === true && (record.status === 'running' || record.status === 'starting')) {
    kinds.push('running');
  }
  if (record.status === 'error' || tab.status === 'error') kinds.push('error');
  const attention = record.attention && typeof record.attention === 'object' ? record.attention : null;
  if (attention && (attention.kind === 'error' || attention.outcome === 'error')) kinds.push('error');
  if (attention && attention.kind !== 'error' && attention.outcome !== 'error') kinds.push('unread');
  return pickSessionIndicatorKind(kinds);
}

function paintTabs(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const box = root.querySelector('[data-ap-tabs]');
  const visible = isTabBarVisible();
  if (!box) return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if ('hidden' in box) box.hidden = !visible;
  if (!doc) return;
  const sig = JSON.stringify([
    ui.activeTabKey,
    visible,
    ui.renamingTabKey,
    ui.tabs.map((tab, index) => [
      tab.key, tab.title, tab.label || '', tab.status, tab.sessionId ? 1 : 0,
      tab.provider, tab.draft ? 1 : 0, tab.expandedTitle !== false ? 1 : 0, index,
      tabNeedsInput(tab) ? 1 : 0,
      tabIndicatorKind(tab) || '',
    ]),
  ]);
  if (box.__apTabsSig === sig) return;
  box.__apTabsSig = sig;
  clearNode(box);
  ui.tabs.forEach((tab, index) => {
    const active = tab.key === ui.activeTabKey;
    const running = tab.status === 'running' || tab.status === 'starting';
    const attention = tabNeedsInput(tab);
    const indicatorKind = tabIndicatorKind(tab);
    const expanded = tab.expandedTitle !== false;
    const label = tab.label || null;
    const title = tab.title || NEW_CHAT_TITLE;
    const stateClasses = `${indicatorKind ? ` is-${indicatorKind}` : ''}${active ? ' is-active' : ''}`;
    const wrap = makeNode(
      doc,
      'div',
      `agent-panel-chat-tab${active ? ' on' : ''}${running ? ' running' : ''}${tab.draft ? ' draft' : ''}`
        + `${attention ? ' attention' : ''}${stateClasses}`,
    );
    wrap.dataset.apTabWrap = tab.key;
    wrap.dataset.apTabAttention = attention ? '1' : '0';
    wrap.dataset.apTabState = indicatorKind || '';
    if (ui.renamingTabKey === tab.key) {
      const input = makeNode(doc, 'input', 'agent-panel-chat-tab-label-input');
      input.type = 'text';
      input.value = label || '';
      input.placeholder = title;
      input.dataset.apTabLabelInput = tab.key;
      if (typeof input.setAttribute === 'function') {
        input.setAttribute('aria-label', '重命名标签页');
        input.setAttribute('title', '重命名标签页（Enter 提交，Escape 取消）');
        input.setAttribute('maxlength', String(TAB_LABEL_MAX_LENGTH));
      }
      if (typeof input.addEventListener === 'function') {
        input.addEventListener('keydown', (event) => {
          if (!event || event.isComposing) return;
          if (event.key === 'Enter') {
            if (typeof event.preventDefault === 'function') event.preventDefault();
            if (typeof event.stopPropagation === 'function') event.stopPropagation();
            commitTabRename(tab.key, input.value);
          } else if (event.key === 'Escape') {
            if (typeof event.preventDefault === 'function') event.preventDefault();
            if (typeof event.stopPropagation === 'function') event.stopPropagation();
            cancelTabRename();
          }
        });
        input.addEventListener('blur', () => {
          if (ui.renamingTabKey === tab.key) commitTabRename(tab.key, input.value);
        });
      }
      wrap.appendChild(input);
      const closeBtn = makeNode(doc, 'button', 'agent-panel-chat-tab-x', '×');
      closeBtn.type = 'button';
      closeBtn.dataset.apTabClose = tab.key;
      closeBtn.title = '关闭标签';
      closeBtn.setAttribute('aria-label', `关闭标签 ${label || title}`);
      wrap.appendChild(closeBtn);
      box.appendChild(wrap);
      return;
    }
    const mainBtn = makeNode(doc, 'button', 'agent-panel-chat-tab-btn');
    mainBtn.type = 'button';
    mainBtn.dataset.apTab = tab.key;
    mainBtn.dataset.apTabState = indicatorKind || '';
    mainBtn.setAttribute('role', 'tab');
    mainBtn.setAttribute('aria-selected', active ? 'true' : 'false');
    mainBtn.setAttribute('draggable', 'true');
    mainBtn.setAttribute('data-title-expanded', expanded ? 'true' : 'false');
    const stateLabel = indicatorKind ? `（${SESSION_INDICATOR_LABELS[indicatorKind]}）` : '';
    mainBtn.title = `${label ? `${label}（${title}）` : title}${stateLabel}`;
    mainBtn.setAttribute('aria-label', `标签 ${index + 1}：${label || title}${stateLabel}`);
    const badgeText = expanded ? (label || truncateExpandedTitle(title)) : String(index + 1);
    mainBtn.appendChild(makeNode(doc, 'span', 'agent-panel-chat-tab-title', badgeText));
    const closeBtn = makeNode(doc, 'button', 'agent-panel-chat-tab-x', '×');
    closeBtn.type = 'button';
    closeBtn.dataset.apTabClose = tab.key;
    closeBtn.title = '关闭标签';
    closeBtn.setAttribute('aria-label', `关闭标签 ${label || title}`);
    wrap.appendChild(mainBtn);
    wrap.appendChild(closeBtn);
    box.appendChild(wrap);
  });
}

/** b-1383：标签右键菜单四项；b-1448 默认显示序号，第二项改为「显示名称」开关（展开标题/收起序号）。 */
function tabMenuItemsFor(index, total) {
  const tab = ui.tabs[index] || null;
  const expanded = Boolean(tab && tab.expandedTitle !== false);
  return [
    { action: 'rename', label: '重命名标签…' },
    { action: 'toggle-title', label: '显示名称', checked: expanded },
    { action: 'move-left', label: '左移', disabled: index <= 0 },
    { action: 'close', label: '关闭标签', disabled: Number(total) <= 1 },
  ];
}

function paintTabMenu(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const box = root.querySelector('[data-ap-tab-menu]');
  if (!box) return;
  const menu = ui.tabMenu;
  const key = menu && menu.key ? String(menu.key) : '';
  const index = key ? ui.tabs.findIndex((tab) => tab.key === key) : -1;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!menu || index < 0 || !doc) {
    box.hidden = true;
    box.__apTabMenuSig = '';
    if (doc) clearNode(box);
    return;
  }
  const items = tabMenuItemsFor(index, ui.tabs.length);
  const sig = JSON.stringify([key, index, items]);
  if (box.__apTabMenuSig !== sig) {
    box.__apTabMenuSig = sig;
    clearNode(box);
    items.forEach((item) => {
      const btn = makeNode(doc, 'button', 'agent-panel-tab-menu-item');
      btn.type = 'button';
      btn.dataset.apTabMenuItem = item.action;
      btn.dataset.apTabMenuKey = key;
      btn.setAttribute('role', 'menuitem');
      if (item.disabled) {
        btn.disabled = true;
        btn.setAttribute('aria-disabled', 'true');
      }
      if (item.checked !== undefined) btn.setAttribute('aria-checked', item.checked ? 'true' : 'false');
      const check = makeNode(doc, 'span', 'agent-panel-tab-menu-check', item.checked ? '✓' : '');
      if (!item.checked) check.setAttribute('aria-hidden', 'true');
      btn.appendChild(check);
      btn.appendChild(makeNode(doc, 'span', 'agent-panel-tab-menu-label', item.label));
      box.appendChild(btn);
    });
  }
  box.hidden = false;
  let vw = 1024;
  let vh = 768;
  if (typeof window !== 'undefined' && window) {
    const w = Number(window.innerWidth);
    const h = Number(window.innerHeight);
    if (Number.isFinite(w) && w > 0) vw = w;
    if (Number.isFinite(h) && h > 0) vh = h;
  }
  const mw = Number(box.offsetWidth) > 0 ? Number(box.offsetWidth) : 168;
  const mh = Number(box.offsetHeight) > 0 ? Number(box.offsetHeight) : (items.length * 28 + 8);
  let x = Number(menu.x) || 0;
  let y = Number(menu.y) || 0;
  x = Math.max(4, Math.min(x, Math.max(4, vw - mw - 4)));
  y = Math.max(4, Math.min(y, Math.max(4, vh - mh - 4)));
  if (box.style) {
    box.style.left = `${x}px`;
    box.style.top = `${y}px`;
  }
}

function openTabMenu(key, x, y, trigger) {
  if (!key || !ui.tabs.some((tab) => tab.key === key)) return;
  ui.tabMenu = { key, x: Number(x) || 0, y: Number(y) || 0, trigger: trigger || null };
  paint();
  const root = findTabRoot();
  const box = root && typeof root.querySelector === 'function' ? root.querySelector('[data-ap-tab-menu]') : null;
  if (box && Array.isArray(box.children)) {
    const first = box.children.find((node) => node && !node.disabled);
    if (first && typeof first.focus === 'function') {
      try { first.focus(); } catch (_) { /* ignore */ }
    }
  }
}

function closeTabMenu(options = {}) {
  if (!ui.tabMenu) return false;
  const trigger = ui.tabMenu.trigger;
  ui.tabMenu = null;
  paint();
  if (options.restoreFocus && trigger && typeof trigger.focus === 'function') {
    try { trigger.focus(); } catch (_) { /* ignore */ }
  }
  return true;
}

function handleTabMenuAction(action) {
  const menu = ui.tabMenu;
  if (!menu) return;
  const key = String(menu.key || '');
  ui.tabMenu = null;
  if (action === 'rename') {
    beginTabRename(key);
    return;
  }
  if (action === 'toggle-title') {
    toggleTabExpanded(key);
    return;
  }
  if (action === 'move-left') {
    const index = ui.tabs.findIndex((tab) => tab.key === key);
    if (index > 0) {
      moveTab(key, ui.tabs[index - 1].key);
      return;
    }
    paint();
    return;
  }
  if (action === 'close') {
    closeSessionTab(key);
    return;
  }
  paint();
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
    focusPopoverTrigger(findTabRoot(), 'model');
    return;
  }
  const cfg = providerSettingsOf(currentSettings(), provider);
  const effortMap = cfg.effortByModel && typeof cfg.effortByModel === 'object' ? cfg.effortByModel : {};
  const prev = { model: selection.model, effort: selection.effort };
  const nextEffort = provider === 'hermes' ? '' : (nextModel ? String(effortMap[nextModel] || '') : '');
  const patch = { model: nextModel };
  const rollback = { model: prev.model, effort: prev.effort };
  selection.model = nextModel;
  if (provider !== 'hermes' && nextEffort !== prev.effort) {
    selection.effort = nextEffort;
    patch.effort = nextEffort;
  }
  ui.modelPopOpen = false;
  ui.touched[provider] = true;
  ui.effortPreview = null;
  applyLivePatch(patch, rollback);
  paint();
  focusPopoverTrigger(findTabRoot(), 'model');
}

function selectEffortValue(value) {
  const provider = ui.provider;
  if (provider === 'hermes') return;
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
    focusPopoverTrigger(findTabRoot(), 'mode');
    return;
  }
  selection.permissionMode = value;
  ui.modePopOpen = false;
  ui.touched[provider] = true;
  applyLivePatch({ permissionMode: value }, { permissionMode: prev });
  paint();
  focusPopoverTrigger(findTabRoot(), 'mode');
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
  const quoted = ui.quotedContext && typeof ui.quotedContext === 'object'
    ? clampLinkedContext(ui.quotedContext)
    : null;
  const paused = Boolean(ui.linkedContextPaused);
  const live = snapshot ? clampLinkedContext(deriveLinkedContext(snapshot)) : null;
  const context = quoted || live || (ui.linkedContext && typeof ui.linkedContext === 'object' ? ui.linkedContext : null);
  let hidden = false;
  let summaryText = '';
  let fullText = '';
  let badgeText = '';
  let showPause = false;
  let showResume = false;
  let showQuoteClear = false;
  if (quoted) {
    summaryText = `界面上下文（已引用）：${linkedContextChipSummary(quoted)}`;
    fullText = `界面上下文（已引用）：${linkedContextSummary(quoted)}`;
    badgeText = '已引用';
    showQuoteClear = true;
  } else if (baseHidden) {
    hidden = true;
  } else if (paused) {
    summaryText = context
      ? `界面上下文（已暂停）：${linkedContextChipSummary(context)}`
      : '界面上下文（已暂停）';
    fullText = context
      ? `界面上下文（已暂停）：${linkedContextSummary(context)}`
      : '界面上下文（已暂停）';
    badgeText = '已暂停';
    showResume = true;
  } else if (context) {
    summaryText = `界面上下文：${linkedContextChipSummary(context)}`;
    fullText = `界面上下文：${linkedContextSummary(context)}`;
    showPause = true;
  } else {
    hidden = true;
  }
  const mode = quoted ? 'quoted' : (paused ? 'paused' : 'live');
  const titleText = fullText ? (paused && !quoted ? `${fullText}（已暂停）` : fullText) : '';
  const sig = JSON.stringify([
    hidden, summaryText, titleText, badgeText, showPause, showResume, showQuoteClear, mode,
  ]);
  if (chip.__apChipSig === sig) return;
  chip.__apChipSig = sig;
  chip.hidden = hidden;
  chip.dataset.apMode = mode;
  chip.dataset.apState = quoted ? 'quoted' : (paused ? 'paused' : (context ? 'linked' : 'empty'));
  if (typeof chip.setAttribute === 'function') chip.setAttribute('title', titleText);
  if (!doc) return;
  clearNode(chip);
  if (hidden) return;
  const textNode = makeNode(doc, 'span', 'agent-panel-chip-text', summaryText);
  if (titleText) textNode.setAttribute('title', titleText);
  chip.appendChild(textNode);
  if (badgeText) chip.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-chip-badge', badgeText));
  if (showQuoteClear) {
    const quoteBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-chip-clear', '×');
    quoteBtn.type = 'button';
    quoteBtn.dataset.apQuoteClear = '';
    quoteBtn.setAttribute('aria-label', '取消引用');
    quoteBtn.setAttribute('title', '取消引用');
    chip.appendChild(quoteBtn);
  }
  if (showPause) {
    const pauseBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-chip-clear', '×');
    pauseBtn.type = 'button';
    pauseBtn.dataset.apChipClear = '';
    pauseBtn.setAttribute('aria-label', '本会话暂停附带界面上下文');
    pauseBtn.setAttribute('title', '本会话暂停附带界面上下文');
    chip.appendChild(pauseBtn);
  }
  if (showResume) {
    const resumeBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-chip-clear', '恢复');
    resumeBtn.type = 'button';
    resumeBtn.dataset.apChipResume = '';
    resumeBtn.setAttribute('aria-label', '恢复附带界面上下文');
    resumeBtn.setAttribute('title', '恢复附带界面上下文');
    chip.appendChild(resumeBtn);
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
      /* b-1501：窄栏横向滚动容器（与 Markdown 表格同一 class）。 */
      const scrollWrap = makeNode(doc, 'div', 'agent-panel-md-table-scroll');
      scrollWrap.appendChild(table);
      content.appendChild(scrollWrap);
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
    return { state: 'empty', metricText: '—', ringPct: null, message: '点击「刷新」读取上下文用量（摘要 / 完整）。', dialogTitle: '上下文用量' };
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

/* b-1401 093011：一轮结束后刷新上下文用量（contextSeq 防旧响应覆盖新值）。 */
function refreshContextAfterTurn(state) {
  if (!state || !state.sessionId || !capabilityEnabled('context')) return;
  refreshContext(state.contextDetail || 'summary');
}

function applyHistoryPage(state, data) {
  const events = Array.isArray(data.events) ? data.events : [];
  const added = prependHistoryEvents(state.turn, events);
  let nextBefore = data.nextBefore == null ? null : data.nextBefore;
  state.historyExhausted = data.hasMore === false;
  if (nextBefore === null && data.hasMore === true && events.length) {
    const minSeq = Math.min(...events.map((item) => (
      item && Number.isInteger(item.seq) ? item.seq : Number.MAX_SAFE_INTEGER
    )));
    if (Number.isFinite(minSeq) && minSeq < Number.MAX_SAFE_INTEGER) nextBefore = minSeq;
  }
  state.historyNextBefore = nextBefore;
  return { events, added };
}

/* b-1383：去掉更早历史按钮后，保留分页加载能力供对话目录定位 / 测试直接调用（不挂任何按钮）。 */
export async function loadEarlierHistory() {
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
    const { events, added } = applyHistoryPage(state, data);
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

/* ---------------- b-1348：Conversation directory 悬浮导航组 + 对话目录 ---------------- */

function updateNavVisibility(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const eventsBox = root.querySelector('[data-ap-events]');
  const nav = root.querySelector('[data-ap-nav]');
  if (!nav) return;
  const scrollHeight = eventsBox ? Number(eventsBox.scrollHeight || 0) : 0;
  const clientHeight = eventsBox ? Number(eventsBox.clientHeight || 0) : 0;
  const visible = Boolean(eventsBox) && scrollHeight > clientHeight + 50;
  if (nav.classList && typeof nav.classList.toggle === 'function') {
    nav.classList.toggle('visible', visible);
  } else {
    nav.className = visible ? 'agent-panel-nav-sidebar visible' : 'agent-panel-nav-sidebar';
  }
}

function paintNavSidebar(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const state = uiState();
  updateNavVisibility(root);
  const tocBtn = root.querySelector('[data-ap-action="nav-toc"]');
  if (tocBtn) tocBtn.setAttribute('aria-expanded', state.navTocOpen ? 'true' : 'false');
  const tocPopover = root.querySelector('[data-ap-toc-popover]');
  if (tocPopover) tocPopover.hidden = !state.navTocOpen;
  if (!state.navTocOpen) return;
  const listEl = root.querySelector('[data-ap-toc-list]');
  const statusEl = root.querySelector('[data-ap-toc-status]');
  if (statusEl) {
    statusEl.textContent = state.directoryMessage
      || (state.directoryLoading ? '正在读取对话目录…' : '');
  }
  if (!listEl) return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc) return;
  const entries = Array.isArray(state.directoryEntries) ? state.directoryEntries : [];
  const sig = JSON.stringify([
    state.directoryLoading,
    state.directoryMessage,
    entries.map((entry) => [entry.seq, entry.title, entry.loaded, entry.key]),
  ]);
  if (listEl.__apTocSig === sig) return;
  listEl.__apTocSig = sig;
  clearNode(listEl);
  if (!entries.length) {
    listEl.appendChild(makeNode(
      doc,
      'div',
      'agent-panel-nav-toc-empty',
      state.directoryLoading ? '正在读取对话目录…' : '此对话中暂无用户提示词',
    ));
    return;
  }
  entries.forEach((entry, index) => {
    const btn = makeNode(doc, 'button', 'agent-panel-nav-toc-item', `${index + 1}. ${entry.title}`);
    btn.type = 'button';
    btn.title = entry.title;
    // b-1351：点击委托用 [data-ap-toc-item] 匹配，渲染必须输出该属性（DOMStringMap 同步到 attribute）
    btn.dataset.apTocItem = '1';
    if (typeof btn.setAttribute === 'function') btn.setAttribute('data-ap-toc-item', '1');
    if (entry.seq !== null && entry.seq !== undefined) btn.dataset.apTocSeq = String(entry.seq);
    if (entry.key) btn.dataset.apTocKey = String(entry.key);
    listEl.appendChild(btn);
  });
}

function collectLoadedDirectoryEntries() {
  const state = uiState();
  return buildConversationDirectory(state.turn ? state.turn.items : [], []);
}

async function toggleDirectory() {
  const state = uiState();
  if (state.navTocOpen) {
    state.navTocOpen = false;
    state.directoryMessage = '';
    paint();
    return;
  }
  state.navTocOpen = true;
  state.directoryMessage = '';
  state.directoryEntries = collectLoadedDirectoryEntries();
  const sid = state.sessionId;
  if (!sid) {
    paint();
    return;
  }
  state.directoryLoading = true;
  paint();
  try {
    const body = await hostApi(`${BASE}/history-directory?sessionId=${encodeURIComponent(sid)}`);
    if (state.sessionId !== sid) return;
    const data = (body && body.data) || {};
    const remote = Array.isArray(data.entries) ? data.entries : [];
    state.directoryEntries = buildConversationDirectory(state.turn ? state.turn.items : [], remote);
  } catch (error) {
    if (state.sessionId !== sid) return;
    state.directoryMessage = `读取对话目录失败：${formatError(error)}（仅显示已加载消息）`;
  } finally {
    if (state.sessionId === sid) {
      state.directoryLoading = false;
      paint();
    }
  }
}

async function loadHistoryUntilSeq(targetSeq) {
  const state = uiState();
  const sid = state.sessionId;
  if (!sid) return null;
  const findTarget = () => (state.turn.items || [])
    .find((item) => item && item.kind === 'user' && item.seq === targetSeq) || null;
  let guard = 0;
  while (state.sessionId === sid && guard < 60) {
    guard += 1;
    const hit = findTarget();
    if (hit) return hit;
    // b-1351：目标落在双侧窗口裁剪的中间省略段内——不按 before 向后翻旧页，而是定向抓回该段（before=target+1）
    if (findOmittedGap(state.turn, targetSeq)) {
      let body0;
      try {
        body0 = await hostApi(`${BASE}/history?sessionId=${encodeURIComponent(sid)}&limit=200&before=${encodeURIComponent(String(targetSeq + 1))}`);
      } catch (error) {
        if (state.sessionId === sid) {
          state.directoryMessage = `加载历史失败：${formatError(error)}`;
        }
        return null;
      }
      if (state.sessionId !== sid) return null;
      const data0 = (body0 && body0.data) || {};
      const events0 = Array.isArray(data0.events) ? data0.events : [];
      const restored = restoreOmittedHistory(state.turn, events0, targetSeq);
      const item0 = findTarget();
      if (item0) {
        state.historyStatus = `已加载历史（目标 seq=${targetSeq}）`;
        paint();
        return item0;
      }
      if (!restored) break;
      paint();
      continue;
    }
    const loadedSeqs = (state.turn.items || [])
      .filter((item) => item && item.kind === 'user' && Number.isInteger(item.seq))
      .map((item) => item.seq);
    const minLoaded = loadedSeqs.length ? Math.min(...loadedSeqs) : null;
    // 目标早于当前最早可见项（例如恢复定位时窗口前端被裁剪）：即使曾标记已到最早也要从当前最早项重翻
    if (minLoaded !== null && targetSeq < minLoaded) {
      state.historyExhausted = false;
      state.historyNextBefore = minLoaded;
    }
    if (state.historyExhausted) return null;
    const before = state.historyNextBefore || (state.turn && state.turn.firstSeq) || null;
    let url = `${BASE}/history?sessionId=${encodeURIComponent(sid)}&limit=200`;
    if (before !== null && before !== undefined) url += `&before=${encodeURIComponent(String(before))}`;
    let body;
    try {
      body = await hostApi(url);
    } catch (error) {
      if (state.sessionId === sid) {
        state.directoryMessage = `加载历史失败：${formatError(error)}`;
      }
      return null;
    }
    if (state.sessionId !== sid) return null;
    const data = (body && body.data) || {};
    const events = Array.isArray(data.events) ? data.events : [];
    const page = applyHistoryPage(state, data);
    if (!events.length) state.historyExhausted = true;
    const item = findTarget();
    if (item) {
      state.historyStatus = `已加载历史（目标 seq=${targetSeq}）`;
      paint();
      return item;
    }
    paint();
    if (!events.length || data.hasMore === false) {
      state.historyExhausted = true;
      return null;
    }
    if (page.added === 0 && state.historyNextBefore === before) return null;
  }
  return null;
}

async function revealDirectoryEntry(seq, key) {
  const state = uiState();
  state.navTocOpen = false;
  state.directoryMessage = '';
  const numericSeq = Number.isInteger(seq) ? seq : null;
  let item = null;
  if (numericSeq !== null) {
    item = (state.turn.items || []).find((it) => it && it.kind === 'user' && it.seq === numericSeq) || null;
  }
  if (!item && key) {
    item = (state.turn.items || []).find((it) => it && it.key === key) || null;
  }
  if (!item && numericSeq !== null) {
    state.directoryMessage = '正在加载历史…';
    paint();
    item = await loadHistoryUntilSeq(numericSeq);
    if (!item) {
      let message = (state.directoryMessage && state.directoryMessage !== '正在加载历史…')
        ? state.directoryMessage
        : '';
      if (!message) {
        const seqs = (state.turn.items || [])
          .filter((it) => it && it.kind === 'user' && Number.isInteger(it.seq))
          .map((it) => it.seq);
        const minSeq = seqs.length ? Math.min(...seqs) : null;
        const maxSeq = seqs.length ? Math.max(...seqs) : null;
        if (minSeq !== null && maxSeq !== null && numericSeq >= minSeq && numericSeq <= maxSeq) {
          // 位于已加载范围内部却缺失：属于折叠/省略段，不应误报 2000 条/2MB 截断
          message = '未找到该消息（该段历史可能已被折叠，请重新打开对话目录）';
        } else if (minSeq !== null && numericSeq < minSeq) {
          message = '未找到该消息（可能早于保留上限 2000 条 / 2MB，已被截断）';
        } else {
          message = '未找到该消息';
        }
      }
      state.historyStatus = message;
      setNotice(message, true);
      paint();
      return;
    }
  }
  /* b-1652：排队/取消/退回/失败的队列消息不在对话区，命中时给出提示而非「未找到目标消息节点」。 */
  if (item && isHiddenQueueItem(item)) {
    const message = '该消息未发送（排队中或已取消），不在对话中。';
    state.directoryMessage = message;
    state.historyStatus = message;
    setNotice(message, true);
    paint();
    return;
  }
  paint();
  const root = findTabRoot();
  const eventsBox = root ? root.querySelector('[data-ap-events]') : null;
  if (!eventsBox) return;
  const keyToFind = (item && item.key) || key || '';
  const safeKey = String(keyToFind).replace(/["\\]/g, '\\$&');
  const node = keyToFind && typeof eventsBox.querySelector === 'function'
    ? eventsBox.querySelector(`[data-ap-item="${safeKey}"]`)
    : null;
  if (!node) {
    setNotice('未找到目标消息节点。', true);
    return;
  }
  const top = typeof node.offsetTop === 'number' ? Math.max(node.offsetTop - 10, 0) : 0;
  if (typeof eventsBox.scrollTo === 'function') eventsBox.scrollTo({ top, behavior: 'smooth' });
  else if (typeof eventsBox.scrollTop === 'number') eventsBox.scrollTop = top;
}

function scrollEventsToEdge(direction) {
  const root = findTabRoot();
  const eventsBox = root ? root.querySelector('[data-ap-events]') : null;
  if (!eventsBox) return;
  const height = Number(eventsBox.scrollHeight || 0);
  const scrollToTop = (top) => {
    if (typeof eventsBox.scrollTo === 'function') eventsBox.scrollTo({ top, behavior: 'smooth' });
    else if (typeof eventsBox.scrollTop === 'number') eventsBox.scrollTop = top;
  };
  if (direction === 'prev' || direction === 'next') {
    const scrollTop = Number(eventsBox.scrollTop || 0);
    const threshold = 30;
    const nodes = typeof eventsBox.querySelectorAll === 'function'
      ? Array.from(eventsBox.querySelectorAll('.agent-panel-msg-user'))
      : [];
    const candidates = nodes.filter((node) => node && typeof node.offsetTop === 'number');
    const target = direction === 'prev'
      ? candidates.slice().reverse().find((node) => node.offsetTop < scrollTop - threshold)
      : candidates.find((node) => node.offsetTop > scrollTop + threshold);
    if (target) scrollToTop(Math.max(target.offsetTop - 10, 0));
    else scrollToTop(direction === 'prev' ? 0 : height);
    return;
  }
  scrollToTop(direction === 'top' ? 0 : height);
}

function upsertSessionRecord(record) {
  if (!record || typeof record !== 'object' || !record.id) return;
  if (!ui.stateData || typeof ui.stateData !== 'object') ui.stateData = { sessions: [] };
  if (!Array.isArray(ui.stateData.sessions)) ui.stateData.sessions = [];
  const list = ui.stateData.sessions.filter((item) => item && item.id !== record.id);
  list.unshift(record);
  ui.stateData.sessions = list;
}

/* ---------------- b-1358：历史管理（项目分组 / 搜索 / 行操作） ---------------- */

export function sessionProjectLabel(record) {
  const raw = record && typeof record === 'object' ? String(record.project || '').trim() : '';
  if (raw) return raw;
  const cwd = record && typeof record === 'object' ? String(record.cwd || '').trim() : '';
  if (!cwd) return '全局 Agent';
  const cleaned = cwd.replace(/[\\/]+$/, '');
  if (/^[A-Za-z]:$/.test(cleaned)) return cwd;
  const parts = cleaned.split(/[\\/]/);
  const name = parts[parts.length - 1] || '';
  return name || cwd || '全局 Agent';
}

export function groupSessionsByProject(sessions) {
  const list = Array.isArray(sessions) ? sessions : [];
  const groups = new Map();
  list.forEach((record) => {
    if (!record || typeof record !== 'object') return;
    const sid = String(record.id || record.sessionId || '');
    if (!sid) return;
    const project = sessionProjectLabel(record);
    if (!groups.has(project)) groups.set(project, { project, sessions: [], updatedAt: 0 });
    const group = groups.get(project);
    group.sessions.push(record);
    const ts = Number(record.updatedAt) || 0;
    if (ts > group.updatedAt) group.updatedAt = ts;
  });
  const out = Array.from(groups.values());
  out.forEach((group) => {
    group.sessions.sort((a, b) => (Number(b.updatedAt) || 0) - (Number(a.updatedAt) || 0));
  });
  out.sort((a, b) => {
    if (b.updatedAt !== a.updatedAt) return b.updatedAt - a.updatedAt;
    if (a.project < b.project) return -1;
    if (a.project > b.project) return 1;
    return 0;
  });
  return out;
}

function makeTextNode(doc, text) {
  if (doc && typeof doc.createTextNode === 'function') return doc.createTextNode(String(text));
  return makeNode(doc, 'span', '', text);
}

function appendHighlightedText(doc, parent, text, terms) {
  const source = String(text == null ? '' : text);
  if (!source) return;
  const list = (Array.isArray(terms) ? terms : [])
    .map((term) => String(term || '').toLowerCase())
    .filter(Boolean);
  if (!list.length) {
    parent.appendChild(makeTextNode(doc, source));
    return;
  }
  const lower = source.toLowerCase();
  let cursor = 0;
  while (cursor < source.length) {
    let bestIndex = -1;
    let bestLen = 0;
    for (const term of list) {
      const idx = lower.indexOf(term, cursor);
      if (idx < 0) continue;
      if (bestIndex < 0 || idx < bestIndex || (idx === bestIndex && term.length > bestLen)) {
        bestIndex = idx;
        bestLen = term.length;
      }
    }
    if (bestIndex < 0) {
      parent.appendChild(makeTextNode(doc, source.slice(cursor)));
      break;
    }
    if (bestIndex > cursor) {
      parent.appendChild(makeTextNode(doc, source.slice(cursor, bestIndex)));
    }
    parent.appendChild(makeNode(
      doc,
      'mark',
      'agent-panel-session-hit-mark',
      source.slice(bestIndex, bestIndex + bestLen),
    ));
    cursor = bestIndex + bestLen;
  }
}

function findSessionRecord(sid) {
  const id = String(sid || '');
  if (!id) return null;
  const sessions = ui.stateData && Array.isArray(ui.stateData.sessions) ? ui.stateData.sessions : [];
  const found = sessions.find((item) => item && item.id === id);
  if (found) return found;
  const results = Array.isArray(ui.sessionSearchResults) ? ui.sessionSearchResults : [];
  return results.find((item) => item && String(item.sessionId || item.id || '') === id) || null;
}

/* ---------------- b-1435：历史行状态标注 / 待输入 attention / 打开态 ---------------- */

function activePendingInput() {
  return Boolean(ui.turn && ui.turn.pending && Object.keys(ui.turn.pending).length > 0);
}

function snapshotPendingInput(snapshot) {
  const snap = snapshot && typeof snapshot === 'object' ? snapshot : null;
  const turn = snap && snap.turn && typeof snap.turn === 'object' ? snap.turn : null;
  return Boolean(turn && turn.pending && Object.keys(turn.pending).length > 0);
}

function sessionOpenState(sid) {
  const state = uiState();
  const id = String(sid || '');
  if (!id) return 'closed';
  const activeTab = state.tabs.find((tab) => tab && tab.key === state.activeTabKey) || null;
  if (id === String(state.sessionId || '') || (activeTab && tabSessionId(activeTab) === id)) {
    return 'current';
  }
  if (state.tabs.some((tab) => tab && tab.key !== state.activeTabKey && tabSessionId(tab) === id)) {
    return 'open';
  }
  return 'closed';
}

function openTabForSession(sid, options = {}) {
  const id = String(sid || '');
  if (!id) return null;
  const state = uiState();
  return state.tabs.find((tab) => {
    if (!tab || tabSessionId(tab) !== id) return false;
    if (options.includeActive === false && tab.key === state.activeTabKey) return false;
    return true;
  }) || null;
}

function tabNeedsInput(tab) {
  if (!tab) return false;
  if (tab.key === ui.activeTabKey) return activePendingInput();
  const sid = tabSessionId(tab);
  if (sid) {
    const record = findSessionRecord(sid);
    if (record && typeof record.needsInput === 'boolean') return record.needsInput === true;
  }
  if (typeof tab.needsInput === 'boolean') return tab.needsInput;
  return snapshotPendingInput(tab.snapshot);
}

function rowNeedsInput(record, sid, openState, openTab) {
  const state = uiState();
  if (openState === 'current' || (sid && sid === String(state.sessionId || ''))) {
    return activePendingInput();
  }
  if (openTab && tabNeedsInput(openTab)) return true;
  return Boolean(record && record.needsInput === true);
}

function syncActiveAttentionMeta() {
  const state = uiState();
  const pending = activePendingInput();
  const active = state.tabs.find((tab) => tab && tab.key === state.activeTabKey) || null;
  if (active) active.needsInput = pending;
  const sid = String(state.sessionId || '');
  if (!sid || !state.stateData || !Array.isArray(state.stateData.sessions)) return;
  state.stateData.sessions.forEach((record) => {
    if (record && record.id === sid) record.needsInput = pending;
  });
}

function syncInactiveTabsNeedsInput() {
  const state = uiState();
  const sessions = state.stateData && Array.isArray(state.stateData.sessions)
    ? state.stateData.sessions : [];
  state.tabs.forEach((tab) => {
    if (!tab || tab.key === state.activeTabKey) return;
    const sid = tabSessionId(tab);
    if (!sid) return;
    const record = sessions.find((item) => item && item.id === sid);
    if (record && typeof record.needsInput === 'boolean') tab.needsInput = record.needsInput === true;
  });
}

function activeSessionIsLive() {
  const state = uiState();
  const sid = String(state.sessionId || '');
  if (!sid) return false;
  const tab = state.tabs.find((item) => item && item.key === state.activeTabKey) || null;
  if (tab && tab.restored === true && tab.live !== true) return false;
  if (state.status === 'restored' || state.status === 'stopped' || state.status === 'error') return false;
  return true;
}

function markSessionBackgroundInState(sid) {
  const state = uiState();
  const id = String(sid || '');
  if (!id) return;
  const sessions = state.stateData && Array.isArray(state.stateData.sessions)
    ? state.stateData.sessions : [];
  sessions.forEach((record) => {
    if (!record || record.id !== id) return;
    record.live = true;
    record.background = true;
  });
}

function cancelSessionSearchRequest() {
  const state = ui;
  if (state.sessionSearchTimer !== null && state.sessionSearchTimer !== undefined) {
    try { clearTimeout(state.sessionSearchTimer); } catch (_) { /* ignore */ }
    state.sessionSearchTimer = null;
  }
  if (state.sessionSearchAbort) {
    try { state.sessionSearchAbort.abort(); } catch (_) { /* ignore */ }
    state.sessionSearchAbort = null;
  }
}

function resetSessionSearchState() {
  const state = ui;
  state.sessionSearchSeq += 1;
  cancelSessionSearchRequest();
  state.sessionSearchResults = [];
  state.sessionSearchMeta = null;
  state.sessionSearchLoading = false;
  state.sessionSearchError = '';
  state.sessionSearchVersion += 1;
}

async function performSessionSearch() {
  const state = ui;
  const q = String(state.sessionSearchQuery || '').trim();
  const seq = ++state.sessionSearchSeq;
  cancelSessionSearchRequest();
  if (!q) {
    state.sessionSearchResults = [];
    state.sessionSearchMeta = null;
    state.sessionSearchLoading = false;
    state.sessionSearchError = '';
    state.sessionSearchVersion += 1;
    paint();
    return;
  }
  const scope = state.sessionListScope || 'active';
  const archivedParam = scope === 'archived' ? '1' : (scope === 'pinned' ? 'all' : '0');
  const url = `${BASE}/session-search?q=${encodeURIComponent(q)}&archived=${archivedParam}&scope=all&limit=20`;
  let controller = null;
  if (typeof AbortController === 'function') {
    try {
      controller = new AbortController();
      state.sessionSearchAbort = controller;
    } catch (_) {
      controller = null;
    }
  }
  state.sessionSearchLoading = true;
  state.sessionSearchError = '';
  state.sessionSearchVersion += 1;
  paint();
  try {
    const options = { method: 'GET' };
    if (controller) options.signal = controller.signal;
    const body = await hostApi(url, options);
    if (seq !== state.sessionSearchSeq) return;
    const data = (body && body.data) || {};
    state.sessionSearchResults = Array.isArray(data.results) ? data.results : [];
    state.sessionSearchMeta = data;
    state.sessionSearchLoading = false;
    state.sessionSearchError = '';
    state.sessionSearchAbort = null;
    state.sessionSearchVersion += 1;
    paint();
  } catch (error) {
    if (seq !== state.sessionSearchSeq) return;
    if (error && (error.name === 'AbortError' || /abort/i.test(String(error.message || '')))) return;
    state.sessionSearchLoading = false;
    state.sessionSearchResults = [];
    state.sessionSearchMeta = null;
    state.sessionSearchError = `搜索会话失败：${formatError(error)}`;
    state.sessionSearchAbort = null;
    state.sessionSearchVersion += 1;
    paint();
  }
}

function handleSessionSearchInput(value, options = {}) {
  const state = uiState();
  const next = String(value == null ? '' : value);
  state.sessionSearchQuery = next;
  if (state.sessionSearchTimer !== null && state.sessionSearchTimer !== undefined) {
    try { clearTimeout(state.sessionSearchTimer); } catch (_) { /* ignore */ }
    state.sessionSearchTimer = null;
  }
  if (!next.trim()) {
    resetSessionSearchState();
    paint();
    return;
  }
  if (options.immediate) {
    performSessionSearch();
    return;
  }
  state.sessionSearchTimer = setTimeout(() => {
    state.sessionSearchTimer = null;
    performSessionSearch();
  }, SESSION_SEARCH_DEBOUNCE_MS);
}

function clearSessionSearch() {
  const state = uiState();
  state.sessionSearchQuery = '';
  resetSessionSearchState();
  const root = findTabRoot();
  const input = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-session-search]')
    : null;
  if (input && typeof input === 'object' && 'value' in input) input.value = '';
  paint();
}

function setSessionListScope(scope) {
  const next = String(scope || '');
  if (!['active', 'archived', 'pinned'].includes(next)) return;
  const state = uiState();
  state.sessionListScope = next;
  if (String(state.sessionSearchQuery || '').trim()) {
    performSessionSearch();
  } else {
    state.sessionSearchVersion += 1;
    paint();
  }
}

function updateLocalSessionMeta(sid, patch) {
  const state = uiState();
  const sessions = state.stateData && Array.isArray(state.stateData.sessions)
    ? state.stateData.sessions : [];
  sessions.forEach((record) => {
    if (record && record.id === sid) Object.assign(record, patch);
  });
  const results = Array.isArray(state.sessionSearchResults) ? state.sessionSearchResults : [];
  results.forEach((record) => {
    if (record && String(record.sessionId || record.id || '') === sid) Object.assign(record, patch);
  });
  if (state.session && state.session.id === sid) Object.assign(state.session, patch);
  state.sessionSearchVersion += 1;
}

async function postSessionMeta(sid, patch) {
  const response = await hostApi(`${BASE}/session/meta`, {
    method: 'POST',
    headers: JSON_HEADERS,
    body: JSON.stringify({ sessionId: sid, ...patch }),
  });
  const data = (response && response.data) || {};
  const session = data.session && typeof data.session === 'object' ? data.session : null;
  const keys = Array.isArray(data.updated) && data.updated.length
    ? data.updated
    : Object.keys(patch || {});
  const applied = {};
  keys.forEach((key) => {
    if (session && Object.prototype.hasOwnProperty.call(session, key)) {
      applied[key] = session[key];
    } else if (Object.prototype.hasOwnProperty.call(patch || {}, key)) {
      applied[key] = patch[key];
    }
  });
  return applied;
}

async function sessionMetaAction(sid, patch, dialogErrorEl) {
  const state = uiState();
  if (!sid || state.sessionActionBusy) return false;
  state.sessionActionBusy = true;
  paint();
  try {
    const applied = await postSessionMeta(sid, patch);
    state.sessionActionBusy = false;
    updateLocalSessionMeta(sid, applied);
    setNotice('', false);
    paint();
    return true;
  } catch (error) {
    state.sessionActionBusy = false;
    const message = `更新会话失败：${formatError(error)}`;
    if (dialogErrorEl) {
      dialogErrorEl.textContent = message;
      dialogErrorEl.hidden = false;
      if (typeof dialogErrorEl.setAttribute === 'function') {
        dialogErrorEl.setAttribute('role', 'alert');
      }
    }
    setNotice(message, true);
    paint();
    return false;
  }
}

function sessionDialogNode(selector) {
  if (typeof document === 'undefined' || !document || typeof document.querySelector !== 'function') return null;
  const root = findTabRoot();
  return root && typeof root.querySelector === 'function' ? root.querySelector(selector) : null;
}

function openSessionMetaDialog(sid) {
  const state = uiState();
  if (!sid || state.sessionActionBusy) return;
  const record = findSessionRecord(sid);
  if (!record) {
    setNotice('未找到该会话记录。', true);
    paint();
    return;
  }
  state.sessionMetaTargetId = sid;
  state.sessionMetaError = '';
  const root = findTabRoot();
  const input = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-session-meta-title]')
    : null;
  if (input) {
    input.value = String(record.title || sid);
    if (typeof input.focus === 'function') {
      try { input.focus(); } catch (_) { /* ignore */ }
    }
  }
  const errorEl = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-session-meta-error]')
    : null;
  if (errorEl) {
    errorEl.textContent = '';
    errorEl.hidden = true;
  }
  const panel = sessionDialogNode('[data-ap-session-meta-dialog]');
  if (panel) openContextDialogNode(panel);
}

function closeSessionMetaDialog() {
  const state = uiState();
  state.sessionMetaTargetId = '';
  state.sessionMetaError = '';
  const panel = sessionDialogNode('[data-ap-session-meta-dialog]');
  if (panel && panel.open) closeContextDialogNode(panel);
}

async function saveSessionRename() {
  const state = uiState();
  const sid = String(state.sessionMetaTargetId || '');
  if (!sid || state.sessionActionBusy) return;
  const root = findTabRoot();
  const input = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-session-meta-title]')
    : null;
  const errorEl = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-session-meta-error]')
    : null;
  const rawTitle = input ? String(input.value == null ? '' : input.value) : '';
  const title = rawTitle.trim();
  const showError = (message) => {
    if (errorEl) {
      errorEl.textContent = message;
      errorEl.hidden = false;
      if (typeof errorEl.setAttribute === 'function') errorEl.setAttribute('role', 'alert');
    }
    setNotice(message, true);
    paint();
  };
  if (!title) {
    showError('标题不能为空');
    return;
  }
  if (Array.from(title).length > SESSION_TITLE_MAX_LENGTH) {
    showError('标题过长（上限 200 字符）');
    return;
  }
  const ok = await sessionMetaAction(sid, { title }, errorEl);
  if (ok) {
    state.sessionMetaTargetId = '';
    state.sessionMetaError = '';
    const panel = sessionDialogNode('[data-ap-session-meta-dialog]');
    if (panel && panel.open) closeContextDialogNode(panel);
    paint();
  }
}

function openSessionDeleteDialog(sid) {
  const state = uiState();
  if (!sid || state.sessionActionBusy) return;
  const record = findSessionRecord(sid);
  if (!record) {
    setNotice('未找到该会话记录。', true);
    paint();
    return;
  }
  if (record.live === true) {
    setNotice('会话正在运行，暂时无法删除', true);
    paint();
    return;
  }
  state.sessionDeleteTargetId = sid;
  const root = findTabRoot();
  const textEl = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-session-delete-text]')
    : null;
  if (textEl) {
    const title = String(record.title || sid);
    textEl.textContent = `删除会话“${title}”？会话记录与历史消息将一并删除，无法恢复。`;
  }
  const panel = sessionDialogNode('[data-ap-session-delete-confirm]');
  if (panel) openContextDialogNode(panel);
}

function closeSessionDeleteDialog() {
  const state = uiState();
  state.sessionDeleteTargetId = '';
  const panel = sessionDialogNode('[data-ap-session-delete-confirm]');
  if (panel && panel.open) closeContextDialogNode(panel);
}

function removeLocalSession(sid) {
  const state = uiState();
  if (state.stateData && Array.isArray(state.stateData.sessions)) {
    state.stateData.sessions = state.stateData.sessions.filter((item) => !item || item.id !== sid);
  }
  if (Array.isArray(state.sessionSearchResults)) {
    state.sessionSearchResults = state.sessionSearchResults.filter(
      (item) => !item || String(item.sessionId || item.id || '') !== sid,
    );
  }
  state.sessionSearchVersion += 1;
}

async function confirmSessionDelete() {
  const state = uiState();
  const sid = String(state.sessionDeleteTargetId || '');
  if (!sid || state.sessionActionBusy) return;
  state.sessionActionBusy = true;
  paint();
  try {
    await hostApi(`${BASE}/session/delete`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid }),
    });
    state.sessionActionBusy = false;
    state.sessionDeleteTargetId = '';
    removeLocalSession(sid);
    const panel = sessionDialogNode('[data-ap-session-delete-confirm]');
    if (panel && panel.open) closeContextDialogNode(panel);
    setNotice('', false);
    paint();
    if (String(state.sessionSearchQuery || '').trim()) {
      performSessionSearch();
    }
  } catch (error) {
    state.sessionActionBusy = false;
    state.sessionDeleteTargetId = '';
    const panel = sessionDialogNode('[data-ap-session-delete-confirm]');
    if (panel && panel.open) closeContextDialogNode(panel);
    setNotice(`删除会话失败：${formatError(error)}`, true);
    paint();
  }
}

function buildSessionRow(doc, rawRecord, searchMode) {
  const record = rawRecord && typeof rawRecord === 'object' ? rawRecord : {};
  const sid = String(record.id || record.sessionId || '');
  const live = record.live === true;
  const background = live && record.background === true;
  const archived = record.archived === true;
  const isPinned = record.isPinned === true;
  /* b-1435：已打开/当前/运行中 标注 + 待输入 attention（未知/缺失按无标注处理）。 */
  const openState = sessionOpenState(sid);
  const openTab = openState === 'open' ? openTabForSession(sid, { includeActive: false }) : null;
  const running = live;
  const needsInput = rowNeedsInput(record, sid, openState, openTab);
  /* E4 F01：四档状态（action-required > running > error > unread），历史行纯 14px 图标 */
  const attention = record.attention && typeof record.attention === 'object' ? record.attention : null;
  const rowKinds = [];
  if (needsInput) rowKinds.push('action-required');
  if ((record.live === true && (record.status === 'running' || record.status === 'starting'))
    || (openState === 'current' && sessionRunning() && !ui.starting)) {
    rowKinds.push('running');
  } else if (live && record.status === 'running') {
    rowKinds.push('running');
  }
  if (record.status === 'error' || (attention && (attention.kind === 'error' || attention.outcome === 'error'))) {
    rowKinds.push('error');
  }
  if (attention && attention.kind !== 'error' && attention.outcome !== 'error') rowKinds.push('unread');
  const indicatorKind = pickSessionIndicatorKind(rowKinds);
  const row = makeNode(
    doc,
    'div',
    `agent-panel-session-row${openState === 'current' ? ' agent-panel-session-row-current' : ''}`
      + `${openState === 'open' ? ' agent-panel-session-row-open' : ''}`
      + `${needsInput ? ' agent-panel-session-row-attention' : ''}`
      + `${indicatorKind ? ` agent-panel-session-row-indicator-${indicatorKind}` : ''}`,
  );
  row.dataset.apSessionId = sid;
  row.dataset.apSessionOpenState = openState;
  row.dataset.apSessionRunning = running ? '1' : '0';
  row.dataset.apSessionIndicator = indicatorKind || '';
  row.setAttribute('data-ap-session-open-state', openState);
  row.setAttribute('data-ap-session-running', running ? '1' : '0');
  row.setAttribute('data-ap-session-indicator', indicatorKind || '');
  if (record.status) {
    row.dataset.apSessionStatus = String(record.status);
    row.setAttribute('data-ap-session-status', String(record.status));
  }
  if (needsInput) {
    row.dataset.apSessionNeedsInput = '1';
    row.setAttribute('data-ap-session-needs-input', '1');
  }
  const main = makeNode(doc, 'div', 'agent-panel-session-main');
  main.dataset.apSessionOpen = sid;
  main.setAttribute('data-ap-session-open', sid);
  main.setAttribute('role', 'button');
  main.setAttribute('tabindex', '0');
  const titleText = String(record.title || sid);
  main.setAttribute('aria-label', `打开会话 ${titleText}`);
  const titleRow = makeNode(doc, 'div', 'agent-panel-session-title-row');
  if (indicatorKind) {
    const indicator = makeNode(
      doc,
      'span',
      `agent-panel-session-status-indicator agent-panel-session-status-indicator--${indicatorKind}`,
      SESSION_INDICATOR_GLYPHS[indicatorKind],
    );
    indicator.dataset.apSessionIndicator = indicatorKind;
    const indicatorLabel = SESSION_INDICATOR_LABELS[indicatorKind];
    indicator.setAttribute('role', 'img');
    indicator.setAttribute('aria-label', indicatorLabel);
    indicator.title = indicatorLabel;
    titleRow.appendChild(indicator);
  }
  const titleEl = makeNode(doc, 'div', 'agent-panel-session-title');
  if (searchMode && record.titleMatched) {
    const searchTerms = (ui.sessionSearchMeta && Array.isArray(ui.sessionSearchMeta.terms))
      ? ui.sessionSearchMeta.terms : [];
    appendHighlightedText(doc, titleEl, titleText, searchTerms);
  } else {
    titleEl.textContent = titleText;
  }
  titleRow.appendChild(titleEl);
  main.appendChild(titleRow);
  main.appendChild(makeNode(doc, 'div', 'agent-panel-session-sub', formatSessionSubtitle(record, ui)));
  if (searchMode && Array.isArray(record.hits) && record.hits.length) {
    const fallbackTerms = (ui.sessionSearchMeta && Array.isArray(ui.sessionSearchMeta.terms))
      ? ui.sessionSearchMeta.terms : [];
    record.hits.forEach((hit) => {
      if (!hit || typeof hit !== 'object') return;
      const hitEl = makeNode(doc, 'div', 'agent-panel-session-hit');
      hitEl.dataset.apSessionHit = `${sid}:${hit.seq}`;
      hitEl.setAttribute('data-ap-session-hit', `${sid}:${hit.seq}`);
      if (hit.kind) hitEl.dataset.apSessionHitKind = String(hit.kind);
      const terms = Array.isArray(hit.matchedTerms) && hit.matchedTerms.length
        ? hit.matchedTerms : fallbackTerms;
      appendHighlightedText(doc, hitEl, String(hit.excerpt || ''), terms);
      main.appendChild(hitEl);
    });
  }
  if (searchMode && record.hitTruncated) {
    main.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '仅显示最新 5 处匹配'));
  }
  row.appendChild(main);

  const actions = makeNode(doc, 'div', 'agent-panel-session-actions');
  actions.dataset.apSessionMeta = sid;
  actions.setAttribute('data-ap-session-meta', sid);
  /* b-1435：claudian 同款 hover 行操作图标（新标签打开）；Generate title 无现成后端路径不做假按钮。 */
  if (openState === 'closed') {
    const openTabBtn = makeNode(doc, 'button', 'agent-panel-session-icon-btn', '⧉');
    openTabBtn.type = 'button';
    openTabBtn.dataset.apSessionOpenTab = sid;
    openTabBtn.setAttribute('data-ap-session-open-tab', sid);
    openTabBtn.title = '在新标签打开';
    openTabBtn.setAttribute('aria-label', `在新标签打开 ${titleText}`);
    if (ui.starting || ui.stopping || ui.sending) openTabBtn.disabled = true;
    actions.appendChild(openTabBtn);
  }
  /* E4 F07：完全移除手动终止会话入口——历史行（含后台会话）不再提供停止/结束按钮。 */
  const renameBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '重命名');
  renameBtn.type = 'button';
  renameBtn.dataset.apSessionRename = sid;
  renameBtn.title = '重命名';
  if (ui.sessionActionBusy) renameBtn.disabled = true;
  actions.appendChild(renameBtn);

  const archiveBtn = makeNode(
    doc,
    'button',
    'agent-panel-btn agent-panel-btn-small',
    archived ? '取消归档' : '归档',
  );
  archiveBtn.type = 'button';
  archiveBtn.dataset.apSessionArchive = sid;
  archiveBtn.dataset.apSessionArchived = archived ? '1' : '0';
  archiveBtn.title = archived ? '取消归档' : '归档';
  if (ui.sessionActionBusy) archiveBtn.disabled = true;
  actions.appendChild(archiveBtn);

  const pinBtn = makeNode(
    doc,
    'button',
    'agent-panel-btn agent-panel-btn-small',
    isPinned ? '取消置顶' : '置顶',
  );
  pinBtn.type = 'button';
  pinBtn.dataset.apSessionPin = sid;
  pinBtn.dataset.apSessionPinned = isPinned ? '1' : '0';
  pinBtn.title = isPinned ? '取消置顶' : '置顶';
  if (ui.sessionActionBusy) pinBtn.disabled = true;
  actions.appendChild(pinBtn);
  row.appendChild(actions);

  /* b-1448：删除改为行右上角小叉（row 直接子节点，避免点击被 [data-ap-session-open] 委托抢走）。 */
  const deleteBtn = makeNode(
    doc,
    'button',
    'agent-panel-session-icon-btn agent-panel-session-delete-x',
    '×',
  );
  deleteBtn.type = 'button';
  deleteBtn.dataset.apSessionDelete = sid;
  if (live) {
    deleteBtn.disabled = true;
    deleteBtn.title = '会话正在运行，暂时无法删除';
    deleteBtn.setAttribute('aria-label', `无法删除 ${titleText}：会话正在运行，暂时无法删除`);
  } else {
    deleteBtn.title = '删除会话';
    deleteBtn.setAttribute('aria-label', `删除会话 ${titleText}`);
    if (ui.sessionActionBusy) deleteBtn.disabled = true;
  }
  row.appendChild(deleteBtn);
  return row;
}

function paintSessions(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  const listEl = root.querySelector('[data-ap-sessions-list]');
  const countEl = root.querySelector('[data-ap-session-count]');
  const allSessions = ui.stateData && Array.isArray(ui.stateData.sessions)
    ? ui.stateData.sessions : [];
  const searchActive = Boolean(String(ui.sessionSearchQuery || '').trim());
  const scope = ['active', 'archived', 'pinned'].includes(ui.sessionListScope)
    ? ui.sessionListScope : 'active';

  const filterBtns = typeof root.querySelectorAll === 'function'
    ? root.querySelectorAll('[data-ap-session-filter]') : [];
  if (filterBtns && filterBtns.length) {
    Array.from(filterBtns).forEach((btn) => {
      const value = String((btn.dataset && btn.dataset.apSessionFilter) || '');
      const on = value === scope;
      if (typeof btn.setAttribute === 'function') btn.setAttribute('aria-pressed', on ? 'true' : 'false');
      if (btn.classList && typeof btn.classList.toggle === 'function') btn.classList.toggle('active', on);
    });
  }
  const groupBtn = root.querySelector('[data-ap-session-group-toggle]');
  if (groupBtn && typeof groupBtn.setAttribute === 'function') {
    groupBtn.setAttribute('aria-pressed', ui.sessionGroupByProject ? 'true' : 'false');
    if (groupBtn.classList && typeof groupBtn.classList.toggle === 'function') {
      groupBtn.classList.toggle('active', Boolean(ui.sessionGroupByProject));
    }
  }
  const searchInput = root.querySelector('[data-ap-session-search]');
  if (searchInput && typeof searchInput.setAttribute === 'function') {
    const placeholder = scope === 'archived' ? '搜索已归档会话' : '搜索会话';
    searchInput.setAttribute('placeholder', placeholder);
    if ('placeholder' in searchInput) searchInput.placeholder = placeholder;
  }

  let displayed = [];
  let searchMeta = null;
  if (searchActive) {
    const results = Array.isArray(ui.sessionSearchResults) ? ui.sessionSearchResults : [];
    displayed = scope === 'pinned'
      ? results.filter((item) => item && item.isPinned === true)
      : results.slice();
    searchMeta = ui.sessionSearchMeta;
  } else {
    displayed = allSessions.filter((record) => {
      if (!record || typeof record !== 'object' || !record.id) return false;
      const archived = record.archived === true;
      const pinned = record.isPinned === true;
      if (scope === 'archived') return archived;
      if (scope === 'pinned') return pinned;
      return !archived;
    });
  }
  if (countEl) countEl.textContent = String(displayed.length);
  if (!listEl || !doc) return;
  const sig = JSON.stringify([
    ui.sessionId, ui.activeTabKey, ui.starting, ui.stopping, ui.sending, ui.sseTabKey,
    ui.tabs.map((tab) => [tab.key, tab.sessionId || '', tabNeedsInput(tab) ? 1 : 0]),
    activePendingInput() ? 1 : 0,
    ui.sessionSearchQuery.trim(), ui.sessionSearchVersion, ui.sessionSearchLoading, ui.sessionSearchError,
    scope, ui.sessionGroupByProject ? 1 : 0, ui.sessionActionBusy ? 1 : 0,
    searchActive ? displayed.length : 0,
    searchMeta && searchMeta.scanned && searchMeta.scanned.truncated ? 1 : 0,
    displayed.map((item) => item && [
      item.id || item.sessionId, item.title, item.provider, item.status, item.historyCount, item.updatedAt,
      item.live ? 1 : 0, item.background ? 1 : 0, item.archived ? 1 : 0, item.isPinned ? 1 : 0,
      item.needsInput ? 1 : 0,
      item.project || '', item.matchCount || 0, item.hitTruncated ? 1 : 0,
      item.metadataOnly ? 1 : 0, item.metadataMatched ? 1 : 0, item.titleMatched ? 1 : 0,
      (item.matchedIn || []).join(','),
      (item.hits || []).map((hit) => [hit.seq, hit.endSeq, hit.excerpt, (hit.matchedTerms || []).join(',')]),
      item.linkedContext ? 1 : 0, item.contextInjected ? 1 : 0,
    ]),
  ]);
  if (listEl.__apSessionsSig === sig) return;
  listEl.__apSessionsSig = sig;
  clearNode(listEl);
  if (searchActive) {
    if (ui.sessionSearchLoading) {
      listEl.appendChild(makeNode(doc, 'div', 'agent-panel-empty', '搜索中…'));
      return;
    }
    if (ui.sessionSearchError) {
      const err = makeNode(
        doc,
        'div',
        'agent-panel-error agent-panel-session-search-error',
        ui.sessionSearchError,
      );
      err.setAttribute('role', 'alert');
      listEl.appendChild(err);
      return;
    }
    if (searchMeta && searchMeta.scanned && searchMeta.scanned.truncated) {
      listEl.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-meta agent-panel-session-truncated',
        '结果可能不完整（仅扫描最近 100 个会话 / 32MB）',
      ));
    }
    if (!displayed.length) {
      listEl.appendChild(makeNode(doc, 'div', 'agent-panel-empty', '没有匹配的会话'));
      return;
    }
  } else if (!displayed.length) {
    listEl.appendChild(makeNode(doc, 'div', 'agent-panel-empty', '暂无历史会话。'));
    return;
  }

  if (ui.sessionGroupByProject) {
    groupSessionsByProject(displayed).forEach((group) => {
      const header = makeNode(
        doc,
        'div',
        'agent-panel-session-group-title',
        `${group.project}（${group.sessions.length}）`,
      );
      header.dataset.apSessionGroup = group.project;
      header.setAttribute('data-ap-session-group', group.project);
      listEl.appendChild(header);
      group.sessions.forEach((record) => {
        listEl.appendChild(buildSessionRow(doc, record, searchActive));
      });
    });
    return;
  }
  displayed.forEach((record) => {
    listEl.appendChild(buildSessionRow(doc, record, searchActive));
  });
}

async function bindLiveSessionTab(provider, record, sid, options = {}) {
  const state = uiState();
  const preferNewTab = Boolean(options && options.preferNewTab);
  const activeTab = state.tabs.find((item) => item && item.key === state.activeTabKey) || null;
  const reuseActiveTab = options && options.reuseActiveTab ? options.reuseActiveTab : null;
  let tab = null;
  let reusedActive = false;
  if (reuseActiveTab) {
    tab = reuseActiveTab;
    reusedActive = true;
  } else if (!preferNewTab && activeTab && (
    activeTab.draft && !activeTab.sessionId && !activeTab.snapshot
  )) {
    tab = activeTab;
    reusedActive = true;
  } else {
    const closedIndex = state.closedTabs.findIndex((entry) => entry && entry.sessionId === sid && entry.tab);
    if (closedIndex >= 0) {
      const entry = state.closedTabs.splice(closedIndex, 1)[0];
      tab = { ...entry.tab };
    } else {
      if (state.tabs.length >= MAX_OPEN_TABS) {
        setNotice(`最多同时打开 ${MAX_OPEN_TABS} 个标签页，请先关闭一些标签。`, true);
        paint();
        return false;
      }
      tab = createTabRecord(provider, String((record && record.title) || '恢复的会话'));
    }
    if (activeTab && activeTab !== tab) stashActiveTabSnapshot();
  }
  /* b-1371 F1：切换 live 历史会话前先关闭旧 SSE（含旧 sseTabKey/重连定时器），
   * 否则单活动 SSE 语义下 ensureActiveStream 会因 ui.sse 非空跳过新 sessionId 的开流。 */
  closeEventStream();
  tab.provider = provider;
  tab.title = tab.title || String((record && record.title) || '恢复的会话');
  tab.sessionId = sid;
  tab.draft = false;
  tab.restored = true;
  tab.live = true;
  tab.status = 'inactive';
  if (!reusedActive && !state.tabs.includes(tab)) state.tabs.push(tab);
  state.activeTabKey = tab.key;
  state.historyDrawerOpen = false;
  state.modePopOpen = false;
  state.modelPopOpen = false;
  resetSlashMenuState();
  state.provider = provider;
  const selection = selectionFor(provider);
  if (record && record.model) selection.model = String(record.model);
  if (record && record.effort) selection.effort = String(record.effort);
  if (record && record.permissionMode) selection.permissionMode = String(record.permissionMode);
  state.touched[provider] = true;
  if (tab.snapshot && typeof tab.snapshot === 'object') {
    applyTabSnapshot(tab.snapshot);
    state.sessionId = sid;
    state.provider = provider;
  } else {
    clearActiveForTab();
    state.sessionId = sid;
    state.provider = provider;
    state.session = null;
    state.models = record && Array.isArray(record.models) ? record.models.slice() : [];
    state.status = 'inactive';
    resetTurnState(state.turn);
    resetLinkedContextPaused();
  }
  if (!state.sessionId) state.sessionId = sid;
  /* b-1445：applyTabSnapshot 推导后，按最终 sessionId 再校准在途 loading。 */
  state.historyLoading = restoredHistoryInflight.has(String(state.sessionId || ''));
  if (!state.status || state.status === 'stopped' || state.status === 'restored') state.status = 'inactive';
  tab.restored = true;
  tab.live = true;
  tab.status = 'inactive';
  state.starting = false;
  state.stopping = false;
  state.busy = false;
  state.sending = false;
  state.interrupting = false;
  forgetBackgroundSession(sid);
  if (record) {
    record.live = true;
    record.background = false;
  }
  paint();
  autosizeComposer(findTabRoot());
  ensureActiveStream();
  schedulePersist();
  return true;
}

async function resumeSession(sessionId, options = {}) {
  const state = uiState();
  const sid = String(sessionId || '');
  const preferNewTab = Boolean(options && options.preferNewTab);
  if (!sid || state.starting || state.stopping || state.sending) return false;
  if (state.resumingSid) return false;
  const sessions = state.stateData && Array.isArray(state.stateData.sessions)
    ? state.stateData.sessions : [];
  const record = sessions.find((item) => item && item.id === sid);
  if (!record) {
    setNotice('未找到该会话记录。', true);
    paint();
    return false;
  }
  const activeTab = state.tabs.find((item) => item && item.key === state.activeTabKey) || null;
  /* b-1443：当前标签是 restored 非 live 引用时可走恢复分支生成 live 会话；仅真正 live 的当前会话早退。 */
  const currentRestoredNonLive = Boolean(activeTab)
    && activeTab.restored === true && activeTab.live !== true && tabSessionId(activeTab) === sid;
  if (state.sessionId === sid && !currentRestoredNonLive) {
    setNotice('该会话已是当前会话。', false);
    paint();
    return true;
  }
  const existing = state.tabs.find((tab) => tab.key !== state.activeTabKey
    && tabSessionId(tab) === sid);
  if (existing) {
    /* E4 F07②：已打开但非 live 的恢复标签在点击历史行时切过去并自动 resume。 */
    if (existing.restored === true && existing.live !== true) {
      switchSessionTab(existing.key);
      return await resumeSession(sid, options);
    }
    switchSessionTab(existing.key);
    return true;
  }
  const provider = PROVIDERS.includes(record.provider) ? record.provider : state.provider;
  const backgroundEntry = state.backgroundSessions && state.backgroundSessions[sid];
  const live = record.live === true || (Boolean(backgroundEntry) && await fetchSessionLive(sid));
  if (live) {
    /* b-1362：后台 live 会话重开——绑定同 sessionId 重开 SSE，不 POST session/start 也不停止当前会话。 */
    return await bindLiveSessionTab(provider, record, sid, {
      preferNewTab,
      reuseActiveTab: currentRestoredNonLive ? activeTab : null,
    });
  }
  const oldSid = state.sessionId;
  closeEventStream();
  /* b-1435 F29：恢复非 live 历史会话不再停止当前 live 会话——旧会话留后台保活并登记 backgroundSessions。 */
  if (oldSid) {
    if (activeSessionIsLive()) {
      markSessionBackgroundInState(oldSid);
      const currentTab = state.tabs.find((item) => item && item.key === state.activeTabKey) || null;
      registerBackgroundSession(oldSid, currentTab || { provider: state.provider, title: '' }, 'overwritten');
    } else {
      forgetBackgroundSession(oldSid);
    }
  }
  forgetBackgroundSession(sid);
  const current = state.tabs.find((item) => item.key === state.activeTabKey);
  if (current && !currentRestoredNonLive) {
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
  let tab;
  if (currentRestoredNonLive && activeTab) {
    /* b-1443：当前 restored 非 live 标签就地复用（不新增标签），重置为待绑定后走 startSession。 */
    tab = activeTab;
    tab.provider = provider;
    tab.title = tab.title || String(record.title || '恢复的会话');
    tab.sessionId = '';
    tab.draft = false;
    tab.restored = false;
    tab.live = false;
    tab.status = 'idle';
    tab.snapshot = null;
    tab.needsInput = false;
  } else {
    tab = createTabRecord(provider, String(record.title || '恢复的会话'));
    state.tabs.push(tab);
  }
  state.activeTabKey = tab.key;
  state.historyDrawerOpen = false;
  paint();
  state.resumingSid = sid;
  try {
    return await startSession({
      // b-1290 F1：resumeSessionId 只用旧记录的 nativeSessionId（Claude --resume）；
      // 旧面板会话 id 通过 resumeFromSessionId 交给后端继承历史，禁止把 sess-... 当 --resume。
      resumeSessionId: nativeSessionId,
      resumeFromSessionId: sid,
      // b-1448：恢复时原地复用旧 sid（不再 fork 新会话/多一行历史）。
      reuseFromSessionId: sid,
      linkedContext: linked || undefined,
      cwd: record.cwd || '',
      provider,
    });
  } finally {
    if (ui.resumingSid === sid) ui.resumingSid = '';
  }
}

/* b-1435 F16：在新标签打开历史会话（强制新标签，不覆盖当前；当前 live 会话保活不停止）。 */
async function openSessionInNewTab(sessionId) {
  const state = uiState();
  const sid = String(sessionId || '');
  if (!sid || state.starting || state.stopping || state.sending) return;
  const existing = state.tabs.find((tab) => tab.key !== state.activeTabKey && tabSessionId(tab) === sid);
  if (existing) {
    switchSessionTab(existing.key);
    return;
  }
  await resumeSession(sid, { preferNewTab: true });
}

function formatAttachmentSize(size) {
  const n = Number(size);
  if (!Number.isFinite(n) || n <= 0) return '0 B';
  if (n < 1024) return `${Math.round(n)} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

/** b-1380：输入区底部发送/停止按钮互斥显隐与禁用态；b-1383：上传在途禁用发送。
 * E4 F07：停止按钮只在运行中显示（starting 阶段隐藏），点击只中断当前轮、不杀进程。 */
function paintComposerActions(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const sendBtn = root.querySelector('[data-ap-action="send"]');
  const stopBtn = root.querySelector('[data-ap-action="stop"]');
  const input = root.querySelector('[data-ap-input]');
  const showStop = !ui.starting && sessionRunning();
  const text = input ? String(input.value || '') : '';
  if (sendBtn) {
    sendBtn.hidden = showStop;
    sendBtn.disabled = !text.trim() || Boolean(ui.sending) || Number(ui.uploadingAttachments) > 0;
  }
  if (stopBtn) {
    stopBtn.hidden = !showStop;
    stopBtn.disabled = Boolean(ui.stopping) || Boolean(ui.interrupting);
  }
}

function attachmentDimsText(item) {
  const w = Number(item && item.width);
  const h = Number(item && item.height);
  if (Number.isFinite(w) && Number.isFinite(h) && w > 0 && h > 0) return `${Math.round(w)}×${Math.round(h)}`;
  return '';
}

/** b-1383：输入框内顶部附件 chips（横向滚动；无附件时整行 hidden）。
 * 图片 chip = 缩略图（本地 data URL 即时显示）+ 文件名 + W×H（可读尺寸时才显示）+ 移除 X，左键可点开预览；
 * 非图片 chip = 名称 + 大小 + 移除 X（左键无预览动作）。 */
function paintAttachments(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const box = root.querySelector('[data-ap-attachments]');
  if (!box) return;
  const list = Array.isArray(ui.attachments) ? ui.attachments : [];
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc) {
    box.hidden = !list.length;
    return;
  }
  clearNode(box);
  box.hidden = !list.length;
  list.forEach((item) => {
    const id = String(item.id || '');
    const name = String(item.name || '附件');
    const image = isImageAttachment(item);
    const chip = makeNode(doc, 'span', `agent-panel-attachment-chip${image ? ' agent-panel-attachment-chip-image' : ''}`);
    chip.dataset.apAttachment = id;
    chip.setAttribute('title', image
      ? `${name}${attachmentDimsText(item) ? `（${attachmentDimsText(item)}）` : ''}`
      : `${name}（${formatAttachmentSize(item.size)}）`);
    if (image) {
      const previewBtn = makeNode(doc, 'button', 'agent-panel-attachment-preview');
      previewBtn.type = 'button';
      previewBtn.dataset.apAttachmentPreview = id;
      previewBtn.dataset.apAttachmentName = name;
      previewBtn.dataset.apAttachmentMime = String(item.mime || '');
      previewBtn.setAttribute('aria-label', `预览图片：${name}`);
      previewBtn.setAttribute('title', `点击预览图片：${name}`);
      if (item.previewDataUrl) {
        const thumb = makeNode(doc, 'img', 'agent-panel-attachment-thumb');
        thumb.src = String(item.previewDataUrl);
        thumb.alt = `缩略图：${name}`;
        previewBtn.appendChild(thumb);
      }
      previewBtn.appendChild(makeNode(doc, 'span', 'agent-panel-attachment-name', name));
      const dims = attachmentDimsText(item);
      if (dims) previewBtn.appendChild(makeNode(doc, 'span', 'agent-panel-attachment-dims', dims));
      chip.appendChild(previewBtn);
    } else {
      chip.appendChild(makeNode(doc, 'span', 'agent-panel-attachment-name', name));
      chip.appendChild(makeNode(doc, 'span', 'agent-panel-attachment-size', formatAttachmentSize(item.size)));
    }
    const remove = makeNode(doc, 'button', 'agent-panel-attachment-remove', '×');
    remove.type = 'button';
    remove.dataset.apAttachmentRemove = id;
    remove.setAttribute('title', '移除附件');
    remove.setAttribute('aria-label', `移除附件：${name}`);
    chip.appendChild(remove);
    box.appendChild(chip);
  });
}

/* b-1402：sticky 条展示文本。特殊 user 消息（slash 命令 / 仅附件 / steer / 排队）不跳过：
 * 正文为空时回退命令或附件名，再退插话/排队占位。 */
function stickyUserText(item) {
  if (!item || item.kind !== 'user') return '';
  const text = String(item.text == null ? '' : item.text);
  if (text.trim()) return text;
  const command = String(item.command || '').trim();
  if (command) return command.startsWith('/') ? command : `/${command}`;
  const attachments = Array.isArray(item.attachments) ? item.attachments : [];
  const names = attachments.map((entry) => String((entry && entry.name) || '').trim()).filter(Boolean);
  if (names.length) return `附件：${names.join('、')}`;
  if (item.steered) return '插话消息';
  if (item.queued) return '排队消息';
  return '（用户消息）';
}

const STICKY_USER_TOP_THRESHOLD = 30;

/** b-1402：按视口顶部（scrollTop + 阈值）向前找最近一条 .agent-panel-msg-user 节点，映射回 ui.turn.items 的 user 条目；
 *  无 DOM 节点 / offsetTop（离线 stub、未布局）时回退最近一条 user 条目。 */
function resolveStickyUserItem(items, root) {
  /* b-1652：排队中/已取消/已退回/发送失败的队列条目不在对话区，sticky 也不显示（回退上一条可见 user）。 */
  const userItems = (Array.isArray(items) ? items : []).filter((item) => (
    item && item.kind === 'user' && !isHiddenQueueItem(item)
  ));
  if (!userItems.length) return null;
  const eventsBox = root && typeof root.querySelector === 'function' ? root.querySelector('[data-ap-events]') : null;
  const nodes = eventsBox && typeof eventsBox.querySelectorAll === 'function'
    ? Array.from(eventsBox.querySelectorAll('.agent-panel-msg-user'))
      .filter((node) => node && typeof node.offsetTop === 'number' && node.dataset && node.dataset.apItem !== undefined)
    : [];
  if (nodes.length) {
    const top = Number(eventsBox.scrollTop || 0) + STICKY_USER_TOP_THRESHOLD;
    let target = null;
    for (let i = nodes.length - 1; i >= 0; i -= 1) {
      if (nodes[i].offsetTop <= top) { target = nodes[i]; break; }
    }
    if (!target) target = nodes[0];
    const key = String(target.dataset.apItem || '');
    const matched = userItems.find((item) => String(item.key || '') === key);
    if (matched) return matched;
  }
  return userItems[userItems.length - 1];
}

/** b-1380 / b-1402：消息区顶部 sticky 单行条（视口顶部聚焦的 user 消息；始终显示，仅无 user 消息时 hidden）。 */
function paintStickyUser(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const bar = root.querySelector('[data-ap-sticky-user]');
  if (!bar) return;
  const items = Array.isArray(ui.turn && ui.turn.items) ? ui.turn.items : [];
  const item = resolveStickyUserItem(items, root);
  const text = item ? stickyUserText(item) : '';
  if (bar.dataset) bar.dataset.apStickyUserKey = item ? String(item.key || '') : '';
  bar.hidden = !text;
  if (bar.textContent !== text) bar.textContent = text;
  if (typeof bar.setAttribute === 'function') {
    bar.setAttribute('aria-hidden', 'true');
    bar.setAttribute('title', text);
  }
}

/** b-1402：点击 sticky 条 → 平滑滚动到当前所属 user 消息（offsetTop - 10 与目录定位同口径）。 */
function scrollToStickyUserMessage(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const eventsBox = root.querySelector('[data-ap-events]');
  const bar = root.querySelector('[data-ap-sticky-user]');
  if (!eventsBox) return;
  const key = String((bar && bar.dataset && bar.dataset.apStickyUserKey) || '');
  if (!key) return;
  const safeKey = key.replace(/["\\]/g, '\\$&');
  const node = typeof eventsBox.querySelector === 'function'
    ? eventsBox.querySelector(`[data-ap-item="${safeKey}"]`)
    : null;
  if (!node) return;
  const top = typeof node.offsetTop === 'number' ? Math.max(node.offsetTop - 10, 0) : 0;
  if (typeof eventsBox.scrollTo === 'function') eventsBox.scrollTo({ top, behavior: 'smooth' });
  else if (typeof eventsBox.scrollTop === 'number') eventsBox.scrollTop = top;
}

function attachmentAllowedName(name) {
  const lower = String(name || '').toLowerCase();
  return ATTACHMENT_ACCEPT.split(',').some((ext) => lower.endsWith(ext));
}

function readFileBase64(file) {
  return new Promise((resolve, reject) => {
    if (typeof FileReader === 'undefined') {
      reject(new Error('当前环境不支持读取文件'));
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      const result = String(reader.result || '');
      const comma = result.indexOf(',');
      resolve(comma >= 0 ? result.slice(comma + 1) : result);
    };
    reader.onerror = () => reject(new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });
}

/* b-1383：读取图片原始尺寸（W×H）；读不到（无 Image / 解码失败 / 非图片）返回 null，chip 不显示尺寸。 */
function readImageDimensions(dataUrl) {
  return new Promise((resolve) => {
    if (typeof Image === 'undefined' || !dataUrl) {
      resolve(null);
      return;
    }
    let done = false;
    const finish = (value) => {
      if (done) return;
      done = true;
      resolve(value);
    };
    try {
      const img = new Image();
      img.onload = () => {
        const w = Number(img.naturalWidth || img.width) || 0;
        const h = Number(img.naturalHeight || img.height) || 0;
        finish(w > 0 && h > 0 ? { width: w, height: h } : null);
      };
      img.onerror = () => finish(null);
      img.src = dataUrl;
    } catch (_) {
      finish(null);
    }
  });
}

async function uploadAttachmentFile(entry) {
  const state = uiState();
  const src = entry && entry.__apFile ? entry.__apFile : entry;
  const name = String((entry && entry.name ? entry.name : (src && src.name)) || '');
  const mime = String((src && src.type) || '');
  const size = Number((src && src.size) || 0);
  if (!name) return;
  if (!attachmentAllowedName(name)) {
    setNotice(`不支持的附件类型：${name}（仅允许 pdf / txt / md / csv / xlsx / png / jpg / jpeg）`, true);
    paint();
    return;
  }
  if (size > MAX_ATTACHMENT_BYTES) {
    setNotice(`附件「${name}」超过 10MB 上限。`, true);
    paint();
    return;
  }
  if (state.attachments.length + Number(state.uploadingAttachments || 0) >= MAX_ATTACHMENTS_PER_MESSAGE) {
    setNotice(`单条消息最多 ${MAX_ATTACHMENTS_PER_MESSAGE} 个附件。`, true);
    paint();
    return;
  }
  state.uploadingAttachments = Number(state.uploadingAttachments || 0) + 1;
  setNotice('正在上传附件…', false);
  paint();
  try {
    const dataBase64 = await readFileBase64(src);
    const isImageCandidate = isImageAttachment({ name, mime, kind: /^image\//i.test(mime) ? 'image' : '' });
    const dataUrl = isImageCandidate ? `data:${mime || 'image/png'};base64,${dataBase64}` : '';
    let dims = null;
    if (isImageCandidate) dims = await readImageDimensions(dataUrl);
    const body = await hostApi(`${BASE}/session/attachments`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ name, mime, dataBase64 }),
    });
    const meta = body && body.data && body.data.attachment ? body.data.attachment : null;
    if (!meta || !meta.id) throw new Error('未返回附件元数据');
    const normalized = normalizeAttachmentMeta([meta])[0] || meta;
    if (isImageAttachment(normalized)) {
      normalized.previewDataUrl = dataUrl || `data:${normalized.mime || mime || 'image/png'};base64,${dataBase64}`;
      if (dims) {
        normalized.width = dims.width;
        normalized.height = dims.height;
      }
    }
    state.attachments.push(normalized);
    setNotice('', false);
  } catch (error) {
    setNotice(`附件上传失败：${formatError(error)}`, true);
  } finally {
    state.uploadingAttachments = Math.max(0, Number(state.uploadingAttachments || 0) - 1);
    paint();
  }
}

async function handleAttachmentFiles(files) {
  const list = Array.isArray(files) ? files : [];
  for (const entry of list) {
    const state = uiState();
    if (state.attachments.length + Number(state.uploadingAttachments || 0) >= MAX_ATTACHMENTS_PER_MESSAGE) {
      setNotice(`单条消息最多 ${MAX_ATTACHMENTS_PER_MESSAGE} 个附件。`, true);
      paint();
      break;
    }
    await uploadAttachmentFile(entry);
  }
}

function openAttachmentPicker(root) {
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (!doc || typeof doc.createElement !== 'function') return;
  const input = doc.createElement('input');
  input.type = 'file';
  input.multiple = true;
  input.accept = ATTACHMENT_ACCEPT;
  if (input.style) input.style.display = 'none';
  if (typeof input.addEventListener === 'function') {
    input.addEventListener('change', () => {
      const files = input.files ? Array.from(input.files) : [];
      if (input.parentNode && typeof input.parentNode.removeChild === 'function') {
        input.parentNode.removeChild(input);
      }
      if (files.length) void handleAttachmentFiles(files);
    });
  }
  root.appendChild(input);
  if (typeof input.click === 'function') input.click();
}

/* ---------------- b-1383：Ctrl+V 粘贴图片（图片优先） ---------------- */

/** 从 clipboardData 抽取 image/png、image/jpeg 文件（items 优先，files 兜底）；无则返回 []。 */
export function extractClipboardImages(clipboardData) {
  const out = [];
  if (!clipboardData) return out;
  const allow = (type) => PASTE_IMAGE_TYPES.includes(String(type || '').toLowerCase());
  const items = clipboardData.items;
  if (items && typeof items.length === 'number') {
    for (let i = 0; i < items.length; i += 1) {
      const item = items[i];
      if (!item) continue;
      if (String(item.kind || 'file') !== 'file') continue;
      if (item.type && !allow(item.type)) continue;
      let file = null;
      if (typeof item.getAsFile === 'function') {
        try { file = item.getAsFile(); } catch (_) { file = null; }
      }
      if (file && allow(file.type || item.type)) out.push(file);
    }
  }
  if (!out.length && clipboardData.files && typeof clipboardData.files.length === 'number') {
    for (let i = 0; i < clipboardData.files.length; i += 1) {
      const file = clipboardData.files[i];
      if (file && allow(file.type)) out.push(file);
    }
  }
  return out;
}

function pastedImageEntry(file, index) {
  const type = String((file && file.type) || '').toLowerCase();
  const ext = type === 'image/jpeg' ? '.jpg' : '.png';
  const rawName = String((file && file.name) || '').trim();
  const name = rawName && attachmentAllowedName(rawName)
    ? rawName
    : `paste-image-${Date.now()}-${index + 1}${ext}`;
  return { __apFile: file, name };
}

/** 在输入框 / composer 容器 paste 时：有 png/jpeg 图片就拦截默认粘贴并上传（忽略同时携带的文本）；
 * 纯文本剪贴板返回 false 保持默认粘贴。 */
function handleComposerPaste(event) {
  const target = event && event.target;
  if (!target || typeof target.closest !== 'function') return false;
  if (!target.closest('[data-ap-input]') && !target.closest('[data-ap-composer]')) return false;
  const files = extractClipboardImages(event.clipboardData);
  if (!files.length) return false;
  if (typeof event.preventDefault === 'function') event.preventDefault();
  const entries = files.map((file, index) => pastedImageEntry(file, index));
  void handleAttachmentFiles(entries);
  return true;
}

/* ---------------- b-1383：图片预览弹窗（loading / ready / error，blob URL + 关闭 revoke） ---------------- */

function splitDataUrl(value) {
  const text = String(value || '');
  const comma = text.indexOf(',');
  if (comma < 0 || !text.startsWith('data:')) return null;
  const header = text.slice(5, comma);
  const mime = header.split(';')[0] || 'application/octet-stream';
  return { mime, base64: text.slice(comma + 1) };
}

function base64ToBlob(base64, mime) {
  if (typeof atob !== 'function' || typeof Blob === 'undefined') return null;
  try {
    const binary = atob(String(base64 || ''));
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i += 1) bytes[i] = binary.charCodeAt(i);
    return new Blob([bytes], { type: mime || 'application/octet-stream' });
  } catch (_) {
    return null;
  }
}

function makeBlobUrl(blob) {
  if (!blob || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') return '';
  try {
    return String(URL.createObjectURL(blob) || '');
  } catch (_) {
    return '';
  }
}

function revokeBlobUrl(url) {
  if (!url || typeof URL === 'undefined' || typeof URL.revokeObjectURL !== 'function') return;
  try { URL.revokeObjectURL(url); } catch (_) { /* ignore */ }
}

function findAttachmentMeta(id) {
  const key = String(id || '');
  if (!key) return null;
  const lists = [];
  if (Array.isArray(ui.attachments)) lists.push(ui.attachments);
  if (ui.turn && Array.isArray(ui.turn.items)) {
    ui.turn.items.forEach((item) => {
      if (item && Array.isArray(item.attachments)) lists.push(item.attachments);
    });
  }
  for (const list of lists) {
    const hit = list.find((entry) => entry && String(entry.id || '') === key);
    if (hit) return hit;
  }
  return null;
}

function openPreviewDialogNode(dialog) {
  if (!dialog) return;
  if ('hidden' in dialog) dialog.hidden = false;
  if (dialog.open) return;
  if (typeof dialog.showModal === 'function') {
    try {
      dialog.showModal();
      return;
    } catch (_) {
      /* fallback to open attribute */
    }
  }
  if (typeof dialog.setAttribute === 'function') dialog.setAttribute('open', '');
  try { dialog.open = true; } catch (_) { /* ignore */ }
}

function closePreviewDialogNode(dialog) {
  if (!dialog) return;
  if (dialog.open) {
    if (typeof dialog.close === 'function') {
      try { dialog.close(); } catch (_) { /* ignore */ }
    } else {
      try { dialog.open = false; } catch (_) { /* ignore */ }
    }
  }
  if (typeof dialog.removeAttribute === 'function') {
    dialog.removeAttribute('open');
    dialog.removeAttribute('hidden');
  }
  if ('hidden' in dialog) dialog.hidden = true;
}

function paintPreview(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const dialog = root.querySelector('[data-ap-preview-dialog]');
  const titleEl = root.querySelector('[data-ap-preview-title]');
  const statusEl = root.querySelector('[data-ap-preview-status]');
  const img = root.querySelector('[data-ap-preview-img]');
  const zoomBtn = root.querySelector('[data-ap-preview-zoom]');
  const download = root.querySelector('[data-ap-preview-download]');
  const preview = ui.preview;
  if (!dialog) return;
  if (!preview) {
    dialog.hidden = true;
    if (titleEl) titleEl.textContent = '';
    if (statusEl) {
      statusEl.textContent = '';
      statusEl.hidden = true;
    }
    if (img) {
      img.hidden = true;
      if (typeof img.removeAttribute === 'function') img.removeAttribute('src');
    }
    if (zoomBtn) zoomBtn.textContent = '适应窗口';
    if (download) {
      download.setAttribute('aria-disabled', 'true');
      if (typeof download.removeAttribute === 'function') download.removeAttribute('href');
    }
    return;
  }
  dialog.hidden = false;
  if (titleEl) titleEl.textContent = preview.name || '图片预览';
  if (statusEl) {
    if (preview.status === 'loading') {
      statusEl.textContent = '正在加载图片…';
      statusEl.hidden = false;
      statusEl.dataset.apKind = 'loading';
    } else if (preview.status === 'error') {
      statusEl.textContent = preview.error || '图片加载失败';
      statusEl.hidden = false;
      statusEl.dataset.apKind = 'error';
    } else {
      statusEl.textContent = '';
      statusEl.hidden = true;
      if (statusEl.dataset) delete statusEl.dataset.apKind;
    }
  }
  if (img) {
    img.dataset.apZoom = preview.zoom === 'actual' ? 'actual' : 'fit';
    if (preview.status === 'ready' && preview.blobUrl) {
      if (typeof img.getAttribute === 'function' && img.getAttribute('src') !== preview.blobUrl) img.src = preview.blobUrl;
      else if (typeof img.getAttribute !== 'function') img.src = preview.blobUrl;
      img.hidden = false;
      if (typeof img.setAttribute === 'function') img.setAttribute('alt', preview.name || '图片预览');
    } else {
      img.hidden = true;
      if (typeof img.removeAttribute === 'function') img.removeAttribute('src');
    }
  }
  if (zoomBtn) {
    zoomBtn.textContent = preview.zoom === 'actual' ? '适应窗口' : '1:1';
    if (typeof zoomBtn.setAttribute === 'function') {
      zoomBtn.setAttribute('title', preview.zoom === 'actual' ? '切换到适应窗口' : '切换到 1:1 原始尺寸');
    }
  }
  if (download) {
    if (preview.status === 'ready' && preview.blobUrl) {
      download.setAttribute('href', preview.blobUrl);
      download.setAttribute('download', preview.name || 'image');
      download.setAttribute('aria-disabled', 'false');
    } else {
      download.setAttribute('aria-disabled', 'true');
      if (typeof download.removeAttribute === 'function') download.removeAttribute('href');
    }
  }
}

async function resolvePreviewImage(seq, meta) {
  const preview = ui.preview;
  if (!preview) return;
  try {
    let base64 = '';
    let mime = String(preview.mime || '');
    let name = String(preview.name || '');
    const localDataUrl = meta && meta.previewDataUrl ? String(meta.previewDataUrl) : '';
    if (localDataUrl) {
      const parsed = splitDataUrl(localDataUrl);
      if (parsed) {
        base64 = parsed.base64;
        mime = parsed.mime;
      }
    }
    if (!base64) {
      const body = await hostApi(`${BASE}/session/attachment?id=${encodeURIComponent(preview.id)}`);
      if (!ui.preview || ui.previewSeq !== seq) return;
      const att = body && body.data && body.data.attachment ? body.data.attachment : null;
      if (!att || !att.dataBase64) throw new Error('未返回图片数据');
      base64 = String(att.dataBase64 || '');
      mime = String(att.mime || mime || 'image/png');
      if (att.name) name = String(att.name);
    }
    if (!ui.preview || ui.previewSeq !== seq) return;
    const blob = base64ToBlob(base64, mime || 'image/png');
    const blobUrl = makeBlobUrl(blob);
    const finalUrl = blobUrl || `data:${mime || 'image/png'};base64,${base64}`;
    if (!ui.preview || ui.previewSeq !== seq) {
      revokeBlobUrl(blobUrl);
      return;
    }
    ui.preview.blobUrl = finalUrl;
    ui.preview.isBlob = Boolean(blobUrl);
    ui.preview.mime = mime;
    if (name) ui.preview.name = name;
    ui.preview.status = 'ready';
    ui.preview.error = '';
  } catch (error) {
    if (ui.preview && ui.previewSeq === seq) {
      ui.preview.status = 'error';
      ui.preview.error = `图片加载失败：${formatError(error)}`;
    }
  }
  paint();
}

function openImagePreview(root, options) {
  const opt = options && typeof options === 'object' ? options : {};
  const id = String(opt.id || '');
  if (!id) return;
  const meta = findAttachmentMeta(id) || {};
  const name = String(opt.name || meta.name || id);
  const mime = String(opt.mime || meta.mime || '');
  if (ui.preview && ui.preview.blobUrl && ui.preview.isBlob !== false) revokeBlobUrl(ui.preview.blobUrl);
  const seq = Number(ui.previewSeq || 0) + 1;
  ui.previewSeq = seq;
  ui.preview = {
    id,
    name,
    mime,
    trigger: opt.trigger || null,
    blobUrl: '',
    isBlob: false,
    zoom: 'fit',
    status: 'loading',
    error: '',
  };
  const scope = root || findTabRoot();
  const dialog = scope && typeof scope.querySelector === 'function'
    ? scope.querySelector('[data-ap-preview-dialog]')
    : null;
  openPreviewDialogNode(dialog);
  paintPreview(scope);
  void resolvePreviewImage(seq, meta);
}

function closeImagePreview() {
  const preview = ui.preview;
  if (!preview) return false;
  ui.previewSeq = Number(ui.previewSeq || 0) + 1;
  if (preview.blobUrl && preview.isBlob !== false) revokeBlobUrl(preview.blobUrl);
  const trigger = preview.trigger;
  ui.preview = null;
  const root = findTabRoot();
  const dialog = root && typeof root.querySelector === 'function'
    ? root.querySelector('[data-ap-preview-dialog]')
    : null;
  closePreviewDialogNode(dialog);
  paintPreview(root);
  if (trigger && typeof trigger.focus === 'function') {
    try { trigger.focus(); } catch (_) { /* ignore */ }
  }
  return true;
}

function paint() {
  if (typeof document === 'undefined') return;
  const root = findTabRoot();
  if (!root) return;
  syncActiveAttentionMeta();
  const settings = currentSettings();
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
  const hint = unconfiguredHint(provider);
  if (unconfiguredEl) {
    unconfiguredEl.textContent = hint;
    unconfiguredEl.hidden = !hint;
  }
  const modelWarningEl = root.querySelector('[data-ap-model-warning]');
  const warning = modelEnablementWarning(provider, settings, ui.models);
  if (modelWarningEl) {
    modelWarningEl.textContent = warning;
    modelWarningEl.hidden = !warning;
  }
  const bannerEl = root.querySelector('[data-ap-banner]');
  if (bannerEl) bannerEl.hidden = !(hint || warning);

  const hasSession = Boolean(ui.sessionId);
  const running = sessionRunning();
  const newBtn = root.querySelector('[data-ap-action="new-session"]');
  const newConvBtn = root.querySelector('[data-ap-action="new-conversation"]');
  const providerDisabled = providerSettingsOf(settings, provider).enabled === false;
  if (newBtn) newBtn.disabled = providerDisabled || ui.busy || ui.starting || ui.stopping;
  if (newConvBtn) newConvBtn.disabled = providerDisabled || ui.busy || ui.starting || ui.stopping;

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
    const modeText = permissionModeLabel(provider, selection.permissionMode) || '自动';
    modeChip.textContent = modeText;
    modeChip.title = `权限模式：${modeText}（点击或 Shift+Tab 切换）`;
  }

  const modePop = root.querySelector('[data-ap-mode-popover]');
  if (modePop) modePop.hidden = !ui.modePopOpen;
  const modelPop = root.querySelector('[data-ap-model-popover]');
  if (modelPop) modelPop.hidden = !ui.modelPopOpen;
  renderSlashMenu(root);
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
  paintTabUndo(root);
  const historyDrawer = root.querySelector('[data-ap-sessions]');
  if (historyDrawer) historyDrawer.hidden = !ui.historyDrawerOpen;
  paintHistoryAria(root);

  renderEventItems(root.querySelector('[data-ap-events]'), ui.turn, document, ui.questionDrafts);
  const askDockEl = root.querySelector('[data-ap-ask-dock]');
  if (askDockEl) {
    renderAskDock(askDockEl, ui.turn, document, ui.questionDrafts, { collapsed: ui.askDockCollapsed });
  }

  paintLinkedContextChip(root);
  paintAttachments(root);
  paintComposerActions(root);
  paintStickyUser(root);
  paintPreview(root);
  paintTabMenu(root);
  paintSessions(root);
  paintContextPanel(root);
  paintNavSidebar(root);
  paintQueueStrip(root);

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
      syncInactiveTabsNeedsInput();
      paint();
      if (!ui.stateError && ui.tabs.some((tab) => tab && tab.restored === true && tab.live !== true && tabSessionId(tab))) {
        syncRestoredTabsLive().catch(() => {});
      }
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

/* E4 F07：手动终止会话入口全部移除——历史行停止按钮与对应点击处理已删除。 */

/** 在途 session/start 的取消判定（切 provider / 显式停止 / 代次失效）。
 * b-1309：cwd 与当前项目解绑，切换项目不再取消或停止会话。
 * b-1362：离开右栏页签 / 窗口隐藏不再取消在途 start（仅前端 detach，启动结果仍保留）。 */
function pendingStartCancelReason(gen, provider) {
  if (ui.startGen !== gen) return '已取消';
  if (ui.startCancelReason) return ui.startCancelReason;
  if (ui.provider !== provider) return '切换 provider';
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
  resetSlashMenuState();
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
  state.queueBusyId = '';
  state.queueBusyAction = '';
  state.historyLoading = false;
  state.historyNextBefore = null;
  state.historyExhausted = false;
  state.historyStatus = '';
  (Array.isArray(payload.recentEvents) ? payload.recentEvents : []).forEach((event) => {
    applyNormalizedEvent(state.turn, event);
  });
  reconcileQueueFromSnapshot(state.turn, payload.pendingMessages);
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
  /* b-1395：去掉首条冻结/锁定；进入新会话恢复为实时派生、未暂停；上下文在每次发送时现算 */
  if (freshSession || (session && session.id)) resetLinkedContextPaused();
  if (session && session.id) upsertSessionRecord(session);
  return sessionId;
}

async function startSession(options = {}) {
  if (ui.busy || ui.starting || ui.sessionId) return false;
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
      : (ui.linkedContextPaused ? null : ui.linkedContext));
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
      reuseFromSessionId: opts.reuseFromSessionId || '',
    });
  } catch (error) {
    setNotice(`启动会话失败：${formatError(error)}`, true);
    paint();
    return false;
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
      return false;
    }
    adoptSessionData(data, { fallbackLinkedContext: linkedForStart, freshSession: !resuming });
    const boundTab = ui.tabs.find((item) => item.key === ui.activeTabKey);
    if (boundTab && ui.sessionId) {
      boundTab.sessionId = ui.sessionId;
      boundTab.draft = false;
      boundTab.restored = false;
      boundTab.live = false;
      boundTab.status = ui.status || boundTab.status;
    }
    appendNotice(
      ui.turn,
      `${(opts.resumeSessionId || opts.resumeFromSessionId) ? '会话已恢复' : '会话已启动'}：${PROVIDER_LABELS[provider] || provider} · ${ui.sessionId}`,
    );
    ui.lastProject = currentProject();
    if (ui.sessionId) ensureActiveStream();
    return true;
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
      return false;
    }
    const info = errorInfo(error);
    const resumeSid = String(opts.reuseFromSessionId || opts.resumeFromSessionId || '');
    if (resumeSid) {
      /* E4 F07②：恢复失败（含并发启动后 E_SESSION_BUSY）——若后端已 live 则直接绑定 SSE；
       * 否则保留 restored 非 live 标签引用以便重试（不清空 sid）。 */
      const failedTab = ui.tabs.find((item) => item.key === ui.activeTabKey) || null;
      if (info.code === 'E_SESSION_BUSY') {
        const alreadyLive = await fetchSessionLive(resumeSid);
        if (alreadyLive) {
          const record = findSessionRecord(resumeSid) || {
            id: resumeSid,
            provider,
            title: failedTab ? String(failedTab.title || '') : '',
            status: 'idle',
          };
          ui.starting = false;
          ui.busy = false;
          const bound = await bindLiveSessionTab(provider, record, resumeSid, {
            reuseActiveTab: failedTab || null,
            preferNewTab: false,
          });
          setNotice('', false);
          return bound;
        }
      }
      ui.sessionId = resumeSid;
      ui.session = null;
      ui.models = [];
      ui.status = 'restored';
      if (failedTab) {
        failedTab.sessionId = resumeSid;
        failedTab.draft = false;
        failedTab.restored = true;
        failedTab.live = false;
        failedTab.status = 'restored';
      }
      if (info.code === 'E_SESSION_LIMIT') {
        setNotice('启动会话失败：' + formatError(error) + '；后台会话超过上限会自动终止，请稍候或关闭空闲标签后重试', true);
      } else {
        setNotice(`恢复会话失败：${formatError(error)}`, true);
      }
      return false;
    }
    ui.sessionId = '';
    ui.session = null;
    ui.status = '';
    if (info.code === 'E_SESSION_LIMIT') {
      setNotice(`启动会话失败：${formatError(error)}；草稿已保留，后台会话超过上限会自动终止，请稍候或关闭空闲标签后重试`, true);
    } else {
      setNotice(`启动会话失败：${formatError(error)}`, true);
    }
    return false;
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

/* ---------------- b-1365：队列条与三动作（steer / withdraw / discard） ---------------- */

/* 排队文本预览：压缩空白后按码点截断到 QUEUE_PREVIEW_MAX，超出加中文省略号。 */
export function previewQueuedText(text) {
  const flat = String(text == null ? '' : text).replace(/\s+/g, ' ').trim();
  const chars = Array.from(flat);
  if (chars.length > QUEUE_PREVIEW_MAX) return `${chars.slice(0, QUEUE_PREVIEW_MAX).join('')}…`;
  return flat;
}

function deriveQueuedItems(turn) {
  if (!turn || !Array.isArray(turn.items)) return [];
  const out = [];
  turn.items.forEach((item) => {
    if (!item || item.kind !== 'user' || item.queued !== true || !item.queueId) return;
    out.push({
      queueId: String(item.queueId),
      text: String(item.text == null ? '' : item.text),
      mode: String(item.mode || ''),
    });
  });
  return out;
}

function markQueueItem(state, queueId, patch) {
  const qid = String(queueId || '');
  if (!qid || !state.turn || !Array.isArray(state.turn.items)) return;
  const matched = [];
  state.turn.items.forEach((item) => {
    if (!item || item.kind !== 'user' || String(item.queueId || '') !== qid) return;
    Object.assign(item, patch);
    matched.push(item);
  });
  return matched;
}

/* b-1652：队列条目被后端真正发送（queue_updated started/steered 或 steer HTTP 成功）后迁移到末尾。
 * 幂等（activateQueuedItem 的 queueActivated），HTTP 先行 + SSE 迟到不会二次挪动。 */
function activateQueueItem(state, queueId) {
  const qid = String(queueId || '');
  if (!qid || !state.turn || !Array.isArray(state.turn.items)) return;
  const matched = state.turn.items.filter((item) => (
    item && item.kind === 'user' && String(item.queueId || '') === qid
  ));
  matched.forEach((item) => activateQueuedItem(state.turn, item));
}

/* b-1371 F6：中断/停止响应的 queuedMessages 标记对应在途 send 回声已退回，
 * 使迟到的 HTTP 响应不重复回填、不清空已退回输入框。 */
function markRestoredEchoes(state, queuedMessages) {
  if (!state || !Array.isArray(state.pendingEchoes)) return;
  const entries = Array.isArray(queuedMessages)
    ? queuedMessages.filter((entry) => entry && typeof entry === 'object')
    : [];
  if (!entries.length) return;
  state.pendingEchoes.forEach((echo) => {
    if (!echo || echo.resolved) return;
    const echoText = String(echo.text == null ? '' : echo.text);
    const hit = entries.find((entry) => {
      if (echo.queueId && entry.queueId && String(entry.queueId) === String(echo.queueId)) return true;
      return String(entry.text == null ? '' : entry.text) === echoText;
    });
    if (!hit) return;
    echo.restored = true;
    if (!echo.queueId && hit.queueId) echo.queueId = String(hit.queueId);
  });
}

function queueActionApiName(action) {
  if (action === 'queue-steer') return 'steer';
  if (action === 'queue-edit') return 'withdraw';
  return 'discard';
}

function queueActionIsFocusable(btn) {
  /* aria-disabled 仍可聚焦（就是为在途防双击又保留焦点而设）；只有 disabled/hidden 不可聚焦。 */
  if (!btn || btn.disabled || btn.hidden) return false;
  return true;
}

function queueRowsById(root) {
  const scope = root || findTabRoot();
  if (!scope || typeof scope.querySelectorAll !== 'function') return { scope, rows: [], rowById: new Map() };
  const rows = Array.from(scope.querySelectorAll('[data-ap-queue-item]') || []);
  const rowById = new Map(rows.map((row) => [
    String((row.dataset && row.dataset.apQueueId) || ''), row,
  ]));
  return { scope, rows, rowById };
}

/* b-1371 F2：按记录的 queueId/action 把焦点归位：
 * - 原行仍在 → 同行同动作按钮（不可用则输入框）；
 * - 原行已消失 → 原位置之后下一行同动作可用按钮，无则回输入框（不回头绕到前面的行）。 */
function restoreQueueFocusAfterAction(root, prevIds, queueId, action, keepSameRow) {
  const { scope, rowById } = queueRowsById(root);
  if (keepSameRow) {
    const sameRow = rowById.get(String(queueId || ''));
    const sameBtn = sameRow && typeof sameRow.querySelector === 'function'
      ? sameRow.querySelector(`[data-ap-action="${action}"]`)
      : null;
    if (queueActionIsFocusable(sameBtn)) {
      focusNode(sameBtn);
      return;
    }
  }
  const oldIdx = prevIds.indexOf(queueId);
  const nextIds = !keepSameRow && oldIdx >= 0 ? prevIds.slice(oldIdx + 1) : [];
  for (const candidateId of nextIds) {
    const row = rowById.get(candidateId);
    if (!row || typeof row.querySelector !== 'function') continue;
    const btn = row.querySelector(`[data-ap-action="${action}"]`);
    if (queueActionIsFocusable(btn)) {
      focusNode(btn);
      return;
    }
  }
  focusComposer(scope);
}

function paintQueueStrip(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const strip = root.querySelector('[data-ap-queue-strip]');
  const list = root.querySelector('[data-ap-queue-list]');
  if (!strip || !list) return;
  const state = uiState();
  const items = deriveQueuedItems(state.turn);
  strip.hidden = items.length === 0;
  const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  const active = doc && doc.activeElement ? doc.activeElement : null;
  let focusSpec = null;
  if (active && typeof active.closest === 'function') {
    const activeRow = active.closest('[data-ap-queue-item]');
    const activeStrip = activeRow && typeof activeRow.closest === 'function'
      ? activeRow.closest('[data-ap-queue-strip]')
      : null;
    if (activeRow && activeStrip) {
      focusSpec = {
        action: String((active.dataset && active.dataset.apAction) || ''),
        queueId: String((activeRow.dataset && activeRow.dataset.apQueueId) || ''),
      };
    }
  }
  const prevIds = Array.isArray(list.__apQueueIds) ? list.__apQueueIds.slice() : [];
  const running = sessionRunning();
  const sig = JSON.stringify([
    items.map((item) => [item.queueId, item.text, item.mode]),
    state.queueBusyId, state.queueBusyAction, running,
    state.busy, state.starting, state.stopping, state.interrupting,
  ]);
  if (list.__apQueueSig === sig) return;
  list.__apQueueSig = sig;
  list.__apQueueIds = items.map((item) => item.queueId);
  if (doc && typeof doc.createElement === 'function') {
    clearNode(list);
    items.forEach((item) => {
      const row = makeNode(doc, 'div', 'agent-panel-chat-queue-row');
      row.dataset.apQueueItem = '';
      row.dataset.apQueueId = item.queueId;
      const steering = state.queueBusyId === item.queueId && state.queueBusyAction === 'steer';
      row.dataset.apQueueState = steering ? 'steering' : 'queued';
      const tag = makeNode(doc, 'span', 'agent-panel-chat-queue-tag', steering ? '引导中' : '排队中');
      tag.dataset.apQueueTag = '';
      row.appendChild(tag);
      const preview = makeNode(doc, 'span', 'agent-panel-chat-queue-preview', previewQueuedText(item.text));
      preview.dataset.apQueuePreview = '';
      preview.setAttribute('title', item.text);
      row.appendChild(preview);
      const actions = makeNode(doc, 'span', 'agent-panel-chat-queue-actions');
      actions.dataset.apQueueActions = '';
      const rowBusy = state.queueBusyId === item.queueId;
      const steerBlocked = !running || state.starting || state.stopping;
      const rowDisabled = rowBusy || state.busy || state.starting || state.stopping || state.interrupting;
      const defs = [
        ['queue-steer', '立即引导', '立即引导'],
        ['queue-edit', '编辑', '编辑排队中的消息'],
        ['queue-discard', '丢弃', '丢弃排队中的消息'],
      ];
      defs.forEach(([action, label, title]) => {
        const btn = makeNode(doc, 'button', 'agent-panel-chat-queue-btn', label);
        btn.type = 'button';
        btn.dataset.apAction = action;
        btn.dataset.apQueueId = item.queueId;
        btn.setAttribute('title', title);
        btn.setAttribute('aria-label', title);
        /* b-1371 F2：在途那一颗按钮不用 disabled（disabled 不可聚焦，重绘会让焦点落回 body），
         * 改 aria-disabled + click 守卫防双击，保证重绘后焦点仍在可控节点。 */
        const busySelf = rowBusy && state.queueBusyAction === queueActionApiName(action);
        if (action === 'queue-steer') {
          btn.hidden = steerBlocked && !busySelf;
          btn.disabled = !busySelf && (steerBlocked || rowBusy);
        } else {
          btn.disabled = !busySelf && rowDisabled;
        }
        if (busySelf) btn.setAttribute('aria-disabled', 'true');
        actions.appendChild(btn);
      });
      row.appendChild(actions);
      list.appendChild(row);
    });
  }
  if (focusSpec && focusSpec.action && doc && typeof doc.createElement === 'function') {
    const { scope, rowById } = queueRowsById(root);
    const sameRow = rowById.get(focusSpec.queueId);
    if (sameRow) {
      const targetBtn = typeof sameRow.querySelector === 'function'
        ? sameRow.querySelector(`[data-ap-action="${focusSpec.action}"]`)
        : null;
      if (queueActionIsFocusable(targetBtn)) focusNode(targetBtn);
      else focusComposer(scope);
    } else {
      const oldIdx = prevIds.indexOf(focusSpec.queueId);
      /* 只找原行之后的下一行；没有下一行则回到输入框（不回头绕到前面的行）。 */
      const nextIds = oldIdx >= 0
        ? prevIds.slice(oldIdx + 1)
        : items.map((entry) => entry.queueId);
      let targetBtn = null;
      for (const candidateId of nextIds) {
        const row = rowById.get(candidateId);
        if (!row || typeof row.querySelector !== 'function') continue;
        const btn = row.querySelector(`[data-ap-action="${focusSpec.action}"]`);
        if (queueActionIsFocusable(btn)) {
          targetBtn = btn;
          break;
        }
      }
      if (targetBtn) focusNode(targetBtn);
      else focusComposer(scope);
    }
  }
}

/* 退回文本在前、已有草稿在后；已有草稿为空则只放退回文本；合并后自动调整高度并聚焦。 */
function restoreTextToComposer(text) {
  const value = String(text == null ? '' : text);
  if (!value) return false;
  const root = findTabRoot();
  const input = root ? root.querySelector('[data-ap-input]') : null;
  if (!input) return false;
  const existing = String(input.value == null ? '' : input.value);
  let merged = value;
  if (existing.trim()) {
    if (existing.trim() === value.trim()) {
      /* b-1371 F6：排队消息在发送 HTTP 响应前被中断退回时，输入框仍是原文，避免重复拼接。 */
      merged = existing;
    } else {
      let sep = '\n\n';
      if (value.endsWith('\n\n')) sep = '';
      else if (value.endsWith('\n')) sep = '\n';
      merged = value + sep + existing;
    }
  }
  input.value = merged;
  autosizeInput(input);
  focusNode(input);
  return true;
}

async function handleQueueAction(action, queueId) {
  const state = uiState();
  const qid = String(queueId || '');
  if (!qid || state.queueBusyId) return;
  const sid = state.sessionId;
  if (!sid) return;
  const isSteer = action === 'queue-steer';
  const apiAction = queueActionApiName(action);
  if (isSteer) {
    if (!sessionRunning() || state.starting || state.stopping) return;
  } else if (state.busy || state.starting || state.stopping || state.interrupting) {
    return;
  }
  /* b-1371 F2：动作前记录队列顺序/动作，成功后据此确定性归位焦点（不依赖重绘后的 activeElement）。 */
  const prevIds = deriveQueuedItems(state.turn).map((item) => item.queueId);
  state.queueBusyId = qid;
  state.queueBusyAction = apiAction;
  paint();
  let noticeText = '';
  let noticeIsError = false;
  let restoreText = '';
  let keepFocusSameRow = false;
  try {
    const body = await hostApi(`${BASE}/session/queue`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid, queueId: qid, action: apiAction }),
    });
    const data = (body && body.data && typeof body.data === 'object') ? body.data : {};
    if (isSteer) {
      if (data.steered === true) {
        markQueueItem(state, qid, { queued: false, steered: true });
        activateQueueItem(state, qid);
        noticeText = '已立即引导该消息。';
      } else {
        noticeText = '立即引导未生效，消息仍在排队中。';
        keepFocusSameRow = true;
      }
    } else if (apiAction === 'withdraw') {
      const message = data.message && typeof data.message === 'object' ? data.message : {};
      restoreText = String(message.text == null ? '' : message.text);
      markQueueItem(state, qid, { queued: false, queueCancelled: true, queueRestored: true });
      noticeText = '已将排队中的消息退回输入框，编辑后可重新发送。';
    } else {
      markQueueItem(state, qid, { queued: false, queueCancelled: true });
      noticeText = '已丢弃排队中的消息。';
    }
  } catch (error) {
    const code = errorInfo(error).code;
    if (code === 'E_QUEUE_NOT_FOUND') {
      markQueueItem(state, qid, { queued: false, queueCancelled: true });
      noticeText = '排队消息已失效，已刷新排队状态。';
      noticeIsError = false;
    } else {
      const label = isSteer
        ? '立即引导失败'
        : (apiAction === 'withdraw' ? '退回排队消息失败' : '丢弃排队消息失败');
      noticeText = `${label}：${formatError(error)}`;
      noticeIsError = true;
      keepFocusSameRow = true;
    }
  } finally {
    state.queueBusyId = '';
    state.queueBusyAction = '';
    if (noticeText) setNotice(noticeText, noticeIsError);
    paint();
    const root = findTabRoot();
    if (restoreText && restoreTextToComposer(restoreText)) {
      /* edit 成功固定聚焦输入框 */
    } else {
      restoreQueueFocusAfterAction(root, prevIds, qid, action, keepFocusSameRow);
    }
  }
}

async function sendMessage(modeArg) {
  const state = uiState();
  const root = findTabRoot();
  closeSlashMenu(root);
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
  if (state.sending) return;
  /* E4 F07②：restored 非 live 标签直接发送前先自动 resume（原地复用旧 sid），成功后继续发送。 */
  const activeResumeTab = state.tabs.find((item) => item && item.key === state.activeTabKey) || null;
  if (state.sessionId && activeResumeTab && activeResumeTab.restored === true && activeResumeTab.live !== true) {
    const targetSid = String(state.sessionId || '');
    const resumed = await resumeSession(targetSid);
    if (!resumed || String(state.sessionId || '') !== targetSid || state.status === 'restored') {
      paint();
      return;
    }
  }
  if (!state.sessionId) {
    if (state.starting || state.busy || state.stopping) return;
    if (!state.tabs.length) {
      if (!ensureProviderReadyForNewTab('新建标签页')) return;
      if (state.tabs.length >= MAX_OPEN_TABS) {
        setNotice(`最多同时打开 ${MAX_OPEN_TABS} 个标签页，请先关闭一些标签。`, true);
        paint();
        return;
      }
      const tab = createDraftTabRecord(state.provider);
      state.tabs.push(tab);
      state.activeTabKey = tab.key;
      clearActiveForTab();
      syncExpandedTitleIds();
      schedulePersist();
    }
    /* b-1359：草稿 tab 首条消息发送时才 start；b-1395：start 仍不带 linkedContext（上下文随每条消息走） */
    state.sending = true;
    paint();
    await startSession({ provider: state.provider, skipLinkedContext: true });
    state.sending = false;
    if (!state.sessionId) {
      paint();
      return;
    }
  }
  const mode = (modeArg === 'steer' || modeArg === 'queue') ? modeArg : 'queue';
  /* b-1395：发送时按当前标签页现算界面上下文（readUiState + deriveLinkedContext），
   * 不依赖可能过期的事件态；本会话暂停附带或无法派生时省略。 */
  const currentSnapshot = readSnapshot();
  const pinnedLinkedContext = state.quotedContext
    ? clampLinkedContext(state.quotedContext)
    : null;
  const liveLinkedContext = pinnedLinkedContext
    || (state.linkedContextPaused || !currentSnapshot
      ? null
      : clampLinkedContext(deriveLinkedContext(currentSnapshot)));
  const linkedContext = liveLinkedContext && typeof liveLinkedContext === 'object'
    ? liveLinkedContext : undefined;
  const pendingAttachments = Array.isArray(state.attachments) ? state.attachments.slice() : [];
  state.sending = true;
  const echo = {
    text,
    attachments: pendingAttachments,
    seen: false,
    localAppended: false,
    resolved: false,
    linkedContext: linkedContext || null,
    contextInjected: linkedContext !== undefined,
  };
  state.pendingEchoes.push(echo);
  paint();
  try {
    const payload = buildMessagePayload(state.sessionId, text, mode, linkedContext, pendingAttachments);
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
    const injectedThis = linkedContext !== undefined && data.contextInjected !== false;
    echo.contextInjected = injectedThis;
    if (injectedThis) {
      const latest = clampLinkedContext(linkedContext) || linkedContext;
      if (state.turn) {
        state.turn.linkedContext = latest;
        state.turn.contextInjected = true;
      }
      if (state.session && typeof state.session === 'object') {
        state.session.linkedContext = latest;
        state.session.contextInjected = true;
      }
    }
    if (!echo.seen && !echo.resolved) {
      /* b-1365 竞态：SSE cleared / interrupt 响应可能先于排队 send 的 HTTP 响应到达，
       * 同 queueId 条目已被标退回/取消时不得再追加/改回「排队中」。
       * b-1371 F6：已收敛 queueId 记在 turn.queueSettled，appendUserMessage 也会套用终态补丁。 */
      const qid = String(data.queueId || '');
      const existing = qid && Array.isArray(state.turn && state.turn.items)
        ? state.turn.items.find((item) => (
          item && item.kind === 'user' && String(item.queueId || '') === qid
        ))
        : null;
      if (existing) {
        if (existing.queueRestored || existing.queueCancelled) existing.queued = false;
        else {
          existing.queued = queued;
          existing.steered = data.steered === true;
        }
        applyQueueSettled(state.turn, existing);
        if (existing.queueId) activateQueuedItem(state.turn, existing);
      } else {
        appendUserMessage(state.turn, text, {
          provider: state.session && state.session.provider,
          mode: responseMode,
          queued,
          queueId: data.queueId,
          attachments: pendingAttachments,
          steered: data.steered === true,
          linkedContext: echo.contextInjected ? echo.linkedContext : null,
          contextInjected: echo.contextInjected,
        });
      }
      echo.localAppended = true;
    }
    if (echo.seen) removePendingEcho(echo);
    if (input && !echo.restored) {
      input.value = '';
      autosizeInput(input, { reset: true });
    }
    if (!echo.restored) state.attachments = [];
    const settledNow = queueSettledPatch(state.turn, data.queueId);
    if (!settledNow && !echo.restored) {
      if (queued) {
        const pos = Number.isFinite(Number(data.queuePosition)) ? `（第 ${data.queuePosition} 位）` : '';
        setNotice(`消息已排队${pos}，当前轮结束后按顺序自动发送。`, false);
      } else if (data.steered === true) {
        setNotice('已尝试插话发送，等待模型响应。', false);
      } else {
        setNotice('', false);
      }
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

async function interruptSession(reason, options = {}) {
  const state = uiState();
  if (state.interrupting || state.stopping) return;
  /* E4 F07：starting 阶段没有停止入口；空闲不再退化为 stopSession 杀进程。 */
  if (state.starting) return;
  const sid = state.sessionId;
  if (!sid) return;
  const restoreQueued = !(options && options.restoreQueued === false);
  const seqBefore = Number(state.sessionEventSeq) || 0;
  state.interrupting = true;
  paint();
  try {
    const body = await hostApi(`${BASE}/session/interrupt`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid, restoreQueued }),
    });
    const data = (body && body.data) || {};
    if (state.sessionId === sid && data.interrupted !== false
      && (Number(state.sessionEventSeq) || 0) === seqBefore) {
      state.status = 'idle';
      if (state.turn && state.turn.state === 'running') state.turn.state = 'idle';
      if (state.session && typeof state.session === 'object') state.session.status = 'idle';
      /* E4：中断即结算未决 question/approval/plan 交互，避免 Ask dock / 审批卡残留。 */
      settlePendingInteractions(state.turn, '已随中断取消');
    }
    const queuedMessages = Array.isArray(data.queuedMessages)
      ? data.queuedMessages.filter((entry) => entry && typeof entry === 'object')
      : [];
    const restoredTexts = queuedMessages
      .map((entry) => String(entry.text == null ? '' : entry.text))
      .filter((text) => text !== '');
    if (state.sessionId === sid && restoredTexts.length) {
      const ids = new Set(queuedMessages.map((entry) => String(entry.queueId || '')).filter(Boolean));
      queuedMessages.forEach((entry) => {
        const qid = String(entry.queueId || '');
        if (qid) recordQueueSettled(state.turn, qid, { queued: false, queueCancelled: true, queueRestored: true });
      });
      markRestoredEchoes(state, queuedMessages);
      if (state.turn && Array.isArray(state.turn.items)) {
        state.turn.items.forEach((item) => {
          if (!item || item.kind !== 'user' || !item.queueId || !ids.has(String(item.queueId))) return;
          item.queued = false;
          item.queueCancelled = true;
          item.queueRestored = true;
        });
      }
      restoreTextToComposer(restoredTexts.join('\n\n'));
      setNotice(
        `已中断当前轮，已将 ${restoredTexts.length} 条排队消息退回输入框，会话保留可继续发送。`,
        false,
      );
    } else {
      setNotice(reason ? `已中断当前轮（${reason}），会话保留可继续发送。` : '已中断当前轮，会话保留可继续发送。', false);
    }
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
  let stopFailed = false;
  let stopData = {};
  try {
    const body = await hostApi(`${BASE}/session/stop`, {
      method: 'POST',
      headers: JSON_HEADERS,
      body: JSON.stringify({ sessionId: sid }),
    });
    stopData = (body && body.data && typeof body.data === 'object') ? body.data : {};
  } catch (error) {
    stopFailed = true;
    setNotice(`停止会话失败：${formatError(error)}`, true);
  } finally {
    const stillCurrent = ui.sessionId === sid;
    if (stillCurrent) {
      if (!stopFailed) {
        markSessionStoppedInState(sid);
        ui.sessionId = '';
        ui.session = null;
        ui.models = [];
        ui.status = 'stopped';
        clearQuestionDrafts();
        settlePendingInteractions(ui.turn, '已随会话停止');
        applyNormalizedEvent(ui.turn, { type: 'session_state', state: 'stopped' });
        appendNotice(ui.turn, reason ? `会话已停止（${reason}）` : '会话已停止');
        clearSessionScopedState({ keepTurn: true });
        resetLinkedContextPaused();
      }
    }
    if (!stopFailed && stillCurrent && ui.turn && Array.isArray(ui.turn.items)) {
      /* b-1365：停止即清空 pending；本地 queued 条目一律收敛，带退回文本的按 FIFO 合并回输入框。 */
      const queuedMessages = Array.isArray(stopData.queuedMessages)
        ? stopData.queuedMessages.filter((entry) => entry && typeof entry === 'object')
        : [];
      const restoredIds = new Set(
        queuedMessages.map((entry) => String(entry.queueId || '')).filter(Boolean),
      );
      queuedMessages.forEach((entry) => {
        const qid = String(entry.queueId || '');
        if (qid) recordQueueSettled(ui.turn, qid, { queued: false, queueCancelled: true, queueRestored: true });
      });
      markRestoredEchoes(ui, queuedMessages);
      ui.turn.items.forEach((item) => {
        if (!item || item.kind !== 'user' || !item.queueId || item.queued !== true) return;
        const qid = String(item.queueId);
        item.queued = false;
        item.queueCancelled = true;
        if (restoredIds.has(qid)) {
          item.queueRestored = true;
          recordQueueSettled(ui.turn, qid, { queued: false, queueCancelled: true, queueRestored: true });
        } else {
          recordQueueSettled(ui.turn, qid, { queued: false, queueCancelled: true });
        }
      });
      const texts = queuedMessages
        .map((entry) => String(entry.text == null ? '' : entry.text))
        .filter((text) => text !== '');
      if (texts.length) {
        restoreTextToComposer(texts.join('\n\n'));
        setNotice(`会话已停止，已将 ${texts.length} 条排队消息退回输入框。`, false);
      }
    }
    if (!stopFailed) forgetBackgroundSession(sid);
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
  resetLinkedContextPaused();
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
  ui.sseTabKey = '';
  if (ui.sseRetryTimer !== null) {
    clearTimeout(ui.sseRetryTimer);
    ui.sseRetryTimer = null;
  }
}

function syncSessionLinkedContextFromEvent(event) {
  if (!event || event.type !== 'user_message' || event.command) return;
  if (!event.linkedContext || typeof event.linkedContext !== 'object') return;
  const state = uiState();
  /* b-1395：仅记录最近一份（record.linkedContext 语义），不再锁定 chip */
  const latest = clampLinkedContext(event.linkedContext) || event.linkedContext;
  const injected = event.contextInjected !== false;
  if (state.session && typeof state.session === 'object') {
    state.session.linkedContext = latest;
    state.session.contextInjected = injected;
  }
  if (state.turn) {
    state.turn.linkedContext = latest;
    state.turn.contextInjected = injected;
  }
}

function bumpTurnSeq(turn, seq) {
  if (!turn || !Number.isInteger(seq) || seq < 0) return;
  turn.lastSeq = turn.lastSeq === null || turn.lastSeq === undefined ? seq : Math.max(turn.lastSeq, seq);
  if (turn.firstSeq === null || turn.firstSeq === undefined || seq < turn.firstSeq) turn.firstSeq = seq;
}

function interactionKnown(turn, interactionId) {
  if (!interactionId) return true;
  if (turn.pending && turn.pending[interactionId]) return true;
  return (turn.items || []).some((item) => item
    && (item.kind === 'approval' || item.kind === 'question' || item.kind === 'plan')
    && item.interactionId === interactionId);
}

/* b-1362：snapshot 合并时只应用元数据/pending，不整段 reset 已有 turn。 */
function mergeSnapshotSession(state, session) {
  if (!session || typeof session !== 'object') return;
  const turn = state.turn;
  state.session = session;
  if (session.status) {
    state.status = String(session.status);
    turn.state = String(session.status);
  }
  if (session.model) turn.model = String(session.model);
  if (Array.isArray(session.models)) {
    turn.models = session.models.slice();
    state.models = session.models.slice();
  }
  if (session.version) turn.version = String(session.version);
  if (session.provider) turn.provider = String(session.provider);
  if (session.permissionMode) turn.permissionMode = String(session.permissionMode);
  if (Array.isArray(session.commands)) turn.commands = session.commands.slice();
  if (session.capabilities && typeof session.capabilities === 'object') {
    turn.capabilities = { ...session.capabilities };
  }
  if (session.linkedContext && typeof session.linkedContext === 'object') {
    turn.linkedContext = session.linkedContext;
  } else if (session.linkedContext === null) {
    turn.linkedContext = null;
  }
  if (typeof session.contextInjected === 'boolean') turn.contextInjected = session.contextInjected;
  if (!turn.lastContext && session.lastContext && typeof session.lastContext === 'object') {
    turn.lastContext = { ...session.lastContext };
  }
  if (session.lastContext && typeof session.lastContext === 'object') {
    state.contextUsage = {
      ...(state.contextUsage && typeof state.contextUsage === 'object' ? state.contextUsage : {}),
      ...session.lastContext,
      detail: state.contextDetail,
    };
  }
}

function reconcilePendingEchoes(state) {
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
          attachments: echo.attachments || [],
          linkedContext: echo.contextInjected ? echo.linkedContext : null,
          contextInjected: echo.contextInjected === true,
        });
      }
    } else if (replayed) {
      echo.seen = true;
      echo.resolved = true;
      removePendingEcho(echo);
    }
  });
}

/* 补档重放单条事件（不触发 live 的关流/清状态副作用）。 */
function applyReplayEvent(state, event) {
  if (!event || typeof event !== 'object') return;
  if (event.type === 'user_message' && !event.command) {
    const text = String(event.text == null ? '' : event.text);
    const echo = (state.pendingEchoes || []).find((entry) => !entry.resolved && entry.text === text);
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
          if (Number.isInteger(event.seq)) {
            target.seq = event.seq;
            bumpTurnSeq(state.turn, event.seq);
          }
          target.provider = String(event.provider || target.provider || '');
          target.mode = String(event.mode || target.mode || '');
          target.queued = Boolean(event.queued);
          target.queueId = String(event.queueId || target.queueId || '');
          target.steered = Boolean(event.steered);
          target.linkedContext = event.linkedContext && typeof event.linkedContext === 'object'
            ? event.linkedContext : null;
          target.contextInjected = Boolean(event.contextInjected);
          if (Array.isArray(event.attachments)) target.attachments = normalizeAttachmentMeta(event.attachments);
          applyQueueSettled(state.turn, target);
          if (target.queueId) activateQueuedItem(state.turn, target);
          echo.resolved = true;
          removePendingEcho(echo);
          syncSessionLinkedContextFromEvent(event);
          return;
        }
      } else {
        echo.seen = true;
        echo.resolved = true;
        removePendingEcho(echo);
      }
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
  }
}

/* b-1362：切回标签收到 snapshot 时若 recentEvents 最早 seq > lastSeq+1，循环 GET history 分页补档。 */
async function fetchHistoryGap(sessionId, needFrom, beforeExclusive, state, tabKey) {
  const collected = new Map();
  let before = beforeExclusive;
  let guard = 0;
  while (guard < 60) {
    guard += 1;
    let body;
    try {
      body = await hostApi(
        `${BASE}/history?sessionId=${encodeURIComponent(sessionId)}&limit=200&before=${encodeURIComponent(String(before))}`,
      );
    } catch (_) {
      break;
    }
    if (state.sessionId !== sessionId) break;
    if (tabKey && state.activeTabKey && state.activeTabKey !== tabKey) break;
    const data = (body && body.data) || {};
    const events = Array.isArray(data.events) ? data.events : [];
    if (!events.length) break;
    const seqs = [];
    events.forEach((event) => {
      const seq = event && event.seq;
      if (!Number.isInteger(seq)) return;
      seqs.push(seq);
      if (seq >= needFrom && seq < beforeExclusive) collected.set(seq, event);
    });
    if (!seqs.length) break;
    const minSeq = Math.min(...seqs);
    if (minSeq <= needFrom) break;
    if (data.hasMore === false) break;
    const nextBefore = Number.isInteger(data.nextBefore) ? data.nextBefore : minSeq;
    if (!Number.isInteger(nextBefore) || nextBefore >= before) break;
    before = nextBefore;
  }
  return Array.from(collected.values()).sort((a, b) => a.seq - b.seq);
}

async function applyStreamSnapshot(state, payload, sessionId, tabKey) {
  if (!state.turn) state.turn = createTurnState();
  const turn = state.turn;
  const lastSeq = Number.isInteger(turn.lastSeq) ? turn.lastSeq : 0;
  const session = payload.session && typeof payload.session === 'object' ? payload.session : null;
  if (lastSeq <= 0) {
    /* 首次/无历史 tab：仍整段 applySnapshot 回放最近事件与 pendingInteractions。 */
    applySnapshot(turn, payload);
    Object.keys(state.questionDrafts).forEach((interactionId) => {
      if (!turn.pending[interactionId]) delete state.questionDrafts[interactionId];
    });
    if (session) {
      state.session = session;
      if (Array.isArray(session.commands)) turn.commands = session.commands.slice();
      if (session.capabilities && typeof session.capabilities === 'object') {
        turn.capabilities = { ...session.capabilities };
      }
      if (typeof session.contextInjected === 'boolean') {
        turn.contextInjected = session.contextInjected;
      }
    }
    if (turn.state) state.status = turn.state;
    if (Array.isArray(turn.models) && turn.models.length) state.models = turn.models.slice();
    if (turn.lastContext && typeof turn.lastContext === 'object') {
      state.contextUsage = {
        ...(state.contextUsage && typeof state.contextUsage === 'object' ? state.contextUsage : {}),
        ...turn.lastContext,
        detail: state.contextDetail,
      };
    }
    reconcilePendingEchoes(state);
    paint();
    return;
  }
  /* 已有 turn：保留状态与事件游标，只应用 seq>lastSeq 的事件（断档先经 GET history 补齐）。 */
  const recent = Array.isArray(payload.recentEvents) ? payload.recentEvents : [];
  const fresh = recent
    .filter((event) => event && Number.isInteger(event.seq) && event.seq > lastSeq)
    .slice()
    .sort((a, b) => a.seq - b.seq);
  let gapEvents = [];
  const earliest = fresh.length ? fresh[0].seq : null;
  if (earliest !== null && earliest > lastSeq + 1) {
    gapEvents = await fetchHistoryGap(sessionId, lastSeq + 1, earliest, state, tabKey);
    if (state.sessionId !== sessionId) return;
    if (tabKey && state.activeTabKey && state.activeTabKey !== tabKey) return;
  }
  const replay = new Map();
  const cursor = Number.isInteger(turn.lastSeq) ? turn.lastSeq : lastSeq;
  gapEvents.concat(fresh).forEach((event) => {
    const seq = event && event.seq;
    if (!Number.isInteger(seq) || seq <= cursor) return;
    replay.set(seq, event);
  });
  Array.from(replay.keys()).sort((a, b) => a - b).forEach((seq) => {
    applyReplayEvent(state, replay.get(seq));
  });
  const pending = Array.isArray(payload.pendingInteractions) ? payload.pendingInteractions : [];
  pending.forEach((event) => {
    const interactionId = String((event && (event.interactionId || event.eventId)) || '');
    if (!interactionId || interactionKnown(turn, interactionId)) return;
    applyNormalizedEvent(turn, event);
  });
  if (session) mergeSnapshotSession(state, session);
  reconcileQueueFromSnapshot(turn, payload.pendingMessages);
  Object.keys(state.questionDrafts).forEach((interactionId) => {
    if (!turn.pending[interactionId]) delete state.questionDrafts[interactionId];
  });
  if (turn.lastContext && typeof turn.lastContext === 'object') {
    state.contextUsage = {
      ...(state.contextUsage && typeof state.contextUsage === 'object' ? state.contextUsage : {}),
      ...turn.lastContext,
      detail: state.contextDetail,
    };
  }
  reconcilePendingEchoes(state);
  paint();
}

function handleStreamMessage(tabKey, sessionId, message) {
  if (!message || typeof message !== 'object') return;
  const state = uiState();
  if (state.sessionId !== sessionId) return;
  if (tabKey) {
    const tab = state.tabs.find((item) => item.key === tabKey) || null;
    if (state.tabs.length && !tab) return;
    if (tab) {
      const sid = tabSessionId(tab);
      if (sid && sid !== sessionId) return;
    }
    if (state.activeTabKey && state.activeTabKey !== tabKey) return;
  }
  const payload = message.event && typeof message.event === 'object' ? message.event : null;
  if (message.type === 'snapshot' && payload) {
    void applyStreamSnapshot(state, payload, sessionId, tabKey);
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
          if (Number.isInteger(event.seq)) {
            target.seq = event.seq;
            bumpTurnSeq(state.turn, event.seq);
          }
          target.provider = String(event.provider || target.provider || '');
          target.mode = String(event.mode || target.mode || '');
          target.queued = Boolean(event.queued);
          target.queueId = String(event.queueId || target.queueId || '');
          target.steered = Boolean(event.steered);
          target.linkedContext = event.linkedContext && typeof event.linkedContext === 'object'
            ? event.linkedContext : null;
          target.contextInjected = Boolean(event.contextInjected);
          if (Array.isArray(event.attachments)) target.attachments = normalizeAttachmentMeta(event.attachments);
          /* b-1371 F6：迟到的 user_message 回声不得把已 cleared/withdrawn 的 queueId 改回「排队中」。 */
          applyQueueSettled(state.turn, target);
          if (target.queueId) activateQueuedItem(state.turn, target);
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
  /* b-1656：非 ephemeral 带 seq 事件按游标幂等——已由快照/补档/上次投递应用过的 seq 不重复应用
   * （ephemeral 无 seq 且不受此限；回声分支在此之上先处理）。 */
  if (
    event.ephemeral !== true
    && Number.isInteger(event.seq)
    && state.turn
    && Number.isInteger(state.turn.lastSeq)
    && event.seq <= state.turn.lastSeq
  ) {
    return;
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
      settlePendingQuestions(state.turn, '已随会话停止');
      clearSessionScopedState({ keepTurn: true });
      resetLinkedContextPaused();
      paint();
      return;
    }
  }
  paint();
  if (event.type === 'compact_boundary' && state.sessionId && capabilityEnabled('context')) {
    refreshContext(state.contextDetail || 'summary');
  }
  if (event.type === 'turn_completed' && state.sessionId && capabilityEnabled('context')) {
    lastTurnCompletedAt = Date.now();
    refreshContextAfterTurn(state);
  } else if (event.type === 'session_state' && String(event.state || '') === 'idle'
    && state.sessionId && capabilityEnabled('context')
    && Date.now() - lastTurnCompletedAt > 600) {
    refreshContextAfterTurn(state);
  }
}

function openEventStream(sessionId, tabKey) {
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
  const streamTabKey = tabKey || ui.activeTabKey || '';
  ui.sse = source;
  ui.sseSessionId = sessionId;
  ui.sseTabKey = streamTabKey;
  const onMessage = (message) => {
    if (ui.sse !== source) return;
    let parsed;
    try {
      parsed = JSON.parse(message.data);
    } catch (_) {
      return;
    }
    handleStreamMessage(streamTabKey, sessionId, parsed);
  };
  EVENT_TYPES.forEach((type) => source.addEventListener(type, onMessage));
  source.onerror = () => {
    if (ui.sse !== source) return;
    if (ui.status === 'stopped' || ui.sessionId !== sessionId
      || (streamTabKey && ui.activeTabKey !== streamTabKey)) {
      closeEventStream();
      return;
    }
    if (source.readyState === 2) {
      closeEventStream();
      setNotice('事件流已断开，正在重连…', false);
      paint();
      ui.sseRetryTimer = setTimeout(() => {
        ui.sseRetryTimer = null;
        if (ui.sessionId === sessionId && ui.activeTabKey === streamTabKey
          && panelActive() && ui.status !== 'stopped') {
          openEventStream(sessionId, streamTabKey);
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
  if (!questionDraftComplete(item.questions, item.draft)) {
    syncQuestionFormState(form);
    setNotice('请先回答全部问题再提交。', true);
    paint();
    return;
  }
  const answers = questionAnswersFromForm(form, item.questions, item.provider || ui.provider);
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

/* b-1362：离开页签/窗口隐藏只 detach——关活动 SSE、清 UI 定时器、标记隐藏；绝不停止任何 tab 会话。 */
function teardownSession(reason) {
  void reason;
  closeEventStream();
  stopCheckTimer();
  ui.detached = true;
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
  /* 离开页签/窗口隐藏：即使尚无 sessionId（例如 start 在途）也先 detach，绝不停止或取消。 */
  if (!active || action === 'detach') {
    stopCheckTimer();
    teardownSession('离开页签');
    if (project !== ui.lastProject) {
      ui.lastProject = project;
      paint();
    }
    return;
  }
  ui.detached = false;
  if (ui.checkTimer === null) startCheckTimer();
  if (project !== ui.lastProject) {
    ui.lastProject = project;
    paint();
  }
}

export function onHostUiEvent(event) {
  if (!event || !event.kind) return;
  const kind = String(event.kind);
  if (kind === 'text.quote') {
    if (panelActive()) {
      ui.detached = false;
      ensureActiveStream();
    }
    applyTextQuote(event);
    return;
  }
  if (kind === 'project.changed' || kind === 'view.changed'
    || kind === 'tabs.changed' || kind === 'window.changed') {
    enforceLifecycle();
  }
  if ((kind === 'tabs.changed' || kind === 'view.changed' || kind === 'project.changed')
    && quotedPageChanged()) {
    ui.quotedContext = null;
    ui.quotedTabId = '';
    ui.quotedView = '';
  }
  if (kind === 'tabs.changed' || kind === 'view.changed' || kind === 'selection.changed'
    || kind === 'project.changed' || kind === 'window.changed') {
    refreshLinkedContextFromHost();
    if (panelActive()) {
      ui.detached = false;
      ensureActiveStream();
      paint();
    }
  }
}

export function onDocumentVisibility() {
  if (typeof document !== 'undefined' && document.hidden) {
    enforceLifecycle();
    flushPersistNow();
    return;
  }
  ui.detached = false;
  enforceLifecycle();
  if (panelActive()) ensureActiveStream();
}

export function onPageHide() {
  flushPersistNow();
}

/* ---------------- 绑定 / 激活 ---------------- */

/* b-1366：输入区键位纯函数。
 * Enter/Shift+Enter → null（原生换行）；Ctrl/⌘+Enter → 'queue'（排队发送）；
 * Ctrl/⌘+Shift+Enter → 'steer'（引导）；Alt/IME/其它组合 → null（不拦截）。 */
export function resolveComposerKeyIntent(event) {
  if (!event || event.key !== 'Enter') return null;
  if (event.isComposing || event.keyCode === 229) return null;
  if (event.altKey) return null;
  const platformChord = Boolean(event.ctrlKey) !== Boolean(event.metaKey);
  if (!platformChord) return null;
  return event.shiftKey ? 'steer' : 'queue';
}

function isSendKey(event) {
  return Boolean(resolveComposerKeyIntent(event));
}

function queryAllNodes(root, selector) {
  if (!root || typeof root.querySelectorAll !== 'function') return [];
  try {
    const list = root.querySelectorAll(selector);
    return list && typeof list.length === 'number' ? Array.from(list) : [];
  } catch (_) {
    return [];
  }
}

function closestNode(target, selector) {
  if (!target || typeof target.closest !== 'function') return null;
  try {
    return target.closest(selector);
  } catch (_) {
    return null;
  }
}

function focusNode(node) {
  if (node && typeof node.focus === 'function') {
    try {
      node.focus();
      return true;
    } catch (_) {
      /* ignore */
    }
  }
  return false;
}

function focusComposer(root) {
  const scope = root || findTabRoot();
  if (!scope || typeof scope.querySelector !== 'function') return;
  focusNode(scope.querySelector('[data-ap-input]'));
}

function focusPopoverTrigger(root, kind) {
  const scope = root || findTabRoot();
  if (!scope || typeof scope.querySelector !== 'function') return;
  const selector = kind === 'model' ? '[data-ap-action="toggle-model-pop"]' : '[data-ap-action="toggle-mode-pop"]';
  focusNode(scope.querySelector(selector));
}

function focusHistoryToggle(root) {
  const scope = root || findTabRoot();
  if (!scope || typeof scope.querySelector !== 'function') return;
  const target = scope.querySelector('.agent-panel-chat-tab-actions [data-ap-action="toggle-history"]')
    || scope.querySelector('[data-ap-tab-row] [data-ap-action="toggle-history"]')
    || scope.querySelector('[data-ap-action="toggle-history"]');
  focusNode(target);
}

function focusHistoryDrawer(root) {
  const scope = root || findTabRoot();
  if (!scope || typeof scope.querySelector !== 'function') return;
  if (focusNode(scope.querySelector('[data-ap-session-search]'))) return;
  const first = scope.querySelector('[data-ap-session-hit]');
  if (focusNode(first)) return;
  focusNode(scope.querySelector('[data-ap-sessions] [data-ap-action="toggle-history"]'));
}

function popoverSelector(kind) {
  return kind === 'model' ? '[data-ap-model-popover]' : '[data-ap-mode-popover]';
}

function popoverMenuItems(pop) {
  if (!pop || typeof pop.querySelectorAll !== 'function') return [];
  try {
    const list = pop.querySelectorAll('[data-ap-permission-option], [data-ap-model-option]');
    return Array.from(list || []).filter((node) => node && !node.disabled);
  } catch (_) {
    return [];
  }
}

function focusMenuItem(pop, which) {
  const items = popoverMenuItems(pop);
  if (!items.length) return false;
  return focusNode(items[which === 'last' ? items.length - 1 : 0]);
}

function moveMenuFocus(pop, key) {
  const items = popoverMenuItems(pop);
  if (!items.length) return;
  const doc = (pop && pop.ownerDocument) || (typeof document !== 'undefined' ? document : null);
  const active = doc && doc.activeElement ? doc.activeElement : null;
  let idx = items.indexOf(active);
  if (key === 'Home') idx = 0;
  else if (key === 'End') idx = items.length - 1;
  else if (key === 'ArrowDown') idx = idx < 0 ? 0 : (idx + 1) % items.length;
  else if (key === 'ArrowUp') idx = idx < 0 ? items.length - 1 : (idx - 1 + items.length) % items.length;
  else return;
  focusNode(items[idx]);
}

function openComposerPopover(kind, which) {
  ui.modePopOpen = kind === 'mode';
  ui.modelPopOpen = kind === 'model';
  paint();
  const root = findTabRoot();
  const pop = root && typeof root.querySelector === 'function' ? root.querySelector(popoverSelector(kind)) : null;
  focusMenuItem(pop, which);
}

/* 动态挂 id 供 aria-controls 引用（模板里不写静态 id）。 */
function wirePopoverAria(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const bind = (node, attrs) => {
    if (!node || typeof node.setAttribute !== 'function') return;
    Object.keys(attrs).forEach((name) => node.setAttribute(name, attrs[name]));
  };
  bind(root.querySelector('[data-ap-mode-popover]'), { id: 'agent-panel-mode-popover' });
  bind(root.querySelector('[data-ap-model-popover]'), { id: 'agent-panel-model-popover' });
  bind(root.querySelector('[data-ap-sessions]'), { id: 'agent-panel-history-drawer' });
  bind(root.querySelector('[data-ap-action="toggle-mode-pop"]'), {
    'aria-haspopup': 'dialog',
    'aria-controls': 'agent-panel-mode-popover',
    'aria-expanded': ui.modePopOpen ? 'true' : 'false',
  });
  bind(root.querySelector('[data-ap-action="toggle-model-pop"]'), {
    'aria-haspopup': 'dialog',
    'aria-controls': 'agent-panel-model-popover',
    'aria-expanded': ui.modelPopOpen ? 'true' : 'false',
  });
  const historyAttrs = {
    'aria-haspopup': 'dialog',
    'aria-controls': 'agent-panel-history-drawer',
    'aria-expanded': ui.historyDrawerOpen ? 'true' : 'false',
  };
  const historyToggles = queryAllNodes(root, '[data-ap-action="toggle-history"]');
  if (historyToggles.length) {
    historyToggles.forEach((btn) => bind(btn, historyAttrs));
  } else {
    bind(root.querySelector('[data-ap-action="toggle-history"]'), historyAttrs);
  }
}

function paintHistoryAria(root) {
  if (!root || typeof root.querySelector !== 'function') return;
  const open = ui.historyDrawerOpen ? 'true' : 'false';
  const candidates = [
    root.querySelector('.agent-panel-chat-tab-actions [data-ap-action="toggle-history"]'),
    root.querySelector('[data-ap-sessions] [data-ap-action="toggle-history"]'),
  ].concat(queryAllNodes(root, '[data-ap-action="toggle-history"]'));
  candidates.forEach((btn) => {
    if (btn && typeof btn.setAttribute === 'function') btn.setAttribute('aria-expanded', open);
  });
}

/* Esc 统一优先级链：重命名/搜索输入（调用前已处理）→ navToc → mode/model 弹层 → 历史抽屉 → 中断/停止。
 * b-1365：队列条按钮上的 Esc 也走此链（不依赖 isInput），运行中触发 interruptSession（带回填排队文本）。 */
function handleComposerEscape(event) {
  if (!event || event.key !== 'Escape') return false;
  if (closestNode(event.target, 'dialog')) return false;
  if (ui.slashOpen) {
    resetSlashMenuState();
    renderSlashMenu(findTabRoot());
    return true;
  }
  if (ui.navTocOpen) {
    ui.navTocOpen = false;
    ui.directoryMessage = '';
    paint();
    return true;
  }
  if (ui.modePopOpen || ui.modelPopOpen) {
    const kind = ui.modePopOpen ? 'mode' : 'model';
    ui.modePopOpen = false;
    ui.modelPopOpen = false;
    paint();
    focusPopoverTrigger(findTabRoot(), kind);
    return true;
  }
  if (ui.historyDrawerOpen) {
    ui.historyDrawerOpen = false;
    paint();
    focusHistoryToggle(findTabRoot());
    return true;
  }
  if (ui.sessionId || ui.starting) {
    /* E4 F07：Esc 只在运行中中断当前轮；starting/空闲一律不发 session/stop。 */
    if (ui.starting) return false;
    if (sessionRunning()) {
      interruptSession('手动停止');
      return true;
    }
    return false;
  }
  return false;
}

function bindTabControls(root, signal) {
  const opts = { signal };
  bindContextPanelEvents(root);
  wirePopoverAria(root);
  const slashMenuNode = root.querySelector('[data-ap-slash-menu]');
  if (slashMenuNode && typeof slashMenuNode.addEventListener === 'function') {
    /* b-1415：mousedown preventDefault 保留输入框焦点，再选中当前项（点击本身不触发发送）。 */
    slashMenuNode.addEventListener('mousedown', (event) => {
      const item = closestNode(event && event.target, '[data-ap-slash-item]');
      if (!item) return;
      if (typeof event.preventDefault === 'function') event.preventDefault();
      const raw = item.dataset ? String(item.dataset.apSlashItem == null ? '' : item.dataset.apSlashItem) : '';
      const idx = Number(raw);
      selectSlashCommand(root, raw !== '' && Number.isInteger(idx) ? idx : ui.slashIndex);
    }, opts);
  }
  root.addEventListener('click', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const insideSlashMenu = target.closest('[data-ap-slash-menu]');
    if (!insideSlashMenu && ui.slashOpen) {
      resetSlashMenuState();
      renderSlashMenu(root);
    }
    const stickyUserBar = target.closest('[data-ap-sticky-user]');
    if (stickyUserBar) {
      scrollToStickyUserMessage(root);
      return;
    }
    const tabMenuItem = target.closest('[data-ap-tab-menu-item]');
    if (tabMenuItem) {
      if (tabMenuItem.disabled) return;
      handleTabMenuAction(String((tabMenuItem.dataset && tabMenuItem.dataset.apTabMenuItem) || ''));
      return;
    }
    if (ui.tabMenu && !target.closest('[data-ap-tab-menu]')) closeTabMenu();
    const previewClose = target.closest('[data-ap-preview-close]');
    if (previewClose) {
      closeImagePreview();
      return;
    }
    const previewTrigger = target.closest('[data-ap-attachment-preview]');
    if (previewTrigger) {
      const attachmentId = String((previewTrigger.dataset && previewTrigger.dataset.apAttachmentPreview) || '');
      if (attachmentId) {
        openImagePreview(root, {
          id: attachmentId,
          name: String((previewTrigger.dataset && previewTrigger.dataset.apAttachmentName) || ''),
          mime: String((previewTrigger.dataset && previewTrigger.dataset.apAttachmentMime) || ''),
          trigger: previewTrigger,
        });
      }
      return;
    }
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
      pauseLinkedContext();
      return;
    }
    const quoteClear = target.closest('[data-ap-quote-clear]');
    if (quoteClear) {
      clearQuotedContext();
      return;
    }
    const chipResume = target.closest('[data-ap-chip-resume]');
    if (chipResume) {
      resumeLinkedContext();
      return;
    }
    const openNewTabBtn = target.closest('[data-ap-session-open-tab]');
    if (openNewTabBtn) {
      if (openNewTabBtn.disabled) return;
      openSessionInNewTab(String(openNewTabBtn.dataset.apSessionOpenTab || ''));
      return;
    }
    const sessionOpen = target.closest('[data-ap-session-open]');
    if (sessionOpen) {
      if (sessionOpen.disabled) return;
      resumeSession(String(sessionOpen.dataset.apSessionOpen || ''));
      return;
    }
    const searchClearBtn = target.closest('[data-ap-session-search-clear]');
    if (searchClearBtn) {
      if (searchClearBtn.disabled) return;
      clearSessionSearch();
      return;
    }
    const filterBtn = target.closest('[data-ap-session-filter]');
    if (filterBtn) {
      if (filterBtn.disabled) return;
      setSessionListScope(String((filterBtn.dataset && filterBtn.dataset.apSessionFilter) || 'active'));
      return;
    }
    const groupToggleBtn = target.closest('[data-ap-session-group-toggle]');
    if (groupToggleBtn) {
      if (groupToggleBtn.disabled) return;
      ui.sessionGroupByProject = !ui.sessionGroupByProject;
      ui.sessionSearchVersion += 1;
      paint();
      return;
    }
    const renameBtn = target.closest('[data-ap-session-rename]');
    if (renameBtn) {
      if (renameBtn.disabled) return;
      openSessionMetaDialog(String((renameBtn.dataset && renameBtn.dataset.apSessionRename) || ''));
      return;
    }
    const archiveBtn = target.closest('[data-ap-session-archive]');
    if (archiveBtn) {
      if (archiveBtn.disabled) return;
      const sid = String((archiveBtn.dataset && archiveBtn.dataset.apSessionArchive) || '');
      const archivedNow = String((archiveBtn.dataset && archiveBtn.dataset.apSessionArchived) || '') === '1';
      sessionMetaAction(sid, { archived: !archivedNow }, null);
      return;
    }
    const pinBtn = target.closest('[data-ap-session-pin]');
    if (pinBtn) {
      if (pinBtn.disabled) return;
      const sid = String((pinBtn.dataset && pinBtn.dataset.apSessionPin) || '');
      const pinnedNow = String((pinBtn.dataset && pinBtn.dataset.apSessionPinned) || '') === '1';
      sessionMetaAction(sid, { isPinned: !pinnedNow }, null);
      return;
    }
    const deleteBtn = target.closest('[data-ap-session-delete]');
    if (deleteBtn) {
      if (deleteBtn.disabled) return;
      openSessionDeleteDialog(String((deleteBtn.dataset && deleteBtn.dataset.apSessionDelete) || ''));
      return;
    }
    const metaCancelBtn = target.closest('[data-ap-session-meta-cancel]');
    if (metaCancelBtn) {
      closeSessionMetaDialog();
      return;
    }
    const metaSaveBtn = target.closest('[data-ap-session-meta-save]');
    if (metaSaveBtn) {
      saveSessionRename();
      return;
    }
    const deleteCancelBtn = target.closest('[data-ap-session-delete-cancel]');
    if (deleteCancelBtn) {
      closeSessionDeleteDialog();
      return;
    }
    const deleteConfirmBtn = target.closest('[data-ap-session-delete-confirm-ok]');
    if (deleteConfirmBtn) {
      confirmSessionDelete();
      return;
    }
    const tocItem = target.closest('[data-ap-toc-item]');
    if (tocItem) {
      const rawSeq = tocItem.dataset ? tocItem.dataset.apTocSeq : '';
      const parsedSeq = rawSeq !== undefined && rawSeq !== null && String(rawSeq).trim() !== ''
        ? Number(rawSeq)
        : NaN;
      const key = tocItem.dataset && tocItem.dataset.apTocKey ? String(tocItem.dataset.apTocKey) : '';
      revealDirectoryEntry(Number.isInteger(parsedSeq) ? parsedSeq : null, key);
      return;
    }
    const insideToc = target.closest('[data-ap-toc-popover]');
    const tocToggle = target.closest('[data-ap-action="nav-toc"]');
    if (!insideToc && !tocToggle && ui.navTocOpen) {
      ui.navTocOpen = false;
      ui.directoryMessage = '';
      paint();
    }
    const removeAttachment = target.closest('[data-ap-attachment-remove]');
    if (removeAttachment) {
      const aid = String((removeAttachment.dataset && removeAttachment.dataset.apAttachmentRemove) || '');
      if (aid) {
        ui.attachments = (ui.attachments || []).filter((item) => String(item && item.id) !== aid);
        paint();
      }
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
    if (typeof actionBtn.getAttribute === 'function'
      && actionBtn.getAttribute('aria-disabled') === 'true') return;
    const action = String(actionBtn.dataset.apAction || '');
    if (action === 'refresh-state') refreshState(true);
    else if (action === 'new-session' || action === 'start') newSessionTab();
    else if (action === 'new-conversation') newConversationInCurrentTab();
    else if (action === 'undo-close-tab') undoLatestClosedTab();
    else if (action === 'open-tour') requestHostTour(AGENT_CHAT_TOUR_ID);
    else if (action === 'open-settings') requestHostSettingsPanel(SETTINGS_PANEL_ID);
    else if (action === 'toggle-history') {
      const opening = !ui.historyDrawerOpen;
      ui.historyDrawerOpen = opening;
      paint();
      if (opening) {
        refreshState(false);
        focusHistoryDrawer(root);
      } else {
        focusHistoryToggle(root);
      }
    } else if (action === 'toggle-mode-pop') {
      ui.modePopOpen = !ui.modePopOpen;
      ui.modelPopOpen = false;
      paint();
    } else if (action === 'toggle-model-pop') {
      ui.modelPopOpen = !ui.modelPopOpen;
      ui.modePopOpen = false;
      paint();
    } else if (action === 'queue-steer' || action === 'queue-edit' || action === 'queue-discard') {
      const qid = String((actionBtn.dataset && actionBtn.dataset.apQueueId) || '');
      if (qid) handleQueueAction(action, qid);
    } else if (action === 'stop') {
      /* E4 F07：停止按钮只中断当前轮（不 stopSession/不杀进程）；starting 阶段不显示按钮。 */
      if (!ui.starting && sessionRunning()) interruptSession('手动停止');
    } else if (action === 'send') sendMessage();
    else if (action === 'attach-file') openAttachmentPicker(root);
    else if (action === 'toggle-ask-dock') {
      ui.askDockCollapsed = !ui.askDockCollapsed;
      paint();
    } else if (action === 'open-context') {
      ui.contextPanelOpen = true;
      paint();
      if (ui.sessionId && capabilityEnabled('context')) {
        refreshContext(ui.contextDetail || 'summary', { openPanel: true });
      }
    } else if (action === 'context-refresh') {
      refreshContext(
        String(actionBtn.dataset.apContextDetail || ui.contextDetail || 'summary'),
        { openPanel: true },
      );
    } else if (action === 'preview-zoom') {
      if (ui.preview) {
        ui.preview.zoom = ui.preview.zoom === 'actual' ? 'fit' : 'actual';
        paintPreview(root);
      }
    } else if (action === 'nav-top') scrollEventsToEdge('top');
    else if (action === 'nav-prev') scrollEventsToEdge('prev');
    else if (action === 'nav-toc') toggleDirectory();
    else if (action === 'nav-next') scrollEventsToEdge('next');
    else if (action === 'nav-bottom') scrollEventsToEdge('bottom');
  }, opts);

  root.addEventListener('dblclick', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabBadge = target.closest('[data-ap-tab]');
    if (!tabBadge) return;
    if (typeof event.preventDefault === 'function') event.preventDefault();
    /* b-1383：双击标签标题进入内联改名（Enter 确认 / Esc 取消 / 失焦按提交处理）。 */
    const key = String((tabBadge.dataset && tabBadge.dataset.apTab) || '');
    if (key) beginTabRename(key);
  }, opts);

  root.addEventListener('auxclick', (event) => {
    if (!event || event.button !== 1) return;
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabTarget = target.closest('[data-ap-tab]') || target.closest('[data-ap-tab-wrap]');
    if (!tabTarget) return;
    if (typeof event.preventDefault === 'function') event.preventDefault();
    /* 仅 1 个标签时禁止中键关闭（与右键菜单 Close tab 置灰同规则；× 按钮沿用既有撤销栈行为）。 */
    if (ui.tabs.length <= 1) return;
    const key = String((tabTarget.dataset && (tabTarget.dataset.apTab || tabTarget.dataset.apTabWrap)) || '');
    if (key) closeSessionTab(key);
  }, opts);

  root.addEventListener('paste', (event) => {
    handleComposerPaste(event);
  }, opts);

  root.addEventListener('contextmenu', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabTarget = target.closest('[data-ap-tab]') || target.closest('[data-ap-tab-wrap]');
    if (!tabTarget) return;
    if (typeof event.preventDefault === 'function') event.preventDefault();
    const key = String((tabTarget.dataset && (tabTarget.dataset.apTab || tabTarget.dataset.apTabWrap)) || '');
    if (key) openTabMenu(key, event.clientX, event.clientY, tabTarget);
  }, opts);

  const setTabDragClass = (node, cls, on) => {
    if (!node || !node.classList) return;
    if (on) {
      if (typeof node.classList.add === 'function') node.classList.add(cls);
    } else if (typeof node.classList.remove === 'function') {
      node.classList.remove(cls);
    }
  };
  const tabWrapOf = (target) => (target && typeof target.closest === 'function'
    ? (target.closest('[data-ap-tab-wrap]') || target.closest('[data-ap-tab]'))
    : null);
  const clearTabDropClasses = () => {
    queryAllNodes(root, '.agent-panel-chat-tab-drop, .agent-panel-chat-tab-dragging').forEach((node) => {
      setTabDragClass(node, 'agent-panel-chat-tab-drop', false);
      setTabDragClass(node, 'agent-panel-chat-tab-dragging', false);
    });
  };

  root.addEventListener('dragstart', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabBadge = target.closest('[data-ap-tab]');
    if (!tabBadge) return;
    const key = String((tabBadge.dataset && tabBadge.dataset.apTab) || '');
    ui.dragTabKey = key;
    setTabDragClass(tabWrapOf(target), 'agent-panel-chat-tab-dragging', true);
    if (event.dataTransfer) {
      try {
        event.dataTransfer.setData('text/plain', key);
        event.dataTransfer.effectAllowed = 'move';
      } catch (_) {
        /* ignore */
      }
    }
  }, opts);

  root.addEventListener('dragover', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (!target.closest('[data-ap-tab]') && !target.closest('[data-ap-tab-wrap]')) return;
    if (typeof event.preventDefault === 'function') event.preventDefault();
    clearTabDropClasses();
    setTabDragClass(tabWrapOf(target), 'agent-panel-chat-tab-drop', true);
  }, opts);

  root.addEventListener('drop', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabTarget = target.closest('[data-ap-tab]') || target.closest('[data-ap-tab-wrap]');
    if (!tabTarget) return;
    if (typeof event.preventDefault === 'function') event.preventDefault();
    let dragged = ui.dragTabKey;
    if (event.dataTransfer && typeof event.dataTransfer.getData === 'function') {
      try {
        const carried = String(event.dataTransfer.getData('text/plain') || '');
        if (carried) dragged = carried;
      } catch (_) {
        /* ignore */
      }
    }
    const beforeKey = String((tabTarget.dataset && (tabTarget.dataset.apTab || tabTarget.dataset.apTabWrap)) || '');
    ui.dragTabKey = '';
    clearTabDropClasses();
    if (dragged) moveTab(dragged, beforeKey);
    else paint();
  }, opts);

  root.addEventListener('dragend', () => {
    ui.dragTabKey = '';
    clearTabDropClasses();
  }, opts);

  const previewDialog = root.querySelector('[data-ap-preview-dialog]');
  if (previewDialog && typeof previewDialog.addEventListener === 'function') {
    previewDialog.addEventListener('cancel', (event) => {
      if (event && typeof event.preventDefault === 'function') event.preventDefault();
      closeImagePreview();
    }, opts);
    previewDialog.addEventListener('click', (event) => {
      if (event && event.target === previewDialog) closeImagePreview();
    }, opts);
  }

  const ownerDoc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (ownerDoc && typeof ownerDoc.addEventListener === 'function') {
    ownerDoc.addEventListener('click', (event) => {
      if (!ui.tabMenu) return;
      const target = event && event.target;
      const inside = target && typeof target.closest === 'function' && target.closest('[data-ap-tab-menu]');
      if (!inside) closeTabMenu();
    }, opts);
    ownerDoc.addEventListener('keydown', (event) => {
      if (!ui.tabMenu || !event || event.key !== 'Escape') return;
      if (typeof event.preventDefault === 'function') event.preventDefault();
      closeTabMenu({ restoreFocus: true });
    }, opts);
  }

  root.addEventListener('mouseover', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.closest('[data-ap-tab-undo]')) setTabUndoHover(true);
  }, opts);

  root.addEventListener('mouseout', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.closest('[data-ap-tab-undo]')) setTabUndoHover(false);
  }, opts);

  root.addEventListener('focusin', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.closest('[data-ap-tab-undo]')) setTabUndoFocus(true);
  }, opts);

  root.addEventListener('focusout', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.closest('[data-ap-tab-undo]')) setTabUndoFocus(false);
  }, opts);

  const navEventsBox = root.querySelector('[data-ap-events]');
  if (navEventsBox && typeof navEventsBox.addEventListener === 'function') {
    let scrollFrame = 0;
    const syncOnScroll = () => {
      scrollFrame = 0;
      updateNavVisibility(root);
      paintStickyUser(root);
    };
    navEventsBox.addEventListener('scroll', () => {
      if (signal && signal.aborted) return;
      if (typeof requestAnimationFrame !== 'function') {
        syncOnScroll();
        return;
      }
      if (scrollFrame) return;
      scrollFrame = requestAnimationFrame(syncOnScroll);
    }, opts);
  }

  root.addEventListener('input', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const questionForm = target.closest('[data-ap-question-form]');
    if (questionForm) {
      syncQuestionFormState(questionForm);
      return;
    }
    if (target.matches && target.matches('[data-ap-session-search]')) {
      if (ui.sessionSearchComposing) return;
      handleSessionSearchInput(target.value);
      return;
    }
    if (target.matches && target.matches('[data-ap-input]')) {
      autosizeInput(target);
      paintComposerActions(root);
      updateSlashMenu(root, target);
    }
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

  root.addEventListener('search', (event) => {
    const target = event.target;
    if (target && typeof target.matches === 'function' && target.matches('[data-ap-session-search]')) {
      if (ui.sessionSearchComposing) return;
      handleSessionSearchInput(target.value == null ? '' : target.value);
    }
  }, opts);

  root.addEventListener('compositionstart', (event) => {
    const target = event.target;
    if (target && typeof target.matches === 'function' && target.matches('[data-ap-session-search]')) {
      ui.sessionSearchComposing = true;
    }
  }, opts);

  root.addEventListener('compositionend', (event) => {
    const target = event.target;
    if (target && typeof target.matches === 'function' && target.matches('[data-ap-session-search]')) {
      ui.sessionSearchComposing = false;
      handleSessionSearchInput(target.value == null ? '' : target.value);
    }
  }, opts);

  root.addEventListener('change', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const questionForm = target.closest('[data-ap-question-form]');
    if (questionForm) {
      syncQuestionFormState(questionForm);
      return;
    }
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
    if (ui.tabMenu && event.key === 'Escape') {
      if (typeof event.preventDefault === 'function') event.preventDefault();
      if (typeof event.stopPropagation === 'function') event.stopPropagation();
      closeTabMenu({ restoreFocus: true });
      return;
    }
    if (target && typeof target.matches === 'function' && target.matches('[data-ap-tab-label-input]')) {
      /* 重命名输入框自己的 keydown 已处理 Enter/Escape；不再触发发送/停止 */
      return;
    }
    if (target && typeof target.matches === 'function' && target.matches('[data-ap-session-search]')) {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === 'Enter') {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        handleSessionSearchInput(target.value == null ? '' : target.value, { immediate: true });
        return;
      }
      if (event.key === 'Escape') {
        const query = String(ui.sessionSearchQuery || target.value || '').trim();
        if (query) {
          if (typeof event.preventDefault === 'function') event.preventDefault();
          clearSessionSearch();
          return;
        }
        /* 搜索为空：不 return，继续走统一 Esc 链（关闭历史抽屉并还焦点） */
      } else {
        return;
      }
    }
    if (event.key === 'F2' && target && typeof target.closest === 'function') {
      const renameBadge = target.closest('[data-ap-tab]');
      if (renameBadge) {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        const key = String((renameBadge.dataset && renameBadge.dataset.apTab) || '');
        if (key) beginTabRename(key);
        return;
      }
    }
    /* IME 组合输入一律不拦截（含 Shift+Tab / Esc / 发送键） */
    if (event.isComposing || event.keyCode === 229) return;
    if (closestNode(target, 'dialog')) return;

    /* 弹层芯片：ArrowDown/ArrowUp 打开并聚焦首/末项 */
    const modeTrigger = closestNode(target, '[data-ap-action="toggle-mode-pop"]');
    const modelTrigger = closestNode(target, '[data-ap-action="toggle-model-pop"]');
    if ((modeTrigger || modelTrigger) && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
      if (typeof event.preventDefault === 'function') event.preventDefault();
      openComposerPopover(modeTrigger ? 'mode' : 'model', event.key === 'ArrowUp' ? 'last' : 'first');
      return;
    }

    /* 弹层内：方向键循环 / Home / End / Enter 选择 / Esc 关闭并还焦点 */
    const modePop = closestNode(target, '[data-ap-mode-popover]');
    const modelPop = closestNode(target, '[data-ap-model-popover]');
    if (modePop || modelPop) {
      const pop = modePop || modelPop;
      const isSelect = Boolean(target && String(target.tagName || '').toUpperCase() === 'SELECT');
      const isRange = Boolean(
        (target && typeof target.matches === 'function' && target.matches('[data-ap-effort]'))
        || closestNode(target, '[data-ap-effort]'),
      );
      if (!isSelect && !isRange && ['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        moveMenuFocus(pop, event.key);
        return;
      }
      if (event.key === 'Enter' && !isSelect && !isRange) {
        const permItem = closestNode(target, '[data-ap-permission-option]');
        const modelItem = closestNode(target, '[data-ap-model-option]');
        if (permItem) {
          if (typeof event.preventDefault === 'function') event.preventDefault();
          if (!permItem.disabled) {
            selectPermissionValue(String((permItem.dataset && permItem.dataset.apPermissionOption) || ''));
          }
          return;
        }
        if (modelItem) {
          if (typeof event.preventDefault === 'function') event.preventDefault();
          if (!modelItem.disabled) {
            selectModelValue(String((modelItem.dataset && modelItem.dataset.apModelOption) || ''));
          }
          return;
        }
      }
      if (event.key === 'Escape') {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        handleComposerEscape(event);
        return;
      }
    }

    const isInput = Boolean(target && (
      (typeof target.matches === 'function' && target.matches('[data-ap-input]'))
      || closestNode(target, '[data-ap-input]')
    ));
    if (event.key === 'Escape') {
      if (handleComposerEscape(event) && typeof event.preventDefault === 'function') event.preventDefault();
      return;
    }
    if (!isInput) return;
    if (event.key === 'Tab' && event.shiftKey) {
      if (typeof event.preventDefault === 'function') event.preventDefault();
      cyclePermissionMode();
      return;
    }
    const intent = resolveComposerKeyIntent(event);
    if (intent) {
      if (typeof event.preventDefault === 'function') event.preventDefault();
      sendMessage(intent);
      return;
    }
    /* b-1415：slash 菜单导航（仅菜单打开且非 IME/非修饰键；Enter 带 Ctrl/⌘ 已在上面走发送）。 */
    if (ui.slashOpen) {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        const items = Array.isArray(ui.slashItems) ? ui.slashItems : [];
        if (items.length) {
          const delta = event.key === 'ArrowDown' ? 1 : -1;
          ui.slashIndex = (ui.slashIndex + delta + items.length) % items.length;
          renderSlashMenu(root);
        }
        return;
      }
      if ((event.key === 'Tab' && !event.ctrlKey && !event.metaKey && !event.altKey)
        || (event.key === 'Enter' && !event.ctrlKey && !event.metaKey && !event.altKey)) {
        if (!Array.isArray(ui.slashItems) || !ui.slashItems.length) return;
        if (typeof event.preventDefault === 'function') event.preventDefault();
        selectSlashCommand(root, ui.slashIndex);
        return;
      }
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
  ui.detached = false;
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
  void hydrateTabsOnce();
}

/* 供离线测试读取内部状态（不参与宿主契约） */
export const __tabState = ui;
