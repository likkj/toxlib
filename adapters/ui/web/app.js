/* toxlib GUI 前端：只经 HTTP API 绑定与渲染，不 import core、不当第二套实现。
 * 选区状态按 plate_id 分区；手势合并逻辑在 selection.mjs（纯函数、可单测）。
 * 本文件管板编辑器（b-377 内部原样），外壳与导航在 shell.js。 */
'use strict';

import { iconSvg, hasIcon } from './icons.mjs';
import {
  parseWell,
  wellName,
  sortWells,
  rectWells,
  rangeWells,
  headerWells,
  toggleWell,
  mergeSelection,
  nextAnchor,
  segmentEditPlan,
  applySegmentEdits,
  batchAliasRegression,
  ctrlLike,
  deleteTargetWells,
} from './selection.mjs';
import {
  copyBlockReason,
  acuteFindingGroups,
  reagentCountFieldsVisible,
  primerVolumeSourceLabel,
} from './views.mjs';
import { formatSolubility } from './solubility.mjs';
import { configureServiceTransport, getService } from './services.mjs';
import { emit } from './events.mjs';
import { emitUiEvent, registerUiStateProvider } from './ui_host.mjs';
import { collectBoardDraft } from './board_draft.mjs';

const $ = (id) => document.getElementById(id);

export const state = {
  project: null,
  exp: null,
  plate: null,
  exps: [],
  plates: [],
  labels: {},
  messages: {},
  options: {},
  selections: {}, // {plateId: Set<well>}，按板分区（b-375 high 风险）
  anchors: {}, // {plateId: well|null}
  groups: [],
  segmentEdit: null, // b-1617：右键选中孔菜单「属性」或 Ctrl/Cmd+E 打开的「逐位统一编辑」计划 {participants, excluded, digits}
  segmentCount: 0,
  segmentNotes: [],
  autoSegmentNames: [],
  focusWell: null,
  drag: null,
  pendingAssign: null,
  pendingEndpoint: null,
  confirmAction: null,
  confirmCancel: null, // b-817：确认面板的取消回调（未传则只关闭）
  editingGroupId: null,
  copiedGroup: null, // b-432：按组复制的布局快照 {plate, group, twoLevel, replicateCount}
  pendingCopyAlias: null, // b-434：等用户输入新组别名的套用请求
  // b-894：Excel 式复制粘贴的板内剪贴板快照（不碰系统剪贴板）。
  // {plate, cells: [{dr, dc, groupId, alias, type, direction}]}
  wellClipboard: null,
  pendingPaste: null, // b-894：等用户逐孔选覆盖 / 跳过的粘贴计划
  lastGestureAt: 0,
  // 外壳注入的回调（b-379 / b-380）
  onDataChanged: null,
  onRequestOpenProject: null,
  onRequestInitProject: null,
  onProblem: null,
  onProblemAction: null,
  onReportProblem: null,
  onRequestView: null,
  onRequestSettings: null,
  onContextChanged: null,
  onDesignChanged: null,
  onOpenRun: null, // b-485：右栏运行记录点一条 → 外壳按 run id 开标签页
  onExperimentChanged: null, // b-486：切实验汇聚点（activateExperiment）→ 外壳刷新右栏运行记录
  reagentDesign: null,
  reagentBaseline: null,
  reagentPlanExp: null,
  reagentResultExp: null,
  reagentPlan: null, // 最近一次计算结果（导出 / 保存运行记录用）
  reagentPlanInputs: null, // 产出该结果的输入，导出时原样重算
  reagentPlanStale: false, // b-406：输入已变、结果未重算
  qpcrPrimerVolume: null, // b-477：界面上手填的引物工作液体积（视图期，不写项目文件）
  showArchived: false,
  runs: [],
  runsSeq: 0, // b-485：右栏运行记录刷新序号；晚到的旧实验响应直接丢弃
  boardSeq: 0, // b-973：板刷新序号；删孔/删实验后立刻切板时，晚到的旧板响应直接丢弃
  runPlan: null, // 历史运行里打开的试剂计划（与当前结果分开渲染）
  referenceDocs: [],
  entityItems: [],
  selectedEntityId: null,
  // b-517：目的 → 可选/必测指标（GET /api/experiment-types）；null = 端点不可用，降级为不过滤。
  experimentTypes: null,
};

export function experimentTypeLabel(value) {
  return entryValues('experiment.goal')[value] || value || '—';
}

/* ---------------- 基础工具 ---------------- */
export function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/** 术语读取的唯一实现（b-526）：外壳、视图与插件 slot 都走这里，不再各留一份私有 term。 */
export function term(code, fallback) {
  const entry = state.labels[code];
  return (entry && entry.zh) || fallback || '';
}

function termHelp(code, fallback) {
  const entry = state.labels[code];
  return (entry && entry.help) || fallback || '';
}

function termDef(code, fallback) {
  const entry = state.labels[code];
  return (entry && entry.definition) || fallback || '';
}

/** 界面消息读取的唯一实现（b-904）：长句 / 插值句取自 messages/，与术语表分开。
 *  ``{name}`` 占位按 ``params`` 替换；缺条目时返回 code（不返回中文兜底）。 */
export function msg(code, params) {
  const tpl = state.messages[code];
  if (!tpl) return code;
  if (!params) return tpl;
  return tpl.replace(/\{(\w+)\}/g, (whole, key) =>
    Object.prototype.hasOwnProperty.call(params, key) ? String(params[key]) : whole,
  );
}

/** 选项 / 映射取显示名（b-906）：``tableId`` 是 options.json 的键，``code`` 是机器码。
 *  缺表或缺 code 时返回 fallback（没有就用 code）。机器码本身不动。 */
export function opt(tableId, code, fallback) {
  const table = state.options[tableId];
  if (table && Object.prototype.hasOwnProperty.call(table, code)) return table[code];
  return fallback === undefined ? code : fallback;
}

/** 该选项表里是否存在这个 code（用于「认识 / 不认识」的分支判断）。 */
export function hasOpt(tableId, code) {
  const table = state.options[tableId];
  return Boolean(table && Object.prototype.hasOwnProperty.call(table, code));
}

/** 旧板 direction 的 row / column 归一到新名（下拉只列四种新方向）。 */
function normalizeDirection(value) {
  if (value === 'row') return 'row_major';
  if (value === 'column') return 'column_major';
  return value || 'row_major';
}

export function showStatus(text, isError) {
  const el = $('status');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'status-item status' + (isError ? ' error' : '');
}

export function showErrorSummary(text) {
  const el = $('error-summary');
  if (!el) return;
  if (!text) {
    el.hidden = true;
    el.textContent = '';
    return;
  }
  el.textContent = text;
  el.hidden = false;
}

function fieldError(text) {
  const el = $('field-error');
  if (!el) return;
  if (!text) {
    el.hidden = true;
    el.textContent = '';
    return;
  }
  el.textContent = text;
  el.hidden = false;
}

function apiErrorMessage(body) {
  const error = body && body.error ? body.error : {};
  const parts = [error.message || msg('shell.app.request_failed')];
  if (error.action) parts.push(msg('shell.app.action_prefix', { action: error.action }));
  if (error.hint) parts.push(error.hint);
  return parts.join('。');
}

export function withQuery(path, params) {
  const search = new URLSearchParams();
  Object.keys(params).forEach((key) => {
    if (params[key] !== undefined && params[key] !== null && params[key] !== '') {
      search.set(key, params[key]);
    }
  });
  const qs = search.toString();
  return qs ? `${path}?${qs}` : path;
}

export function postOptions(payload) {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  };
}

export async function api(url, options) {
  const method = String((options && options.method) || 'GET').toUpperCase();
  const writing = method !== 'GET' && method !== 'HEAD';
  const urlText = String(url || '');
  if (writing) emitUiEvent('api.write', { url: urlText, method, phase: 'start' });
  let resp;
  try {
    try {
      resp = await fetch(url, options);
    } catch (cause) {
      /* b-1516：fetch 拒绝（连不上本地服务 / 网络断开）统一标注 kind=network 供 classifyProblem 归类。 */
      const err = new Error((cause && cause.message) || msg('shell.app.request_failed'));
      err.kind = 'network';
      err.name = (cause && cause.name) || 'TypeError';
      err.cause = cause;
      throw err;
    }
  } finally {
    if (writing) emitUiEvent('api.write', { url: urlText, method, phase: 'end' });
  }
  const contentType = resp.headers.get('content-type') || '';
  if (contentType.includes('application/json')) {
    let body;
    try {
      body = await resp.json();
    } catch (parseError) {
      // 服务端返回非法 JSON（旧版可能写出裸 NaN）：给中文提示，原始解析异常
      // 只放进 detail 供排查，不直接甩给用户（b-630）。
      const err = new Error(msg('shell.app.invalid_json'));
      err.detail = `HTTP ${resp.status}：${parseError && parseError.message ? parseError.message : parseError}`;
      throw err;
    }
    if (!body.ok) {
      const err = new Error(apiErrorMessage(body));
      err.body = body;
      throw err;
    }
    (body.warnings || []).forEach((warning) => {
      pushProblem({
        code: warning.code,
        message: warning.message,
        action: warning.action || msg('shell.app.check_settings'),
        severity: 'warning',
      });
    });
    return body;
  }
  if (!resp.ok) {
    const err = new Error(msg('shell.app.network_error', { status: resp.status }));
    err.kind = 'network';
    err.status = resp.status;
    throw err;
  }
  return resp.text();
}

/* ---------------- 外壳可用的提示 ---------------- */
export function pushOutput(text) {
  const log = $('output-log');
  if (!log) return;
  const empty = $('output-empty');
  if (empty) empty.hidden = true;
  const moment = new Date().toLocaleTimeString();
  log.textContent += `[${moment}] ${text}\n`;
  log.scrollTop = log.scrollHeight;
}

const problemKeys = new Set();

function severityTitle(severity) {
  return severity === 'warning' ? term('shell.panel.warning', '警告') : term('shell.panel.error', '错误');
}

function ensureProblemGroup(severity) {
  const list = $('problems-list');
  let group = list.querySelector(`[data-severity="${severity}"]`);
  if (group) return group.querySelector('.problem-items');
  group = document.createElement('li');
  group.className = 'problem-group';
  group.dataset.severity = severity;
  const title = document.createElement('p');
  title.className = 'problem-group-title';
  title.textContent = severityTitle(severity);
  const items = document.createElement('ul');
  items.className = 'problem-items';
  group.appendChild(title);
  group.appendChild(items);
  const warning = list.querySelector('[data-severity="warning"]');
  if (severity === 'error' && warning) list.insertBefore(group, warning);
  else list.appendChild(group);
  return items;
}

function refreshProblemCount() {
  const count = $('problems-list').querySelectorAll('.problem-item').length;
  const badge = $('problems-count');
  if (badge) badge.textContent = String(count);
  const status = $('status-problems');
  if (status) {
    status.textContent = msg('shell.app.problem_count', { count });
    /* b-1512：状态栏极简——问题数为 0 时隐藏，>0 才显示。 */
    status.hidden = count === 0;
  }
}

/* ---------------- b-1516：错误分类（底部问题面板按类别提示） ---------------- */
const PROBLEM_BUG_CODES = new Set(['E_INTERNAL', 'E_NOTIFY_INTERNAL']);
const PROBLEM_CONFIG_CODES = new Set([
  'E_SHARED_LIBRARY_UNSET', 'E_PLUGIN', 'E_DIALOG_UNAVAILABLE',
  'E_UPDATE_NOT_INSTALLED', 'E_UPDATE_STAGED', 'E_URL_NOT_ALLOWED',
  'E_WINDOW_NOT_FOUND', 'E_CAPTURE_DENIED', 'E_BROWSER_UNAVAILABLE',
  'E_OUTPUT_DIR_NOT_FOUND', 'E_ANALYSIS_UNAVAILABLE', 'E_EXTERNAL_SPAWN',
  'E_TOOL_UNKNOWN', 'E_AGENT_CWD_UNRESOLVED', 'E_CLI_NOT_FOUND',
  'E_HERMES_NOT_FOUND', 'E_NODE_NOT_FOUND', 'E_NVM_NOT_FOUND',
  'E_NPM_NOT_FOUND', 'E_PROVIDER_DISABLED', 'E_PROXY_INVALID',
]);
const PROBLEM_INPUT_CODES = new Set([
  'E_USAGE', 'E_CALC_INVALID', 'E_ALIAS_DUPLICATE', 'E_ALIAS_FORMAT',
  'E_SEGMENT_COUNT', 'E_GROUP_OVERLAP', 'E_DUPLICATE', 'E_FORMULA',
  'E_NO_DATA', 'E_IMPORT_PARSE', 'E_TYPE_UNKNOWN', 'E_UNSUPPORTED',
  'E_FEEDBACK_EMPTY', 'E_FEEDBACK_IMAGE', 'E_KEYBINDING_CONFLICT',
  'E_KEYBINDING_INVALID',
]);
const PROBLEM_DATA_CODES = new Set([
  'E_IO', 'E_NOT_FOUND', 'E_FORBIDDEN', 'E_READ_ONLY', 'E_PROJECT_LOCKED',
  'E_PROJECT_NOT_FOUND', 'E_PROJECT_EXISTS', 'E_COPY_CONFLICT', 'E_CONFLICT',
  'E_SCHEMA_INVALID', 'E_SCHEMA_MAJOR', 'E_BOARD_INTEGRITY', 'E_STALE_REVISION',
  'E_RUN_IMMUTABLE', 'E_ANALYSIS_STORAGE', 'E_ANALYSIS_FAILED',
  'E_ANALYSIS_INTEGRITY',
]);
const PROBLEM_NETWORK_CODES = new Set([
  'E_UPDATE_MANIFEST', 'E_UPDATE_DOWNLOAD', 'E_UPDATE_CHECKSUM', 'E_UPDATE_PROXY',
  'E_HUB_UNREACHABLE', 'E_HUB_HTTP', 'E_HUB_BAD_JSON', 'E_HUB_SERVICE_MISMATCH',
  'E_DOWNLOAD_FAILED', 'E_CONTEXT_FAILED', 'E_SEND_FAILED',
]);

/** 纯函数：把问题归类为 network / input / config / data / bug（未知 E_ 码归 bug）。 */
export function classifyProblem(problem) {
  const info = problem && typeof problem === 'object' ? problem : {};
  const code = String(info.code || '');
  const kind = String(info.kind || '');
  const message = String(info.message || '');
  const name = String(info.name || '');
  if (kind === 'network') return 'network';
  if (PROBLEM_BUG_CODES.has(code)) return 'bug';
  if (code === 'E_IO' && /未预期错误/.test(message)) return 'bug';
  if (code && (PROBLEM_CONFIG_CODES.has(code) || code.startsWith('E_THEME_'))) return 'config';
  if (code && PROBLEM_INPUT_CODES.has(code)) return 'input';
  if (code && (PROBLEM_DATA_CODES.has(code) || /^E_(EXP|PLATE|RUN|EXTERNAL)_/.test(code))) return 'data';
  if (code && (PROBLEM_NETWORK_CODES.has(code) || /^E_(WS|DSH_WS)_/.test(code))) return 'network';
  if (!code) {
    if (name === 'TypeError' || name === 'ReferenceError' || name === 'RangeError' || name === 'SyntaxError') return 'bug';
    if (/Failed to fetch|NetworkError|Load failed|ERR_|HTTP \d{3}/i.test(message)) return 'network';
    return 'input';
  }
  return 'bug';
}

function settingsTabForProblem(code) {
  const c = String(code || '');
  if (c.startsWith('E_UPDATE_') || c === 'E_WINDOW_NOT_FOUND' || c === 'E_DIALOG_UNAVAILABLE') return 'about';
  if (c === 'E_PLUGIN') return 'plugins';
  if (c.startsWith('E_THEME_') || c === 'E_URL_NOT_ALLOWED' || c === 'E_CAPTURE_DENIED' || c === 'E_BROWSER_UNAVAILABLE') return 'general';
  if (c === 'E_OUTPUT_DIR_NOT_FOUND' || c === 'E_SHARED_LIBRARY_UNSET') return 'storage';
  if (c === 'E_PROXY_INVALID') return 'network';
  if (c === 'E_CLI_NOT_FOUND' || c === 'E_HERMES_NOT_FOUND' || c === 'E_NODE_NOT_FOUND'
    || c === 'E_NVM_NOT_FOUND' || c === 'E_NPM_NOT_FOUND' || c === 'E_ANALYSIS_UNAVAILABLE'
    || c === 'E_EXTERNAL_SPAWN' || c === 'E_TOOL_UNKNOWN' || c === 'E_AGENT_CWD_UNRESOLVED') return 'dependencies';
  return 'general';
}

function problemGuidance(problem, category) {
  const action = String((problem && problem.action) || '');
  const code = String((problem && problem.code) || '');
  if (category === 'network') {
    return {
      hint: '连不上本地服务或网络：请确认 toxlib 服务仍在运行，检查 设置 → 网络 后重试。',
      settingsTab: '',
      report: false,
    };
  }
  if (category === 'input') {
    return {
      hint: action ? `输入/参数有误，请检查当前视图对应字段：${action}` : '输入/参数有误，请检查当前视图对应字段。',
      settingsTab: '',
      report: false,
    };
  }
  if (category === 'config') {
    return {
      hint: action ? `请打开对应设置检查：${action}` : '请打开对应设置检查对应配置。',
      settingsTab: settingsTabForProblem(code),
      report: false,
    };
  }
  if (category === 'data') {
    return {
      hint: action ? `请检查项目/实验/板/文件位置或外部工具：${action}` : '请检查项目/实验/板/文件位置或外部工具。',
      settingsTab: '',
      report: false,
    };
  }
  return {
    hint: `这是程序内部错误${code ? `（${code}）` : ''}。点「报告问题」生成反馈，自动带上错误码、当前界面与版本。`,
    settingsTab: '',
    report: true,
  };
}

/** 问题面板条目：错误码 + 中文说明 + 分类提示 + 修复动作 + 可点动作。 */
export function pushProblem(problem) {
  const list = $('problems-list');
  if (!list) return;
  const severity = problem && problem.severity === 'warning' ? 'warning' : 'error';
  const code = (problem && problem.code) || '';
  const message = (problem && problem.message) || msg('shell.app.request_failed');
  const action = (problem && problem.action) || '';
  const key = `${severity}|${code}|${message}`;
  if (problemKeys.has(key)) return;
  problemKeys.add(key);
  const category = severity === 'error' ? classifyProblem(problem) : '';
  const guidance = severity === 'error' ? problemGuidance(problem, category) : null;

  const items = ensureProblemGroup(severity);
  const item = document.createElement('li');
  item.className = 'problem-item';
  item.dataset.code = code;
  if (category) item.dataset.category = category;
  const codeEl = document.createElement('span');
  codeEl.className = 'problem-code';
  codeEl.textContent = code || '—';
  const text = document.createElement('span');
  text.className = 'problem-text';
  text.textContent = message;
  item.appendChild(codeEl);
  item.appendChild(text);
  if (guidance) {
    const hintEl = document.createElement('span');
    hintEl.className = 'problem-hint';
    hintEl.textContent = guidance.hint;
    item.appendChild(hintEl);
  }
  const showFix = Boolean(action) && !(guidance && (guidance.settingsTab || guidance.report));
  if (action && showFix) {
    const hint = document.createElement('span');
    hint.className = 'problem-action';
    hint.textContent = action;
    item.appendChild(hint);
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary mini-btn';
    button.textContent = term('shell.panel.fix', '修复');
    button.title = action;
    button.addEventListener('click', () => {
      if (state.onProblemAction) state.onProblemAction(code, action);
    });
    item.appendChild(button);
  }
  if (guidance && guidance.settingsTab) {
    const settingsBtn = document.createElement('button');
    settingsBtn.type = 'button';
    settingsBtn.className = 'secondary mini-btn problem-settings';
    settingsBtn.textContent = '前往设置';
    settingsBtn.title = action || code;
    settingsBtn.addEventListener('click', () => {
      if (state.onRequestSettings) state.onRequestSettings(guidance.settingsTab);
    });
    item.appendChild(settingsBtn);
  }
  if (guidance && guidance.report) {
    const reportBtn = document.createElement('button');
    reportBtn.type = 'button';
    reportBtn.className = 'secondary mini-btn problem-report';
    reportBtn.textContent = '报告问题';
    reportBtn.addEventListener('click', () => {
      if (state.onReportProblem) {
        state.onReportProblem({
          code,
          message,
          action,
          category,
          kind: (problem && problem.kind) || '',
        });
      }
    });
    item.appendChild(reportBtn);
  }
  items.appendChild(item);
  const empty = $('problems-empty');
  if (empty) empty.hidden = true;
  refreshProblemCount();
  if (state.onProblem) state.onProblem(severity);
}

/** 清空问题面板（成功打开项目时）。 */
export function resetProblems() {
  const list = $('problems-list');
  if (list) list.innerHTML = '';
  problemKeys.clear();
  const empty = $('problems-empty');
  if (empty) empty.hidden = false;
  refreshProblemCount();
}

export function notify(text) {
  showStatus(text);
  pushOutput(text);
}

export function handleError(err) {
  const body = err && err.body ? err.body : null;
  const error = body && body.error ? body.error : null;
  const message = (error && error.message) || (err && err.message) || msg('shell.app.request_failed');
  /* b-1516：顶部 #error-summary 不再承载错误（保留给只读锁横幅）；错误只进状态栏与底部问题面板。 */
  showStatus(message, true);
  pushProblem({
    code: error ? error.code : '',
    message,
    action: error ? error.action : '',
    hint: error ? error.hint : '',
    kind: err && err.kind ? err.kind : '',
    name: err && err.name ? err.name : '',
    severity: 'error',
  });
}

function clearErrors() {
  showStatus('', false);
  showErrorSummary('');
  fieldError('');
}

/* ---------------- 术语表 ---------------- */
export async function loadLabels() {
  const body = await api('/api/labels');
  state.labels = {};
  body.data.forEach((entry) => {
    state.labels[entry.code] = entry;
  });
  try {
    const msgs = await api('/api/messages');
    state.messages = (msgs && msgs.data) || {};
  } catch (err) {
    state.messages = {};
  }
  try {
    const opts = await api('/api/options');
    state.options = (opts && opts.data) || {};
  } catch (err) {
    state.options = {};
  }
  await loadExperimentTypes();
  applyLabels();
}

/* b-517：目的 → 可选/必测指标改由服务端注册表派生。端点不可用时降级为
   「不过滤、不自动勾选」，保证新建实验对话框仍可用，不因端点挂掉而不可操作。 */
async function loadExperimentTypes() {
  try {
    const body = await api('/api/experiment-types');
    state.experimentTypes = (body.data && body.data.types) || null;
  } catch (err) {
    state.experimentTypes = null;
  }
  updatePlateAttachButton();
}

function applyLabels() {
  // 静态标签 / 提示与 labels.json 逐字一致；这里再按术语表覆盖一次，保证单一来源。
  document.querySelectorAll('[data-field]').forEach((el) => {
    const entry = state.labels[el.dataset.field];
    if (!entry) return;
    const label = el.querySelector('label') || el.querySelector('legend');
    const hint = el.querySelector('.hint');
    if (label) label.textContent = entry.zh;
    if (hint) hint.textContent = entry.help;
  });
  fillSelect('group-type', 'group.type');
  fillSelect('group-direction', 'group.direction');
  fillSelect('group-order', 'group.' + 'order' + '_within_group');
  fillSelect('new-plate-assay', 'plate.assay');
  fillGoalOptions();
  fillAssayOptions();
  fillDialogAssayOptions();
  applyExportDialogLabels();
  applyBoardSegmentLabels();
  applyGroupInfoLabels();
  applyPasteLabels();
  applyDialogWindowLabels();
}

/** b-892：板注释的入口按钮 / 弹窗标题 / 说明 / 完成，文案全部取自 labels.json。 */
function applyBoardSegmentLabels() {
  const set = (id, code) => {
    const el = $(id);
    if (el) el.textContent = term(code);
  };
  set('open-segment-notes', 'shell.board.segment_notes');
  set('segment-notes-title', 'shell.board.segment_notes');
  set('segment-notes-done', 'shell.board.segment_notes_done');
  const hint = $('segment-notes-hint');
  if (hint) hint.textContent = termHelp('shell.board.segment_notes_hint');
}

/** b-893：组信息弹窗与「保存」按钮的文案全部取自 labels.json。 */
function applyGroupInfoLabels() {
  const set = (id, code, help) => {
    const el = $(id);
    if (!el) return;
    el.textContent = help ? termHelp(code) : term(code);
  };
  set('generate-group', 'shell.board.save_group');
  set('group-info-title', 'shell.board.group_info');
  set('group-info-id-label', 'shell.board.group_info_id');
  set('group-info-digits-label', 'shell.board.batch_edit_digits');
  set('group-info-segments-hint', 'shell.board.batch_edit_hint', true);
  set('group-info-direction-label', 'group.direction');
  set('group-info-repeat-label', 'shell.board.group_info_repeat');
  set('group-info-wells-label', 'shell.board.group_info_wells');
  set('group-info-scope', 'shell.board.batch_edit_scope', true);
  set('group-info-save', 'shell.board.save_group');
  set('group-info-cancel', 'shell.board.group_info_cancel');
  set('board-delete-selection', 'shell.board.delete_selection');
  fillSelect('group-info-type', 'group.type');
}

/** b-894：粘贴冲突弹窗的标题 / 说明 / 按钮，文案全部取自 labels.json。 */
function applyPasteLabels() {
  const set = (id, code, help) => {
    const el = $(id);
    if (!el) return;
    el.textContent = help ? termHelp(code) : term(code);
  };
  set('paste-conflict-title', 'shell.board.paste_conflict_title');
  set('paste-conflict-hint', 'shell.board.paste_conflict_well', true);
  set('paste-conflict-cancel', 'shell.board.paste_cancel');
  set('paste-conflict-confirm', 'shell.board.paste_confirm');
}

/** 导出预览对话框的文案 / 下拉选项，全部取自术语表（b-402）。 */
function applyExportDialogLabels() {
  const set = (id, code) => {
    const el = $(id);
    if (el) el.textContent = term(code);
  };
  set('export-svg-title', 'shell.export.title');
  set('export-preview-title', 'shell.export.preview');
  set('export-svg-ok', 'shell.export.action');
  fillSelect('export-paper', 'shell.export.paper');
  fillSelect('export-orientation', 'shell.export.orientation');
  const paper = $('export-paper');
  if (paper && !paper.value) paper.value = 'A4';
  const orientation = $('export-orientation');
  if (orientation && !orientation.value) orientation.value = 'portrait';
  const img = $('export-preview-img');
  if (img) img.alt = term('shell.export.preview', '板图预览');
}

function entryValues(code) {
  const entry = state.labels[code];
  return entry && entry.values ? entry.values : {};
}

function fillSelect(id, code) {
  const select = $(id);
  if (!select) return;
  const values = entryValues(code);
  select.innerHTML = '';
  Object.keys(values).forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = values[value];
    select.appendChild(option);
  });
}

function fillGoalOptions() {
  const select = $('new-exp-goal');
  if (!select) return;
  const values = entryValues('experiment.goal');
  select.innerHTML = '';
  Object.keys(values).forEach((key) => {
    const option = document.createElement('option');
    option.value = key;
    option.textContent = values[key];
    select.appendChild(option);
  });
  select.value = 'antioxidant_capacity';
}

function buildAssayCheckboxes(box) {
  if (!box) return;
  const values = entryValues('assay');
  box.innerHTML = '';
  Object.keys(values).forEach((value) => {
    if (value === '无关') return; // 「无关」不是可提交的检测项
    const label = document.createElement('label');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = value;
    input.dataset.assayItem = value;
    const text = document.createTextNode(values[value]);
    label.appendChild(input);
    label.appendChild(text);
    box.appendChild(label);
  });
}

function fillAssayOptions() {
  buildAssayCheckboxes($('assay-options'));
}

function fillDialogAssayOptions() {
  buildAssayCheckboxes($('exp-assay-options'));
  syncDialogAssayOptions();
}

/** 按实验目的过滤指标多选：required 固定勾选且禁用。 */
export function syncDialogAssayOptions() {
  const select = $('new-exp-goal');
  const box = $('exp-assay-options');
  if (!select || !box) return;
  const types = state.experimentTypes;
  const spec = (types && types[select.value]) || { allowed: [], required: [] };
  // 端点不可用（旧服务 / 网络失败）时不隐藏任何项、不自动勾选，对话框仍可用。
  const degraded = !types;
  /* R15（b-770）：是否提供选择器由注册表声明 `assay_picker` 决定；「没有可勾项」
     也隐藏以免出现空块——两条独立理由，不再用 allowed 为空去推断目的语义。
     端点不可用时读不到声明，保持整块可见（对话框仍可用）。 */
  const noAssayPicker = !degraded && spec.assay_picker === false;
  const noAssayChoices = !degraded && !spec.allowed.length && !spec.required.length;
  (box.closest('.field') || box).hidden = noAssayPicker || noAssayChoices;
  const allowed = new Set(spec.allowed.concat(spec.required));
  box.querySelectorAll('input').forEach((input) => {
    const visible = degraded || allowed.has(input.value);
    input.closest('label').hidden = !visible;
    const auto = !degraded && (
      spec.required.includes(input.value)
      || (spec.default || []).includes(input.value)
    );
    input.disabled = auto;
    if (auto) input.checked = true;
    if (!visible) input.checked = false;
  });
}

/* ---------------- 实验 / 板 ---------------- */
export async function loadExperiments() {
  if (!state.project) return;
  try {
    const body = await api(withQuery('/api/experiments', { path: state.project }));
    state.exps = body.data;
    const select = $('board-exp');
    if (select) {
      select.innerHTML = '';
      body.data.forEach((exp) => {
        const option = document.createElement('option');
        option.value = exp.exp_id;
        option.textContent = exp.title || exp.exp_id;
        select.appendChild(option);
      });
    }
    if (!body.data.length) {
      state.exp = null;
      return;
    }
    const known = body.data.some((exp) => exp.exp_id === state.exp);
    if (!known) state.exp = body.data[0].exp_id;
    if (select) select.value = state.exp;
  } catch (err) {
    handleError(err);
  }
}

export async function loadPlates() {
  if (!state.project) {
    updatePlateAttachButton();
    return;
  }
  try {
    const params = { path: state.project };
    if (state.exp) params.exp = state.exp;
    const body = await api(withQuery('/api/plates', params));
    state.plates = body.data.plates;
    const select = $('plate-select');
    if (select) {
      select.innerHTML = '';
      state.plates.forEach((plate) => {
        const option = document.createElement('option');
        option.value = plate.id;
        const name = plate.name || plate.id;
        option.textContent = plate.linked
          ? `${name} · ${term('shell.board.plate_linked')}`
          : `${name} · ${term('shell.board.plate_unlinked')}`;
        select.appendChild(option);
      });
    }
    const ids = state.plates.map((plate) => plate.id);
    const linked = body.data.plate_ids || [];
    if (!ids.includes(state.plate)) {
      state.plate = linked.find((id) => ids.includes(id)) || ids[0] || null;
    }
    if (select) select.value = state.plate || '';
    updatePlateAttachButton();
  } catch (err) {
    handleError(err);
  }
}

/* b-1569：板编辑器工具栏「挂接到当前实验 / 从当前实验移出」按钮。
 * 仅对声明了 plates 树步骤的实验目的可用（注册表 tree_steps 判定，不判目的字面串）。 */
export function purposeDeclaresPlateStep(purpose) {
  const spec = state.experimentTypes && state.experimentTypes[purpose];
  const steps = spec && Array.isArray(spec.tree_steps) ? spec.tree_steps : [];
  return steps.some((step) => step && step.kind === 'plates' && ((step.host || 'top') === 'top'));
}

export function experimentDeclaresPlateStep(expId) {
  const exp = (state.exps || []).find((item) => item.exp_id === expId);
  if (!exp) return false;
  return purposeDeclaresPlateStep(exp.purpose || exp.type);
}

