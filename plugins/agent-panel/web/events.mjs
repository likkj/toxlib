/* agent-panel 归一化事件状态机与 DOM 渲染（1.6.0 / b-1244）。
 *
 * 事件契约见 docs/agent-panel-1.6.0-api.md §1.3：
 *   session_state / text_delta / thinking_delta / tool_started / tool_input /
 *   tool_completed / approval_request / question_request / turn_completed / error，
 *   以及回执 approval_resolved / question_resolved。
 *
 * 安全：所有动态文本经 createElement + textContent 写入（不使用 innerHTML），
 * 从根上避免模型输出 / 工具输出 / 错误消息的 HTML 注入。
 * 状态机部分为纯函数，可离线测试；DOM 部分只在传入 document 时执行。
 */

import {
  approvalDecisionOptions,
  buildQuestionAnswers,
  isImageAttachment,
  normalizeAttachmentMeta,
  planDecisionOptions,
  questionKey,
} from './shared.mjs';

export const MAX_TURN_ITEMS = 300;
export const DIRECTORY_TITLE_MAX_LENGTH = 80;

/** 对话目录标题：首行、去首尾空白、>80 字符截断加 `...`（与 claudian 一致）。 */
export function formatConversationDirectoryTitle(text) {
  const source = String(text == null ? '' : text);
  const start = source.search(/\S/);
  if (start === -1) return '';
  const end = source.indexOf('\n', start);
  const firstLine = source.slice(start, end === -1 ? source.length : end).trimEnd();
  if (firstLine.length <= DIRECTORY_TITLE_MAX_LENGTH) return firstLine;
  const limit = DIRECTORY_TITLE_MAX_LENGTH - 3;
  const splitsPair = firstLine.charCodeAt(limit - 1) >= 0xd800 && firstLine.charCodeAt(limit - 1) <= 0xdbff
    && firstLine.charCodeAt(limit) >= 0xdc00 && firstLine.charCodeAt(limit) <= 0xdfff;
  return `${firstLine.slice(0, splitsPair ? limit - 1 : limit)}...`;
}

/**
 * 合并「当前已加载 turn.items 的 user 条目」与后端 history-directory 条目（按 seq/身份去重）。
 * 返回 [{seq, title, loaded, key}]，按 seq 升序；无 seq 的本地待确认条目排在末尾。
 */
export function buildConversationDirectory(items, remoteEntries) {
  /* b-1652：排队中/已取消/已退回/发送失败的队列条目未真正发送，不进对话目录。 */
  const loadedItems = (Array.isArray(items) ? items : []).filter((item) => (
    item && item.kind === 'user' && !isHiddenQueueItem(item)
  ));
  const remote = (Array.isArray(remoteEntries) ? remoteEntries : [])
    .filter((entry) => entry && Number.isInteger(entry.seq) && typeof entry.title === 'string' && entry.title)
    .slice()
    .sort((a, b) => a.seq - b.seq);
  const bySeq = new Map();
  remote.forEach((entry) => {
    if (!bySeq.has(entry.seq)) bySeq.set(entry.seq, { seq: entry.seq, title: entry.title, loaded: false, key: '' });
  });
  const standalone = [];
  loadedItems.forEach((item) => {
    const title = formatConversationDirectoryTitle(item.text);
    if (!title) return;
    const seq = Number.isInteger(item.seq) ? item.seq : null;
    if (seq !== null) {
      const existing = bySeq.get(seq);
      if (existing) {
        existing.title = title || existing.title;
        existing.loaded = true;
        existing.key = item.key || '';
      } else {
        bySeq.set(seq, { seq, title, loaded: true, key: item.key || '' });
      }
      return;
    }
    // 本地已回显但尚未拿到 seq：若后端索引里有同题未匹配项，认领它；否则作为待确认条目末尾展示
    let matched = null;
    bySeq.forEach((entry) => {
      if (!matched && !entry.loaded && entry.title === title) matched = entry;
    });
    if (matched) {
      matched.loaded = true;
      matched.key = item.key || '';
      return;
    }
    standalone.push({ seq: null, title, loaded: true, key: item.key || '' });
  });
  const entries = Array.from(bySeq.values()).sort((a, b) => a.seq - b.seq);
  return entries.concat(standalone);
}

export function createTurnState() {
  return {
    items: [],
    pending: {},
    seq: 0,
    state: '',
    model: '',
    models: [],
    version: '',
    provider: '',
    permissionMode: '',
    effort: '',
    capabilities: {},
    commands: [],
    linkedContext: null,
    contextInjected: false,
    lastContext: null,
    firstSeq: null,
    lastSeq: null,
    // b-1351：双侧窗口裁剪中间条目时记录省略段 {afterKey, beforeKey, afterSeq, beforeSeq, count}
    omittedSegments: [],
    // b-1365/b-1371：已收敛 queueId → 终态补丁（queue_updated/interrupt/stop 先于 HTTP 响应或回声时防复活）
    queueSettled: {},
  };
}

export function resetTurnState(turn) {
  turn.items = [];
  turn.pending = {};
  turn.seq = 0;
  turn.state = '';
  turn.model = '';
  turn.models = [];
  turn.version = '';
  turn.permissionMode = '';
  turn.effort = '';
  turn.capabilities = {};
  turn.commands = [];
  turn.linkedContext = null;
  turn.contextInjected = false;
  turn.lastContext = null;
  turn.firstSeq = null;
  turn.lastSeq = null;
  turn.omittedSegments = [];
  turn.queueSettled = {};
}

/* b-1365/b-1371：queue_updated 状态 → 条目终态补丁；未知/非终态（enqueued）返回 null。 */
export function queueUpdatedItemPatch(state, reason) {
  const value = String(state || '');
  if (value === 'started') return { queued: false, steered: false };
  if (value === 'failed') return { queued: false, queueFailed: true };
  if (value === 'steered') return { queued: false, steered: true };
  if (value === 'withdrawn') return { queued: false, queueCancelled: true, queueRestored: true };
  if (value === 'discarded') return { queued: false, queueCancelled: true };
  if (value === 'cleared') {
    const patch = { queued: false, queueCancelled: true };
    if (String(reason || '') === 'interrupt_restore') patch.queueRestored = true;
    return patch;
  }
  return null;
}

/**
 * b-1652：排队生命周期中的 user 条目是否应隐藏于对话渲染（只留在队列条 / 输入框 / notice）。
 * 有 queueId 且仍排队（queued）或被取消（queueCancelled）/ 退回（queueRestored）/ 发送失败（queueFailed）
 * → 从未真正发送；started（queued:false, steered:false）与 steered（queued:false, steered:true）不隐藏。
 */
export function isHiddenQueueItem(item) {
  if (!item || item.kind !== 'user' || !item.queueId) return false;
  return item.queued === true
    || item.queueCancelled === true
    || item.queueFailed === true
    || item.queueRestored === true;
}

/**
 * b-1652：排队条目被后端真正发送（started / steered）后，迁移到 turn.items 末尾（发送时刻），
 * 使对话顺序为「旧回合输出 → 激活的 user 消息 → 新回合输出」。幂等（queueActivated），
 * 隐藏条目（仍在排队/已取消等）不迁移，避免打乱队列条顺序。
 */
export function activateQueuedItem(turn, item) {
  if (!turn || !Array.isArray(turn.items) || !item || typeof item !== 'object') return item;
  if (item.kind !== 'user' || !item.queueId || isHiddenQueueItem(item)) return item;
  if (item.queueActivated === true) return item;
  item.queueActivated = true;
  const idx = turn.items.indexOf(item);
  if (idx !== -1 && idx !== turn.items.length - 1) {
    turn.items.splice(idx, 1);
    turn.items.push(item);
  }
  return item;
}

/**
 * b-1660：流式合并目标 = 跳过尾部隐藏队列项后的最后一个可见条目。
 * 隐藏的 queued user 项只是队列条占位，不得打断旧回合 assistant/thinking 的增量合并与 final 替换。
 */
function lastVisibleTurnItem(turn) {
  if (!turn || !Array.isArray(turn.items)) return null;
  for (let i = turn.items.length - 1; i >= 0; i -= 1) {
    const item = turn.items[i];
    if (isHiddenQueueItem(item)) continue;
    return item;
  }
  return null;
}

function queueSettledMap(turn) {
  if (!turn || typeof turn !== 'object') return null;
  if (!turn.queueSettled || typeof turn.queueSettled !== 'object' || Array.isArray(turn.queueSettled)) {
    turn.queueSettled = {};
  }
  return turn.queueSettled;
}

export function recordQueueSettled(turn, queueId, patch) {
  const qid = String(queueId || '');
  const map = queueSettledMap(turn);
  if (!map || !qid || !patch || typeof patch !== 'object') return;
  map[qid] = { ...(map[qid] && typeof map[qid] === 'object' ? map[qid] : {}), ...patch };
}

export function queueSettledPatch(turn, queueId) {
  const map = turn && turn.queueSettled && typeof turn.queueSettled === 'object'
    && !Array.isArray(turn.queueSettled) ? turn.queueSettled : null;
  const qid = String(queueId || '');
  const patch = map && qid ? map[qid] : null;
  return patch && typeof patch === 'object' ? { ...patch } : null;
}

export function applyQueueSettled(turn, item) {
  if (!item || !item.queueId) return item;
  const patch = queueSettledPatch(turn, item.queueId);
  if (patch) Object.assign(item, patch);
  return item;
}

function recordEventSeq(turn, ev) {
  const seq = ev && ev.seq;
  if (!Number.isInteger(seq) || seq < 0) return;
  turn.lastSeq = turn.lastSeq === null ? seq : Math.max(turn.lastSeq, seq);
  if (turn.firstSeq === null || seq < turn.firstSeq) turn.firstSeq = seq;
}

function nextKey(turn) {
  turn.seq += 1;
  return `it-${turn.seq}`;
}

function truncateItems(turn) {
  if (turn.items.length > MAX_TURN_ITEMS) {
    turn.items = turn.items.slice(turn.items.length - MAX_TURN_ITEMS);
  }
}

function stringifyValue(value) {
  if (value == null) return '';
  if (typeof value === 'string') return value;
  try {
    return JSON.stringify(value, null, 2);
  } catch (_) {
    return String(value);
  }
}

const TODO_STATUSES = new Set(['pending', 'in_progress', 'completed']);

/** b-1459：工具名是否为待办工具（大小写不敏感，兼容 todo_write）。 */
export function isTodoTool(name) {
  const lowered = String(name == null ? '' : name).trim().toLowerCase();
  return lowered === 'todowrite' || lowered === 'todo_write';
}

/** b-1459：从 TodoWrite 输入对象或 tool_input JSON 文本提取待办清单；无法解析返回 null，不抛错。 */
export function normalizeTodos(inputOrText) {
  let payload = inputOrText;
  if (typeof payload === 'string') {
    const text = payload.trim();
    if (!text) return null;
    try {
      payload = JSON.parse(text);
    } catch (_) {
      return null;
    }
  }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  const list = payload.todos;
  if (!Array.isArray(list)) return null;
  return list.map((entry) => {
    const raw = entry && typeof entry === 'object' ? entry : {};
    const status = String(raw.status == null ? '' : raw.status).trim().toLowerCase();
    return {
      content: raw.content == null ? '' : String(raw.content),
      activeForm: raw.activeForm == null ? '' : String(raw.activeForm),
      status: TODO_STATUSES.has(status) ? status : 'pending',
    };
  });
}

function findToolItem(turn, toolId) {
  if (!toolId) return null;
  for (let i = turn.items.length - 1; i >= 0; i -= 1) {
    const item = turn.items[i];
    if (item && item.kind === 'tool' && item.toolId === toolId) return item;
  }
  return null;
}

function findInteractionItem(turn, interactionId) {
  if (!interactionId) return null;
  for (let i = turn.items.length - 1; i >= 0; i -= 1) {
    const item = turn.items[i];
    if (item && (item.kind === 'approval' || item.kind === 'question') && item.interactionId === interactionId) {
      return item;
    }
  }
  return null;
}

export function appendNotice(turn, text) {
  turn.items.push({ key: nextKey(turn), kind: 'notice', text: String(text || '') });
  truncateItems(turn);
}

export function appendUserMessage(turn, text, meta) {
  const item = { key: nextKey(turn), kind: 'user', text: String(text == null ? '' : text) };
  const extra = meta && typeof meta === 'object' ? meta : {};
  if (extra.provider) item.provider = String(extra.provider);
  if (extra.mode) item.mode = String(extra.mode);
  if (extra.queued) item.queued = true;
  if (extra.queueId) item.queueId = String(extra.queueId);
  if (extra.steered) item.steered = true;
  if (extra.queueRestored) item.queueRestored = true;
  if (extra.queueCancelled) item.queueCancelled = true;
  if (extra.queueFailed) item.queueFailed = true;
  if (extra.attachments) {
    if (Array.isArray(extra.attachments) && extra.attachments.length) {
      item.attachments = normalizeAttachmentMeta(extra.attachments);
    }
  }
  if (extra.linkedContext && typeof extra.linkedContext === 'object') {
    item.linkedContext = extra.linkedContext;
  }
  if (extra.contextInjected === true) item.contextInjected = true;
  applyQueueSettled(turn, item);
  turn.items.push(item);
  truncateItems(turn);
  /* b-1652：终态补丁（started/steered）先于本地 append 到达时，条目本就在末尾，直接标已激活。 */
  if (item.queueId && !isHiddenQueueItem(item)) item.queueActivated = true;
}

