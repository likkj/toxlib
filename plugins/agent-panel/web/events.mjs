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

import { approvalDecisionOptions, buildQuestionAnswers, planDecisionOptions, questionKey } from './shared.mjs';

export const MAX_TURN_ITEMS = 300;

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
  turn.items.push(item);
  truncateItems(turn);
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
      };
    case 'queue_updated':
      return {
        kind: 'queue_updated',
        state: String(ev.state || ''),
        queueId: String(ev.queueId || ''),
        queueIds: Array.isArray(ev.queueIds) ? ev.queueIds.map(String) : [],
        queueLength: Number.isFinite(ev.queueLength) ? ev.queueLength : 0,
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

export function applyNormalizedEvent(turn, event) {
  const ev = event && typeof event === 'object' ? event : {};
  const type = String(ev.type || '');
  if (!type) return { kind: 'ignored', item: null };
  recordEventSeq(turn, ev);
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
      text: String(ev.text == null ? '' : ev.text),
      provider: String(ev.provider || ''),
      command: String(ev.command || ''),
      mode: String(ev.mode || ''),
      queued: Boolean(ev.queued),
      queueId: String(ev.queueId || ''),
      steered: Boolean(ev.steered),
      linkedContext: ev.linkedContext && typeof ev.linkedContext === 'object' ? ev.linkedContext : null,
      contextInjected: Boolean(ev.contextInjected),
    };
    pushTurnItem(turn, item);
    return { kind: 'user_message', item };
  }
  if (type === 'queue_updated') {
    const state = String(ev.state || '');
    const ids = new Set(
      (Array.isArray(ev.queueIds) ? ev.queueIds : []).map((id) => String(id || '')).filter(Boolean),
    );
    if (ev.queueId) ids.add(String(ev.queueId));
    let updated = null;
    turn.items.forEach((item) => {
      if (!item || item.kind !== 'user' || !item.queueId || !ids.has(String(item.queueId))) return;
      updated = item;
      if (state === 'started') {
        item.queued = false;
        item.steered = false;
      } else if (state === 'failed') {
        item.queued = false;
        item.queueFailed = true;
      } else if (state === 'cleared') {
        item.queued = false;
        item.queueCancelled = true;
      }
    });
    return { kind: 'queue_updated', item: updated };
  }
  if (type === 'text_delta') {
    const text = String(ev.text == null ? '' : ev.text);
    if (!text) return { kind: 'assistant_text', item: null };
    const last = turn.items[turn.items.length - 1];
    if (last && last.kind === 'assistant') {
      last.text += text;
      return { kind: 'assistant_text', item: last };
    }
    const item = { key: nextKey(turn), kind: 'assistant', text };
    pushTurnItem(turn, item);
    return { kind: 'assistant_text', item };
  }
  if (type === 'thinking_delta') {
    const text = String(ev.text == null ? '' : ev.text);
    if (!text) return { kind: 'thinking', item: null };
    const last = turn.items[turn.items.length - 1];
    if (last && last.kind === 'thinking') {
      last.text += text;
      return { kind: 'thinking', item: last };
    }
    const item = {
      key: nextKey(turn),
      kind: 'thinking',
      text,
      channel: String(ev.channel || ''),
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
        inputText: stringifyValue(ev.input),
        output: '',
      };
      pushTurnItem(turn, item);
    } else {
      item.name = name || item.name;
      if (ev.input && Object.keys(ev.input).length) item.inputText = stringifyValue(ev.input);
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
    if (ev.partial) item.inputText = (item.inputText || '') + text;
    else if (!item.inputText || item.inputText !== text) item.inputText = text;
    if (ev.channel === 'output' || ev.channel === 'patch') {
      item.output = ev.partial ? (item.output || '') + text : text;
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
      if (!item.resolvedDecision) item.resolvedDecision = type === 'approval_resolved' ? '已处理' : '已回答';
      if (type === 'question_resolved') delete item.draft;
    }
    return { kind: 'interaction_resolved', item };
  }
  if (type === 'turn_completed') {
    const item = {
      key: nextKey(turn),
      kind: 'turn',
      isError: Boolean(ev.isError),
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
 * SSE snapshot：重置回合（recentEvents 回放 + pendingInteractions 补齐）。
 * snapshot 形状：{type:'snapshot', session, pendingInteractions, recentEvents}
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

/** 把 GET history 的更早事件（seq 正序）转换成条目并前置到回合（只显示，不恢复待交互）。 */
export function prependHistoryEvents(turn, events) {
  const list = Array.isArray(events) ? events : [];
  if (!list.length) return 0;
  const temp = createTurnState();
  list.forEach((event) => applyNormalizedEvent(temp, event));
  const added = [];
  temp.items.forEach((item) => {
    if (!item || !item.kind) return;
    const copy = { ...item, key: nextKey(turn), fromHistory: true };
    if (copy.kind === 'approval' || copy.kind === 'question' || copy.kind === 'plan') {
      if (copy.state === 'pending') {
        copy.state = 'resolved';
        copy.resolvedDecision = '历史记录';
      }
    }
    added.push(copy);
  });
  list.forEach((event) => recordEventSeq(turn, event));
  if (!added.length) return 0;
  // b-1290 F2：前置的是更早事件，数组头部最旧；超过 MAX_TURN_ITEMS 时截掉尾部最新项，
  // 避免新加载的旧事件被 truncateItems（保留末尾）整批丢弃。返回实际保留的新加载条数。
  const combined = added.concat(turn.items);
  const kept = combined.length > MAX_TURN_ITEMS ? combined.slice(0, MAX_TURN_ITEMS) : combined;
  turn.items = kept;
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

export function questionAnswersFromForm(form, questions) {
  return buildQuestionAnswers(questions, collectQuestionValues(form, questions));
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
  if (status === 'running') details.setAttribute('open', '');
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
    row.appendChild(submit);
    form.appendChild(row);
  } else if (item.state === 'resolving') {
    form.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '状态：提交中…'));
  } else {
    form.appendChild(makeEl(doc, 'div', 'agent-panel-meta', '状态：已回答'));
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
      container.appendChild(table);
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
  else if (item.mode === 'steer' && !item.queued) metaBits.push('steer');
  if (item.queued) metaBits.push('排队中');
  else if (item.queueCancelled) metaBits.push('已取消排队');
  else if (item.queueFailed) metaBits.push('排队发送失败');
  if (item.provider) metaBits.push(item.provider);
  if (item.contextInjected) metaBits.push('已注入界面上下文');
  else if (item.linkedContext) metaBits.push('附带界面上下文（未注入）');
  if (metaBits.length) {
    node.appendChild(makeEl(doc, 'div', 'agent-panel-meta agent-panel-msg-meta', metaBits.join(' · ')));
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

function renderThinkingNode(doc, item) {
  const details = makeEl(doc, 'details', 'agent-panel-thinking');
  const summaryText = item.channel === 'plan' ? '计划过程（点击展开）' : '思考过程（点击展开）';
  details.appendChild(makeEl(doc, 'summary', 'agent-panel-thinking-head', summaryText));
  const body = makeEl(doc, 'div', 'agent-panel-thinking-body', item.text || '');
  details.appendChild(body);
  details.__apPre = body;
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

function renderItemNode(doc, item, drafts, draftStore) {
  if (!item || !item.kind) return null;
  let node = null;
  if (item.kind === 'user') {
    node = renderUserNode(doc, item);
  } else if (item.kind === 'assistant') {
    node = renderAssistantNode(doc, item);
  } else if (item.kind === 'thinking') {
    node = renderThinkingNode(doc, item);
  } else if (item.kind === 'tool') {
    node = renderToolCard(doc, item);
  } else if (item.kind === 'approval') {
    node = renderApprovalCard(doc, item);
  } else if (item.kind === 'question') {
    const itemDraft = item.draft && typeof item.draft === 'object' && Object.keys(item.draft).length
      ? item.draft
      : null;
    const storedDraft = item.interactionId && draftStore ? draftStore[item.interactionId] : null;
    if (itemDraft && draftStore && item.interactionId && !storedDraft) {
      draftStore[item.interactionId] = itemDraft;
    }
    node = renderQuestionCard(doc, item, itemDraft || storedDraft || drafts || {});
  } else if (item.kind === 'plan') {
    node = renderPlanCard(doc, item);
  } else if (item.kind === 'compact') {
    node = renderCompactNode(doc, item);
  } else if (item.kind === 'compact_failed') {
    node = renderCompactFailedNode(doc, item);
  } else if (item.kind === 'turn') {
    const cls = item.isError ? 'agent-panel-turn agent-panel-turn-error' : 'agent-panel-turn';
    const label = item.isError
      ? `回合结束（出错${item.status ? `：${item.status}` : ''}）`
      : '回合完成';
    node = makeEl(doc, 'div', cls, label);
    if (item.isError && item.result) {
      node.appendChild(makeEl(doc, 'pre', 'agent-panel-pre', item.result));
    }
  } else if (item.kind === 'error') {
    node = makeEl(doc, 'div', 'agent-panel-error', `[${item.code || 'ERROR'}] ${item.message || '未知错误'}`);
    node.setAttribute('role', 'alert');
  } else if (item.kind === 'notice') {
    node = makeEl(doc, 'div', 'agent-panel-notice-line', item.text || '');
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
        item.contextInjected ? 1 : 0,
        item.linkedContext && typeof item.linkedContext === 'object' ? item.linkedContext : null,
      ]);
    case 'assistant':
      return JSON.stringify(['assistant', item.text || '']);
    case 'thinking':
      return JSON.stringify(['thinking', item.text || '', item.channel || '']);
    case 'tool':
      return JSON.stringify([
        'tool', item.toolId || '', item.name || '', item.status || '',
        item.inputText || '', item.output || '', item.isError ? 1 : 0,
      ]);
    case 'approval':
      return JSON.stringify([
        'approval', item.interactionId || '', item.state || '', item.resolvedDecision || '',
      ]);
    case 'question':
      return JSON.stringify([
        'question', item.interactionId || '', item.state || '', item.questions || [],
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
      return JSON.stringify(['turn', item.isError ? 1 : 0, item.status || '', item.result || '']);
    case 'error':
      return JSON.stringify(['error', item.code || '', item.message || '']);
    case 'notice':
      return JSON.stringify(['notice', item.text || '']);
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
  } else {
    container.scrollTop = saved.scrollTop;
  }
}

function captureScroll(container) {
  if (!container || typeof container.scrollTop !== 'number') return null;
  const scrollTop = container.scrollTop;
  const scrollHeight = typeof container.scrollHeight === 'number' ? container.scrollHeight : 0;
  const clientHeight = typeof container.clientHeight === 'number' ? container.clientHeight : 0;
  return {
    scrollTop,
    atBottom: scrollHeight - scrollTop - clientHeight <= 4,
  };
}

/** 渲染/增量更新回合条目：文本 delta 原地更新、保留 <details> 展开与滚动位置。 */
export function renderEventItems(container, turn, doc, drafts) {
  if (!container || typeof doc === 'undefined' || !doc.createElement) return;
  const items = (Array.isArray(turn && turn.items) ? turn.items : []).filter((item) => item && item.kind);
  const draftStore = drafts && typeof drafts === 'object' ? drafts : null;
  if (draftStore) {
    items.forEach((item) => {
      if (item.kind === 'question' && item.state === 'resolved'
        && item.interactionId && draftStore[item.interactionId] !== undefined) {
        delete draftStore[item.interactionId];
      }
    });
  }
  syncQuestionDraftsFromDom(container, items, draftStore);
  if (!items.length) {
    container.__apRenderCache = [];
    clearChildren(container);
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
    clearChildren(container);
    const nextEntries = items.map((item) => {
      const node = renderItemNode(doc, item, null, draftStore);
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
      const node = renderItemNode(doc, item, null, draftStore);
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
      if (pre) pre.textContent = item.text || '';
      existing.sig = sig;
      existing.item = item;
      nextEntries.push(existing);
      return;
    }
    const openStates = collectDetailsOpen(existing.node);
    const node = renderItemNode(doc, item, null, draftStore);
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