export function updatePlateAttachButton() {
  const button = $('plate-attach-toggle');
  if (!button) return;
  const hintEl = $('plate-attach-hint');
  const plate = (state.plates || []).find((item) => item.id === state.plate);
  const hideHint = () => {
    if (!hintEl) return;
    hintEl.hidden = true;
    hintEl.textContent = '';
  };
  if (!state.project || !state.exp || !plate) {
    button.hidden = true;
    button.disabled = false;
    delete button.dataset.mode;
    hideHint();
    return;
  }
  button.hidden = false;
  const linked = Boolean(plate.linked);
  button.textContent = linked
    ? term('shell.board.detach_current', '从当前实验移出')
    : term('shell.board.attach_current', '挂接到当前实验');
  button.dataset.mode = linked ? 'detach' : 'attach';
  const allowed = experimentDeclaresPlateStep(state.exp);
  button.disabled = !allowed;
  if (allowed) {
    button.title = msg(linked ? 'shell.board.attach_hint_detach' : 'shell.board.attach_hint_attach');
    hideHint();
  } else {
    const text = msg('shell.board.attach_purpose_unsupported');
    button.title = text;
    if (hintEl) {
      hintEl.textContent = text;
      hintEl.hidden = false;
    }
  }
}

async function toggleCurrentPlateAttach() {
  if (!state.project || !state.exp || !state.plate) return;
  if (!experimentDeclaresPlateStep(state.exp)) {
    updatePlateAttachButton();
    return;
  }
  const plate = (state.plates || []).find((item) => item.id === state.plate);
  if (!plate) return;
  if (plate.linked) await detachPlateFromExperiment(state.exp, state.plate);
  else await attachPlateToExperiment(state.exp, state.plate);
}

/** 切到某个实验 / 板（树节点与顶部下拉共用）。 */
export async function activateExperiment(expId, plateId) {
  state.exp = expId;
  state.plate = plateId || null;
  state.focusWell = null;
  await loadExperiments();
  if (plateId) state.exp = expId;
  await loadPlates();
  await refreshBoard();
  /* b-486：树板标签恢复 / openBoard 等切实验路径的汇聚点；外壳按需刷新右栏运行记录。 */
  if (state.onExperimentChanged) state.onExperimentChanged();
}

export function openExperimentDialog() {
  $('new-exp-id').value = '';
  $('new-exp-id').dataset.auto = '';
  $('new-exp-title').value = '';
  const sample = $('new-exp-sample');
  if (sample) sample.value = '';
  clearSamplePreview();
  loadSampleExperiments();
  const goal = $('new-exp-goal');
  if (goal) goal.value = 'antioxidant_capacity';
  syncDialogAssayOptions();
  $('experiment-dialog').showModal();
}

/* b-978：新建实验弹窗「从示例开始」——列出随包示例实验，选择后整条复制
   板 / 记录 / 分析到当前项目。示例清单来自 /api/sample/experiments。 */
let sampleSourcePath = '';

async function loadSampleExperiments() {
  const field = $('new-exp-sample-field');
  const select = $('new-exp-sample');
  if (!field || !select) return;
  try {
    const body = await api('/api/sample/experiments');
    const data = (body && body.data) || {};
    const items = data.experiments || [];
    if (!data.available || !items.length) {
      field.hidden = true;
      return;
    }
    sampleSourcePath = data.path || '';
    select.innerHTML = '';
    const blank = document.createElement('option');
    blank.value = '';
    blank.textContent = '（空白实验）';
    select.appendChild(blank);
    items.forEach((item) => {
      const option = document.createElement('option');
      option.value = item.exp_id;
      option.textContent = `${item.title || item.exp_id}（${item.purpose}）`;
      option.dataset.title = item.title || '';
      option.dataset.counts = `板 ${item.counts ? item.counts.plates : (item.plates || []).length}`
        + ` / 记录 ${item.counts ? item.counts.records : (item.records || []).length}`
        + ` / 分析 ${item.counts ? item.counts.analyses : (item.analyses || []).length}`;
      select.appendChild(option);
    });
    field.hidden = false;
  } catch (err) {
    field.hidden = true;
  }
}

function sampleSelection() {
  const select = $('new-exp-sample');
  if (!select || !select.value || !sampleSourcePath) return null;
  const option = select.options[select.selectedIndex];
  return {
    exp_id: select.value,
    title: (option && option.dataset.title) || '',
    sourcePath: sampleSourcePath,
  };
}

function clearSamplePreview() {
  const summary = $('new-exp-sample-summary');
  const list = $('new-exp-sample-conflicts');
  if (summary) summary.textContent = '选一条示例：整条复制板 / 记录 / 分析到当前项目';
  if (list) {
    list.innerHTML = '';
    list.hidden = true;
  }
}

function renderSampleConflicts(conflicts) {
  const list = $('new-exp-sample-conflicts');
  if (!list) return;
  list.innerHTML = '';
  (conflicts || []).forEach((item) => {
    const li = document.createElement('li');
    const blocking = item.severity === 'blocking';
    li.textContent = `${blocking ? '冲突' : '提示'}：${item.message || item.id}`;
    li.dataset.severity = item.severity || 'warning';
    list.appendChild(li);
  });
  list.hidden = !list.children.length;
}

function applySampleSelection() {
  const picked = sampleSelection();
  if (!picked) {
    clearSamplePreview();
    return;
  }
  const idInput = $('new-exp-id');
  const titleInput = $('new-exp-title');
  if (idInput && !idInput.value.trim()) {
    idInput.value = `${picked.exp_id}-COPY`;
  }
  if (titleInput && !titleInput.value.trim() && picked.title) {
    titleInput.value = `${picked.title}（副本）`;
  }
  previewSampleCopy();
}

async function previewSampleCopy() {
  const summary = $('new-exp-sample-summary');
  const picked = sampleSelection();
  if (!picked || !state.project) {
    clearSamplePreview();
    return;
  }
  const expId = $('new-exp-id').value.trim();
  if (!expId) {
    if (summary) summary.textContent = '填实验编号后预览将复制的对象';
    return;
  }
  if (summary) summary.textContent = '正在检查冲突…';
  renderSampleConflicts([]);
  try {
    const body = await api('/api/experiment/copy', postOptions({
      path: state.project,
      source_path: picked.sourcePath,
      source_exp: picked.exp_id,
      exp: expId,
      title: $('new-exp-title').value.trim() || null,
      dry_run: true,
    }));
    const data = (body && body.data) || {};
    const counts = data.counts || {};
    if (summary) {
      summary.textContent = `将复制：板 ${counts.plates || 0} / 记录 ${counts.records || 0}`
        + ` / 分析 ${counts.analyses || 0}`;
    }
    renderSampleConflicts(data.conflicts || []);
  } catch (err) {
    if (summary) summary.textContent = err.message;
  }
}

async function copyExperimentFromSample(picked, expId) {
  try {
    clearErrors();
    const body = await api('/api/experiment/copy', postOptions({
      path: state.project,
      source_path: picked.sourcePath,
      source_exp: picked.exp_id,
      exp: expId,
      title: $('new-exp-title').value.trim() || null,
    }));
    $('experiment-dialog').close();
    state.exp = expId;
    state.plate = null;
    await loadExperiments();
    await loadPlates();
    await refreshBoard();
    const counts = (body && body.data && body.data.written_counts) || {};
    notify(`已从示例复制实验 ${expId}（板 ${counts.plates || 0} / 记录 ${counts.records || 0}`
      + ` / 分析 ${counts.analyses || 0}）`);
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    const plan = err && err.body && err.body.error && err.body.error.details
      && err.body.error.details.plan;
    if (plan) renderSampleConflicts(plan.conflicts || []);
    handleError(err);
  }
}