/** 归一化事件 → 视图描述（纯映射，离线测试用；渲染器按同一口径出 DOM）。 */
export function eventToView(event) {
  const ev = event && typeof event === 'object' ? event : {};
  const type = String(ev.type || '');
  switch (type) {
    case 'text_delta':
      return { kind: 'assistant_text', text: String(ev.text || '') };
    case 'thinking_delta':
      return { kind: 'thinking', text: String(ev.text || ''), channel: String(ev.channel || '') };
    case 'tool_started':
      return {
        kind: 'tool_started',
        toolId: String(ev.toolUseId || ev.toolCallId || ''),
        name: String(ev.toolName || ev.name || 'tool'),
        input: ev.input && typeof ev.input === 'object' ? ev.input : {},
      };
    case 'tool_input':
      return {
        kind: 'tool_input',
        toolId: String(ev.toolUseId || ev.toolCallId || ''),
        text: String(ev.text || ''),
        partial: Boolean(ev.partial),
        channel: String(ev.channel || ''),
      };
    case 'tool_completed':
      return {
        kind: 'tool_completed',
        toolId: String(ev.toolUseId || ev.toolCallId || ''),
        content: stringifyValue(ev.content),
        isError: Boolean(ev.isError),
      };
    case 'approval_request':
      return {
        kind: 'approval',
        interactionId: String(ev.interactionId || ev.eventId || ''),
        provider: String(ev.provider || ''),
        toolName: String(ev.toolName || ev.name || 'tool'),
        description: String(ev.description || ev.decisionReason || ''),
        input: ev.input && typeof ev.input === 'object' ? ev.input : {},
        decisionOptions: Array.isArray(ev.decisionOptions) ? ev.decisionOptions.map(String) : [],
      };
    case 'question_request':
      return {
        kind: 'question',
        interactionId: String(ev.interactionId || ev.eventId || ''),
        provider: String(ev.provider || ''),
        questions: Array.isArray(ev.questions) ? ev.questions : [],
      };
    case 'turn_completed':
      return {
        kind: 'turn_completed',
        isError: Boolean(ev.isError),
        interrupted: Boolean(ev.interrupted),
        status: String(ev.status || ev.subtype || ''),
        result: String(ev.result || ''),
      };
    case 'error':
      return {
        kind: 'error',
        code: String(ev.code || ''),
        message: String(ev.message || ''),
      };
    case 'session_updated':
      return {
        kind: 'session_updated',
        model: String(ev.model || ''),
        effort: String(ev.effort || ''),
        permissionMode: String(ev.permissionMode || ''),
        provider: String(ev.provider || ''),
      };
    case 'session_state':
      return {
        kind: 'session_state',
        state: String(ev.state || ''),
        model: String(ev.model || ''),
        version: String(ev.version || ''),
        provider: String(ev.provider || ''),
      };
    case 'approval_resolved':
    case 'question_resolved':
      return { kind: 'interaction_resolved', type, interactionId: String(ev.interactionId || '') };
    case 'snapshot':
      return { kind: 'snapshot' };
    case 'user_message':
      return {
        kind: 'user_message',
        text: String(ev.text || ''),
        provider: String(ev.provider || ''),
        command: String(ev.command || ''),
        mode: String(ev.mode || ''),
        queued: Boolean(ev.queued),
        queueId: String(ev.queueId || ''),
        steered: Boolean(ev.steered),
        linkedContext: ev.linkedContext && typeof ev.linkedContext === 'object' ? ev.linkedContext : null,
        contextInjected: Boolean(ev.contextInjected),
        attachments: normalizeAttachmentMeta(ev.attachments),
      };
    case 'queue_updated':
      return {
        kind: 'queue_updated',
        state: String(ev.state || ''),
        queueId: String(ev.queueId || ''),
        queueIds: Array.isArray(ev.queueIds) ? ev.queueIds.map(String) : [],
        queueLength: Number.isFinite(ev.queueLength) ? ev.queueLength : 0,
        pendingIds: Array.isArray(ev.pendingIds) ? ev.pendingIds.map(String) : [],
        reason: String(ev.reason || ''),
      };
    case 'plan_request':
      return {
        kind: 'plan_request',
        interactionId: String(ev.interactionId || ev.eventId || ''),
        provider: String(ev.provider || ''),
        toolName: String(ev.toolName || ev.name || 'ExitPlanMode'),
        plan: stringifyValue(ev.plan),
        planFilePath: String(ev.planFilePath || ''),
        decisionOptions: Array.isArray(ev.decisionOptions) ? ev.decisionOptions.map(String) : [],
      };
    case 'plan_delta':
      return {
        kind: 'plan_delta',
        provider: String(ev.provider || ''),
        itemId: String(ev.itemId || ''),
        text: String(ev.text || ''),
        final: Boolean(ev.final),
        channel: String(ev.channel || 'plan'),
      };
    case 'plan_resolved':
      return {
        kind: 'plan_resolved',
        interactionId: String(ev.interactionId || ''),
        decision: String(ev.decision || ''),
        feedback: String(ev.feedback || ev.message || ''),
      };
    case 'context':
      return { kind: 'context', available: Boolean(ev.available) };
    case 'compact_boundary':
      return {
        kind: 'compact_boundary',
        provider: String(ev.provider || ''),
        trigger: String(ev.trigger || ''),
        preTokens: ev.preTokens,
        postTokens: ev.postTokens,
        text: String(ev.text || ''),
      };
    case 'compact_failed':
      return {
        kind: 'compact_failed',
        provider: String(ev.provider || ''),
        code: String(ev.code || ''),
        message: String(ev.message || ''),
      };
    default:
      return { kind: 'unknown', type };
  }
}

/**
 * 把一条归一化事件应用到回合状态（原地修改 turn，返回 {kind, item}）。
 */
function findPlanItem(turn, { interactionId = '', itemId = '', readOnly = null } = {}) {
  for (let i = turn.items.length - 1; i >= 0; i -= 1) {
    const item = turn.items[i];
    if (!item || item.kind !== 'plan') continue;
    if (interactionId && item.interactionId === interactionId) return item;
    if (itemId && item.itemId === itemId && (readOnly === null || Boolean(item.readOnly) === readOnly)) {
      return item;
    }
  }
  return null;
}

function pushTurnItem(turn, item) {
  turn.items.push(item);
  truncateItems(turn);
  return item;
}

function planDecisionLabel(decision) {
  const value = String(decision || '');
  if (value === 'allow') return '已允许';
  if (value === 'cancel') return '已取消';
  if (value === 'deny') return '已拒绝';
  return value ? value : '已处理';
}

/** b-1401 G：非 thinking 事件到达即视为当前思考段结束（收敛 summary/耗时）。 */
function finalizeStreamingThinking(turn) {
  if (!turn || !Array.isArray(turn.items)) return;
  const now = Date.now();
  turn.items.forEach((item) => {
    if (item && item.kind === 'thinking' && item.streaming === true) {
      item.streaming = false;
      item.final = true;
      const started = Number(item.startedAt) || 0;
      item.durationMs = started ? Math.max(0, now - started) : (Number(item.durationMs) || 0);
    }
  });
}

export function applyNormalizedEvent(turn, event) {
  const ev = event && typeof event === 'object' ? event : {};
  const type = String(ev.type || '');
  if (!type) return { kind: 'ignored', item: null };
  recordEventSeq(turn, ev);
  if (type !== 'thinking_delta') finalizeStreamingThinking(turn);
  if (type === 'session_updated') {
    if (typeof ev.model === 'string' && ev.model) turn.model = ev.model;
    if (typeof ev.effort === 'string') turn.effort = ev.effort;
    if (typeof ev.permissionMode === 'string' && ev.permissionMode) {
      turn.permissionMode = ev.permissionMode;
    }
    if (typeof ev.provider === 'string' && ev.provider) turn.provider = ev.provider;
    return { kind: 'session_updated', item: null };
  }
  if (type === 'session_state') {
    if (ev.state) turn.state = String(ev.state);
    if (ev.model) turn.model = String(ev.model);
    if (Array.isArray(ev.models)) turn.models = ev.models.slice();
    if (ev.version) turn.version = String(ev.version);
    if (ev.provider) turn.provider = String(ev.provider);
    if (ev.permissionMode) turn.permissionMode = String(ev.permissionMode);
    if (ev.capabilities && typeof ev.capabilities === 'object' && !Array.isArray(ev.capabilities)) {
      turn.capabilities = { ...ev.capabilities };
    }
    if (Array.isArray(ev.commands)) turn.commands = ev.commands.slice();
    return { kind: 'session_state', item: null };
  }
  if (type === 'user_message') {
    const item = {
      key: nextKey(turn),
      kind: 'user',
      seq: Number.isInteger(ev.seq) ? ev.seq : null,
      text: String(ev.text == null ? '' : ev.text),
      provider: String(ev.provider || ''),
      command: String(ev.command || ''),
      mode: String(ev.mode || ''),
      queued: Boolean(ev.queued),
      queueId: String(ev.queueId || ''),
      steered: Boolean(ev.steered),
      linkedContext: ev.linkedContext && typeof ev.linkedContext === 'object' ? ev.linkedContext : null,
      contextInjected: Boolean(ev.contextInjected),
      attachments: normalizeAttachmentMeta(ev.attachments),
    };
    applyQueueSettled(turn, item);
    if (item.queueId && !isHiddenQueueItem(item)) item.queueActivated = true;
    pushTurnItem(turn, item);
    return { kind: 'user_message', item };
  }
  if (type === 'queue_updated') {
    const state = String(ev.state || '');
    const ids = new Set(
      (Array.isArray(ev.queueIds) ? ev.queueIds : []).map((id) => String(id || '')).filter(Boolean),
    );
    if (ev.queueId) ids.add(String(ev.queueId));
    const patch = queueUpdatedItemPatch(state, ev.reason);
    if (patch) ids.forEach((id) => recordQueueSettled(turn, id, patch));
    /* b-1652：started/steered 表示后端真正发送，条目从入队位置迁移到末尾（发送时刻）。 */
    const activation = Boolean(
      patch && patch.queued === false && !patch.queueCancelled
      && (state === 'started' || state === 'steered'),
    );
    const matched = [];
    turn.items.forEach((item) => {
      if (!item || item.kind !== 'user' || !item.queueId || !ids.has(String(item.queueId))) return;
      if (patch) Object.assign(item, patch);
      matched.push(item);
    });
    const updated = matched.length ? matched[matched.length - 1] : null;
    if (activation) matched.forEach((item) => activateQueuedItem(turn, item));
    return { kind: 'queue_updated', item: updated };
  }
  if (type === 'text_delta') {
    const text = String(ev.text == null ? '' : ev.text);
    const isFinal = ev.final === true;
    const isEphemeral = ev.ephemeral === true;
    if (!text && !isFinal) return { kind: 'assistant_text', item: null };
    const last = lastVisibleTurnItem(turn);
    if (isFinal && last && last.kind === 'assistant') {
      last.text = text;
      last.streamed = false;
      return { kind: 'assistant_text', item: last };
    }
    if (!isFinal && last && last.kind === 'assistant') {
      /* b-1656：ephemeral 流式累加的 assistant item 收到非 ephemeral 完整重述时按 final 替换，
       * 不再 +=（否则流式增量 + 后端无 final 完整重述会渲染成 T+T）；普通 plain delta 仍追加。 */
      if (!isEphemeral && last.streamed === true && text && text.startsWith(last.text)) {
        last.text = text;
        last.streamed = false;
        return { kind: 'assistant_text', item: last };
      }
      last.text += text;
      if (isEphemeral) last.streamed = true;
      return { kind: 'assistant_text', item: last };
    }
    const item = { key: nextKey(turn), kind: 'assistant', text };
    if (isEphemeral) item.streamed = true;
    pushTurnItem(turn, item);
    return { kind: 'assistant_text', item };
  }
  if (type === 'thinking_delta') {
    const text = String(ev.text == null ? '' : ev.text);
    const isFinal = ev.final === true;
    const now = Date.now();
    if (!text && !isFinal) return { kind: 'thinking', item: null };
    const last = lastVisibleTurnItem(turn);
    if (last && last.kind === 'thinking') {
      if (isFinal) {
        last.text = text;
        last.streaming = false;
        last.final = true;
        const started = Number(last.startedAt) || 0;
        last.durationMs = started ? Math.max(0, now - started) : (Number(last.durationMs) || 0);
      } else {
        last.text += text;
        last.streaming = true;
        if (!last.startedAt) last.startedAt = now;
      }
      return { kind: 'thinking', item: last };
    }
    const item = {
      key: nextKey(turn),
      kind: 'thinking',
      text,
      channel: String(ev.channel || ''),
      streaming: !isFinal,
      final: isFinal,
      startedAt: isFinal ? null : now,
      durationMs: 0,
    };
    pushTurnItem(turn, item);
    return { kind: 'thinking', item };
  }
  if (type === 'tool_started') {
    const toolId = String(ev.toolUseId || ev.toolCallId || '');
    const name = String(ev.toolName || ev.name || 'tool');
    let item = findToolItem(turn, toolId);
    if (!item) {
      item = {
        key: nextKey(turn),
        kind: 'tool',
        toolId,
        name,
        status: 'running',
        inputText: ev.input && Object.keys(ev.input).length ? stringifyValue(ev.input) : '',
        output: '',
      };
      /* b-1459：TodoWrite 带 todos 的 input 保留结构化清单（空 input 不写）。 */
      if (isTodoTool(name) && ev.input && Object.keys(ev.input).length) {
        const todos = normalizeTodos(ev.input);
        if (todos) item.todos = todos;
      }
      pushTurnItem(turn, item);
    } else {
      item.name = name || item.name;
      if (ev.input && Object.keys(ev.input).length) {
        item.inputText = stringifyValue(ev.input);
        if (isTodoTool(item.name)) {
          const todos = normalizeTodos(ev.input);
          if (todos) item.todos = todos;
        }
      }
      if (item.status !== 'done' && item.status !== 'error') item.status = 'running';
    }
    return { kind: 'tool_started', item };
  }
  if (type === 'tool_input') {
    const toolId = String(ev.toolUseId || ev.toolCallId || '');
    const text = String(ev.text == null ? '' : ev.text);
    let item = findToolItem(turn, toolId);
    if (!item) {
      item = {
        key: nextKey(turn),
        kind: 'tool',
        toolId,
        name: String(ev.toolName || ev.name || 'tool'),
        status: 'running',
        inputText: '',
        output: '',
      };
      pushTurnItem(turn, item);
    }
    /* b-1405（C1）：partial 首片不得拼在占位 "{}" 后面（否则成 "{}{...}"）；空 input 不写占位。 */
    if (ev.partial) item.inputText = (item.inputText === '{}' ? '' : (item.inputText || '')) + text;
    else if (!item.inputText || item.inputText !== text) item.inputText = text;
    if (ev.channel === 'output' || ev.channel === 'patch') {
      item.output = ev.partial ? (item.output || '') + text : text;
    }
    /* b-1459：非 partial 的 TodoWrite tool_input 尝试更新待办清单；解析失败保留旧值，partial 一律忽略。 */
    if (!ev.partial && isTodoTool(item.name) && text) {
      const todos = normalizeTodos(text);
      if (todos) item.todos = todos;
    }
    return { kind: 'tool_input', item };
  }
  if (type === 'tool_completed') {
    const toolId = String(ev.toolUseId || ev.toolCallId || '');
    const content = stringifyValue(ev.content);
    const isError = Boolean(ev.isError);
    let item = findToolItem(turn, toolId);
    if (!item) {
      item = {
        key: nextKey(turn),
        kind: 'tool',
        toolId,
        name: String(ev.toolName || ev.name || 'tool'),
        status: 'running',
        inputText: '',
        output: '',
      };
      pushTurnItem(turn, item);
    }
    item.status = isError ? 'error' : 'done';
    item.output = content;
    return { kind: 'tool_completed', item };
  }
  if (type === 'approval_request') {
    const interactionId = String(ev.interactionId || ev.eventId || '');
    if (!interactionId) return { kind: 'approval', item: null };
    let item = findInteractionItem(turn, interactionId);
    if (!item) {
      item = {
        key: nextKey(turn),
        kind: 'approval',
        interactionId,
        provider: String(ev.provider || ''),
        toolName: String(ev.toolName || ev.name || 'tool'),
        description: String(ev.description || ev.decisionReason || ''),
        inputText: stringifyValue(ev.input),
        decisionOptions: Array.isArray(ev.decisionOptions) ? ev.decisionOptions.map(String) : [],
        state: 'pending',
        resolvedDecision: '',
      };
      pushTurnItem(turn, item);
    }
    turn.pending[interactionId] = 'approval';
    return { kind: 'approval', item };
  }
  if (type === 'question_request') {
    const interactionId = String(ev.interactionId || ev.eventId || '');
    if (!interactionId) return { kind: 'question', item: null };
    let item = findInteractionItem(turn, interactionId);
    if (!item) {
      item = {
        key: nextKey(turn),
        kind: 'question',
        interactionId,
        provider: String(ev.provider || ''),
        questions: Array.isArray(ev.questions) ? ev.questions : [],
        state: 'pending',
        draft: {},
      };
      pushTurnItem(turn, item);
    }
    turn.pending[interactionId] = 'question';
    return { kind: 'question', item };
  }
  if (type === 'plan_request') {
    const interactionId = String(ev.interactionId || ev.eventId || '');
    if (!interactionId) return { kind: 'plan', item: null };
    let item = findPlanItem(turn, { interactionId });
    if (!item) {
      item = {
        key: nextKey(turn),
        kind: 'plan',
        readOnly: false,
        interactionId,
        provider: String(ev.provider || ''),
        toolName: String(ev.toolName || ev.name || 'ExitPlanMode'),
        plan: stringifyValue(ev.plan),
        planFilePath: String(ev.planFilePath || ''),
        inputText: stringifyValue(ev.input),
        decisionOptions: Array.isArray(ev.decisionOptions) ? ev.decisionOptions.map(String) : [],
        summary: String(ev.summary || ''),
        turnId: String(ev.turnId || ''),
        state: 'pending',
        resolvedDecision: '',
        feedbackDraft: '',
      };
      pushTurnItem(turn, item);
    }
    turn.pending[interactionId] = 'plan';
    return { kind: 'plan', item };
  }
  if (type === 'plan_delta') {
    const itemId = String(ev.itemId || '');
    const text = String(ev.text == null ? '' : ev.text);
    const isFinal = Boolean(ev.final);
    let item = itemId ? findPlanItem(turn, { itemId, readOnly: true }) : null;
    if (item && item.final) {
      return { kind: 'plan_delta', item };
    }
    if (!item) {
      if (!text && !isFinal) return { kind: 'plan_delta', item: null };
      item = {
        key: nextKey(turn),
        kind: 'plan',
        readOnly: true,
        itemId,
        text: '',
        final: false,
        channel: String(ev.channel || 'plan'),
        provider: String(ev.provider || ''),
        turnId: String(ev.turnId || ''),
      };
      pushTurnItem(turn, item);
    }
    if (isFinal) {
      if (text) item.text = text;
      item.final = true;
    } else {
      item.text += text;
    }
    return { kind: 'plan_delta', item };
  }
  if (type === 'plan_resolved') {
    const interactionId = String(ev.interactionId || '');
    delete turn.pending[interactionId];
    const item = interactionId ? findPlanItem(turn, { interactionId }) : null;
    if (item) {
      item.state = 'resolved';
      item.resolvedDecision = planDecisionLabel(ev.decision);
      if (ev.feedback != null) item.feedback = String(ev.feedback);
      if (ev.message != null) item.message = String(ev.message);
      if (ev.reason != null) item.reason = String(ev.reason);
    }
    return { kind: 'plan_resolved', item };
  }
  if (type === 'context') {
    turn.lastContext = { ...ev };
    return { kind: 'context', item: null };
  }
  if (type === 'compact_boundary') {
    const item = {
      key: nextKey(turn),
      kind: 'compact',
      provider: String(ev.provider || ''),
      trigger: String(ev.trigger || ''),
      preTokens: typeof ev.preTokens === 'number' ? ev.preTokens : null,
      postTokens: typeof ev.postTokens === 'number' ? ev.postTokens : null,
      durationMs: typeof ev.durationMs === 'number' ? ev.durationMs : null,
      text: String(ev.text || ''),
      compactionId: String(ev.compactionId || ''),
    };
    pushTurnItem(turn, item);
    return { kind: 'compact_boundary', item };
  }
  if (type === 'compact_failed') {
    const item = {
      key: nextKey(turn),
      kind: 'compact_failed',
      provider: String(ev.provider || ''),
      code: String(ev.code || ''),
      message: String(ev.message || ''),
    };
    pushTurnItem(turn, item);
    return { kind: 'compact_failed', item };
  }
  if (type === 'approval_resolved' || type === 'question_resolved') {
    const interactionId = String(ev.interactionId || '');
    delete turn.pending[interactionId];
    const item = findInteractionItem(turn, interactionId);
    if (item) {
      item.state = 'resolved';
      if (type === 'question_resolved') {
        const reason = String(ev.reason || '');
        const rawDecision = String(ev.decision || '');
        if (reason === 'interrupted') item.resolvedDecision = '已随中断取消';
        else if (reason === 'stopped') item.resolvedDecision = '已随会话停止';
        else if (rawDecision === 'deny') item.resolvedDecision = '已拒绝';
        else if (rawDecision === 'cancel') item.resolvedDecision = '已取消';
        else if (rawDecision === 'answered' || rawDecision === 'allow') {
          item.resolvedDecision = '已回答';
        } else if (!item.resolvedDecision) item.resolvedDecision = '已回答';
        delete item.draft;
      } else {
        const reason = String(ev.reason || '');
        if (reason === 'interrupted') item.resolvedDecision = '已随中断取消';
        else if (reason === 'stopped') item.resolvedDecision = '已随会话停止';
        else if (!item.resolvedDecision) item.resolvedDecision = '已处理';
      }
    }
    return { kind: 'interaction_resolved', item };
  }
  if (type === 'turn_completed') {
    const item = {
      key: nextKey(turn),
      kind: 'turn',
      isError: Boolean(ev.isError),
      interrupted: Boolean(ev.interrupted || String(ev.status || '') === 'interrupted'),
      status: String(ev.status || ev.subtype || ''),
      result: String(ev.result || ''),
      durationMs: typeof ev.durationMs === 'number' ? ev.durationMs : null,
      localCommand: String(ev.localCommand || ''),
    };
    pushTurnItem(turn, item);
    return { kind: 'turn_completed', item };
  }
  if (type === 'error') {
    const item = {
      key: nextKey(turn),
      kind: 'error',
      code: String(ev.code || ''),
      message: String(ev.message || ''),
    };
    pushTurnItem(turn, item);
    return { kind: 'error', item };
  }
  return { kind: 'unknown', item: null };
}

/**
 * b-1365：以快照 pendingMessages 对账队列条目（旧后端无该字段 → undefined 跳过）。
 * a) 现有 queued item 的 queueId 不在集合中 → 标已取消（补吃漏掉的 cleared/discarded/steered/withdrawn）；
 * b) pendingMessages 中未出现在 turn.items（按 queueId）的项 → 末尾追加 queued 条目。
 */
export function reconcileQueueFromSnapshot(turn, pendingMessages) {
  if (!Array.isArray(pendingMessages) || !turn || !Array.isArray(turn.items)) return;
  const pending = pendingMessages.filter((entry) => (
    entry && typeof entry === 'object' && entry.queueId
  ));
  const ids = new Set(pending.map((entry) => String(entry.queueId)));
  const known = new Set();
  turn.items.forEach((item) => {
    if (!item || item.kind !== 'user' || !item.queueId) return;
    const qid = String(item.queueId);
    known.add(qid);
    if (item.queued === true && !ids.has(qid)) {
      item.queued = false;
      item.queueCancelled = true;
      recordQueueSettled(turn, qid, { queued: false, queueCancelled: true });
    }
  });
  pending.forEach((entry) => {
    const qid = String(entry.queueId);
    if (known.has(qid)) return;
    known.add(qid);
    appendUserMessage(turn, String(entry.text == null ? '' : entry.text), {
      mode: String(entry.mode || ''),
      queued: true,
      queueId: qid,
    });
  });
}

/**
 * SSE snapshot：重置回合（recentEvents 回放 + pendingInteractions 补齐）。
 * snapshot 形状：{type:'snapshot', session, pendingInteractions, recentEvents, pendingMessages}
 */
export function applySnapshot(turn, snapshot) {
  const snap = snapshot && typeof snapshot === 'object' ? snapshot : {};
  /* 重连快照重建回合时保留尚未提交的问答草稿（按 interactionId → questionId） */
  const preservedDrafts = {};
  (Array.isArray(turn && turn.items) ? turn.items : []).forEach((item) => {
    if (item && item.kind === 'question' && item.interactionId && item.draft
      && Object.keys(item.draft).length) {
      preservedDrafts[item.interactionId] = item.draft;
    }
  });
  resetTurnState(turn);
  const recent = Array.isArray(snap.recentEvents) ? snap.recentEvents : [];
  recent.forEach((event) => applyNormalizedEvent(turn, event));
  const pending = Array.isArray(snap.pendingInteractions) ? snap.pendingInteractions : [];
  pending.forEach((event) => {
    const interactionId = String((event && (event.interactionId || event.eventId)) || '');
    if (!interactionId || turn.pending[interactionId] || findInteractionItem(turn, interactionId)) return;
    applyNormalizedEvent(turn, event);
  });
  reconcileQueueFromSnapshot(turn, snap.pendingMessages);
  Object.keys(preservedDrafts).forEach((interactionId) => {
    const item = findInteractionItem(turn, interactionId);
    if (item && item.kind === 'question' && item.state === 'pending'
      && (!item.draft || !Object.keys(item.draft).length)) {
      item.draft = preservedDrafts[interactionId];
    }
  });
  const session = snap.session && typeof snap.session === 'object' ? snap.session : null;
  if (session) {
    if (session.status) turn.state = String(session.status);
    if (session.model) turn.model = String(session.model);
    if (Array.isArray(session.models)) turn.models = session.models.slice();
    if (session.version) turn.version = String(session.version);
    if (session.provider) turn.provider = String(session.provider);
    if (session.permissionMode) turn.permissionMode = String(session.permissionMode);
    if (Array.isArray(session.commands)) turn.commands = session.commands.slice();
    if (session.capabilities && typeof session.capabilities === 'object' && !Array.isArray(session.capabilities)) {
      turn.capabilities = { ...session.capabilities };
    }
    if (session.linkedContext && typeof session.linkedContext === 'object' && !Array.isArray(session.linkedContext)) {
      turn.linkedContext = session.linkedContext;
    } else if (session.linkedContext === null) {
      turn.linkedContext = null;
    }
    if (typeof session.contextInjected === 'boolean') turn.contextInjected = session.contextInjected;
    if (!turn.lastContext && session.lastContext && typeof session.lastContext === 'object') {
      turn.lastContext = { ...session.lastContext };
    }
  }
  return turn;
}

function historySeqOf(item) {
  if (!item) return null;
  if (Number.isInteger(item.seq)) return item.seq;
  if (Number.isInteger(item.historySeq)) return item.historySeq;
  return null;
}

function lastHistorySeqOf(items) {
  for (let i = items.length - 1; i >= 0; i -= 1) {
    const seq = historySeqOf(items[i]);
    if (seq !== null) return seq;
  }
  return null;
}

function firstHistorySeqOf(items) {
  for (let i = 0; i < items.length; i += 1) {
    const seq = historySeqOf(items[i]);
    if (seq !== null) return seq;
  }
  return null;
}

function convertHistoryEvents(turn, list) {
  const temp = createTurnState();
  const seqByItem = new Map();
  const seqRangeByItem = new Map();
  list.forEach((event) => {
    const res = applyNormalizedEvent(temp, event);
    const seq = event && Number.isInteger(event.seq) ? event.seq : null;
    if (seq !== null && res && res.item) {
      if (!seqByItem.has(res.item)) seqByItem.set(res.item, seq);
      const range = seqRangeByItem.get(res.item);
      if (!range) seqRangeByItem.set(res.item, [seq, seq]);
      else {
        if (seq < range[0]) range[0] = seq;
        if (seq > range[1]) range[1] = seq;
      }
    }
  });
  const added = [];
  temp.items.forEach((item) => {
    if (!item || !item.kind) return;
    const copy = { ...item, key: nextKey(turn), fromHistory: true };
    if (seqByItem.has(item) && !Number.isInteger(copy.historySeq)) copy.historySeq = seqByItem.get(item);
    // b-1356：记录条目实际覆盖的 seq 跨度（text_delta 合并 / 工具多事件更新同一 item），
    // 省略段按归一化后的真实 item 精确记账（session_state 等无 item 事件不占条目）。
    const range = seqRangeByItem.get(item);
    if (range && range[1] > range[0]) copy.historySeqEnd = range[1];
    if (copy.kind === 'approval' || copy.kind === 'question' || copy.kind === 'plan') {
      if (copy.state === 'pending') {
        copy.state = 'resolved';
        copy.resolvedDecision = '历史记录';
      }
    }
    added.push(copy);
  });
  return added;
}

/**
 * b-1351：查找目标 seq 是否落在被双侧窗口裁剪的中间省略段内（含 seq 边界）。
 * 返回省略段 {afterKey, beforeKey, afterSeq, beforeSeq, count} 或 null。
 */
export function findOmittedGap(turn, targetSeq) {
  if (!turn || !Number.isInteger(targetSeq)) return null;
  const segments = Array.isArray(turn.omittedSegments) ? turn.omittedSegments : [];
  for (let i = 0; i < segments.length; i += 1) {
    const seg = segments[i];
    if (!seg || !Number.isInteger(seg.afterSeq) || !Number.isInteger(seg.beforeSeq)) continue;
    if (targetSeq > seg.afterSeq && targetSeq < seg.beforeSeq) return seg;
  }
  return null;
}

function keptHistorySeqEntries(items) {
  const entries = [];
  (Array.isArray(items) ? items : []).forEach((item) => {
    if (!item || !item.key) return;
    const seq = historySeqOf(item);
    if (seq !== null) entries.push({ key: item.key, seq, kind: String(item.kind || '') });
  });
  return entries;
}

/** b-1356：归一化省略条目的精确 seq 范围 [{start, end, kind}]（每个被省略 item 一条）。 */
function normalizeSeqRanges(value) {
  if (!Array.isArray(value)) return null;
  const out = [];
  value.forEach((entry) => {
    let start = null;
    let end = null;
    let kind = '';
    if (Array.isArray(entry)) {
      start = entry[0];
      end = entry[1];
    } else if (entry && typeof entry === 'object') {
      start = entry.start;
      end = entry.end;
      kind = String(entry.kind || '');
    }
    if (!Number.isInteger(start)) return;
    if (!Number.isInteger(end) || end < start) end = start;
    out.push({ start, end, kind });
  });
  out.sort((a, b) => a.start - b.start || a.end - b.end);
  return out;
}