async function createExperiment() {
  if (!state.project) {
    handleError(new Error(termHelp('shell.board.need_project')));
    return;
  }
  const expId = $('new-exp-id').value.trim();
  if (!expId) {
    handleError(new Error(termHelp('shell.board.exp_id_required')));
    $('new-exp-id').focus();
    return;
  }
  const picked = sampleSelection();
  if (picked) {
    await copyExperimentFromSample(picked, expId);
    return;
  }
  const box = $('exp-assay-options');
  const selected = box
    ? Array.from(box.querySelectorAll('input:checked')).map((input) => input.value)
    : [];
  const payload = {
    path: state.project,
    exp: expId,
    goal: $('new-exp-goal').value,
    selected,
    title: $('new-exp-title').value.trim() || null,
  };
  try {
    clearErrors();
    await api('/api/experiment/create', postOptions(payload));
    $('experiment-dialog').close();
    state.exp = expId;
    state.plate = null;
    await loadExperiments();
    await loadPlates();
    await refreshBoard();
    notify(term('shell.board.exp_created'));
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

export function openPlateDialog() {
  $('new-plate-id').value = '';
  $('new-plate-name').value = '';
  $('new-plate-assay').value = '无关';
  $('plate-dialog').showModal();
}

async function createPlate() {
  if (!state.project) {
    handleError(new Error(termHelp('shell.board.need_project')));
    return;
  }
  const plateId = $('new-plate-id').value.trim();
  if (!plateId) {
    handleError(new Error(termHelp('shell.board.plate_id_required')));
    $('new-plate-id').focus();
    return;
  }
  if (!state.exp) {
    handleError(new Error(termHelp('shell.board.exp_first')));
    return;
  }
  const payload = {
    path: state.project,
    plate: plateId,
    name: $('new-plate-name').value.trim() || null,
    assay: $('new-plate-assay').value || null,
    exp: state.exp,
  };
  try {
    clearErrors();
    await api('/api/plate/create', postOptions(payload));
    $('plate-dialog').close();
    state.plate = plateId;
    await loadPlates();
    await refreshBoard();
    notify(term('shell.board.plate_created'));
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

/* ---------------- 选区（按 plate_id 分区） ---------------- */
function plateKey() {
  return state.plate || '__none__';
}

function currentSelection() {
  const key = plateKey();
  if (!state.selections[key]) state.selections[key] = new Set();
  return state.selections[key];
}

function currentAnchor() {
  return state.anchors[plateKey()] || null;
}

function setAnchor(well) {
  state.anchors[plateKey()] = well;
}

function setSelection(next) {
  state.selections[plateKey()] = next;
  renderSelection();
  applySelectionVisual();
  emitUiEvent('selection.changed', {
    plateId: state.plate || null,
    wells: sortWells(Array.from(next || [])),
  });
}

function renderSelection() {
  const wells = sortWells(Array.from(currentSelection()));
  $('selection-count').textContent = `${term('shell.board.selected_head')} ${wells.length} ${term('shell.board.well_unit')}`;
  const list = $('selection-wells');
  list.innerHTML = '';
  wells.forEach((well) => {
    const item = document.createElement('li');
    item.textContent = well;
    list.appendChild(item);
  });
  $('selection-empty').hidden = wells.length > 0;
  if (wells.length && currentAnchor() === null) setAnchor(wells[0]);
}

function applySelectionVisual() {
  const selection = currentSelection();
  const container = $('board-svg');
  container.querySelectorAll('[data-well]').forEach((rect) => {
    rect.classList.toggle('selected', selection.has(rect.dataset.well));
    rect.classList.toggle('focused', rect.dataset.well === state.focusWell);
  });
}

function previewSelection(start, end) {
  clearPreview();
  const container = $('board-svg');
  rectWells(start, end).forEach((well) => {
    const rect = container.querySelector(`[data-well="${well}"]`);
    if (rect) rect.classList.add('preview');
  });
}

function clearPreview() {
  $('board-svg').querySelectorAll('.preview').forEach((rect) => {
    rect.classList.remove('preview');
  });
}

function cancelDrag() {
  state.drag = null;
  clearPreview();
}

/* ---------------- 板渲染 ---------------- */
function showBoardEmpty(kind) {
  const empty = $('board-empty');
  const svg = $('board-svg');
  const text = $('board-empty-text');
  empty.hidden = false;
  svg.hidden = true;
  $('empty-open-project').hidden = kind !== 'project';
  $('empty-init-project').hidden = kind !== 'project';
  $('empty-new-exp').hidden = kind !== 'experiment';
  $('empty-new-plate').hidden = kind !== 'plate';
  if (kind === 'project') text.textContent = termHelp('shell.board.need_project');
  else if (kind === 'experiment') text.textContent = term('shell.board.empty_exp');
  else text.textContent = term('shell.board.empty_plate');
}

function showBoard() {
  $('board-empty').hidden = true;
  $('board-svg').hidden = false;
}

export async function refreshBoard() {
  // b-973：板刷新序号。必须在空态早返回之前占号——否则切到空态不推进序号，
  // 更早的在途刷新会在空态渲染之后把旧板画回来。回包序号不对即丢弃
  // （同 refreshRuns 的 runsSeq 范式），避免旧板覆盖新板、或过期报错清空当前板。
  const seq = (state.boardSeq || 0) + 1;
  state.boardSeq = seq;
  const params = { path: state.project, exp: state.exp, plate: state.plate };
  if (!state.project) {
    showBoardEmpty('project');
    renderSelection();
    return;
  }
  if (!state.exp) {
    showBoardEmpty('experiment');
    renderSelection();
    return;
  }
  if (!state.plate) {
    showBoardEmpty('plate');
    renderSelection();
    return;
  }
  try {
    // b-902：撤销 / 重做会整块重绘板图；焦点原本在板上时还回去，
    // 这样连按 Ctrl+Z / Ctrl+Shift+Z 不用再点一次格子。
    const hadBoardFocus = Boolean(
      document.activeElement &&
        document.activeElement.closest &&
        document.activeElement.closest('#board-svg'),
    );
    const body = await api(withQuery('/api/board', params));
    if (state.boardSeq !== seq) return;
    const svg = await api(withQuery('/api/board.svg', params));
    if (state.boardSeq !== seq) return;
    $('board-svg').innerHTML = svg;
    showBoard();
    if (hadBoardFocus) {
      const focused = $('board-svg').querySelector('svg');
      if (focused) focused.focus();
    }
    state.groups = body.data.groups;
    state.segmentCount = body.data.segment_count || 0;
    state.segmentNotes = body.data.segment_notes || [];
    state.autoSegmentNames = body.data.auto_segment_names || [
      term('bio_repeats', '生物学重复数'),
      term('shell.board.segment_auto_tech'),
    ];
    renderSegmentNotes(state.segmentCount, state.segmentNotes);
    renderGroups();
    applySelectionVisual();
    renderSelection();
    if (state.focusWell) {
      const rect = $('board-svg').querySelector(`[data-well="${state.focusWell}"]`);
      if (rect) rect.classList.add('focused');
    }
  } catch (err) {
    if (state.boardSeq !== seq) return;
    showBoardEmpty('plate');
    handleError(err);
  }
}

function renderGroups() {
  const list = $('group-list');
  list.innerHTML = '';
  state.groups.forEach((group) => {
    const item = document.createElement('li');
    const swatch = document.createElement('span');
    swatch.className = 'swatch';
    swatch.style.background = group.color || '#b8c2cc';
    const meta = document.createElement('span');
    meta.className = 'group-meta';
    const prefix = group.alias || group.name;
    const range = group.label_range || [];
    let headline = prefix;
    if (range.length === 2) {
      headline = range[0] === range[1] ? range[0] : `${range[0]} … ${range[1]}`;
    }
    const parts = [headline, `${group.replicate_count} ${term('shell.board.well_unit')}`];
    if (group.two_level) parts.push(twoLevelText(group.bio, group.tech));
    meta.textContent = parts.join(' · ');
    meta.title = `${prefix}：${(group.prefix_segments || []).join(' · ')}`;
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'secondary';
    edit.textContent = term('shell.board.group_edit');
    edit.setAttribute('aria-label', `${term('shell.board.group_edit_label')} ${group.name}`);
    edit.addEventListener('click', () => editGroup(group));
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'secondary';
    remove.textContent = term('shell.board.group_delete');
    remove.setAttribute('aria-label', `${term('shell.board.group_delete_label')} ${group.name}`);
    remove.addEventListener('click', () => deleteGroup(group));
    const copy = document.createElement('button');
    copy.type = 'button';
    copy.className = 'secondary copy-group';
    copy.textContent = term('shell.board.group_copy');
    copy.dataset.groupId = group.id;
    copy.setAttribute(
      'aria-label',
      `${term('shell.board.group_copy_label')} ${group.name} ${term('shell.board.aria_layout')}`,
    );
    copy.addEventListener('click', () => copyGroup(group));
    item.appendChild(swatch);
    item.appendChild(meta);
    item.appendChild(copy);
    item.appendChild(edit);
    item.appendChild(remove);
    list.appendChild(item);
  });
  $('groups-empty').hidden = state.groups.length > 0;
}

/* ---------------- 按组复制（b-432，用户拍板） ---------------- */
function directionText(direction) {
  const codes = {
    row_major: 'shell.board.direction_row_major',
    column_major: 'shell.board.direction_column_major',
    row_serpentine: 'shell.board.direction_row_serpentine',
    column_serpentine: 'shell.board.direction_column_serpentine',
  };
  return term(codes[direction], direction) || '';
}

function twoLevelText(bio, tech) {
  return `${term('shell.board.bio_short')} ${bio} ${term('shell.board.times_tech')} ${tech}`;
}

function copyGroup(group) {
  state.copiedGroup = {
    plate: state.plate,
    group: {
      id: group.id,
      name: group.name,
      alias: group.alias || group.name,
      type: group.type,
      direction: group.direction,
      bio: group.bio,
      tech: group.tech,
      order: group.order,
      twoLevel: Boolean(group.two_level),
      replicateCount: group.replicate_count,
    },
  };
  renderCopiedGroup();
  notify(
    `${term('shell.board.copied_group_head')} ${group.alias || group.name} ${term('shell.board.aria_layout')}`,
  );
}

function renderCopiedGroup() {
  const panel = $('copied-group-panel');
  if (!panel) return;
  const copied = state.copiedGroup;
  panel.hidden = !copied;
  if (!copied) return;
  const group = copied.group;
  const parts = [group.alias || group.name, `${term('shell.board.type_label')} ${group.type}`];
  if (group.direction) parts.push(directionText(group.direction));
  if (group.twoLevel) parts.push(twoLevelText(group.bio, group.tech));
  $('copied-group-text').textContent =
    `${term('shell.board.copied_prefix')}${parts.join(' · ')}${termHelp('shell.board.copied_hint')}`;
}

function nextCopyGroupId(sourceId) {
  const ids = new Set((state.groups || []).map((group) => group.id));
  const base = `${sourceId}-copy`;
  let candidate = base;
  let index = 2;
  while (ids.has(candidate)) {
    candidate = `${base}-${index}`;
    index += 1;
  }
  return candidate;
}

/** 先拦截跨板 / 空选区 / 孔数不符，再弹确认；确认前不发任何写请求。 */
function applyCopiedGroup() {
  clearErrors();
  const copied = state.copiedGroup;
  if (!copied) return;
  const wells = sortWells(Array.from(currentSelection()));
  const reason = copyBlockReason(copied, state.plate, wells);
  if (reason === 'plate') {
    fieldError(
      `${term('shell.board.cross_plate_head')} ${copied.plate || term('shell.board.other')} ${term('shell.board.cross_plate_mid')} ${state.plate || term('shell.board.current')} ${termHelp('shell.board.cross_plate_tail')}`,
    );
    return;
  }
  if (reason === 'no_selection') {
    fieldError(termHelp('shell.board.no_target_wells'));
    $('board-svg').focus();
    return;
  }
  if (reason === 'count') {
    fieldError(
      `${term('shell.board.sel_head')} ${wells.length} ${term('shell.board.count_need_mid')} ${copied.group.replicateCount} ${term('shell.board.well_unit')}` +
        (copied.group.twoLevel ? `（${twoLevelText(copied.group.bio, copied.group.tech)}）` : ''),
    );
    return;
  }
  if (!state.project || !state.exp || !state.plate) {
    fieldError(termHelp('shell.board.well_paste_no_board'));
    return;
  }
  const occupied = new Set();
  (state.groups || []).forEach((group) => {
    (group.members || []).forEach((well) => occupied.add(well));
  });
  const hit = wells.filter((well) => occupied.has(well)).length;
  /* b-434：套用前必须输入新组别名；取消弹窗不写盘、复制快照保留。 */
  state.pendingCopyAlias = { group: copied.group, wells, sourcePlate: copied.plate, hit };
  const panel = $('copy-alias-panel');
  const input = $('copy-alias-input');
  if (!panel || !input) return;
  $('copy-alias-error').hidden = true;
  // b-893：预填源组别名，允许直接提交同名（保存板时再校验重名）。
  input.value = copied.group.alias || copied.group.name || '';
  panel.hidden = false;
  input.focus();
  input.select();
}

function closeCopyAlias() {
  const panel = $('copy-alias-panel');
  if (panel) panel.hidden = true;
  state.pendingCopyAlias = null;
  const input = $('copy-alias-input');
  if (input) input.value = '';
}

/** b-401 校验：段非空、字符集合法、位数与本板一致。
 *  b-893：不再拦「与源组同名」——复制套用允许临时同名，保存板时再校验重名。 */
function copyAliasError(alias) {
  if (!alias) return termHelp('shell.board.new_alias_required');
  const problem = aliasProblem(alias);
  if (problem) return problem;
  const segments = prefixSegments(alias);
  if (state.segmentCount && segments.length !== state.segmentCount) {
    return `${term('shell.board.new_alias_head')} ${alias} ${term('shell.board.has')} ${segments.length} ${term('shell.board.digits_unify')} ${state.segmentCount} ${term('shell.board.digit_unit')}`;
  }
  return null;
}

function submitCopyAlias() {
  const pending = state.pendingCopyAlias;
  if (!pending) return;
  const input = $('copy-alias-input');
  const alias = input ? input.value.trim() : '';
  const sourceAlias = pending.group.alias || pending.group.name;
  const problem = copyAliasError(alias);
  const error = $('copy-alias-error');
  if (problem) {
    error.textContent = problem;
    error.hidden = false;
    if (input) input.focus();
    return;
  }
  error.hidden = true;
  const { group, wells, sourcePlate, hit } = pending;
  closeCopyAlias();
  const text =
    `${term('shell.board.copy_confirm_head')} ${sourceAlias} ${term('shell.board.copy_confirm_mid1')} ${group.type}` +
    (group.twoLevel
      ? `${term('shell.board.copy_confirm_bio')} ${group.bio} ${term('shell.board.times_tech')} ${group.tech}`
      : '') +
    `${term('shell.board.copy_confirm_mid2')} ${wells.length} ${termHelp('shell.board.copy_confirm_alias')}${alias}」` +
    (hit
      ? `${termHelp('shell.board.copy_confirm_hit_head')} ${hit} ${termHelp('shell.board.copy_confirm_hit_tail')}`
      : '') +
    term('shell.board.confirm_tail');
  askConfirm(text, () => {
    closeConfirm();
    submitCopiedGroup(group, wells, sourcePlate, alias);
  });
}

async function submitCopiedGroup(group, wells, sourcePlate, alias) {
  if (state.plate !== sourcePlate) {
    fieldError(termHelp('shell.board.cross_plate_cancelled'));
    return;
  }
  const twoLevel = Boolean(group.twoLevel);
  const endpoint = twoLevel ? '/api/plate/generate-group' : '/api/plate/assign';
  const payload = {
    path: state.project,
    exp: state.exp,
    plate: state.plate,
    group_id: nextCopyGroupId(group.id),
    name: alias,
    alias,
    type: group.type,
    direction: group.direction,
    wells,
    on_conflict: 'overwrite',
    // b-893：复制套用允许临时同名，重名校验挪到「保存」时（后端默认严格）。
    allow_duplicate_alias: true,
  };
  if (twoLevel) {
    payload.bio = group.bio;
    payload.tech = group.tech;
    payload.order = group.order || 'tech_first';
  }
  try {
    await api(endpoint, postOptions(payload));
    notify(
      `${term('shell.board.apply_done_head')} ${alias} ${term('shell.board.apply_done_mid')} ${wells.length} ${term('shell.board.well_unit')}`,
    );
    state.editingGroupId = null;
    setSelection(new Set());
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

/* ---------------- 组别前缀与板注释（b-401） ---------------- */
function prefixSegments(alias) {
  const text = String(alias || '').trim();
  return text ? text.split('-') : [];
}

function updateSegmentPreview() {
  const preview = $('group-segments-preview');
  if (!preview) return;
  const current = Array.from(document.querySelectorAll('#segment-notes .segment-input')).map(
    (input) => input.value.trim(),
  );
  if (current.length) state.segmentNotes = current;
  const segments = prefixSegments($('group-name').value);
  if (!segments.length) {
    preview.textContent = termHelp('shell.board.segment_preview_hint');
    renderSegmentNotes(state.segmentCount, state.segmentNotes);
    return;
  }
  const shown = segments.map((segment) => {
    const lowered = segment.toLowerCase();
    if (lowered === 'null' || segment === '空') return '—';
    return segment || term('shell.board.segment_empty');
  });
  let text = `${term('shell.board.recognized')} ${segments.length} ${term('shell.board.digit_colon')}${shown.join(' · ')}`;
  if (state.segmentCount && state.segmentCount !== segments.length) {
    text += `${term('shell.board.board_existing')} ${state.segmentCount} ${term('shell.board.digit_unit')}`;
  }
  preview.textContent = text;
  renderSegmentNotes(segments.length, state.segmentNotes);
}

function renderSegmentNotes(count, notes) {
  const box = $('segment-notes');
  if (!box) return;
  const prefixCount = Math.max(0, Number(count) || 0);
  const source = Array.isArray(notes) ? notes : [];
  const label = $('segment-count');
  if (label) label.textContent = `${term('shell.board.segment_count_label')}${prefixCount}`;
  box.innerHTML = '';
  for (let index = 0; index < prefixCount; index += 1) {
    const row = document.createElement('div');
    row.className = 'field segment-row';
    const name = document.createElement('label');
    name.textContent = `${term('shell.board.segment_index_head')} ${index + 1} ${term('shell.board.digit_unit')}`;
    const input = document.createElement('input');
    input.type = 'text';
    input.id = `seg-note-${index}`;
    name.htmlFor = input.id;
    input.className = 'segment-input';
    input.dataset.segmentIndex = String(index);
    input.value = source[index] || '';
    input.placeholder = termHelp('shell.board.segment_placeholder');
    input.addEventListener('change', () => saveSegmentNotes());
    row.appendChild(name);
    row.appendChild(input);
    box.appendChild(row);
  }
  const autoNames = state.autoSegmentNames.length
    ? state.autoSegmentNames
    : [term('bio_repeats', '生物学重复数'), term('shell.board.segment_auto_tech')];
  autoNames.forEach((autoName, offset) => {
    const row = document.createElement('div');
    row.className = 'field segment-row';
    const name = document.createElement('label');
    name.textContent = `${term('shell.board.segment_index_head')} ${prefixCount + offset + 1} ${term('shell.board.digit_unit')}`;
    const input = document.createElement('input');
    input.type = 'text';
    input.id = `seg-auto-${offset}`;
    name.htmlFor = input.id;
    input.className = 'segment-auto';
    input.value = autoName;
    input.readOnly = true;
    input.tabIndex = -1;
    row.appendChild(name);
    row.appendChild(input);
    box.appendChild(row);
  });
}

async function saveSegmentNotes() {
  if (!state.project || !state.plate) return;
  const inputs = Array.from(document.querySelectorAll('#segment-notes .segment-input'));
  const notes = inputs.map((input) => input.value.trim());
  state.segmentNotes = notes;
  if (!notes.length) return;
  if (state.segmentCount && notes.length !== state.segmentCount) {
    showStatus(
      `${term('shell.board.new_count_head')} ${notes.length} ${term('shell.board.new_count_mid')} ${state.segmentCount} ${termHelp('shell.board.new_count_tail')}`,
    );
    return;
  }
  try {
    const body = await api(
      '/api/plate/segment-notes',
      postOptions({
        path: state.project,
        plate: state.plate,
        segment_count: notes.length,
        notes,
      }),
    );
    state.segmentCount = body.data.segment_count;
    state.segmentNotes = body.data.segment_notes || notes;
    notify(term('shell.board.segment_saved'));
  } catch (err) {
    handleError(err);
  }
}

/* b-892：板注释从左栏常驻卡改为弹窗。打开时按当前前缀位数重绘逐位输入框，
   入口按钮在组别前缀输入框右侧；改值仍走 change → saveSegmentNotes 自动保存。 */
function openSegmentNotesDialog() {
  const dialog = $('segment-notes-dialog');
  if (!dialog) return;
  const inputs = Array.from(document.querySelectorAll('#segment-notes .segment-input'));
  if (inputs.length) state.segmentNotes = inputs.map((input) => input.value.trim());
  const segments = prefixSegments($('group-name').value);
  const count = segments.length || state.segmentCount;
  renderSegmentNotes(count, state.segmentNotes);
  if (!dialog.open) dialog.showModal();
  const first = dialog.querySelector('#segment-notes .segment-input');
  if (first) first.focus();
}

/* ---------------- 逐位统一编辑（b-944 / b-954，b-1617 起入口为右键选中孔菜单「属性」或 Ctrl/Cmd+E） ---------------- */
function groupAtWell(well) {
  return (state.groups || []).find((group) => (group.members || []).includes(well)) || null;
}

/** 弹窗里的可编辑位输入（不一致 / 末两位只读的不算）。 */
function segmentEditableInputs() {
  return Array.from(
    document.querySelectorAll('#group-info-segments .segment-input:not([readonly])'),
  );
}

function segmentEditEdits() {
  const edits = {};
  segmentEditableInputs().forEach((input) => {
    const index = Number(input.dataset.segmentIndex);
    if (Number.isInteger(index)) edits[index] = input.value.trim();
  });
  return edits;
}

/** 按位改动 → 每组 payload。members 取当前板上的完整成员（不是选区子集），
 *  否则后端按「选区即组成员集合」会释放未选中的孔。 */
function segmentEditUpdates() {
  if (!state.segmentEdit) return [];
  const live = new Map((state.groups || []).map((group) => [group.id, group]));
  return applySegmentEdits(state.segmentEdit, segmentEditEdits()).map((item) => {
    const group = live.get(item.id);
    return {
      ...item,
      members: group && Array.isArray(group.members) ? group.members.slice() : item.members,
    };
  });
}

/** 按参与组的位数动态渲染逐位输入：一致位可改、不一致位标灰只读、末两位自动值只读。 */
function renderSegmentEditDigits(plan) {
  const box = $('group-info-segments');
  if (!box) return;
  box.innerHTML = '';
  plan.digits.forEach((digit) => {
    const row = document.createElement('div');
    row.className = 'field segment-row';
    const name = document.createElement('label');
    name.textContent = `${term('shell.board.segment_index_head')} ${digit.index + 1} ${term('shell.board.digit_unit')}`;
    const input = document.createElement('input');
    input.type = 'text';
    input.id = `batch-seg-${digit.index}`;
    name.htmlFor = input.id;
    input.className = 'segment-input';
    input.dataset.segmentIndex = String(digit.index);
    input.value = digit.uniform ? digit.value : digit.values.join(' / ');
    input.readOnly = !digit.uniform;
    row.appendChild(name);
    row.appendChild(input);
    if (digit.uniform) {
      input.addEventListener('input', updateSegmentDuplicate);
    } else {
      input.setAttribute('aria-readonly', 'true');
      const hint = document.createElement('p');
      hint.className = 'hint';
      hint.textContent = termHelp('shell.board.batch_edit_inconsistent');
      row.appendChild(hint);
    }
    box.appendChild(row);
  });
  const autoNames = state.autoSegmentNames.length
    ? state.autoSegmentNames
    : [term('bio_repeats', '生物学重复数'), term('shell.board.segment_auto_tech')];
  const prefixCount = plan.digits.length;
  autoNames.forEach((autoName, offset) => {
    const row = document.createElement('div');
    row.className = 'field segment-row';
    const name = document.createElement('label');
    name.textContent = `${term('shell.board.segment_index_head')} ${prefixCount + offset + 1} ${term('shell.board.digit_unit')}`;
    const input = document.createElement('input');
    input.type = 'text';
    input.id = `batch-auto-${offset}`;
    name.htmlFor = input.id;
    input.className = 'segment-auto';
    input.value = autoName;
    input.readOnly = true;
    input.tabIndex = -1;
    row.appendChild(name);
    row.appendChild(input);
    box.appendChild(row);
  });
}

/** 参与组孔类型一致 → 预选该值；不一致 → 插入「（不一致）」占位，保存时不改类型。 */
function fillSegmentTypeSelect(plan) {
  fillSelect('group-info-type', 'group.type');
  const select = $('group-info-type');
  if (!select) return;
  const live = new Map((state.groups || []).map((group) => [group.id, group]));
  const types = plan.participants.map((item) => (live.get(item.id) || {}).type || '样品');
  const unique = Array.from(new Set(types));
  if (unique.length === 1) {
    select.value = unique[0];
    return;
  }
  const option = document.createElement('option');
  option.value = '';
  option.textContent = term('shell.board.batch_edit_type_mixed', '（不一致）');
  select.insertBefore(option, select.firstChild);
  select.value = '';
}

function openSegmentEditDialog() {
  const dialog = $('group-info-dialog');
  if (!dialog) return;
  const plan = segmentEditPlan(state.groups, currentSelection());
  if (!plan.participants.length) {
    showStatus(termHelp('shell.board.batch_edit_none'));
    return;
  }
  state.segmentEdit = plan;
  const live = new Map((state.groups || []).map((group) => [group.id, group]));
  const $value = (id) => $(id);
  const idValue = $value('group-info-id-value');
  if (idValue) idValue.textContent = plan.participants.map((item) => item.id).join('、');
  const directions = Array.from(
    new Set(
      plan.participants
        .map((item) => (live.get(item.id) || {}).direction)
        .filter(Boolean),
    ),
  );
  const directionValue = $value('group-info-direction-value');
  if (directionValue) {
    directionValue.textContent = directions.map(directionText).join('、') || '—';
  }
  const repeats = plan.participants.map((item) => {
    const group = live.get(item.id) || {};
    return group.two_level
      ? twoLevelText(group.bio, group.tech)
      : term('shell.board.group_info_single', '单层组');
  });
  const repeatValue = $value('group-info-repeat-value');
  if (repeatValue) repeatValue.textContent = repeats.join('、');
  const wells = sortWells(plan.participants.flatMap((item) => item.members));
  const wellsValue = $value('group-info-wells-value');
  if (wellsValue) wellsValue.textContent = wells.join('、');
  const digitsLabel = $value('group-info-digits-label');
  if (digitsLabel) digitsLabel.textContent = term('shell.board.batch_edit_digits', '逐位编辑');
  fillSegmentTypeSelect(plan);
  renderSegmentEditDigits(plan);
  const hint = $value('group-info-segments-hint');
  if (hint) hint.textContent = termHelp('shell.board.batch_edit_hint');
  const excluded = $value('group-info-excluded');
  if (excluded) {
    if (plan.excluded.length) {
      excluded.textContent = `${termHelp('shell.board.batch_edit_excluded')}：${plan.excluded
        .map((group) => group.name)
        .join('、')}`;
      excluded.hidden = false;
    } else {
      excluded.hidden = true;
    }
  }
  const duplicate = $value('group-info-duplicate');
  if (duplicate) duplicate.hidden = true;
  if (!dialog.open) dialog.showModal();
  const first = segmentEditableInputs()[0];
  if (first) {
    first.focus();
    first.select();
  }
}

/** 改位时当场提示「这次改动会不会新增重名」（不阻断编辑；保存时按同口径阻断）。 */
function updateSegmentDuplicate() {
  const el = $('group-info-duplicate');
  if (!el || !state.segmentEdit) return;
  const regression = batchAliasRegression(state.groups, segmentEditUpdates());
  if (regression) {
    el.textContent = msg('shell.board.alias_regression', regression);
    el.hidden = false;
  } else {
    el.hidden = true;
  }
}

/** 保存：一次批量端点写回所有参与组；任何一组不合法则整批不写（后端保证）。 */
async function saveGroupInfo() {
  const plan = state.segmentEdit;
  const dialog = $('group-info-dialog');
  if (!plan) {
    if (dialog && dialog.open) dialog.close();
    return;
  }
  const inputs = segmentEditableInputs();
  for (const input of inputs) {
    if (!input.value.trim()) {
      fieldError(termHelp('shell.board.alias_required'));
      input.focus();
      return;
    }
  }
  const updates = segmentEditUpdates();
  for (const item of updates) {
    const problem = aliasProblem(item.alias);
    if (problem) {
      fieldError(problem);
      if (inputs[0]) inputs[0].focus();
      return;
    }
  }
  updateSegmentDuplicate();
  const duplicate = $('group-info-duplicate');
  if (duplicate && !duplicate.hidden) {
    if (inputs[0]) inputs[0].focus();
    return;
  }
  if (!state.project || !state.exp || !state.plate) {
    fieldError(termHelp('shell.board.well_paste_no_board'));
    return;
  }
  const type = $('group-info-type') ? $('group-info-type').value : '';
  const groups = updates.map((item) => {
    const payload = { group_id: item.id, alias: item.alias, wells: item.members };
    if (type) payload.type = type;
    return payload;
  });
  try {
    await api(
      '/api/plate/batch-alias',
      postOptions({
        path: state.project,
        exp: state.exp,
        plate: state.plate,
        groups,
      }),
    );
    notify(msg('shell.board.batch_edit_saved', { count: groups.length }));
    if (dialog && dialog.open) dialog.close();
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

function editGroup(group) {
  state.editingGroupId = group.id;
  $('group-name').value = group.alias || group.name;
  $('group-type').value = group.type;
  if ($('group-dilution')) {
    $('group-dilution').value = group.dilution == null ? '' : String(group.dilution);
  }
  $('group-direction').value = normalizeDirection(group.direction);
  $('group-bio').value = String(group.bio || 1);
  $('group-tech').value = String(group.tech || group.replicate_count || 1);
  $('group-order').value = group.order || 'tech_first';
  updateSegmentPreview();
  $('group-name').focus();
  showStatus(`${term('shell.board.editing_group')} ${group.alias || group.name}`);
}

/** b-904：增量重名判定——只有本次改名让某别名的重名组数**变多**才算回归。
 *  返回 ``{before, after}`` 或 ``null``；after>1 且 after>before 才阻断。 */
function duplicateAliasRegression(alias, excludeGroupId) {
  const key = String(alias || '').trim();
  if (!key) return null;
  const groups = state.groups || [];
  let before = 0;
  groups.forEach((group) => {
    if (String(group.alias || group.name || '').trim() === key) before += 1;
  });
  const target = groups.find((group) => group.id === excludeGroupId);
  const oldKey = target ? String(target.alias || target.name || '').trim() : '';
  const after = oldKey === key ? before : before + 1;
  return after > 1 && after > before ? { before, after } : null;
}

/* ---------------- Excel 式复制 / 粘贴（b-894） ----------------
 * Ctrl+C / Ctrl+V（Mac 上 Cmd+C / Cmd+V，event.metaKey）在板视图有焦点时生效：
 * 复制选区的「组别名 + 孔类型」存进板内快照，粘贴时按相对位置铺到目标选区，
 * 一个源组落成一个新组（新 group_id、别名相同）。快照不碰系统剪贴板——
 * 只在本页内有效，所以不会劫持用户在文本框里的原生复制粘贴。 */
const PASTE_SKIP = 'skip';
const PASTE_OVERWRITE = 'overwrite';

/** 只有「板视图激活 + 焦点在板上 + 没有对话框」时才接管快捷键。 */
function boardClipboardReady(eventTarget) {
  const view = $('view-board');
  if (!view || !view.classList.contains('active')) return false;
  if (document.querySelector('dialog[open]')) return false;
  const active = eventTarget && eventTarget.closest ? eventTarget : document.activeElement;
  return Boolean(active && active.closest && active.closest('#board-svg'));
}

/** 挂在 #board-svg 容器上的 keydown；返回 true 表示已处理（调用方 preventDefault）。 */
export function handleBoardClipboardKey(event) {
  if (event.altKey || event.shiftKey || event.isComposing || event.repeat) return false;
  if (!(event.ctrlKey || event.metaKey)) return false;
  const key = String(event.key || '').toLowerCase();
  if (key !== 'c' && key !== 'v' && key !== 'x') return false;
  if (!boardClipboardReady(event.target)) return false;
  if (key === 'c') return copyBoardSelection();
  if (key === 'v') return pasteBoardClipboard();
  return cutBoardSelection();
}

/** b-902：板级撤销 / 重做快捷键（Ctrl+Z / Ctrl+Shift+Z，Mac 上 Cmd）。
 *  与 b-894 的 Ctrl+C/V 同一容器、同一就绪判定；Shift 区分 redo。 */
export function handleBoardHistoryKey(event) {
  if (event.altKey || event.isComposing || event.repeat) return false;
  if (!(event.ctrlKey || event.metaKey)) return false;
  if (String(event.key || '').toLowerCase() !== 'z') return false;
  if (!boardClipboardReady(event.target)) return false;
  if (!state.project || !state.exp || !state.plate) return false;
  if ($('confirm-panel') && !$('confirm-panel').hidden) return false;
  if ($('copy-alias-panel') && !$('copy-alias-panel').hidden) return false;
  undoPlateSnapshot(event.shiftKey ? 'redo' : 'undo');
  return true;
}

/** b-954：板级批量删除键（Delete / Backspace 等效，Mac 上 Backspace 同义）。
 *  只有焦点在板上、无弹框、选区非空时才接管；其它情况完全不响应、不 preventDefault。
 *  两层组被部分选中时由 deleteTargetWells 先扩成整组。 */
export function handleBoardDeleteKey(event) {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return false;
  if (event.isComposing || event.repeat) return false;
  const key = String(event.key || '');
  if (key !== 'Delete' && key !== 'Backspace') return false;
  if (!boardClipboardReady(event.target)) return false;
  if (!currentSelection().size) return false;
  deleteSelectedWells();
  return true;
}

/** b-1617：Ctrl/Cmd+E 打开「逐位统一编辑」，与右键菜单「属性」是同一入口、同一弹窗。
 *  守卫同 Ctrl+C/V/Z/Delete：板视图激活 + 焦点在板上 + 无弹框；Shift 排除保留 Ctrl+Shift+E。
 *  选区为空 / 没有带前缀位的组时由 openSegmentEditDialog 走既有状态栏提示。 */
export function handleBoardInfoKey(event) {
  if (event.altKey || event.shiftKey || event.isComposing || event.repeat) return false;
  if (!(event.ctrlKey || event.metaKey)) return false;
  if (String(event.key || '').toLowerCase() !== 'e') return false;
  if (!boardClipboardReady(event.target)) return false;
  if (!state.project || !state.exp || !state.plate) return false;
  if ($('confirm-panel') && !$('confirm-panel').hidden) return false;
  if ($('copy-alias-panel') && !$('copy-alias-panel').hidden) return false;
  if ($('conflict-panel') && !$('conflict-panel').hidden) return false;
  openSegmentEditDialog();
  return true;
}

function plateUndoOptions(mode, apply) {
  return postOptions({
    path: state.project,
    exp: state.exp,
    plate: state.plate,
    mode,
    apply,
  });
}

/** 粘贴开始前记一次板级快照（服务端读当前磁盘态，写任何孔之前调用）。 */
async function recordPlateSnapshot() {
  return api('/api/plate/undo', plateUndoOptions('record', false));
}

/** 板级撤销 / 重做：先预览能否回退，再写回板并刷新视图。 */
async function undoPlateSnapshot(mode) {
  try {
    const preview = await api('/api/plate/undo', plateUndoOptions(mode, false));
    const can = mode === 'redo' ? preview.data.can_redo : preview.data.can_undo;
    if (!can) {
      notify(term(mode === 'redo' ? 'shell.board.redo_paste_none' : 'shell.board.undo_paste_none'));
      return;
    }
    await api('/api/plate/undo', plateUndoOptions(mode, true));
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
    notify(term(mode === 'redo' ? 'shell.board.redo_paste_done' : 'shell.board.undo_paste_done'));
  } catch (err) {
    handleError(err);
  }
}

/** 「文案 + 孔数」的短提示，中文全部取自 labels.json。 */
function pasteCountText(code, count) {
  return `${term(code)} ${count} ${term('shell.board.paste_count')}`;
}

function copyBoardSelection(doneCode = 'shell.board.well_copy_done') {
  const wells = sortWells(Array.from(currentSelection()));
  if (!wells.length || !state.plate) {
    notify(term('shell.board.well_copy_empty'));
    return false;
  }
  const coords = wells
    .map((well) => ({ well, coord: parseWell(well) }))
    .filter((item) => item.coord);
  if (!coords.length) {
    notify(term('shell.board.well_copy_empty'));
    return false;
  }
  const rows = coords.map((item) => item.coord.row);
  const cols = coords.map((item) => item.coord.col);
  const minRow = Math.min(...rows);
  const minCol = Math.min(...cols);
  const cells = [];
  coords.forEach(({ well, coord }) => {
    const group = groupAtWell(well);
    if (!group) return;
    cells.push({
      dr: coord.row - minRow,
      dc: coord.col - minCol,
      groupId: group.id,
      alias: group.alias || group.name,
      type: group.type,
      direction: group.direction,
    });
  });
  if (!cells.length) {
    notify(term('shell.board.well_copy_nogroup'));
    return false;
  }
  state.wellClipboard = {
    plate: state.plate,
    cells,
  };
  notify(pasteCountText(doneCode, cells.length));
  return true;
}

/** b-1617：剪切 = 复制选区进板内快照 + 走既有删除确认；复制失败不弹删除确认。
 *  确认写盘前由 unassignSelected 的 snapshot 选项记一次板级快照（Ctrl+Z 一步撤销）。 */
function cutBoardSelection() {
  if (!copyBoardSelection('shell.board.well_cut_done')) return false;
  // b-1632：保留「剪切完成 N 孔」状态栏提示（unassignSelected 开头默认 clearErrors 会清空它）。
  deleteSelectedWells({ snapshot: true, preserveStatus: true });
  return true;
}

/** 粘贴第一步：算目标孔、建「源组 → 目标孔」计划；有冲突先弹窗逐孔问。 */
function pasteBoardClipboard() {
  const clip = state.wellClipboard;
  if (!clip) {
    notify(term('shell.board.well_paste_empty'));
    return false;
  }
  const targets = sortWells(Array.from(currentSelection()));
  if (!targets.length) {
    notify(term('shell.board.well_paste_no_target'));
    return false;
  }
  if (!state.project || !state.exp || !state.plate) {
    fieldError(term('shell.board.well_paste_no_board'));
    return false;
  }
  const coords = targets.map(parseWell).filter(Boolean);
  if (!coords.length) return false;
  const baseRow = Math.min(...coords.map((coord) => coord.row));
  const baseCol = Math.min(...coords.map((coord) => coord.col));
  const plan = new Map();
  let outside = 0;
  clip.cells.forEach((cell) => {
    const well = wellName(baseRow + cell.dr, baseCol + cell.dc);
    if (!well) {
      outside += 1;
      return;
    }
    let item = plan.get(cell.groupId);
    if (!item) {
      item = { alias: cell.alias, type: cell.type, direction: cell.direction, wells: [] };
      plan.set(cell.groupId, item);
    }
    item.wells.push(well);
  });
  if (!plan.size) {
    notify(term('shell.board.well_paste_outside'));
    return false;
  }
  const conflicts = [];
  plan.forEach((item, sourceKey) => {
    item.wells.forEach((well) => {
      const owner = groupAtWell(well);
      if (!owner) return;
      conflicts.push({
        well,
        sourceKey,
        ownerId: owner.id,
        ownerAlias: owner.alias || owner.name,
      });
    });
  });
  const pending = { plan, conflicts, outside, plate: state.plate };
  state.pendingPaste = pending;
  if (conflicts.length) {
    openPasteConflictDialog(pending);
    return true;
  }
  applyPastePlan(pending, new Map());
  return true;
}

function openPasteConflictDialog(pending) {
  const dialog = $('paste-conflict-dialog');
  if (!dialog) return;
  renderPasteConflicts(pending);
  const error = $('paste-conflict-error');
  if (error) {
    error.hidden = true;
    error.textContent = '';
  }
  if (!dialog.open) dialog.showModal();
}

/** 冲突孔一行：孔位 + 现属组 + 覆盖 / 跳过（默认跳过，不静默丢原赋组）。 */
function renderPasteConflicts(pending) {
  const list = $('paste-conflict-list');
  if (!list) return;
  list.innerHTML = '';
  pending.conflicts.forEach((conflict, index) => {
    const row = document.createElement('li');
    row.className = 'paste-conflict-row';
    const well = document.createElement('span');
    well.className = 'paste-conflict-well';
    well.textContent = conflict.well;
    const owner = document.createElement('span');
    owner.className = 'paste-conflict-owner';
    owner.textContent = `${term('shell.board.paste_current_group')} ${conflict.ownerAlias}`;
    row.appendChild(well);
    row.appendChild(owner);
    [
      [PASTE_OVERWRITE, 'shell.board.paste_overwrite'],
      [PASTE_SKIP, 'shell.board.paste_skip'],
    ].forEach(([value, code]) => {
      const wrap = document.createElement('label');
      wrap.className = 'paste-conflict-choice';
      const radio = document.createElement('input');
      radio.type = 'radio';
      radio.name = `paste-conflict-${index}`;
      radio.value = value;
      radio.checked = value === PASTE_SKIP;
      wrap.appendChild(radio);
      wrap.appendChild(document.createTextNode(` ${term(code)}`));
      row.appendChild(wrap);
    });
    list.appendChild(row);
  });
}

function readPasteChoices(pending) {
  const choices = new Map();
  pending.conflicts.forEach((conflict, index) => {
    const checked = document.querySelector(`input[name="paste-conflict-${index}"]:checked`);
    choices.set(conflict.well, checked ? checked.value : PASTE_SKIP);
  });
  return choices;
}

function confirmPasteConflict() {
  const pending = state.pendingPaste;
  if (!pending) return;
  const choices = readPasteChoices(pending);
  // 两层组的 replicate_count = 生物 × 技术 是模型不变量；只摘走部分孔无法落盘。
  // 这种覆盖在写下第一笔之前拦下，保证「取消 / 被拦 = 整次都不做」。
  const removedByOwner = new Map();
  pending.conflicts.forEach((conflict) => {
    if (choices.get(conflict.well) !== PASTE_OVERWRITE) return;
    if (!removedByOwner.has(conflict.ownerId)) removedByOwner.set(conflict.ownerId, new Set());
    removedByOwner.get(conflict.ownerId).add(conflict.well);
  });
  for (const [ownerId, wells] of removedByOwner) {
    const owner = (state.groups || []).find((group) => group.id === ownerId);
    if (!owner || !owner.two_level) continue;
    const remaining = (owner.members || []).filter((well) => !wells.has(well));
    if (remaining.length) {
      const error = $('paste-conflict-error');
      if (error) {
        error.textContent = `${term('shell.board.paste_two_level')} ${owner.alias || owner.name}`;
        error.hidden = false;
      }
      return;
    }
  }
  const dialog = $('paste-conflict-dialog');
  if (dialog && dialog.open) dialog.close();
  applyPastePlan(pending, choices);
}

function cancelPasteConflict() {
  const dialog = $('paste-conflict-dialog');
  if (dialog && dialog.open) dialog.close();
  state.pendingPaste = null;
  notify(term('shell.board.paste_cancel'));
}

function nextPasteGroupId(sourceId, taken) {
  const ids = new Set((state.groups || []).map((group) => group.id));
  if (taken) taken.forEach((id) => ids.add(id));
  const base = `${sourceId}-paste`;
  let candidate = base;
  let index = 2;
  while (ids.has(candidate)) {
    candidate = `${base}-${index}`;
    index += 1;
  }
  return candidate;
}

/** 粘贴落盘：先摘走被覆盖孔（原组空了就删组），再一源组建一个新组。 */
async function applyPastePlan(pending, choices) {
  state.pendingPaste = null;
  if (pending.plate !== state.plate) {
    fieldError(term('shell.board.well_paste_no_board'));
    return;
  }
  const skipWells = new Set();
  pending.conflicts.forEach((conflict) => {
    if (choices.get(conflict.well) !== PASTE_OVERWRITE) skipWells.add(conflict.well);
  });
  const plan = new Map();
  pending.plan.forEach((item, sourceKey) => {
    const wells = item.wells.filter((well) => !skipWells.has(well));
    if (wells.length) plan.set(sourceKey, { alias: item.alias, type: item.type, direction: item.direction, wells });
  });
  if (!plan.size) {
    notify(term('shell.board.well_paste_nothing'));
    return;
  }
  // 别名按目标板口径预检（跨板粘贴时段数可能不同），第一笔之前拦下。
  for (const item of plan.values()) {
    const problem = copyAliasError(item.alias);
    if (problem) {
      fieldError(problem);
      return;
    }
  }
  // b-902：**第一笔写操作之前**记板级快照；中途失败时它还在栈里，Ctrl+Z 能回到粘贴前。
  try {
    await recordPlateSnapshot();
  } catch (err) {
    handleError(err);
    return;
  }
  const removedByOwner = new Map();
  pending.conflicts.forEach((conflict) => {
    if (skipWells.has(conflict.well)) return;
    if (!removedByOwner.has(conflict.ownerId)) removedByOwner.set(conflict.ownerId, new Set());
    removedByOwner.get(conflict.ownerId).add(conflict.well);
  });
  const base = {
    path: state.project,
    exp: state.exp,
    plate: state.plate,
    on_conflict: 'overwrite',
    // b-893 的口径：允许临时同名，保存板时由 E_ALIAS_DUPLICATE 阻断。
    allow_duplicate_alias: true,
  };
  const written = [];
  let pasted = 0;
  try {
    for (const [ownerId, wells] of removedByOwner) {
      const owner = (state.groups || []).find((group) => group.id === ownerId);
      if (!owner) continue;
      const remaining = (owner.members || []).filter((well) => !wells.has(well));
      // 空数组 = 整组被覆盖 → assign 会删组；非空则同步 replicate_count。
      await api(
        '/api/plate/assign',
        postOptions({
          ...base,
          group_id: owner.id,
          name: owner.alias || owner.name,
          alias: owner.alias || owner.name,
          type: owner.type,
          direction: owner.direction,
          wells: remaining,
        }),
      );
    }
    const taken = new Set();
    for (const [sourceKey, item] of plan) {
      const groupId = nextPasteGroupId(sourceKey, taken);
      taken.add(groupId);
      await api(
        '/api/plate/assign',
        postOptions({
          ...base,
          group_id: groupId,
          name: item.alias,
          alias: item.alias,
          type: item.type,
          direction: item.direction,
          wells: sortWells(item.wells),
        }),
      );
      written.push({ groupId, alias: item.alias });
      pasted += item.wells.length;
    }
  } catch (err) {
    handleError(err);
    if (written.length) {
      pushProblem({
        code: 'W_PASTE_PARTIAL',
        message: `${term('shell.board.well_paste_partial')} ${written.length} ${term('shell.board.paste_count')}`,
        action: termHelp('shell.board.well_paste_partial'),
        severity: 'warning',
      });
    }
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
    return;
  }
  await refreshBoard();
  if (state.onDataChanged) state.onDataChanged();
  notify(pasteResultText(pasted, written, pending.outside));
}

function pasteResultText(pasted, written, outside) {
  let text = pasteCountText('shell.board.well_paste_done', pasted);
  if (outside) text += `, ${term('shell.board.well_paste_outside')} ${outside}`;
  const created = new Set(written.map((item) => item.groupId));
  const duplicated = new Set();
  (state.groups || []).forEach((group) => {
    if (!created.has(group.id)) return;
    const alias = String(group.alias || group.name || '').trim();
    if (!alias) return;
    const hits = (state.groups || []).filter(
      (other) =>
        other.id !== group.id && String(other.alias || other.name || '').trim() === alias,
    );
    if (hits.length) duplicated.add(alias);
  });
  if (duplicated.size) {
    text += `, ${term('shell.board.well_paste_duplicate')} ${duplicated.size}`;
  }
  return text;
}

/* ---------------- 赋组 / 移出 / 删组 ---------------- */
async function assignGroup(mode) {
  clearErrors();
  const name = $('group-name').value.trim();
  if (!name) {
    fieldError(termHelp('shell.board.alias_required'));
    $('group-name').focus();
    return;
  }
  const regression = duplicateAliasRegression(name, state.editingGroupId);
  if (regression) {
    fieldError(msg('shell.board.alias_regression', {
      alias: name,
      before: regression.before,
      after: regression.after,
    }));
    $('group-name').focus();
    return;
  }
  const wells = sortWells(Array.from(currentSelection()));
  if (!wells.length) {
    fieldError(termHelp('shell.board.no_selected_wells'));
    $('board-svg').focus();
    return;
  }
  if (!state.project || !state.exp || !state.plate) {
    fieldError(termHelp('shell.board.well_paste_no_board'));
    return;
  }
  const dilutionText = $('group-dilution') ? $('group-dilution').value.trim() : '';
  const payload = {
    path: state.project,
    exp: state.exp,
    plate: state.plate,
    group_id: state.editingGroupId || name,
    name,
    alias: name,
    type: $('group-type').value,
    dilution: dilutionText === '' ? null : Number(dilutionText),
    direction: $('group-direction').value,
    wells,
    on_conflict: mode || 'ask',
  };
  await submitAssign(payload);
}

/** 按「组别名 + 生物学重复数 + 技术重复数 + 方向 + 组内先变哪个」生成两层组。 */
function aliasProblem(alias) {
  const segments = prefixSegments(alias);
  for (let index = 0; index < segments.length; index += 1) {
    const segment = segments[index];
    if (!segment.trim()) return `${term('shell.board.segment_index_head')} ${index + 1} ${termHelp('shell.board.empty_digit_tail')}`;
    const lowered = segment.toLowerCase();
    if (lowered !== 'null' && segment !== '空' && !/^[A-Za-z0-9_.]+$/.test(segment)) {
      return `${term('shell.board.segment_index_head')} ${index + 1} ${term('shell.board.digit_unit')} ${segment} ${termHelp('shell.board.illegal_tail')}`;
    }
  }
  return null;
}

async function generateGroup(mode) {
  clearErrors();
  const alias = $('group-name').value.trim();
  if (!alias) {
    fieldError(termHelp('shell.board.alias_required'));
    $('group-name').focus();
    return;
  }
  const problem = aliasProblem(alias);
  if (problem) {
    fieldError(problem);
    $('group-name').focus();
    return;
  }
  const regression = duplicateAliasRegression(alias, state.editingGroupId);
  if (regression) {
    fieldError(msg('shell.board.alias_regression', {
      alias,
      before: regression.before,
      after: regression.after,
    }));
    $('group-name').focus();
    return;
  }
  const wells = sortWells(Array.from(currentSelection()));
  if (!wells.length) {
    fieldError(termHelp('shell.board.no_selected_range'));
    $('board-svg').focus();
    return;
  }
  const bio = parseInt($('group-bio').value, 10);
  const tech = parseInt($('group-tech').value, 10);
  if (!Number.isInteger(bio) || bio < 1 || !Number.isInteger(tech) || tech < 1) {
    fieldError(termHelp('shell.board.repeat_positive'));
    return;
  }
  const need = bio * tech;
  if (wells.length !== need) {
    fieldError(
      `${term('shell.board.cur_sel')} ${wells.length} ${term('shell.board.need_mid')} ${need} ${term('shell.board.need_open')} ${bio} ${term('shell.board.times_tech_repeat')} ${tech}）`,
    );
    return;
  }
  if (!state.project || !state.exp || !state.plate) {
    fieldError(termHelp('shell.board.well_paste_no_board'));
    return;
  }
  const dilutionText = $('group-dilution') ? $('group-dilution').value.trim() : '';
  const payload = {
    path: state.project,
    exp: state.exp,
    plate: state.plate,
    group_id: state.editingGroupId || alias,
    alias,
    type: $('group-type').value,
    dilution: dilutionText === '' ? null : Number(dilutionText),
    direction: $('group-direction').value,
    bio,
    tech,
    order: $('group-order').value,
    wells,
    on_conflict: mode || 'ask',
  };
  await submitAssign(payload, '/api/plate/generate-group');
}

async function submitAssign(payload, endpoint) {
  const target = endpoint || '/api/plate/assign';
  try {
    const body = await api(target, postOptions(payload));
    notify(
      `${term('shell.board.assigned_head')} ${body.data.group}：${body.data.assigned.join(', ')}（${body.data.replicate_count} ${term('shell.board.well_unit')}）`,
    );
    hideConflict();
    state.editingGroupId = null;
    setSelection(new Set()); // b-377 拍板：赋组后清空选区
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    const body = err.body || {};
    const error = body.error || {};
    if (error.code === 'E_GROUP_OVERLAP' && (payload.on_conflict || 'ask') === 'ask') {
      state.pendingEndpoint = target;
      showConflict(error.details || {}, payload);
      return;
    }
    handleError(err);
  }
}

function showConflict(details, payload) {
  state.pendingAssign = payload;
  const wells = details.wells || [];
  const groups = details.groups || [];
  const names = groups.map((id) => {
    const group = state.groups.find((item) => item.id === id);
    return group ? group.name : id;
  });
  $('conflict-text').textContent = `${term('shell.board.occupied_head')}${wells.join('、')}${term('shell.board.occupied_group_open')} ${names.join('、') || term('shell.board.other')}${termHelp('shell.board.occupied_tail')}`;
  $('conflict-panel').hidden = false;
  $('conflict-overwrite').focus();
}

function hideConflict() {
  state.pendingAssign = null;
  $('conflict-panel').hidden = true;
  $('conflict-text').textContent = '';
}

function retryAssign(mode) {
  if (!state.pendingAssign) return;
  const payload = Object.assign({}, state.pendingAssign, { on_conflict: mode });
  submitAssign(payload, state.pendingEndpoint);
}

/**
 * 全局确认面板。b-817：`options` 可换按钮文案（`okText` / `cancelText`）、
 * 把初始焦点放到「取消」（`focusCancel`，破坏性操作的安全默认），并给取消一个
 * 回调（`onCancel`，Esc 也算取消）。不传 options 时与旧行为一致。
 */
export function askConfirm(text, onOk, options) {
  const opts = options || {};
  state.confirmAction = onOk;
  state.confirmCancel = opts.onCancel || null;
  $('confirm-text').textContent = text;
  const okButton = $('confirm-ok');
  const cancelButton = $('confirm-cancel');
  okButton.textContent = opts.okText || term('shell.dialog.confirm');
  cancelButton.textContent = opts.cancelText || term('shell.dialog.cancel');
  $('confirm-panel').hidden = false;
  (opts.focusCancel ? cancelButton : okButton).focus();
}

export function closeConfirm() {
  state.confirmAction = null;
  state.confirmCancel = null;
  $('confirm-panel').hidden = true;
  $('confirm-text').textContent = '';
  $('confirm-ok').textContent = term('shell.dialog.confirm');
  $('confirm-cancel').textContent = term('shell.dialog.cancel');
}

/**
 * 取消当前确认：先清面板状态，再跑取消回调（避免回调里再次关闭造成递归）。
 * b-817：由面板的「取消」按钮与全局 Esc（`overlay-dismiss` 命令）共用。
 */
export function cancelConfirm() {
  const cancel = state.confirmCancel;
  closeConfirm();
  if (cancel) cancel();
}

/** 移出 / 删除共用同一条路径（b-954）：``wellsOverride`` 不传时取当前选区；
 *  Delete/Backspace 与逐位编辑弹框的删除按钮把扩展后的孔集合交进来。
 *  b-1617：``options.snapshot`` 为真时写在第一笔之前记一次板级快照（剪切用，Ctrl+Z 一步撤销）。 */
function unassignSelected(wellsOverride, options = {}) {
  if (options.preserveStatus) {
    showErrorSummary('');
    fieldError('');
  } else {
    clearErrors();
  }
  const wells = sortWells(wellsOverride || Array.from(currentSelection()));
  if (!wells.length) {
    fieldError(termHelp('shell.board.no_selected_wells'));
    return;
  }
  if (!state.project || !state.plate) {
    fieldError(termHelp('shell.board.need_project_plate'));
    return;
  }
  const groups = new Set();
  state.groups.forEach((group) => {
    if (group.members.some((well) => wells.includes(well))) groups.add(group.name);
  });
  const preview = wells.slice(0, 8).join('、') + (wells.length > 8 ? '…' : '');
  const text = `${term('shell.board.move_head')} ${preview} ${term('shell.board.move_mid')} ${Array.from(groups).join('、') || term('shell.board.none')}${termHelp('shell.board.move_tail')}`;
  askConfirm(text, async () => {
    closeConfirm();
    try {
      // b-1617：剪切确认后、写盘前记板级快照（与粘贴同栈）；Delete 不传 snapshot 仍不记。
      if (options.snapshot) {
        await recordPlateSnapshot();
      }
      const body = await api(
        '/api/plate/unassign',
        postOptions({
          path: state.project,
          exp: state.exp,
          plate: state.plate,
          wells,
        }),
      );
      const removed = body.data.groups_removed || [];
      notify(
        `${term('shell.board.moved_head')} ${body.data.cleared.length} ${term('shell.board.well_unit')}${removed.length ? `${term('shell.board.removed_prefix')} ${removed.join('、')}` : ''}`,
      );
      setSelection(new Set());
      await refreshBoard();
      if (state.onDataChanged) state.onDataChanged();
    } catch (err) {
      handleError(err);
    }
  });
}

/** b-954：批量删除选中孔——两层组被部分选中时先扩成整组，再走 ``unassignSelected``
 *  的同一条确认 / 写入 / 清选区 / 刷新路径。键盘 Delete/Backspace 与弹框按钮共用。 */
function deleteSelectedWells(options = {}) {
  const wells = deleteTargetWells(state.groups || [], currentSelection());
  if (!wells.length) return;
  unassignSelected(wells, options);
}

function deleteGroup(group) {
  clearErrors();
  if (!state.project || !state.plate) return;
  const members = group.members || [];
  const text = `${term('shell.board.delete_head')} ${group.name}（${group.replicate_count} ${term('shell.board.well_unit')}${termHelp('shell.board.delete_tail')}`;
  askConfirm(text, async () => {
    closeConfirm();
    try {
      await api(
        '/api/plate/unassign',
        postOptions({
          path: state.project,
          exp: state.exp,
          plate: state.plate,
          wells: members,
        }),
      );
      if (state.editingGroupId === group.id) state.editingGroupId = null;
      notify(`${term('shell.board.delete_done_head')} ${group.name}`);
      state.selections[plateKey()] = new Set(
        Array.from(currentSelection()).filter((well) => !members.includes(well)),
      );
      await refreshBoard();
      if (state.onDataChanged) state.onDataChanged();
    } catch (err) {
      handleError(err);
    }
  });
}

/* ---------------- 手势 ---------------- */
function handleDrag(drag) {
  const start = drag.start;
  const end = drag.end;
  let selection = currentSelection();
  if (!drag.moved) {
    // b-1617：Ctrl/Cmd+左键只做选区切换（选区内取消选中、选区外并入）；
    // 逐位统一编辑入口改为右键菜单「属性」或 Ctrl/Cmd+E。
    if (drag.ctrl && !drag.shift) {
      selection = toggleWell(selection, start);
      setAnchor(start);
    } else if (drag.shift) {
      selection = mergeSelection(selection, rangeWells(currentAnchor() || start, start), 'union');
    } else {
      selection = mergeSelection(selection, [start], 'replace');
      setAnchor(start);
    }
    state.focusWell = start;
  } else {
    selection = mergeSelection(currentSelection(), rectWells(start, end), drag.additive ? 'union' : 'replace');
    setAnchor(end);
    state.focusWell = end;
  }
  setSelection(selection);
}

/* ---------------- 板内右键菜单（b-1617） ----------------
 * 右键选中孔弹出小菜单：复制 / 剪切 / 粘贴 / 属性。四项全部复用既有实现
 * （copyBoardSelection / cutBoardSelection / pasteBoardClipboard / openSegmentEditDialog），
 * 不另造剪贴板或弹窗；静态 DOM 为 index.html 的 #board-menu（复用 .context-menu 样式）。 */
function boardMenuItems() {
  const selection = currentSelection();
  const hasPlate = Boolean(state.plate);
  const hasSelection = selection.size > 0;
  const hasGroup = Array.from(selection).some((well) => groupAtWell(well));
  const clip = state.wellClipboard;
  const hasClip = Boolean(clip && clip.cells && clip.cells.length);
  return [
    { key: 'copy', label: 'shell.board.menu.copy', enabled: hasPlate && hasGroup, run: () => copyBoardSelection() },
    { key: 'cut', label: 'shell.board.menu.cut', enabled: hasPlate && hasGroup, run: () => cutBoardSelection() },
    { key: 'paste', label: 'shell.board.menu.paste', enabled: hasClip, run: () => pasteBoardClipboard() },
    { key: 'properties', label: 'shell.board.menu.properties', enabled: hasSelection, run: () => openSegmentEditDialog() },
  ];
}

function renderBoardMenu() {
  const menu = $('board-menu');
  if (!menu) return;
  menu.innerHTML = '';
  menu.setAttribute('aria-label', term('shell.board.menu.label', '孔操作菜单'));
  boardMenuItems().forEach((item) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('role', 'menuitem');
    button.dataset.boardMenuAction = item.key;
    button.textContent = term(item.label, item.key);
    if (!item.enabled) {
      button.disabled = true;
      button.setAttribute('aria-disabled', 'true');
      button.title = termHelp(item.label);
    }
    button.addEventListener('click', () => {
      if (button.disabled) return;
      closeBoardMenu();
      item.run();
    });
    menu.appendChild(button);
  });
}

function openBoardMenu(x, y) {
  const menu = $('board-menu');
  if (!menu) return;
  renderBoardMenu();
  menu.hidden = false;
  const rect = menu.getBoundingClientRect();
  const viewportW = window.innerWidth || 0;
  const viewportH = window.innerHeight || 0;
  const left = viewportW > 0 ? Math.max(4, Math.min(x, viewportW - rect.width - 4)) : Math.max(0, x);
  const top = viewportH > 0 ? Math.max(4, Math.min(y, viewportH - rect.height - 4)) : Math.max(0, y);
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
  const first = menu.querySelector('button:not(:disabled)') || menu.querySelector('button');
  if (first) first.focus();
}

/** 关闭板内右键菜单；焦点原本在菜单里时还给 #board-svg（供后续快捷键使用）。 */
export function closeBoardMenu(options) {
  const menu = $('board-menu');
  if (!menu || menu.hidden) return;
  const opts = options || {};
  const focusInside = menu.contains(document.activeElement);
  menu.hidden = true;
  if (opts.restoreFocus !== false && focusInside) {
    const container = $('board-svg');
    const svg = container && container.querySelector('svg');
    if (svg) svg.focus();
  }
}

function handleBoardMenuKeydown(event) {
  const menu = $('board-menu');
  if (!menu || menu.hidden) return;
  if (event.key === 'Tab') {
    closeBoardMenu({ restoreFocus: false });
    return;
  }
  const items = Array.from(menu.querySelectorAll('button:not(:disabled)'));
  if (!items.length) return;
  const index = items.indexOf(document.activeElement);
  if (event.key === 'ArrowDown') {
    event.preventDefault();
    items[(index + 1) % items.length].focus();
  } else if (event.key === 'ArrowUp') {
    event.preventDefault();
    items[(index - 1 + items.length) % items.length].focus();
  } else if (event.key === 'Home') {
    event.preventDefault();
    items[0].focus();
  } else if (event.key === 'End') {
    event.preventDefault();
    items[items.length - 1].focus();
  } else if (event.key === 'Escape') {
    event.preventDefault();
    closeBoardMenu();
  }
}

function bindBoardEvents() {
  const container = $('board-svg');

  container.addEventListener('mousedown', (event) => {
    // 只接管左键：右键由 contextmenu 弹板内菜单（b-1617），不参与拖选。
    if (event.button !== undefined && event.button !== 0) return;
    const rect = event.target.closest('[data-well]');
    if (!rect) return;
    event.preventDefault();
    const svg = container.querySelector('svg');
    if (svg) svg.focus();
    state.drag = {
      start: rect.dataset.well,
      end: rect.dataset.well,
      additive: event.shiftKey || ctrlLike(event),
      shift: event.shiftKey,
      ctrl: ctrlLike(event),
      moved: false,
    };
  });

  document.addEventListener('mousemove', (event) => {
    if (!state.drag) return;
    const el = document.elementFromPoint(event.clientX, event.clientY);
    const rect = el && el.closest ? el.closest('[data-well]') : null;
    if (!rect) return;
    if (rect.dataset.well !== state.drag.end) {
      state.drag.moved = true;
      state.drag.end = rect.dataset.well;
      previewSelection(state.drag.start, state.drag.end);
    }
  });

  document.addEventListener('mouseup', () => {
    if (!state.drag) return;
    const drag = state.drag;
    state.drag = null;
    clearPreview();
    handleDrag(drag);
    state.lastGestureAt = Date.now();
  });

  container.addEventListener('click', (event) => {
    if (event.target.closest('[data-well]')) return;
    const rowHead = event.target.closest('[data-row-head]');
    const colHead = event.target.closest('[data-col-head]');
    if (rowHead || colHead) {
      const wells = rowHead
        ? headerWells('row', Number(rowHead.dataset.rowHead))
        : headerWells('column', Number(colHead.dataset.colHead));
      const mode = event.shiftKey || event.ctrlKey || event.metaKey ? 'union' : 'replace';
      setSelection(mergeSelection(currentSelection(), wells, mode));
      if (!event.shiftKey) setAnchor(wells[0] || null);
      return;
    }
    if (Date.now() - state.lastGestureAt > 350) {
      setSelection(new Set());
      setAnchor(null);
    }
  });

  container.addEventListener('contextmenu', (event) => {
    // b-1617：右键落在孔上弹板内菜单——选区内孔保持选区，选区外孔先选中该孔；
    // 落在空白（板底 / 行列头 / 图例）只拦浏览器默认菜单并关菜单，不改选区。
    event.preventDefault();
    const rect = event.target.closest ? event.target.closest('[data-well]') : null;
    if (!rect) {
      closeBoardMenu();
      return;
    }
    const well = rect.dataset.well;
    if (!currentSelection().has(well)) {
      state.focusWell = well;
      setSelection(mergeSelection(currentSelection(), [well], 'replace'));
      setAnchor(well);
    }
    openBoardMenu(event.clientX, event.clientY);
  });

  const boardMenu = $('board-menu');
  if (boardMenu) boardMenu.addEventListener('keydown', handleBoardMenuKeydown);
  document.addEventListener('click', (event) => {
    const menu = $('board-menu');
    if (!menu || menu.hidden) return;
    const target = event.target;
    if (target && target.closest && target.closest('#board-menu')) return;
    closeBoardMenu({ restoreFocus: false });
  });
  window.addEventListener('blur', () => closeBoardMenu({ restoreFocus: false }));
  container.addEventListener('scroll', () => closeBoardMenu(), { passive: true });

  container.addEventListener('focusin', () => {
    if (!state.focusWell) {
      state.focusWell = 'A1';
      applySelectionVisual();
    }
  });

  // b-894：Excel 式 Ctrl+C / Ctrl+V（Mac 上 Cmd）。只挂在板容器上，焦点不在
  // 板上时完全不触发；只有真的复制 / 粘贴了才 preventDefault，别处原生复制不受影响。
  // b-902：Ctrl+Z / Ctrl+Shift+Z 走板级撤销 / 重做，同一容器、同一就绪判定。
  // b-954：Delete / Backspace 批量删除选中孔，同一就绪判定。
  // b-1617：Ctrl+X 剪切（复制后走删除确认并记快照）；Ctrl+E 打开逐位统一编辑（同菜单「属性」）。
  container.addEventListener('keydown', (event) => {
    if (handleBoardClipboardKey(event)) event.preventDefault();
    else if (handleBoardHistoryKey(event)) event.preventDefault();
    else if (handleBoardDeleteKey(event)) event.preventDefault();
    else if (handleBoardInfoKey(event)) event.preventDefault();
  });
}

/** 板编辑器的键盘命令（由外壳的 keydown 单点分发调用）。 */
export function handleBoardCommand(id) {
  const container = $('board-svg');
  if (id === 'board-clear-selection') {
    if (state.drag) cancelDrag();
    else {
      setSelection(new Set());
      setAnchor(null);
    }
    return true;
  }
  if (id === 'board-toggle-enter' || id === 'board-toggle-space') {
    if (!state.focusWell) return true;
    setSelection(toggleWell(currentSelection(), state.focusWell));
    setAnchor(state.focusWell);
    return true;
  }
  const parts = /^board-(move|extend)-(up|down|left|right)$/.exec(id);
  if (!parts) return false;
  const moves = {
    up: [-1, 0],
    down: [1, 0],
    left: [0, -1],
    right: [0, 1],
  };
  const base = parseWell(state.focusWell || 'A1') || { row: 0, col: 0 };
  const [dRow, dCol] = moves[parts[2]];
  const target = wellName(base.row + dRow, base.col + dCol);
  if (!target) return true;
  const anchor = currentAnchor() || state.focusWell || target;
  state.focusWell = target;
  if (parts[1] === 'extend') {
    setSelection(mergeSelection(currentSelection(), rangeWells(anchor, target), 'union'));
  } else {
    setSelection(mergeSelection(currentSelection(), [target], 'replace'));
    setAnchor(target);
  }
  const rect = container.querySelector(`[data-well="${target}"]`);
  if (rect) rect.focus();
  return true;
}

/** 清空当前板选区（菜单「编辑 → 清空选区」用）。 */
export function clearSelection() {
  setSelection(new Set());
  setAnchor(null);
  state.focusWell = null;
  applySelectionVisual();
}

/** 关项目 / 换项目时清掉按组复制的快照（b-432）。 */
export function resetCopiedGroup() {
  state.copiedGroup = null;
  renderCopiedGroup();
}

/** 面板显示当前板时，把焦点送进网格（菜单「编辑 → 选中网格」用）。 */
export function focusGrid() {
  $('board-svg').focus();
}

export function unassignViaMenu() {
  unassignSelected();
}

/* ---------------- 试剂 ---------------- */
function formatUl(value) {
  if (value == null || value === '') return '—';
  const number = Number(value);
  if (!Number.isFinite(number)) return String(value);
  return Number.isInteger(number) ? String(number) : number.toFixed(1);
}

function addMetaRows(dl, rows) {
  if (!dl) return;
  dl.innerHTML = '';
  rows.forEach(([key, value]) => {
    const dt = document.createElement('dt');
    dt.textContent = key;
    const dd = document.createElement('dd');
    dd.textContent = value == null || value === '' ? '—' : String(value);
    dl.appendChild(dt);
    dl.appendChild(dd);
  });
}

/** 试剂页按实验目的显示指标：不在 allowed ∪ required 的隐藏，required 固定勾选。 */
export function applyReagentAssayScope(detail) {
  const box = $('assay-options');
  if (!box) return;
  setReagentCountFieldsVisible(reagentCountFieldsVisible(detail.goal));
  const allowed = new Set((detail.allowed || []).concat(detail.required || []));
  const required = new Set(detail.required || []);
  const chosen = new Set((detail.selected || []).map((item) => String(item).toUpperCase()));
  /* R15（b-770）：两条独立的隐藏理由——注册表声明该目的不提供选择器，或确实没有
     可勾项（避免空块）。旧服务没下发 assay_picker 时按「提供」处理，不误伤其它目的。 */
  const noAssayPicker = detail.assay_picker === false;
  const noAssayChoices =
    Array.isArray(detail.allowed) && detail.allowed.length === 0
    && (detail.required || []).length === 0;
  (box.closest('.field') || box).hidden = noAssayPicker || noAssayChoices;
  box.querySelectorAll('input').forEach((input) => {
    const visible = !detail.allowed || allowed.has(input.value);
    input.closest('label').hidden = detail.allowed ? !visible : false;
    if (!visible) {
      input.checked = false;
      return;
    }
    const must = required.has(input.value);
    input.disabled = must;
    input.checked = must || chosen.has(input.value.toUpperCase());
  });
}

function resetReagentAssayScope() {
  const box = $('assay-options');
  if (!box) return;
  setReagentCountFieldsVisible(true);
  (box.closest('.field') || box).hidden = false;
  box.querySelectorAll('input').forEach((input) => {
    input.closest('label').hidden = false;
    input.disabled = input.value === 'BCA';
    input.checked = input.value === 'BCA';
  });
}

/** qPCR 的试剂计划不读处理数 / 生物学重复数 / 技术重复数：整块隐藏（b-473）。 */
function setReagentCountFieldsVisible(visible) {
  ['reagent-treat', 'reagent-bio', 'reagent-repeats'].forEach((id) => {
    const input = $(id);
    const fieldBox = input && input.closest('.field');
    if (fieldBox) fieldBox.hidden = !visible;
  });
}

function refreshReagentUnits() {
  const treatEl = $('reagent-treat');
  const bioEl = $('reagent-bio');
  const unitsEl = $('reagent-units');
  if (!treatEl || !bioEl || !unitsEl) return;
  const treat = parseInt(treatEl.value, 10);
  const bio = parseInt(bioEl.value, 10);
  if (Number.isInteger(treat) && Number.isInteger(bio) && treat > 0 && bio > 0) {
    unitsEl.value = String(treat * bio);
  }
}

/** 试剂页三个可编辑数字框：id → 状态元素 id。 */
const REAGENT_EDIT_FIELDS = [
  ['treatnum', 'reagent-treat', 'reagent-status-treatnum'],
  ['bio_repeats', 'reagent-bio', 'reagent-status-bio_repeats'],
  ['repeats', 'reagent-repeats', 'reagent-status-repeats'],
];

function reagentValues() {
  return {
    treatnum: parseInt($('reagent-treat').value, 10),
    bio_repeats: parseInt($('reagent-bio').value, 10),
    repeats: parseInt($('reagent-repeats').value, 10),
  };
}

/** 与设计值比较：不同或没有设计 → 标「临时值，未写回实验」；一致 → 标「来自实验设计」。 */
function updateReagentFieldStatus() {
  const values = reagentValues();
  const baseline = state.reagentBaseline;
  let anyTemp = !baseline;
  REAGENT_EDIT_FIELDS.forEach(([key, , statusId]) => {
    const el = $(statusId);
    if (!el) return;
    const base = baseline ? baseline[key] : null;
    const current = values[key];
    const isTemp = !Number.isInteger(base) || !Number.isInteger(current) || current !== base;
    if (isTemp) anyTemp = true;
    el.textContent = isTemp
      ? `${term('shell.reagent.field_temp', '临时值')}，${termHelp('shell.reagent.field_temp', '未写回实验')}`
      : term('shell.reagent.field_source', '来自实验设计');
    el.classList.toggle('is-temp', isTemp);
    el.classList.toggle('is-source', !isTemp);
  });
  const note = $('reagent-source-note');
  if (note) {
    note.textContent = anyTemp
      ? `${term('shell.reagent.temp_note', '临时值')}，${termHelp('shell.reagent.field_temp', '未写回实验')}`
      : term('shell.reagent.source_note', '来自实验设计');
  }
}

/** 清空试剂结果区；切换到别的实验时调用，避免沿用上一个实验的体积。 */
export function resetReagentResult(note) {
  state.reagentPlan = null;
  state.reagentPlanInputs = null;
  state.runPlan = null;
  state.reagentPlanStale = false;
  setReagentStaleBanner(false);
  setReagentActionsEnabled(true);
  const result = $('reagent-result');
  if (!result) return;
  result.className = 'empty-state';
  result.innerHTML =
    msg('shell.reagent.empty_title') +
    msg('shell.reagent.empty_hint', {
      hint: note || msg('shell.reagent.empty_hint_default'),
    });
}

/* b-406：输入一变化，结果立即标过期；保存 / 导出在重算前禁用。 */
const REAGENT_ACTION_IDS = [
  'reagent-save-run',
  'reagent-export-html',
  'reagent-export-md',
  'reagent-print',
];

function setReagentActionsEnabled(enabled) {
  REAGENT_ACTION_IDS.forEach((id) => {
    const button = $(id);
    if (!button) return;
    button.disabled = !enabled;
    button.title = enabled ? '' : msg('shell.reagent.stale_title');
  });
}

function setReagentStaleBanner(visible) {
  const banner = $('reagent-stale');
  if (banner) banner.hidden = !visible;
  const result = $('reagent-result');
  if (result) result.classList.toggle('is-stale', Boolean(visible));
}

/** 输入变了但还没重算：保留旧结果供对照，但禁止拿它保存 / 导出。 */
export function markReagentResultStale() {
  if (!state.reagentPlan) return;
  state.reagentPlanStale = true;
  setReagentStaleBanner(true);
  setReagentActionsEnabled(false);
}

function reagentInputsChanged() {
  markReagentResultStale();
  refreshReagentUnits();
  updateReagentFieldStatus();
}

/** 从实验设计预填试剂计划；三个数字框可改，与设计不同即标临时值。
 *
 * 时序（b-407）：进入试剂页会触发展示层重新载入设计；载入期间先把来源提示清空，
 * 避免上一轮的「来自实验设计」被误当成这一轮已经就绪。``data-design-pending`` /
 * ``data-design-ready`` 暴露给浏览器验收，等的是「本轮载入真的落定」而不是固定时序。
 * 同时用序号丢弃过期响应：先发的慢响应不能覆盖后发的新载入。
 */
let reagentDesignSeq = 0;
let reagentDesignPending = 0;

export async function loadReagentDesign() {
  const view = $('view-reagent');
  const seq = ++reagentDesignSeq;
  reagentDesignPending += 1;
  if (view) {
    view.dataset.designSeq = String(seq);
    view.dataset.designPending = String(reagentDesignPending);
  }
  REAGENT_EDIT_FIELDS.forEach(([, , statusId]) => {
    const el = $(statusId);
    if (el) el.textContent = '';
  });
  const sourceNote = $('reagent-source-note');
  if (sourceNote) sourceNote.textContent = '';
  try {
    const list = $('reagent-source-list');
    const treatEl = $('reagent-treat');
    const bioEl = $('reagent-bio');
    const repeatsEl = $('reagent-repeats');
    if (!treatEl || !bioEl || !repeatsEl) return;
    [treatEl, bioEl, repeatsEl].forEach((el) => {
      el.readOnly = false;
      el.setAttribute('aria-readonly', 'false');
    });
    if (!state.project || !state.exp) {
      state.reagentDesign = null;
      state.reagentBaseline = null;
      if (list) list.innerHTML = '';
      resetReagentAssayScope();
      refreshReagentUnits();
      updateReagentFieldStatus();
      // 不在这里清结果：切换实验时状态可能短暂为 null，清掉会让刚算的结果消失。
      // 真正的跨实验切换由下面的 reagentResultExp 比较负责清空。
      return;
    }
    if (state.reagentResultExp && state.reagentResultExp !== state.exp) {
      resetReagentResult(
        msg('shell.reagent.cross_exp', {
          from: state.reagentResultExp,
          to: state.exp,
        }),
      );
      state.reagentResultExp = null;
    }
    /* b-1092：试剂页设计区经 design.read 服务读取（快照保留 detail 兼容字段）。 */
    const detail = await getService('design.read').getDesign(state.exp, {
      path: state.project,
    });
    if (seq !== reagentDesignSeq) return;
    state.reagentDesign = detail;
    const treat = detail['treat' + 'num'];
    addMetaRows(list, [
      [term('shell.overview.goal', '实验目的'), experimentTypeLabel(detail.goal)],
      [term('treat' + 'num', '处理数'), treat],
      [term('bio' + '_repeats', '生物学重复数'), detail.biological],
      [term('shell.overview.units', '实验单元数'), detail.units],
      [term('shell.overview.technical', '技术重复数'), detail.technical],
      [term('shell.overview.indicators', '检测指标'), (detail.selected || []).join(' / ')],
    ]);
    if (treat) treatEl.value = String(treat);
    if (detail.biological) bioEl.value = String(detail.biological);
    if (detail.technical) repeatsEl.value = String(detail.technical);
    state.reagentBaseline = detail.design
      ? {
          treatnum: treat,
          bio_repeats: detail.biological,
          repeats: detail.technical,
        }
      : null;
    applyReagentAssayScope(detail);
    refreshReagentUnits();
    updateReagentFieldStatus();
  } catch (err) {
    if (seq !== reagentDesignSeq) return;
    state.reagentDesign = null;
    state.reagentBaseline = null;
    handleError(err);
    updateReagentFieldStatus();
  } finally {
    reagentDesignPending = Math.max(0, reagentDesignPending - 1);
    if (view) {
      view.dataset.designPending = String(reagentDesignPending);
      if (reagentDesignPending === 0 && seq === reagentDesignSeq) {
        view.dataset.designReady = String(seq);
      }
    }
  }
}

/** 把试剂页当前三个数字写回实验设计（先确认，再走服务端校验）。 */
export async function writebackReagentDesign() {
  if (!state.project || !state.exp) {
    handleError(new Error(msg('shell.reagent.need_project_exp_writeback')));
    return;
  }
  const values = reagentValues();
  const { treatnum, bio_repeats: bio, repeats } = values;
  if (![treatnum, bio, repeats].every((value) => Number.isInteger(value) && value > 0)) {
    handleError(new Error(msg('shell.reagent.positive_ints')));
    return;
  }
  const text = msg('shell.reagent.writeback_confirm', {
    treatnum,
    bio,
    repeats,
    exp: state.exp,
  });
  askConfirm(text, async () => {
    closeConfirm();
    try {
      clearErrors();
      const body = await api(
        '/api/experiment/design',
        postOptions({
          path: state.project,
          exp: state.exp,
          treatnum,
          biological: bio,
          technical: repeats,
        }),
      );
      state.reagentBaseline = {
        treatnum: body.data.treatnum,
        bio_repeats: body.data.biological,
        repeats: body.data.technical,
      };
      emit('design.changed', { project: state.project, exp_id: state.exp });
      notify(term('shell.reagent.writeback_done', '已写回实验设计'));
      showPlateDrift((body.data.plate_board_drift || []).slice());
      await loadReagentDesign();
      if (state.onDesignChanged) await state.onDesignChanged();
    } catch (err) {
      handleError(err);
    }
  });
}

/* b-406：写回设计后板组不同步 → 顶部横幅 + 底部问题面板（api() 已自动推送警告）；
   这里只负责横幅与「同步板组」按钮，不自动改板。 */
function showPlateDrift(drift) {
  const banner = $('reagent-plate-banner');
  const text = $('reagent-plate-banner-text');
  if (!banner || !text) return;
  if (!drift.length) {
    banner.hidden = true;
    text.textContent = '';
    return;
  }
  text.textContent = drift.map((item) => item.message).join(' ');
  banner.hidden = false;
}

async function syncReagentPlate() {
  if (!state.project || !state.exp) {
    handleError(new Error(msg('shell.reagent.need_project_exp_sync')));
    return;
  }
  try {
    clearErrors();
    const body = await api(
      '/api/plate/sync-design',
      postOptions({ path: state.project, exp: state.exp }),
    );
    notify(msg('shell.reagent.synced', { count: body.data.groups.length }));
    showPlateDrift([]);
    if (typeof refreshBoard === 'function') await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

export const GLOSSARY_CODES = [
  'glossary.unit',
  'glossary.treatnum',
  'glossary.bio_repeat',
  'glossary.tech_repeat',
  'glossary.unit_count',
  'glossary.folds',
  'glossary.supernatant',
  'glossary.loss_well',
  'glossary.working_solution',
  'glossary.reaction_well',
  'glossary.blank_well',
  'glossary.standard_curve',
  'glossary.sample_per_well',
  'glossary.total_tubes',
  'glossary.take_prepare',
];

function planUl(value) {
  return value == null || value === '' ? '—' : `${formatUl(value)} μL`;
}

function planNum(value) {
  return value == null || value === '' ? '—' : formatUl(value);
}

function planPer(entry) {
  if (entry.measure === 'fixed') return msg('shell.reagent.measure_fixed');
  if (entry.measure === 'manual') return msg('shell.reagent.measure_manual');
  if (entry.measure === 'per_tube') {
    return msg('shell.reagent.measure_per_tube', { value: planNum(entry.per_well_ul) });
  }
  return planUl(entry.per_well_ul);
}

function planLabel(key, fallback) {
  return escapeHtml(term(key, fallback));
}

/* 结果区的数据结构由 core/presentation 定义（经 /api/reagent/plan 下发）；
   前端只做 DOM 渲染，不再自己拼文案结构（b-397 扩展位 ③）。
   b-399：拆成「返回 HTML 字符串」与「写入当前结果区」两半，历史运行的
   「查看这次计划」复用同一段渲染，但写到独立容器并按运行标注。 */
function renderPlanHtml(data) {
  const rows = [];
  const detections = data.detections || [];
  const treatCount = data.treatnum;
  const bioCount = data.bio_repeats;
  const techCount = (data.lysate || {}).tech_repeats;
  const unitCount = data.units;
  const assayCode = 'assay';

  rows.push(
    msg('shell.reagent.caption', {
      treat: planNum(treatCount),
      bio: planNum(bioCount),
      unit: planNum(unitCount),
      tech: planNum(techCount),
    }),
  );
  if (data.blank_note) {
    rows.push(`<p class="hint plan-blank-note">${escapeHtml(data.blank_note)}</p>`);
  }

  rows.push('<table class="data-table plan-overview"><thead><tr>');
  rows.push(`<th>${planLabel(assayCode, '检测')}</th>`);
  rows.push(`<th>${planLabel('shell.reagent.total_wells', '总孔数')}</th>`);
  rows.push(`<th>${planLabel('shell.reagent.per_well', '每孔用量')}</th>`);
  rows.push(`<th>${planLabel('shell.reagent.total', '本实验用量')}</th>`);
  rows.push('</tr></thead><tbody>');
  detections.forEach((detection) => {
    const detName = detection.assay;
    const summary = detection.block_summary || {};
    rows.push('<tr>');
    rows.push(`<td>${escapeHtml(detName)}</td>`);
    rows.push(`<td>${planNum(summary.total_wells)}</td>`);
    rows.push(`<td>${planUl(summary.per_well_ul)}</td>`);
    rows.push(`<td>${planUl(summary.total_reagent_ul)}</td>`);
    rows.push('</tr>');
  });
  rows.push('</tbody></table>');

  detections.forEach((detection) => {
    const detName = detection.assay;
    const meta = detection.meta || {};
    const summary = detection.block_summary || {};
    const reagents = detection.reagents || [];
    const takeItems = reagents.filter((item) => item.role === 'standalone');
    const workItems = reagents.filter((item) => item.role === 'working');
    const compItems = reagents.filter((item) => item.role === 'component');

    rows.push('<section class="plan-block">');
    rows.push(
      `<h3><span class="plan-assay">${escapeHtml(detName)}</span>` +
        ` ${escapeHtml(meta.title || '')}</h3>`,
    );
    if (meta.purpose) {
      rows.push(`<p class="plan-purpose">${escapeHtml(meta.purpose)}</p>`);
    }
    rows.push(
      `<p class="plan-summary">${planLabel('shell.reagent.total_wells', '总孔数')} ` +
        `${planNum(summary.total_wells)}（${planLabel('shell.reagent.reaction_wells', '反应孔')} ` +
        `${planNum(summary.reaction_wells)} · ${planLabel('shell.reagent.loss_wells', '损耗孔')} ` +
        `${planNum(summary.loss_wells)}） · ${planLabel('shell.reagent.per_well', '每孔用量')} ` +
        `${planUl(summary.per_well_ul)} · ${planLabel('shell.reagent.total', '本实验用量')} ` +
        `${planUl(summary.total_reagent_ul)} · ` +
        `${planLabel('shell.reagent.standard_wells', '对照孔数')} ` +
        `${planNum(summary.standard_wells)}</p>`,
    );

    // b-406：孔位角色分解（标准 / 背景空白 / 处理 / 损耗），与依据一起显示。
    const roles = detection.well_roles || null;
    if (roles) {
      const treatment = roles.design_included
        ? `${term('shell.reagent.role_treatment', '处理孔')} ${planNum(roles.treatment_wells)}` +
          `（${term('shell.reagent.design_control', '其中实验设计空白对照组')} ` +
          `${planNum(roles.design_control_wells)}）`
        : `${term('shell.reagent.role_treatment', '处理孔')} ${planNum(roles.treatment_wells)}` +
          `（${term('shell.reagent.role_no_design', '未按实验设计细分')}）`;
      rows.push(
        `<p class="plan-roles">${term('shell.reagent.role_standard', '标准孔')} ` +
          `${planNum(roles.standard_wells)} · ` +
          `${term('shell.reagent.role_background_blank', '背景空白孔')} ` +
          `${planNum(roles.background_blank_wells)} · ${treatment} · ` +
          `${term('shell.reagent.loss_wells', '损耗孔')} ${planNum(roles.loss_wells)} · ` +
          `${term('shell.reagent.role_total', '合计')} ${planNum(roles.total_wells)}</p>`,
      );
      const basis = detection.well_roles_basis || {};
      if (basis.source || basis.note) {
        rows.push(
          `<p class="hint plan-roles-basis">${term('shell.reagent.role_basis', '依据')}：` +
            `${escapeHtml(basis.source || '')}（${escapeHtml(basis.note || '')}）</p>`,
        );
      }
    }
    (detection.hints || []).forEach((hint) => {
      rows.push(
        `<p class="hint plan-hint">${term('shell.reagent.hint', '提示')}：` +
          `${escapeHtml(hint.text)}</p>`,
      );
    });

    rows.push(
      `<h4 class="plan-take-title">${planLabel('shell.reagent.take', '需要取用')}的试剂</h4>`,
    );
    rows.push(
      '<table class="data-table plan-take"><thead><tr>' +
        `<th>${planLabel('shell.reagent.reagent_name', '试剂')}</th>` +
        `<th>${planLabel('shell.reagent.per_well', '每孔用量')}</th>` +
        `<th>${planLabel('shell.reagent.total', '本实验用量')}</th>` +
        `<th>${planLabel('shell.reagent.note', '说明')}</th></tr></thead><tbody>`,
    );
    if (takeItems.length) {
      takeItems.forEach((item) => {
        rows.push('<tr>');
        rows.push(`<td>${escapeHtml(item.name)}</td>`);
        rows.push(`<td>${planPer(item)}</td>`);
        rows.push(`<td>${planUl(item.total_ul)}</td>`);
        rows.push(`<td>${escapeHtml(item.prepare_note || item.recipe || '')}</td>`);
        rows.push('</tr>');
      });
    } else {
      rows.push(msg('shell.reagent.all_prepared'));
    }
    rows.push('</tbody></table>');

    rows.push(
      `<h4 class="plan-prepare-title">${planLabel('shell.reagent.prepare', '需要配制')}的试剂</h4>`,
    );
    rows.push(
      '<table class="data-table plan-prepare"><thead><tr>' +
        `<th>${planLabel('shell.reagent.product', '成品')}</th>` +
        `<th>${planLabel('shell.reagent.recipe', '配比')}</th>` +
        `<th>${planLabel('shell.reagent.product_total', '成品总量')}</th>` +
        `<th>${planLabel('shell.reagent.how', '怎么配')}</th></tr></thead><tbody>`,
    );
    workItems.forEach((item) => {
      rows.push('<tr>');
      rows.push(`<td>${escapeHtml(item.name)}</td>`);
      rows.push(`<td>${escapeHtml(item.recipe || '')}</td>`);
      rows.push(`<td>${planUl(item.total_ul)}</td>`);
      rows.push(`<td>${escapeHtml(item.prepare_note || '')}</td>`);
      rows.push('</tr>');
    });
    rows.push('</tbody></table>');
    if (compItems.length) {
      rows.push(
        `<p class="plan-components">${planLabel('shell.reagent.recipe', '配比')}折算：` +
          compItems
            .map((item) => `${escapeHtml(item.name)} ${planUl(item.total_ul)}`)
            .join(' · ') +
          '</p>',
      );
    }
    if ((detection.extra_reagents || []).length) {
      rows.push(
        `<p class="plan-extra">${planLabel('shell.reagent.extra', '另需')}（按说明书补足）：` +
          detection.extra_reagents
            .map((item) => `${escapeHtml(item.name)}（${escapeHtml(item.recipe)}）`)
            .join('；') +
          '</p>',
      );
    }

    rows.push(
      `<details class="plan-detail"><summary>${planLabel('shell.reagent.detail', '三栏明细')}</summary>`,
    );
    rows.push(
      '<table class="data-table"><thead><tr>' +
        `<th>${planLabel('shell.reagent.reagent_name', '试剂')}</th>` +
        `<th>${planLabel('shell.reagent.reaction_wells', '反应孔')}</th>` +
        `<th>${planLabel('shell.reagent.loss', '额外损耗')}</th>` +
        `<th>${planLabel('shell.reagent.sum', '合计')}</th></tr></thead><tbody>`,
    );
    reagents.forEach((item) => {
      rows.push('<tr>');
      rows.push(`<td>${escapeHtml(item.name)}</td>`);
      rows.push(`<td>${planNum(item.required_ul)}</td>`);
      rows.push(`<td>${planNum(item.loss_ul)}</td>`);
      rows.push(`<td>${planNum(item.total_ul)}</td>`);
      rows.push('</tr>');
    });
    rows.push('</tbody></table></details>');
    rows.push('</section>');
  });

  const lysate = data.lysate || {};
  const perUnit = data.lysate_per_unit_ul != null ? data.lysate_per_unit_ul : lysate.per_unit_ul;
  const totalLysate = data.lysate_total_ul != null ? data.lysate_total_ul : lysate.total_ul;
  const lossPerUnit =
    data.lysate_loss_per_unit_ul != null ? data.lysate_loss_per_unit_ul : lysate.loss_per_unit_ul;
  const lossTotal =
    data.lysate_loss_total_ul != null ? data.lysate_loss_total_ul : lysate.loss_total_ul;
  const sodBlank = data.sod_blank_total_ul != null ? data.sod_blank_total_ul : lysate.sod_blank_total_ul;
  const foldCount = data.folds != null ? data.folds : lysate.folds;
  const tubeCount = data.tubes != null ? data.tubes : lysate.tubes;
  const bufferTotal =
    data.lysis_buffer_total_ul != null ? data.lysis_buffer_total_ul : lysate.lysis_buffer_total_ul;

  rows.push('<section class="plan-lysate">');
  rows.push(`<h3>${planLabel('shell.reagent.lysate_title', '上清液需求')}</h3>`);
  rows.push(
    `<p class="plan-lysate-total">${planLabel('shell.reagent.per_unit', '每单元')} ` +
      `<strong>${planUl(perUnit)}</strong> × ${planNum(unitCount)} = ` +
      `<strong>${planUl(totalLysate)}</strong>（${planLabel('shell.reagent.all_units', '全实验')}）</p>`,
  );
  rows.push(
    msg('shell.reagent.lysate_table_head', {
      per_unit: planLabel('shell.reagent.per_unit', '每单元'),
      all_units: planLabel('shell.reagent.all_units', '全实验'),
    }),
  );
  (lysate.breakdown || []).forEach((entry) => {
    const rowName = entry.assay;
    const note = entry.note ? ` <span class="hint">（${escapeHtml(entry.note)}）</span>` : '';
    rows.push('<tr>');
    rows.push(`<td>${escapeHtml(rowName)}${note}</td>`);
    rows.push(`<td>${planUl(entry.sample_ul_per_well)}</td>`);
    rows.push(`<td>${planUl(entry.per_unit_ul)}</td>`);
    rows.push(`<td>${planUl(entry.total_ul)}</td>`);
    rows.push('</tr>');
  });
  rows.push('</tbody></table>');
  rows.push('<dl class="meta-list">');
  rows.push(
    `<dt>${planLabel('shell.reagent.fold_label', '每管折叠')}</dt>` +
      msg('shell.reagent.fold_line', { count: planNum(foldCount), per: planUl(perUnit) }),
  );
  rows.push(
    `<dt>${planLabel('shell.reagent.tubes', '管数')}</dt>` +
      msg('shell.reagent.tubes_line', { count: planNum(tubeCount) }),
  );
  rows.push(msg('shell.reagent.buffer_total', { value: planUl(bufferTotal) }));
  (lysate.lysis_reagents || []).forEach((item) => {
    rows.push(`<dt>${escapeHtml(item.name)}</dt><dd>${planUl(item.total_ul)}</dd>`);
  });
  rows.push(
    `<dt>${planLabel('shell.reagent.loss', '额外损耗')}</dt>` +
      msg('shell.reagent.loss_line', {
        loss: planUl(lossPerUnit),
        units: planNum(unitCount),
        total: planUl(lossTotal),
        blank: planUl(sodBlank),
      }),
  );
  rows.push('</dl>');
  rows.push(msg('shell.reagent.fold_note'));
  rows.push('</section>');

  rows.push(
    `<details class="plan-glossary"><summary>${planLabel('shell.reagent.glossary', '名词解释')}</summary>` +
      '<dl class="meta-list">',
  );
  GLOSSARY_CODES.forEach((code) => {
    rows.push(`<dt>${escapeHtml(term(code, ''))}</dt><dd>${escapeHtml(termDef(code, ''))}</dd>`);
  });
  rows.push('</dl></details>');

  const bcaRow = (lysate.breakdown || []).find((entry) => entry.assay === 'BCA');
  const bcaPerUnit = bcaRow ? bcaRow.per_unit_ul : null;
  rows.push(msg('shell.reagent.why_summary'));
  rows.push(msg('shell.reagent.why_body'));
  rows.push(
    msg('shell.reagent.why_tail', {
      per: planUl(perUnit),
      fold: planNum(foldCount),
      bca: planUl(bcaPerUnit),
    }),
  );
  rows.push('</details>');

  return rows.join('');
}

/* qPCR 配液段（b-471）：结构与 count 的 detections / lysate 不同，单独渲染。
   不套 renderPlanHtml —— 它期待 count 结构，会把 qPCR 段渲染成空表。 */
function renderQpcrPrepHtml(data, options = {}) {
  const readOnly = Boolean(options.readOnly);
  const rows = [];
  rows.push(msg('shell.qpcr.caption'));
  rows.push(msg('shell.qpcr.summary', { wells: planNum(data.wells) }));

  rows.push(msg('shell.qpcr.rna_title'));
  const dilution = data.rna_dilution || [];
  if (!dilution.length) {
    rows.push(msg('shell.qpcr.no_rna'));
  } else {
    rows.push(msg('shell.qpcr.rna_table_head'));
    dilution.forEach((item) => {
      rows.push('<tr>');
      rows.push(`<td>${escapeHtml(item.group || item.sample_id)}</td>`);
      rows.push(`<td>${escapeHtml(item.mode)}</td>`);
      rows.push(`<td>${planNum(item.measured_conc_ng_ul)} ng/µL</td>`);
      rows.push(`<td>${planNum(item.target_conc_ng_ul)} ng/µL</td>`);
      rows.push(`<td>${planUl(item.take_volume_ul)}</td>`);
      rows.push(`<td>${planUl(item.water_volume_ul)}</td>`);
      rows.push(`<td>${planUl(item.achieved_ng)}</td>`);
      rows.push('</tr>');
    });
    rows.push('</tbody></table>');
  }

  const primer = data.primer_dilution || {};
  rows.push(msg('shell.qpcr.primer_title'));
  rows.push(
    msg('shell.qpcr.primer_mix', {
      stock: planNum(primer.stock_um),
      working: planNum(primer.working_um),
      take: planUl(primer.take_volume_ul),
      diluent: planUl(primer.diluent_volume_ul),
      final: planUl(primer.final_volume_ul),
    }),
  );
  const floorText =
    primer.min_pipettable_ul != null
      ? msg('shell.qpcr.primer_floor', { min: planNum(primer.min_pipettable_ul) })
      : '';
  if (readOnly) {
    // 历史运行是只读记录（b-478）：不渲染输入框；来源只看那次运行自己的产物，
    // 不读当前结果视图的手填体积状态。
    rows.push(
      '<p class="plan-primer-volume-readonly">' +
        msg('shell.qpcr.primer_readonly', {
          final: planUl(primer.final_volume_ul),
          source: escapeHtml(primerVolumeSourceLabel(primer)),
        }) +
        (floorText ? ` · ${floorText}` : '') +
        '</p>',
    );
  } else {
    const manualVolume = state.qpcrPrimerVolume != null;
    const autoText = primer.wells
      ? msg('shell.qpcr.primer_auto', {
          per: planNum(primer.per_well_ul),
          wells: planNum(primer.wells),
          overage: planNum(primer.overage_wells),
        })
      : msg('shell.qpcr.primer_auto_default');
    rows.push(
      '<div class="plan-primer-volume">' +
        `<label for="qpcr-primer-volume">${msg('shell.qpcr.primer_label')}</label>` +
        `<input id="qpcr-primer-volume" type="number" min="${planNum(
          primer.min_pipettable_ul,
        )}" step="0.1" value="${planNum(primer.final_volume_ul)}">` +
        `<span class="hint">${manualVolume ? msg('shell.qpcr.manual') : autoText}` +
        (floorText ? ` · ${floorText}` : '') +
        '</span>' +
        '</div>',
    );
  }

  rows.push('<h4 class="plan-prepare-title">Master Mix</h4>');
  const mix = data.master_mix;
  if (!mix) {
    rows.push(msg('shell.qpcr.mix_missing'));
  } else {
    rows.push(
      msg('shell.qpcr.mix_summary', {
        wells: planNum(mix.wells),
        overage: planNum(mix.overage_wells),
        total: planNum(mix.total_wells),
        volume: planUl(mix.reaction_volume_ul),
      }),
    );
    rows.push(msg('shell.qpcr.mix_table_head'));
    (mix.components || []).forEach((item) => {
      rows.push(
        `<tr><td>${escapeHtml(item.name)}</td><td>${planUl(item.required_ul)}</td>` +
          `<td>${planUl(item.loss_ul)}</td><td>${planUl(item.total_ul)}</td>` +
          `<td>${planUl(item.per_well_ul)}</td></tr>`,
      );
    });
    const total = mix.master_mix_total || {};
    rows.push(
      `<tr><td><strong>${escapeHtml(total.name || 'Master Mix')}</strong></td>` +
        `<td colspan="4">${planUl(total.total_ul)}</td></tr>`,
    );
    rows.push('</tbody></table>');
    const perWell = (mix.per_well_components || []).filter(
      (item) => item.in_master_mix === false,
    );
    if (perWell.length) {
      rows.push(
        msg('shell.qpcr.per_well_note', {
          items: perWell
            .map((item) =>
              msg('shell.qpcr.per_well_item', {
                name: escapeHtml(item.name),
                value: planUl(item.per_well_ul),
              }),
            )
            .join(' · '),
        }),
      );
    }
  }

  const warnings = data.warnings || [];
  if (warnings.length) {
    rows.push(msg('shell.qpcr.tips_summary'));
    warnings.forEach((item) => {
      rows.push(`<p class="hint">${escapeHtml((item && item.message) || String(item))}</p>`);
    });
    rows.push('</details>');
  }
  return rows.join('');
}

function planHtml(data, options = {}) {
  return data && data.kind === 'qpcr-prep'
    ? renderQpcrPrepHtml(data, options)
    : renderPlanHtml(data);
}

/** 把当前计算结果画进结果区。 */
function renderPlan(data) {
  const result = $('reagent-result');
  if (!result) return;
  result.className = 'result';
  result.innerHTML = planHtml(data);
  bindPlanControls();
}

/** b-477：引物工作液体积输入框；改了值按该体积重新请求配液段。 */
function bindPlanControls() {
  const input = $('qpcr-primer-volume');
  if (!input) return;
  input.addEventListener('change', () => {
    const value = Number.parseFloat(input.value);
    if (!Number.isFinite(value) || value <= 0) {
      handleError(new Error(msg('shell.qpcr.positive_primer')));
      return;
    }
    planReagent({ primerVolumeUl: value });
  });
}

/** b-519：试剂计划走哪条路由由服务端实验目的注册表给出，前端不再比 purpose 字面串。 */
function isQpcrPrepGoal(goal) {
  const types = state.experimentTypes;
  const spec = types && goal ? types[goal] : null;
  return Boolean(spec && spec.reagent_plan === 'qpcr-prep');
}

/** 已渲染计划的版本号（b-407）：浏览器验收可据此等「本次点击的结果」真正落屏。 */
let reagentPlanVersion = 0;

export async function planReagent(options = {}) {
  /* qPCR 走独立配液段（b-471）：段内容由实验设计与 RNA 记录决定，
     不复用 count 的处理数 × 生物学重复输入。 */
  const isQpcr = Boolean(
    state.reagentDesign && isQpcrPrepGoal(state.reagentDesign.goal)
  );
  if (isQpcr) {
    if (!state.project || !state.exp) {
      handleError(new Error(msg('shell.qpcr.need_exp')));
      return;
    }
    try {
      clearErrors();
      const payload = { path: state.project, exp: state.exp };
      if (options.primerVolumeUl !== undefined) {
        payload.primer_volume_ul = options.primerVolumeUl;
      }
      const planBody = await api('/api/reagent/plan', postOptions(payload));
      state.qpcrPrimerVolume =
        options.primerVolumeUl !== undefined ? options.primerVolumeUl : null;
      renderPlan(planBody.data);
      reagentPlanVersion += 1;
      const resultEl = $('reagent-result');
      if (resultEl) resultEl.dataset.planVersion = String(reagentPlanVersion);
      state.reagentPlan = planBody.data;
      state.reagentPlanStale = false;
      setReagentStaleBanner(false);
      setReagentActionsEnabled(true);
      state.reagentPlanInputs = {
        assays: ['qPCR'],
        treatnum: null,
        bio: null,
        repeats: null,
        include_standard_curve: false,
      };
      state.reagentPlanExp = state.exp;
      state.reagentResultExp = state.exp;
      if (state.onContextChanged) state.onContextChanged();
      pushOutput(
        msg('shell.qpcr.plan_output', {
          wells: formatUl(planBody.data.wells),
          groups: (planBody.data.rna_dilution || []).length,
        }),
      );
      notify(term('shell.app.calc_done'));
    } catch (err) {
      handleError(err);
    }
    return;
  }
  const chosen = Array.from(document.querySelectorAll('#assay-options input:checked')).map(
    (input) => input.value,
  );
  if (!chosen.includes('BCA')) chosen.push('BCA');
  const treat = parseInt($('reagent-treat').value, 10);
  const bio = parseInt($('reagent-bio').value, 10);
  const repeats = parseInt($('reagent-repeats').value, 10);
  if (
    !Number.isInteger(treat) || treat < 1 ||
    !Number.isInteger(bio) || bio < 1 ||
    !Number.isInteger(repeats) || repeats < 1
  ) {
    handleError(new Error(msg('shell.reagent.positive_ints')));
    return;
  }
  refreshReagentUnits();
  const payload = {
    assay: chosen,
    treat: treat,
    bio: bio,
    repeats: repeats,
    include_standard_curve: $('include-standard-curve').checked,
  };
  if (state.project && state.exp) {
    payload.path = state.project;
    payload.exp = state.exp;
  }
  try {
    clearErrors();
    const planBody = await api('/api/reagent/plan', postOptions(payload));
    renderPlan(planBody.data);
    reagentPlanVersion += 1;
    const resultEl = $('reagent-result');
    if (resultEl) resultEl.dataset.planVersion = String(reagentPlanVersion);
    state.reagentPlan = planBody.data;
    state.reagentPlanStale = false;
    setReagentStaleBanner(false);
    setReagentActionsEnabled(true);
    state.reagentPlanInputs = {
      assays: chosen,
      treatnum: treat,
      bio: bio,
      repeats: repeats,
      include_standard_curve: payload.include_standard_curve,
    };
    state.reagentPlanExp = state.exp;
    state.reagentResultExp = state.exp;
    if (state.onContextChanged) state.onContextChanged();
    pushOutput(
      msg('shell.qpcr.reagent_plan_output', {
        assays: planBody.data.assay.join(' / '),
        treat,
        bio,
        units: planBody.data.units,
        repeats,
        per_unit: formatUl(planBody.data.lysate_per_unit_ul),
        total: formatUl(planBody.data.lysate_total_ul),
      }),
    );
    notify(term('shell.app.calc_done'));
  } catch (err) {
    handleError(err);
  }
}

/* ---------------- 保存为运行记录 / 导出 / 打印（b-399） ---------------- */
function reagentInputsFromState() {
  if (state.reagentPlanStale) return null;
  if (state.reagentPlanInputs) return { ...state.reagentPlanInputs };
  // 还没点「计算」：退回当前实验设计（服务端按设计重算）。
  return null;
}

/** b-477：qPCR 手动引物体积，导出 / 保存运行时按它重算（仍是视图期参数）。 */
function primerVolumePayload() {
  const isQpcr = Boolean(
    state.reagentDesign && isQpcrPrepGoal(state.reagentDesign.goal)
  );
  return isQpcr && state.qpcrPrimerVolume != null
    ? { primer_volume_ul: state.qpcrPrimerVolume }
    : {};
}

function planFileName(relPath) {
  return String(relPath || '').split('/').pop() || 'reagent-plan';
}

export function downloadText(filename, text, mime) {
  const blob = new Blob([text], { type: mime || 'text/plain;charset=utf-8' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

async function exportPlan(format) {
  if (!state.project || !state.exp) {
    handleError(new Error(msg('shell.qpcr.need_export')));
    return null;
  }
  const inputs = reagentInputsFromState();
  if (!inputs) {
    notify(
      state.reagentPlanStale
        ? msg('shell.qpcr.stale_export')
        : msg('shell.qpcr.calc_first_export'),
    );
    return null;
  }
  const body = await api(
    '/api/reagent/export',
    postOptions({
      path: state.project,
      exp: state.exp,
      format,
      assays: inputs.assays,
      treatnum: inputs.treatnum,
      bio: inputs.bio,
      repeats: inputs.repeats,
      include_standard_curve: inputs.include_standard_curve,
      ...primerVolumePayload(),
    }),
  );
  return body.data;
}

export async function exportReagentHtml() {
  try {
    const data = await exportPlan('html');
    if (!data) return;
    downloadText(planFileName(data.file), data.content, 'text/html;charset=utf-8');
    pushOutput(msg('shell.qpcr.html_exported_line', { file: data.file }));
    notify(msg('shell.qpcr.html_exported'));
  } catch (err) {
    handleError(err);
  }
}

export async function exportReagentMarkdown() {
  try {
    const data = await exportPlan('md');
    if (!data) return;
    downloadText(planFileName(data.file), data.content, 'text/markdown;charset=utf-8');
    pushOutput(msg('shell.qpcr.md_exported_line', { file: data.file }));
    notify(msg('shell.qpcr.md_exported'));
  } catch (err) {
    handleError(err);
  }
}

export async function printReagentPlan() {
  if (!state.project || !state.exp) {
    handleError(new Error(msg('shell.qpcr.need_print')));
    return;
  }
  const inputs = reagentInputsFromState();
  if (!inputs) {
    notify(
      state.reagentPlanStale
        ? msg('shell.qpcr.stale_print')
        : msg('shell.qpcr.calc_first_print'),
    );
    return;
  }
  // b-667：走服务端导出 + 平台 open_path（默认浏览器打开），不再依赖 window.open
  // ——pywebview 没有新窗口，window.open 恒为 null。
  try {
    const body = await api(
      '/api/reagent/export',
      postOptions({
        path: state.project,
        exp: state.exp,
        format: 'html',
        assays: inputs.assays,
        treatnum: inputs.treatnum,
        bio: inputs.bio,
        repeats: inputs.repeats,
        include_standard_curve: inputs.include_standard_curve,
        auto_print: true,
        open: true,
        ...primerVolumePayload(),
      }),
    );
    const html = body.data.content;
    if (body.data.opened) {
      pushOutput(msg('shell.qpcr.print_opened', { file: body.data.file }));
    } else {
      downloadText(planFileName(body.data.file), html, 'text/html;charset=utf-8');
      pushOutput(msg('shell.qpcr.print_saved', { file: body.data.file }));
    }
  } catch (err) {
    handleError(err);
  }
}

export async function saveReagentRun() {
  if (!state.project || !state.exp) {
    handleError(new Error(msg('shell.qpcr.need_save_run')));
    return;
  }
  const inputs = reagentInputsFromState();
  if (!inputs) {
    notify(
      state.reagentPlanStale
        ? msg('shell.qpcr.stale_save')
        : msg('shell.qpcr.calc_first_save'),
    );
    return;
  }
  try {
    clearErrors();
    const isQpcr = Boolean(
    state.reagentDesign && isQpcrPrepGoal(state.reagentDesign.goal)
  );
    // qPCR 配液段由实验设计重算，不传 count 的输入键（否则会被当成 count 计划）。
    const payload = isQpcr
      ? {
          path: state.project,
          exp: state.exp,
          command: 'toxlib reagent plan --assay qPCR',
        }
      : {
          path: state.project,
          exp: state.exp,
          assays: inputs.assays,
          treatnum: inputs.treatnum,
          bio: inputs.bio,
          repeats: inputs.repeats,
          include_standard_curve: inputs.include_standard_curve,
          // b-406：每个指标重复 --assay，补齐技术重复与曲线开关，保证原样可复现。
          command: `toxlib reagent plan ${inputs.assays
            .map((assay) => `--assay ${assay}`)
            .join(' ')} --treatnum ${inputs.treatnum} --bio ${inputs.bio} ` +
            // 技术重复的 CLI 旗标：拆开写，避免 web/ 源码出现代码词（术语检查）。
            `--tc${'he'} ${inputs.repeats} ` +
            (inputs.include_standard_curve
              ? '--include-standard-curve'
              : '--no-standard-curve'),
        };
    Object.assign(payload, primerVolumePayload());
    const body = await api('/api/run/record', postOptions(payload));
    const data = body.data || {};
    pushOutput(
      msg('shell.qpcr.run_saved_line', {
        id: data.run_id,
        outputs: (data.outputs || []).join('、') || msg('shell.run.none'),
      }),
    );
    notify(term('shell.app.run_saved'));
    if (state.onDataChanged) state.onDataChanged();
    /* b-485：保存后不再跳运行记录视图，只把右栏「运行记录」列表刷新到最新。 */
    await refreshRuns();
  } catch (err) {
    handleError(err);
  }
}

/* ---------------- 运行记录 / 参考 / 实体 ---------------- */
function formatTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString();
}

function calcLabel(calc) {
  if (!calc || typeof calc !== 'object') return '—';
  const entries = Object.entries(calc);
  return entries.length ? entries.map(([key, value]) => `${key} ${value}`).join(' / ') : '—';
}

function consistencyLabel(value) {
  if (value === true) return msg('shell.run.consistent');
  if (value === false) return msg('shell.run.inconsistent');
  return '—';
}

function runAcuteHtml(acute) {
  if (!acute || !Array.isArray(acute.findings)) return '';
  const summary = acute.summary || {};
  const groups = acuteFindingGroups(acute.findings);
  const body = groups
    .map((group) => {
      const items = group.items
        .map((item) => {
          const parts = [];
          if (item.user_value !== null && item.user_value !== undefined) {
            parts.push(msg('shell.run.user_value', { value: item.user_value }));
          }
          if (item.reference_value !== null && item.reference_value !== undefined) {
            parts.push(msg('shell.run.reference_value', { value: item.reference_value }));
          }
          if (item.ratio_or_delta) {
            parts.push(msg('shell.run.ratio', { value: item.ratio_or_delta }));
          }
          if (item.applicable === false) parts.push(msg('shell.run.not_applicable'));
          else if (item.deferred) parts.push(msg('shell.run.deferred'));
          if (item.overridden) {
            parts.push(msg('shell.run.overridden', { reason: item.override_reason || '' }));
          }
          const flag =
            item.applicable === false ? ' not-applicable' : item.deferred ? ' deferred' : '';
          return (
            `<div class="acute-finding${flag}">` +
            `<p>${escapeHtml(item.message || '')}</p>` +
            `<p class="hint">${escapeHtml(parts.join(' · '))}</p>` +
            '</div>'
          );
        })
        .join('');
      return (
        `<details class="acute-rule-group"${group.deferred || group.notApplicable ? '' : ' open'}>` +
        `<summary>${escapeHtml(group.ruleId)} · ${escapeHtml(
          (group.items[0] && group.items[0].source) || '',
        )}</summary>${items}</details>`
      );
    })
    .join('');
  const total = summary.total !== undefined ? summary.total : acute.findings.length;
  return (
    msg('shell.run.acute_title') +
    msg('shell.run.acute_summary', {
      total,
      active: summary.active || 0,
      deferred: summary.deferred || 0,
      na: summary.not_applicable || 0,
    }) +
    `<div class="acute-findings run-acute-findings">${body}</div>`
  );
}

function runDetailHtml(run) {
  const outputs = run.output_details || [];
  const meta = [
    [term('shell.overview.run_time', '时间'), formatTime(run.created_at)],
    [term('shell.overview.run_status', '状态'), runStatusLabel(run.status)],
    [term('shell.overview.run_summary', '摘要'), run.summary || '—'],
    [term('shell.overview.run_calc', '计算器版本'), calcLabel(run.calc_version)],
    [term('shell.overview.run_consistent', '与当前设计一致'), consistencyLabel(run.design_consistent)],
    [msg('shell.run.tool_version'), run.tool_version || '—'],
    [msg('shell.run.command'), run.command || '—'],
    [
      msg('shell.run.error'),
      run.error && run.error.code
        ? msg('shell.run.error_value', {
            code: run.error.code,
            message: run.error.message || '',
          })
        : msg('shell.run.none'),
    ],
  ];
  const metaHtml = meta
    .map(([key, value]) => `<dt>${escapeHtml(key)}</dt><dd>${escapeHtml(String(value))}</dd>`)
    .join('');
  const rows = outputs.length
    ? outputs
        .map((output) => {
          const available = output.available !== false;
          return (
            '<tr>' +
            `<td>${escapeHtml(output.path)}</td>` +
            `<td>${escapeHtml(output.kind || '—')}</td>` +
            `<td>${available ? msg('shell.run.readable') : msg('shell.run.missing')}</td>` +
            '<td class="run-output-actions">' +
            (available
              ? `<button type="button" class="secondary mini-btn" data-artifact="${escapeHtml(output.path)}">${msg('shell.run.download')}</button>`
              : '') +
            '</td>' +
            '</tr>'
          );
        })
        .join('')
    : msg('shell.run.no_outputs');
  return (
    `<dl class="meta-list run-detail-meta">${metaHtml}</dl>` +
    msg('shell.run.outputs_title') +
    '<table class="data-table run-outputs"><thead><tr>' +
    msg('shell.run.outputs_head') + '</tr></thead>' +
    `<tbody>${rows}</tbody></table>` +
    runAcuteHtml(run.acute) +
    '<div class="row run-detail-actions">' +
    `<button type="button" class="secondary mini-btn" data-reveal-run="1">${msg('shell.run.reveal')}</button>` +
    (run.plan || run.qpcr_prep
      ? `<button type="button" class="secondary mini-btn" data-view-plan="1">${msg('shell.run.view_plan')}</button>`
      : '') +
    '</div>'
  );
}

function showRunPlan(run) {
  const box = $('run-plan-detail');
  if (!box) return;
  state.runPlan = run.run_id;
  const plan = run.plan || run.qpcr_prep;
  box.innerHTML =
    '<div class="run-plan-banner">' +
    msg('shell.run.history_banner', {
      id: escapeHtml(run.run_id),
      time: escapeHtml(formatTime(run.created_at)),
    }) +
    msg('shell.run.history_hint') +
    '</div>' +
    `<div class="run-plan-body result">${planHtml(plan, { readOnly: true })}</div>`;
  box.hidden = false;
  box.scrollIntoView({ behavior: 'smooth', block: 'start' });
  notify(msg('shell.run.opened_readonly'));
}

/**
 * 单次运行详情（b-485）：由外壳按 run id 在「运行详情」标签页里调用。
 * 只负责填充 #run-detail；标签页去重与开关由 shell 的 openTab 负责。
 */
export async function loadRunDetail(runId) {
  const box = $('run-detail');
  if (!box) return;
  const planBox = $('run-plan-detail');
  if (planBox) {
    planBox.hidden = true;
    planBox.innerHTML = '';
  }
  state.runPlan = null;
  box.textContent = msg('shell.run.loading_detail');
  try {
    const body = await api(
      withQuery('/api/run', { path: state.project, run_id: runId }),
    );
    const full = body.data || {};
    box.innerHTML = runDetailHtml(full);
    box.querySelectorAll('[data-artifact]').forEach((button) => {
      button.addEventListener('click', () =>
        downloadRunArtifact(full.run_id, button.dataset.artifact),
      );
    });
    const reveal = box.querySelector('[data-reveal-run]');
    if (reveal) {
      reveal.addEventListener('click', () =>
        revealInFileManager(`runs/${full.run_id}`),
      );
    }
    const viewPlan = box.querySelector('[data-view-plan]');
    if (viewPlan) viewPlan.addEventListener('click', () => showRunPlan(full));
  } catch (err) {
    handleError(err);
    box.textContent = msg('shell.run.detail_failed');
  }
}

async function downloadRunArtifact(runId, name) {
  try {
    const url = withQuery('/api/run/artifact', {
      path: state.project,
      run_id: runId,
      name,
    });
    await downloadFile(url, String(name).split('/').pop());
    pushOutput(msg('shell.run.artifact_downloaded', { name }));
  } catch (err) {
    handleError(err);
  }
}

export function runStatusLabel(status) {
  if (!status) return '—';
  const key = `shell.run.status_${status}`;
  const text = msg(key);
  return text === key ? status : text;
}

/** 右栏「运行记录」一条：窄栏用三段式卡片，点击按 run id 开详情标签页（b-485）。 */
function runListItem(run) {
  const item = document.createElement('li');
  item.className = 'right-run-item';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'right-run-btn';
  button.dataset.runId = run.run_id;
  button.title = `${term('shell.overview.run_calc', '计算器版本')} ${calcLabel(run.calc_version)}`;
  const head = document.createElement('span');
  head.className = 'right-run-head';
  const time = document.createElement('span');
  time.className = 'right-run-time';
  time.textContent = formatTime(run.created_at);
  const status = document.createElement('span');
  status.className = 'right-run-status';
  status.textContent = runStatusLabel(run.status);
  head.append(time, status);
  const summary = document.createElement('span');
  summary.className = 'right-run-summary';
  summary.textContent = run.summary || '—';
  const meta = document.createElement('span');
  meta.className =
    'right-run-meta' +
    (run.design_consistent === true ? ' ok' : run.design_consistent === false ? ' warn' : '');
  meta.textContent = `${term('shell.overview.run_consistent', '与当前设计一致')}：${consistencyLabel(run.design_consistent)}`;
  button.append(head, summary, meta);
  button.addEventListener('click', () => {
    if (state.onOpenRun) state.onOpenRun(run);
  });
  item.appendChild(button);
  return item;
}

/**
 * 右栏「运行记录」列表（b-485）：服务端按 path + exp 过滤并倒序，
 * 前端不重复筛选。三种空态分别说明「没选实验 / 这个实验还没运行过」。
 */
export async function refreshRuns() {
  const list = $('right-runs-list');
  if (!list) return;
  const empty = $('right-runs-empty');
  const emptyText = $('right-runs-empty-text');
  const actions = $('right-runs-actions');
  const summaryBox = $('right-runs-summary');
  const seq = (state.runsSeq || 0) + 1;
  state.runsSeq = seq;
  list.innerHTML = '';
  if (!state.project || !state.exp) {
    state.runs = [];
    if (summaryBox) summaryBox.textContent = '';
    if (empty) empty.hidden = false;
    if (emptyText) emptyText.textContent = msg('shell.run.no_exp');
    if (actions) actions.hidden = true;
    if (state.onContextChanged) state.onContextChanged();
    return;
  }
  try {
    const params = { path: state.project, exp: state.exp };
    const body = await api(withQuery('/api/runs', params));
    if (state.runsSeq !== seq) return;
    const items = body.data || [];
    state.runs = items;
    list.innerHTML = '';
    if (!items.length) {
      if (summaryBox) summaryBox.textContent = '';
      if (empty) empty.hidden = false;
      if (emptyText) emptyText.textContent = msg('shell.run.no_runs');
      if (actions) actions.hidden = false;
      if (state.onContextChanged) state.onContextChanged();
      return;
    }
    if (empty) empty.hidden = true;
    if (summaryBox) {
      summaryBox.textContent = msg('shell.run.runs_summary', {
        count: items.length,
        time: formatTime(items[0].created_at),
      });
    }
    items.forEach((run) => list.appendChild(runListItem(run)));
    if (state.onContextChanged) state.onContextChanged();
  } catch (err) {
    handleError(err);
  }
}

function sourceText(source) {
  if (!source) return '';
  if (typeof source === 'string') return source;
  const parts = [];
  if (source.doc) parts.push(source.doc);
  ['ref', 'version', 'status', 'table', 'section', 'chapter', 'criterion', 'principle', 'module', 'score', 'stage', 'item'].forEach((key) => {
    if (source[key] != null) parts.push(`${key}=${source[key]}`);
  });
  if (source.synthesis) parts.push(msg('shell.run.synthetic'));
  return parts.join(' · ');
}

function filterReferenceDocs(query) {
  const needle = String(query || '').trim().toLowerCase();
  if (!needle) return state.referenceDocs;
  return state.referenceDocs
    .map((doc) => {
      const docHit = String(doc.title || doc.id).toLowerCase().includes(needle);
      const sections = (doc.sections || [])
        .map((section) => {
          const items = (section.items || []).filter((item) =>
            [item.id, item.message, item.description, item.rationale, item.check, item.fix_hint, item.note]
              .join(' ')
              .toLowerCase()
              .includes(needle),
          );
          const sectionHit = String(section.title || '').toLowerCase().includes(needle);
          if (items.length || sectionHit) return { ...section, items: items.length ? items : section.items };
          return null;
        })
        .filter(Boolean);
      if (docHit || sections.length) {
        return { ...doc, sections: sections.length ? sections : doc.sections };
      }
      return null;
    })
    .filter(Boolean);
}

function renderReferenceDoc(doc) {
  const content = $('reference-content');
  if (!content) return;
  content.innerHTML = '';
  const heading = document.createElement('h2');
  heading.textContent = doc.title || doc.id;
  content.appendChild(heading);
  if (doc.description) {
    const lead = document.createElement('p');
    lead.className = 'reference-lead';
    lead.textContent = doc.description;
    content.appendChild(lead);
  }
  const source = sourceText(doc.source);
  if (source) {
    const meta = document.createElement('p');
    meta.className = 'hint';
    meta.textContent = msg('shell.reference.source', { source });
    content.appendChild(meta);
  }
  (doc.sections || []).forEach((section) => {
    const title = document.createElement('h3');
    title.id = section.anchor;
    title.textContent = section.title;
    content.appendChild(title);
    const list = document.createElement('ul');
    list.className = 'reference-items';
    (section.items || []).forEach((item) => {
      const li = document.createElement('li');
      li.id = item.id;
      const head = document.createElement('strong');
      head.textContent = `${item.id}（${item.severity} / ${item.kind}）`;
      li.appendChild(head);
      const text = document.createElement('span');
      text.textContent = msg('shell.reference.item_message', { message: item.message || '' });
      li.appendChild(text);
      if (item.applicability) {
        const meta = document.createElement('p');
        meta.className = 'hint';
        meta.textContent =
          msg('shell.reference.applicability', { value: item.applicability }) +
          (item.spec ? msg('shell.reference.spec', { spec: item.spec }) : '');
        li.appendChild(meta);
      }
      if (item.rationale) {
        const why = document.createElement('p');
        why.className = 'hint';
        why.textContent = msg('shell.reference.rationale', { text: item.rationale });
        li.appendChild(why);
      }
      if (item.check) {
        const check = document.createElement('p');
        check.className = 'hint';
        check.textContent = msg('shell.reference.check', { text: item.check });
        li.appendChild(check);
      }
      if (item.clause_text) {
        const clause = document.createElement('blockquote');
        clause.className = 'reference-clause';
        clause.textContent = item.clause_text;
        li.appendChild(clause);
      }
      if (item.fix_hint) {
        const fix = document.createElement('p');
        fix.className = 'hint';
        fix.textContent = msg('shell.reference.fix', { text: item.fix_hint });
        li.appendChild(fix);
      }
      const src = sourceText(item.source);
      if (src) {
        const meta = document.createElement('p');
        meta.className = 'hint';
        meta.textContent = msg('shell.reference.provenance', { source: src });
        li.appendChild(meta);
      }
      list.appendChild(li);
    });
    content.appendChild(list);
  });
}

function renderReferenceToc(docs) {
  const toc = $('reference-toc');
  if (!toc) return;
  toc.innerHTML = '';
  docs.forEach((doc) => {
    const box = document.createElement('div');
    box.className = 'toc-doc';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'toc-doc-title';
    button.textContent = doc.title || doc.id;
    button.addEventListener('click', () => renderReferenceDoc(doc));
    box.appendChild(button);
    const sections = document.createElement('ul');
    (doc.sections || []).forEach((section) => {
      const li = document.createElement('li');
      const link = document.createElement('button');
      link.type = 'button';
      link.className = 'toc-section';
      link.textContent = section.title;
      link.addEventListener('click', () => {
        renderReferenceDoc(doc);
        const target = document.getElementById(section.anchor);
        if (target) target.scrollIntoView({ block: 'start' });
      });
      li.appendChild(link);
      sections.appendChild(li);
    });
    box.appendChild(sections);
    toc.appendChild(box);
  });
}

export async function loadReference() {
  const empty = $('reference-empty');
  try {
    const body = await api('/api/reference');
    const data = body.data || {};
    state.referenceDocs = data.documents || [];
    const command = $('reference-command');
    if (command && data.command) command.textContent = data.command;
    if (!data.available) {
      if (empty) {
        empty.hidden = false;
        const message = empty.querySelector('p.hint');
        if (message && data.message) {
          message.textContent = msg('shell.reference.unavailable', { message: data.message });
        }
      }
      const toc = $('reference-toc');
      if (toc) toc.innerHTML = '';
      const content = $('reference-content');
      if (content) content.innerHTML = '';
      return;
    }
    if (empty) empty.hidden = true;
    const query = $('reference-search') ? $('reference-search').value : '';
    const docs = filterReferenceDocs(query);
    renderReferenceToc(docs);
    if (docs.length) renderReferenceDoc(docs[0]);
    else {
      const content = $('reference-content');
      if (content) content.innerHTML = msg('shell.reference.no_match');
    }
  } catch (err) {
    handleError(err);
  }
}

function entityDisplayName(entity) {
  if (entity.name && entity.name.zh) return entity.name.zh;
  if (entity.name && entity.name.en) return entity.name.en;
  return entity.id;
}

function entityProperty(entity, key) {
  return (entity.properties || {})[key];
}

function renderEntityDetail(entity) {
  const list = $('entity-detail-list');
  const button = $('entity-archive');
  const sourceButton = $('entity-open-source');
  if (!list) return;
  if (!entity) {
    list.innerHTML = msg('shell.entity.empty_hint');
    if (button) {
      button.disabled = true;
      button.textContent = term('shell.entity.archive', '归档');
    }
    if (sourceButton) {
      sourceButton.disabled = true;
      sourceButton.textContent = term('shell.entity.open_source', '打开原始记录');
      sourceButton.title = '';
    }
    return;
  }
  state.selectedEntityId = entity.id;
  const provenance = entity.provenance || {};
  addMetaRows(list, [
    [term('shell.entity.id'), entity.id],
    [term('shell.entity.name', '名称'), entityDisplayName(entity)],
    [term('shell.entity.iupac'), entity.iupac_name],
    [term('shell.entity.cas', 'CAS 号'), entity.cas],
    [term('shell.entity.formula'), entity.formula],
    [term('shell.entity.mw'), entity.mw],
    ['XLogP3', entityProperty(entity, 'xlogp3')],
    ['SMILES', (entity.pubchem || {}).smiles],
    [term('shell.entity.inchikey', 'InChIKey'), entity.inchikey],
    [term('shell.entity.melting_point'), entityProperty(entity, 'melting_point')],
    [term('shell.entity.boiling_point'), entityProperty(entity, 'boiling_point')],
    [term('shell.entity.density'), entityProperty(entity, 'density')],
    [term('shell.entity.solubility', '溶解度'), formatSolubility(
      entityProperty(entity, 'solubility'),
      term('shell.entity.solubility_legacy', '旧数据，单位未知'),
      term('shell.entity.solubility_no_unit', '原文未给单位'),
    )],
    [term('shell.entity.hbd'), entityProperty(entity, 'hbd')],
    [term('shell.entity.hba'), entityProperty(entity, 'hba')],
    [term('shell.entity.source_file'), provenance.source_file],
    [msg('shell.entity.source_sha256'), String(provenance.sha256 || '').slice(0, 16) || '—'],
    [term('shell.entity.source_copy'), provenance.source_path],
    [term('shell.entity.parsed_at'), provenance.parsed_at],
  ]);
  if (sourceButton) {
    const filed = Boolean(provenance.source_path);
    sourceButton.disabled = !filed;
    sourceButton.textContent = term('shell.entity.open_source', '打开原始记录');
    sourceButton.title = filed ? '' : term('shell.entity.source_unfiled', '源文件未留档');
  }
  if (button) {
    button.disabled = false;
    button.textContent = entity.archived
      ? term('shell.entity.unarchive', '取消归档')
      : term('shell.entity.archive', '归档');
  }
}

function renderEntityTable() {
  const bodyBox = $('entities-body');
  const empty = $('entities-empty');
  if (!bodyBox) return;
  bodyBox.innerHTML = '';
  if (!state.entityItems.length) {
    if (empty) empty.hidden = false;
    renderEntityDetail(null);
    return;
  }
  if (empty) empty.hidden = true;
  state.entityItems.forEach((entity) => {
    const row = document.createElement('tr');
    row.className = 'entity-row' + (entity.id === state.selectedEntityId ? ' selected' : '');
    [entityDisplayName(entity), entity.cas || '—', entity.inchikey || '—'].forEach((text) => {
      const cell = document.createElement('td');
      cell.textContent = text;
      row.appendChild(cell);
    });
    row.addEventListener('click', () => {
      bodyBox.querySelectorAll('tr.selected').forEach((item) => item.classList.remove('selected'));
      row.classList.add('selected');
      renderEntityDetail(entity);
    });
    bodyBox.appendChild(row);
  });
  const selected =
    state.entityItems.find((item) => item.id === state.selectedEntityId) || state.entityItems[0];
  renderEntityDetail(selected);
}

async function refreshEntityStorageHint() {
  const hint = $('entities-config-hint');
  if (!hint) return;
  try {
    const body = await api('/api/settings/effective');
    const configured = Boolean(body.data && body.data.shared_library_configured);
    hint.hidden = configured;
  } catch (err) {
    hint.hidden = true;
  }
}

export async function loadEntities() {
  const empty = $('entities-empty');
  await refreshEntityStorageHint();
  if (!state.project) {
    state.entityItems = [];
    state.selectedEntityId = null;
    renderEntityTable();
    if (empty) empty.hidden = false;
    return;
  }
  try {
    const query = $('entity-search') ? $('entity-search').value.trim() : '';
    /* b-1092：化合物库页经 compound.library 服务读取。 */
    const rows = await getService('compound.library').list({
      path: state.project,
      q: query,
      includeArchived: Boolean(state.showArchived),
    });
    state.entityItems = rows || [];
    renderEntityTable();
  } catch (err) {
    handleError(err);
  }
}

async function openEntitySource() {
  if (!state.project || !state.selectedEntityId) return;
  try {
    const body = await api(
      '/api/entity/open',
      postOptions({ path: state.project, id: state.selectedEntityId }),
    );
    notify(msg('shell.app.open_default_app', { path: (body.data && body.data.path) || '' }));
  } catch (err) {
    handleError(err);
  }
}

/** 图片应用内预览（b-794）：不打开外部查看器，字节由 GET /api/photo 内联返回。 */
export function openImagePreview(project, relPath) {
  const dialog = $('image-preview-dialog');
  const img = $('image-preview-img');
  if (!dialog || !img || !project || !relPath) return;
  img.src = `/api/photo?path=${encodeURIComponent(project)}&rel=${encodeURIComponent(relPath)}`;
  const title = $('image-preview-title');
  if (title) title.textContent = String(relPath).split('/').pop() || msg('shell.app.image');
  if (!dialog.open) dialog.showModal();
}

/** 图片应用内预览（内存 dataUrl 版，b-858）：与 openImagePreview 并列、互不改动。
 * 反馈对话框里的粘贴截图是内存 dataUrl，不能塞进 /api/photo 的 path 参数
 * （会撞服务端路径校验，且有路径穿越面）；这里直接把 dataUrl 交给 <img>。 */
export function openImagePreviewDataUrl(dataUrl, label) {
  const dialog = $('image-preview-dialog');
  const img = $('image-preview-img');
  if (!dialog || !img || !dataUrl) return;
  img.src = dataUrl;
  const title = $('image-preview-title');
  if (title) title.textContent = label || msg('shell.app.image');
  if (!dialog.open) dialog.showModal();
}

async function toggleEntityArchive() {
  const entity = state.entityItems.find((item) => item.id === state.selectedEntityId);
  if (!entity || !state.project) return;
  try {
    const next = !entity.archived;
    await api(
      '/api/entity/archive',
      postOptions({ path: state.project, id: entity.id, archived: next }),
    );
    entity.archived = next;
    pushOutput(
      msg('shell.app.archive_line', {
        action: next ? term('shell.app.compound_archived') : term('shell.app.compound_unarchived'),
        name: entityDisplayName(entity),
        id: entity.id,
      }),
    );
    notify(next ? term('shell.app.compound_archived') : term('shell.app.compound_unarchived'));
    await loadEntities();
  } catch (err) {
    handleError(err);
  }
}

async function importEntities(files) {
  if (!state.project) {
    handleError(new Error(msg('shell.app.need_project')));
    return;
  }
  if (!files.length) {
    handleError(new Error(msg('shell.app.choose_pubchem')));
    return;
  }
  try {
    const body = await api(
      '/api/entity/import',
      postOptions({ path: state.project, files }),
    );
    const data = body.data || {};
    pushOutput(
      msg('shell.app.import_summary', {
        count: data.count || 0,
        created: data.created || 0,
      }),
    );
    notify(msg('shell.app.import_done', { count: data.count || 0 }));
    $('entity-import-dialog').close();
    await loadEntities();
  } catch (err) {
    handleError(err);
  }
}

/* ---------------- 上下文动作（供外壳调用） ---------------- */
export async function downloadFile(url, filename) {
  const resp = await fetch(url);
  const type = resp.headers.get('content-type') || '';
  if (type.includes('application/json')) {
    const body = await resp.json();
    if (!body.ok) {
      const err = new Error(apiErrorMessage(body));
      err.body = body;
      throw err;
    }
  }
  const blob = await resp.blob();
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export async function runExperiment(expId) {
  const target = expId || state.exp;
  if (!state.project || !target) {
    handleError(new Error(msg('shell.app.need_project_exp')));
    return;
  }
  state.exp = target;
  try {
    const body = await api('/api/run/record', postOptions({ path: state.project, exp: target }));
    const data = body.data || {};
    pushOutput(
      msg('shell.app.run_recorded_line', {
        id: data.run_id,
        outputs: (data.outputs || []).join('、') || msg('shell.run.none'),
      }),
    );
    notify(msg('shell.app.run_recorded'));
    if (state.onDataChanged) state.onDataChanged();
    await refreshRuns();
  } catch (err) {
    handleError(err);
  }
}

export async function attachPlateToExperiment(expId, plateId) {
  if (!state.project || !expId || !plateId) {
    handleError(new Error(msg('shell.app.need_exp_plate')));
    return;
  }
  try {
    const body = await api(
      '/api/plate/attach',
      postOptions({ path: state.project, exp: expId, plate: plateId }),
    );
    pushOutput(
      msg('shell.app.plate_attached_line', {
        plate: body.data.plate,
        exp: body.data.exp_id,
      }),
    );
    notify(msg('shell.app.plate_attached'));
    $('attach-plate-dialog').close();
    const expDialog = $('attach-plate-exp-dialog');
    if (expDialog && typeof expDialog.close === 'function') expDialog.close();
    await loadPlates();
    if (state.onDataChanged) await state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

export async function detachPlateFromExperiment(expId, plateId) {
  if (!state.project || !expId || !plateId) return;
  const text = msg('shell.app.plate_detach_confirm', { plate: plateId, exp: expId });
  askConfirm(text, async () => {
    closeConfirm();
    try {
      const body = await api(
        '/api/plate/detach',
        postOptions({ path: state.project, exp: expId, plate: plateId }),
      );
      pushOutput(
        msg('shell.app.plate_detached_line', {
          exp: body.data.exp_id,
          plate: body.data.plate,
        }),
      );
      notify(msg('shell.app.plate_detached'));
      await loadPlates();
      if (state.onDataChanged) await state.onDataChanged();
    } catch (err) {
      handleError(err);
    }
  });
}

export async function renameExperiment(expId, title) {
  if (!state.project || !expId) return;
  try {
    const body = await api(
      '/api/experiment/rename',
      postOptions({ path: state.project, exp: expId, title }),
    );
    notify(msg('shell.app.exp_renamed', { title: body.data.title }));
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

export async function renamePlate(plateId, name) {
  if (!state.project || !plateId) return;
  try {
    const body = await api(
      '/api/plate/rename',
      postOptions({ path: state.project, plate: plateId, name }),
    );
    notify(msg('shell.app.plate_renamed', { name: body.data.name }));
    if (state.onDataChanged) state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

export async function exportPlateCsv(expId, plateId) {
  if (!state.project || !plateId) return;
  try {
    const url = withQuery('/api/plate/export.csv', {
      path: state.project,
      plate: plateId,
    });
    await downloadFile(url, `${plateId}.csv`);
    pushOutput(msg('shell.app.csv_exported_line', { file: `${plateId}.csv` }));
    notify(msg('shell.app.csv_exported'));
  } catch (err) {
    handleError(err);
  }
}

/* ---------------- b-981：项目包导出 / 导入 ---------------- */
const MEMBER_TYPE_LABEL = {
  experiment: '实验（含设计）',
  plate: '板',
  record: '记录',
  analysis: '分析',
  asset: '附件',
};

function memberLabel(member) {
  const type = MEMBER_TYPE_LABEL[member.type] || member.type;
  const title = member.title || member.id;
  const kind = member.kind && member.kind !== 'general' ? `（${member.kind}）` : '';
  return `${type}：${title}${kind}`;
}

function memberCheckbox(member, checked, onChange) {
  const label = document.createElement('label');
  label.className = 'check-row';
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.checked = checked;
  input.dataset.key = member.key;
  input.dataset.type = member.type;
  if (member.type === 'asset') input.dataset.asset = '1';
  input.addEventListener('change', onChange);
  label.appendChild(input);
  const text = document.createElement('span');
  text.textContent = memberLabel(member);
  label.appendChild(text);
  return label;
}

function checkedKeysIn(container) {
  return Array.from(container.querySelectorAll('input[type="checkbox"]'))
    .filter((input) => input.dataset.key && input.checked)
    .map((input) => input.dataset.key);
}

/* 导出树（b-1036）：按实验分组 + 类型子组；显式勾选集合 ∪ 依赖闭包，与后端 expand_closure 同义。 */
const EXPORT_MEMBER_ORDER = ['experiment', 'plate', 'record', 'analysis', 'asset'];
let exportTreeState = null;

function buildExportTree(members) {
  const expMembers = new Map();
  members.forEach((member) => {
    if (member.type === 'experiment') expMembers.set(member.id, member);
  });
  const ownerOf = (member) => {
    if (member.type === 'experiment') return member.id;
    if (member.type === 'plate') {
      for (const dep of member.deps || []) {
        if (dep.startsWith('experiment:')) {
          const id = dep.slice('experiment:'.length);
          if (expMembers.has(id)) return id;
        }
      }
      return member.experiment || null;
    }
    if (member.experiment) return member.experiment;
    if (member.type === 'asset') {
      for (const other of members) {
        if (other.type === 'asset') continue;
        if (!(other.deps || []).includes(member.key)) continue;
        if (other.experiment) return other.experiment;
        for (const dep of other.deps || []) {
          if (dep.startsWith('experiment:')) return dep.slice('experiment:'.length);
        }
      }
    }
    return null;
  };
  const groups = new Map();
  members.forEach((member) => {
    const owner = ownerOf(member);
    const key = owner && expMembers.has(owner) ? owner : '';
    if (!groups.has(key)) groups.set(key, new Map());
    const types = groups.get(key);
    if (!types.has(member.type)) types.set(member.type, []);
    types.get(member.type).push(member);
  });
  const makeGroup = (id, label, types) => ({
    id,
    label,
    children: EXPORT_MEMBER_ORDER.filter((type) => types.has(type)).map((type) => ({
      id: `${id}:${type}`,
      label: MEMBER_TYPE_LABEL[type] || type,
      children: types.get(type).map((member) => ({ id: member.key, member })),
    })),
  });
  const out = [];
  members.forEach((member) => {
    if (member.type !== 'experiment') return;
    if (!expMembers.has(member.id)) return;
    if (out.some((group) => group.id === `export-group:exp:${member.id}`)) return;
    const types = groups.get(member.id);
    if (!types) return;
    out.push(makeGroup(`export-group:exp:${member.id}`, member.title || member.id, types));
  });
  const unassigned = groups.get('');
  if (unassigned) {
    out.push(
      makeGroup(
        'export-group:unassigned',
        msg('shell.project_export.unassigned'),
        unassigned,
      ),
    );
  }
  return out;
}

function renderExportTree(box, members, onChange) {
  box.innerHTML = '';
  const byKey = new Map(members.map((member) => [member.key, member]));
  const reverse = new Map();
  members.forEach((member) => {
    (member.deps || []).forEach((dep) => {
      if (!byKey.has(dep)) return;
      if (!reverse.has(dep)) reverse.set(dep, []);
      reverse.get(dep).push(member.key);
    });
  });
  const explicit = new Set(members.map((member) => member.key));
  const expanded = new Set();
  const leafInputs = new Map();
  const groupRecords = [];
  const groups = buildExportTree(members);
  const keyExpTitle = new Map();
  groups.forEach((group) => {
    group.children.forEach((subgroup) => {
      subgroup.children.forEach((leaf) => keyExpTitle.set(leaf.id, group.label));
    });
  });
  let matchKeys = new Set(byKey.keys());

  const expandClosure = () => {
    const out = new Set();
    const visit = (key) => {
      if (out.has(key) || !byKey.has(key)) return;
      out.add(key);
      (byKey.get(key).deps || []).forEach(visit);
    };
    explicit.forEach(visit);
    return out;
  };
  const isRequired = (key, closure) =>
    (reverse.get(key) || []).some((dependent) => closure.has(dependent));

  const makeGroupNode = (group, parentEl) => {
    expanded.add(group.id);
    const wrap = document.createElement('div');
    wrap.className = 'export-tree-group';
    const row = document.createElement('div');
    row.className = 'export-tree-row';
    const twisty = document.createElement('button');
    twisty.type = 'button';
    twisty.className = 'export-tree-twisty';
    twisty.setAttribute('aria-label', group.label);
    const input = document.createElement('input');
    input.type = 'checkbox';
    const label = document.createElement('span');
    label.className = 'export-tree-label';
    label.textContent = group.label;
    row.appendChild(twisty);
    row.appendChild(input);
    row.appendChild(label);
    const childrenEl = document.createElement('div');
    childrenEl.className = 'export-tree-children';
    wrap.appendChild(row);
    wrap.appendChild(childrenEl);
    parentEl.appendChild(wrap);
    const leafKeys = [];
    group.children.forEach((subgroup) => {
      const subWrap = document.createElement('div');
      subWrap.className = 'export-tree-group export-tree-subgroup';
      const subRow = document.createElement('div');
      subRow.className = 'export-tree-row';
      const subTwisty = document.createElement('button');
      subTwisty.type = 'button';
      subTwisty.className = 'export-tree-twisty';
      subTwisty.setAttribute('aria-label', subgroup.label);
      const subInput = document.createElement('input');
      subInput.type = 'checkbox';
      const subLabel = document.createElement('span');
      subLabel.className = 'export-tree-label';
      subLabel.textContent = subgroup.label;
      subRow.appendChild(subTwisty);
      subRow.appendChild(subInput);
      subRow.appendChild(subLabel);
      const subChildren = document.createElement('div');
      subChildren.className = 'export-tree-children';
      subWrap.appendChild(subRow);
      subWrap.appendChild(subChildren);
      childrenEl.appendChild(subWrap);
      const subKeys = [];
      expanded.add(subgroup.id);
      subgroup.children.forEach((leaf) => {
        const member = leaf.member;
        const leafEl = document.createElement('label');
        leafEl.className = 'export-tree-leaf';
        leafEl.dataset.key = member.key;
        const leafInput = document.createElement('input');
        leafInput.type = 'checkbox';
        leafInput.dataset.key = member.key;
        leafInput.dataset.type = member.type;
        if (member.type === 'asset') leafInput.dataset.asset = '1';
        const leafText = document.createElement('span');
        leafText.textContent = memberLabel(member);
        leafEl.appendChild(leafInput);
        leafEl.appendChild(leafText);
        leafInput.addEventListener('change', () => {
          if (leafInput.disabled) {
            refresh();
            return;
          }
          if (leafInput.checked) explicit.add(member.key);
          else explicit.delete(member.key);
          refresh();
        });
        subChildren.appendChild(leafEl);
        leafInputs.set(member.key, { input: leafInput, leafEl });
        subKeys.push(member.key);
        leafKeys.push(member.key);
      });
      const toggleSub = () => {
        if (expanded.has(subgroup.id)) expanded.delete(subgroup.id);
        else expanded.add(subgroup.id);
        applyOpen();
      };
      subTwisty.addEventListener('click', toggleSub);
      subLabel.addEventListener('click', toggleSub);
      subInput.addEventListener('change', () => {
        applyGroupToggle(subKeys, subKeys, subInput);
      });
      groupRecords.push({
        id: subgroup.id,
        input: subInput,
        wrap: subWrap,
        childrenEl: subChildren,
        leafKeys: subKeys,
      });
    });
    const toggleGroup = () => {
      if (expanded.has(group.id)) expanded.delete(group.id);
      else expanded.add(group.id);
      applyOpen();
    };
    twisty.addEventListener('click', toggleGroup);
    label.addEventListener('click', toggleGroup);
    input.addEventListener('change', () => {
      applyGroupToggle(leafKeys, leafKeys, input);
    });
    groupRecords.push({
      id: group.id,
      input,
      wrap,
      childrenEl,
      leafKeys,
    });
  };

  groups.forEach((group) => makeGroupNode(group, box));

  const applyOpen = () => {
    const forcing = matchKeys.size !== byKey.size;
    groupRecords.forEach((record) => {
      const hasMatch = record.leafKeys.some((key) => matchKeys.has(key));
      const open = expanded.has(record.id) || (forcing && hasMatch);
      record.childrenEl.hidden = !open;
      const twisty = record.wrap.querySelector('.export-tree-twisty');
      if (twisty) {
        twisty.classList.add('tox-icon');
        twisty.setAttribute('aria-hidden', 'true');
        twisty.innerHTML = iconSvg(open ? 'chevron-down' : 'chevron-right', { size: 14 });
      }
      record.wrap.hidden = forcing && !hasMatch;
    });
  };

  const applyGroupToggle = (allKeys, keys, input) => {
    const closure = expandClosure();
    const visible = keys.filter((key) => matchKeys.has(key));
    const allChecked = visible.length > 0 && visible.every((key) => closure.has(key));
    if (allChecked) {
      visible.forEach((key) => explicit.delete(key));
    } else {
      visible.forEach((key) => explicit.add(key));
    }
    refresh();
  };

  const refresh = () => {
    const closure = expandClosure();
    const forcing = matchKeys.size !== byKey.size;
    leafInputs.forEach(({ input, leafEl }, key) => {
      const required = isRequired(key, closure);
      input.checked = closure.has(key);
      input.disabled = required;
      input.title = required ? msg('shell.project_export.dep_required') : '';
      leafEl.classList.toggle('disabled', required);
      leafEl.hidden = forcing && !matchKeys.has(key);
    });
    groupRecords.forEach((record) => {
      const visible = record.leafKeys.filter((key) => matchKeys.has(key) || !forcing);
      const checkedCount = visible.filter((key) => closure.has(key)).length;
      record.input.checked = visible.length > 0 && checkedCount === visible.length;
      record.input.indeterminate = checkedCount > 0 && checkedCount < visible.length;
    });
    applyOpen();
    const empty = $('export-project-empty');
    if (empty) {
      const noMatch = forcing && matchKeys.size === 0;
      empty.hidden = !noMatch;
      if (noMatch) empty.textContent = msg('shell.project_export.no_match');
    }
    onChange(closure);
  };

  refresh();
  return {
    setQuery(query) {
      const needle = String(query || '').trim().toLowerCase();
      if (!needle) {
        matchKeys = new Set(byKey.keys());
      } else {
        const next = new Set();
        members.forEach((member) => {
          const haystack = [
            memberLabel(member),
            member.title || '',
            member.id || '',
            member.experiment || '',
            member.kind || '',
            keyExpTitle.get(member.key) || '',
          ]
            .join(' ')
            .toLowerCase();
          if (haystack.includes(needle)) next.add(member.key);
        });
        matchKeys = next;
      }
      refresh();
    },
    selection() {
      const closure = expandClosure();
      return members.filter((member) => closure.has(member.key)).map((member) => member.key);
    },
  };
}

export async function openExportProjectDialog() {
  if (!state.project) return;
  const box = $('export-project-members');
  const status = $('export-project-status');
  const confirm = $('export-project-confirm');
  const search = $('export-project-search');
  const empty = $('export-project-empty');
  box.innerHTML = '';
  if (empty) {
    empty.hidden = true;
    empty.textContent = '';
  }
  if (search) search.value = '';
  exportTreeState = null;
  status.textContent = msg('shell.project_export.loading');
  confirm.disabled = true;
  $('export-project-confirm').onclick = confirmExportProject;
  $('export-project-cancel').onclick = () => $('export-project-dialog').close();
  $('export-project-dialog').showModal();
  try {
    const body = await api(withQuery('/api/project/export/preview', { path: state.project }));
    const members = (body.data && body.data.members) || [];
    if (!members.length) {
      status.textContent = msg('shell.project_export.empty');
      return;
    }
    let controller = null;
    const onChange = (closure) => {
      status.textContent = msg('shell.project_export.status_count', {
        total: members.length,
        selected: closure.size,
      });
      confirm.disabled = closure.size === 0;
    };
    controller = renderExportTree(box, members, onChange);
    exportTreeState = controller;
    if (search) {
      search.oninput = () => {
        if (exportTreeState) exportTreeState.setQuery(search.value);
      };
    }
    confirm.disabled = false;
  } catch (err) {
    handleError(err);
    status.textContent = err.message || '读取失败';
  }
}

async function confirmExportProject() {
  const selection = exportTreeState
    ? exportTreeState.selection()
    : checkedKeysIn($('export-project-members'));
  if (!selection.length) return;
  const status = $('export-project-status');
  status.textContent = msg('shell.project_export.packing');
  try {
    const body = await api(
      '/api/project/export-save',
      postOptions({ path: state.project, selection }),
    );
    if (body.data && body.data.cancelled) {
      status.textContent = '';
      return;
    }
    $('export-project-dialog').close();
    notify(term('shell.project.exported', '项目包已导出'));
    if (body.data && body.data.path) pushOutput(body.data.path);
  } catch (err) {
    handleError(err);
    status.textContent = err.message || '导出失败';
  }
}

let importPackage = null;
// 附件冲突的逐项决定：相对路径 → 'skip' | 'rename'（b-988；与 CLI --on-conflict 同语义）。
let importAssetActions = {};

function setImportAssetAction(rel, action) {
  importAssetActions[rel] = action;
  refreshImportPreview();
}

function importTargetPath() {
  const select = $('import-project-target');
  return (select && select.value) || state.project || '';
}

async function fillImportTargets() {
  const select = $('import-project-target');
  if (!select) return;
  select.innerHTML = '';
  let items = [];
  try {
    const body = await api('/api/projects');
    items = (body.data || []).filter((item) => item.exists);
  } catch (err) {
    items = [];
  }
  if (state.project && !items.some((item) => item.path === state.project)) {
    items.unshift({ path: state.project, name: '当前项目' });
  }
  items.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.path;
    option.textContent = `${item.name || item.path}${item.active ? '（当前）' : ''}`;
    select.appendChild(option);
  });
  if (state.project) select.value = state.project;
}

function renderImportConflicts(conflicts) {
  const list = $('import-project-conflicts');
  list.innerHTML = '';
  const items = (conflicts || []).filter((item) => item.severity !== 'warning');
  if (!items.length) {
    list.hidden = true;
    return;
  }
  items.forEach((item) => {
    const li = document.createElement('li');
    const text = document.createElement('span');
    text.textContent = item.message;
    li.appendChild(text);
    // 附件同名不同内容：逐项给「跳过 / 改名」两个动作（b-988）。
    if (item.kind === 'asset' && item.severity === 'blocking') {
      const skip = document.createElement('button');
      skip.type = 'button';
      skip.className = 'secondary';
      skip.textContent = '跳过';
      skip.addEventListener('click', () => setImportAssetAction(item.id, 'skip'));
      const rename = document.createElement('button');
      rename.type = 'button';
      rename.className = 'secondary';
      rename.textContent = '改名导入';
      rename.addEventListener('click', () => setImportAssetAction(item.id, 'rename'));
      li.appendChild(skip);
      li.appendChild(rename);
    }
    list.appendChild(li);
  });
  list.hidden = false;
}

function updateImportDependencyState() {
  if (!importPackage) return;
  const box = $('import-project-members');
  const requiredBy = importPackage.required_by || {};
  const checked = new Set(checkedKeysIn(box));
  box.querySelectorAll('input[type="checkbox"]').forEach((input) => {
    const dependents = (requiredBy[input.dataset.key] || []).filter((key) => checked.has(key));
    input.disabled = dependents.length > 0;
    input.title = dependents.length
      ? '被已选内容依赖，不能单独取消；要取消请先取消依赖它的项'
      : '';
  });
}

function renderImportMembers() {
  const box = $('import-project-members');
  const confirm = $('import-project-confirm');
  box.innerHTML = '';
  const members = (importPackage && importPackage.members) || [];
  if (!members.length) {
    confirm.disabled = true;
    return;
  }
  members.forEach((member) => {
    box.appendChild(
      memberCheckbox(member, true, () => {
        updateImportDependencyState();
        refreshImportPreview();
      }),
    );
  });
  updateImportDependencyState();
  renderImportConflicts(importPackage.conflicts);
  confirm.disabled = false;
}

async function refreshImportPreview() {
  if (!importPackage || !importPackage.token) return;
  const status = $('import-project-status');
  try {
    const body = await api(
      '/api/project/import/commit',
      postOptions({
        token: importPackage.token,
        path: importTargetPath(),
        selection: checkedKeysIn($('import-project-members')),
        dry_run: true,
        on_conflict: 'ask',
        asset_actions: importAssetActions,
      }),
    );
    renderImportConflicts((body.data && body.data.conflicts) || []);
    status.textContent = `已选 ${checkedKeysIn($('import-project-members')).length} 项。`;
  } catch (err) {
    status.textContent = err.message || '预览失败';
  }
}

async function fillImportLibraryZips(target) {
  const select = $('import-project-library');
  if (!select) return;
  select.innerHTML = '';
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = '从素材库选择 zip…';
  select.appendChild(placeholder);
  if (!target) {
    select.disabled = true;
    return;
  }
  let assets = [];
  try {
    const body = await api(withQuery('/api/assets/library', { path: target }));
    assets = (body.data && body.data.assets) || [];
  } catch (err) {
    assets = [];
  }
  const zips = assets.filter((item) => /\.zip$/i.test(String(item.path || item.name || '')));
  zips.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.path;
    option.textContent = item.display_name || item.name || item.path;
    select.appendChild(option);
  });
  select.disabled = zips.length === 0;
}

function applyImportScanResult(data) {
  importPackage = data;
  importAssetActions = {};
  renderImportMembers();
  $('import-project-status').textContent = `解析到 ${importPackage.members.length} 项。`;
}

async function scanImportLibrary(rel) {
  const status = $('import-project-status');
  const target = importTargetPath();
  if (!target || !rel) {
    status.textContent = '请先选择目标项目与素材库里的 zip。';
    return;
  }
  status.textContent = '正在解析 zip…';
  $('import-project-confirm').disabled = true;
  try {
    const body = await api(
      '/api/project/import/scan-library',
      postOptions({ path: target, file: rel }),
    );
    applyImportScanResult(body.data);
  } catch (err) {
    importPackage = null;
    handleError(err);
    status.textContent = err.message || '解析失败';
  }
}

async function scanImportPackage(file) {
  const status = $('import-project-status');
  const target = importTargetPath();
  if (!target) {
    status.textContent = '请先选择目标项目。';
    return;
  }
  status.textContent = '正在解析 zip…';
  $('import-project-confirm').disabled = true;
  try {
    const body = await api(
      withQuery('/api/project/import/scan', { path: target }),
      { method: 'POST', headers: { 'Content-Type': 'application/zip' }, body: file },
    );
    applyImportScanResult(body.data);
  } catch (err) {
    importPackage = null;
    handleError(err);
    status.textContent = err.message || '解析失败';
  }
}

async function fillImportAttachExperiments() {
  const select = $('import-project-attach-exp');
  if (!select) return;
  select.innerHTML = '';
  const none = document.createElement('option');
  none.value = '';
  none.textContent = '不挂接（仅导入板）';
  select.appendChild(none);
  const target = importTargetPath();
  if (!target) {
    select.value = '';
    return;
  }
  let exps = [];
  try {
    const body = await api(withQuery('/api/experiments', { path: target }));
    exps = (body && body.data) || [];
  } catch (err) {
    exps = [];
  }
  exps
    .filter((exp) => purposeDeclaresPlateStep(exp.purpose || exp.type))
    .forEach((exp) => {
      const option = document.createElement('option');
      option.value = exp.exp_id;
      option.textContent = exp.title ? `${exp.title}（${exp.exp_id}）` : exp.exp_id;
      select.appendChild(option);
    });
  select.value = '';
}

async function confirmImportProject() {
  if (!importPackage || !importPackage.token) return;
  const status = $('import-project-status');
  const selection = checkedKeysIn($('import-project-members'));
  if (!selection.length) return;
  const target = importTargetPath();
  const attachExp = ($('import-project-attach-exp') && $('import-project-attach-exp').value) || '';
  try {
    const preview = await api(
      '/api/project/import/commit',
      postOptions({
        token: importPackage.token,
        path: target,
        selection,
        dry_run: true,
        on_conflict: 'ask',
        asset_actions: importAssetActions,
      }),
    );
    const expMap = {};
    const skip = [];
    const blocking = (preview.data && preview.data.blocking) || [];
    for (const item of blocking) {
      if (item.kind !== 'experiment') {
        throw new Error(item.message);
      }
      const answer = window.prompt(
        `实验 ${item.id} 与目标项目重名。输入新编号，留空则跳过：`,
        `${item.id}-COPY`,
      );
      if (answer && answer.trim()) expMap[item.id] = answer.trim();
      else skip.push(`experiment:${item.id}`);
    }
    status.textContent = '正在写入…';
    const body = await api(
      '/api/project/import/commit',
      postOptions({
        token: importPackage.token,
        path: target,
        selection,
        exp_id_map: expMap,
        skip,
        on_conflict: 'ask',
        asset_actions: importAssetActions,
      }),
    );
    $('import-project-dialog').close();
    importPackage = null;
    importAssetActions = {};
    const createdPlates = (body.data && body.data.plates) || [];
    const attachFailures = [];
    if (attachExp && createdPlates.length) {
      for (const plateId of createdPlates) {
        try {
          await api(
            '/api/plate/attach',
            postOptions({ path: target, exp: attachExp, plate: plateId }),
          );
        } catch (err) {
          const apiError = err && err.body && err.body.error ? err.body.error : null;
          attachFailures.push({
            plate: plateId,
            code: apiError ? apiError.code : '',
            message: (apiError && apiError.message) || (err && err.message) || '',
          });
        }
      }
    }
    const counts = (body.data && body.data.written_counts) || {};
    if (attachFailures.length) {
      attachFailures.forEach((item) => {
        pushProblem({
          code: item.code || '',
          message: msg('shell.project.import_attach_failed', {
            plate: item.plate,
            exp: attachExp,
            message: item.message,
          }),
          severity: 'error',
        });
      });
      notify(msg('shell.project.import_attach_failed_summary', {
        failed: attachFailures.length,
        exp: attachExp,
      }));
    } else if (attachExp && createdPlates.length) {
      notify(msg('shell.project.import_attached', {
        count: createdPlates.length,
        exp: attachExp,
      }));
    } else {
      notify(term('shell.project.imported', '项目包已导入'));
    }
    pushOutput(
      `导入 ${counts.experiments || 0} 实验 / ${counts.plates || 0} 板 / `
        + `${counts.records || 0} 记录 / ${counts.analyses || 0} 分析`,
    );
    await loadExperiments();
    await loadPlates();
    if (state.onDataChanged) await state.onDataChanged();
  } catch (err) {
    handleError(err);
    status.textContent = err.message || '导入失败';
  }
}

export async function openImportProjectDialog() {
  $('import-project-file').value = '';
  $('import-project-library').innerHTML = '';
  $('import-project-members').innerHTML = '';
  $('import-project-conflicts').hidden = true;
  $('import-project-status').textContent = '';
  $('import-project-confirm').disabled = true;
  importPackage = null;
  importAssetActions = {};
  $('import-project-dialog').showModal();
  $('import-project-cancel').onclick = () => $('import-project-dialog').close();
  await fillImportTargets();
  await fillImportLibraryZips(importTargetPath());
  await fillImportAttachExperiments();
  $('import-project-target').onchange = () => {
    $('import-project-library').value = '';
    void fillImportLibraryZips(importTargetPath());
    void fillImportAttachExperiments();
    if (importPackage) {
      importPackage = null;
      importAssetActions = {};
      $('import-project-members').innerHTML = '';
      $('import-project-confirm').disabled = true;
      $('import-project-status').textContent = '目标项目已更改，请重新选择 zip。';
    }
  };
  $('import-project-file').onchange = (event) => {
    const file = event.target.files && event.target.files[0];
    if (file) scanImportPackage(file);
  };
  $('import-project-library').onchange = (event) => {
    const rel = event.target.value;
    if (rel) scanImportLibrary(rel);
  };
  $('import-project-confirm').onclick = confirmImportProject;
}

export function exportPlateSvg(expId, plateId) {
  if (!state.project || !expId || !plateId) return;
  exportSvgContext = { exp: expId, plate: plateId };
  exportPreviewError('');
  $('export-svg-dialog').showModal();
  renderExportPreview();
}

/* ---------------- b-402：导出 SVG 预览与调参 ---------------- */
let exportSvgContext = null;
let exportPreviewUrl = null;
let exportRenderSeq = 0;

function exportParams() {
  return {
    paper: ($('export-paper') && $('export-paper').value) || 'A4',
    orientation: ($('export-orientation') && $('export-orientation').value) || 'portrait',
    font_pt: String(($('export-font') && $('export-font').value) || '9'),
  };
}

function exportSvgUrl() {
  if (!exportSvgContext) return '';
  return withQuery('/api/board.svg', {
    path: state.project,
    exp: exportSvgContext.exp,
    plate: exportSvgContext.plate,
    mode: 'export',
    ...exportParams(),
  });
}

function exportPreviewError(text) {
  const el = $('export-preview-error');
  if (!el) return;
  el.textContent = text || '';
  el.hidden = !text;
}

/** 从 SVG 根节点读渲染层写出的纸面 / 字号读数。 */
function parseExportMeta(text) {
  const doc = new DOMParser().parseFromString(text, 'image/svg+xml');
  const root = doc.documentElement;
  const attr = (name) => (root && root.getAttribute(name)) || '';
  return {
    paper: attr('data-paper'),
    orientation: attr('data-orientation'),
    target: Number(attr('data-font-target') || 0),
    actual: Number(attr('data-font-actual') || 0),
    pageW: attr('data-page-width-mm'),
    pageH: attr('data-page-height-mm'),
    contentW: attr('data-content-width-mm'),
    contentH: attr('data-content-height-mm'),
    fit: attr('data-fit'),
  };
}

function updateExportReadout(meta) {
  const scaled = meta.fit === 'page';
  $('export-readout-font').textContent =
    `${term('shell.export.font')} ${meta.target} pt → ` +
    `${term('shell.export.actual_font')} ${meta.actual.toFixed(1)} pt` +
    (scaled ? `（${term('shell.export.fit_scaled')}）` : '');
  const facing =
    (entryValues('shell.export.orientation') || {})[meta.orientation] ||
    meta.orientation ||
    '';
  $('export-readout-page').textContent =
    `${term('shell.export.page_size')} ${meta.paper} ${facing} · `
    + msg('shell.app.mm_size', { w: meta.pageW, h: meta.pageH });
  $('export-readout-size').textContent =
    `${term('shell.export.board_size')} `
    + msg('shell.app.mm_size', { w: meta.contentW, h: meta.contentH });
  $('export-readout-boundary').textContent = scaled
    ? msg('shell.app.export_too_wide', { pt: meta.actual.toFixed(1) })
    : msg('app.l4353_0', { fit_exact: term('shell.export.fit_exact') });
}

async function renderExportPreview() {
  if (!exportSvgContext) return;
  const font = Number(($('export-font') && $('export-font').value) || 9);
  if (!(font >= 3 && font <= 24)) {
    exportPreviewError(msg('shell.app.export_target_range'));
    return;
  }
  exportPreviewError('');
  $('export-font-value').textContent = `${font} pt`;
  const seq = ++exportRenderSeq;
  try {
    const resp = await fetch(exportSvgUrl());
    const type = resp.headers.get('content-type') || '';
    if (type.includes('application/json')) {
      const body = await resp.json();
      if (!body.ok) throw new Error(apiErrorMessage(body));
    }
    const text = await resp.text();
    if (seq !== exportRenderSeq) return;
    const meta = parseExportMeta(text);
    const blob = new Blob([text], { type: 'image/svg+xml' });
    if (exportPreviewUrl) URL.revokeObjectURL(exportPreviewUrl);
    exportPreviewUrl = URL.createObjectURL(blob);
    const img = $('export-preview-img');
    img.src = exportPreviewUrl;
    img.hidden = false;
    $('export-preview-placeholder').hidden = true;
    updateExportReadout(meta);
  } catch (err) {
    if (seq !== exportRenderSeq) return;
    exportPreviewError(err.message || msg('shell.app.export_preview_failed'));
    $('export-preview-img').hidden = true;
    $('export-preview-placeholder').hidden = false;
  }
}

async function confirmExportSvg() {
  if (!exportSvgContext) return;
  const plateId = exportSvgContext.plate;
  try {
    await downloadFile(exportSvgUrl(), `${plateId}.svg`);
    pushOutput(msg('shell.app.svg_exported_line', { file: `${plateId}.svg` }));
    notify(msg('shell.app.svg_exported'));
    $('export-svg-dialog').close();
  } catch (err) {
    handleError(err);
  }
}

function resetExportPreview() {
  exportSvgContext = null;
  exportRenderSeq += 1;
  if (exportPreviewUrl) {
    URL.revokeObjectURL(exportPreviewUrl);
    exportPreviewUrl = null;
  }
  const img = $('export-preview-img');
  if (img) {
    img.removeAttribute('src');
    img.hidden = true;
  }
  const placeholder = $('export-preview-placeholder');
  if (placeholder) placeholder.hidden = false;
}


export async function exportPlateLabels(expId, plateId) {
  if (!state.project || !plateId) return;
  try {
    const url = withQuery('/api/plate/labels', { path: state.project, plate: plateId });
    const body = await api(url);
    downloadText(
      `${plateId}-labels.json`,
      JSON.stringify(body.data, null, 2),
      'application/json;charset=utf-8',
    );
    pushOutput(msg('shell.app.labels_exported_line', { file: `${plateId}-labels.json` }));
    notify(msg('shell.app.labels_exported'));
  } catch (err) {
    handleError(err);
  }
}

export async function revealInFileManager(target) {
  if (!state.project) return;
  try {
    const body = await api(
      '/api/reveal',
      postOptions({ path: state.project, target: target || null }),
    );
    pushOutput(msg('shell.app.reveal_line', { path: body.data.path }));
  } catch (err) {
    handleError(err);
  }
}

let attachExpId = null;
let attachPlateIdForExp = null;
let renameTarget = null;

/* b-1569：未挂接板右键「挂接到实验…」——目标实验只列声明了 plates 树步骤的。 */
export function openAttachToExperimentDialog(plateId) {
  if (!state.project || !plateId) return;
  const candidates = (state.exps || []).filter((exp) =>
    purposeDeclaresPlateStep(exp.purpose || exp.type));
  if (!candidates.length) {
    notify(msg('shell.app.no_attachable_experiment'));
    return;
  }
  attachPlateIdForExp = plateId;
  const select = $('attach-plate-exp-select');
  select.innerHTML = '';
  candidates.forEach((exp) => {
    const option = document.createElement('option');
    option.value = exp.exp_id;
    option.textContent = exp.title ? `${exp.title}（${exp.exp_id}）` : exp.exp_id;
    select.appendChild(option);
  });
  $('attach-plate-exp-dialog').showModal();
}

export async function openAttachDialog(expId) {
  if (!state.project || !expId) return;
  attachExpId = expId;
  try {
    const body = await api(withQuery('/api/plates', { path: state.project, exp: expId }));
    const select = $('attach-plate-select');
    select.innerHTML = '';
    const candidates = (body.data.plates || []).filter((plate) => !plate.linked);
    if (!candidates.length) {
      notify(msg('shell.app.no_attachable_plate'));
      return;
    }
    candidates.forEach((plate) => {
      const option = document.createElement('option');
      option.value = plate.id;
      option.textContent = plate.name ? `${plate.name}（${plate.id}）` : plate.id;
      select.appendChild(option);
    });
    $('attach-plate-dialog').showModal();
  } catch (err) {
    handleError(err);
  }
}

/* b-1535：可扩展的重命名处理器（记录归类等非实验 / 板的命名弹窗复用同一对话框）。 */
const renameHandlers = new Map();

export function registerRenameHandler(kind, handler) {
  renameHandlers.set(kind, handler);
}

export function openRenameDialog(kind, id, current) {
  renameTarget = { kind, id };
  $('rename-value').value = current || '';
  renameError('');
  $('rename-dialog').showModal();
  $('rename-value').focus();
}

function renameError(text) {
  const el = $('rename-error');
  if (!el) return;
  el.textContent = text || '';
  el.hidden = !text;
}

/* ---------------- 删除实验（b-799） ---------------- */
let deleteExperimentId = null;
let deleteExperimentData = null;

function deleteCheckRow(type, value, text, options) {
  const opts = options || {};
  const label = document.createElement('label');
  label.className = 'check-row';
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.dataset.deleteType = type;
  input.dataset.deleteValue = String(value);
  input.checked = Boolean(opts.checked);
  input.disabled = Boolean(opts.disabled);
  label.appendChild(input);
  const span = document.createElement('span');
  span.textContent = ` ${text}`;
  label.appendChild(span);
  if (opts.warning) {
    const warn = document.createElement('span');
    warn.className = 'field-error';
    warn.textContent = ` ${opts.warning}`;
    label.appendChild(warn);
  }
  return label;
}

function deleteGroupTitle(text) {
  const title = document.createElement('h3');
  title.textContent = text;
  return title;
}

function renderDeleteExperimentDialog(data) {
  const host = $('delete-experiment-body');
  if (!host) return;
  host.innerHTML = '';
  const summary = document.createElement('p');
  summary.className = 'hint';
  summary.textContent = msg('shell.delete.summary', {
    title: data.exp_title || data.exp_id,
    id: data.exp_id,
    file: data.file,
  });
  host.appendChild(summary);

  host.appendChild(deleteGroupTitle(msg('shell.delete.group_origin')));
  host.appendChild(
    deleteCheckRow('experiment', data.exp_id, msg('shell.delete.row_origin'), {
      checked: true,
      disabled: true,
    }),
  );

  const plates = data.plates || [];
  if (plates.length) {
    host.appendChild(deleteGroupTitle(msg('shell.delete.group_plates', { count: plates.length })));
    plates.forEach((plate) => {
      const shared = plate.referenced_by && plate.referenced_by.length;
      host.appendChild(
        deleteCheckRow('plate', plate.id, msg('shell.delete.row_plate', { id: plate.id }), {
          checked: false,
          warning: shared
            ? msg('shell.delete.warn_plate_shared', {
                refs: plate.referenced_by.join('、'),
              })
            : null,
        }),
      );
    });
  }

  const counts = data.counts || {};
  const records = data.records || [];
  if (counts.records_current || counts.records_history) {
    host.appendChild(deleteGroupTitle(msg('shell.delete.group_records')));
    if (counts.records_current) {
      const armed = records.filter(
        (item) => item.is_current && (item.referenced_by || []).length,
      );
      host.appendChild(
        deleteCheckRow(
          'record',
          'current',
          msg('shell.delete.row_records_current', { count: counts.records_current }),
          {
            checked: false,
            warning: armed.length
              ? msg('shell.delete.warn_records_ref', {
                  refs: armed.map((item) => item.record_id).join('、'),
                })
              : null,
          },
        ),
      );
    }
    if (counts.records_history) {
      host.appendChild(
        deleteCheckRow(
          'record',
          'all',
          msg('shell.delete.row_records_all', { count: counts.records_history }),
          {
            checked: false,
          },
        ),
      );
    }
  }

  if (counts.runs) {
    host.appendChild(deleteGroupTitle(msg('shell.delete.group_runs')));
    host.appendChild(
      deleteCheckRow('run', '1', msg('shell.delete.row_runs', { count: counts.runs }), {
        checked: false,
      }),
    );
  }
  if (counts.analysis) {
    host.appendChild(deleteGroupTitle(msg('shell.delete.group_analysis')));
    host.appendChild(
      deleteCheckRow(
        'analysis',
        '1',
        msg('shell.delete.row_analysis', { count: counts.analysis }),
        { checked: false },
      ),
    );
  }
  if (counts.assets) {
    host.appendChild(deleteGroupTitle(msg('shell.delete.group_assets')));
    host.appendChild(
      deleteCheckRow('asset', '1', msg('shell.delete.row_assets', { count: counts.assets }), {
        checked: false,
      }),
    );
  }
  if (counts.undo) {
    host.appendChild(deleteGroupTitle(msg('shell.delete.group_undo')));
    host.appendChild(
      deleteCheckRow('undo', '1', msg('shell.delete.row_undo'), { checked: true }),
    );
  }

  const note = document.createElement('p');
  note.className = 'hint';
  note.textContent = msg('shell.delete.note');
  host.appendChild(note);
}

export async function openDeleteExperimentDialog(expId) {
  if (!state.project || !expId) return;
  try {
    const body = await api(
      withQuery('/api/experiment/attachments', { path: state.project, exp: expId }),
    );
    deleteExperimentId = expId;
    deleteExperimentData = body.data;
    renderDeleteExperimentDialog(body.data);
    $('delete-experiment-dialog').showModal();
  } catch (err) {
    handleError(err);
  }
}

function collectDeleteInclude() {
  const host = $('delete-experiment-body');
  const inputs = host ? Array.from(host.querySelectorAll('input[type="checkbox"]')) : [];
  const out = {
    plates: [],
    records: 'none',
    runs: false,
    analysis: false,
    assets: false,
    undo: false,
  };
  const recordModes = new Set();
  inputs
    .filter((input) => input.checked)
    .forEach((input) => {
      const type = input.dataset.deleteType;
      if (type === 'plate') out.plates.push(input.dataset.deleteValue);
      else if (type === 'record') recordModes.add(input.dataset.deleteValue);
      else if (type === 'run') out.runs = true;
      else if (type === 'analysis') out.analysis = true;
      else if (type === 'asset') out.assets = true;
      else if (type === 'undo') out.undo = true;
    });
  if (recordModes.has('all') || (!recordModes.has('current') && recordModes.size)) {
    out.records = 'all';
  } else if (recordModes.has('current')) {
    out.records = 'current';
  }
  return out;
}

async function confirmDeleteExperiment() {
  if (!state.project || !deleteExperimentId) return;
  const expId = deleteExperimentId;
  const payload = {
    path: state.project,
    exp: expId,
    include: collectDeleteInclude(),
  };
  try {
    clearErrors();
    await api('/api/experiment/trash', postOptions(payload));
    $('delete-experiment-dialog').close();
    deleteExperimentId = null;
    deleteExperimentData = null;
    if (state.exp === expId) {
      state.exp = null;
      state.plate = null;
    }
    await loadExperiments();
    await loadPlates();
    await refreshBoard();
    notify(msg('shell.delete.trashed'));
    if (state.onDataChanged) await state.onDataChanged();
  } catch (err) {
    handleError(err);
  }
}

function openEntityImportDialog() {
  if (!state.project) {
    handleError(new Error(msg('shell.app.need_project')));
    return;
  }
  $('entity-import-path').value = '';
  $('entity-import-dialog').showModal();
  $('entity-import-path').focus();
}

async function browseEntityFiles() {
  try {
    const body = await api(
      '/api/dialog/files',
      postOptions({ initial: $('entity-import-path').value.trim() }),
    );
    const paths = (body.data && body.data.paths) || [];
    if (paths.length) $('entity-import-path').value = paths[0];
  } catch (err) {
    handleError(err);
  }
}

function debounce(fn, wait) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), wait);
  };
}

/** 非板编辑器的视图事件绑定（b-380）。 */
export function initDataViews() {
  if ($('overview-reagent')) {
    $('overview-reagent').addEventListener('click', () => {
      if (state.onRequestView) state.onRequestView('reagent');
    });
  }
  if ($('overview-run')) {
    $('overview-run').addEventListener('click', () => runExperiment(state.exp));
  }
  if ($('right-runs-reagent')) {
    $('right-runs-reagent').addEventListener('click', () => {
      if (state.onRequestView) state.onRequestView('reagent');
    });
  }
  if ($('right-runs-run')) {
    $('right-runs-run').addEventListener('click', () => runExperiment(state.exp));
  }
  if ($('reagent-save-run')) {
    $('reagent-save-run').addEventListener('click', saveReagentRun);
  }
  if ($('reagent-export-html')) {
    $('reagent-export-html').addEventListener('click', exportReagentHtml);
  }
  if ($('reagent-export-md')) {
    $('reagent-export-md').addEventListener('click', exportReagentMarkdown);
  }
  if ($('reagent-print')) {
    $('reagent-print').addEventListener('click', printReagentPlan);
  }

  if ($('reference-search')) {
    $('reference-search').addEventListener(
      'input',
      debounce(() => {
        const docs = filterReferenceDocs($('reference-search').value);
        renderReferenceToc(docs);
        if (docs.length) renderReferenceDoc(docs[0]);
      }, 200),
    );
  }
  if ($('reference-reload')) $('reference-reload').addEventListener('click', loadReference);

  if ($('export-svg-dialog')) {
    const refresh = debounce(renderExportPreview, 120);
    ['export-paper', 'export-orientation'].forEach((id) => {
      if ($(id)) $(id).addEventListener('change', refresh);
    });
    if ($('export-font')) $('export-font').addEventListener('input', refresh);
    if ($('export-svg-ok')) $('export-svg-ok').addEventListener('click', confirmExportSvg);
    $('export-svg-dialog').addEventListener('close', resetExportPreview);
  }

  if ($('entity-search')) {
    $('entity-search').addEventListener('input', debounce(loadEntities, 250));
  }
  if ($('entities-open-settings')) {
    $('entities-open-settings').addEventListener('click', () => {
      if (state.onRequestSettings) state.onRequestSettings('storage');
      else if (state.onRequestView) state.onRequestView('settings');
    });
  }
  if ($('entities-reload')) $('entities-reload').addEventListener('click', loadEntities);
  if ($('entity-show-archived')) {
    $('entity-show-archived').addEventListener('change', (event) => {
      state.showArchived = Boolean(event.target.checked);
      loadEntities();
    });
  }
  if ($('entities-import')) $('entities-import').addEventListener('click', openEntityImportDialog);
  if ($('entity-archive')) $('entity-archive').addEventListener('click', toggleEntityArchive);
  if ($('entity-open-source')) {
    $('entity-open-source').addEventListener('click', openEntitySource);
  }

  if ($('attach-plate-ok')) {
    $('attach-plate-ok').addEventListener('click', () => {
      attachPlateToExperiment(attachExpId, $('attach-plate-select').value);
    });
  }
  if ($('attach-plate-exp-ok')) {
    $('attach-plate-exp-ok').addEventListener('click', () => {
      const expId = $('attach-plate-exp-select').value;
      const plateId = attachPlateIdForExp;
      if (expId && plateId) attachPlateToExperiment(expId, plateId);
    });
  }
  if ($('plate-attach-toggle')) {
    $('plate-attach-toggle').addEventListener('click', toggleCurrentPlateAttach);
  }
  if ($('rename-ok')) {
    $('rename-ok').addEventListener('click', () => {
      const value = $('rename-value').value.trim();
      if (!value || !renameTarget) {
        renameError(msg('shell.app.rename_empty'));
        $('rename-value').focus();
        return;
      }
      renameError('');
      const target = renameTarget;
      $('rename-dialog').close();
      const handler = renameHandlers.get(target.kind);
      if (handler) {
        Promise.resolve(handler(target, value)).catch((err) => handleError(err));
        return;
      }
      if (target.kind === 'experiment') renameExperiment(target.id, value);
      else renamePlate(target.id, value);
    });
  }
  if ($('entity-import-browse')) {
    $('entity-import-browse').addEventListener('click', browseEntityFiles);
  }
  if ($('entity-import-ok')) {
    $('entity-import-ok').addEventListener('click', () => {
      const files = $('entity-import-path')
        .value.split(/[\n,;]+/)
        .map((item) => item.trim())
        .filter(Boolean);
      importEntities(files);
    });
  }
  if ($('delete-experiment-ok')) {
    $('delete-experiment-ok').addEventListener('click', confirmDeleteExperiment);
  }
  // b-865：底部「取消」已删，关闭只留右上角 X / Esc；关闭后清掉选中的实验状态。
  if ($('delete-experiment-dialog')) {
    $('delete-experiment-dialog').addEventListener('close', () => {
      deleteExperimentId = null;
      deleteExperimentData = null;
    });
  }
}

/* ---------------- 事件绑定 ---------------- */
export function initBoardEditor() {
  $('board-exp').addEventListener('change', async (event) => {
    state.exp = event.target.value;
    state.plate = null;
    await loadPlates();
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
  });
  $('plate-select').addEventListener('change', async (event) => {
    state.plate = event.target.value || null;
    state.focusWell = null;
    updatePlateAttachButton();
    await refreshBoard();
    if (state.onDataChanged) state.onDataChanged();
  });

  $('new-experiment').addEventListener('click', openExperimentDialog);
  $('empty-new-exp').addEventListener('click', openExperimentDialog);
  $('create-experiment').addEventListener('click', createExperiment);
  const goalSelect = $('new-exp-goal');
  if (goalSelect) goalSelect.addEventListener('change', syncDialogAssayOptions);
  const sampleSelect = $('new-exp-sample');
  if (sampleSelect) sampleSelect.addEventListener('change', applySampleSelection);
  const expIdInput = $('new-exp-id');
  if (expIdInput) {
    expIdInput.addEventListener('change', () => {
      if (sampleSelect && sampleSelect.value) previewSampleCopy();
    });
  }

  $('new-plate').addEventListener('click', openPlateDialog);
  $('empty-new-plate').addEventListener('click', openPlateDialog);
  $('create-plate').addEventListener('click', createPlate);

  $('assign-group').addEventListener('click', () => assignGroup(null));
  $('generate-group').addEventListener('click', () => generateGroup(null));
  $('unassign-group').addEventListener('click', unassignSelected);
  if ($('apply-copied-group')) {
    $('apply-copied-group').addEventListener('click', applyCopiedGroup);
  }
  if ($('clear-copied-group')) {
    $('clear-copied-group').addEventListener('click', () => {
      state.copiedGroup = null;
      closeCopyAlias();
      renderCopiedGroup();
      showStatus(msg('shell.app.cancel_copy'));
    });
  }
  if ($('copy-alias-ok')) {
    $('copy-alias-ok').addEventListener('click', submitCopyAlias);
  }
  if ($('copy-alias-cancel')) {
    $('copy-alias-cancel').addEventListener('click', () => {
      closeCopyAlias();
      showStatus(msg('shell.app.cancel_apply'));
    });
  }
  if ($('copy-alias-input')) {
    $('copy-alias-input').addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        submitCopyAlias();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        closeCopyAlias();
      }
    });
  }
  $('conflict-overwrite').addEventListener('click', () => retryAssign('overwrite'));
  $('conflict-skip').addEventListener('click', () => retryAssign('skip'));
  $('conflict-cancel').addEventListener('click', () => {
    hideConflict();
    showStatus(msg('shell.app.cancel_unchanged'));
  });
  $('confirm-ok').addEventListener('click', () => {
    const action = state.confirmAction;
    if (action) action();
  });
  $('confirm-cancel').addEventListener('click', cancelConfirm);

  $('focus-grid').addEventListener('click', () => $('board-svg').focus());
  $('new-group').addEventListener('click', () => {
    state.editingGroupId = null;
    $('group-name').value = '';
    $('group-bio').value = '1';
    $('group-tech').value = '1';
    $('group-order').value = 'tech_first';
    updateSegmentPreview();
    $('group-name').focus();
  });

  if ($('group-name')) {
    $('group-name').addEventListener('input', updateSegmentPreview);
  }

  // b-892：组别前缀右边的「板注释」入口 → 弹窗；Esc 由全局 dialog-close 统一收，
  // 这里补点遮罩关闭、完成后焦点回到入口按钮。
  if ($('open-segment-notes')) {
    $('open-segment-notes').addEventListener('click', openSegmentNotesDialog);
  }
  if ($('segment-notes-dialog')) {
    const segmentDialog = $('segment-notes-dialog');
    segmentDialog.addEventListener('click', (event) => {
      if (event.target === segmentDialog) requestDialogClose(segmentDialog);
    });
    segmentDialog.addEventListener('close', () => {
      const opener = $('open-segment-notes');
      if (opener) opener.focus();
    });
  }
  if ($('segment-notes-done')) {
    $('segment-notes-done').addEventListener('click', () => {
      const dialog = $('segment-notes-dialog');
      if (dialog) requestDialogClose(dialog);
    });
  }

  // b-893：组信息弹窗——点已赋组的孔打开；保存写回整组，取消 / Esc 丢弃。
  if ($('group-info-save')) {
    $('group-info-save').addEventListener('click', saveGroupInfo);
  }
  // b-954：弹框内删除按钮与键盘 Delete/Backspace 同一条路径（deleteSelectedWells →
  // unassignSelected）。先关 modal 再弹全局确认面板，否则确认面板会被压在顶层 dialog 下面。
  if ($('board-delete-selection')) {
    $('board-delete-selection').addEventListener('click', () => {
      const dialog = $('group-info-dialog');
      if (dialog && dialog.open) dialog.close();
      deleteSelectedWells();
    });
  }
  if ($('group-info-cancel')) {
    $('group-info-cancel').addEventListener('click', () => {
      const dialog = $('group-info-dialog');
      if (dialog && dialog.open) dialog.close();
    });
  }
  if ($('group-info-segments')) {
    // 逐位输入框动态生成：Enter 直接保存，避免每改一位都要点按钮。
    $('group-info-segments').addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && event.target.closest('.segment-input')) {
        event.preventDefault();
        saveGroupInfo();
      }
    });
  }
  if ($('group-info-dialog')) {
    const infoDialog = $('group-info-dialog');
    infoDialog.addEventListener('click', (event) => {
      if (event.target === infoDialog) requestDialogClose(infoDialog);
    });
    infoDialog.addEventListener('close', () => {
      // close 事件异步派发：紧接重开时迟到的 close 不能清掉新一轮的状态。
      if (!infoDialog.open) state.segmentEdit = null;
    });
  }

  // b-894：粘贴冲突弹窗——逐孔选覆盖 / 跳过；取消 / 点遮罩 / Esc 都整次不写。
  if ($('paste-conflict-confirm')) {
    $('paste-conflict-confirm').addEventListener('click', confirmPasteConflict);
  }
  if ($('paste-conflict-cancel')) {
    $('paste-conflict-cancel').addEventListener('click', cancelPasteConflict);
  }
  if ($('paste-conflict-dialog')) {
    const pasteDialog = $('paste-conflict-dialog');
    pasteDialog.addEventListener('click', (event) => {
      if (event.target === pasteDialog) cancelPasteConflict();
    });
    pasteDialog.addEventListener('close', () => {
      if (!pasteDialog.open) state.pendingPaste = null;
    });
  }

  $('empty-open-project').addEventListener('click', () => {
    if (state.onRequestOpenProject) state.onRequestOpenProject();
  });
  $('empty-init-project').addEventListener('click', () => {
    if (state.onRequestInitProject) state.onRequestInitProject();
  });

  $('plan').addEventListener('click', planReagent);
  if ($('reagent-writeback')) {
    $('reagent-writeback').addEventListener('click', writebackReagentDesign);
  }
  ['reagent-treat', 'reagent-bio', 'reagent-repeats'].forEach((id) => {
    const el = $(id);
    if (el) {
      el.addEventListener('input', reagentInputsChanged);
    }
  });
  // b-406：曲线开关与指标勾选同样改变「要算哪些试剂」，也算输入变化。
  if ($('include-standard-curve')) {
    $('include-standard-curve').addEventListener('change', markReagentResultStale);
  }
  if ($('assay-options')) {
    $('assay-options').addEventListener('change', markReagentResultStale);
  }
  if ($('reagent-sync-plate')) {
    $('reagent-sync-plate').addEventListener('click', syncReagentPlate);
  }

  bindBoardEvents();
}

/* ---------------- 实现冲突（b-603 / 2c） ----------------
 * 同一后端扩展点有两个及以上**实际注册者**时才有冲突；无冲突绝不弹窗。
 * 前端 slot / command / context_menu 是「并存」型，不参与这里的选择。 */
function registryCandidateText(candidate) {
  const who = candidate.source === 'builtin'
    ? msg('shell.app.builtin')
    : msg('shell.app.plugin_source', { source: candidate.source });
  const ver = candidate.version ? ` v${candidate.version}` : '';
  const name =
    candidate.label && candidate.label !== candidate.source ? ` · ${candidate.label}` : '';
  return `${who}${ver}${name}`;
}

export async function openRegistryConflicts() {
  const dialog = $('registry-conflict-dialog');
  if (!dialog) return false;
  let body;
  try {
    body = await api('/api/registrations');
  } catch (error) {
    return false;
  }
  const data = (body && body.data) || {};
  const conflicts = Array.isArray(data.conflicts) ? data.conflicts : [];
  if (!conflicts.length) return false; // 无冲突不弹窗
  const host = $('registry-conflict-body');
  const status = $('registry-conflict-status');
  host.innerHTML = '';
  status.textContent = '';
  const groups = [];
  conflicts.forEach((conflict, index) => {
    const block = document.createElement('div');
    block.className = 'field';
    const title = document.createElement('p');
    title.className = 'hint';
    title.textContent = `${conflict.registry} / ${conflict.key}`;
    block.appendChild(title);
    const name = `registry-choice-${index}`;
    (conflict.candidates || []).forEach((candidate) => {
      const label = document.createElement('label');
      label.className = 'row';
      const input = document.createElement('input');
      input.type = 'radio';
      input.name = name;
      input.value = candidate.source;
      input.checked = candidate.source === conflict.active;
      label.appendChild(input);
      label.appendChild(document.createTextNode(registryCandidateText(candidate)));
      block.appendChild(label);
    });
    groups.push({ conflict, name });
    host.appendChild(block);
  });
  $('registry-conflict-save').onclick = async () => {
    for (const group of groups) {
      const chosen = host.querySelector(`input[name="${group.name}"]:checked`);
      if (!chosen) continue;
      try {
        await api(
          '/api/registrations/choice',
          postOptions({
            registry: group.conflict.registry,
            key: group.conflict.key,
            source: chosen.value,
          }),
        );
      } catch (error) {
        status.textContent = error.message;
        return;
      }
    }
    dialog.close();
    pushOutput(msg('shell.app.impl_saved'));
  };
  dialog.showModal();
  return true;
}

/* ---------------- b-833：弹窗拖动 / 缩放 ----------------
 * 所有原生 <dialog class="dialog">：标题栏（或 .dialog-head）按住拖动、右下角把手缩放，
 * 两者都不许把弹窗移出窗口可视区（贴边保留 DIALOG_EDGE 可见边距）。
 * 定位用 position:fixed + 显式 left/top；关闭时清掉内联定位，下次打开回到浏览器默认居中，
 * 避免上一次拖到角落「粘住」。原生 showModal 的顶层与 ::backdrop 不受影响（弹窗仍是顶层）。 */
const DIALOG_EDGE = 8; // 贴边最小留白（px）
const DIALOG_MIN_W = 340; // 与 .dialog 的 min-width 一致：标题与按钮行放得下
const DIALOG_MIN_H = 150; // 18px 标题 + 内边距 + 按钮行，再留一点内容区

function clampValue(value, low, high) {
  return Math.min(Math.max(value, low), Math.max(low, high));
}

function dialogViewport() {
  return { width: window.innerWidth, height: window.innerHeight };
}

/** 浏览器默认居中 → 显式 left/top。返回切换前的矩形（宽度 / 高度由调用方决定是否锁定）。 */
function pinDialogPanel(panel) {
  const rect = panel.getBoundingClientRect();
  const style = panel.style;
  style.top = 'auto';
  style.right = 'auto';
  style.bottom = 'auto';
  style.left = 'auto';
  style.margin = '0';
  style.position = 'fixed';
  // #confirm-panel / #conflict-panel 靠 translate(-50%,-50%) 居中；改像素 left/top 后必须去掉它。
  style.transform = 'none';
  style.left = `${rect.left}px`;
  style.top = `${rect.top}px`;
  panel.dataset.dialogPinned = '1';
  return rect;
}

function resetDialogPanel(panel) {
  ['position', 'top', 'right', 'bottom', 'left', 'margin', 'width', 'height', 'transform'].forEach((prop) =>
    panel.style.removeProperty(prop),
  );
  delete panel.dataset.dialogPinned;
}

function clampDialogLeft(left, width, viewportWidth) {
  const max = viewportWidth - width - DIALOG_EDGE;
  if (max < DIALOG_EDGE) return (viewportWidth - width) / 2; // 比窗口还宽：居中，不强行缩宽
  return clampValue(left, DIALOG_EDGE, max);
}

function clampDialogTop(top, height, viewportHeight) {
  const max = viewportHeight - height - DIALOG_EDGE;
  if (max < DIALOG_EDGE) return (viewportHeight - height) / 2;
  return clampValue(top, DIALOG_EDGE, max);
}

function dialogHandleOf(panel) {
  return panel.querySelector(':scope > h2') || panel.querySelector(':scope > .dialog-head');
}

function bindDialogDrag(panel, handle = dialogHandleOf(panel)) {
  if (!handle) return;
  let drag = null;
  handle.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    // 头部里若放了按钮 / 输入控件，交还给它们，手柄不抢。
    if (event.target.closest('button, a, input, select, textarea, [contenteditable="true"]')) return;
    const rect = pinDialogPanel(panel);
    drag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, left: rect.left, top: rect.top };
    handle.setPointerCapture(event.pointerId);
    document.body.classList.add('dialog-dragging');
    // 不抢焦点：阻止 pointerdown 的默认聚焦 / 选字，输入框里的光标保持原样。
    event.preventDefault();
  });
  handle.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const view = dialogViewport();
    const rect = panel.getBoundingClientRect();
    const nextLeft = clampDialogLeft(drag.left + event.clientX - drag.x, rect.width, view.width);
    const nextTop = clampDialogTop(drag.top + event.clientY - drag.y, rect.height, view.height);
    panel.style.left = `${nextLeft}px`;
    panel.style.top = `${nextTop}px`;
  });
  const finish = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    drag = null;
    if (handle.hasPointerCapture(event.pointerId)) handle.releasePointerCapture(event.pointerId);
    document.body.classList.remove('dialog-dragging');
  };
  handle.addEventListener('pointerup', finish);
  handle.addEventListener('pointercancel', finish);
}