function itemSeqRangeOf(item) {
  if (!item) return null;
  const start = historySeqOf(item);
  if (start === null) return null;
  const end = Number.isInteger(item.historySeqEnd) && item.historySeqEnd > start
    ? item.historySeqEnd
    : start;
  return { start, end, kind: String(item.kind || '') };
}

function mergeSeqRanges(base, extra) {
  const baseList = normalizeSeqRanges(base) || [];
  const extraList = normalizeSeqRanges(extra) || [];
  return baseList.concat(extraList).sort((a, b) => a.start - b.start || a.end - b.end);
}

/**
 * b-1353/b-1356：按当前可见条目校正省略段——省略段覆盖的条目若已被重新加载/可见
 * （如恢复后连续目录跳转又抓回前端被裁条目），从 count 扣除精确条目并收缩对应边界；
 * 全部可见则返回 null（失效段移除），保证可见 + 省略总数守恒且不渲染错误的「省略 N 条」。
 * 计数与边界均基于归一化 item 的精确 seq 范围，不假设 seq 与 item 1:1（无 item 事件/合并 delta 会拉宽 seq 跨度）。
 */
function reconcileOmittedSegment(seg, keptSeqEntries) {
  if (!seg) return null;
  const count = Number(seg.count) || 0;
  if (count <= 0) return null;
  const entries = (Array.isArray(keptSeqEntries) ? keptSeqEntries : [])
    .filter((entry) => entry && Number.isInteger(entry.seq));
  const ranges = normalizeSeqRanges(seg.seqRanges);
  if (ranges) {
    const remainingRanges = ranges.filter((range) => {
      for (let i = 0; i < entries.length; i += 1) {
        const entry = entries[i];
        if (range.kind && entry.kind && entry.kind !== range.kind) continue;
        if (entry.seq >= range.start && entry.seq <= range.end) return false;
      }
      return true;
    });
    const covered = ranges.length - remainingRanges.length;
    if (covered <= 0) return { ...seg, seqRanges: ranges };
    const remaining = count - covered;
    if (remaining <= 0) return null;
    if (!remainingRanges.length) return { ...seg, count: remaining, seqRanges: [] };
    let minSeq = remainingRanges[0].start;
    let maxSeq = remainingRanges[0].end;
    remainingRanges.forEach((range) => {
      if (range.start < minSeq) minSeq = range.start;
      if (range.end > maxSeq) maxSeq = range.end;
    });
    let before = null;
    let after = null;
    entries.forEach((entry) => {
      if (entry.seq < minSeq && (!before || entry.seq > before.seq)) before = entry;
      if (entry.seq > maxSeq && (!after || entry.seq < after.seq)) after = entry;
    });
    const next = { ...seg, count: remaining, seqRanges: remainingRanges };
    if (before) {
      next.afterSeq = before.seq;
      next.afterKey = before.key;
    }
    if (after) {
      next.beforeSeq = after.seq;
      next.beforeKey = after.key;
    }
    return next;
  }
  // 旧形状省略段（无 seqRanges）兼容路径：正常路径不再产生，仅按区间内可见条目扣减。
  const lo = Number.isInteger(seg.afterSeq) ? seg.afterSeq : null;
  const hi = Number.isInteger(seg.beforeSeq) ? seg.beforeSeq : null;
  const inside = [];
  entries.forEach((entry) => {
    if (lo !== null && !(entry.seq > lo)) return;
    if (hi !== null && !(entry.seq < hi)) return;
    inside.push(entry);
  });
  if (!inside.length) return { ...seg };
  const remaining = count - inside.length;
  if (remaining <= 0) return null;
  inside.sort((a, b) => a.seq - b.seq);
  const first = inside[0];
  const last = inside[inside.length - 1];
  const dense = last.seq - first.seq + 1 === inside.length;
  const next = { ...seg, count: remaining };
  if (dense && (lo === null || first.seq === lo + 1)) {
    next.afterSeq = last.seq;
    next.afterKey = last.key;
  }
  if (dense && (hi === null || last.seq === hi - 1)) {
    next.beforeSeq = first.seq;
    next.beforeKey = first.key;
  }
  return next;
}

/**
 * b-1351：把定向抓回的历史页（events 为 seq 升序、覆盖到 targetSeq 附近）填回被裁剪的省略段，
 * 保证目标 seq 重新进入 turn.items（并渲染定位），不再误报 2000 条/2MB 截断。
 * 返回重新进入 turn.items 的目标 user 条目；无法恢复返回 null。
 */
export function restoreOmittedHistory(turn, events, targetSeq) {
  const list = Array.isArray(events) ? events : [];
  if (!turn || !list.length || !Number.isInteger(targetSeq)) return null;
  const seg = findOmittedGap(turn, targetSeq);
  if (!seg) return null;
  const items = Array.isArray(turn.items) ? turn.items : [];
  const afterIndex = seg.afterKey
    ? items.findIndex((item) => item && item.key === seg.afterKey)
    : -1;
  if (seg.afterKey && afterIndex < 0) return null;
  const insertAt = seg.afterKey ? afterIndex + 1 : 0;
  const existingUserSeqs = new Set(
    items
      .filter((item) => item && item.kind === 'user' && Number.isInteger(item.seq))
      .map((item) => item.seq),
  );
  const converted = convertHistoryEvents(turn, list);
  const fresh = converted.filter((item) => {
    const seq = historySeqOf(item);
    if (seq === null) return false;
    if (!(seq > seg.afterSeq && (seg.beforeSeq === null || seg.beforeSeq === undefined || seq < seg.beforeSeq))) {
      return false;
    }
    if (item.kind === 'user' && Number.isInteger(item.seq) && existingUserSeqs.has(item.seq)) return false;
    return true;
  });
  const freshEntries = fresh
    .map((item) => ({
      key: item.key,
      seq: historySeqOf(item),
      kind: String(item.kind || ''),
      range: itemSeqRangeOf(item),
    }))
    .filter((entry) => entry.seq !== null)
    .sort((a, b) => a.seq - b.seq);
  if (!freshEntries.length) return null;
  const merged = items.slice(0, insertAt).concat(fresh, items.slice(insertAt));
  const allSegments = [];
  (Array.isArray(turn.omittedSegments) ? turn.omittedSegments : []).forEach((other) => {
    if (other !== seg) allSegments.push(other);
  });
  // b-1355/b-1356：按归一化后的真实 item 逐条精确扣除省略段（不再按 seq 跨度比例或原始事件数近似）。
  // 每个省略段记录被省略 item 的精确 seq 范围（seqRanges）；fresh 同样经 convertHistoryEvents 归一化
  // （session_state 等无 item 事件不产条目、text_delta 合并为同一 item），逐一认领被省略 item，
  // 剩余条目按 seq 位置拆成 fresh 前后两段残余省略段，保证 items+sum(omitted.count) 守恒。
  const segCount = Number(seg.count) || 0;
  const segRanges = normalizeSeqRanges(seg.seqRanges);
  let remainingCount = 0;
  let remainingRanges = null;
  if (segRanges) {
    const claimed = new Array(segRanges.length).fill(false);
    const freshClaimed = new Array(freshEntries.length).fill(false);
    // 1) 精确起点匹配
    freshEntries.forEach((entry, fi) => {
      for (let ri = 0; ri < segRanges.length; ri += 1) {
        if (claimed[ri]) continue;
        if (segRanges[ri].start === entry.seq) {
          claimed[ri] = true;
          freshClaimed[fi] = true;
          break;
        }
      }
    });
    // 2) 跨页截断的合并条目：fresh item 起点落在被省略 item 的 seq 跨度内，优先同类且跨度最小
    freshEntries.forEach((entry, fi) => {
      if (freshClaimed[fi]) return;
      let best = -1;
      let bestPenalty = 2;
      let bestSpan = Infinity;
      segRanges.forEach((range, ri) => {
        if (claimed[ri]) return;
        if (entry.seq < range.start || entry.seq > range.end) return;
        const penalty = range.kind && entry.kind && range.kind !== entry.kind ? 1 : 0;
        const span = range.end - range.start;
        if (penalty < bestPenalty || (penalty === bestPenalty && span < bestSpan)) {
          best = ri;
          bestPenalty = penalty;
          bestSpan = span;
        }
      });
      if (best >= 0) {
        claimed[best] = true;
        freshClaimed[fi] = true;
      }
    });
    // 3) 兜底：仍未认领的 fresh item 按最近 seq 认领剩余省略条目，保证一一对应不丢段
    freshEntries.forEach((entry, fi) => {
      if (freshClaimed[fi]) return;
      let best = -1;
      let bestDist = Infinity;
      let bestPenalty = 2;
      segRanges.forEach((range, ri) => {
        if (claimed[ri]) return;
        const penalty = range.kind && entry.kind && range.kind !== entry.kind ? 1 : 0;
        const dist = entry.seq < range.start
          ? range.start - entry.seq
          : (entry.seq > range.end ? entry.seq - range.end : 0);
        if (dist < bestDist || (dist === bestDist && penalty < bestPenalty)) {
          best = ri;
          bestDist = dist;
          bestPenalty = penalty;
        }
      });
      if (best >= 0) {
        claimed[best] = true;
        freshClaimed[fi] = true;
      }
    });
    const claimedCount = claimed.filter(Boolean).length;
    remainingRanges = segRanges.filter((_range, ri) => !claimed[ri]);
    remainingCount = Math.max(0, segCount - claimedCount);
  } else {
    // 旧形状省略段（无 seqRanges）兼容：按归一化 fresh 条目数扣减，残余段沿用原边界。
    remainingCount = Math.max(0, segCount - freshEntries.length);
    remainingRanges = null;
  }
  if (remainingCount > 0) {
    const firstFresh = freshEntries[0] || null;
    const lastFresh = freshEntries[freshEntries.length - 1] || null;
    if (remainingRanges && remainingRanges.length && firstFresh && lastFresh) {
      const lowerRanges = remainingRanges.filter((range) => range.end < firstFresh.seq);
      const upperRanges = remainingRanges.filter((range) => range.end >= firstFresh.seq);
      const unseq = Math.max(0, remainingCount - remainingRanges.length);
      let lowerUnseq = 0;
      let upperUnseq = 0;
      if (unseq > 0) {
        if (upperRanges.length) upperUnseq = unseq;
        else lowerUnseq = unseq;
      }
      if (lowerRanges.length) {
        allSegments.push({
          afterKey: seg.afterKey,
          beforeKey: firstFresh.key,
          afterSeq: seg.afterSeq,
          beforeSeq: firstFresh.seq,
          count: lowerRanges.length + lowerUnseq,
          seqRanges: lowerRanges,
        });
      }
      if (upperRanges.length) {
        allSegments.push({
          afterKey: lastFresh.key,
          beforeKey: seg.beforeKey,
          afterSeq: lastFresh.seq,
          beforeSeq: seg.beforeSeq,
          count: upperRanges.length + upperUnseq,
          seqRanges: upperRanges,
        });
      }
    } else {
      allSegments.push({ ...seg, count: remainingCount, seqRanges: remainingRanges || [] });
    }
  }
  let result = merged;
  let trimmedItems = [];
  if (result.length > MAX_TURN_ITEMS) {
    const targetIndex = result.findIndex((item) => item && item.kind === 'user' && item.seq === targetSeq);
    const maxTrim = targetIndex > 0 ? targetIndex : 0;
    const trimmedFront = Math.min(result.length - MAX_TURN_ITEMS, maxTrim);
    if (trimmedFront > 0) {
      trimmedItems = result.slice(0, trimmedFront);
      result = result.slice(trimmedFront);
    }
  }
  const keptKeys = new Set(result.map((item) => item && item.key));
  const keptSeqEntries = keptHistorySeqEntries(result);
  let frontCount = trimmedItems.length;
  let frontRanges = trimmedItems.map(itemSeqRangeOf).filter(Boolean);
  const finalSegments = [];
  allSegments.forEach((other) => {
    const adjusted = reconcileOmittedSegment(other, keptSeqEntries);
    const okAnchors = adjusted
      && (!adjusted.afterKey || keptKeys.has(adjusted.afterKey))
      && (!adjusted.beforeKey || keptKeys.has(adjusted.beforeKey));
    if (okAnchors) finalSegments.push(adjusted);
    else if (adjusted) {
      frontCount += Number(adjusted.count) || 0;
      const adjustedRanges = normalizeSeqRanges(adjusted.seqRanges);
      if (adjustedRanges) frontRanges = frontRanges.concat(adjustedRanges);
    }
  });
  if (frontCount > 0 && result.length) {
    const frontKey = result[0].key;
    const existingFront = finalSegments.find((other) => !other.afterKey && other.beforeKey === frontKey);
    if (existingFront) {
      existingFront.count += frontCount;
      existingFront.seqRanges = mergeSeqRanges(existingFront.seqRanges, frontRanges);
    } else {
      finalSegments.push({
        afterKey: null,
        beforeKey: frontKey,
        afterSeq: null,
        beforeSeq: historySeqOf(result[0]),
        count: frontCount,
        seqRanges: normalizeSeqRanges(frontRanges) || [],
      });
    }
  }
  list.forEach((event) => recordEventSeq(turn, event));
  turn.items = result;
  turn.omittedSegments = finalSegments;
  return result.find((item) => item && item.kind === 'user' && item.seq === targetSeq) || null;
}