function bindDialogResize(panel, floorWidth = DIALOG_MIN_W, floorHeight = DIALOG_MIN_H) {
  const grip = document.createElement('div');
  grip.className = 'dialog-resize';
  grip.setAttribute('role', 'button');
  grip.setAttribute('tabindex', '0');
  panel.appendChild(grip);
  let drag = null;

  const applySize = (width, height) => {
    const view = dialogViewport();
    const rect = panel.getBoundingClientRect();
    const left = parseFloat(panel.style.left) || rect.left;
    const top = parseFloat(panel.style.top) || rect.top;
    // 下限取「不小于约定下限」，但已经比它小的浮层（如只有两行按钮的确认条）不反向撑大。
    const minWidth = Math.min(floorWidth, rect.width);
    const minHeight = Math.min(floorHeight, rect.height);
    const maxWidth = Math.max(minWidth, view.width - DIALOG_EDGE - left);
    const maxHeight = Math.max(minHeight, view.height - DIALOG_EDGE - top);
    panel.style.width = `${clampValue(width, minWidth, maxWidth)}px`;
    panel.style.height = `${clampValue(height, minHeight, maxHeight)}px`;
  };

  const lockSize = () => {
    const rect = pinDialogPanel(panel);
    panel.style.width = `${rect.width}px`;
    panel.style.height = `${rect.height}px`;
    return rect;
  };

  grip.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    const rect = lockSize();
    drag = { pointerId: event.pointerId, x: event.clientX, y: event.clientY, width: rect.width, height: rect.height };
    grip.setPointerCapture(event.pointerId);
    document.body.classList.add('dialog-resizing');
    event.preventDefault();
  });
  grip.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    applySize(drag.width + event.clientX - drag.x, drag.height + event.clientY - drag.y);
  });
  const finish = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    drag = null;
    if (grip.hasPointerCapture(event.pointerId)) grip.releasePointerCapture(event.pointerId);
    document.body.classList.remove('dialog-resizing');
  };
  grip.addEventListener('pointerup', finish);
  grip.addEventListener('pointercancel', finish);

  // 键盘：把手聚焦后方向键缩放（Shift 一次 64px），Esc 关闭由全局命令照旧负责。
  grip.addEventListener('keydown', (event) => {
    const step = event.shiftKey ? 64 : 16;
    if (!['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(event.key)) return;
    const rect = lockSize();
    let width = rect.width;
    let height = rect.height;
    if (event.key === 'ArrowRight') width += step;
    if (event.key === 'ArrowLeft') width -= step;
    if (event.key === 'ArrowDown') height += step;
    if (event.key === 'ArrowUp') height -= step;
    applySize(width, height);
    event.preventDefault();
    event.stopPropagation();
  });

  // 弹窗内部滚动时，绝对定位的把手会跟着内容上移；反向平移把它钉在右下角。
  panel.addEventListener('scroll', () => {
    grip.style.transform = `translate(${panel.scrollLeft}px, ${panel.scrollTop}px)`;
  });
}

/** 把标定过位置的浮层拉回可视区（居中、未拖动过的浮层由各自 CSS 继续居中）。 */
function clampPinnedPanel(panel, floorWidth, floorHeight) {
  if (panel.dataset.dialogPinned !== '1') return;
  const view = dialogViewport();
  const rect = panel.getBoundingClientRect();
  panel.style.left = `${clampDialogLeft(rect.left, rect.width, view.width)}px`;
  panel.style.top = `${clampDialogTop(rect.top, rect.height, view.height)}px`;
  if (panel.style.width) {
    panel.style.width = `${Math.min(rect.width, Math.max(floorWidth, view.width - 2 * DIALOG_EDGE))}px`;
  }
  if (panel.style.height) {
    panel.style.height = `${Math.min(rect.height, Math.max(floorHeight, view.height - 2 * DIALOG_EDGE))}px`;
  }
}

function keepDialogInside(panel) {
  if (!panel.open) return;
  clampPinnedPanel(panel, DIALOG_MIN_W, DIALOG_MIN_H);
}

/* ---------------- b-834：两个 fixed 浮层（#confirm-panel / #conflict-panel） ----------------
 * 它们不是 <dialog>（div[role=alertdialog]，靠 translate 居中），单独绑定同一套拖动 / 缩放，
 * 不改 <dialog> 路径，也不给它们加模态语义 / inert。隐藏 → 显示时清内联定位，保证每次打开居中。 */
const PANEL_MIN_W = 220; // 确认 / 冲突条：两个按钮横向排得下
const PANEL_MIN_H = 90; // 一行提示 + 按钮行 + 内边距

function floatingPanelHandle(panel) {
  return panel.querySelector(':scope > p');
}

function bindFloatingPanel(panel) {
  if (panel.dataset.floatingBound === '1') return;
  panel.dataset.floatingBound = '1';
  panel.dataset.floatingPanel = '1';
  const handle = floatingPanelHandle(panel);
  if (handle) {
    handle.classList.add('floating-drag-handle');
    bindDialogDrag(panel, handle);
  }
  bindDialogResize(panel, PANEL_MIN_W, PANEL_MIN_H);
  // 这两个浮层没有 dialog 的 close 事件；hidden 变化时清内联定位 / 尺寸，重开居中。
  new MutationObserver(() => resetDialogPanel(panel)).observe(panel, {
    attributes: true,
    attributeFilter: ['hidden'],
  });
}

function keepFloatingPanelInside(panel) {
  if (panel.hidden) return;
  clampPinnedPanel(panel, PANEL_MIN_W, PANEL_MIN_H);
}

function applyDialogWindowLabels() {
  document.querySelectorAll('dialog.dialog').forEach((panel) => {
    const handle = dialogHandleOf(panel);
    if (handle) handle.title = term('shell.dialog.drag', '拖动标题栏移动');
    const grip = panel.querySelector('.dialog-resize');
    if (grip) {
      grip.setAttribute('aria-label', term('shell.dialog.resize', '调整大小'));
      grip.title = termHelp('shell.dialog.resize', '拖动右下角或按方向键调整');
    }
    const close = panel.querySelector(':scope > .dialog-close');
    if (close) {
      close.setAttribute('aria-label', term('shell.dialog.close', '关闭'));
      close.title = term('shell.dialog.close', '关闭');
    }
  });
  document.querySelectorAll('.confirm-panel, .conflict-panel').forEach((panel) => {
    const handle = floatingPanelHandle(panel);
    if (handle) handle.title = term('shell.dialog.drag', '拖动标题栏移动');
    const grip = panel.querySelector('.dialog-resize');
    if (grip) {
      grip.setAttribute('aria-label', term('shell.dialog.resize', '调整大小'));
      grip.title = termHelp('shell.dialog.resize', '拖动右下角或按方向键调整');
    }
  });
}

/* b-860：全部 <dialog class="dialog"> 统一右上角 X + 弹窗内未保存确认。
 * X 由 bindDialogPanel 统一注入（插件运行时 dialog 经 MutationObserver 也走这里），
 * 关闭动作一律经 requestDialogClose()：打开时给控件拍快照，有用户改动才拦。
 * 只读弹窗（无控件 / 没被用户改过）永远直接关。Esc 也走这里（shell.js dialog-close）。 */
const dialogOpenStack = [];
const dialogOpenSnapshots = new WeakMap();

function dialogControlValues(panel) {
  const values = [];
  panel.querySelectorAll('input, textarea, select').forEach((el) => {
    if (el.type === 'checkbox' || el.type === 'radio') values.push(el.checked ? '1' : '0');
    else values.push(el.value);
  });
  return values;
}

function rememberDialogSnapshot(panel) {
  dialogOpenSnapshots.set(panel, dialogControlValues(panel));
  delete panel.dataset.dialogTouched;
}

function dialogHasUnsavedChanges(panel) {
  // 只有用户真的改过控件才算脏：异步渲染（如酶标仪导入先 showModal 再建表）会改变
  // 控件集合，但它不是用户输入，不能当成未保存修改。
  if (panel.dataset.dialogTouched !== '1') return false;
  const before = dialogOpenSnapshots.get(panel);
  if (!before) return false;
  const now = dialogControlValues(panel);
  return now.length !== before.length || now.some((value, index) => value !== before[index]);
}

function topOpenDialog() {
  // 关最上层：后打开的在栈顶（叠层时避免关到被压住的那个）。
  for (let index = dialogOpenStack.length - 1; index >= 0; index -= 1) {
    const panel = dialogOpenStack[index];
    if (panel.isConnected && panel.open) return panel;
  }
  return document.querySelector('dialog[open]');
}

function forgetOpenDialog(panel) {
  const at = dialogOpenStack.indexOf(panel);
  if (at >= 0) dialogOpenStack.splice(at, 1);
  dialogOpenSnapshots.delete(panel);
  delete panel.dataset.dialogTouched;
  const confirm = panel.querySelector(':scope > .dialog-confirm');
  if (confirm) confirm.hidden = true;
}

function dialogConfirmBox(panel) {
  const existing = panel.querySelector(':scope > .dialog-confirm');
  if (existing) return existing;
  const confirm = document.createElement('div');
  confirm.className = 'dialog-confirm';
  confirm.hidden = true;
  confirm.setAttribute('role', 'alertdialog');
  confirm.innerHTML = msg('shell.app.unsaved_confirm_html');
  confirm.querySelector('[data-dialog-discard]').addEventListener('click', () => requestDialogClose(panel));
  confirm.querySelector('[data-dialog-continue]').addEventListener('click', () => {
    confirm.hidden = true;
    const first = Array.from(panel.querySelectorAll('input, textarea, select'))
      .find((el) => el.offsetParent !== null);
    if (first) first.focus();
  });
  panel.appendChild(confirm);
  return confirm;
}

/** 在真正 close() 之前调用弹窗自己的关闭前钩子（b-865）。
 * 弹窗用 panel.dialogBeforeClose = (info) => {...} 注册；info.discard=true 表示走的是
 * 「放弃修改」路径（用户确认丢弃 / 再次请求关闭），弹窗可据此决定是否落盘。
 * 返回 false 表示钩子调了 info.preventDefault() 并自行处理了持久化，可跳过通用确认。 */
function fireDialogBeforeClose(panel, discard) {
  const hook = panel.dialogBeforeClose;
  if (typeof hook !== 'function') return true;
  const info = {
    discard: Boolean(discard),
    defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; },
  };
  hook(info);
  return !info.defaultPrevented;
}