/** 把 GET history 的更早事件（seq 正序）转换成条目并前置到回合（只显示，不恢复待交互）。 */
export function prependHistoryEvents(turn, events) {
  const list = Array.isArray(events) ? events : [];
  if (!list.length) return 0;
  const added = convertHistoryEvents(turn, list);
  list.forEach((event) => recordEventSeq(turn, event));
  if (!added.length) return 0;
  // b-1348：双侧窗口——不再在超 MAX_TURN_ITEMS 时丢弃数组尾部最新项。
  // 保留头部新加载的更早历史 + 与续接的既有历史前缀 + 数组尾部最新消息，从中间（历史与最新之间）裁掉。
  // b-1351：裁掉的中段不得静默丢失——记录 omittedSegments 并在渲染处插入「省略 N 条」分隔；
  // 目录点击被裁 seq 时由 restoreOmittedHistory 定向抓回并重新定位。
  const existing = Array.isArray(turn.items) ? turn.items : [];
  const priorSegments = Array.isArray(turn.omittedSegments) ? turn.omittedSegments : [];
  const combined = added.concat(existing);
  let kept;
  let newSegment = null;
  if (combined.length <= MAX_TURN_ITEMS) {
    kept = combined;
  } else {
    const budget = Math.max(0, MAX_TURN_ITEMS - added.length);
    let historyPrefix = 0;
    while (historyPrefix < existing.length && existing[historyPrefix]
      && existing[historyPrefix].fromHistory) {
      historyPrefix += 1;
    }
    const tailReserve = Math.min(existing.length, Math.ceil(budget / 2));
    const tailCount = Math.min(existing.length, Math.max(budget - Math.min(historyPrefix, budget), tailReserve));
    const maxHead = Math.max(0, existing.length - tailCount);
    const headCount = Math.min(
      Math.min(historyPrefix, budget),
      Math.max(0, budget - tailCount),
      maxHead,
    );
    const head = existing.slice(0, headCount);
    const tail = tailCount > 0 ? existing.slice(existing.length - tailCount) : [];
    const droppedEnd = existing.length - tailCount;
    const dropped = droppedEnd > headCount ? existing.slice(headCount, droppedEnd) : [];
    kept = added.concat(head, tail);
    if (kept.length > MAX_TURN_ITEMS) kept = kept.slice(0, MAX_TURN_ITEMS);
    if (dropped.length) {
      const beforeGap = head.length ? head[head.length - 1] : (added.length ? added[added.length - 1] : null);
      const afterGap = tail.length ? tail[0] : null;
      newSegment = {
        afterKey: beforeGap ? beforeGap.key : null,
        beforeKey: afterGap ? afterGap.key : null,
        afterSeq: lastHistorySeqOf(added.concat(head)),
        beforeSeq: firstHistorySeqOf(tail),
        count: dropped.length,
        // b-1356：记录被裁掉的真实 item 的精确 seq 范围，省略段计数/边界不再依赖 seq 跨度比例。
        seqRanges: dropped.map(itemSeqRangeOf).filter(Boolean),
      };
    }
  }
  const keptKeys = new Set(kept.map((item) => item && item.key));
  const keptSeqEntries = keptHistorySeqEntries(kept);
  const segments = [];
  priorSegments.forEach((seg) => {
    if (!seg) return;
    const adjusted = reconcileOmittedSegment(seg, keptSeqEntries);
    const anchorsOk = adjusted
      && (!adjusted.afterKey || keptKeys.has(adjusted.afterKey))
      && (!adjusted.beforeKey || keptKeys.has(adjusted.beforeKey));
    if (anchorsOk) segments.push(adjusted);
    else if (newSegment && adjusted) {
      newSegment.count += Number(adjusted.count) || 0;
      newSegment.seqRanges = mergeSeqRanges(newSegment.seqRanges, adjusted.seqRanges);
    }
  });
  if (newSegment) {
    const same = segments.find((seg) => seg.afterKey === newSegment.afterKey
      && seg.beforeKey === newSegment.beforeKey);
    if (same) {
      same.count += newSegment.count;
      same.seqRanges = mergeSeqRanges(same.seqRanges, newSegment.seqRanges);
    } else segments.push(newSegment);
  }
  turn.items = kept;
  turn.omittedSegments = segments;
  return Math.min(added.length, kept.length);
}

/** 从问答表单收集 {index: {selected:[], custom}}（DOM 查询约定见 renderQuestionCard）。 */
export function collectQuestionValues(form, questions) {
  const values = {};
  const list = Array.isArray(questions) ? questions : [];
  list.forEach((_question, index) => {
    const block = form.querySelector ? form.querySelector(`[data-ap-question="${index}"]`) : null;
    const selected = [];
    if (block && block.querySelectorAll) {
      const options = block.querySelectorAll('[data-ap-option]');
      Array.from(options).forEach((node) => {
        if (node.checked) selected.push(String(node.value || node.dataset.apOption || ''));
      });
    }
    const customEl = block && block.querySelector ? block.querySelector('[data-ap-q-custom]') : null;
    values[index] = {
      selected,
      custom: customEl ? String(customEl.value || '') : '',
    };
  });
  return values;
}

function childNodesOf(node) {
  if (!node) return [];
  const children = node.children || node.childNodes;
  if (!children) return [];
  const out = [];
  for (let i = 0; i < children.length; i += 1) out.push(children[i]);
  return out;
}

function walkNodes(node, visit) {
  if (!node) return;
  visit(node);
  childNodesOf(node).forEach((child) => walkNodes(child, visit));
}

/**
 * 从问答表单收集草稿：{ [questionKey]: { selected: string[], custom: string } }。
 * 通过 nodes 遍历读取 input/checked/value，不依赖 querySelector，便于 DOM stub 与真实 DOM 共用。
 */
export function collectQuestionDraft(form, questions) {
  const draft = {};
  const list = Array.isArray(questions) ? questions : [];
  if (!form || typeof form !== 'object') return draft;
  const blocks = new Map();
  walkNodes(form, (node) => {
    if (node && node.dataset && node.dataset.apQuestion !== undefined && node.dataset.apQuestion !== null) {
      blocks.set(String(node.dataset.apQuestion), node);
    }
  });
  list.forEach((question, index) => {
    const key = questionKey(question, index);
    const block = blocks.get(String(index));
    const selected = [];
    let custom = '';
    if (block) {
      walkNodes(block, (node) => {
        if (!node || !node.dataset) return;
        if (node.dataset.apOption !== undefined && node.checked) {
          selected.push(String(node.value || node.dataset.apOption || ''));
        }
        if (node.dataset.apQCustom !== undefined && node.value !== undefined && node.value !== null) {
          custom = String(node.value);
        }
      });
    }
    draft[key] = { selected, custom };
  });
  return draft;
}

/** 重绘前把容器中正在填写的问答表单同步回 turn 状态（按 interactionId + questionId）。 */
function syncQuestionDraftsFromDom(container, items, draftStore) {
  if (!container || typeof container !== 'object') return;
  const forms = [];
  walkNodes(container, (node) => {
    if (node && node.tagName === 'FORM' && node.dataset && node.dataset.apQuestionForm !== undefined) {
      forms.push(node);
    }
  });
  forms.forEach((form) => {
    const interactionId = String(form.dataset.apInteraction || '');
    if (!interactionId) return;
    const item = (Array.isArray(items) ? items : []).find(
      (entry) => entry && entry.kind === 'question' && entry.interactionId === interactionId,
    );
    if (!item || item.state !== 'pending') return;
    const draft = collectQuestionDraft(form, item.questions);
    item.draft = draft;
    if (draftStore && typeof draftStore === 'object') draftStore[interactionId] = draft;
  });
}

/** b-1401 E：会话停止/关闭时把待回答/提交中的问题结算为已解决（前端置灰历史卡）。 */
export function settlePendingQuestions(turn, label = '已随会话停止') {
  if (!turn || !Array.isArray(turn.items)) return 0;
  let count = 0;
  turn.items.forEach((item) => {
    if (!item || item.kind !== 'question') return;
    if (item.state !== 'pending' && item.state !== 'resolving') return;
    item.state = 'resolved';
    if (!item.resolvedDecision) item.resolvedDecision = String(label || '已随会话停止');
    delete item.draft;
    if (turn.pending && item.interactionId) delete turn.pending[item.interactionId];
    count += 1;
  });
  return count;
}

/** E4 F07：中断/停止时结算待处理 question/approval/plan 交互（避免 Ask dock / 审批卡残留）。 */
export function settlePendingInteractions(turn, label = '已随会话停止') {
  if (!turn || !Array.isArray(turn.items)) return 0;
  let count = 0;
  turn.items.forEach((item) => {
    if (!item || (item.kind !== 'question' && item.kind !== 'approval' && item.kind !== 'plan')) return;
    if (item.state !== 'pending' && item.state !== 'resolving') return;
    item.state = 'resolved';
    if (!item.resolvedDecision) item.resolvedDecision = String(label || '已随会话停止');
    if (item.kind === 'question') delete item.draft;
    if (turn.pending && item.interactionId) delete turn.pending[item.interactionId];
    count += 1;
  });
  return count;
}

export function questionAnswersFromForm(form, questions, provider) {
  return buildQuestionAnswers(questions, collectQuestionValues(form, questions), provider);
}

/* ---------------- DOM 渲染（全部 textContent / createElement） ---------------- */

function makeEl(doc, tag, className, text) {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

const STATUS_LABEL = { running: '运行中', done: '完成', error: '失败' };

function toolIcon(name) {
  const raw = String(name || '');
  if (raw === 'Bash') return '$';
  if (raw === 'Read') return '📄';
  if (raw === 'Write' || raw === 'Edit' || raw === 'MultiEdit') return '✎';
  if (raw === 'Grep' || raw === 'Glob') return '⌕';
  return '🔧';
}

function toolBrief(item) {
  const source = String(item.inputText || '').replace(/\s+/g, ' ').trim();
  if (!source) return '';
  return source.length > 60 ? `${source.slice(0, 60)}…` : source;
}

function renderToolCard(doc, item) {
  const status = item.status || 'running';
  const details = makeEl(doc, 'details', `agent-panel-tool agent-panel-tool-${status}`);
  details.dataset.apStatus = status;
  /* b-1401 C：工具卡默认折叠，不再在 running 时自动展开；手点展开由 collectDetailsOpen/applyDetailsOpen 保留 */
  const summary = makeEl(doc, 'summary', 'agent-panel-tool-head');
  summary.appendChild(makeEl(doc, 'span', 'agent-panel-tool-icon', toolIcon(item.name)));
  summary.appendChild(makeEl(doc, 'span', 'agent-panel-tool-name', item.name || 'tool'));
  summary.appendChild(makeEl(doc, 'span', 'agent-panel-tool-brief', toolBrief(item)));
  const statusText = status === 'error' ? '✗' : (status === 'done' ? '✓' : '运行中…');
  summary.appendChild(makeEl(doc, 'span', 'agent-panel-tool-status', statusText));
  details.appendChild(summary);
  if (item.inputText) {
    details.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '输入 / 参数'));
    details.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.inputText));
  }
  if (item.output) {
    details.appendChild(makeEl(doc, 'div', 'agent-panel-meta', status === 'error' ? '错误输出' : '输出'));
    details.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.output));
  }
  return details;
}

const TODO_MARK = { completed: '✓', in_progress: '◐', pending: '○' };

/* b-1459：TodoWrite 独立待办清单卡片（常显列表，非 details；b-1401「工具卡默认折叠」的例外）。 */
function renderTodoCard(doc, item) {
  const todos = Array.isArray(item.todos) ? item.todos : [];
  const done = todos.filter((entry) => entry && entry.status === 'completed').length;
  const card = makeEl(doc, 'div', 'agent-panel-todo');
  card.dataset.apStatus = item.status || 'running';
  const head = makeEl(doc, 'div', 'agent-panel-todo-head');
  head.appendChild(makeEl(doc, 'span', 'agent-panel-todo-title', '待办'));
  head.appendChild(makeEl(doc, 'span', 'agent-panel-todo-count', `${done}/${todos.length}`));
  card.appendChild(head);
  const list = makeEl(doc, 'div', 'agent-panel-todo-list');
  todos.forEach((entry) => {
    const raw = entry && typeof entry === 'object' ? entry : {};
    const status = raw.status === 'completed' || raw.status === 'in_progress' ? raw.status : 'pending';
    const row = makeEl(doc, 'div', 'agent-panel-todo-item');
    row.setAttribute('data-ap-todo-status', status);
    row.appendChild(makeEl(doc, 'span', 'agent-panel-todo-mark', TODO_MARK[status]));
    const text = status === 'in_progress' && raw.activeForm ? raw.activeForm : (raw.content || '');
    row.appendChild(makeEl(doc, 'span', 'agent-panel-todo-text', text));
    list.appendChild(row);
  });
  card.appendChild(list);
  return card;
}

function renderApprovalCard(doc, item) {
  const card = makeEl(doc, 'div', 'agent-panel-card agent-panel-approval');
  card.dataset.apInteractionCard = item.interactionId || '';
  card.dataset.apState = item.state || 'pending';
  card.appendChild(makeEl(
    doc,
    'div',
    'agent-panel-card-title',
    `需要审批 · ${item.toolName || 'tool'}${item.provider ? `（${item.provider}）` : ''}`,
  ));
  if (item.description) {
    card.appendChild(makeEl(doc, 'div', 'agent-panel-approval-desc', item.description));
  }
  if (item.inputText) {
    card.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.inputText));
  }
  if (item.decisionOptions && item.decisionOptions.length) {
    card.appendChild(makeEl(
      doc,
      'div',
      'agent-panel-meta',
      `后端可接受决策：${item.decisionOptions.join(' / ')}`,
    ));
  }
  const row = makeEl(doc, 'div', 'agent-panel-row');
  const pending = item.state === 'pending';
  const decisionButtons = approvalDecisionOptions(item.decisionOptions, item.provider);
  decisionButtons.forEach(({ decision, label }) => {
    const btn = makeEl(doc, 'button', 'agent-panel-btn', label);
    btn.type = 'button';
    btn.dataset.apApproval = decision;
    btn.dataset.apInteraction = item.interactionId || '';
    if (!pending) btn.disabled = true;
    if (decision === 'allow' || decision === 'allow_always') btn.classList.add('agent-panel-btn-primary');
    if (decision === 'deny' || decision === 'cancel') btn.classList.add('agent-panel-btn-danger');
    row.appendChild(btn);
  });
  card.appendChild(row);
  if (item.state === 'resolving') {
    card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '状态：提交中…'));
  } else if (!pending) {
    card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', `状态：${item.resolvedDecision || '已处理'}`));
  }
  return card;
}

/** b-1401 E：必答校验——每题至少选一项或填自定义回答。 */
export function questionDraftComplete(questions, draft) {
  const list = Array.isArray(questions) ? questions : [];
  const saved = draft && typeof draft === 'object' ? draft : {};
  if (!list.length) return false;
  return list.every((question, index) => {
    const key = questionKey(question, index);
    const entry = saved[key] && typeof saved[key] === 'object' ? saved[key] : {};
    const selected = Array.isArray(entry.selected) ? entry.selected : [];
    const custom = String(entry.custom == null ? '' : entry.custom).trim();
    return selected.some((item) => String(item || '').trim() !== '') || custom !== '';
  });
}

/** b-1401 E：问答表单 DOM 状态同步（必答禁提交 + 选项预览仅选中显示）。返回是否可提交。 */
export function syncQuestionFormState(form) {
  if (!form || typeof form !== 'object') return false;
  const blocks = [];
  let submit = null;
  walkNodes(form, (node) => {
    if (!node || !node.dataset) return;
    if (node.dataset.apQuestion !== undefined) blocks.push(node);
    if (node.dataset.apQuestionSubmit !== undefined) submit = node;
  });
  let complete = blocks.length > 0;
  blocks.forEach((block) => {
    let answered = false;
    walkNodes(block, (node) => {
      if (!node || !node.dataset) return;
      if (node.dataset.apOption !== undefined) {
        if (node.__apPreview) node.__apPreview.hidden = !node.checked;
        if (node.checked) answered = true;
      }
      if (node.dataset.apQCustom !== undefined && String(node.value || '').trim() !== '') {
        answered = true;
      }
    });
    if (!answered) complete = false;
  });
  if (submit) submit.disabled = !complete;
  if (form.dataset) form.dataset.apComplete = complete ? '1' : '0';
  return complete;
}