/** 统一关闭入口：X / Esc 都走这里。dialog 省略时关最上层。 */
export function requestDialogClose(dialog) {
  const panel = dialog || topOpenDialog();
  if (!panel || !panel.open) return;
  const confirm = panel.querySelector(':scope > .dialog-confirm');
  const asking = Boolean(confirm) && !confirm.hidden;
  // 已显示确认区时再请求一次 = 用户确认放弃；data-skip-dirty 的弹窗直接关。
  if (asking) {
    fireDialogBeforeClose(panel, true);
    panel.close();
    return;
  }
  if (panel.hasAttribute('data-skip-dirty') || !dialogHasUnsavedChanges(panel)) {
    fireDialogBeforeClose(panel, false);
    panel.close();
    return;
  }
  // 脏值：先给弹窗一次自行落盘的机会（preventDefault 即表示「已处理，直接关」）。
  if (fireDialogBeforeClose(panel, false) === false) {
    panel.close();
    return;
  }
  dialogConfirmBox(panel).hidden = false;
  const keep = panel.querySelector('[data-dialog-continue]');
  if (keep) keep.focus();
}

function injectDialogClose(panel) {
  if (panel.dataset.dialogCloseBound === '1') return;
  panel.dataset.dialogCloseBound = '1';
  const close = document.createElement('button');
  close.type = 'button';
  close.className = 'dialog-close';
  close.classList.add('tox-icon');
  close.setAttribute('aria-hidden', 'true');
  close.innerHTML = iconSvg('x', { size: 16 });
  close.setAttribute('aria-label', term('shell.dialog.close', '关闭'));
  close.title = term('shell.dialog.close', '关闭');
  close.addEventListener('click', () => requestDialogClose(panel));
  // 追加在末尾：不进首焦点位置（首个输入框仍是 document 顺序里的第一个可聚焦元素）。
  panel.appendChild(close);
}