function renderQuestionCard(doc, item, draft) {
  const form = makeEl(doc, 'form', 'agent-panel-card agent-panel-question');
  form.dataset.apQuestionForm = '';
  form.dataset.apInteraction = item.interactionId || '';
  form.dataset.apItemKey = item.key || '';
  form.dataset.apState = item.state || 'pending';
  form.appendChild(makeEl(
    doc,
    'div',
    'agent-panel-card-title',
    `Agent 提问${item.provider ? `（${item.provider}）` : ''}`,
  ));
  const pending = item.state === 'pending';
  const questions = Array.isArray(item.questions) ? item.questions : [];
  const savedDraft = draft && typeof draft === 'object' ? draft : {};
  if (!questions.length) {
    form.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '（该请求未携带问题文本）'));
  }
  questions.forEach((question, index) => {
    const q = question && typeof question === 'object' ? question : {};
    const key = questionKey(question, index);
    const saved = savedDraft[key] && typeof savedDraft[key] === 'object' ? savedDraft[key] : {};
    const selected = Array.isArray(saved.selected) ? saved.selected.map(String) : [];
    const block = makeEl(doc, 'div', 'agent-panel-question-block');
    block.dataset.apQuestion = String(index);
    const titleText = `${q.header ? `${q.header}：` : ''}${q.question || `问题 ${index + 1}`}${q.multiSelect ? '（可多选）' : ''}`;
    block.appendChild(makeEl(doc, 'div', 'agent-panel-question-title', titleText));
    const options = Array.isArray(q.options) ? q.options : [];
    options.forEach((option) => {
      const label = typeof option === 'string'
        ? option
        : String((option && (option.label || option.value || option.text)) || '');
      if (!label) return;
      const desc = option && typeof option === 'object' && option.description ? String(option.description) : '';
      const previewText = option && typeof option === 'object' && option.preview != null
        ? String(option.preview) : '';
      const optLabel = makeEl(doc, 'label', 'agent-panel-check');
      const input = makeEl(doc, 'input', '');
      input.type = q.multiSelect ? 'checkbox' : 'radio';
      input.name = `ap-q-${item.key || item.interactionId}-${index}`;
      input.value = label;
      input.checked = selected.includes(label);
      input.dataset.apOption = label;
      if (!pending) input.disabled = true;
      optLabel.appendChild(input);
      optLabel.appendChild(makeEl(doc, 'span', 'agent-panel-option-text', desc ? `${label} — ${desc}` : label));
      if (previewText) {
        const preview = makeEl(doc, 'pre', 'agent-panel-question-preview', previewText);
        preview.dataset.apQuestionPreview = '';
        preview.hidden = !input.checked;
        input.__apPreview = preview;
        optLabel.appendChild(preview);
      }
      block.appendChild(optLabel);
    });
    const customLabel = makeEl(doc, 'label', 'agent-panel-field', '自定义回答（可选）');
    const custom = makeEl(doc, 'input', 'agent-panel-input');
    custom.type = 'text';
    custom.dataset.apQCustom = '';
    custom.autocomplete = 'off';
    custom.placeholder = '输入选项之外的回答';
    custom.value = saved.custom == null ? '' : String(saved.custom);
    if (!pending) custom.disabled = true;
    customLabel.appendChild(custom);
    block.appendChild(customLabel);
    form.appendChild(block);
  });
  if (pending) {
    const row = makeEl(doc, 'div', 'agent-panel-row');
    const submit = makeEl(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '提交答案');
    submit.type = 'submit';
    submit.dataset.apQuestionSubmit = '';
    submit.disabled = !questionDraftComplete(questions, savedDraft);
    row.appendChild(submit);
    form.appendChild(row);
  } else if (item.state === 'resolving') {
    form.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '状态：提交中…'));
  } else {
    form.appendChild(makeEl(doc, 'div', 'agent-panel-meta', `状态：${item.resolvedDecision || '已回答'}`));
  }
  return form;
}

/** 最小安全 markdown：代码块 / 行内代码 / 粗体 / 列表，全部 DOM API + textContent。 */
function clearChildren(node) {
  if (!node) return;
  while (node.firstChild) node.removeChild(node.firstChild);
}

function isSafeLinkTarget(raw) {
  const v = String(raw || '').trim().toLowerCase();
  if (!v) return false;
  if (v.startsWith('#')) return true;
  if (v.startsWith('/')) return true;
  if (v.startsWith('mailto:')) return true;
  return v.startsWith('https:') || v.startsWith('http:');
}

function findInlineToken(source, from) {
  let best = -1;
  let kind = '';
  const consider = (pos, k) => {
    if (pos >= 0 && (best < 0 || pos < best)) {
      best = pos;
      kind = k;
    }
  };
  consider(source.indexOf('`', from), 'code');
  consider(source.indexOf('**', from), 'bold');
  let cursor = from;
  while (cursor < source.length) {
    const open = source.indexOf('[', cursor);
    if (open < 0) break;
    const close = source.indexOf(']', open + 1);
    if (close > open && source[close + 1] === '(') {
      const end = source.indexOf(')', close + 2);
      if (end > close) {
        if (open > from && source[open - 1] === '!') consider(open - 1, 'image');
        else consider(open, 'link');
        break;
      }
    }
    cursor = open + 1;
  }
  return { pos: best, kind };
}

function appendInline(doc, parent, text) {
  const source = String(text == null ? '' : text);
  let index = 0;
  while (index < source.length) {
    const token = findInlineToken(source, index);
    const next = token.pos;
    const kind = token.kind;
    if (next < 0) {
      const rest = source.slice(index);
      if (rest) parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', rest));
      break;
    }
    if (next > index) {
      parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', source.slice(index, next)));
    }
    if (kind === 'code') {
      const end = source.indexOf('`', next + 1);
      if (end < 0) {
        parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', source.slice(next)));
        break;
      }
      const code = source.slice(next + 1, end);
      parent.appendChild(makeEl(doc, 'code', 'agent-panel-code-inline', code));
      index = end + 1;
      continue;
    }
    if (kind === 'bold') {
      const end = source.indexOf('**', next + 2);
      if (end < 0) {
        parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', source.slice(next)));
        break;
      }
      const strong = makeEl(doc, 'strong', 'agent-panel-md-strong');
      appendInline(doc, strong, source.slice(next + 2, end));
      parent.appendChild(strong);
      index = end + 2;
      continue;
    }
    if (kind === 'image' || kind === 'link') {
      const labelStart = kind === 'image' ? next + 2 : next + 1;
      const close = source.indexOf(']', labelStart);
      const openParen = close >= 0 ? source.indexOf('(', close + 1) : -1;
      const end = openParen >= 0 ? source.indexOf(')', openParen + 1) : -1;
      if (close < 0 || openParen !== close + 1 || end < 0) {
        parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', source.slice(next, next + 1)));
        index = next + 1;
        continue;
      }
      const label = source.slice(labelStart, close);
      const target = source.slice(openParen + 1, end).trim();
      if (kind === 'image') {
        parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-img-alt', label ? `[图片: ${label}]` : '[图片]'));
      } else if (isSafeLinkTarget(target)) {
        const link = makeEl(doc, 'a', 'agent-panel-md-link', label || target);
        link.setAttribute('href', target);
        link.setAttribute('target', '_blank');
        link.setAttribute('rel', 'noopener noreferrer');
        parent.appendChild(link);
      } else {
        parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', source.slice(next, end + 1)));
      }
      index = end + 1;
      continue;
    }
    parent.appendChild(makeEl(doc, 'span', 'agent-panel-md-text', source.slice(next, next + 1)));
    index = next + 1;
  }
}

function splitTableRow(line) {
  let text = String(line || '').trim();
  if (text.startsWith('|')) text = text.slice(1);
  if (text.endsWith('|')) text = text.slice(0, -1);
  return text.split('|').map((cell) => cell.trim());
}

function isTableSeparator(line) {
  const trimmed = String(line || '').trim();
  if (!trimmed.includes('|')) return false;
  const cells = splitTableRow(trimmed);
  if (!cells.length) return false;
  return cells.every((cell) => /^:?-{1,}:?$/.test(cell));
}

/** 安全 markdown：标题 / 段落 / 链接 / 引用 / 表格 / 列表 / 分割线 / 代码块（含复制），全部 DOM API + textContent。 */
export function renderMarkdown(doc, container, text) {
  if (!container || !doc || typeof doc.createElement !== 'function') return;
  clearChildren(container);
  const lines = String(text == null ? '' : text).split(/\r\n?|\n/);
  let index = 0;
  let paragraphLines = [];
  const flushParagraph = () => {
    if (!paragraphLines.length) return;
    const block = makeEl(doc, 'div', 'agent-panel-md-p');
    appendInline(doc, block, paragraphLines.join('\n'));
    container.appendChild(block);
    paragraphLines = [];
  };
  const listPattern = /^\s*(?:([-*+])|(\d+)\.)\s+(.*)$/;
  while (index < lines.length) {
    const line = lines[index];
    const fence = line.match(/^\s*```(.*)$/);
    if (fence) {
      flushParagraph();
      const lang = String(fence[1] || '').trim();
      index += 1;
      const codeLines = [];
      while (index < lines.length && !/^\s*```\s*$/.test(lines[index])) {
        codeLines.push(lines[index]);
        index += 1;
      }
      if (index < lines.length) index += 1;
      const wrap = makeEl(doc, 'div', 'agent-panel-code-wrap');
      const pre = makeEl(doc, 'pre', 'agent-panel-pre agent-panel-code-block');
      pre.appendChild(makeEl(doc, 'code', 'agent-panel-code', codeLines.join('\n')));
      wrap.appendChild(pre);
      const copyBtn = makeEl(doc, 'button', 'agent-panel-code-copy', lang || '复制');
      copyBtn.type = 'button';
      copyBtn.dataset.apCodeCopy = '';
      copyBtn.title = '复制代码';
      copyBtn.setAttribute('aria-label', '复制代码');
      wrap.appendChild(copyBtn);
      container.appendChild(wrap);
      continue;
    }
    const heading = line.match(/^\s{0,3}(#{1,4})\s+(.*)$/);
    if (heading) {
      flushParagraph();
      const level = heading[1].length;
      const node = makeEl(doc, `h${level}`, `agent-panel-md-h agent-panel-md-h${level}`);
      appendInline(doc, node, heading[2]);
      container.appendChild(node);
      index += 1;
      continue;
    }
    if (/^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      flushParagraph();
      container.appendChild(makeEl(doc, 'hr', 'agent-panel-md-hr'));
      index += 1;
      continue;
    }
    if (/^\s{0,3}>\s?/.test(line)) {
      flushParagraph();
      const quoteLines = [];
      while (index < lines.length && /^\s{0,3}>\s?/.test(lines[index])) {
        quoteLines.push(lines[index].replace(/^\s{0,3}>\s?/, ''));
        index += 1;
      }
      const quote = makeEl(doc, 'blockquote', 'agent-panel-md-quote');
      appendInline(doc, quote, quoteLines.join('\n'));
      container.appendChild(quote);
      continue;
    }
    if (line.includes('|') && index + 1 < lines.length && isTableSeparator(lines[index + 1])) {
      flushParagraph();
      const headers = splitTableRow(line);
      const table = makeEl(doc, 'table', 'agent-panel-md-table');
      const thead = makeEl(doc, 'thead', '');
      const headRow = makeEl(doc, 'tr', '');
      headers.forEach((cell) => {
        const th = makeEl(doc, 'th', 'agent-panel-md-th');
        appendInline(doc, th, cell);
        headRow.appendChild(th);
      });
      thead.appendChild(headRow);
      table.appendChild(thead);
      const tbody = makeEl(doc, 'tbody', '');
      index += 2;
      while (index < lines.length && lines[index].trim() && lines[index].includes('|')) {
        const cells = splitTableRow(lines[index]);
        const row = makeEl(doc, 'tr', '');
        headers.forEach((_, cellIndex) => {
          const td = makeEl(doc, 'td', 'agent-panel-md-td');
          appendInline(doc, td, cells[cellIndex] || '');
          row.appendChild(td);
        });
        tbody.appendChild(row);
        index += 1;
      }
      table.appendChild(tbody);
      /* b-1501：窄栏（右栏 320px）不挤压列宽——表格外包横向滚动容器，列保持可读。 */
      const scrollWrap = makeEl(doc, 'div', 'agent-panel-md-table-scroll');
      scrollWrap.appendChild(table);
      container.appendChild(scrollWrap);
      continue;
    }
    const listMatch = line.match(listPattern);
    if (listMatch) {
      flushParagraph();
      const ordered = Boolean(listMatch[2]);
      const list = makeEl(doc, ordered ? 'ol' : 'ul', ordered ? 'agent-panel-md-ol' : 'agent-panel-md-ul');
      while (index < lines.length) {
        const itemMatch = lines[index].match(listPattern);
        if (!itemMatch || Boolean(itemMatch[2]) !== ordered) break;
        const li = makeEl(doc, 'li', 'agent-panel-md-li');
        appendInline(doc, li, itemMatch[3]);
        list.appendChild(li);
        index += 1;
      }
      container.appendChild(list);
      continue;
    }
    if (!line.trim()) {
      flushParagraph();
      index += 1;
      continue;
    }
    paragraphLines.push(line);
    index += 1;
  }
  flushParagraph();
}

function renderUserNode(doc, item) {
  const node = makeEl(doc, 'div', 'agent-panel-msg agent-panel-msg-user');
  const textEl = makeEl(doc, 'div', 'agent-panel-text', item.text || '');
  node.appendChild(textEl);
  const metaBits = [];
  if (item.command) metaBits.push(`命令 ${item.command}`);
  if (item.steered) metaBits.push('插话');
  else if (item.mode === 'steer' && !item.queued) metaBits.push('引导');
  if (item.queued) metaBits.push('排队中');
  else if (item.queueRestored) metaBits.push('已退回输入框');
  else if (item.queueCancelled) metaBits.push('已取消排队');
  else if (item.queueFailed) metaBits.push('排队发送失败');
  if (item.provider) metaBits.push(item.provider);
  if (item.contextInjected) metaBits.push('已注入界面上下文');
  else if (item.linkedContext) metaBits.push('附带界面上下文（未注入）');
  if (metaBits.length) {
    node.appendChild(makeEl(doc, 'div', 'agent-panel-meta agent-panel-msg-meta', metaBits.join(' · ')));
  }
  const attachments = normalizeAttachmentMeta(item.attachments);
  if (attachments.length) {
    /* b-1383：非图片附件保持纯文本行（不可点）；图片附件渲染为可左键预览的按钮。 */
    const textAttachments = attachments.filter((entry) => !isImageAttachment(entry));
    const imageAttachments = attachments.filter((entry) => isImageAttachment(entry));
    if (textAttachments.length) {
      const line = makeEl(doc, 'div', 'agent-panel-msg-attachments', `附件：${textAttachments.map((entry) => entry.name).join('、')}`);
      line.dataset.apMsgAttachments = '';
      node.appendChild(line);
    }
    if (imageAttachments.length) {
      const row = makeEl(doc, 'div', 'agent-panel-msg-attachments agent-panel-msg-attachments-images');
      row.dataset.apMsgAttachmentsImages = '';
      imageAttachments.forEach((entry) => {
        const button = makeEl(doc, 'button', 'agent-panel-msg-attachment agent-panel-msg-attachment-image');
        button.type = 'button';
        button.dataset.apAttachmentPreview = String(entry.id || '');
        button.dataset.apAttachmentName = String(entry.name || '');
        button.dataset.apAttachmentMime = String(entry.mime || '');
        button.setAttribute('title', `点击预览图片：${entry.name}`);
        button.setAttribute('aria-label', `预览图片：${entry.name}`);
        button.appendChild(makeEl(doc, 'span', 'agent-panel-msg-attachment-name', entry.name));
        row.appendChild(button);
      });
      node.appendChild(row);
    }
  }
  if (item.linkedContext && typeof item.linkedContext === 'object') {
    const details = makeEl(doc, 'details', 'agent-panel-linked-context');
    details.appendChild(makeEl(doc, 'summary', 'agent-panel-linked-context-head', '界面上下文（结构化）'));
    let dumped = '';
    try {
      dumped = JSON.stringify(item.linkedContext, null, 2);
    } catch (_) {
      dumped = '';
    }
    details.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', dumped));
    node.appendChild(details);
  }
  return node;
}

function renderAssistantNode(doc, item) {
  const node = makeEl(doc, 'div', 'agent-panel-msg agent-panel-msg-assistant');
  const textEl = makeEl(doc, 'div', 'agent-panel-text');
  renderMarkdown(doc, textEl, item.text || '');
  node.appendChild(textEl);
  node.__apTextEl = textEl;
  return node;
}

function thinkingSummaryText(item) {
  const text = String((item && item.text) || '');
  const chars = Array.from(text).length;
  const base = item && item.channel === 'plan' ? '计划过程' : '思考过程';
  if (item && item.streaming === true) {
    const started = Number(item.startedAt) || 0;
    const seconds = started ? Math.max(0, Math.floor((Date.now() - started) / 1000)) : 0;
    const lead = item.channel === 'plan' ? '计划生成中…' : '思考中…';
    return `${lead} ${seconds}s · ${chars} 字`;
  }
  const durationMs = Number(item && item.durationMs) || 0;
  const dur = durationMs > 0 ? ` · ${Math.max(1, Math.round(durationMs / 1000))}s` : '';
  return `${base}${dur} · ${chars} 字`;
}

function renderThinkingNode(doc, item) {
  const details = makeEl(doc, 'details', 'agent-panel-thinking');
  details.dataset.apStreaming = item && item.streaming === true ? '1' : '0';
  const summary = makeEl(doc, 'summary', 'agent-panel-thinking-head', thinkingSummaryText(item));
  details.appendChild(summary);
  const body = makeEl(doc, 'div', 'agent-panel-thinking-body', item.text || '');
  details.appendChild(body);
  details.__apPre = body;
  details.__apSummary = summary;
  return details;
}

function renderPlanCard(doc, item) {
  const interactive = !item.readOnly;
  const card = makeEl(
    doc,
    'div',
    `agent-panel-card agent-panel-plan${interactive ? ' agent-panel-plan-request' : ' agent-panel-plan-readonly'}`,
  );
  card.dataset.apPlanCard = interactive ? (item.interactionId || '') : (item.itemId || '');
  card.dataset.apState = interactive ? (item.state || 'pending') : (item.final ? 'final' : 'streaming');
  const title = interactive
    ? `计划待批准：${item.toolName || 'ExitPlanMode'}${item.provider ? `（${item.provider}）` : ''}`
    : `计划（只读）${item.provider ? `（${item.provider}）` : ''}`;
  card.appendChild(makeEl(doc, 'div', 'agent-panel-card-title', title));
  if (interactive && item.planFilePath) {
    card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', `计划文件：${item.planFilePath}`));
  }
  if (interactive && item.summary) {
    card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', item.summary));
  }
  const bodyText = interactive ? (item.plan || '') : (item.text || '');
  if (bodyText) {
    const body = makeEl(doc, 'div', 'agent-panel-plan-body');
    renderMarkdown(doc, body, bodyText);
    card.appendChild(body);
  }
  if (interactive && item.inputText) {
    card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '输入 / 参数'));
    card.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.inputText));
  }
  if (interactive) {
    const pending = item.state === 'pending';
    const feedbackLabel = makeEl(doc, 'label', 'agent-panel-field', '反馈（可选）');
    const feedback = makeEl(doc, 'textarea', 'agent-panel-input agent-panel-textarea agent-panel-plan-feedback');
    feedback.rows = 2;
    feedback.dataset.apPlanFeedback = '';
    feedback.placeholder = '填写允许 / 拒绝 / 取消的说明（随回复提交）';
    feedback.value = item.feedbackDraft == null ? '' : String(item.feedbackDraft);
    if (!pending) feedback.disabled = true;
    feedbackLabel.appendChild(feedback);
    card.appendChild(feedbackLabel);
    const row = makeEl(doc, 'div', 'agent-panel-row agent-panel-plan-actions');
    planDecisionOptions(item.decisionOptions).forEach(({ decision, label }) => {
      const btn = makeEl(doc, 'button', 'agent-panel-btn', label);
      btn.type = 'button';
      btn.dataset.apApproval = decision;
      btn.dataset.apInteraction = item.interactionId || '';
      btn.dataset.apPlan = '1';
      if (!pending) btn.disabled = true;
      if (decision === 'allow') btn.classList.add('agent-panel-btn-primary');
      if (decision === 'deny' || decision === 'cancel') btn.classList.add('agent-panel-btn-danger');
      row.appendChild(btn);
    });
    card.appendChild(row);
    if (item.state === 'resolving') {
      card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '状态：提交中…'));
    } else if (!pending) {
      const bits = [`状态：${item.resolvedDecision || '已处理'}`];
      if (item.feedback) bits.push(`反馈：${item.feedback}`);
      card.appendChild(makeEl(doc, 'div', 'agent-panel-meta', bits.join(' · ')));
    }
  }
  return card;
}