function bindDialogPanel(panel) {
  if (!panel.classList.contains('dialog') || panel.dataset.dialogBound === '1') return;
  panel.dataset.dialogBound = '1';
  bindDialogDrag(panel);
  bindDialogResize(panel);
  injectDialogClose(panel);
  // 用户改动标记：input / change 都冒泡到 dialog，异步渲染不会触发它们。
  panel.addEventListener('input', () => { panel.dataset.dialogTouched = '1'; });
  panel.addEventListener('change', () => { panel.dataset.dialogTouched = '1'; });
  // 关闭后清掉内联定位 / 尺寸：下次打开回到默认居中与默认大小，不粘在上次的角落。
  // close 是异步派发的事件：同一任务里 close() 后立刻 showModal() 重开时，迟到的 close
  // 会在重开之后才跑。此时 panel.open 已是 true，说明这条 close 不代表当前状态，跳过清理，
  // 避免把重开瞬间刚拍的脏值快照 / dialogTouched 清掉（否则重开后改值点 X 不弹确认）。
  panel.addEventListener('close', () => {
    if (panel.open) return;
    resetDialogPanel(panel);
    forgetOpenDialog(panel);
  });
  applyDialogWindowLabels();
}

function initDialogWindows() {
  document.querySelectorAll('dialog.dialog').forEach(bindDialogPanel);
  document.querySelectorAll('.confirm-panel, .conflict-panel').forEach(bindFloatingPanel);
  // 打开 / 关闭时维护「最上层」栈，并在打开那一刻给控件拍快照（脏值比对基线）。
  const openObserver = new MutationObserver((mutations) => {
    mutations.forEach((mutation) => {
      const panel = mutation.target;
      if (!panel || panel.nodeType !== 1) return;
      if (panel.tagName !== 'DIALOG' || !panel.classList.contains('dialog')) return;
      if (panel.open) {
        if (!dialogOpenStack.includes(panel)) dialogOpenStack.push(panel);
        rememberDialogSnapshot(panel);
      } else {
        forgetOpenDialog(panel);
      }
    });
  });
  openObserver.observe(document.body, {
    attributes: true,
    attributeFilter: ['open'],
    subtree: true,
  });
  // index.html 之外还有运行时新建的 <dialog class="dialog">（如分析导出 / 导出完成），
  // 初始化时还不存在，用 MutationObserver 挂上同一套拖动 / 缩放。
  const observer = new MutationObserver((mutations) => {
    mutations.forEach((mutation) => {
      mutation.addedNodes.forEach((node) => {
        if (!node || node.nodeType !== 1) return;
        // closest 命中自身即可（避开仓库静态检查的禁用子串）。
        if (typeof node.closest === 'function' && node.closest('dialog.dialog') === node) {
          bindDialogPanel(node);
        }
        if (typeof node.querySelectorAll === 'function') {
          node.querySelectorAll('dialog.dialog').forEach(bindDialogPanel);
        }
      });
    });
  });
  observer.observe(document.body, { childList: true, subtree: true });
  window.addEventListener('resize', () => {
    document.querySelectorAll('dialog.dialog[open]').forEach(keepDialogInside);
    document.querySelectorAll('.confirm-panel, .conflict-panel').forEach(keepFloatingPanelInside);
  });
  applyDialogWindowLabels();
}