function renderCompactNode(doc, item) {
  const bits = ['上下文已压缩'];
  if (item.trigger) bits.push(`（${item.trigger}）`);
  if (typeof item.preTokens === 'number' && typeof item.postTokens === 'number') {
    bits.push(` · ${item.preTokens} → ${item.postTokens} tokens`);
  } else if (typeof item.postTokens === 'number') {
    bits.push(` · ${item.postTokens} tokens`);
  }
  if (typeof item.durationMs === 'number') bits.push(` · ${item.durationMs}ms`);
  const node = makeEl(doc, 'div', 'agent-panel-compact', bits.join(''));
  if (item.text) node.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.text));
  return node;
}

function renderCompactFailedNode(doc, item) {
  const prefix = item.code ? `[${item.code}] ` : '';
  const node = makeEl(doc, 'div', 'agent-panel-error', `${prefix}${item.message || '压缩上下文失败'}`);
  node.setAttribute('role', 'alert');
  return node;
}

/* E4 F07：被中断回合的输出折叠纯函数。
 * 边界：user / notice / omitted；遇到 kind='turn' 且 interrupted 时，把它之前自上个
 * 边界以来的可折叠输出（assistant/thinking/tool/approval/question/plan/compact/
 * compact_failed/error）收进同一个 interrupted-fold；连续 interrupted 标记合并；
 * 没有可折叠输出时保留单行 turn 项（渲染为「已中断」）。旧历史无 interrupted 标记不折叠。 */
const INTERRUPT_FOLD_OUTPUT_KINDS = new Set([
  'assistant', 'thinking', 'tool', 'approval', 'question', 'plan',
  'compact', 'compact_failed', 'error',
]);

export function computeInterruptedRenderItems(items) {
  const list = Array.isArray(items) ? items.filter((item) => item && item.kind) : [];
  const out = [];
  let pending = [];
  let fold = null;
  let lastSingleMarker = false;
  const closeFold = () => {
    if (!fold) return;
    fold.count = fold.items.length;
    out.push(fold);
    fold = null;
  };
  const flushPending = () => {
    if (!pending.length) return;
    out.push(...pending);
    pending = [];
  };
  list.forEach((item) => {
    const interrupted = item.kind === 'turn'
      && (item.interrupted === true || item.status === 'interrupted');
    if (interrupted) {
      if (pending.length || fold) {
        if (!fold) {
          fold = {
            kind: 'interrupted-fold',
            key: `fold:${item.key}`,
            turnKey: item.key,
            items: [],
            count: 0,
          };
        }
        if (pending.length) {
          fold.items.push(...pending);
          pending = [];
        }
        lastSingleMarker = false;
      } else if (!lastSingleMarker) {
        out.push(item);
        lastSingleMarker = true;
      }
      return;
    }
    if (item.kind === 'user' || item.kind === 'notice' || item.kind === 'omitted') {
      flushPending();
      closeFold();
      out.push(item);
      lastSingleMarker = false;
      return;
    }
    if (INTERRUPT_FOLD_OUTPUT_KINDS.has(item.kind)) {
      if (fold) {
        fold.items.push(item);
      } else {
        pending.push(item);
      }
      lastSingleMarker = false;
      return;
    }
    flushPending();
    closeFold();
    out.push(item);
    lastSingleMarker = false;
  });
  flushPending();
  closeFold();
  return out;
}

function renderItemNode(doc, item, drafts, draftStore, options) {
  if (!item || !item.kind) return null;
  const useAskDock = Boolean(options && options.useAskDock);
  let node = null;
  if (item.kind === 'user') {
    node = renderUserNode(doc, item);
  } else if (item.kind === 'assistant') {
    node = renderAssistantNode(doc, item);
  } else if (item.kind === 'thinking') {
    node = renderThinkingNode(doc, item);
  } else if (item.kind === 'tool') {
    node = isTodoTool(item.name) && Array.isArray(item.todos)
      ? renderTodoCard(doc, item)
      : renderToolCard(doc, item);
  } else if (item.kind === 'approval') {
    node = renderApprovalCard(doc, item);
  } else if (item.kind === 'question') {
    if (useAskDock && (item.state === 'pending' || item.state === 'resolving')) {
      /* b-1380：待回答/提交中的 Ask 卡片固定渲染在输入框上方的 dock；消息流只留占位。 */
      node = makeEl(doc, 'div', 'agent-panel-question-placeholder agent-panel-meta', '问题等待回答中，请在输入框上方作答。');
      node.dataset.apQuestionPlaceholder = '';
    } else {
      const itemDraft = item.draft && typeof item.draft === 'object' && Object.keys(item.draft).length
        ? item.draft
        : null;
      const storedDraft = item.interactionId && draftStore ? draftStore[item.interactionId] : null;
      if (itemDraft && draftStore && item.interactionId && !storedDraft) {
        draftStore[item.interactionId] = itemDraft;
      }
      node = renderQuestionCard(doc, item, itemDraft || storedDraft || drafts || {});
    }
  } else if (item.kind === 'plan') {
    node = renderPlanCard(doc, item);
  } else if (item.kind === 'compact') {
    node = renderCompactNode(doc, item);
  } else if (item.kind === 'compact_failed') {
    node = renderCompactFailedNode(doc, item);
  } else if (item.kind === 'interrupted-fold') {
    /* E4 F07：被中断回合折叠卡——默认收起，header 仅『已中断』，无输入提示/占位/额外按钮。 */
    const fold = makeEl(doc, 'details', 'agent-panel-turn-fold');
    fold.dataset.apTurnFold = String(item.turnKey || item.key || '');
    fold.appendChild(makeEl(doc, 'summary', 'agent-panel-turn-fold-head', '已中断'));
    const body = makeEl(doc, 'div', 'agent-panel-turn-fold-body');
    (Array.isArray(item.items) ? item.items : []).forEach((child) => {
      const childNode = renderItemNode(doc, child, drafts, draftStore, { useAskDock: false });
      if (childNode) body.appendChild(childNode);
    });
    fold.appendChild(body);
    node = fold;
  } else if (item.kind === 'turn') {
    const interrupted = item.interrupted === true || item.status === 'interrupted';
    const cls = interrupted
      ? 'agent-panel-turn agent-panel-turn-interrupted'
      : (item.isError ? 'agent-panel-turn agent-panel-turn-error' : 'agent-panel-turn');
    const label = interrupted
      ? '已中断'
      : (item.isError
        ? `回合结束（出错${item.status ? `：${item.status}` : ''}）`
        : '回合完成');
    node = makeEl(doc, 'div', cls, label);
    if (item.isError && !interrupted && item.result) {
      node.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.result));
    }
  } else if (item.kind === 'error') {
    node = makeEl(doc, 'div', 'agent-panel-error', `[${item.code || 'ERROR'}] ${item.message || '未知错误'}`);
    node.setAttribute('role', 'alert');
  } else if (item.kind === 'notice') {
    node = makeEl(doc, 'div', 'agent-panel-notice-line', item.text || '');
  } else if (item.kind === 'omitted') {
    node = makeEl(doc, 'div', 'agent-panel-history-omitted', item.text || `省略 ${item.count || 0} 条消息`);
    node.setAttribute('data-ap-history-omitted', String(item.count || 0));
    node.setAttribute('role', 'separator');
  }
  if (node && item.key) node.dataset.apItem = item.key;
  return node;
}

function itemSignature(item) {
  if (!item || !item.kind) return '';
  switch (item.kind) {
    case 'user':
      return JSON.stringify([
        'user', item.text || '', item.provider || '', item.command || '', item.mode || '',
        item.queued ? 1 : 0, item.queueId || '', item.steered ? 1 : 0,
        item.queueCancelled ? 1 : 0, item.queueFailed ? 1 : 0,
        item.queueRestored ? 1 : 0,
        item.contextInjected ? 1 : 0,
        item.linkedContext && typeof item.linkedContext === 'object' ? item.linkedContext : null,
        normalizeAttachmentMeta(item.attachments).map((entry) => [entry.id, entry.name, entry.kind, entry.mime]),
      ]);
    case 'assistant':
      return JSON.stringify(['assistant', item.text || '']);
    case 'thinking':
      return JSON.stringify([
        'thinking', item.text || '', item.channel || '',
        item.streaming ? 1 : 0, item.final ? 1 : 0,
        item.startedAt || 0, item.durationMs || 0,
      ]);
    case 'tool':
      return JSON.stringify([
        'tool', item.toolId || '', item.name || '', item.status || '',
        item.inputText || '', item.output || '', item.isError ? 1 : 0,
        Array.isArray(item.todos) ? item.todos : null,
      ]);
    case 'approval':
      return JSON.stringify([
        'approval', item.interactionId || '', item.state || '', item.resolvedDecision || '',
      ]);
    case 'question':
      return JSON.stringify([
        'question', item.interactionId || '', item.state || '', item.questions || [],
        item.resolvedDecision || '',
      ]);
    case 'plan':
      return JSON.stringify([
        'plan', item.readOnly ? 1 : 0, item.interactionId || '', item.itemId || '',
        item.state || '', item.resolvedDecision || '', item.plan || '', item.text || '',
        item.final ? 1 : 0, item.feedback || '', item.message || '', item.reason || '',
      ]);
    case 'compact':
      return JSON.stringify([
        'compact', item.provider || '', item.trigger || '', item.preTokens,
        item.postTokens, item.durationMs, item.text || '',
      ]);
    case 'compact_failed':
      return JSON.stringify(['compact_failed', item.provider || '', item.code || '', item.message || '']);
    case 'turn':
      return JSON.stringify([
        'turn', item.isError ? 1 : 0, item.status || '', item.result || '',
        item.interrupted ? 1 : 0,
      ]);
    case 'interrupted-fold':
      return JSON.stringify([
        'interrupted-fold', item.turnKey || item.key || '',
        (Array.isArray(item.items) ? item.items : []).map((child) => itemSignature(child)),
      ]);
    case 'error':
      return JSON.stringify(['error', item.code || '', item.message || '']);
    case 'notice':
      return JSON.stringify(['notice', item.text || '']);
    case 'omitted':
      return JSON.stringify(['omitted', item.count || 0, item.text || '']);
    default:
      return JSON.stringify([item.kind, item.key || '']);
  }
}

function isOpenDetails(node) {
  if (!node || node.tagName !== 'DETAILS') return false;
  if (typeof node.open === 'boolean' && node.open) return true;
  const attrs = node.attributes || {};
  return Object.prototype.hasOwnProperty.call(attrs, 'open');
}

function setDetailsOpen(node, open) {
  if (!node || node.tagName !== 'DETAILS') return;
  node.open = Boolean(open);
  if (open) node.setAttribute('open', '');
}

function collectDetailsOpen(node) {
  const states = [];
  walkNodes(node, (entry) => {
    if (entry && entry.tagName === 'DETAILS') states.push(isOpenDetails(entry));
  });
  return states;
}

function applyDetailsOpen(node, states) {
  if (!Array.isArray(states) || !states.length) return;
  let index = 0;
  walkNodes(node, (entry) => {
    if (entry && entry.tagName === 'DETAILS') {
      setDetailsOpen(entry, states[index]);
      index += 1;
    }
  });
}

function replaceNode(container, oldNode, newNode) {
  if (!container || !oldNode || !newNode) return;
  if (typeof container.replaceChild === 'function') {
    container.replaceChild(newNode, oldNode);
    return;
  }
  const children = Array.isArray(container.children) ? container.children : null;
  const position = children ? children.indexOf(oldNode) : -1;
  if (position >= 0) {
    children.splice(position, 1, newNode);
    return;
  }
  container.removeChild(oldNode);
  container.appendChild(newNode);
}

function restoreScroll(container, saved) {
  if (!saved || typeof container.scrollTop !== 'number') return;
  if (saved.atBottom) {
    container.scrollTop = typeof container.scrollHeight === 'number'
      ? container.scrollHeight : saved.scrollTop;
    return;
  }
  if (saved.anchor && saved.anchor.key && typeof container.querySelector === 'function') {
    const safeKey = String(saved.anchor.key).replace(/["\\]/g, '\\$&');
    const node = container.querySelector(`[data-ap-item="${safeKey}"]`);
    if (node && typeof node.offsetTop === 'number') {
      container.scrollTop = Math.max(0, node.offsetTop - saved.anchor.offset);
      return;
    }
  }
  container.scrollTop = saved.scrollTop;
}

function captureScroll(container) {
  if (!container || typeof container.scrollTop !== 'number') return null;
  const scrollTop = container.scrollTop;
  const scrollHeight = typeof container.scrollHeight === 'number' ? container.scrollHeight : 0;
  const clientHeight = typeof container.clientHeight === 'number' ? container.clientHeight : 0;
  let anchor = null;
  const children = container.children || container.childNodes || [];
  for (let i = 0; i < children.length; i += 1) {
    const node = children[i];
    if (!node || typeof node.offsetTop !== 'number') continue;
    const height = typeof node.offsetHeight === 'number' ? node.offsetHeight : 0;
    if (node.offsetTop + height > scrollTop + 1) {
      const key = node.dataset && node.dataset.apItem ? String(node.dataset.apItem) : '';
      if (key) anchor = { key, offset: node.offsetTop - scrollTop };
      break;
    }
  }
  return {
    scrollTop,
    atBottom: scrollHeight - scrollTop - clientHeight <= 4,
    anchor,
  };
}

/** b-1351：渲染前把被裁剪省略段插入为可见分隔条目（不占 turn.items 名额，重建时 key 稳定）。 */
function renderItemsWithOmissions(turn, items) {
  const segments = Array.isArray(turn && turn.omittedSegments) ? turn.omittedSegments : [];
  if (!segments.length) return items;
  const keys = new Set(items.map((item) => item.key));
  const byAfter = new Map();
  const front = [];
  segments.forEach((seg) => {
    if (!seg) return;
    const count = Number(seg.count) || 0;
    if (count <= 0) return;
    const marker = {
      key: `omitted:${seg.afterKey || 'front'}:${seg.beforeKey || ''}`,
      kind: 'omitted',
      count,
      text: `省略 ${count} 条消息（已折叠，可经对话目录重新定位）`,
    };
    if (seg.afterKey) {
      if (!keys.has(seg.afterKey)) return;
      if (!byAfter.has(seg.afterKey)) byAfter.set(seg.afterKey, []);
      byAfter.get(seg.afterKey).push(marker);
    } else {
      if (!seg.beforeKey || !keys.has(seg.beforeKey)) return;
      front.push(marker);
    }
  });
  if (!front.length && !byAfter.size) return items;
  const out = front.slice();
  items.forEach((item) => {
    out.push(item);
    const markers = byAfter.get(item.key);
    if (markers && markers.length) out.push(...markers);
  });
  return out;
}

function isStickyUserNode(node) {
  return Boolean(node && node.dataset && node.dataset.apStickyUser !== undefined);
}

/** 清空消息容器但保留顶部 sticky user 条（b-1380）。 */
function clearChildrenKeepingSticky(node) {
  if (!node) return;
  const keep = isStickyUserNode(node.firstChild) ? node.firstChild : null;
  while (node.firstChild) node.removeChild(node.firstChild);
  if (keep) node.appendChild(keep);
}

/** 渲染/增量更新回合条目：文本 delta 原地更新、保留 <details> 展开与滚动位置。 */
export function renderEventItems(container, turn, doc, drafts) {
  if (!container || typeof doc === 'undefined' || !doc.createElement) return;
  /* b-1652：排队中/已取消/已退回/发送失败的队列条目只在队列条/输入框，不进对话渲染（仍保留在 turn.items）。 */
  const rawItems = (Array.isArray(turn && turn.items) ? turn.items : []).filter((item) => (
    item && item.kind && !isHiddenQueueItem(item)
  ));
  const items = computeInterruptedRenderItems(renderItemsWithOmissions(turn, rawItems));
  const draftStore = drafts && typeof drafts === 'object' ? drafts : null;
  if (draftStore) {
    const flat = [];
    items.forEach((item) => {
      if (item.kind === 'interrupted-fold') flat.push(...(Array.isArray(item.items) ? item.items : []));
      else flat.push(item);
    });
    flat.forEach((item) => {
      if (item.kind === 'question' && item.state === 'resolved'
        && item.interactionId && draftStore[item.interactionId] !== undefined) {
        delete draftStore[item.interactionId];
      }
    });
  }
  syncQuestionDraftsFromDom(container, items, draftStore);
  if (!items.length) {
    container.__apRenderCache = [];
    clearChildrenKeepingSticky(container);
    container.appendChild(makeEl(doc, 'div', 'agent-panel-empty', '还没有消息。点 ＋ 新建会话开始提问；之前聊过的会话可在 ☰ 历史会话里恢复。'));
    return;
  }
  const previous = Array.isArray(container.__apRenderCache) ? container.__apRenderCache : null;
  const rebuild = () => {
    const scroll = captureScroll(container);
    const oldEntries = Array.isArray(container.__apRenderCache) ? container.__apRenderCache : [];
    const persistedByKey = new Map();
    oldEntries.forEach((entry) => {
      if (entry && entry.key && entry.node) {
        persistedByKey.set(entry.key, collectDetailsOpen(entry.node));
      }
    });
    clearChildrenKeepingSticky(container);
    const nextEntries = items.map((item) => {
      const node = renderItemNode(doc, item, null, draftStore, { useAskDock: true });
      const persisted = persistedByKey.get(item.key);
      if (node && persisted) applyDetailsOpen(node, persisted);
      if (node) container.appendChild(node);
      return { key: item.key, kind: item.kind, item, node, sig: itemSignature(item) };
    }).filter((entry) => entry.node);
    container.__apRenderCache = nextEntries;
    restoreScroll(container, scroll);
  };
  if (!previous) {
    rebuild();
    return;
  }
  const newKeys = items.map((item) => item.key);
  const prevKeys = previous.map((entry) => entry.key);
  let mode = 'rebuild';
  if (newKeys.length === prevKeys.length && newKeys.every((key, i) => key === prevKeys[i])) {
    mode = 'same';
  } else if (prevKeys.length && newKeys.length > prevKeys.length
    && prevKeys.every((key, i) => key === newKeys[i])) {
    mode = 'append';
  } else if (prevKeys.length && newKeys.length > 0 && newKeys.length < prevKeys.length
    && prevKeys.slice(prevKeys.length - newKeys.length).every((key, i) => key === newKeys[i])) {
    mode = 'drop-front';
  }
  if (mode === 'rebuild') {
    rebuild();
    return;
  }
  const scroll = captureScroll(container);
  const prevByKey = new Map(previous.map((entry) => [entry.key, entry]));
  const nextEntries = [];
  if (mode === 'drop-front') {
    const dropCount = prevKeys.length - newKeys.length;
    for (let i = 0; i < dropCount; i += 1) {
      const entry = previous[i];
      if (entry && entry.node) container.removeChild(entry.node);
    }
  }
  let changed = false;
  items.forEach((item) => {
    const sig = itemSignature(item);
    const existing = prevByKey.get(item.key);
    if (!existing) {
      const node = renderItemNode(doc, item, null, draftStore, { useAskDock: true });
      if (node) container.appendChild(node);
      nextEntries.push({ key: item.key, kind: item.kind, item, node, sig });
      changed = true;
      return;
    }
    if (existing.kind === item.kind && existing.sig === sig) {
      nextEntries.push(existing);
      return;
    }
    if (existing.kind === 'assistant' && item.kind === 'assistant' && existing.node) {
      renderMarkdown(doc, existing.node.__apTextEl || existing.node, item.text || '');
      existing.sig = sig;
      existing.item = item;
      nextEntries.push(existing);
      return;
    }
    if (existing.kind === 'thinking' && item.kind === 'thinking' && existing.node) {
      const pre = existing.node.__apPre;
      if (pre) {
        pre.textContent = item.text || '';
        if (typeof pre.scrollHeight === 'number') pre.scrollTop = pre.scrollHeight;
      }
      const summary = existing.node.__apSummary;
      if (summary) summary.textContent = thinkingSummaryText(item);
      if (existing.node.dataset) {
        existing.node.dataset.apStreaming = item.streaming === true ? '1' : '0';
      }
      existing.sig = sig;
      existing.item = item;
      nextEntries.push(existing);
      return;
    }
    const openStates = collectDetailsOpen(existing.node);
    const node = renderItemNode(doc, item, null, draftStore, { useAskDock: true });
    if (node) {
      applyDetailsOpen(node, openStates);
      if (existing.node) replaceNode(container, existing.node, node);
      else container.appendChild(node);
    }
    nextEntries.push({ key: item.key, kind: item.kind, item, node, sig });
    changed = true;
  });
  container.__apRenderCache = nextEntries;
  if (changed || mode === 'drop-front') restoreScroll(container, scroll);
}


/**
 * b-1380：Ask 卡片固定 dock（输入框上方）。只渲染 pending / resolving 的 question，
 * 消息流里对应位置只留占位提示；复用 renderQuestionCard 与同一 ui.questionDrafts 草稿。
 * 返回当前待回答问题数；容器在无待回答项时 hidden。
 */
export function renderAskDock(container, turn, doc, drafts, options) {
  if (!container || !doc || typeof doc.createElement !== 'function') return 0;
  const items = (Array.isArray(turn && turn.items) ? turn.items : [])
    .filter((item) => item && item.kind === 'question'
      && (item.state === 'pending' || item.state === 'resolving'));
  const draftStore = drafts && typeof drafts === 'object' ? drafts : null;
  syncQuestionDraftsFromDom(container, items, draftStore);
  const collapsed = Boolean(options && options.collapsed);
  if (!items.length) {
    clearChildren(container);
    container.__apAskCache = null;
    container.__apAskSig = '';
    container.hidden = true;
    return 0;
  }
  container.hidden = false;
  const sig = JSON.stringify(items.map((item) => [
    item.key || item.interactionId || '', String(item.state || ''), item.questions || [],
  ]));
  if (container.__apAskSig !== sig || !container.__apAskCache) {
    clearChildren(container);
    const head = makeEl(doc, 'button', 'agent-panel-chat-ask-toggle');
    head.type = 'button';
    head.dataset.apAction = 'toggle-ask-dock';
    head.dataset.apAskToggle = '';
    const arrow = makeEl(doc, 'span', 'agent-panel-chat-ask-arrow', '');
    arrow.dataset.apAskArrow = '';
    const title = makeEl(doc, 'span', 'agent-panel-chat-ask-title', '');
    title.dataset.apAskTitle = '';
    head.appendChild(arrow);
    head.appendChild(title);
    const list = makeEl(doc, 'div', 'agent-panel-chat-ask-list');
    list.dataset.apAskList = '';
    container.appendChild(head);
    container.appendChild(list);
    container.__apAskCache = { head, arrow, title, list };
    container.__apAskSig = sig;
    items.forEach((item) => {
      const itemDraft = item.draft && typeof item.draft === 'object' && Object.keys(item.draft).length
        ? item.draft
        : null;
      const storedDraft = item.interactionId && draftStore ? draftStore[item.interactionId] : null;
      if (itemDraft && draftStore && item.interactionId && !storedDraft) {
        draftStore[item.interactionId] = itemDraft;
      }
      list.appendChild(renderQuestionCard(doc, item, itemDraft || storedDraft || {}));
    });
  }
  const cache = container.__apAskCache;
  if (cache) {
    const countText = `Questions · ${items.length} 个待回答`;
    cache.title.textContent = countText;
    cache.arrow.textContent = collapsed ? '▸' : '▾';
    cache.head.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    cache.head.setAttribute('aria-label', collapsed ? `展开问题（${countText}）` : `收起问题（${countText}）`);
    cache.head.setAttribute('title', collapsed ? '展开问题' : '收起问题');
    cache.list.hidden = collapsed;
  }
  return items.length;
}