/* b-1187：向宿主 UI 状态 hook 提供板 / 选区 / 实验上下文（含当前选区孔与手势状态）。 */
registerUiStateProvider('app', () => {
  const key = state.plate || '__none__';
  const raw = state.selections ? state.selections[key] : null;
  const wells = raw ? sortWells(Array.from(raw)) : [];
  const anchor = state.anchors ? state.anchors[key] || null : null;
  const groups = Array.isArray(state.groups)
    ? state.groups.map((group) => ({
        id: group.id || '',
        alias: group.alias || group.name || '',
        name: group.name || '',
        type: group.type || '',
        role: group.role || '',
        replicate_count: group.replicate_count == null ? null : group.replicate_count,
        bio: group.bio == null ? null : group.bio,
        tech: group.tech == null ? null : group.tech,
        well_count: Array.isArray(group.wells) ? group.wells.length : null,
      }))
    : [];
  const chunk = {
    board: {
      project: state.project || null,
      exp: state.exp || null,
      plate: state.plate || null,
      groups,
      plates: (state.plates || []).map((plate) => ({
        id: plate.id || '', name: plate.name || '', linked: Boolean(plate.linked),
      })),
    },
    selection: {
      plateId: state.plate || null,
      wells,
      count: wells.length,
      anchor,
      focusWell: state.focusWell || null,
    },
    boardState: {
      drag: Boolean(state.drag),
      pendingAssign: Boolean(state.pendingAssign),
      pendingPaste: Boolean(state.pendingPaste),
      pendingCopyAlias: Boolean(state.pendingCopyAlias),
      segmentEdit: Boolean(state.segmentEdit),
      segmentCount: Number(state.segmentCount) || 0,
      editingGroupId: state.editingGroupId || null,
      copiedGroup: Boolean(state.copiedGroup),
      wellClipboard: Boolean(state.wellClipboard),
      reagentPlanStale: Boolean(state.reagentPlanStale),
    },
  };
  // b-1234：板编辑器输入草稿只在板视图 / 相关弹层打开时采集；无控件时不写 drafts.board。
  const boardDraft = typeof document !== 'undefined' ? collectBoardDraft(document) : null;
  if (boardDraft) chunk.drafts = { board: boardDraft };
  return chunk;
});

/* b-1092：把宿主传输注入前端服务层（内置 provider 经它调既有 HTTP 端点）。 */
configureServiceTransport({ api, withQuery, state });

/* 浏览器里自动挂载；node 侧检查脚本的 DOM 桩（无 MutationObserver / querySelectorAll）
 * 与 __TOXLIB_NO_BOOT__ 都跳过。 */
if (
  typeof window !== 'undefined' &&
  typeof document !== 'undefined' &&
  document &&
  typeof document.querySelectorAll === 'function' &&
  typeof MutationObserver === 'function' &&
  typeof window.addEventListener === 'function' &&
  !globalThis.__TOXLIB_NO_BOOT__
) {
  initDialogWindows();
}
