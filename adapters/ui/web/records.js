/* Experiment records view (b-559). All visible text comes from labels.json. */
import { term, msg, opt } from './app.js';
import { getService } from './services.mjs';
import { emit } from './events.mjs';
import { emitUiEvent, registerUiStateProvider } from './ui_host.mjs';
import { planRecordDraftDiscard } from './tab_close_guard.mjs';

import {
  GRID_SHAPES,
  emptyGrid,
  setDefaultGroupColumnNames,
  normalizeGrid,
  gridToRows,
  gridFromRows,
  gridFromGroups,
  gridHasData,
  clearGridData,
  switchShape,
  validateGrid,
  parseClipboard,
  looksLikeHeader,
  applyPaste,
  navigate,
  selectionOf,
  selectionCells,
  selectRow,
  selectColumn,
  selectAll,
  clearSelection,
  setCellValue,
  setRowField,
  addGridRow,
  addGridColumn,
  deleteGridRow,
  deleteGridColumn,
  countColumnValues,
  countRowValues,
  rowDisplayFields,
  rowUnitSummary,
  gridUnitSummary,
  setAllUnits,
  setRowUnit,
  setCellUnit,
  cellAt,
  repsOf,
  columnStats,
  statsCellKey,
  exclusionCell,
  exclusionCellMap,
  exclusionLocatableCell,
  exclusionOrdinalAt,
  semanticCoordAt,
  remapExclusionsAfterDelete,
  repinExclusions,
  percentColumnReport,
  RNA_METRICS,
  emptyRnaGrid,
  rnaGridFromRows,
  rnaGridToRows,
  validateRnaGrid,
  addRnaRow,
  deleteRnaRow,
  setRnaField,
  retableFormulas,
} from './record_grid.mjs';
/* b-1550：抗氧化酶活性面板的纯逻辑 + 读数 QC（分区 / 格式化）。 */
import { formatQc, partitionQc } from './instrument_import.mjs';
import {
  ASSAY_ORDER,
  ASSAY_UNITS,
  STANDARD_SPEC,
  buildComputePayload,
  buildImportPayload,
  canonicalAssay,
  collectStandardGroups,
  controlRolesForAssay,
  createImportItem,
  detectAssay,
  extractAssayResults,
  findDuplicateImportName,
  formatWarnings,
  importItemResults,
  moveImportItem,
  nextImportName,
  paramDefaultsForAssay,
  paramFieldsForAssay,
  parseWellFromNote,
  removeImportItem,
  summarizeImportItem,
  validateImportNames,
} from './antioxidant_entry.mjs';
/* b-1550：记录页 qPCR 分析组件与分析视图共用中立渲染模块（不 import qpcr.js）。 */
import {
  applySelection as applyQpcrSelection,
  bindWellClick as bindQpcrWellClick,
  ensureDesignBoard,
  ensureStatusBoard,
  renderGroupsTable as renderQpcrGroupsTable,
  renderMetaSections,
  renderWellDetail as renderQpcrWellDetail,
  numText as qpcrNumText,
} from './qpcr_analysis.mjs';
/* b-638：qPCR 录入（导入 → compute → 保存为实验记录）走中立共享模块，
   不 import qpcr.js（不共享它的模块级 view.exp）。 */
import {
  DEFAULT_REFERENCE_GENES,
  TECH_AGG_OPTIONS,
  chooseQpcrFile,
  computeQpcr,
  createEntryState,
  loadQpcrDesign,
  loadQpcrExperimentStates,
} from './qpcr_entry.mjs';
/* b-1109：LC50 录入迁入实验记录表单，复用 probit_entry.mjs 纯变换与结果标签页。 */
import {
  addControl,
  addWideRow,
  buildProbitParams,
  collectWideTable,
  defaultLc50RowCount,
  defaultWideTable,
  expandToLongRows,
  lc50ExtrasOf,
  lc50ParamsOf,
  normalizeControls,
  normalizeEntryMode,
  removeControl,
  removeWideRow,
  shouldSuggestLc50Split,
  splitAggregateWideTable,
  switchEntryMode,
  validateControls,
  validateProbitInput,
  wideTableFromRows,
} from './probit_entry.mjs';
import { resultTabKey, resultTabOpenOptions, resultTabTitle } from './analysis.js';
/* b-1535 attempt-2：四部分富文本正文（白名单消毒 + 工具栏）。 */
import {
  formatDateDisplay,
  formatDateRangeDisplay,
  formatDateRangeList,
  isIsoDate,
  parseRecordDateInput,
} from './record_date.mjs';
import {
  RICH_TOOLS,
  escapeHtmlAttr,
  escapeHtmlText,
  readRichEditorValue,
  richTextPlain,
  sanitizeRichHtml,
  storedRichToEditorHtml,
} from './rich_text.mjs';

const KINDS = ['general', 'rna', 'qpcr', 'lc50', 'antioxidant_enzyme'];
const COLUMNS = [
  ['group', 'records.rows.group'],
  ['series', 'records.rows.series'],
  ['value', 'records.rows.value'],
  ['unit', 'records.rows.unit'],
  ['replicate', 'records.rows.replicate'],
  ['note', 'records.rows.note'],
];

const state = {
  kind: '',
  filterExp: null,
  since: '',
  until: '',
  q: '',
  items: null,
  detail: null,
  formOpen: false,
  editingId: null,
  formPhotos: [],
  previewLimit: 20,
  refMaps: null,
  refProject: null,
  /* b-617：录入网格状态（UI 视图，不落库）。 */
  grid: null,
  /* b-623：当前网格按哪个实验的设计组建列；换实验时按它回滚下拉。 */
  gridExperiment: '',
  /* b-623：实验设计缓存（key = project\0exp_id），避免每次开表单都请求。 */
  experimentDesigns: new Map(),
  /* b-631：实验类型（purpose）缓存；RNA 录入入口只对 qPCR 目的实验显示。 */
  expTypes: new Map(),
  /* b-631：RNA 批量表格状态（一条记录 = 一批）。 */
  rnaGrid: null,
  /* b-638：qPCR 录入面板状态（导入 → compute → 保存为实验记录）。 */
  qpcr: null,
  /* b-1109：LC50 两块宽表录入面板状态（kind=lc50）。 */
  lc50: null,
  /* b-1550：抗氧化酶活性面板状态（导入 → 计算 → 保存 antioxidant_enzyme 记录）。 */
  antioxidant: null,
  /* b-638：编辑 qPCR 记录时保留原长表，元信息修订原样写回（revise 不收 qpcr_results）。 */
  editingRows: null,
  /* b-623：refs.samples 界面已去掉；旧记录的值暂存在这里，revise 时原样写回。 */
  formRefSamples: [],
  /* b-836：记录级变量 / 派生公式（表单状态；保存进 record.json，不进 data.csv）。 */
  formVariables: [],
  formFormulas: [],
  /* b-851：删表连带移除公式时，清空派生前最后一次预览（旧值不再代表当前结果），
     只留一句说明「删表带走 N 条公式、预览已清空」。 */
  droppedFormulaCount: 0,
  /* b-844：一条记录可有多张表；state.grid 始终指向当前表（兼容既有网格函数）。 */
  formTables: [],
  activeTable: 0,
  preprocessTimer: null,
  preprocessSeq: 0,
  seq: 0,
  /* b-1535：当前记录标签页 key（''=概览；record:<id> / record:new:<seq>）。 */
  tabKey: '',
  formDetail: null,
  /* b-1535 attempt-2：表单是否已完成一次渲染（加载中不写草稿快照，避免空模板覆写缓存）。 */
  formReady: false,
};

let built = false;
let searchTimer = null;
/* b-1535：每条记录一个标签页；切标签会重渲染同一 section，未保存草稿按 tab key
   缓存在内存里（切回来恢复，不丢输入）。 */
const tabCache = new Map();
let newRecordSeq = 0;
/* b-1535：记录页渲染令牌。openForm 内含多个 await；切标签 / 关闭时令牌递增，
   过期续体不再写 DOM / 绑监听器（否则会把监听器绑到下一个标签的表单上）。 */
let renderToken = 0;
const FORM_SCALAR_IDS = [
  'records-form-date',
  'records-form-timepoint',
  'records-form-operator',
  'records-form-title',
  'records-form-summary',
  'records-form-objective-text',
  'records-form-materials-text',
  'records-form-results-text',
  'records-form-analysis-text',
  'records-form-notes',
  'records-form-method',
  'records-form-instrument',
  'records-form-rows',
];

function label(host, code, fallback) {
  return host.term(code, fallback || code);
}

/** Long-form text (definition) with {name} placeholders filled in. */
function message(host, code, vars) {
  const entry = (host.app.state.labels || {})[code] || {};
  let out = entry.definition || entry.help || code;
  Object.keys(vars || {}).forEach((key) => {
    out = out.split(`{${key}}`).join(String(vars[key]));
  });
  return out;
}

function node(tag, cls, textValue) {
  const el = document.createElement(tag);
  if (cls) el.className = cls;
  if (textValue !== undefined) el.textContent = textValue;
  return el;
}

/** b-1535 attempt-3：输入框下方说明取 labels definition/help（不重复标题）；没有就隐藏。 */
function fieldDescription(host, code) {
  const labels = (host.app && host.app.state && host.app.state.labels) || {};
  const entry = labels[code] || {};
  const desc = String(entry.definition || entry.help || '').trim();
  const title = String(entry.zh || '').trim();
  if (!desc || desc === title) return '';
  return desc;
}

/** b-1535 attempt-3：实验日期文本校验（单日任意非减号分隔 / 减号区间）。 */
function updateDateError(host, text) {
  const errEl = host.$('records-form-date-error');
  const input = host.$('records-form-date');
  if (errEl) {
    errEl.textContent = text || '';
    errEl.hidden = !text;
  }
  if (input) {
    if (text) input.setAttribute('aria-invalid', 'true');
    else input.removeAttribute('aria-invalid');
  }
}

function validateDateField(host) {
  const input = host.$('records-form-date');
  const raw = input ? input.value : '';
  const parsed = parseRecordDateInput(raw);
  if (!parsed.error) {
    updateDateError(host, '');
    return parsed;
  }
  const base = message(host, 'records.date.invalid');
  const detail = `${base}：${raw.trim() || '（空）'}（${parsed.error}）`;
  updateDateError(host, detail);
  return { ...parsed, message: detail };
}

function parseCurrentDateIso(host) {
  const input = host.$('records-form-date');
  const parsed = parseRecordDateInput(input ? input.value : '');
  return parsed.error ? '' : parsed.date;
}

/** b-1535 attempt-2：富文本 contenteditable 与普通 input/textarea 统一读写。 */
function fieldValue(el) {
  if (!el) return null;
  if (el.classList && el.classList.contains('rich-content')) return el.innerHTML;
  return el.value;
}

function setFieldValue(el, value) {
  if (!el) return;
  if (el.classList && el.classList.contains('rich-content')) {
    el.innerHTML = storedRichToEditorHtml(value == null ? '' : value);
    return;
  }
  el.value = value == null ? '' : String(value);
}

function isRichEditor(el) {
  return Boolean(el && el.classList && el.classList.contains('rich-content'));
}

/** b-1535 attempt-2：给每个富文本正文挂工具栏（H/B/I/U/S/A/列表/引用/代码/表格/
 *  链接/图片/分隔线/对齐/Ω/上标/下标）。工具栏按钮不占静态 DOM id，用 data-rich-* 标识。 */
function mountRichEditors(host, root) {
  if (!root || typeof root.querySelectorAll !== 'function') return;
  const richTable = '<table><thead><tr><th>列1</th><th>列2</th><th>列3</th></tr></thead>'
    + '<tbody><tr><td><br></td><td><br></td><td><br></td></tr>'
    + '<tr><td><br></td><td><br></td><td><br></td></tr></tbody></table>';
  root.querySelectorAll('.rich-editor').forEach((shell) => {
    const editor = shell.querySelector('.rich-content');
    const toolbar = shell.querySelector('.rich-toolbar');
    if (!editor || !toolbar) return;
    editor.dataset.placeholder = label(host, 'rich.placeholder', '在这里输入正文…');
    toolbar.setAttribute('aria-label', label(host, 'rich.toolbar', '格式工具栏'));
    let savedRange = null;
    const saveRange = () => {
      if (typeof window === 'undefined' || !window.getSelection) return;
      const sel = window.getSelection();
      if (!sel || !sel.rangeCount) return;
      const range = sel.getRangeAt(0);
      if (editor.contains(range.commonAncestorContainer)) savedRange = range.cloneRange();
    };
    const restoreRange = () => {
      editor.focus();
      if (!savedRange || typeof window === 'undefined' || !window.getSelection) return;
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(savedRange);
    };
    ['keyup', 'mouseup', 'input', 'focus'].forEach((type) => editor.addEventListener(type, saveRange));
    const afterCommand = () => {
      saveRange();
      editor.dispatchEvent(new Event('input', { bubbles: true }));
    };
    const runCommand = (spec) => {
      restoreRange();
      const cmd = spec.cmd;
      /* 行内格式用语义标签（<b>/<i>/<u>/<strike>）；对齐用 style 保留 text-align。 */
      try {
        document.execCommand('styleWithCSS', false, String(cmd).startsWith('justify'));
      } catch (err) { /* ignore */ }
      if (cmd === 'heading' || cmd === 'quote' || cmd === 'code') {
        const target = { heading: 'h2', quote: 'blockquote', code: 'pre' }[cmd];
        const current = String(document.queryCommandValue('formatBlock') || '')
          .toLowerCase().replace(/[<>]/g, '');
        document.execCommand('formatBlock', false, current === target ? 'p' : target);
      } else if (cmd === 'table') {
        document.execCommand('insertHTML', false, richTable);
      } else if (cmd === 'hr') {
        document.execCommand('insertHorizontalRule', false);
      } else if (cmd === 'symbol') {
        document.execCommand('insertText', false, 'Ω');
      } else if (cmd === 'link') {
        openPanel('link');
        return;
      } else if (cmd === 'image') {
        openPanel('image');
        return;
      } else {
        document.execCommand(cmd, false);
      }
      afterCommand();
    };
    RICH_TOOLS.forEach((spec) => {
      const labelText = label(host, spec.code, spec.glyph || spec.code);
      if (spec.color) {
        const wrap = node('label', 'rich-btn rich-color-btn' + (spec.className ? ` ${spec.className}` : ''));
        wrap.title = labelText;
        wrap.appendChild(node('span', 'rich-color-glyph', spec.glyph));
        const color = node('input');
        color.type = 'color';
        color.value = spec.color === 'foreColor' ? '#111111' : '#ffff00';
        color.setAttribute('aria-label', labelText);
        color.title = labelText;
        color.dataset.richColor = spec.color;
        color.addEventListener('input', () => {
          restoreRange();
          try { document.execCommand('styleWithCSS', false, true); } catch (err) { /* ignore */ }
          document.execCommand(spec.color, false, color.value);
          afterCommand();
        });
        wrap.appendChild(color);
        toolbar.appendChild(wrap);
        return;
      }
      const btn = node('button', 'rich-btn' + (spec.className ? ` ${spec.className}` : ''), spec.glyph || spec.code);
      btn.type = 'button';
      btn.dataset.richCmd = spec.cmd;
      btn.title = labelText;
      btn.setAttribute('aria-label', labelText);
      btn.addEventListener('mousedown', (event) => event.preventDefault());
      btn.addEventListener('click', (event) => {
        event.preventDefault();
        saveRange();
        runCommand(spec);
      });
      toolbar.appendChild(btn);
    });
    /* 链接 / 图片：点按钮展开小块 URL 输入（不用阻塞式 window.prompt）。 */
    const panel = node('div', 'rich-url-panel');
    panel.hidden = true;
    const urlInput = node('input', 'rich-url-input');
    urlInput.type = 'text';
    urlInput.placeholder = 'https://';
    urlInput.setAttribute('aria-label', label(host, 'rich.link', '插入链接'));
    const insertBtn = node('button', 'secondary mini-btn', label(host, 'rich.insert', '插入'));
    insertBtn.type = 'button';
    insertBtn.dataset.richUrlOk = '1';
    const cancelBtn = node('button', 'secondary mini-btn', label(host, 'rich.cancel', '取消'));
    cancelBtn.type = 'button';
    panel.append(urlInput, insertBtn, cancelBtn);
    shell.appendChild(panel);
    let urlKind = '';
    const openPanel = (kind) => {
      urlKind = kind;
      urlInput.value = '';
      panel.hidden = false;
      urlInput.focus();
    };
    const closePanel = () => {
      urlKind = '';
      panel.hidden = true;
    };
    const confirmUrl = () => {
      const url = urlInput.value.trim();
      if (!url) return;
      let selectedText = '';
      if (savedRange) selectedText = String(savedRange.toString() || '').trim();
      const raw = urlKind === 'image'
        ? `<img src="${url.replace(/"/g, '&quot;')}" alt="">`
        : `<a href="${url.replace(/"/g, '&quot;')}">${escapeHtmlText(selectedText || url)}</a>`;
      const safe = sanitizeRichHtml(raw);
      closePanel();
      if (!safe) return;
      restoreRange();
      document.execCommand('insertHTML', false, safe);
      afterCommand();
    };
    insertBtn.addEventListener('click', (event) => {
      event.preventDefault();
      confirmUrl();
    });
    cancelBtn.addEventListener('click', (event) => {
      event.preventDefault();
      closePanel();
      restoreRange();
    });
    urlInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        confirmUrl();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        closePanel();
        restoreRange();
      }
    });
  });
}

/** b-1535：记录显示名优先级 title → summary → date → record_id。 */
export function recordDisplayName(item) {
  const source = item || {};
  return String(
    source.title
      || source.summary
      || formatDateRangeList(source.date, source.date_end)
      || source.record_id
      || '',
  );
}

function activeRecordTab(host) {
  const shell = host && host.shell;
  if (!shell || !Array.isArray(shell.tabs)) return null;
  return shell.tabs.find((tab) => tab.id === shell.activeTabId) || null;
}

function isNewRecordTabKey(key) {
  return key === 'record:new' || String(key || '').startsWith('record:new:');
}

function eventForcesNewTab(event) {
  return Boolean(
    event && (event.ctrlKey || event.metaKey || (event.button === 1 && event.type === 'auxclick')),
  );
}

/** 打开（或切到）一条记录的标签页：默认 chooseTab 行为（已开切过去、未开替换当前活动标签）；
 *  只有 Ctrl / Meta / 中键（opts.forceNew）才强制新开标签（b-1535 attempt-3）。
 *  b-1611：导出供 shell 工作台打开桥调用；opts.title 可覆盖默认标题。 */
export function openRecordTab(host, recordId, options) {
  const opts = options || {};
  const item = (state.items || []).find((entry) => entry.record_id === recordId) || null;
  const key = `record:${recordId}`;
  const title = opts.title || (item && recordDisplayName(item)) || recordId;
  if (typeof host.activateView === 'function') {
    host.activateView('records', {
      forceNew: Boolean(opts.forceNew),
      key,
      title,
    });
  }
}

/** 新建记录标签：默认 chooseTab 行为（固定 key `record:new`：已开切过去，未开替换当前活动标签）；
 *  Ctrl / 中键强制新开时用唯一 key `record:new:<seq>` 允许多个草稿标签（b-1535 attempt-3）。 */
function openNewRecordTab(host, options) {
  const opts = options || {};
  const forceNew = Boolean(opts.forceNew);
  let key = 'record:new';
  if (forceNew) {
    newRecordSeq += 1;
    key = `record:new:${newRecordSeq}`;
  }
  const title = label(host, 'records.form.title');
  if (typeof host.activateView === 'function') {
    host.activateView('records', { forceNew, key, title });
  } else {
    openForm(host, null, null, null);
  }
}

/** 保存后把当前记录标签切到新 record_id（key / title 同步）。 */
function updateActiveRecordTab(host, oldKey, newKey, title) {
  const tab = activeRecordTab(host);
  if (tab && tab.view === 'records' && tab.key) {
    tab.key = newKey;
    if (title) tab.title = title;
    if (oldKey && oldKey !== newKey) tabCache.delete(oldKey);
  }
  state.tabKey = newKey;
  if (typeof host.refreshTabs === 'function') host.refreshTabs();
}

function snapshotFormState(host) {
  if (!state.formOpen || !state.formReady) return null;
  const scalars = {};
  FORM_SCALAR_IDS.forEach((id) => {
    const el = host.$(id);
    if (el) scalars[id] = fieldValue(el);
  });
  const kindSelect = host.$('records-form-kind');
  const expSelect = host.$('records-form-experiment');
  const refs = {};
  ['plates', 'reagents', 'entities', 'records'].forEach((field) => {
    refs[field] = selectedRefValues(host, `records-form-ref-${field}`);
  });
  return {
    editingId: state.editingId,
    detail: state.formDetail || state.detail,
    kind: kindSelect ? kindSelect.value : '',
    experiment: expSelect ? expSelect.value : '',
    scalars,
    refs,
    formPhotos: state.formPhotos,
    formTables: state.formTables,
    activeTable: state.activeTable,
    grid: state.grid,
    rnaGrid: state.rnaGrid,
    qpcr: state.qpcr,
    lc50: state.lc50,
    antioxidant: state.antioxidant,
    editingRows: state.editingRows,
    formVariables: state.formVariables,
    formFormulas: state.formFormulas,
    formRefSamples: state.formRefSamples,
    gridExperiment: state.gridExperiment,
    droppedFormulaCount: state.droppedFormulaCount,
  };
}

function closeRecordPage(host) {
  const tab = activeRecordTab(host);
  if (tab && tab.view === 'records' && tab.key) {
    /* b-1671：「关闭标签」纳入 GUI 关闭确认（有草稿时弹窗；不保存关闭 / 保存后关闭由
       shell 的 cleanup 回调调 discardRecordTabDraft 丢弃草稿并收起表单）。 */
    if (typeof host.requestCloseTab === 'function') {
      host.requestCloseTab(tab.id);
      return;
    }
    if (typeof host.closeTab === 'function') {
      /* 兼容没有 GUI 确认 gate 的宿主：保持旧行为（丢弃该标签草稿并先收起表单）。 */
      tabCache.delete(tab.key);
      closeForm(host);
      state.tabKey = '';
      host.closeTab(tab.id);
      return;
    }
  }
  closeForm(host);
}

async function openRecordPage(host, recordId, snapshot) {
  const pageToken = renderToken;
  const box = host.$('records-form');
  if (!box) return;
  /* b-1543：加载期间保持表单隐藏且不可快照，加载完成由 openForm 统一显示，
     避免切换标签把「加载中」缓成空快照或调用方在占位态点按钮。 */
  state.formReady = false;
  box.hidden = true;
  box.innerHTML = '';
  box.appendChild(node('p', 'hint', label(host, 'records.loading')));
  try {
    const body = await host.app.api(
      host.app.withQuery('/api/record', {
        path: host.app.state.project,
        record_id: recordId,
        preview: state.previewLimit,
      }),
    );
    if (pageToken !== renderToken) return;
    state.detail = body.data;
    state.refMaps = await loadRefMaps(host);
    if (pageToken !== renderToken) return;
    const item = (body.data && body.data.record) || {};
    updateActiveRecordTab(host, state.tabKey, `record:${recordId}`, recordDisplayName(item) || recordId);
    await openForm(host, body.data, null, snapshot || null);
  } catch (err) {
    box.hidden = false;
    box.innerHTML = '';
    box.appendChild(
      node('p', 'hint', message(host, 'records.msg.load_failed', { message: err.message || '' })),
    );
  }
}

/** b-1535：记录标签页渲染入口（new/旧记录共用同一记录页结构）。 */
async function renderRecordPage(host, tab) {
  const key = (tab && tab.key) || '';
  /* 同一记录标签切走别的视图再切回来：DOM 与未保存输入都还在，不重渲染。 */
  if (state.formOpen && state.tabKey === key) return;
  const prevKey = state.tabKey;
  if (prevKey && prevKey !== key && state.formOpen) {
    const snap = snapshotFormState(host);
    if (snap) tabCache.set(prevKey, snap);
  }
  state.tabKey = key;
  const cached = tabCache.get(key);
  if (cached) {
    /* 保留缓存条目直到恢复完成（中途切走时 overview 不会用空模板覆盖它）。 */
    await renderRecordPageFromCache(host, tab, cached);
    return;
  }
  if (isNewRecordTabKey(key)) {
    await openForm(host, null, null, null);
    return;
  }
  const recordId = key.slice('record:'.length);
  await openRecordPage(host, recordId, null);
}

/** b-1535：切回记录标签时若内存里有未保存草稿就恢复（不丢输入）。 */
async function renderRecordPageFromCache(host, tab, snapshot) {
  const key = (tab && tab.key) || '';
  state.tabKey = key;
  const detail = snapshot && snapshot.detail ? snapshot.detail : null;
  if (isNewRecordTabKey(key) || !snapshot || !snapshot.editingId) {
    await openForm(host, null, null, snapshot);
  } else {
    await openForm(host, detail, null, snapshot);
  }
}

function kindOptions(host, select, allowRna) {
  /* b-1549：记录表单与概览筛选都不再提供空白 / 「全部」选项，只列真实类型。 */
  select.innerHTML = '';
  const allow = allowRna === undefined ? true : Boolean(allowRna);
  KINDS.forEach((kind) => {
    /* b-631：RNA 录入入口只对 qPCR 目的实验出现；筛选下拉仍保留 rna。 */
    if (kind === 'rna' && !allow) return;
    const option = node('option');
    option.value = kind;
    option.textContent = label(host, `records.kind.${kind}`, kind);
    select.appendChild(option);
  });
}

/* 实验下拉（b-583）：记录必填绑定一个 experiment。选项来自 /api/experiments；
   编辑旧记录时若它的实验已不在列表里，也补一项，避免把归属改掉。 */
async function experimentOptions(host, select, selected) {
  select.innerHTML = '';
  const blank = node('option');
  blank.value = '';
  blank.textContent = label(host, 'records.experiment.none');
  select.appendChild(blank);
  let experiments = [];
  try {
    const body = await host.app.api(
      host.app.withQuery('/api/experiments', { path: host.app.state.project }),
    );
    experiments = body.data || [];
  } catch (err) {
    /* 取不到实验列表时仍渲染空下拉，保存会被必填校验挡住。 */
  }
  const seen = new Set();
  experiments.forEach((exp) => {
    const option = node('option');
    option.value = exp.exp_id;
    option.textContent = exp.title || exp.exp_id;
    select.appendChild(option);
    seen.add(exp.exp_id);
    state.expTypes.set(String(exp.exp_id), String(exp.purpose || exp.type || ''));
  });
  if (selected && !seen.has(selected)) {
    const option = node('option');
    option.value = selected;
    option.textContent = selected;
    select.appendChild(option);
  }
  select.value = selected || '';
  return experiments;
}

/* b-623：读实验设计的组。b-1092 起经正式服务 design.read 读取设计快照
   （groups / replicates），不再由前端直接拼端点与字段路径。 */
async function experimentInfo(host, expId) {
  const project = host.app.state.project || '';
  const exp = String(expId || '').trim();
  if (!exp) return { groups: [], biological: null };
  const key = `${project}\u0000${exp}`;
  if (state.experimentDesigns.has(key)) return state.experimentDesigns.get(key);
  let groups = [];
  let bio = NaN;
  try {
    const snapshot = await getService('design.read').getDesign(exp, { path: project });
    groups = snapshot && Array.isArray(snapshot.groups) ? snapshot.groups : [];
    const replicates = snapshot && snapshot.replicates ? snapshot.replicates : null;
    bio = replicates ? Number(replicates.biological) : NaN;
  } catch (err) {
    /* 取不到设计（旧项目 / 网络失败）就退回手工加列，不挡录入。 */
    groups = [];
    bio = NaN;
  }
  const info = {
    groups,
    biological: Number.isFinite(bio) && bio > 0 ? Math.floor(bio) : null,
  };
  state.experimentDesigns.set(key, info);
  return info;
}

function applyExperimentGrid(host, expId, info) {
  if (!state.grid) return;
  const previous = state.grid.value;
  state.grid.value = gridFromGroups(info.groups, {
    rows: info.biological || previous.rows.length || 3,
    unit: previous.unit,
    series: previous.series,
  });
  state.grid.focus = { row: 0, col: 0, sub: 0 };
  state.grid.anchor = { ...state.grid.focus };
  state.grid.editing = null;
  state.grid.popoverRow = null;
  state.grid.tsvDirty = false;
  state.gridExperiment = expId;
  /* b-880：换了实验 = 列 / 组全变，旧禁用标记不再指向有效格，清空。 */
  state.formTables.forEach((table) => {
    table.exclusions = [];
  });
  if (state.rnaGrid) {
    state.rnaGrid = Object.assign(emptyRnaGrid(info.groups), {
      source: state.rnaGrid.source,
    });
  }
  if (state.qpcr) {
    /* b-638：换实验重算口径；保留参考基因 / 校准组 / 技术聚合偏好。 */
    const kept = {
      referenceGenes: state.qpcr.referenceGenes,
      calibrator: state.qpcr.calibrator,
      techAgg: state.qpcr.techAgg,
    };
    state.qpcr = Object.assign(createEntryState(), kept, { experiment: expId });
  }
  if (state.lc50) {
    /* b-1109：换实验按新设计组重建宽表列；保留 series 名 / 对数底 / LC 水平偏好。 */
    state.lc50 = Object.assign({}, state.lc50, {
      model: defaultWideTable(info.groups, {
        rowCount: defaultLc50RowCount(info.biological),
        entryMode: state.lc50.entryMode,
      }),
      controls: [],
      splitSuggestion: false,
      splitCount: null,
      splitNote: '',
    });
  }
  if (state.antioxidant && !state.antioxidant.fromRecord) {
    state.antioxidant = createAntioxState(expId);
  }
  syncGridControls(host);
  renderGrid(host);
  markGridDirty(host);
}

async function changeExperiment(host, expId) {
  if (!state.grid) return;
  const select = host.$('records-form-experiment');
  const previous = state.gridExperiment || '';
  const info = await experimentInfo(host, expId);
  const apply = () => {
    if (!state.grid) return;
    applyExperimentGrid(host, expId, info);
  };
  if (!gridHasData(state.grid.value) && !(state.qpcr && state.qpcr.results)
    && !(state.antioxidant && !state.antioxidant.fromRecord
      && (state.antioxidant.items || []).some(
        (item) => item && (item.file || item.computed || item.savedResults),
      ))) {
    apply();
    syncKindOptions(host, expId);
    syncKindPanels(host);
    refreshExperimentRefOptions(host, expId).catch(() => {});
    return;
  }
  /* 已有录入内容：先回滚下拉显示，确认后再真正切换，避免「下拉变了、数据没变」。 */
  if (select) select.value = previous;
  const ask = host.askConfirm || ((_text, onOk) => onOk());
  ask(message(host, 'records.grid.confirm_exp_reset'), () => {
    if (select) select.value = expId;
    apply();
    syncKindOptions(host, expId);
    syncKindPanels(host);
    refreshExperimentRefOptions(host, expId).catch(() => {});
  });
}

/* ── b-631：RNA 批量表格（一条记录 = 一批）────────────────────────── */

const ANTIOX_PURPOSES = new Set([
  'antioxidant_capacity',
  'bca',
  'mda',
  'sod',
  'gpx',
  'cat',
]);

/* 实验目的优先（purpose 优先，旧文件 legacy type 仅回落）。 */
function experimentPurpose(host, expId) {
  const id = String(expId || '');
  if (!id || id === 'all') return '';
  if (state.expTypes.has(id)) return String(state.expTypes.get(id) || '');
  const exp = ((host && host.app && host.app.state.exps) || []).find(
    (item) => item.exp_id === id,
  );
  return exp ? String(exp.purpose || exp.type || '') : '';
}

function isQpcrExperiment(host, expId) {
  return experimentPurpose(host, expId) === 'qpcr';
}

function isAntioxidantExperiment(host, expId) {
  return ANTIOX_PURPOSES.has(experimentPurpose(host, expId));
}

/* b-1568：急性毒性实验默认用 lc50 记录（复用现有 lc50 kind，不新增 kind）。 */
function isAcuteExperiment(host, expId) {
  return experimentPurpose(host, expId) === 'acute_toxicity';
}

function defaultFilterKind(host) {
  const expId = String((host.app && host.app.state.exp) || '');
  if (isQpcrExperiment(host, expId)) return 'qpcr';
  if (isAcuteExperiment(host, expId)) return 'lc50';
  if (isAntioxidantExperiment(host, expId)) return 'antioxidant_enzyme';
  return 'general';
}

/* b-1549：概览筛选默认按当前实验类型选（qPCR 实验 → qpcr，其余 → general）；
   切换实验时按同规则重置；用户手动切的类型在同一实验内保留。 */
function syncFilterKind(host) {
  const expId = String((host.app && host.app.state.exp) || '');
  const select = host.$('records-filter-kind');
  if (state.filterExp !== expId) {
    state.filterExp = expId;
    state.kind = defaultFilterKind(host);
  }
  if (!KINDS.includes(state.kind)) state.kind = defaultFilterKind(host);
  if (select) {
    if (![...select.options].some((option) => option.value === state.kind)) {
      kindOptions(host, select, true);
    }
    select.value = state.kind;
  }
}

function syncKindOptions(host, expId, preferred) {
  const select = host.$('records-form-kind');
  if (!select) return;
  const wanted = preferred
    || (isAcuteExperiment(host, expId)
      ? 'lc50'
      : (isAntioxidantExperiment(host, expId) ? 'antioxidant_enzyme' : 'general'));
  kindOptions(host, select, isQpcrExperiment(host, expId));
  if ([...select.options].some((option) => option.value === wanted)) {
    select.value = wanted;
  } else if (wanted !== 'rna') {
    select.value = 'general';
  }
}

function syncKindPanels(host) {
  const kindSelect = host.$('records-form-kind');
  if (!kindSelect) return;
  const kind = kindSelect.value;
  const rna = kind === 'rna';
  const qpcr = kind === 'qpcr';
  const lc50 = kind === 'lc50';
  const antiox = kind === 'antioxidant_enzyme';
  const grid = !rna && !qpcr && !lc50 && !antiox;
  const gridWrap = host.$('records-grid-wrap');
  const advanced = host.$('records-grid-advanced');
  const rnaWrap = host.$('records-rna-wrap');
  const qpcrWrap = host.$('records-qpcr-wrap');
  const lc50Wrap = host.$('records-lc50-wrap');
  const antioxWrap = host.$('records-antiox-wrap');
  const preprocessWrap = host.$('records-preprocess-wrap');
  if (gridWrap) gridWrap.hidden = !grid;
  if (advanced) advanced.hidden = !grid;
  if (preprocessWrap) preprocessWrap.hidden = !grid;
  if (rnaWrap) rnaWrap.hidden = !rna;
  if (qpcrWrap) qpcrWrap.hidden = !qpcr;
  if (lc50Wrap) lc50Wrap.hidden = !lc50;
  if (antioxWrap) antioxWrap.hidden = !antiox;
  if (rna) renderRnaGrid(host);
  if (qpcr) {
    const expSelect = host.$('records-form-experiment');
    const exp = (expSelect && expSelect.value) || '';
    if (!state.qpcr) state.qpcr = createEntryState();
    if (state.qpcr.experiment !== exp) {
      /* 换实验：旧结果不再成立；保留口径偏好，清空导入与计算结果。 */
      const kept = {
        referenceGenes: state.qpcr.referenceGenes,
        calibrator: state.qpcr.calibrator,
        techAgg: state.qpcr.techAgg,
      };
      state.qpcr = Object.assign(createEntryState(), kept, { experiment: exp });
    }
    renderQpcrPanel(host);
    ensureQpcrPanelData(host);
  }
  if (lc50) {
    if (!state.lc50) state.lc50 = createLc50State([]);
    renderLc50Panel(host);
  }
  if (!qpcr) renderRecordQpcrAnalysis(host);
  if (antiox) {
    const expSelect = host.$('records-form-experiment');
    const exp = (expSelect && expSelect.value) || '';
    if (!state.antioxidant) state.antioxidant = createAntioxState(exp);
    if (!state.antioxidant.fromRecord && state.antioxidant.experiment !== exp) {
      state.antioxidant = createAntioxState(exp);
    }
    ensureAntioxInitialItem(state.antioxidant);
    renderAntioxPanel(host);
    ensureAntioxData(host);
  } else if (state.antioxidant && state.antioxidant.fromRecord) {
    /* 从记录页切走类型：保留原记录面板状态，不丢。 */
  }
}

function rnaGroupSelect(host, row, rowIndex) {
  const select = node('select');
  const names = state.rnaGrid.groups.slice();
  if (row.group && !names.includes(row.group)) names.push(row.group);
  const blank = node('option');
  blank.value = '';
  blank.textContent = label(host, 'records.rna.group_placeholder', term('records.l368_0'));
  select.appendChild(blank);
  names.forEach((name) => {
    const option = node('option');
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
  });
  select.value = row.group || '';
  select.addEventListener('change', () => {
    state.rnaGrid = setRnaField(state.rnaGrid, rowIndex, 'group', select.value);
  });
  return select;
}

function renderRnaGrid(host) {
  const tableHost = host.$('records-rna-table-host');
  if (!tableHost || !state.rnaGrid) return;
  tableHost.innerHTML = '';
  const table = node('table', 'record-rna-table');
  const thead = node('thead');
  const head = node('tr');
  [
    label(host, 'records.rna.group'),
    label(host, 'records.rna.instrument'),
    label(host, 'records.rna.well'),
  ].forEach((text) => head.appendChild(node('th', null, text)));
  RNA_METRICS.forEach((metric) => {
    head.appendChild(node('th', null, `${metric.label}${metric.unit ? ` (${metric.unit})` : ''}`));
  });
  head.appendChild(node('th', null, label(host, 'records.rna.blank')));
  head.appendChild(node('th', null, ''));
  thead.appendChild(head);
  table.appendChild(thead);
  const tbody = node('tbody');
  state.rnaGrid.rows.forEach((row, rowIndex) => {
    const tr = node('tr');
    if (row.blank) tr.className = 'record-rna-blank';
    const groupCell = node('td');
    groupCell.appendChild(rnaGroupSelect(host, row, rowIndex));
    tr.appendChild(groupCell);
    [['instrument', 'records.rna.instrument'], ['well', 'records.rna.well']].forEach(
      ([field, code]) => {
        const td = node('td');
        const input = node('input', 'record-rna-input');
        input.type = 'text';
        input.value = row[field] || '';
        input.setAttribute('aria-label', label(host, code));
        input.addEventListener('change', () => {
          state.rnaGrid = setRnaField(state.rnaGrid, rowIndex, field, input.value);
        });
        td.appendChild(input);
        tr.appendChild(td);
      },
    );
    RNA_METRICS.forEach((metric) => {
      const td = node('td');
      const input = node('input', 'record-rna-input');
      input.type = 'text';
      input.value = row.values[metric.series] || '';
      input.setAttribute('aria-label', `${metric.label} ${metric.unit || ''}`.trim());
      input.addEventListener('change', () => {
        state.rnaGrid = setRnaField(state.rnaGrid, rowIndex, metric.series, input.value);
      });
      td.appendChild(input);
      tr.appendChild(td);
    });
    const blankCell = node('td');
    const blank = node('input');
    blank.type = 'checkbox';
    blank.checked = Boolean(row.blank);
    blank.setAttribute('aria-label', label(host, 'records.rna.blank'));
    blank.addEventListener('change', () => {
      state.rnaGrid = setRnaField(state.rnaGrid, rowIndex, 'blank', blank.checked);
      renderRnaGrid(host);
    });
    blankCell.appendChild(blank);
    tr.appendChild(blankCell);
    const actionCell = node('td');
    const remove = node('button', 'secondary mini-btn', label(host, 'records.rna.delete'));
    remove.type = 'button';
    remove.addEventListener('click', () => {
      state.rnaGrid = deleteRnaRow(state.rnaGrid, rowIndex);
      renderRnaGrid(host);
    });
    actionCell.appendChild(remove);
    tr.appendChild(actionCell);
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  tableHost.appendChild(table);
}

function setupRnaPanel(host) {
  const source = host.$('records-rna-source');
  const addRow = host.$('records-rna-add-row');
  const kindSelect = host.$('records-form-kind');
  if (source) {
    source.value = (state.rnaGrid && state.rnaGrid.source) || '手打';
    source.addEventListener('change', () => {
      if (state.rnaGrid) state.rnaGrid.source = source.value;
    });
  }
  if (addRow) {
    addRow.addEventListener('click', () => {
      if (!state.rnaGrid) return;
      state.rnaGrid = addRnaRow(state.rnaGrid);
      renderRnaGrid(host);
    });
  }
  if (kindSelect) {
    kindSelect.addEventListener('change', () => syncKindPanels(host));
  }
  syncKindPanels(host);
}

/* ── b-1109：LC50 两块宽表录入面板（从急性视图弹窗迁入记录表单） ─────────
 * 纯变换全部复用 probit_entry.mjs（宽表 → 7 列长表 / 校验 / params 组装）；
 * 这里只做记录表单内的面板渲染与状态。保存生成 kind=lc50 记录并跑 probit 分析。 */

/* 提交前校验的中文文案（code 由 probit_entry.mjs 的 validateProbitInput 给）。 */
const LC50_ISSUE_TEXT = {
  probit_series_required: 'shell.acute.probit_series_required',
  probit_series_same: 'shell.acute.probit_series_same',
  probit_dose_invalid: 'shell.acute.probit_dose_invalid',
  probit_dose_duplicate: 'shell.acute.probit_dose_duplicate',
  probit_cell_not_count: 'shell.acute.probit_cell_not_count',
  probit_tested_required: 'shell.acute.probit_tested_required',
  probit_tested_positive: 'shell.acute.probit_tested_positive',
  probit_dead_exceeds: 'shell.acute.probit_dead_exceeds',
  probit_survival_exceeds: 'shell.acute.probit_survival_exceeds',
  probit_need_three_doses: 'shell.acute.probit_need_three_doses',
  lc50_control_label_required: 'records.lc50.control_label_required',
  lc50_control_dose_invalid: 'records.lc50.control_dose_invalid',
  lc50_control_cell_not_count: 'records.lc50.control_cell_not_count',
  lc50_control_survival_exceeds: 'records.lc50.control_survival_exceeds',
};

function lc50IssueText(issue) {
  const base = msg(LC50_ISSUE_TEXT[issue.code] || 'shell.acute.probit_incomplete');
  if (issue.code === 'probit_need_three_doses' && issue.count !== undefined) {
    return msg('acute.l363_0', { base: base, count: issue.count });
  }
  if (issue.index !== undefined && issue.index !== null && issue.index !== '') {
    return msg('records.lc50.issue_index', { base: base, index: issue.index });
  }
  if (issue.dose !== undefined && issue.dose !== null && issue.dose !== '') {
    return msg('acute.l366_0', { base: base, dose: issue.dose });
  }
  return base;
}

/* b-1403（092250）：默认行数见 probit_entry.defaultLc50RowCount（replicates.biological 或 1）。
 * b-1604 F04：entryMode（death / survival）+ controls（剂量 0 对照，不进 probit）+
 * 旧聚合记录拆分提示状态。 */
function createLc50State(groups, biological, entryMode = 'death') {
  const mode = normalizeEntryMode(entryMode);
  return {
    model: defaultWideTable(groups || [], {
      rowCount: defaultLc50RowCount(biological),
      entryMode: mode,
    }),
    entryMode: mode,
    controls: [],
    ntestedSeries: term('acute.probit_ntested', '受试数'),
    ndeadSeries: term('acute.probit_ndead', '死亡数'),
    logBase: 10,
    level: 0.5,
    splitSuggestion: false,
    splitCount: null,
    splitNote: '',
  };
}

function lc50Field(labelText, control, hintText) {
  const wrap = node('div', 'field');
  const labelEl = node('label', null, labelText);
  if (control.id) labelEl.htmlFor = control.id;
  wrap.appendChild(labelEl);
  wrap.appendChild(control);
  if (hintText) wrap.appendChild(node('p', 'hint', hintText));
  return wrap;
}

function renderLc50Table(host, container, titleText, kind) {
  if (!container || !state.lc50) return;
  container.innerHTML = '';
  container.appendChild(node('h4', null, titleText));
  const model = state.lc50.model;
  if (!model.columns.length) {
    container.appendChild(node('p', 'hint', msg('acute.l461_0')));
    return;
  }
  const table = node('table', 'data-table probit-table');
  const thead = node('thead');
  const headRow = node('tr');
  headRow.appendChild(node('th', null, '#'));
  model.columns.forEach((column) => {
    headRow.appendChild(node('th', null, `${column.dose}${column.unit ? ` ${column.unit}` : ''}`));
  });
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = node('tbody');
  model.rows.forEach((row, rowIndex) => {
    if (!Array.isArray(row[kind])) row[kind] = model.columns.map(() => '');
    const tr = node('tr');
    tr.appendChild(node('th', null, String(rowIndex + 1)));
    model.columns.forEach((column, colIndex) => {
      const td = node('td');
      const input = node('input');
      input.type = 'number';
      input.min = '0';
      input.step = '1';
      input.dataset.probit = kind;
      input.setAttribute('aria-label', msg('acute.l484_0', { titleText: titleText, dose: column.dose }));
      input.value = row[kind][colIndex] == null ? '' : String(row[kind][colIndex]);
      input.addEventListener('input', () => {
        row[kind][colIndex] = input.value;
        updateLc50Preview(host);
      });
      td.appendChild(input);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  container.appendChild(table);
}

function renderLc50Controls(host) {
  const hostEl = host.$('records-lc50-controls-host');
  if (!hostEl || !state.lc50) return;
  hostEl.innerHTML = '';
  const controls = state.lc50.controls || [];
  if (!controls.length) {
    hostEl.appendChild(node('p', 'hint', msg('records.lc50.controls_empty')));
    return;
  }
  const table = node('table', 'data-table lc50-controls-table');
  const thead = node('thead');
  const head = node('tr');
  head.appendChild(node('th', null, msg('records.lc50.control_label')));
  head.appendChild(node('th', null, msg('records.lc50.control_unit')));
  head.appendChild(node('th', null, msg('records.lc50.control_tested')));
  head.appendChild(node('th', null, msg('records.lc50.control_survival')));
  head.appendChild(node('th', null, msg('records.lc50.control_note')));
  head.appendChild(node('th', null, ''));
  thead.appendChild(head);
  table.appendChild(thead);
  const tbody = node('tbody');
  controls.forEach((control, controlIndex) => {
    const tr = node('tr');
    [['label', 'records.lc50.control_label', 'text'],
      ['unit', 'records.lc50.control_unit', 'text'],
      ['ntested', 'records.lc50.control_tested', 'number'],
      ['nsurvival', 'records.lc50.control_survival', 'number'],
      ['note', 'records.lc50.control_note', 'text']].forEach(([field, code, type]) => {
      const td = node('td');
      const input = node('input');
      input.type = type;
      input.dataset.lc50Control = field;
      if (type === 'number') {
        input.min = '0';
        input.step = '1';
      }
      input.value = control[field] == null ? '' : String(control[field]);
      input.setAttribute('aria-label', msg(code));
      input.addEventListener('input', () => {
        control[field] = input.value;
        updateLc50Preview(host);
      });
      td.appendChild(input);
      tr.appendChild(td);
    });
    const actionCell = node('td');
    const remove = node('button', null, msg('records.lc50.control_remove'));
    remove.type = 'button';
    remove.className = 'secondary mini-btn';
    remove.addEventListener('click', () => {
      state.lc50.controls = removeControl(state.lc50.controls, controlIndex);
      renderLc50Panel(host);
    });
    actionCell.appendChild(remove);
    tr.appendChild(actionCell);
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  hostEl.appendChild(table);
}

function renderLc50Panel(host) {
  if (!state.lc50) return;
  const stateLc50 = state.lc50;
  const head = host.$('records-lc50-head');
  if (head) {
    head.innerHTML = '';
    const entryMode = node('select');
    entryMode.id = 'records-lc50-entry-mode';
    [['death', 'records.lc50.mode_death'], ['survival', 'records.lc50.mode_survival']].forEach(
      ([value, code]) => {
        const option = node('option', null, msg(code));
        option.value = value;
        entryMode.appendChild(option);
      },
    );
    entryMode.value = normalizeEntryMode(stateLc50.entryMode);
    entryMode.addEventListener('change', () => {
      const nextMode = normalizeEntryMode(entryMode.value);
      if (nextMode === normalizeEntryMode(stateLc50.entryMode)) return;
      stateLc50.entryMode = nextMode;
      stateLc50.model = switchEntryMode(stateLc50.model, nextMode);
      renderLc50Panel(host);
    });
    head.appendChild(lc50Field(
      msg('records.lc50.entry_mode'),
      entryMode,
      msg('records.lc50.entry_mode_hint'),
    ));
    const ntestedSeries = node('input');
    ntestedSeries.id = 'records-lc50-ntested-series';
    ntestedSeries.value = stateLc50.ntestedSeries;
    ntestedSeries.addEventListener('input', () => {
      stateLc50.ntestedSeries = ntestedSeries.value;
      updateLc50Preview(host);
    });
    head.appendChild(lc50Field(
      `${term('acute.probit_ntested', '受试数')}名称`,
      ntestedSeries,
      msg('acute.l552_0'),
    ));

    const ndeadSeries = node('input');
    ndeadSeries.id = 'records-lc50-ndead-series';
    ndeadSeries.value = stateLc50.ndeadSeries;
    ndeadSeries.addEventListener('input', () => {
      stateLc50.ndeadSeries = ndeadSeries.value;
      updateLc50Preview(host);
    });
    head.appendChild(lc50Field(
      `${term('acute.probit_ndead', '死亡数')}名称`,
      ndeadSeries,
      msg('acute.l565_0'),
    ));

    const logBase = node('select');
    logBase.id = 'records-lc50-log-base';
    const logBaseValues = ['10', 'e'];
    const currentLogBase = String(stateLc50.logBase);
    if (!logBaseValues.includes(currentLogBase)) logBaseValues.unshift(currentLogBase);
    logBaseValues.forEach((value) => {
      const option = node('option', null, opt('acute.scale', value, value));
      option.value = value;
      logBase.appendChild(option);
    });
    logBase.value = String(stateLc50.logBase);
    logBase.addEventListener('change', () => {
      stateLc50.logBase = logBase.value;
    });
    head.appendChild(lc50Field(term('acute.probit_log_base', '对数底'), logBase));

    const level = node('input');
    level.id = 'records-lc50-level';
    level.type = 'number';
    level.min = '0';
    level.max = '1';
    level.step = '0.05';
    level.value = String(stateLc50.level);
    level.addEventListener('input', () => {
      stateLc50.level = level.value;
    });
    head.appendChild(lc50Field(
      term('acute.probit_level', 'LC 水平'),
      level,
      msg('acute.probit_level_hint'),
    ));
  }
  renderLc50Table(
    host,
    host.$('records-lc50-ntested-host'),
    `${term('acute.probit_ntested', '受试数')}表`,
    'ntested',
  );
  const survivalMode = normalizeEntryMode(stateLc50.entryMode) === 'survival';
  renderLc50Table(
    host,
    host.$('records-lc50-ndead-host'),
    survivalMode
      ? msg('records.lc50.survival_table')
      : `${term('acute.probit_ndead', '死亡数')}表`,
    survivalMode ? 'nsurvival' : 'ndead',
  );
  const splitHint = host.$('records-lc50-split-hint');
  if (splitHint) {
    splitHint.hidden = !stateLc50.splitSuggestion;
    const splitText = host.$('records-lc50-split-text');
    if (splitText && stateLc50.splitSuggestion) {
      splitText.textContent = msg('records.lc50.split_hint', {
        count: stateLc50.splitCount || 1,
      });
    }
  }
  const splitNote = host.$('records-lc50-split-note');
  if (splitNote) {
    splitNote.hidden = !stateLc50.splitNote;
    splitNote.textContent = stateLc50.splitNote || '';
  }
  renderLc50Controls(host);
  updateLc50Preview(host);
}

function updateLc50Preview(host) {
  if (!state.lc50) return;
  const mode = normalizeEntryMode(state.lc50.entryMode);
  const preview = host.$('records-lc50-preview');
  if (preview) {
    const parts = collectWideTable(state.lc50.model, { entryMode: mode })
      .filter((cell) => cell.testedFilled > 0 || cell.deadFilled > 0
        || cell.survivalFilled > 0)
      .map((cell) => `${cell.dose}${cell.unit ? ` ${cell.unit}` : ''}：`
        + msg('acute.l630_0', { ntested: cell.ntested, ndead: cell.ndead })
        + (mode === 'survival'
          ? `（${msg('records.lc50.survival_preview', {
            survival: cell.nsurvival,
            ndead: cell.ndead,
          })}）`
          : ''));
    preview.textContent = parts.length
      ? msg('acute.l632_0', { join: parts.join('；') })
      : msg('acute.l633_0');
  }
  const message = host.$('records-lc50-message');
  if (message) {
    const issues = validateProbitInput(state.lc50.model, {
      ntestedSeries: state.lc50.ntestedSeries,
      ndeadSeries: state.lc50.ndeadSeries,
      entryMode: mode,
    }).concat(validateControls(state.lc50.controls));
    message.textContent = issues.length ? issues.map(lc50IssueText).join('；') : '';
    message.className = 'muted' + (issues.length ? ' error' : '');
  }
}

function setupLc50Panel(host) {
  const addRow = host.$('records-lc50-add-row');
  const delRow = host.$('records-lc50-del-row');
  const addControlBtn = host.$('records-lc50-add-control');
  const splitBtn = host.$('records-lc50-split');
  if (addRow) {
    addRow.addEventListener('click', () => {
      if (!state.lc50) return;
      state.lc50.model = addWideRow(state.lc50.model);
      renderLc50Panel(host);
    });
  }
  if (delRow) {
    delRow.addEventListener('click', () => {
      if (!state.lc50) return;
      state.lc50.model = removeWideRow(state.lc50.model);
      renderLc50Panel(host);
    });
  }
  if (addControlBtn) {
    addControlBtn.addEventListener('click', () => {
      if (!state.lc50) return;
      state.lc50.controls = addControl(state.lc50.controls);
      renderLc50Panel(host);
    });
  }
  if (splitBtn) {
    splitBtn.addEventListener('click', () => {
      if (!state.lc50) return;
      const count = Number(state.lc50.splitCount || 0);
      const result = splitAggregateWideTable(state.lc50.model, count);
      state.lc50.model = result.model;
      state.lc50.splitSuggestion = false;
      state.lc50.splitNote = result.skippedCells.length
        ? msg('records.lc50.split_skipped', { count: result.skippedCells.length })
        : msg('records.lc50.split_done', { count });
      renderLc50Panel(host);
    });
  }
}

/* ── b-638：qPCR 结果录入面板（导入 → compute → 保存为实验记录）──────
 * 与 qPCR 分析视图共用 qpcr_entry.mjs 的数据层；这里只做面板与状态。 */

function setQpcrStatus(host, textValue, isError) {
  const el = host.$('records-qpcr-status');
  if (!el) return;
  el.textContent = textValue || '';
  el.hidden = !textValue;
  el.className = 'edit-status' + (isError ? ' error' : '');
}

/* b-752：导入时把本机原始 .xls 落进 assets/raw/<exp>/，返回项目内相对路径。
   服务端 /api/assets/raw 的 file 分支只收绝对路径；已是相对路径的不代传。 */
function isAbsoluteFilePath(value) {
  const text = String(value || '');
  return text.startsWith('/') || text.startsWith('\\') || /^[A-Za-z]:[\\/]/.test(text);
}

async function landQpcrRaw(host, entry, file) {
  if (!entry || !entry.experiment || !file) return '';
  /* b-1543：项目内相对路径（素材库引用）不复制，直接记进 refs.raw。 */
  if (!isAbsoluteFilePath(file)) return String(file).replace(/\\/g, '/');
  try {
    const body = await host.app.api(
      '/api/assets/raw',
      host.app.postOptions({
        path: host.app.state.project,
        exp: entry.experiment,
        file,
      }),
    );
    const asset = (body.data && body.data.asset) || {};
    return asset.path || '';
  } catch (err) {
    /* 落盘失败不挡住计算；记录只是少一个追溯键。 */
    return '';
  }
}

function qpcrGeneOptions() {
  const set = new Set(DEFAULT_REFERENCE_GENES);
  (state.qpcr.genePool || []).forEach((gene) => {
    if (gene) set.add(String(gene));
  });
  ((state.qpcr.results && state.qpcr.results.wells) || []).forEach((well) => {
    if (well && well.gene) set.add(String(well.gene));
  });
  return [...set];
}

function fillSelect(control, options, value) {
  control.innerHTML = '';
  Object.keys(options).forEach((key) => {
    const option = node('option', null, options[key]);
    option.value = key;
    control.appendChild(option);
  });
  control.value = value || '';
}

function renderQpcrPanel(host) {
  if (!state.qpcr) return;
  const plateSelect = host.$('records-qpcr-plate');
  if (plateSelect) {
    const plateOptions = { '': label(host, 'records.qpcr.no_plate') };
    state.qpcr.plates.forEach((plate) => {
      plateOptions[plate.id] = plate.name || plate.id;
    });
    fillSelect(plateSelect, plateOptions, state.qpcr.plate);
  }

  const refBox = host.$('records-qpcr-reference');
  if (refBox) {
    refBox.innerHTML = '';
    const list = node('div', null, 'check-list');
    qpcrGeneOptions().forEach((gene) => {
      const wrapper = node('label', 'inline-check');
      const box = node('input');
      box.type = 'checkbox';
      box.value = gene;
      box.checked = state.qpcr.referenceGenes.has(gene);
      box.addEventListener('change', () => {
        if (box.checked) state.qpcr.referenceGenes.add(gene);
        else state.qpcr.referenceGenes.delete(gene);
        if (state.qpcr.importPath && state.qpcr.results) runQpcrCompute(host);
      });
      wrapper.appendChild(box);
      wrapper.appendChild(document.createTextNode(gene));
      list.appendChild(wrapper);
    });
    refBox.appendChild(list);
  }

  const calibrator = host.$('records-qpcr-calibrator');
  if (calibrator) {
    const options = { '': label(host, 'records.qpcr.calibrator_auto') };
    (state.qpcr.groups || []).forEach((name) => {
      options[name] = name;
    });
    fillSelect(calibrator, options, state.qpcr.calibrator);
  }

  const tech = host.$('records-qpcr-tech-agg');
  if (tech) fillSelect(tech, Object.fromEntries(TECH_AGG_OPTIONS.map((code) => [code, opt('qpcr.tech_agg', code)])), state.qpcr.techAgg);

  const importBtn = host.$('records-qpcr-import');
  if (importBtn) importBtn.disabled = Boolean(state.qpcr.busy);
  const importPathInput = host.$('records-qpcr-import-path');
  if (importPathInput) {
    const wanted = state.qpcr.importPath || '';
    if (importPathInput.value !== wanted) importPathInput.value = wanted;
  }
  /* b-1543：从素材库选择（只列 .xls / .csv；.xlsx 现解析器不认）。 */
  const librarySelect = host.$('records-qpcr-library');
  if (librarySelect) {
    const items = Array.isArray(state.qpcr.libraryAssets) ? state.qpcr.libraryAssets : [];
    const keys = ['', ...items.map((item) => item.path)];
    const current = items.some((item) => item.path === state.qpcr.importPath)
      ? state.qpcr.importPath
      : '';
    const existing = [...librarySelect.options].map((option) => option.value);
    if (existing.join('\n') !== keys.join('\n')) {
      const options = { '': label(host, 'records.qpcr.library_pick') };
      items.forEach((item) => {
        options[item.path] = item.display_name || item.alias || item.name || item.path;
      });
      fillSelect(librarySelect, options, current);
    } else if (librarySelect.value !== current) {
      librarySelect.value = current;
    }
    librarySelect.disabled = Boolean(state.qpcr.busy);
  }
  const computeBtn = host.$('records-qpcr-compute');
  if (computeBtn) {
    computeBtn.disabled = !state.qpcr.importPath || Boolean(state.qpcr.busy);
  }
  const summary = host.$('records-qpcr-summary');
  if (summary) {
    summary.textContent = state.qpcr.results
      ? message(host, 'records.qpcr.computed', {
        groups: (state.qpcr.results.groups || []).length,
        wells: (state.qpcr.results.wells || []).length,
      })
      : message(host, 'records.qpcr.empty');
  }
  renderRecordQpcrAnalysis(host);
}

async function ensureQpcrPanelData(host) {
  const entry = state.qpcr;
  if (!entry || !entry.experiment) return;
  if (!Array.isArray(entry.libraryAssets)) entry.libraryAssets = [];
  if (entry.loadedLibraryExp !== entry.experiment) {
    try {
      const body = await host.app.api(
        host.app.withQuery('/api/assets/library', { path: host.app.state.project }),
      );
      const items = (body.data && body.data.assets) || [];
      entry.libraryAssets = items.filter((item) => /\.(xls|csv)$/i.test(String(item.path || '')));
    } catch (err) {
      entry.libraryAssets = [];
    }
    entry.loadedLibraryExp = entry.experiment;
  }
  if (entry.loadedExp !== entry.experiment) {
    try {
      const items = await loadQpcrExperimentStates(host.app, host.app.state.project);
      const item = items.find((row) => row.exp_id === entry.experiment);
      entry.plates = (item && item.plates) || [];
    } catch (err) {
      entry.plates = [];
    }
    if (!entry.plate || !entry.plates.some((plate) => plate.id === entry.plate)) {
      entry.plate = entry.plates.length ? entry.plates[0].id : '';
    }
    entry.loadedExp = entry.experiment;
    entry.loadedPlate = null;
  }
  if (entry.loadedPlate !== entry.plate) {
    try {
      const data = await loadQpcrDesign(host.app, {
        project: host.app.state.project,
        exp: entry.experiment,
        plate: entry.plate,
      });
      entry.groups = ((data.design && data.design.groups) || [])
        .map((group) => group.name || group.alias || group.id)
        .filter(Boolean);
      entry.genePool = Object.values(data.boardWells || {})
        .map((well) => well && well.gene)
        .filter(Boolean);
      entry.boardWells = data.boardWells || {};
    } catch (err) {
      entry.groups = [];
      entry.genePool = [];
      entry.boardWells = {};
    }
    entry.loadedPlate = entry.plate;
  }
  if (state.qpcr === entry) renderQpcrPanel(host);
}

async function importQpcrResults(host) {
  const entry = state.qpcr;
  if (!entry) return;
  setQpcrStatus(host, '');
  try {
    /* b-667：路径框已填就直接用，不再要求原生弹窗。 */
    const manual = ((host.$('records-qpcr-import-path') || {}).value || '').trim();
    const file = manual || await chooseQpcrFile(host.app, host.app.state.project);
    if (!file) return;
    entry.importPath = file;
    entry.results = null;
    entry.fromRecord = false;
    entry.recomputed = true;
    renderQpcrPanel(host);
    setQpcrStatus(host, message(host, 'records.qpcr.selected', { file }));
    /* b-752：先落盘原始文件，拿到项目内相对路径供保存时写 refs.raw。 */
    const rawAsset = await landQpcrRaw(host, entry, file);
    if (state.qpcr === entry) entry.rawAsset = rawAsset;
    await runQpcrCompute(host);
  } catch (err) {
    host.app.handleError(err);
  }
}

async function runQpcrCompute(host) {
  const entry = state.qpcr;
  if (!entry || !entry.importPath || entry.busy) return;
  if (!entry.referenceGenes.size) {
    setQpcrStatus(host, label(host, 'records.msg.qpcr_reference_required'), true);
    return;
  }
  entry.busy = true;
  setQpcrStatus(host, label(host, 'records.loading'), false);
  renderQpcrPanel(host);
  try {
    const results = await computeQpcr(host.app, {
      project: host.app.state.project,
      exp: entry.experiment,
      plate: entry.plate,
      file: entry.importPath,
      state: entry,
    });
    if (state.qpcr !== entry) return;
    entry.results = results;
    entry.recomputed = true;
    setQpcrStatus(host, message(host, 'records.qpcr.computed', {
      groups: (results.groups || []).length,
      wells: (results.wells || []).length,
    }));
  } catch (err) {
    if (state.qpcr === entry) {
      entry.results = null;
      setQpcrStatus(host, '');
    }
    host.app.handleError(err);
  } finally {
    if (state.qpcr === entry) {
      entry.busy = false;
      renderQpcrPanel(host);
    }
  }
}

function setupQpcrPanel(host) {
  const importBtn = host.$('records-qpcr-import');
  if (importBtn) importBtn.addEventListener('click', () => importQpcrResults(host));
  const importPathInput = host.$('records-qpcr-import-path');
  if (importPathInput) {
    importPathInput.addEventListener('input', () => {
      if (!state.qpcr) return;
      state.qpcr.importPath = importPathInput.value.trim();
      renderQpcrPanel(host);
    });
  }
  const librarySelect = host.$('records-qpcr-library');
  if (librarySelect) {
    librarySelect.addEventListener('change', async () => {
      const entry = state.qpcr;
      if (!entry || !librarySelect.value) return;
      entry.importPath = librarySelect.value;
      entry.results = null;
      entry.fromRecord = false;
      entry.recomputed = true;
      entry.rawAsset = entry.importPath;
      const input = host.$('records-qpcr-import-path');
      if (input) input.value = entry.importPath;
      renderQpcrPanel(host);
      setQpcrStatus(host, message(host, 'records.qpcr.selected', { file: entry.importPath }));
      await runQpcrCompute(host);
    });
  }
  const computeBtn = host.$('records-qpcr-compute');
  if (computeBtn) computeBtn.addEventListener('click', () => runQpcrCompute(host));
  const plate = host.$('records-qpcr-plate');
  if (plate) {
    plate.addEventListener('change', async () => {
      if (!state.qpcr) return;
      state.qpcr.plate = plate.value;
      state.qpcr.loadedPlate = null;
      await ensureQpcrPanelData(host);
      if (state.qpcr && state.qpcr.importPath && state.qpcr.results) runQpcrCompute(host);
    });
  }
  const calibrator = host.$('records-qpcr-calibrator');
  if (calibrator) {
    calibrator.addEventListener('change', () => {
      if (!state.qpcr) return;
      state.qpcr.calibrator = calibrator.value;
      if (state.qpcr.importPath && state.qpcr.results) runQpcrCompute(host);
    });
  }
  const tech = host.$('records-qpcr-tech-agg');
  if (tech) {
    tech.addEventListener('change', () => {
      if (!state.qpcr) return;
      state.qpcr.techAgg = tech.value;
      if (state.qpcr.importPath && state.qpcr.results) runQpcrCompute(host);
    });
  }
}

function ensure(host) {
  const section = host.$('view-records');
  if (!section || built) return section;
  section.setAttribute('aria-label', label(host, 'shell.view.records'));
  section.innerHTML = `
    <div class="view-head" data-tour="tour-records-overview">
      <h2 id="records-title"></h2>
      <p class="hint" id="records-hint"></p>
      <div class="row">
        <button type="button" data-tour="tour-records-create" id="records-create"></button>
        <button type="button" id="records-reload" class="secondary"></button>
      </div>
    </div>
    <div class="view-body">
      <div class="row">
        <div class="field">
          <label for="records-filter-kind"></label>
          <select data-tour="tour-records-filter" id="records-filter-kind"></select>
          <p class="hint"></p>
        </div>
        <div class="field">
          <label for="records-filter-since"></label>
          <input id="records-filter-since" type="date" />
          <p class="hint"></p>
        </div>
        <div class="field">
          <label for="records-filter-until"></label>
          <input id="records-filter-until" type="date" />
          <p class="hint"></p>
        </div>
        <div class="field">
          <label for="records-filter-q"></label>
          <input id="records-filter-q" type="text" />
          <p class="hint"></p>
        </div>
      </div>
      <div id="records-status" class="notice" role="status" hidden></div>
      <table id="records-table" class="data-table" data-tour="tour-records-table" hidden>
        <thead><tr>
          <th id="records-th-date"></th>
          <th id="records-th-timepoint"></th>
          <th id="records-th-kind"></th>
          <th id="records-th-operator"></th>
          <th id="records-th-purpose"></th>
          <th id="records-th-summary"></th>
          <th id="records-th-rows"></th>
          <th id="records-th-refs"></th>
        </tr></thead>
        <tbody id="records-body"></tbody>
      </table>
      <div id="records-empty" class="empty-state" hidden>
        <p id="records-empty-text"></p>
        <p class="hint" id="records-empty-hint"></p>
        <button type="button" id="records-empty-create"></button>
      </div>
      <section id="records-detail" class="notice" hidden></section>
      <section id="records-form" class="notice" hidden></section>
    </div>`;
  const $ = (id) => host.$(String(id).replace(/^#/, ''));
  $('#records-title').textContent = label(host, 'shell.view.records');
  $('#records-hint').textContent = message(host, 'records.hint');
  $('#records-create').textContent = label(host, 'records.action.create');
  $('#records-reload').textContent = label(host, 'records.action.reload');
  $('#records-th-date').textContent = label(host, 'records.date');
  $('#records-th-timepoint').textContent = label(host, 'records.timepoint');
  $('#records-th-kind').textContent = label(host, 'records.kind');
  $('#records-th-operator').textContent = label(host, 'records.operator');
  $('#records-th-purpose').textContent = label(host, 'records.purpose');
  $('#records-th-summary').textContent = label(host, 'records.summary');
  $('#records-th-rows').textContent = label(host, 'records.row_count');
  $('#records-th-refs').textContent = label(host, 'records.ref_count');
  $('#records-filter-kind').previousElementSibling.textContent = label(host, 'records.kind');
  $('#records-filter-since').previousElementSibling.textContent = label(host, 'records.since');
  $('#records-filter-until').previousElementSibling.textContent = label(host, 'records.until');
  $('#records-filter-q').previousElementSibling.textContent = label(host, 'records.search');
  const hints = section.querySelectorAll('.field .hint');
  ['records.kind', 'records.since', 'records.until', 'records.search'].forEach((code, index) => {
    if (!hints[index]) return;
    const desc = fieldDescription(host, code);
    hints[index].textContent = desc;
    hints[index].hidden = !desc;
  });
  $('#records-empty-text').textContent = label(host, 'records.empty');
  $('#records-empty-hint').textContent = message(host, 'records.empty.hint');
  $('#records-empty-create').textContent = label(host, 'records.action.create');
  kindOptions(host, $('#records-filter-kind'));
  bind(host);
  built = true;
  return section;
}

function bind(host) {
  const $ = (id) => host.$(String(id).replace(/^#/, ''));
  /* b-1535 attempt-3：新建记录默认走 chooseTab（未开替换当前标签，已开切过去）；
     只有 Ctrl / Meta 点击才新开标签（record:new:<seq>）。 */
  $('#records-create').addEventListener('click', (event) => {
    openNewRecordTab(host, { forceNew: eventForcesNewTab(event) });
  });
  $('#records-empty-create').addEventListener('click', (event) => {
    openNewRecordTab(host, { forceNew: eventForcesNewTab(event) });
  });
  $('#records-reload').addEventListener('click', () => loadList(host));
  const dateInput = $('#records-form-date');
  if (dateInput) {
    const checkDate = () => {
      const parsed = validateDateField(host);
      if (parsed.error) setFormStatus(host, parsed.message, true);
      else if (host.$('records-form-status') && !host.$('records-form-status').hidden) {
        setFormStatus(host, '', false);
      }
    };
    dateInput.addEventListener('input', checkDate);
    dateInput.addEventListener('change', checkDate);
  }
  $('#records-filter-kind').addEventListener('change', (event) => {
    const value = event.target.value;
    if (!KINDS.includes(value)) {
      event.target.value = KINDS.includes(state.kind) ? state.kind : defaultFilterKind(host);
      return;
    }
    state.kind = value;
    loadList(host);
  });
  $('#records-filter-since').addEventListener('change', (event) => {
    state.since = event.target.value;
    loadList(host);
  });
  $('#records-filter-until').addEventListener('change', (event) => {
    state.until = event.target.value;
    loadList(host);
  });
  $('#records-filter-q').addEventListener('input', (event) => {
    state.q = event.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadList(host), 250);
  });
  const body = $('#records-body');
  const activateRow = (event) => {
    const row = event.target.closest('tr[data-record-id]');
    /* b-1535 attempt-3：点概览行走默认 chooseTab（已开切过去、未开替换当前活动标签）；
       Ctrl / Meta / 中键才新开标签。 */
    if (row) openRecordTab(host, row.dataset.recordId, { forceNew: eventForcesNewTab(event) });
  };
  body.addEventListener('click', activateRow);
  body.addEventListener('auxclick', (event) => {
    if (event.button !== 1) return;
    event.preventDefault();
    activateRow(event);
  });
  body.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      activateRow(event);
    }
  });
  $('#records-detail').addEventListener('click', (event) => {
    if (event.target.closest('#records-detail-close')) closeDetail(host);
    if (event.target.closest('#records-detail-edit')) openForm(host, state.detail);
    if (event.target.closest('#records-detail-export')) {
      const id = state.detail && state.detail.record && state.detail.record.record_id;
      if (id) exportRecord(host, id);
    }
    if (event.target.closest('#records-detail-more')) {
      state.previewLimit += 50;
      renderDetail(host, state.refMaps || { plates: {}, reagents: {}, compounds: {}, records: {} });
    }
  });
  $('#records-form').addEventListener('click', (event) => {
    if (event.target.closest('#records-form-cancel')) closeRecordPage(host);
    if (event.target.closest('#records-form-save')) saveForm(host);
    if (event.target.closest('#records-form-photo')) chooseRecordPhoto(host);
    if (event.target.closest('#records-detail-export')) {
      if (state.editingId) exportRecord(host, state.editingId);
    }
  });
  bindPhotoDrop(host, $('#records-form'));
  /* b-1452：草稿写回接线 —— ui-inspector 前端收到 report 响应的 pending_apply 后
     派发该 DOM 事件；detail.response 由本视图同步填回，插件前端再 POST ack。 */
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('toxlib:records-draft-apply', (event) => {
      const detail = event ? event.detail : null;
      if (!detail || typeof detail !== 'object') return;
      detail.response = applyRecordsDraft(host, detail);
    });
  }
  /* b-645：点浮层外面收起关联引用多选下拉。Escape 由全局 dismiss 命令在
     shell.js 的 overlay-dismiss 里统一收（含焦点归还），这里只处理点击。 */
  document.addEventListener('click', (event) => {
    if (event.target.closest && event.target.closest('.ref-multi')) return;
    closeRefMenus();
  });
}

function setStatus(host, textValue, isError) {
  const el = host.$('records-status');
  if (!el) return;
  el.textContent = textValue || '';
  el.hidden = !textValue;
  el.className = 'notice' + (isError ? ' error' : '');
}

async function loadList(host) {
  const app = host.app;
  syncFilterKind(host);
  if (!app.state.project) {
    state.items = [];
    showEmpty(host, message(host, 'records.msg.no_project'));
    setStatus(host, message(host, 'records.msg.no_project'), true);
    return;
  }
  const seq = ++state.seq;
  setStatus(host, label(host, 'records.loading'), false);
  const params = {
    path: app.state.project,
    /* exp 必填（b-583 补充拍板）：实验节点进入时是该实验的 exp_id；
       没有当前实验（如命令面板直达）才显式传 all。 */
    exp: app.state.exp || 'all',
    kind: state.kind,
    since: state.since,
    until: state.until,
    q: state.q,
  };
  try {
    /* b-1092：记录列表经 record.query 服务读取。 */
    const items = await getService('record.query').list(params);
    if (seq !== state.seq) return;
    state.items = items || [];
    host.shell.recordsCount = state.items.length;
    closeDetail(host);
    renderList(host);
    setStatus(host, '', false);
  } catch (err) {
    if (seq !== state.seq) return;
    state.items = [];
    renderList(host);
    showEmpty(host, message(host, 'records.msg.load_failed', { message: err.message || '' }));
    setStatus(host, message(host, 'records.msg.load_failed', { message: err.message || '' }), true);
  }
}

function showEmpty(host, textValue) {
  const table = host.$('records-table');
  const empty = host.$('records-empty');
  if (table) table.hidden = true;
  if (!empty) return;
  empty.hidden = false;
  const line = host.$('records-empty-text');
  if (line) line.textContent = textValue || label(host, 'records.empty');
}

function renderList(host) {
  const tbody = host.$('records-body');
  const table = host.$('records-table');
  const empty = host.$('records-empty');
  if (!tbody) return;
  tbody.innerHTML = '';
  const items = state.items || [];
  items.forEach((item) => {
    const row = node('tr');
    row.tabIndex = 0;
    row.dataset.recordId = item.record_id;
    const cells = [
      formatDateRangeList(item.date, item.date_end) || '—',
      item.timepoint == null ? '—' : `D${item.timepoint}`,
      label(host, `records.kind.${item.kind}`, item.kind || '—'),
      item.operator || '—',
      item.purpose || '—',
      item.summary || '—',
      String(item.row_count == null ? 0 : item.row_count),
      String(item.ref_count == null ? 0 : item.ref_count),
    ];
    cells.forEach((value) => row.appendChild(node('td', null, value)));
    tbody.appendChild(row);
  });
  const has = items.length > 0;
  if (table) table.hidden = !has;
  if (empty) empty.hidden = has;
}

function closeDetail(host) {
  const box = host.$('records-detail');
  state.detail = null;
  if (box) {
    box.hidden = true;
    box.innerHTML = '';
  }
}

function closeForm(host) {
  renderToken += 1;
  const box = host.$('records-form');
  state.formOpen = false;
  state.formReady = false;
  state.editingId = null;
  state.formDetail = null;
  state.grid = null;
  state.formTables = [];
  state.activeTable = 0;
  state.rnaGrid = null;
  state.qpcr = null;
  state.lc50 = null;
  state.antioxidant = null;
  state.editingRows = null;
  state.formVariables = [];
  state.formFormulas = [];
  state.droppedFormulaCount = 0;
  if (state.preprocessTimer) {
    clearTimeout(state.preprocessTimer);
    state.preprocessTimer = null;
  }
  if (box) {
    box.hidden = true;
    box.innerHTML = '';
  }
  emitUiEvent('dialog.changed', { id: 'records-form', open: false });
}

async function openDetail(host, recordId) {
  const app = host.app;
  const box = host.$('records-detail');
  if (!box) return;
  closeForm(host);
  box.hidden = false;
  box.innerHTML = '';
  box.appendChild(node('p', 'hint', label(host, 'records.loading')));
  try {
    const body = await app.api(
      app.withQuery('/api/record', {
        path: app.state.project,
        record_id: recordId,
        preview: state.previewLimit,
      }),
    );
    state.detail = body.data;
    state.refMaps = await loadRefMaps(host);
    renderDetail(host, state.refMaps);
  } catch (err) {
    box.innerHTML = '';
    box.appendChild(
      node('p', 'hint', message(host, 'records.msg.load_failed', { message: err.message || '' })),
    );
  }
}

function addMeta(dl, name, value) {
  dl.appendChild(node('dt', null, name));
  dl.appendChild(node('dd', null, value === undefined || value === null || value === '' ? '—' : value));
}

function refName(maps, field, refId) {
  if (field === 'plates') return maps.plates[refId] || refId;
  if (field === 'reagents') return maps.reagents[refId] || refId;
  if (field === 'records') return (maps.records && maps.records[refId]) || refId;
  if (field === 'entities') {
    const name = maps.compounds[refId];
    if (!name) return refId;
    if (typeof name === 'object') return name.zh || name.en || refId;
    return name;
  }
  return refId;
}

/* ── b-643：关联引用改多选下拉 ─────────────────────────────────────
 * 选项只来自真实数据：关联板 = 该实验已挂的板（/api/plates?exp= 的 plate_ids）、
 * 关联试剂 = 项目试剂库、关联化合物 = 化合物库。界面因此**没有手打 id 的入口**，
 * 「打错 id 原样落库」这个洞不存在。老记录里已存、但当前库中找不到的 id 仍作为
 * 「不在库中」选项保留并回显，修订保存时原样写回，不静默丢。 */
function refOptionName(value, id) {
  let name = value;
  if (name && typeof name === 'object') name = name.zh || name.en || '';
  name = String(name || '');
  return name && name !== id ? name : id;
}

function refOptionText(value, id) {
  const name = refOptionName(value, id);
  return name !== id ? `${name}（${id}）` : id;
}

function refOptionList(map) {
  return Object.keys(map).map((id) => ({
    id,
    text: refOptionText(map[id], id),
    name: refOptionName(map[id], id),
  }));
}

async function loadRefOptions(host, expId) {
  const maps = await loadRefMaps(host);
  const plates = [];
  try {
    const body = await host.app.api(
      host.app.withQuery('/api/plates', { path: host.app.state.project, exp: expId || '' }),
    );
    const data = body.data || {};
    const linked = new Set(data.plate_ids || []);
    (data.plates || []).forEach((item) => {
      if (linked.has(item.id)) {
        plates.push({
          id: item.id,
          text: refOptionText(item.name, item.id),
          name: refOptionName(item.name, item.id),
        });
      }
    });
  } catch (err) {
    /* 板列表取不到时，已存的 id 仍按「不在库中」选项回显 */
  }
  /* b-769 / b-776：关联记录只列**同一实验**的当前版本记录；编辑时排除正在改的这一条。
     没有当前实验（如命令面板直达记录视图）时候选为空——**不退到 all**，
     否则下拉会列出全部实验的记录，勾选后能把跨实验关联写进 refs.records。 */
  const records = [];
  if (expId) {
    try {
      const rows = await getService('record.query').list({
        path: host.app.state.project,
        exp: expId,
      });
      (rows || []).forEach((item) => {
        if (!item || !item.record_id || item.record_id === state.editingId) return;
        const name = item.summary || item.date || item.record_id;
        records.push({
          id: item.record_id,
          text: refOptionText(name, item.record_id),
          name: refOptionName(name, item.record_id),
        });
      });
    } catch (err) {
      /* 记录列表取不到时，已存的 id 仍按「不在库中」选项回显 */
    }
  }
  return {
    plates,
    reagents: refOptionList(maps.reagents),
    entities: refOptionList(maps.compounds),
    records,
  };
}

/* ── b-645：收起式多选下拉 ─────────────────────────────────────────
 * 收起态是触发按钮 + 已选摘要；点开是以右键菜单浮层骨架（.context-menu）承载的
 * 复选框列表。选中态落在 option 的 aria-selected 上，保存仍按 id 数组取。 */
function refListOf(trigger) {
  return trigger ? document.getElementById(`${trigger.id}-list`) : null;
}

function refOptionButtons(list) {
  return list ? [...list.querySelectorAll('[role="option"]')] : [];
}

function updateRefSummary(trigger) {
  if (!trigger) return;
  const names = refOptionButtons(refListOf(trigger))
    .filter((option) => option.getAttribute('aria-selected') === 'true')
    .map((option) => option.dataset.name || option.textContent);
  const summary = trigger.querySelector('.ref-multi-summary');
  if (summary) {
    summary.textContent = names.length ? names.join('、') : trigger.dataset.placeholder || '';
  }
  trigger.classList.toggle('is-empty', !names.length);
  trigger.title = names.join('、');
}

function closeRefMenus(except) {
  document.querySelectorAll('.ref-multi-trigger').forEach((trigger) => {
    if (except && trigger === except) return;
    const list = refListOf(trigger);
    if (list) list.hidden = true;
    trigger.setAttribute('aria-expanded', 'false');
  });
}

function openRefMenu(trigger) {
  const list = refListOf(trigger);
  if (!list) return;
  closeRefMenus(trigger);
  list.hidden = false;
  trigger.setAttribute('aria-expanded', 'true');
  const rect = trigger.getBoundingClientRect();
  list.style.minWidth = `${Math.max(Math.round(rect.width), 200)}px`;
  list.style.left = `${Math.round(Math.max(0, rect.left))}px`;
  list.style.top = '0px';
  const height = list.offsetHeight;
  let top = rect.bottom + 2;
  if (top + height > window.innerHeight && rect.top - height - 2 >= 0) {
    top = rect.top - height - 2;
  }
  list.style.top = `${Math.round(top)}px`;
  const options = refOptionButtons(list);
  const focus = options.find((option) => option.getAttribute('aria-selected') === 'true')
    || options[0];
  if (focus) focus.focus();
}

function toggleRefMenu(trigger) {
  const list = refListOf(trigger);
  if (!list) return;
  if (list.hidden) {
    openRefMenu(trigger);
  } else {
    closeRefMenus();
    trigger.focus();
  }
}

function setupRefControls(host) {
  ['plates', 'reagents', 'entities', 'records'].forEach((field) => {
    const trigger = host.$(`records-form-ref-${field}`);
    if (!trigger) return;
    const list = refListOf(trigger);
    trigger.dataset.placeholder = label(host, 'records.ref.placeholder', term('records.l1215_0'));
    if (list) list.setAttribute('aria-label', label(host, `records.ref.${field}`));
    trigger.addEventListener('click', () => toggleRefMenu(trigger));
    trigger.addEventListener('keydown', (event) => {
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (list && list.hidden) {
          openRefMenu(trigger);
        } else {
          const first = refOptionButtons(list)[0];
          if (first) first.focus();
        }
      } else if (event.key === 'Escape') {
        closeRefMenus();
        trigger.focus();
      }
    });
    if (!list) return;
    list.addEventListener('click', (event) => {
      const option = event.target.closest('[role="option"]');
      if (!option || !list.contains(option)) return;
      const on = option.getAttribute('aria-selected') === 'true';
      option.setAttribute('aria-selected', on ? 'false' : 'true');
      updateRefSummary(trigger);
      option.focus();
    });
    list.addEventListener('keydown', (event) => {
      const options = refOptionButtons(list);
      const index = options.indexOf(document.activeElement);
      if (event.key === 'Escape') {
        event.preventDefault();
        closeRefMenus();
        trigger.focus();
        return;
      }
      if (event.key === 'Tab') {
        closeRefMenus();
        return;
      }
      if (event.key === 'Home' || event.key === 'End') {
        event.preventDefault();
        if (!options.length) return;
        (event.key === 'Home' ? options[0] : options[options.length - 1]).focus();
        return;
      }
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        if (!options.length) return;
        const step = event.key === 'ArrowDown' ? 1 : -1;
        const next = Math.min(Math.max(index + step, 0), options.length - 1);
        options[next].focus();
      }
    });
  });
}

function fillRefSelect(host, field, options, selected) {
  const trigger = host.$(`records-form-ref-${field}`);
  const list = refListOf(trigger);
  if (!trigger || !list) return;
  const chosen = Array.isArray(selected) ? selected : [];
  const present = new Set();
  list.innerHTML = '';
  const addOption = (id, text, name, checked) => {
    const option = node('button', 'ref-multi-option', text);
    option.type = 'button';
    option.setAttribute('role', 'option');
    option.setAttribute('aria-selected', checked ? 'true' : 'false');
    option.tabIndex = -1;
    option.dataset.value = id;
    option.dataset.name = name;
    list.appendChild(option);
  };
  options.forEach((option) => {
    if (present.has(option.id)) return;
    present.add(option.id);
    addOption(option.id, option.text, option.name || option.id, chosen.includes(option.id));
  });
  chosen.forEach((id) => {
    if (present.has(id)) return;
    present.add(id);
    const missing = `${id}（${label(host, 'records.ref.missing')}）`;
    addOption(id, missing, missing, true);
  });
  updateRefSummary(trigger);
}

function selectedRefValues(host, id) {
  const list = refListOf(host.$(id));
  if (!list) return [];
  return refOptionButtons(list)
    .filter((option) => option.getAttribute('aria-selected') === 'true')
    .map((option) => option.dataset.value)
    .filter(Boolean);
}

/** 切换所属实验后，关联板 / 关联记录的候选只应来自新实验；已选项不静默丢。
 *
 * b-776：**关联记录整组清空**——一条记录只属于一个实验，换实验后旧选择一定跨实验，
 * 不能再按「不在库中」保留（否则保存会写出别的实验的记录）。板 / 试剂 / 实体仍在
 * 同一实验内保留已选项，那个「不静默丢」的原则不变。 */
async function refreshExperimentRefOptions(host, expId) {
  const plateCurrent = selectedRefValues(host, 'records-form-ref-plates');
  const recordCurrent = selectedRefValues(host, 'records-form-ref-records');
  const options = await loadRefOptions(host, expId);
  fillRefSelect(host, 'plates', options.plates, plateCurrent);
  fillRefSelect(host, 'records', options.records, []);
  const trigger = host.$('records-form-ref-records');
  const field = trigger && trigger.closest ? trigger.closest('.field') : null;
  const hint = field ? field.querySelector('.hint') : null;
  if (hint) {
    hint.textContent = recordCurrent.length
      ? msg('records.l1327_0', { records: label(host, 'records.ref.records') })
      : label(host, 'records.ref.records');
  }
}

function renderDetail(host, maps) {
  const box = host.$('records-detail');
  if (!box || !state.detail) return;
  const data = state.detail;
  const record = data.record || {};
  box.innerHTML = '';
  const head = node('div', 'row');
  head.appendChild(node('h3', null, label(host, 'records.detail.title')));
  const edit = node('button', 'secondary mini-btn', label(host, 'records.action.edit'));
  edit.id = 'records-detail-edit';
  head.appendChild(edit);
  const exportBtn = node(
    'button',
    'secondary mini-btn',
    label(host, 'records.action.export'),
  );
  exportBtn.id = 'records-export-legacy';
  head.appendChild(exportBtn);
  const close = node('button', 'secondary mini-btn', label(host, 'records.action.close'));
  close.id = 'records-detail-close';
  head.appendChild(close);
  box.appendChild(head);

  const dl = node('dl', 'meta-list');
  addMeta(dl, label(host, 'records.experiment'), record.experiment);
  addMeta(dl, label(host, 'records.kind'), label(host, `records.kind.${record.kind}`, record.kind));
  addMeta(dl, label(host, 'records.date'), formatDateRangeList(record.date, record.date_end));
  addMeta(
    dl,
    label(host, 'records.timepoint'),
    record.timepoint == null ? null : `D${record.timepoint}`,
  );
  addMeta(dl, label(host, 'records.operator'), record.operator);
  addMeta(dl, label(host, 'records.purpose'), record.purpose);
  addMeta(dl, label(host, 'records.summary'), record.summary);
  addMeta(dl, label(host, 'records.notes'), record.notes);
  addMeta(dl, label(host, 'records.method'), record.method);
  addMeta(dl, label(host, 'records.instrument'), record.instrument);
  addMeta(dl, label(host, 'records.row_count'), String(data.row_count || 0));
  addMeta(dl, label(host, 'records.created'), record.created_at);
  const listed = (state.items || []).find((item) => item.record_id === record.record_id);
  if (listed && listed.supersedes) {
    addMeta(dl, label(host, 'records.supersedes'), listed.supersedes);
  }
  box.appendChild(dl);

  const refs = record.refs || {};
  const refFields = [
    ['plates', 'records.ref.plates'],
    ['reagents', 'records.ref.reagents'],
    ['entities', 'records.ref.entities'],
    ['records', 'records.ref.records'],
  ];
  const refDl = node('dl', 'meta-list');
  let refCount = 0;
  refFields.forEach(([field, code]) => {
    const values = refs[field] || [];
    if (!values.length) return;
    refCount += values.length;
    addMeta(
      refDl,
      label(host, code),
      values.map((value) => refName(maps, field, value)).join(', '),
    );
  });
  if (refCount) box.appendChild(refDl);

  /* b-773：在实验记录处联系起对应的结果录入——点进去打开那条记录（含它的分析结果）。 */
  const linked = data.linked_records || [];
  const linkedBox = node('section', 'linked-records');
  linkedBox.appendChild(node('h4', null, label(host, 'records.linked.title')));
  if (!linked.length) {
    linkedBox.appendChild(node('p', 'hint', label(host, 'records.linked.empty')));
  } else {
    const list = node('div', 'row');
    linked.forEach((item) => {
      const button = node(
        'button',
        'secondary mini-btn',
        `${item.summary || item.date || item.record_id}（${item.record_id}）`,
      );
      button.addEventListener('click', () => openDetail(host, item.record_id));
      list.appendChild(button);
    });
    linkedBox.appendChild(list);
  }
  box.appendChild(linkedBox);

  const photos = record.photos || [];
  if (photos.length) {
    const photoDl = node('dl', 'meta-list');
    photos.forEach((photo, index) => {
      photoDl.appendChild(
        node('dt', null, `${label(host, 'records.photos')} ${index + 1}`),
      );
      const dd = node('dd', null, photo.path);
      /* b-794：图片引用改成应用内弹窗预览，不打开外部查看器。 */
      const preview = node('button', 'secondary mini-btn', label(host, 'records.action.preview_photo'));
      preview.addEventListener('click', () => {
        if (typeof host.app.openImagePreview === 'function') {
          host.app.openImagePreview(host.app.state.project, photo.path);
        }
      });
      dd.appendChild(document.createTextNode(' '));
      dd.appendChild(preview);
      photoDl.appendChild(dd);
    });
    box.appendChild(photoDl);
  }

  if ((data.damaged || []).length) {
    box.appendChild(
      node('p', 'hint', message(host, 'records.msg.damaged', { names: data.damaged.join(', ') })),
    );
  }

  /* b-838：坏公式不影响记录打开，但详情页要能看到服务端给的可读原因。
     与编辑表单（/api/records/preprocess 的 data.error）共用同一术语与措辞。 */
  if (data.preprocess_error_code === 'E_FORMULA' && data.preprocess_error) {
    const formulaError = node(
      'p',
      'notice error',
      message(host, 'records.preprocess.invalid', { message: data.preprocess_error }),
    );
    formulaError.setAttribute('role', 'status');
    box.appendChild(formulaError);
  }

  const rows = data.rows || [];
  const limit = Math.min(rows.length, state.previewLimit);
  const table = node('table', 'data-table');
  const thead = node('thead');
  const headRow = node('tr');
  COLUMNS.forEach(([, code]) => headRow.appendChild(node('th', null, label(host, code))));
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = node('tbody');
  rows.slice(0, limit).forEach((row) => {
    const tr = node('tr');
    COLUMNS.forEach(([column]) => {
      const value = row[column];
      tr.appendChild(node('td', null, value === undefined || value === null ? '' : String(value)));
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  box.appendChild(table);
  if (rows.length > limit) {
    const more = node('button', 'secondary mini-btn', label(host, 'records.action.more'));
    more.id = 'records-detail-more';
    box.appendChild(more);
  }
  /* b-844：多表记录把表 2 之后也逐张列出（表 1 沿用上面的既有预览）。 */
  (data.tables || []).forEach((tableData) => {
    if (Number(tableData.index) <= 1) return;
    const labelText = msg('records.l1487_0', { index: tableData.index, name: tableData.name ? ` · ${tableData.name}` : '' });
    box.appendChild(node('h4', null, labelText));
    const extraRows = tableData.rows || [];
    const extraTable = node('table', 'data-table');
    const extraHead = node('thead');
    const extraHeadRow = node('tr');
    COLUMNS.forEach(([, code]) => extraHeadRow.appendChild(node('th', null, label(host, code))));
    extraHead.appendChild(extraHeadRow);
    extraTable.appendChild(extraHead);
    const extraBody = node('tbody');
    extraRows.slice(0, Math.min(extraRows.length, state.previewLimit)).forEach((row) => {
      const tr = node('tr');
      COLUMNS.forEach(([column]) => {
        const value = row[column];
        tr.appendChild(node('td', null, value === undefined || value === null ? '' : String(value)));
      });
      extraBody.appendChild(tr);
    });
    extraTable.appendChild(extraBody);
    box.appendChild(extraTable);
  });
}

async function loadRefMaps(host) {
  const app = host.app;
  const project = app.state.project;
  if (state.refMaps && state.refProject === project) return state.refMaps;
  const maps = { plates: {}, reagents: {}, compounds: {}, records: {} };
  /* b-1092：记录 refs 显示的映射经 reagent.library / record.query / compound.library 服务读取。 */
  try {
    const rows = await getService('reagent.library').list({ path: project, q: '' });
    (rows || []).forEach((item) => {
      maps.reagents[item.id] = item.name || item.id;
    });
  } catch (err) {
    /* refs still show raw ids when a lookup is unavailable */
  }
  /* b-769：关联记录在详情里显示成摘要（取不到就显示 id）。 */
  try {
    const rows = await getService('record.query').list({ path: project, exp: 'all' });
    (rows || []).forEach((item) => {
      if (item && item.record_id) {
        maps.records[item.record_id] = item.summary || item.date || item.record_id;
      }
    });
  } catch (err) {
    /* refs still show raw ids when a lookup is unavailable */
  }
  try {
    const rows = await getService('compound.library').list({ path: project, q: '' });
    (rows || []).forEach((item) => {
      maps.compounds[item.id] = item.name || item.id;
    });
  } catch (err) {
    /* refs still show raw ids when a lookup is unavailable */
  }
  try {
    const body = await app.api(app.withQuery('/api/plates', { path: project }));
    ((body.data && body.data.plates) || []).forEach((item) => {
      maps.plates[item.id] = item.name || item.id;
    });
  } catch (err) {
    /* refs still show raw ids when a lookup is unavailable */
  }
  state.refMaps = maps;
  state.refProject = project;
  return maps;
}

function todayIso() {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

/* b-844：一张表的网格编辑状态（原有 state.grid 的形状；多变体各自持有）。 */
function createGridState(value) {
  return {
    value: normalizeGrid(value),
    focus: { row: 0, col: 0, sub: 0 },
    anchor: { row: 0, col: 0, sub: 0 },
    editing: null,
    popoverRow: null,
    tsvDirty: false,
    dirty: false,
  };
}

async function openForm(host, detail, preferredKind, snapshot) {
  const token = ++renderToken;
  const box = host.$('records-form');
  if (!box) return;
  closeDetail(host);
  const editing = detail && detail.record ? detail : null;
  /* closeDetail 已把 state.detail 清空；打开的表单详情单独留一份（草稿快照恢复用）。 */
  state.formDetail = editing;
  state.formOpen = true;
  state.formReady = false;
  state.editingId = editing ? editing.record.record_id : null;
  emitUiEvent('dialog.changed', { id: 'records-form', open: true });
  const headerLine = COLUMNS.map(([, code]) => label(host, code)).join('\t');
  /* 默认实验：新建用当前实验，编辑沿用记录里的归属。 */
  const selectedExp = editing ? editing.record.experiment || '' : host.app.state.exp || '';
  box.hidden = true;
  box.innerHTML = `
    <h3 id="records-form-heading"></h3>
    <p class="hint" id="records-form-hint"></p>
    <div class="record-page-head" id="records-page-head">
    <div class="row">
      <div class="field">
        <label for="records-form-experiment"></label>
        <select id="records-form-experiment"></select>
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-kind"></label>
        <select id="records-form-kind" data-tour="tour-records-kind"></select>
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-date"></label>
        <input id="records-form-date" type="text" autocomplete="off" spellcheck="false" data-tour="tour-records-date" />
        <p class="hint"></p>
        <p class="field-error" id="records-form-date-error" role="alert" hidden></p>
      </div>
      <div class="field">
        <label for="records-form-timepoint"></label>
        <input id="records-form-timepoint" type="number" min="0" step="1" />
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-operator"></label>
        <input id="records-form-operator" type="text" />
        <p class="hint"></p>
      </div>
    </div>
    <div class="field">
      <label for="records-form-title"></label>
      <input id="records-form-title" type="text" data-tour="tour-records-title" />
      <p class="hint"></p>
    </div>
    <div class="field">
      <label for="records-form-summary"></label>
      <input id="records-form-summary" type="text" data-tour="tour-records-summary" />
      <p class="hint"></p>
    </div>
    <section class="record-section" id="records-section-objective" data-tour="tour-records-objective">
      <h4 id="records-section-objective-title"></h4>
      <div class="field rich-field">
        <label for="records-form-objective-text"></label>
        <div class="rich-editor" data-rich-editor="records-form-objective-text" data-tour="tour-records-toolbar">
          <div class="rich-toolbar" role="toolbar"></div>
          <div id="records-form-objective-text" class="rich-content" contenteditable="true" role="textbox" aria-multiline="true" spellcheck="true"></div>
        </div>
        <p class="hint"></p>
      </div>
    </section>
    <section class="record-section" id="records-section-materials" data-tour="tour-records-materials">
      <h4 id="records-section-materials-title"></h4>
      <div class="field rich-field">
        <label for="records-form-materials-text"></label>
        <div class="rich-editor" data-rich-editor="records-form-materials-text">
          <div class="rich-toolbar" role="toolbar"></div>
          <div id="records-form-materials-text" class="rich-content" contenteditable="true" role="textbox" aria-multiline="true" spellcheck="true"></div>
        </div>
        <p class="hint"></p>
      </div>
    <div class="row">
      <div class="field">
        <label for="records-form-method"></label>
        <input id="records-form-method" type="text" />
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-instrument"></label>
        <input id="records-form-instrument" type="text" />
        <p class="hint"></p>
      </div>
    </div>
    <div class="row">
      <div class="field">
        <label for="records-form-ref-plates"></label>
        <div class="ref-multi">
          <button type="button" id="records-form-ref-plates" class="ref-multi-trigger"
                  aria-haspopup="listbox" aria-expanded="false"
                  aria-controls="records-form-ref-plates-list">
            <span class="ref-multi-summary"></span>
            <span class="ref-multi-caret" aria-hidden="true">▾</span>
          </button>
          <div id="records-form-ref-plates-list" class="context-menu ref-multi-popover"
               role="listbox" aria-multiselectable="true" hidden></div>
        </div>
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-ref-reagents"></label>
        <div class="ref-multi">
          <button type="button" id="records-form-ref-reagents" class="ref-multi-trigger"
                  aria-haspopup="listbox" aria-expanded="false"
                  aria-controls="records-form-ref-reagents-list">
            <span class="ref-multi-summary"></span>
            <span class="ref-multi-caret" aria-hidden="true">▾</span>
          </button>
          <div id="records-form-ref-reagents-list" class="context-menu ref-multi-popover"
               role="listbox" aria-multiselectable="true" hidden></div>
        </div>
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-ref-entities"></label>
        <div class="ref-multi">
          <button type="button" id="records-form-ref-entities" class="ref-multi-trigger"
                  aria-haspopup="listbox" aria-expanded="false"
                  aria-controls="records-form-ref-entities-list">
            <span class="ref-multi-summary"></span>
            <span class="ref-multi-caret" aria-hidden="true">▾</span>
          </button>
          <div id="records-form-ref-entities-list" class="context-menu ref-multi-popover"
               role="listbox" aria-multiselectable="true" hidden></div>
        </div>
        <p class="hint"></p>
      </div>
      <div class="field">
        <label for="records-form-ref-records"></label>
        <div class="ref-multi">
          <button type="button" id="records-form-ref-records" class="ref-multi-trigger"
                  aria-haspopup="listbox" aria-expanded="false"
                  aria-controls="records-form-ref-records-list">
            <span class="ref-multi-summary"></span>
            <span class="ref-multi-caret" aria-hidden="true">▾</span>
          </button>
          <div id="records-form-ref-records-list" class="context-menu ref-multi-popover"
               role="listbox" aria-multiselectable="true" hidden></div>
        </div>
        <p class="hint"></p>
      </div>
    </div>
    </section>
    <section class="record-section" id="records-section-results" data-tour="tour-records-results">
      <h4 id="records-section-results-title"></h4>
      <div class="field rich-field">
        <label for="records-form-results-text"></label>
        <div class="rich-editor" data-rich-editor="records-form-results-text">
          <div class="rich-toolbar" role="toolbar"></div>
          <div id="records-form-results-text" class="rich-content" contenteditable="true" role="textbox" aria-multiline="true" spellcheck="true"></div>
        </div>
        <p class="hint"></p>
      </div>
    <div class="field" id="records-photo-field" data-tour="tour-records-photo">
      <label for="records-form-photo"></label>
      <div class="row">
        <button type="button" id="records-form-photo" class="secondary mini-btn"></button>
        <span id="records-form-photo-list" class="hint"></span>
      </div>
      <div id="records-photo-drop" class="records-photo-drop" tabindex="0">
        <span id="records-photo-drop-hint"></span>
      </div>
      <p class="hint" id="records-form-photo-hint"></p>
      <details class="record-grid-advanced">
        <summary id="records-form-photo-advanced"></summary>
        <div class="field">
          <label for="records-form-photo-path"></label>
          <input id="records-form-photo-path" type="text" spellcheck="false" />
          <p class="hint"></p>
        </div>
      </details>
    </div>
    <div class="field" id="records-grid-wrap">
      <label for="records-grid"></label>
      <div id="records-grid" class="record-grid" data-tour="tour-records-grid">
        <div id="records-tables-bar" class="record-tables-bar">
          <div id="records-tables-tabs" class="record-table-tabs" role="tablist"></div>
          <button type="button" id="records-table-add" class="secondary mini-btn"></button>
          <button type="button" id="records-table-del" class="secondary mini-btn"></button>
        </div>
        <div class="record-grid-toolbar">
          <span id="records-grid-shape-label" class="record-grid-toolbar-label"></span>
          <div id="records-grid-shapes" class="record-grid-shapes" role="radiogroup"></div>
          <label class="record-grid-inline">
            <span id="records-grid-unit-label"></span>
            <input id="records-grid-unit" type="text" />
          </label>
          <span id="records-grid-unit-note" class="record-grid-unit-note" hidden></span>
          <label class="record-grid-inline" id="records-grid-series-wrap">
            <span id="records-grid-series-label"></span>
            <input id="records-grid-series" type="text" />
          </label>
          <button type="button" id="records-grid-add-col" class="secondary mini-btn"></button>
          <button type="button" id="records-grid-del-col" class="secondary mini-btn"></button>
          <button type="button" id="records-grid-add-row" class="secondary mini-btn"></button>
          <button type="button" id="records-grid-del-row" class="secondary mini-btn"></button>
          <label class="record-grid-inline" id="records-grid-disable-reason-wrap">
            <span id="records-grid-disable-reason-label"></span>
            <input id="records-grid-disable-reason" type="text" />
          </label>
          <button type="button" id="records-grid-disable" class="secondary mini-btn"></button>
          <button type="button" id="records-grid-enable" class="secondary mini-btn"></button>
          <span id="records-grid-disabled-note" class="record-grid-unit-note" hidden></span>
        </div>
        <p class="hint" id="records-grid-hint"></p>
        <div id="records-grid-table-host" class="record-grid-table-host"></div>
        <div id="records-grid-popover" class="record-grid-popover" hidden></div>
      </div>
      <p class="hint"></p>
    </div>
    <div class="field" id="records-preprocess-wrap">
      <label id="records-preprocess-title"></label>
      <p class="hint" id="records-preprocess-hint"></p>
      <div class="record-preprocess-group">
        <div class="row">
          <span id="records-preprocess-vars-label" class="record-grid-toolbar-label"></span>
          <button type="button" id="records-preprocess-add-var" class="secondary mini-btn"></button>
        </div>
        <div id="records-preprocess-vars" class="record-preprocess-rows"></div>
      </div>
      <div class="record-preprocess-group">
        <div class="row">
          <span id="records-preprocess-formulas-label" class="record-grid-toolbar-label"></span>
          <button type="button" id="records-preprocess-add-formula" class="secondary mini-btn"></button>
        </div>
        <div id="records-preprocess-formulas" class="record-preprocess-rows"></div>
      </div>
      <div class="record-preprocess-refs" id="records-preprocess-refs"></div>
      <p class="hint" id="records-preprocess-status"></p>
      <div id="records-preprocess-preview" class="record-preprocess-preview"></div>
    </div>
    <div class="field" id="records-rna-wrap" hidden>
      <label id="records-rna-title"></label>
      <div class="row">
        <label class="record-grid-inline">
          <span id="records-rna-source-label"></span>
          <select id="records-rna-source">
            <option value="手打">${opt('records.source', '手打')}</option>
            <option value="AI">AI</option>
            <option value="照片">${opt('records.source', '照片')}</option>
          </select>
        </label>
        <button type="button" id="records-rna-add-row" class="secondary mini-btn"></button>
      </div>
      <p class="hint" id="records-rna-hint"></p>
      <div id="records-rna-table-host" class="record-rna-table-host"></div>
    </div>
    <div class="field" id="records-qpcr-wrap" hidden>
      <label id="records-qpcr-title"></label>
      <p class="hint" id="records-qpcr-hint"></p>
      <div class="row">
        <div class="field">
          <label for="records-qpcr-plate"></label>
          <select id="records-qpcr-plate"></select>
          <p class="hint"></p>
        </div>
        <div class="field">
          <label for="records-qpcr-calibrator"></label>
          <select id="records-qpcr-calibrator"></select>
          <p class="hint"></p>
        </div>
        <div class="field">
          <label for="records-qpcr-tech-agg"></label>
          <select id="records-qpcr-tech-agg"></select>
          <p class="hint"></p>
        </div>
      </div>
      <div class="field">
        <label id="records-qpcr-reference-label"></label>
        <div id="records-qpcr-reference"></div>
        <p class="hint"></p>
      </div>
      <div class="field" data-tour="tour-records-qpcr-library">
        <label for="records-qpcr-library"></label>
        <select id="records-qpcr-library"></select>
        <p class="hint"></p>
      </div>
      <details class="record-grid-advanced">
        <summary id="records-qpcr-import-advanced"></summary>
        <div class="field">
          <label for="records-qpcr-import-path"></label>
          <input id="records-qpcr-import-path" type="text" spellcheck="false" />
          <p class="hint"></p>
        </div>
      </details>
      <div class="row">
        <button type="button" id="records-qpcr-import"></button>
        <button type="button" id="records-qpcr-compute" class="secondary"></button>
      </div>
      <p id="records-qpcr-status" class="edit-status" role="status" hidden></p>
      <p id="records-qpcr-summary" class="hint"></p>
    </div>
    <div class="field" id="records-qpcr-analysis" hidden>
      <label id="records-qpcr-analysis-title"></label>
      <div class="qpcr-layout">
        <div class="qpcr-board-stack">
          <div class="qpcr-board-wrap">
            <h3 id="records-qpcr-design-title"></h3>
            <div id="records-qpcr-design-board" class="board-svg qpcr-board"></div>
          </div>
          <div class="qpcr-board-wrap">
            <h3 id="records-qpcr-status-title"></h3>
            <div id="records-qpcr-status-board" class="board-svg qpcr-board"></div>
            <div id="records-qpcr-status-legend" class="qpcr-legend"></div>
          </div>
        </div>
        <aside id="records-qpcr-well-detail" class="entity-detail qpcr-well-detail"></aside>
      </div>
      <h4 id="records-qpcr-groups-title"></h4>
      <table id="records-qpcr-groups-table" class="data-table" hidden>
        <thead><tr>
          <th>组别</th><th>基因</th><th>n</th><th>有效孔</th><th>均值 Ct</th>
          <th>SD</th><th>ΔCt</th><th>ΔΔCt</th><th>相对表达量</th>
        </tr></thead>
        <tbody id="records-qpcr-groups-body"></tbody>
      </table>
      <p id="records-qpcr-groups-empty" class="empty-state" hidden></p>
    </div>
    <div class="field" id="records-antiox-wrap" data-tour="tour-records-antiox" hidden>
      <label id="records-antiox-title"></label>
      <p class="hint" id="records-antiox-hint"></p>
      <p id="records-antiox-status" class="edit-status" role="status" hidden></p>
      <div id="records-antiox-list"></div>
      <p id="records-antiox-empty" class="empty-state" hidden></p>
      <div class="row">
        <button type="button" id="records-antiox-add" class="secondary"></button>
      </div>
    </div>
    <div class="field" id="records-lc50-wrap" hidden>
      <label id="records-lc50-title"></label>
      <p class="hint" id="records-lc50-hint"></p>
      <div class="row" id="records-lc50-head"></div>
      <p class="hint" id="records-lc50-rule"></p>
      <div class="notice" id="records-lc50-split-hint" hidden>
        <span id="records-lc50-split-text"></span>
        <button type="button" id="records-lc50-split" class="secondary mini-btn"></button>
      </div>
      <p class="hint" id="records-lc50-split-note" hidden></p>
      <div id="records-lc50-ntested-host" class="record-lc50-table-host"></div>
      <div id="records-lc50-ndead-host" class="record-lc50-table-host"></div>
      <div class="row">
        <button type="button" id="records-lc50-add-row" class="secondary mini-btn"></button>
        <button type="button" id="records-lc50-del-row" class="secondary mini-btn"></button>
      </div>
      <p id="records-lc50-preview" class="hint"></p>
      <p id="records-lc50-message" class="muted"></p>
      <div id="records-lc50-controls-wrap">
        <h4 id="records-lc50-controls-title"></h4>
        <p class="hint" id="records-lc50-controls-hint"></p>
        <div id="records-lc50-controls-host"></div>
        <div class="row">
          <button type="button" id="records-lc50-add-control" class="secondary mini-btn"></button>
        </div>
      </div>
    </div>
    <details id="records-grid-advanced" class="record-grid-advanced">
      <summary id="records-grid-advanced-title"></summary>
      <div class="field">
        <label for="records-form-rows"></label>
        <textarea id="records-form-rows" rows="8"></textarea>
        <p class="hint"></p>
      </div>
      <button type="button" id="records-grid-import" class="secondary mini-btn"></button>
    </details>
    </section>
    <section class="record-section" id="records-section-analysis" data-tour="tour-records-analysis">
      <h4 id="records-section-analysis-title"></h4>
      <div class="field rich-field">
        <label for="records-form-analysis-text"></label>
        <div class="rich-editor" data-rich-editor="records-form-analysis-text">
          <div class="rich-toolbar" role="toolbar"></div>
          <div id="records-form-analysis-text" class="rich-content" contenteditable="true" role="textbox" aria-multiline="true" spellcheck="true"></div>
        </div>
        <p class="hint"></p>
      </div>
    <div class="field">
      <label for="records-form-notes"></label>
      <textarea id="records-form-notes" rows="2"></textarea>
      <p class="hint"></p>
    </div>
    </section>
    <div class="row record-page-actions">
      <button type="button" id="records-form-save"></button>
      <button type="button" id="records-detail-export" class="secondary"></button>
      <button type="button" id="records-form-cancel" class="secondary"></button>
    </div>
    <div id="records-form-status" class="notice" role="status" hidden></div>`;
  const $ = (id) => host.$(String(id).replace(/^#/, ''));
  const fields = [
    ['records-form-experiment', 'records.experiment'],
    ['records-form-kind', 'records.kind'],
    ['records-form-date', 'records.date'],
    ['records-form-timepoint', 'records.timepoint'],
    ['records-form-operator', 'records.operator'],
    ['records-form-title', 'records.title'],
    ['records-form-summary', 'records.summary'],
    ['records-form-objective-text', 'records.objective_text'],
    ['records-form-materials-text', 'records.materials_text'],
    ['records-form-results-text', 'records.results_text'],
    ['records-form-analysis-text', 'records.analysis_text'],
    ['records-form-notes', 'records.notes'],
    ['records-form-method', 'records.method'],
    ['records-form-instrument', 'records.instrument'],
    ['records-form-ref-plates', 'records.ref.plates'],
    ['records-form-ref-reagents', 'records.ref.reagents'],
    ['records-form-ref-entities', 'records.ref.entities'],
    ['records-form-ref-records', 'records.ref.records'],
    ['records-form-rows', 'records.rows'],
  ];
  fields.forEach(([id, code]) => {
    const control = $(id);
    const field = control.closest('.field');
    const labelEl = field ? field.querySelector('label') : control.previousElementSibling;
    if (labelEl) labelEl.textContent = label(host, code);
    const hint = field ? field.querySelector('.hint') : control.parentElement.querySelector('.hint');
    if (hint) {
      /* b-1535 attempt-3：下方说明是对输入内容的描述（labels definition/help），不重复标题；
         没有描述就隐藏。 */
      const hintCode = code === 'records.rows' ? 'records.rows.hint' : code;
      const desc = fieldDescription(host, hintCode);
      hint.textContent = desc;
      hint.hidden = !desc;
    }
  });
  /* b-1535：记录页四部分标题。 */
  [
    ['records-section-objective-title', 'records.section.objective'],
    ['records-section-materials-title', 'records.section.materials'],
    ['records-section-results-title', 'records.section.results'],
    ['records-section-analysis-title', 'records.section.analysis'],
  ].forEach(([id, code]) => {
    const heading = $('#' + id);
    if (heading) heading.textContent = label(host, code);
  });
  /* b-1535 attempt-2：给四个富文本正文挂工具栏。 */
  mountRichEditors(host, box);
  setupRefControls(host);
  /* b-617：录入网格的可见文案。 */
  $('#records-grid').previousElementSibling.textContent = label(host, 'records.grid.title');
  $('#records-grid').nextElementSibling.textContent = message(host, 'records.grid.field_hint');
  $('#records-grid-hint').textContent = message(host, 'records.grid.hint');
  $('#records-grid-shape-label').textContent = label(host, 'records.grid.shape_label');
  $('#records-grid-unit-label').textContent = label(host, 'records.grid.unit');
  $('#records-grid-series-label').textContent = label(host, 'records.grid.series');
  $('#records-grid-add-col').textContent = label(host, 'records.grid.add_col');
  $('#records-grid-del-col').textContent = label(host, 'records.grid.del_col');
  $('#records-grid-add-row').textContent = label(host, 'records.grid.add_row');
  $('#records-grid-del-row').textContent = label(host, 'records.grid.del_row');
  $('#records-grid-disable-reason-label').textContent = label(host, 'records.grid.disable_reason');
  $('#records-grid-disable').textContent = label(host, 'records.grid.disable');
  $('#records-grid-enable').textContent = label(host, 'records.grid.enable');
  /* b-844：多表工具条文案。 */
  const tableAdd = $('#records-table-add');
  if (tableAdd) tableAdd.textContent = label(host, 'records.table.add');
  const tableDel = $('#records-table-del');
  if (tableDel) tableDel.textContent = label(host, 'records.table.remove');
  $('#records-grid-advanced-title').textContent = label(host, 'records.grid.advanced');
  $('#records-grid-import').textContent = label(host, 'records.grid.import');
  /* b-836：变量与预处理区文案。 */
  $('#records-preprocess-title').textContent = label(host, 'records.preprocess.title');
  $('#records-preprocess-hint').textContent = message(host, 'records.preprocess.hint');
  $('#records-preprocess-vars-label').textContent = label(host, 'records.preprocess.variables');
  $('#records-preprocess-formulas-label').textContent = label(host, 'records.preprocess.formulas');
  $('#records-preprocess-add-var').textContent = label(host, 'records.preprocess.add_variable');
  $('#records-preprocess-add-formula').textContent = label(host, 'records.preprocess.add_formula');
  /* b-631：RNA 批量表格文案。 */
  $('#records-rna-title').textContent = label(host, 'records.rna.title');
  $('#records-rna-source-label').textContent = label(host, 'records.rna.source');
  $('#records-rna-add-row').textContent = label(host, 'records.rna.add_row');
  $('#records-rna-hint').textContent = message(host, 'records.rna.hint');
  /* b-638：qPCR 录入面板文案。 */
  $('#records-qpcr-title').textContent = label(host, 'records.qpcr.title');
  $('#records-qpcr-hint').textContent = message(host, 'records.qpcr.hint');
  $('#records-qpcr-plate').previousElementSibling.textContent = label(host, 'records.qpcr.plate');
  $('#records-qpcr-calibrator').previousElementSibling.textContent = label(host, 'qpcr.calibrator');
  $('#records-qpcr-tech-agg').previousElementSibling.textContent = label(host, 'qpcr.tech_agg');
  $('#records-qpcr-reference-label').textContent = label(host, 'qpcr.reference_genes');
  $('#records-qpcr-reference').nextElementSibling.textContent = message(host, 'qpcr.reference_genes');
  $('#records-qpcr-calibrator').nextElementSibling.textContent = message(host, 'qpcr.calibrator');
  $('#records-qpcr-tech-agg').nextElementSibling.textContent = message(host, 'qpcr.tech_agg');
  $('#records-qpcr-import').textContent = label(host, 'qpcr.import_data');
  $('#records-qpcr-compute').textContent = label(host, 'qpcr.compute');
  $('#records-qpcr-library').previousElementSibling.textContent = label(host, 'records.qpcr.library');
  $('#records-qpcr-library').nextElementSibling.textContent = message(host, 'records.qpcr.library_pick');
  /* b-1550：qPCR 分析组件标题 + 抗氧化酶活性面板文案。 */
  const qpcrAnalysisTitle = $('#records-qpcr-analysis-title');
  if (qpcrAnalysisTitle) qpcrAnalysisTitle.textContent = label(host, 'records.qpcr.title');
  const qpcrDesignTitle = $('#records-qpcr-design-title');
  if (qpcrDesignTitle) qpcrDesignTitle.textContent = label(host, 'qpcr_board_design_title', '96 孔板（按组别）');
  const qpcrStatusTitle = $('#records-qpcr-status-title');
  if (qpcrStatusTitle) qpcrStatusTitle.textContent = label(host, 'qpcr_board_status_title', '96 孔板（按状态着色）');
  const qpcrGroupsTitle = $('#records-qpcr-groups-title');
  if (qpcrGroupsTitle) qpcrGroupsTitle.textContent = label(host, 'qpcr_groups_title', '分组聚合');
  const qpcrGroupsEmpty = $('#records-qpcr-groups-empty');
  if (qpcrGroupsEmpty) qpcrGroupsEmpty.textContent = message(host, 'records.msg.qpcr_empty');
  applyAntioxLabels(host);
  /* b-1109：LC50 两块宽表录入面板文案。 */
  $('#records-lc50-title').textContent = label(host, 'records.lc50.title');
  $('#records-lc50-hint').textContent = msg('acute.l597_0');
  $('#records-lc50-rule').textContent = msg('acute.l597_0');
  $('#records-lc50-add-row').textContent = label(host, 'acute.l604_0');
  $('#records-lc50-del-row').textContent = label(host, 'acute.l610_0');
  const lc50SplitBtn = $('#records-lc50-split');
  if (lc50SplitBtn) lc50SplitBtn.textContent = msg('records.lc50.split_button');
  const lc50ControlsTitle = $('#records-lc50-controls-title');
  if (lc50ControlsTitle) lc50ControlsTitle.textContent = msg('records.lc50.controls_title');
  const lc50ControlsHint = $('#records-lc50-controls-hint');
  if (lc50ControlsHint) lc50ControlsHint.textContent = msg('records.lc50.controls_hint');
  const lc50AddControl = $('#records-lc50-add-control');
  if (lc50AddControl) lc50AddControl.textContent = msg('records.lc50.controls_add');
  /* b-667：macOS 上原生弹窗可能不可用；保留可编辑路径兜底。b-794：收进默认收起的「高级」。 */
  const importPathField = $('#records-qpcr-import-path');
  if (importPathField) {
    importPathField.previousElementSibling.textContent = label(host, 'path.manual');
    importPathField.nextElementSibling.textContent = message(host, 'path.manual');
  }
  const importAdvanced = $('#records-qpcr-import-advanced');
  if (importAdvanced) importAdvanced.textContent = label(host, 'path.advanced');
  $('#records-form-cancel').textContent = label(host, 'records.action.close_tab');
  const exportBtn = $('#records-detail-export');
  if (exportBtn) exportBtn.textContent = label(host, 'records.action.export');
  $('#records-form-photo').textContent = label(host, 'records.action.photo');
  const photoPathField = $('#records-form-photo-path');
  if (photoPathField) {
    photoPathField.previousElementSibling.textContent = label(host, 'path.manual');
    photoPathField.nextElementSibling.textContent = message(host, 'path.manual');
  }
  const photoAdvanced = $('#records-form-photo-advanced');
  if (photoAdvanced) photoAdvanced.textContent = label(host, 'path.advanced');
  const photoField = $('#records-photo-field');
  if (photoField) {
    photoField.querySelector('label').textContent = label(host, 'records.photos');
  }
  const photoHint = $('#records-form-photo-hint');
  if (photoHint) photoHint.textContent = message(host, 'records.photos.hint');
  const dropHint = $('#records-photo-drop-hint');
  if (dropHint) dropHint.textContent = message(host, 'records.photos.drop');
  state.formPhotos = [];
  const editingRefs = (editing && editing.record && editing.record.refs) || {};
  state.formRefSamples = Array.isArray(editingRefs.samples) ? editingRefs.samples.slice() : [];
  /* b-880：记录级 exclusions 按表号分到各表；老记录没有该字段 = 空数组。 */
  const rawExclusions = Array.isArray(editing && editing.record && editing.record.exclusions)
    ? editing.record.exclusions
    : [];
  const exclusionsForTable = (tableIndex) => rawExclusions
    .filter((item) => Number(item && item.table ? item.table : 1) === tableIndex)
    .map((item) => ({
      group: exclusionText(item.group),
      series: exclusionText(item.series),
      replicate: exclusionText(item.replicate),
      /* b-883：同名格序号；老记录缺该字段 = 第 1 个同名项。 */
      ordinal: Number(item.ordinal) > 0 ? Math.floor(Number(item.ordinal)) : 1,
      reason: exclusionText(item.reason),
      disabled_at: exclusionText(item.disabled_at),
    }));
  state.formTables = (editing && Array.isArray(editing.tables) && editing.tables.length
    ? editing.tables
    : [{
      index: 1,
      name: '',
      rows: (editing && editing.rows) || [],
    }]
  ).map((table, position) => {
    const tableIndex = Number(table.index) > 0 ? Number(table.index) : position + 1;
    return {
      index: tableIndex,
      name: table.name || (Array.isArray(table.series) ? table.series[0] : '') || '',
      grid: createGridState(gridFromRows(table.rows || [])),
      exclusions: exclusionsForTable(tableIndex),
    };
  });
  state.activeTable = 0;
  state.grid = state.formTables[0].grid;
  state.gridExperiment = selectedExp;
  /* b-836：变量 / 公式随记录读回；旧记录没有这两项就是空数组。 */
  state.formVariables = ((editing && editing.record && editing.record.variables) || [])
    .map((item) => ({
      name: item.name || '',
      value: item.value === null || item.value === undefined ? '' : String(item.value),
      unit: item.unit || '',
    }));
  state.formFormulas = ((editing && editing.record && editing.record.formulas) || [])
    .map((item) => ({
      name: item.name || '',
      expression: item.expression || '',
      unit: item.unit || '',
      /* b-844：公式所属表号；旧记录没有该字段 → 表 1。 */
      table: Number(item.table) > 0 ? Number(item.table) : 1,
    }));
  await experimentOptions(host, $('#records-form-experiment'), selectedExp);
  if (token !== renderToken) return;
  const defaultKind = editing
    ? editing.record.kind || 'general'
    : (preferredKind
      || (isAcuteExperiment(host, selectedExp)
        ? 'lc50'
        : (isAntioxidantExperiment(host, selectedExp) ? 'antioxidant_enzyme' : 'general')));
  syncKindOptions(host, selectedExp, defaultKind);
  /* b-643 / b-769：四个关联引用下拉的候选（板 / 记录只列该实验的）。 */
  const refOptions = await loadRefOptions(host, selectedExp);
  if (token !== renderToken) return;
  ['plates', 'reagents', 'entities', 'records'].forEach((field) => {
    fillRefSelect(host, field, refOptions[field], []);
  });
  /* b-623：新建记录按所选实验的设计组带出列（组编号 + 组标签）。编辑旧记录
     保留它自己的列与数据，不按设计重排。 */
  const designInfo = await experimentInfo(host, state.gridExperiment);
  if (token !== renderToken) return;
  if (!editing) {
    state.grid.value = gridFromGroups(designInfo.groups, {
      rows: designInfo.biological,
      unit: state.grid.value.unit,
      series: state.grid.value.series,
    });
    state.rnaGrid = emptyRnaGrid(designInfo.groups);
  } else if ((editing.record.kind || '') === 'rna') {
    state.rnaGrid = rnaGridFromRows(editing.rows || [], designInfo.groups);
    const names = new Set(state.rnaGrid.groups);
    state.rnaGrid.rows.forEach((row) => {
      if (row.group && !names.has(row.group)) {
        state.rnaGrid.groups.push(row.group);
        names.add(row.group);
      }
    });
  } else {
    state.rnaGrid = emptyRnaGrid(designInfo.groups);
  }
  /* b-638：qPCR 面板状态。编辑 qPCR 记录时读回结果与板；长表原样留着
     供元信息修订（/api/records/revise 只收 rows）。 */
  state.editingRows = editing ? (editing.rows || []) : null;
  state.qpcr = createEntryState();
  state.qpcr.experiment = selectedExp;
  if (editing && (editing.record.kind || '') === 'qpcr') {
    state.qpcr.results = editing.qpcr_results || null;
    state.qpcr.fromRecord = Boolean(state.qpcr.results);
    state.qpcr.plate = ((editing.record.refs || {}).plates || [])[0] || '';
    const calibrators =
      (editing.qpcr_results
        && editing.qpcr_results.spec
        && editing.qpcr_results.spec.calibrator_groups) || [];
    state.qpcr.calibrator = calibrators[0] || '';
  }
  /* b-1109 / 092252：LC50 面板状态。编辑 kind=lc50 记录时从已存长表按
     replicate 分组还原两块宽表（旧记录 replicate=1 仍是 1 行，多重复还原 n 行），
     并从记录顶层 lc50 对象回填对数底 / LC 水平（b-1109 attempt-2；旧记录缺字段
     回落默认 10 / 0.5）；新建 / 其他 kind 按实验设计组造空表。 */
  state.lc50 = createLc50State(designInfo.groups, designInfo.biological);
  if (editing && (editing.record.kind || '') === 'lc50') {
    const savedParams = lc50ParamsOf(editing.record.lc50);
    const extras = lc50ExtrasOf(editing.record.lc50);
    const restored = wideTableFromRows(editing.rows || []);
    let restoredModel = restored.model.columns.length ? restored.model : state.lc50.model;
    if (extras.entryMode === 'survival' && restored.model.columns.length) {
      restoredModel = switchEntryMode(restoredModel, 'survival');
    }
    state.lc50 = {
      ...state.lc50,
      model: restoredModel,
      entryMode: extras.entryMode,
      controls: extras.controls,
      ntestedSeries: restored.ntestedSeries || term('acute.probit_ntested', '受试数'),
      ndeadSeries: restored.ndeadSeries || term('acute.probit_ndead', '死亡数'),
      logBase: savedParams.logBase,
      level: savedParams.level,
      splitSuggestion: shouldSuggestLc50Split(restoredModel, designInfo.biological),
      splitCount: designInfo.biological || null,
      splitNote: '',
    };
  }
  /* b-1550：抗氧化酶活性面板状态。编辑 antioxidant_enzyme 记录时从顶层 antioxidant 对象
     与结果行回填（只读结果/参数），新建时按实验初始化。 */
  state.antioxidant = createAntioxState(selectedExp);
  if (editing && (editing.record.kind || '') === 'antioxidant_enzyme') {
    state.antioxidant = antioxStateFromRecord(selectedExp, editing.record, editing.rows || []);
  } else {
    ensureAntioxInitialItem(state.antioxidant);
  }
  /* b-1550：并发切换记录标签 / 关闭表单可能已清空模板；模板不在时放弃本次续体。 */
  if (!box.isConnected || !$('#records-form-heading')) return;
  box.hidden = false;
  if (editing) {
    const record = editing.record;
    $('#records-form-heading').textContent = label(host, 'records.form.edit_title');
    $('#records-form-hint').textContent = message(host, 'records.form.revise_hint');
    $('#records-form-save').textContent = label(host, 'records.action.revise');
    $('#records-form-kind').value = record.kind || 'general';
    $('#records-form-date').value = formatDateRangeDisplay(record.date, record.date_end);
    updateDateError(host, '');
    $('#records-form-timepoint').value =
      record.timepoint == null ? '' : String(record.timepoint);
    $('#records-form-operator').value = record.operator || '';
    $('#records-form-title').value = record.title || '';
    $('#records-form-summary').value = record.summary || '';
    /* 实验目的只有一个富文本正文：旧记录只有 purpose 时用它回填（purpose 仍保留兼容）。 */
    setFieldValue($('#records-form-objective-text'),
      record.objective_text || record.purpose || '');
    setFieldValue($('#records-form-materials-text'), record.materials_text || '');
    setFieldValue($('#records-form-results-text'), record.results_text || '');
    setFieldValue($('#records-form-analysis-text'), record.analysis_text || '');
    $('#records-form-notes').value = record.notes || '';
    $('#records-form-method').value = record.method || '';
    $('#records-form-instrument').value = record.instrument || '';
    state.formPhotos = (record.photos || []).map((photo) => ({
      path: photo.path,
      sha256: photo.sha256,
    }));
    const refs = record.refs || {};
    ['plates', 'reagents', 'entities', 'records'].forEach((field) => {
      fillRefSelect(host, field, refOptions[field], refs[field] || []);
    });
    const rowsText = (editing.rows || [])
      .map((row) =>
        COLUMNS.map(([column]) => {
          const value = row[column];
          return value === undefined || value === null ? '' : String(value);
        }).join('\t'),
      )
      .join('\n');
    $('#records-form-rows').value = rowsText ? `${headerLine}\n${rowsText}` : `${headerLine}\n`;
  } else {
    $('#records-form-heading').textContent = label(host, 'records.form.title');
    $('#records-form-hint').textContent = message(host, 'records.form.hint');
    $('#records-form-save').textContent = label(host, 'records.action.save');
    /* b-639：树子项带 preferredKind 时直接选中对应录入面板；选项里没有就回落通用。 */
    const kindSelect = $('#records-form-kind');
    const wanted = preferredKind
      || (isAcuteExperiment(host, selectedExp)
        ? 'lc50'
        : (isAntioxidantExperiment(host, selectedExp) ? 'antioxidant_enzyme' : 'general'));
    kindSelect.value = [...kindSelect.options].some((option) => option.value === wanted)
      ? wanted
      : 'general';
    /* b-1535 attempt-3：日期表示真实实验日期，新建不默认今天。 */
    $('#records-form-date').value = '';
    updateDateError(host, '');
    $('#records-form-timepoint').value = '';
    $('#records-form-rows').value = headerLine + '\n';
  }
  /* b-1535：切回记录标签时恢复内存里的未保存草稿（标量 + 结构化状态一起）。 */
  if (snapshot) {
    Object.keys(snapshot.scalars || {}).forEach((id) => {
      const el = $('#' + id);
      if (el) setFieldValue(el, snapshot.scalars[id]);
    });
    const kindSnapshot = snapshot.kind || '';
    const kindSelect = $('#records-form-kind');
    if (kindSelect && kindSnapshot
      && [...kindSelect.options].some((option) => option.value === kindSnapshot)) {
      kindSelect.value = kindSnapshot;
    }
    const expSnapshot = snapshot.experiment || '';
    const expSelect = $('#records-form-experiment');
    if (expSelect && expSnapshot
      && [...expSelect.options].some((option) => option.value === expSnapshot)) {
      expSelect.value = expSnapshot;
    }
    ['plates', 'reagents', 'entities', 'records'].forEach((field) => {
      fillRefSelect(host, field, refOptions[field], (snapshot.refs || {})[field] || []);
    });
    if (Array.isArray(snapshot.formPhotos)) state.formPhotos = snapshot.formPhotos;
    if (Array.isArray(snapshot.formTables) && snapshot.formTables.length) {
      state.formTables = snapshot.formTables;
      state.activeTable = snapshot.activeTable || 0;
      state.grid = (state.formTables[state.activeTable] && state.formTables[state.activeTable].grid)
        || snapshot.grid || state.grid;
    }
    if (snapshot.rnaGrid) state.rnaGrid = snapshot.rnaGrid;
    if (snapshot.qpcr) state.qpcr = snapshot.qpcr;
    if (snapshot.lc50) state.lc50 = snapshot.lc50;
    if (snapshot.antioxidant) state.antioxidant = snapshot.antioxidant;
    state.editingRows = snapshot.editingRows || null;
    if (Array.isArray(snapshot.formVariables)) state.formVariables = snapshot.formVariables;
    if (Array.isArray(snapshot.formFormulas)) state.formFormulas = snapshot.formFormulas;
    if (Array.isArray(snapshot.formRefSamples)) state.formRefSamples = snapshot.formRefSamples;
    if (snapshot.gridExperiment) state.gridExperiment = snapshot.gridExperiment;
    state.droppedFormulaCount = snapshot.droppedFormulaCount || 0;
    syncKindPanels(host);
    if (state.grid && typeof syncTsvText === 'function') syncTsvText(host);
  }
  renderPhotoList(host);
  setupGrid(host);
  setupQpcrPanel(host);
  setupRnaPanel(host);
  setupLc50Panel(host);
  setupAntioxPanel(host);
  renderPreprocess(host);
  schedulePreprocess(host, true);
  state.formReady = true;
}

function trimTrailing(values) {
  const out = values.slice();
  while (out.length && out[out.length - 1] === '') out.pop();
  return out;
}

/* b-830：照片列表带缩略图 / 路径文字 / 移除。缩略图走服务端 ``GET /api/photo``
 * （与详情页「预览」同一端点），客户端不拼文件系统路径；点击缩略图应用内放大。 */
function photoPreviewSrc(project, relPath) {
  return `/api/photo?path=${encodeURIComponent(project)}&rel=${encodeURIComponent(relPath)}`;
}

function renderPhotoList(host) {
  const el = host.$('records-form-photo-list');
  if (!el) return;
  el.textContent = '';
  if (!state.formPhotos.length) {
    el.classList.remove('records-photos');
    el.textContent = label(host, 'records.photos.none');
    return;
  }
  el.classList.add('records-photos');
  const project = host.app.state.project;
  state.formPhotos.forEach((photo, index) => {
    const item = node('span', 'records-photo');
    const thumb = node('img', 'records-photo-thumb');
    thumb.alt = '';
    thumb.title = photo.path;
    /* 列表可能很长：懒加载，别一次把每张原图都读进内存。 */
    thumb.loading = 'lazy';
    thumb.decoding = 'async';
    thumb.src = photoPreviewSrc(project, photo.path);
    thumb.addEventListener('click', () => {
      if (typeof host.app.openImagePreview === 'function') {
        host.app.openImagePreview(project, photo.path);
      }
    });
    /* b-830：文件被删 / 格式不支持时不留碎图，换成一行占位提示。 */
    thumb.addEventListener('error', () => {
      thumb.replaceWith(
        node('span', 'records-photo-broken', label(host, 'records.photos.thumb_failed')),
      );
    });
    item.appendChild(thumb);
    item.appendChild(node('span', 'records-photo-path', photo.path));
    const remove = node('button', 'records-photo-remove', '×');
    remove.type = 'button';
    remove.title = label(host, 'records.action.remove_photo');
    remove.setAttribute('aria-label', label(host, 'records.action.remove_photo'));
    remove.addEventListener('click', () => {
      state.formPhotos.splice(index, 1);
      renderPhotoList(host);
    });
    item.appendChild(remove);
    el.appendChild(item);
  });
}

/* ── b-830：拖入 / 粘贴照片 ──────────────────────────────────────────────
 * 拖入与粘贴都只有浏览器里的字节（没有本机路径）：字节走 ``data_base64``
 * （与 ``/api/assets/raw`` 同一种编码），路径文本走既有的 ``file`` 参数。 */

function photoFileBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || '');
      const comma = text.indexOf(',');
      resolve(comma >= 0 ? text.slice(comma + 1) : text);
    };
    reader.onerror = () => reject(reader.error || new Error('read failed'));
    reader.readAsDataURL(file);
  });
}

function addFormPhoto(host, photo) {
  if (!photo || !photo.path) return false;
  /* 去重按 sha256（同内容服务端只存一份）；同一路径换内容时替换旧条目，
     别让列表留着与新文件不匹配的旧 sha。 */
  if (!state.formPhotos.some((item) => item.sha256 === photo.sha256)) {
    const reused = state.formPhotos.findIndex((item) => item.path === photo.path);
    if (reused >= 0) {
      state.formPhotos[reused] = { path: photo.path, sha256: photo.sha256 };
    } else {
      state.formPhotos.push({ path: photo.path, sha256: photo.sha256 });
    }
  }
  renderPhotoList(host);
  return true;
}

async function addPhotoFromPath(host, filePath) {
  const app = host.app;
  if (!app.state.project) {
    setFormStatus(host, message(host, 'records.msg.no_project'), true);
    return false;
  }
  const saved = await app.api(
    '/api/records/photo',
    app.postOptions({
      path: app.state.project,
      file: filePath,
      sample_id: 'record',
      measured_date: parseCurrentDateIso(host) || undefined,
    }),
  );
  return addFormPhoto(host, (saved.data && saved.data.photo) || saved.data);
}

async function addPhotoBytes(host, file) {
  const app = host.app;
  if (!app.state.project) {
    setFormStatus(host, message(host, 'records.msg.no_project'), true);
    return false;
  }
  const data = await photoFileBase64(file);
  const saved = await app.api(
    '/api/records/photo',
    app.postOptions({
      path: app.state.project,
      data_base64: data,
      sample_id: 'record',
      measured_date: parseCurrentDateIso(host) || undefined,
    }),
  );
  return addFormPhoto(host, (saved.data && saved.data.photo) || saved.data);
}

/** 剪贴板 / 拖拽文本里常见的是图片路径（有的系统给路径而非字节）。 */
function photoPathFromText(text) {
  const value = String(text || '').trim().replace(/^["']|["']$/g, '');
  if (!value || value.length > 4096 || /[\r\n]/.test(value)) return '';
  let path = value.replace(/^file:\/\//i, '').split(/[?#]/)[0];
  if (!/\.(png|jpe?g|webp|bmp)$/i.test(path)) return '';
  try {
    path = decodeURIComponent(path);
  } catch (_) {
    /* 已经不是合法 URI 编码，按原样用。 */
  }
  return path;
}

/** 值不值得交给服务端按文件头判（b-831）。
 *  macOS 拖入的文件可能没有 MIME（``''``）或给 ``application/octet-stream``；
 *  这类**放行**，真假由服务端魔数判定。名字看着像图片（白名单后缀）时即使
 *  type 明确不是 image/* 也放行——最终判定权在服务端。
 */
const PHOTO_NAME_RE = /\.(png|jpe?g|webp|bmp)$/i;

function fileMightBePhoto(file, type) {
  const mime = String(type || (file && file.type) || '').trim().toLowerCase();
  if (mime.startsWith('image/')) return true;
  if (!mime || mime === 'application/octet-stream') return true;
  return PHOTO_NAME_RE.test(String((file && file.name) || ''));
}

/** 依次加入一批文件；非图片文件友好报错，不静默丢。 */
async function addPhotoFiles(host, files) {
  const rejected = [];
  let added = 0;
  let serverError = '';
  for (const file of files) {
    if (!file || !fileMightBePhoto(file)) {
      if (file && file.name) rejected.push(file.name);
      continue;
    }
    try {
      if (await addPhotoBytes(host, file)) added += 1;
    } catch (err) {
      /* 服务端的判定原样露出（如「上传内容不是图片…」），不拿前端那句盖住。 */
      serverError = err.message || '';
    }
  }
  if (serverError) {
    setFormStatus(
      host,
      message(host, 'records.msg.photo_failed', { message: serverError }),
      true,
    );
  } else if (rejected.length) {
    setFormStatus(
      host,
      message(host, 'records.msg.photo_not_image', { names: rejected.join('，') }),
      true,
    );
  } else if (added) {
    host.app.showStatus(message(host, 'records.msg.photo_added'), false);
  }
  return added;
}

async function addPhotoPathWithStatus(host, filePath) {
  try {
    await addPhotoFromPath(host, filePath);
    host.app.showStatus(message(host, 'records.msg.photo_added'), false);
  } catch (err) {
    setFormStatus(
      host,
      message(host, 'records.msg.photo_failed', { message: err.message || '' }),
      true,
    );
  }
}

/** 拖放 / 粘贴只在照片区生效（容器只绑一次；表单 DOM 每次打开都重建）。 */
function bindPhotoDrop(host, form) {
  if (!form) return;
  const inDropZone = (event) => Boolean(event.target.closest('#records-photo-drop'));
  form.addEventListener('dragover', (event) => {
    if (!inDropZone(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
    event.target.closest('#records-photo-drop').classList.add('is-over');
  });
  form.addEventListener('dragleave', (event) => {
    if (inDropZone(event)) event.target.closest('#records-photo-drop').classList.remove('is-over');
  });
  form.addEventListener('drop', (event) => {
    if (!inDropZone(event)) return;
    event.preventDefault();
    event.target.closest('#records-photo-drop').classList.remove('is-over');
    const dt = event.dataTransfer;
    const files = dt ? Array.from(dt.files || []) : [];
    if (files.length) {
      addPhotoFiles(host, files);
      return;
    }
    const path = photoPathFromText(dt ? dt.getData('text/uri-list') || dt.getData('text/plain') : '');
    if (path) {
      addPhotoPathWithStatus(host, path);
      return;
    }
    setFormStatus(
      host,
      message(host, 'records.msg.photo_not_image', { names: '—' }),
      true,
    );
  });
  form.addEventListener('paste', (event) => {
    if (!inDropZone(event)) return;
    const data = event.clipboardData;
    if (!data) return;
    const files = [];
    const skipped = [];
    for (const item of data.items || []) {
      if (item.kind !== 'file') continue;
      const file = typeof item.getAsFile === 'function' ? item.getAsFile() : null;
      if (!file) continue;
      if (fileMightBePhoto(file, item.type)) files.push(file);
      else if (file.name) skipped.push(file.name);
    }
    if (files.length) {
      event.preventDefault();
      addPhotoFiles(host, files);
      return;
    }
    const path = photoPathFromText(data.getData('text/plain'));
    if (path) {
      event.preventDefault();
      addPhotoPathWithStatus(host, path);
      return;
    }
    /* 剪贴板里真没有可处理的图片内容：给一句可见提示，不静默。 */
    setFormStatus(
      host,
      message(host, 'records.msg.photo_not_image', { names: skipped.join('，') || '—' }),
      true,
    );
  });
}

/* ── b-617：记录录入网格（Prism 式表格内录入）────────────────────────
 *
 * 列定义：列表 / XY / 分组（shape id：list / xy / grouped），与分析页
 * project_analysis_table 同口径。网格是录入视图，底层仍是 toxlib 七字段
 * 长表（record_grid.mjs 做映射）。状态机：focus（当前格）/ anchor（选区
 * 锚点）/ editing（编辑态）/ tsvDirty（用户改过「高级：批量粘贴」文本框
 * 时走旧 TSV 路径）。破坏性操作（删列 / 删行）一律走宿主确认框，不用
 * 浏览器原生 confirm。
 */

function setGridStatus(host, textValue, isError) {
  const el = host.$('records-grid-hint');
  if (!el) return;
  el.textContent = textValue || '';
  el.className = 'hint' + (isError ? ' error' : '');
}

function markGridDirty(host) {
  if (state.grid) state.grid.dirty = true;
  setGridStatus(host, message(host, 'records.grid.hint'), false);
  schedulePreprocess(host);
}

/* ── b-836：变量与表内公式（F5 一期）────────────────────────────────
 * 变量 = 记录级常量（同一条记录内跨组共享）；公式按格套用、分析时现算。
 * 语法：``值`` / ``表1.值`` / 主指标名 = 当前格；``表1.组编号.重复`` = 绝对格；
 * 变量名直接写。服务端 ``/api/records/preprocess`` 只读预览，不落盘。 */

function setPreprocessStatus(host, textValue, isError) {
  const el = host.$('records-preprocess-status');
  if (!el) return;
  el.textContent = textValue || '';
  el.className = 'hint' + (isError ? ' error' : '');
}

function preprocessInput(value, placeholder) {
  const input = node('input');
  input.type = 'text';
  input.value = value === null || value === undefined ? '' : String(value);
  input.placeholder = placeholder || '';
  input.spellcheck = false;
  return input;
}

function preprocessRemoveButton(host, onRemove) {
  const remove = node('button', 'secondary mini-btn', label(host, 'records.preprocess.remove'));
  remove.type = 'button';
  remove.addEventListener('click', onRemove);
  return remove;
}

/** b-867：把一条引用插入到文本的 [start, end) 区间，返回新文本与插入后的光标。
 *  纯函数，供拖拽落点与单测共用；start/end 越界或非整数时退化为末尾追加。 */
export function insertReferenceAtCaret(current, token, start, end) {
  const text = current === null || current === undefined ? '' : String(current);
  const ref = token === null || token === undefined ? '' : String(token);
  const length = text.length;
  const from = Number.isInteger(start)
    ? Math.max(0, Math.min(start, length))
    : length;
  const toRaw = Number.isInteger(end)
    ? Math.max(0, Math.min(end, length))
    : from;
  const to = Math.max(from, toRaw);
  return {
    value: text.slice(0, from) + ref + text.slice(to),
    caret: from + ref.length,
  };
}

/** b-867：拖拽卡片会被浏览器记成「拖出复制」；记住每个公式框最近的光标，
 *  拖卡片时输入框已失焦、selectionStart 不可靠，靠这里兜底「连续拖入」。 */
const preprocessCarets = new WeakMap();

function rememberCaret(input) {
  if (typeof input.selectionStart === 'number') {
    preprocessCarets.set(input, input.selectionStart);
  }
}

function refCard(host, token) {
  const card = node('span', 'record-preprocess-ref', token);
  card.draggable = true;
  card.title = label(host, 'records.preprocess.refs_drag_hint');
  card.addEventListener('dragstart', (event) => {
    if (!event.dataTransfer) return;
    event.dataTransfer.setData('text/plain', token);
    event.dataTransfer.effectAllowed = 'copy';
    card.classList.add('dragging');
  });
  card.addEventListener('dragend', () => card.classList.remove('dragging'));
  return card;
}

/** b-867：把公式框绑成拖拽落点。写入后回调与手打相同的落值函数（同一 state 字段 +
 *  同一次调度），保证拖出来和打出来是同一份内存结构。 */
function bindReferenceDrop(expression, onInsert) {
  expression.addEventListener('dragover', (event) => {
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
  });
  ['keyup', 'click', 'select', 'blur'].forEach((type) => {
    expression.addEventListener(type, () => rememberCaret(expression));
  });
  expression.addEventListener('drop', (event) => {
    const token = event.dataTransfer ? event.dataTransfer.getData('text/plain') : '';
    if (!token) return;
    event.preventDefault();
    const active = document.activeElement === expression;
    const fallback = preprocessCarets.has(expression)
      ? preprocessCarets.get(expression)
      : expression.value.length;
    const start = active ? expression.selectionStart : fallback;
    const end = active ? expression.selectionEnd : fallback;
    const inserted = insertReferenceAtCaret(expression.value, token, start, end);
    expression.value = inserted.value;
    preprocessCarets.set(expression, inserted.caret);
    expression.focus();
    if (typeof expression.setSelectionRange === 'function') {
      expression.setSelectionRange(inserted.caret, inserted.caret);
    }
    if (typeof onInsert === 'function') onInsert(inserted.value);
  });
}

/** b-867：变量 / 公式行 → 落盘载荷。拖拽插入与手动键入最终都收敛到这里，
 *  保证「拖出来」和「打出来」是同一份内存结构（同一字段、同一值）。 */
export function buildPreprocessPayload(formVariables, formFormulas) {
  const variables = (formVariables || [])
    .map((item) => ({
      name: String(item.name || '').trim(),
      value: item.value === '' || item.value === null || item.value === undefined
        ? null
        : item.value,
      unit: String(item.unit || '').trim() || null,
    }))
    .filter((item) => item.name || item.value !== null || item.unit);
  const formulas = (formFormulas || [])
    .map((item) => ({
      name: String(item.name || '').trim(),
      expression: String(item.expression || '').trim(),
      unit: String(item.unit || '').trim() || null,
      /* b-844：公式所属表号（从 1 起）。 */
      table: Number(item.table) > 0 ? Number(item.table) : 1,
    }))
    .filter((item) => item.name || item.expression || item.unit);
  return { variables, formulas };
}

function preprocessSavePayload() {
  return buildPreprocessPayload(state.formVariables, state.formFormulas);
}

function renderPreprocess(host) {
  const varsBox = host.$('records-preprocess-vars');
  const formulasBox = host.$('records-preprocess-formulas');
  if (!varsBox || !formulasBox) return;
  varsBox.textContent = '';
  formulasBox.textContent = '';
  state.formVariables.forEach((item, index) => {
    const row = node('div', 'record-preprocess-row');
    const name = preprocessInput(item.name, label(host, 'records.preprocess.name'));
    const value = preprocessInput(item.value, label(host, 'records.preprocess.number'));
    const unit = preprocessInput(item.unit, label(host, 'records.preprocess.unit'));
    name.addEventListener('input', () => {
      state.formVariables[index].name = name.value;
      schedulePreprocess(host);
    });
    value.addEventListener('input', () => {
      state.formVariables[index].value = value.value;
      schedulePreprocess(host);
    });
    unit.addEventListener('input', () => {
      state.formVariables[index].unit = unit.value;
    });
    row.appendChild(name);
    row.appendChild(value);
    row.appendChild(unit);
    row.appendChild(
      preprocessRemoveButton(host, () => {
        state.formVariables.splice(index, 1);
        renderPreprocess(host);
        schedulePreprocess(host, true);
      }),
    );
    varsBox.appendChild(row);
  });
  state.formFormulas.forEach((item, index) => {
    const row = node('div', 'record-preprocess-row');
    const name = preprocessInput(item.name, label(host, 'records.preprocess.name'));
    const expression = preprocessInput(
      item.expression,
      label(host, 'records.preprocess.expression_hint'),
    );
    const unit = preprocessInput(item.unit, label(host, 'records.preprocess.unit'));
    /* b-844：公式属于哪张表（表1、表2…）。 */
    const tableSelect = node('select');
    tableSelect.title = label(host, 'records.preprocess.table');
    tableSelect.setAttribute('aria-label', label(host, 'records.preprocess.table'));
    state.formTables.forEach((_table, tableIndex) => {
      const option = node('option', null, msg('records.l2571_0', { tableIndex: tableIndex + 1 }));
      option.value = String(tableIndex + 1);
      tableSelect.appendChild(option);
    });
    const currentTable = Number(item.table) > 0 ? Number(item.table) : 1;
    tableSelect.value = String(Math.min(currentTable, state.formTables.length));
    tableSelect.addEventListener('change', () => {
      state.formFormulas[index].table = Number(tableSelect.value) || 1;
      schedulePreprocess(host);
    });
    name.addEventListener('input', () => {
      state.formFormulas[index].name = name.value;
      schedulePreprocess(host);
    });
    /* b-867：手打与拖入共用同一个落值函数，读到的是同一个 expression.value。 */
    const commitExpression = () => {
      state.formFormulas[index].expression = expression.value;
      schedulePreprocess(host);
    };
    expression.addEventListener('input', commitExpression);
    bindReferenceDrop(expression, commitExpression);
    unit.addEventListener('input', () => {
      state.formFormulas[index].unit = unit.value;
    });
    row.appendChild(tableSelect);
    row.appendChild(name);
    row.appendChild(expression);
    row.appendChild(unit);
    row.appendChild(
      preprocessRemoveButton(host, () => {
        state.formFormulas.splice(index, 1);
        renderPreprocess(host);
        schedulePreprocess(host, true);
      }),
    );
    formulasBox.appendChild(row);
  });
  const refs = host.$('records-preprocess-refs');
  if (refs) {
    refs.textContent = '';
    const tokens = preprocessReferenceTokens();
    if (tokens.length) {
      refs.appendChild(
        node('span', 'record-preprocess-refs-label', label(host, 'records.preprocess.refs_hint')),
      );
      refs.appendChild(
        node('span', 'record-preprocess-refs-tip', label(host, 'records.preprocess.refs_drag_hint')),
      );
      tokens.forEach((token) => refs.appendChild(refCard(host, token)));
    }
  }
}

/* b-877：可拖卡片只留「表N.值」这一条相对引用——表与表按 (组, 重复) 一一对应，
 *  不必把每个格子都列成卡片。绝对格语法（表N.组.重复）仍可在 core 解析、仍能手打。 */
function gridReferences(_gridValue, tableNo) {
  return [msg('records.l2627_0', { tableNo: tableNo })];
}

/** b-867：把可用引用拆成单条可拖拽卡片；单表时「值」与「表1.值」都是合法写法，
 *  多表时只列 ``表N.x``（裸「值」在跨表语境下有歧义）。 */
function preprocessReferenceTokens() {
  const tokens = [];
  const seen = new Set();
  const push = (token) => {
    const value = String(token || '').trim();
    if (!value || seen.has(value)) return;
    seen.add(value);
    tokens.push(value);
  };
  if (state.formTables.length === 1) push(term('records.l2641_0'));
  state.formTables.forEach((table, index) => {
    gridReferences(table.grid && table.grid.value, index + 1).forEach(push);
  });
  state.formVariables.forEach((item) => push(item.name));
  return tokens;
}

function preprocessFormRows(host) {
  if (state.grid && state.grid.tsvDirty) {
    const tsv = host.$('records-form-rows');
    const parsed = parseRows(host, (tsv && tsv.value) || '');
    return parsed && !parsed.error ? parsed.rows : null;
  }
  if (state.grid && state.grid.value) {
    if (validateGrid(state.grid.value).length) return null;
    return gridToRows(state.grid.value);
  }
  return null;
}

function schedulePreprocess(host, immediate) {
  if (!state.formOpen) return;
  if (state.preprocessTimer) {
    clearTimeout(state.preprocessTimer);
    state.preprocessTimer = null;
  }
  const delay = immediate ? 0 : 350;
  state.preprocessTimer = setTimeout(() => {
    state.preprocessTimer = null;
    refreshPreprocess(host);
  }, delay);
}

async function refreshPreprocess(host) {
  const preview = host.$('records-preprocess-preview');
  if (!state.formOpen || !preview) return;
  const seq = ++state.preprocessSeq;
  const activeRows = preprocessFormRows(host);
  /* b-844：每张表各送一份 rows；当前表若改过高级文本框，用它解析出的行。 */
  const tables = state.formTables.map((table, index) => ({
    name: tableSeriesName(index),
    rows: index === state.activeTable ? activeRows : gridToRows(table.grid.value),
  }));
  const payload = {
    path: host.app.state.project,
    tables,
    variables: state.formVariables.map((item) => ({
      name: item.name,
      value: item.value === '' ? null : item.value,
      unit: item.unit || null,
    })),
    formulas: state.formFormulas.map((item) => ({
      name: item.name,
      expression: item.expression,
      unit: item.unit || null,
      table: Number(item.table) > 0 ? Number(item.table) : 1,
    })),
    /* b-880：禁用格在派生预览里视为缺失（服务端剔除后现算）。 */
    exclusions: collectExclusions(),
  };
  if (!payload.formulas.length) {
    /* b-851：删表连带移除公式后，派生预览**清空**（旧值不是当前结果，留着会误读），
       只给一句提示说明发生了什么。仅当「公式被删空」时提示——仍有公式保留时
       预览照常重算，被删公式行从列表消失本身即足够可见，无需额外提示。 */
    if (state.droppedFormulaCount) {
      preview.textContent = '';
      setPreprocessStatus(
        host,
        message(host, 'records.preprocess.removed_formula', {
          n: state.droppedFormulaCount,
        }),
        false,
      );
      return;
    }
    renderPreprocessPreview(host, { derived_rows: [], warnings: [], error: '' });
    return;
  }
  state.droppedFormulaCount = 0;
  const hasRows = tables.some((table) => table.rows && table.rows.length);
  if (!hasRows) {
    setPreprocessStatus(host, message(host, 'records.preprocess.no_rows'), true);
    preview.textContent = '';
    return;
  }
  try {
    const body = await host.app.api(
      '/api/records/preprocess',
      host.app.postOptions(payload),
    );
    if (seq !== state.preprocessSeq) return;
    renderPreprocessPreview(host, (body && body.data) || {});
  } catch (err) {
    if (seq !== state.preprocessSeq) return;
    setPreprocessStatus(
      host,
      message(host, 'records.preprocess.invalid', { message: err.message || '' }),
      true,
    );
    preview.textContent = '';
  }
}

function renderPreprocessPreview(host, data) {
  const preview = host.$('records-preprocess-preview');
  if (!preview) return;
  preview.textContent = '';
  if (data && data.error) {
    setPreprocessStatus(
      host,
      message(host, 'records.preprocess.invalid', { message: data.error }),
      true,
    );
    return;
  }
  const warnings = (data && data.warnings) || [];
  if (warnings.length) {
    setPreprocessStatus(
      host,
      message(host, 'records.preprocess.warn', { message: warnings.join('；') }),
      false,
    );
  } else {
    setPreprocessStatus(host, message(host, 'records.preprocess.ok'), false);
  }
  /* b-880：被禁用格的派生格视为缺失；明确标出哪几组有禁用，避免误读成「数据没了」。 */
  const disabledGroups = (data && data.disabled_groups) || [];
  if (disabledGroups.length) {
    preview.appendChild(node('p', 'hint', message(host, 'records.preprocess.disabled_groups', {
      groups: disabledGroups.join('、'),
    })));
  }
  const derived = (data && data.derived_rows) || [];
  if (!derived.length) {
    preview.appendChild(node('p', 'hint', label(host, 'records.preprocess.empty')));
    return;
  }
  /* b-877：每个派生（公式）各自一张宽表——列 = 组、行 = 重复，不再合成一张长表。 */
  const formulaInfo = {};
  ((data && data.formulas) || []).forEach((item) => {
    const name = String((item && item.name) || '').trim();
    if (name) {
      formulaInfo[name] = {
        table: Number(item.table) > 0 ? Number(item.table) : 1,
        unit: String(item.unit || ''),
      };
    }
  });
  const bySeries = new Map();
  derived.forEach((row) => {
    const name = String(row.series || '');
    if (!bySeries.has(name)) bySeries.set(name, []);
    bySeries.get(name).push(row);
  });
  const order = [];
  Object.keys(formulaInfo).forEach((name) => {
    if (bySeries.has(name) && !order.includes(name)) order.push(name);
  });
  bySeries.forEach((_, name) => {
    if (!order.includes(name)) order.push(name);
  });
  order.forEach((name) => {
    const rows = bySeries.get(name) || [];
    const info = formulaInfo[name] || { table: 1, unit: '' };
    const groups = [];
    const replicates = [];
    const seenGroups = new Set();
    const seenReps = new Set();
    const byCell = new Map();
    rows.forEach((row) => {
      const group = String(row.group === null || row.group === undefined ? '' : row.group);
      const replicate = String(
        row.replicate === null || row.replicate === undefined ? '' : row.replicate,
      );
      if (!seenGroups.has(group)) {
        seenGroups.add(group);
        groups.push(group);
      }
      if (!seenReps.has(replicate)) {
        seenReps.add(replicate);
        replicates.push(replicate);
      }
      byCell.set(`${group}\u0000${replicate}`, row.value);
    });
    replicates.sort(compareReplicates);
    const title = message(host, 'records.preprocess.derived_table', {
      table: info.table,
      name,
      unit: info.unit ? `（${info.unit}）` : '',
    });
    preview.appendChild(node('p', 'hint record-preprocess-title', title));
    const table = node('table', 'data-table record-preprocess-table');
    const head = node('thead');
    const headRow = node('tr');
    headRow.appendChild(node('th', null, label(host, 'records.preprocess.col_rep')));
    groups.forEach((group) => headRow.appendChild(node('th', null, group)));
    head.appendChild(headRow);
    table.appendChild(head);
    const body = node('tbody');
    replicates.forEach((replicate) => {
      const tr = node('tr');
      tr.appendChild(node('th', null, replicate));
      groups.forEach((group) => {
        const value = byCell.get(`${group}\u0000${replicate}`);
        tr.appendChild(
          node('td', null, value === null || value === undefined ? '' : String(value)),
        );
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
    preview.appendChild(table);
  });
}

function compareReplicates(a, b) {
  const na = Number(a);
  const nb = Number(b);
  if (Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  return String(a).localeCompare(String(b));
}

function gridShapeLabel(host, id) {
  const shape = GRID_SHAPES.find((item) => item.id === id) || {};
  return label(host, `records.grid.shape_${id}`, shape.label || id);
}

function gridTitleHead(host, shape) {
  /* b-623：列表第一列装的是重复序号（1/2/3…），不再承载样本字段。 */
  if (shape === 'list') return label(host, 'records.grid.repeat_col');
  if (shape === 'xy') return 'X';
  return label(host, 'records.grid.group_col');
}

function renderShapeRadios(host) {
  const box = host.$('records-grid-shapes');
  if (!box || !state.grid) return;
  box.innerHTML = '';
  GRID_SHAPES.forEach((shape) => {
    const wrap = node('label', 'record-grid-shape');
    const input = node('input');
    input.type = 'radio';
    input.name = 'records-grid-shape';
    input.value = shape.id;
    input.checked = state.grid.value.shape === shape.id;
    input.addEventListener('change', (event) => {
      if (event.target.checked) switchGridShape(host, shape.id);
    });
    wrap.appendChild(input);
    wrap.appendChild(document.createTextNode(` ${gridShapeLabel(host, shape.id)}`));
    box.appendChild(wrap);
  });
}

function updateGridUnitNote(host) {
  const el = host.$('records-grid-unit-note');
  if (!el || !state.grid) return;
  const summary = gridUnitSummary(state.grid.value);
  if (summary.mixed) {
    el.textContent = message(host, 'records.grid.unit_mixed_note', {
      n: summary.count,
      units: summary.units.join(' / '),
    });
    el.hidden = false;
  } else {
    el.textContent = '';
    el.hidden = true;
  }
}

function updateDisabledNote(host) {
  const el = host.$('records-grid-disabled-note');
  if (!el) return;
  const n = currentExclusions().length;
  if (n) {
    el.textContent = message(host, 'records.grid.disabled_note', { n });
    el.hidden = false;
  } else {
    el.textContent = '';
    el.hidden = true;
  }
}

function syncGridControls(host) {
  if (!state.grid || !state.grid.value) return;
  const value = state.grid.value;
  const unit = host.$('records-grid-unit');
  const series = host.$('records-grid-series');
  const seriesWrap = host.$('records-grid-series-wrap');
  /* 工具栏单位框是「批量设置」：整表只有一个单位时回显，多单位时留空。 */
  const summary = gridUnitSummary(value);
  if (unit) {
    unit.value = summary.count === 1
      ? summary.units[0]
      : summary.count === 0 ? (value.unit || '') : '';
  }
  if (series) series.value = value.series || '';
  if (seriesWrap) seriesWrap.hidden = value.shape !== 'list';
  renderShapeRadios(host);
  updateGridUnitNote(host);
  updateDisabledNote(host);
}

/* ── b-880：数据禁用（禁用只影响统计 / 分析，原始值与 data.csv 不动）──────
 * 持久化用语义坐标 (group, series, replicate)，见 record_grid.mjs 的「数据禁用」
 * 一节；这里只负责选择、理由、撤销、视觉标记与随结构编辑重定位。 */

function currentTableState() {
  return state.formTables[state.activeTable] || state.formTables[0] || null;
}

function currentExclusions() {
  const table = currentTableState();
  return table && Array.isArray(table.exclusions) ? table.exclusions : [];
}

function setCurrentExclusions(list) {
  const table = currentTableState();
  if (table) table.exclusions = list;
}

function exclusionText(value) {
  return value === null || value === undefined ? '' : String(value).trim();
}

function exclusionLookupKey(item) {
  const ordinal = Number(item && item.ordinal) > 0 ? Math.floor(Number(item.ordinal)) : 1;
  return `${exclusionText(item && item.group)}\u0000${exclusionText(item && item.series)}`
    + `\u0000${exclusionText(item && item.replicate)}\u0000${ordinal}`;
}

/** 表单当前所有表的禁用标记 → 落盘数组（带表号；定位不到的陈旧标记丢弃）。 */
function collectExclusions() {
  const out = [];
  state.formTables.forEach((table, index) => {
    const list = Array.isArray(table.exclusions) ? table.exclusions : [];
    list.forEach((item) => {
      /* b-885 follow-up：保存与显示、服务端剔除同一口径——定位不到的标记丢弃。 */
      if (!exclusionLocatableCell(table.grid.value, item)) return;
      out.push({
        table: index + 1,
        group: exclusionText(item.group),
        series: exclusionText(item.series),
        replicate: exclusionText(item.replicate),
        ordinal: Number(item.ordinal) > 0 ? Math.floor(Number(item.ordinal)) : 1,
        reason: exclusionText(item.reason),
        disabled_at: exclusionText(item.disabled_at),
      });
    });
  });
  return out;
}

function disableSelection(host) {
  if (!state.grid || !currentTableState()) return;
  const reasonInput = host.$('records-grid-disable-reason');
  const reason = reasonInput ? reasonInput.value.trim() : '';
  const selection = selectionOf(state.grid.value, state.grid.anchor, state.grid.focus);
  const cells = selectionCells(state.grid.value, selection);
  const list = currentExclusions().slice();
  const seen = new Set(list.map(exclusionLookupKey));
  let added = 0;
  let ambiguous = 0;
  cells.forEach((cell) => {
    if (cellAt(state.grid.value.rows[cell.row], cell.col, cell.sub) === '') return;
    const coord = semanticCoordAt(state.grid.value, cell);
    if (!coord) return;
    /* b-883：同名组/指标时用「同名格序号」唯一定位，别再落到首个匹配格。 */
    const ordinal = exclusionOrdinalAt(state.grid.value, cell, coord);
    if (!ordinal) return;
    const item = { ...coord, ordinal };
    /* b-885 follow-up：重复身份定位不到时服务端不会剔除——这里也拒绝新增标记，
       免得「界面标了禁用、分析里却纳入」。 */
    if (!exclusionLocatableCell(state.grid.value, item)) {
      ambiguous += 1;
      return;
    }
    const key = exclusionLookupKey(item);
    if (seen.has(key)) return;
    seen.add(key);
    list.push({
      group: coord.group,
      series: coord.series,
      replicate: coord.replicate,
      ordinal,
      reason,
      disabled_at: new Date().toISOString(),
    });
    added += 1;
  });
  if (!added) {
    setGridStatus(
      host,
      message(
        host,
        ambiguous ? 'records.msg.grid_disable_ambiguous' : 'records.msg.grid_disable_empty',
      ),
      true,
    );
    return;
  }
  setCurrentExclusions(list);
  renderGrid(host);
  markGridDirty(host);
}

function enableSelection(host) {
  if (!state.grid) return;
  const list = currentExclusions();
  if (!list.length) return;
  const selection = selectionOf(state.grid.value, state.grid.anchor, state.grid.focus);
  const cells = selectionCells(state.grid.value, selection);
  const keys = new Set(cells.map((cell) => statsCellKey(cell.row, cell.col, cell.sub)));
  const kept = list.filter((item) => {
    const cell = exclusionCell(state.grid.value, item);
    return !(cell && keys.has(statsCellKey(cell.row, cell.col, cell.sub)));
  });
  if (kept.length === list.length) {
    setGridStatus(host, message(host, 'records.msg.grid_enable_none'), true);
    return;
  }
  setCurrentExclusions(kept);
  renderGrid(host);
  markGridDirty(host);
}

/* ── b-844：一条记录的多张表 ─────────────────────────────────────────
 * 每张表有自己的指标名（series）与网格；设计组仍是记录级共享。state.grid 始终
 * 指向当前表，既有网格函数一行不改。 */

function tableSeriesName(index) {
  const table = state.formTables[index];
  if (!table || !table.grid || !table.grid.value) return '';
  return String(table.grid.value.series || '').trim();
}

function renderTableBar(host) {
  const bar = host.$('records-tables-bar');
  const tabs = host.$('records-tables-tabs');
  const del = host.$('records-table-del');
  if (!bar || !tabs) return;
  /* 工具条常驻（才能「加表」）；只有多张表时才显示表标签，旧单表记录不多出标签。 */
  bar.hidden = false;
  tabs.hidden = state.formTables.length < 2;
  tabs.textContent = '';
  state.formTables.forEach((table, index) => {
    const button = node(
      'button',
      'secondary mini-btn record-table-tab' + (index === state.activeTable ? ' active' : ''),
    );
    button.type = 'button';
    button.setAttribute('role', 'tab');
    button.setAttribute('aria-selected', index === state.activeTable ? 'true' : 'false');
    const series = tableSeriesName(index);
    button.textContent = msg('records.l3096_0', { index: index + 1, series: series ? ` · ${series}` : '' });
    button.addEventListener('click', () => switchFormTable(host, index));
    tabs.appendChild(button);
  });
  if (del) del.disabled = state.formTables.length < 2;
}

function syncTsvText(host) {
  const textarea = host.$('records-form-rows');
  if (!textarea || !state.grid || !state.grid.value) return;
  const headerLine = COLUMNS.map(([, code]) => label(host, code)).join('\t');
  const rowsText = gridToRows(state.grid.value).map((row) =>
    COLUMNS.map(([column]) => {
      const value = row[column];
      return value === undefined || value === null ? '' : String(value);
    }).join('\t'),
  ).join('\n');
  textarea.value = rowsText ? `${headerLine}\n${rowsText}` : `${headerLine}\n`;
  state.grid.tsvDirty = false;
}

function flushTsv(host) {
  if (!state.grid || !state.grid.tsvDirty) return true;
  const textarea = host.$('records-form-rows');
  const parsed = parseRows(host, (textarea && textarea.value) || '');
  if (parsed.error) {
    setGridStatus(host, parsed.error, true);
    return false;
  }
  state.grid.value = gridFromRows(parsed.rows);
  state.grid.tsvDirty = false;
  return true;
}

function switchFormTable(host, index) {
  if (index === state.activeTable || !state.formTables[index]) return;
  if (!flushTsv(host)) return;
  state.activeTable = index;
  state.grid = state.formTables[index].grid;
  renderTableBar(host);
  syncGridControls(host);
  syncTsvText(host);
  renderGrid(host);
  schedulePreprocess(host, true);
}

async function addFormTable(host) {
  if (!state.formTables.length) return;
  if (!flushTsv(host)) return;
  const designInfo = await experimentInfo(host, state.gridExperiment);
  const grid = createGridState(
    gridFromGroups(designInfo.groups, { rows: designInfo.biological }),
  );
  state.formTables.push({ name: '', grid, exclusions: [] });
  state.activeTable = state.formTables.length - 1;
  state.grid = grid;
  renderTableBar(host);
  syncGridControls(host);
  syncTsvText(host);
  renderGrid(host);
  schedulePreprocess(host, true);
}

function deleteFormTable(host) {
  if (state.formTables.length < 2) return;
  if (!flushTsv(host)) return;
  const removed = state.activeTable;
  state.formTables.splice(removed, 1);
  /* 表号按位置连续：删表 N 后，表达式里的表号同步前移（表3.值 → 表2.值），
     属于被删表或引用了被删表的公式整条移除——绝不留下指向错误的表的公式。 */
  const formulaCountBefore = state.formFormulas.length;
  state.formFormulas = retableFormulas(state.formFormulas, removed + 1);
  state.droppedFormulaCount = formulaCountBefore - state.formFormulas.length;
  state.activeTable = Math.max(0, Math.min(removed, state.formTables.length - 1));
  state.grid = state.formTables[state.activeTable].grid;
  renderTableBar(host);
  renderPreprocess(host);
  syncGridControls(host);
  syncTsvText(host);
  renderGrid(host);
  schedulePreprocess(host, true);
}

function setupGrid(host) {
  if (!state.grid) return;
  const unit = host.$('records-grid-unit');
  const series = host.$('records-grid-series');
  const addCol = host.$('records-grid-add-col');
  const delCol = host.$('records-grid-del-col');
  const addRow = host.$('records-grid-add-row');
  const delRow = host.$('records-grid-del-row');
  const importBtn = host.$('records-grid-import');
  const experiment = host.$('records-form-experiment');
  const tsv = host.$('records-form-rows');
  if (experiment) {
    experiment.addEventListener('change', () => changeExperiment(host, experiment.value));
  }
  if (unit) {
    unit.addEventListener('input', () => {
      /* 批量：填了就改写所有行的所有格子单位（逐行单位仍可在行详情里单独改）。 */
      state.grid.value = setAllUnits(state.grid.value, unit.value);
      markGridDirty(host);
      updateGridUnitNote(host);
    });
  }
  if (series) {
    series.addEventListener('input', () => {
      const prev = state.grid.value;
      const next = Object.assign({}, prev, { series: series.value });
      /* b-880：列表形状的语义坐标含整表指标名，改指标名后重定位禁用标记。 */
      setCurrentExclusions(repinExclusions(prev, next, currentExclusions()));
      state.grid.value = next;
      markGridDirty(host);
      renderTableBar(host);
    });
  }
  if (addCol) addCol.addEventListener('click', () => addGridColumnUI(host));
  if (delCol) delCol.addEventListener('click', () => deleteGridColumnUI(host));
  if (addRow) addRow.addEventListener('click', () => addGridRowUI(host));
  if (delRow) delRow.addEventListener('click', () => deleteGridRowUI(host));
  /* b-880：选中格 → 禁用 / 取消禁用（理由取旁边输入框）。 */
  const disableBtn = host.$('records-grid-disable');
  if (disableBtn) disableBtn.addEventListener('click', () => disableSelection(host));
  const enableBtn = host.$('records-grid-enable');
  if (enableBtn) enableBtn.addEventListener('click', () => enableSelection(host));
  /* b-844：加表 / 删表 / 切表。 */
  const tableAdd = host.$('records-table-add');
  if (tableAdd) tableAdd.addEventListener('click', () => addFormTable(host));
  const tableDel = host.$('records-table-del');
  if (tableDel) tableDel.addEventListener('click', () => deleteFormTable(host));
  renderTableBar(host);
  /* b-836：变量 / 公式增行。 */
  const addVar = host.$('records-preprocess-add-var');
  if (addVar) {
    addVar.addEventListener('click', () => {
      state.formVariables.push({ name: '', value: '', unit: '' });
      renderPreprocess(host);
    });
  }
  const addFormula = host.$('records-preprocess-add-formula');
  if (addFormula) {
    addFormula.addEventListener('click', () => {
      state.formFormulas.push({
        name: '',
        expression: '',
        unit: '',
        table: state.activeTable + 1,
      });
      renderPreprocess(host);
    });
  }
  if (importBtn) importBtn.addEventListener('click', () => importTsvIntoGrid(host));
  if (tsv) {
    tsv.addEventListener('input', () => {
      if (state.grid) state.grid.tsvDirty = true;
    });
  }
  const tableHost = host.$('records-grid-table-host');
  if (tableHost) {
    tableHost.addEventListener('click', (event) => onGridClick(host, event));
    tableHost.addEventListener('dblclick', (event) => onGridDblClick(host, event));
    tableHost.addEventListener('keydown', (event) => onGridKeydown(host, event));
    tableHost.addEventListener('paste', (event) => onGridPaste(host, event));
  }
  syncGridControls(host);
  renderGrid(host);
}

function renderGrid(host) {
  const tableHost = host.$('records-grid-table-host');
  if (!tableHost || !state.grid) return;
  const value = normalizeGrid(state.grid.value);
  state.grid.value = value;
  updateGridUnitNote(host);
  tableHost.innerHTML = '';
  const reps = repsOf(value);
  /* b-880：语义禁用标记 → 当前网格位置（形状切换 / 删行后仍指向同一逻辑格）。 */
  const exclusions = currentExclusions();
  const disabledMap = exclusionCellMap(value, exclusions);
  if (!value.rows.length) {
    tableHost.appendChild(node('p', 'hint', message(host, 'records.grid.empty')));
    return;
  }
  const table = node('table', 'record-grid-table');
  const thead = node('thead');
  const headRow = node('tr');
  headRow.appendChild(node('th', 'record-grid-gutter', gridTitleHead(host, value.shape)));
  value.columns.forEach((column, index) => {
    const th = node('th', 'record-grid-col', column.name || label(host, 'records.grid.unnamed'));
    th.dataset.col = index;
    th.colSpan = reps;
    th.title = message(host, 'records.grid.rename_hint');
    headRow.appendChild(th);
  });
  thead.appendChild(headRow);
  if (reps > 1) {
    const subRow = node('tr');
    subRow.appendChild(node('th', 'record-grid-gutter'));
    value.columns.forEach(() => {
      for (let sub = 0; sub < reps; sub += 1) {
        subRow.appendChild(node('th', 'record-grid-sub', `Y${sub + 1}`));
      }
    });
    thead.appendChild(subRow);
  }
  table.appendChild(thead);
  const tbody = node('tbody');
  value.rows.forEach((row, rowIndex) => {
    const tr = node('tr');
    const rowHead = node('td', 'record-grid-rowhead');
    rowHead.dataset.row = rowIndex;
    const opener = node('button', 'record-grid-rowhead-btn', String(rowIndex + 1));
    opener.type = 'button';
    opener.title = label(host, 'records.grid.popover_title');
    opener.addEventListener('click', (event) => {
      event.stopPropagation();
      openRowPopover(host, rowIndex);
    });
    rowHead.appendChild(opener);
    /* b-623：列表的第一列是纯重复序号，不再放行行标题输入框。 */
    if (value.shape !== 'list') {
      const titleInput = node('input', 'record-grid-rowhead-input');
      titleInput.type = 'text';
      titleInput.value = row.title || '';
      titleInput.setAttribute('aria-label', gridTitleHead(host, value.shape));
      titleInput.addEventListener('change', () => {
        const prev = state.grid.value;
        const next = setRowField(prev, rowIndex, 'title', titleInput.value);
        setCurrentExclusions(repinExclusions(prev, next, currentExclusions()));
        state.grid.value = next;
        markGridDirty(host);
      });
      rowHead.appendChild(titleInput);
    }
    tr.appendChild(rowHead);
    value.columns.forEach((_, columnIndex) => {
      for (let sub = 0; sub < reps; sub += 1) {
        const td = node('td', 'record-grid-cell', cellAt(row, columnIndex, sub));
        td.dataset.row = rowIndex;
        td.dataset.col = columnIndex;
        td.dataset.sub = sub;
        td.tabIndex = -1;
        const disabled = disabledMap.get(statsCellKey(rowIndex, columnIndex, sub));
        if (disabled) {
          /* 原始值保留、只做视觉标记（不删数据）；悬停看理由。配色走 .record-grid-cell-disabled token。 */
          td.classList.add('record-grid-cell-disabled');
          td.title = disabled.reason
            ? message(host, 'records.grid.disabled_title_reason', { reason: disabled.reason })
            : label(host, 'records.grid.disabled_title');
        }
        tr.appendChild(td);
      }
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  /* b-877 / b-880：最下面两行现算统计（算术平均 / 样本标准差），随录入即时重算、
     不落盘；被禁用的格子不进排除集（语义坐标换算成 statsCellKey 的 Set）。
     O1：只在列表形状（列 = 组、行 = 重复）渲染——XY / 分组形状同一列是 series
     或时间点，按列聚合会混入不同行 / 因素，不代表组内统计，故不渲染并给说明。 */
  if (value.shape === 'list') {
    const stats = columnStats(value, new Set(disabledMap.keys()));
    const tfoot = node('tfoot');
    [
      ['records.grid.stats_mean', 'mean'],
      ['records.grid.stats_sd', 'sd'],
    ].forEach(([code, field]) => {
      const tr = node('tr', 'record-grid-stats');
      tr.appendChild(node('th', 'record-grid-gutter', label(host, code)));
      stats.forEach((item) => {
        const td = node('td', 'record-grid-gutter', formatStatValue(item[field]));
        if (reps > 1) td.colSpan = reps;
        tr.appendChild(td);
      });
      tfoot.appendChild(tr);
    });
    table.appendChild(tfoot);
    tableHost.appendChild(table);
    /* O2：百分比按底层数值（5% → 0.05）参与统计，界面明确提示。 */
    if (percentColumnReport(value).some((column) => column.numeric > 0)) {
      tableHost.appendChild(node('p', 'hint', message(host, 'records.grid.stats_percent_note')));
    }
    if (exclusions.length) {
      tableHost.appendChild(
        node('p', 'hint', message(host, 'records.grid.disabled_count', { n: exclusions.length })),
      );
      /* b-885：定位不到的禁用标记（典型是重复组名）保存会被丢弃、分析也按未禁用处理；
         提前让用户看见，避免「以为禁用了、其实没有」。 */
      const unlocated = exclusions.length - disabledMap.size;
      if (unlocated > 0) {
        tableHost.appendChild(
          node(
            'p',
            'hint',
            message(host, 'records.grid.disabled_unlocated', { n: unlocated }),
          ),
        );
      }
    }
  } else {
    tableHost.appendChild(table);
    tableHost.appendChild(node('p', 'hint', message(host, 'records.grid.stats_list_only')));
  }
  paintGridSelection(host);
}

function formatStatValue(value) {
  if (value === null || value === undefined || !Number.isFinite(value)) return '';
  return String(Number(value.toFixed(6)));
}

function paintGridSelection(host) {
  const tableHost = host.$('records-grid-table-host');
  if (!tableHost || !state.grid) return;
  const selection = selectionOf(state.grid.value, state.grid.anchor, state.grid.focus);
  const reps = repsOf(state.grid.value);
  tableHost.querySelectorAll('.record-grid-cell').forEach((td) => {
    td.classList.remove('selected', 'active');
    const flat = Number(td.dataset.col) * reps + Number(td.dataset.sub);
    const row = Number(td.dataset.row);
    if (row >= selection.r0 && row <= selection.r1 && flat >= selection.k0 && flat <= selection.k1) {
      td.classList.add('selected');
    }
  });
  const focus = tableHost.querySelector(
    `.record-grid-cell[data-row="${state.grid.focus.row}"]`
    + `[data-col="${state.grid.focus.col}"][data-sub="${state.grid.focus.sub}"]`,
  );
  if (focus) focus.classList.add('active');
}

function focusGridCell(host, cell) {
  const tableHost = host.$('records-grid-table-host');
  if (!tableHost) return;
  const target = tableHost.querySelector(
    `.record-grid-cell[data-row="${cell.row}"][data-col="${cell.col}"][data-sub="${cell.sub}"]`,
  );
  if (target) {
    target.tabIndex = 0;
    target.focus();
  }
}

function setGridFocus(host, cell, extend) {
  state.grid.focus = cell;
  if (!extend) state.grid.anchor = cell;
  paintGridSelection(host);
  focusGridCell(host, cell);
}

function onGridClick(host, event) {
  if (!state.grid) return;
  const rowHead = event.target.closest('.record-grid-rowhead');
  if (rowHead && !event.target.closest('.record-grid-rowhead-input')) {
    /* 点行（行号 / 行首空白）→ 行弹层；点行标题输入框仍按普通输入处理。 */
    openRowPopover(host, Number(rowHead.dataset.row));
    return;
  }
  const cellEl = event.target.closest('.record-grid-cell');
  if (!cellEl) return;
  setGridFocus(host, {
    row: Number(cellEl.dataset.row),
    col: Number(cellEl.dataset.col),
    sub: Number(cellEl.dataset.sub),
  }, Boolean(event.shiftKey));
}

function onGridDblClick(host, event) {
  if (!state.grid) return;
  const columnHead = event.target.closest('.record-grid-col');
  if (columnHead) {
    renameGridColumn(host, Number(columnHead.dataset.col));
    return;
  }
  const cellEl = event.target.closest('.record-grid-cell');
  if (!cellEl) return;
  startGridEdit(host, {
    row: Number(cellEl.dataset.row),
    col: Number(cellEl.dataset.col),
    sub: Number(cellEl.dataset.sub),
  });
}

function startGridEdit(host, cell, initial) {
  if (!state.grid || state.grid.editing) return;
  const tableHost = host.$('records-grid-table-host');
  if (!tableHost) return;
  const target = tableHost.querySelector(
    `.record-grid-cell[data-row="${cell.row}"][data-col="${cell.col}"][data-sub="${cell.sub}"]`,
  );
  if (!target) return;
  const current = initial !== undefined ? initial : cellAt(state.grid.value.rows[cell.row], cell.col, cell.sub);
  /* b-1538：清空文本前冻结单元格宽度，编辑态与显示态列宽一致（长文本格也不回缩）。 */
  target.style.width = `${target.getBoundingClientRect().width}px`;
  target.textContent = '';
  const input = node('input', 'record-grid-input');
  input.type = 'text';
  input.value = current;
  target.appendChild(input);
  state.grid.editing = { cell, input };
  input.focus();
  input.select();
  input.addEventListener('keydown', (event) => onGridEditorKeydown(host, event, cell));
  input.addEventListener('blur', () => {
    if (!state.grid || !state.grid.editing || state.grid.editing.input !== input) return;
    const text = input.value;
    state.grid.editing = null;
    state.grid.value = setCellValue(state.grid.value, cell, text);
    target.textContent = text;
    target.style.width = '';
    paintGridSelection(host);
    markGridDirty(host);
  });
}

function onGridEditorKeydown(host, event, cell) {
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    state.grid.editing = null;
    renderGrid(host);
    setGridFocus(host, cell, false);
    return;
  }
  if (event.key !== 'Enter' && event.key !== 'Tab') return;
  event.preventDefault();
  event.stopPropagation();
  const input = state.grid.editing && state.grid.editing.input;
  const text = input ? input.value : '';
  state.grid.editing = null;
  state.grid.value = setCellValue(state.grid.value, cell, text);
  const nav = navigate(state.grid.value, cell, event.key, {
    shiftKey: event.shiftKey,
    ctrlKey: event.ctrlKey,
  });
  if (nav.addRow) state.grid.value = addGridRow(state.grid.value);
  renderGrid(host);
  setGridFocus(host, nav.cell, event.shiftKey);
}

function onGridKeydown(host, event) {
  if (!state.grid || state.grid.editing) return;
  if (event.target && event.target.closest && event.target.closest('input, textarea, select')) return;
  const cell = state.grid.focus;
  const mods = { shiftKey: event.shiftKey, ctrlKey: event.ctrlKey || event.metaKey };
  const key = event.key;
  if ((event.ctrlKey || event.metaKey) && key.toLowerCase() === 'a') {
    event.preventDefault();
    const selection = selectAll(state.grid.value);
    state.grid.anchor = selection.anchor;
    state.grid.focus = selection.focus;
    paintGridSelection(host);
    focusGridCell(host, selection.focus);
    return;
  }
  if (event.code === 'Space' && event.shiftKey) {
    event.preventDefault();
    const selection = selectRow(state.grid.value, cell.row);
    state.grid.anchor = selection.anchor;
    state.grid.focus = selection.focus;
    paintGridSelection(host);
    focusGridCell(host, selection.focus);
    return;
  }
  if (event.code === 'Space' && (event.ctrlKey || event.metaKey)) {
    event.preventDefault();
    const selection = selectColumn(state.grid.value, cell.col);
    state.grid.anchor = selection.anchor;
    state.grid.focus = selection.focus;
    paintGridSelection(host);
    focusGridCell(host, selection.focus);
    return;
  }
  if (key === 'Delete' || key === 'Backspace') {
    /* Delete 只清当前格 / 选区值，不删行、不碰分析链接。 */
    event.preventDefault();
    const selection = selectionOf(state.grid.value, state.grid.anchor, state.grid.focus);
    state.grid.value = clearSelection(state.grid.value, selection);
    renderGrid(host);
    setGridFocus(host, cell, false);
    markGridDirty(host);
    return;
  }
  if (key === 'Tab' || key === 'Enter' || key.startsWith('Arrow')) {
    event.preventDefault();
    const nav = navigate(state.grid.value, cell, key, mods);
    if (nav.addRow) state.grid.value = addGridRow(state.grid.value);
    if (nav.addRow) renderGrid(host);
    setGridFocus(host, nav.cell, event.shiftKey);
    return;
  }
  if (key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
    /* 打字直接覆盖（toxlib 自定；Prism 未文档化）。 */
    event.preventDefault();
    startGridEdit(host, cell, key);
  }
}

function onGridPaste(host, event) {
  if (!state.grid || state.grid.editing) return;
  const clipboard = event.clipboardData;
  const text = clipboard ? clipboard.getData('text/plain') : '';
  if (!text) return;
  event.preventDefault();
  const block = parseClipboard(text);
  if (!block.length) {
    setGridStatus(host, message(host, 'records.msg.grid_paste_empty'), true);
    return;
  }
  const start = Object.assign({}, state.grid.focus);
  const base = state.grid.value;
  const headerWanted = looksLikeHeader(block, base);
  state.grid.value = applyPaste(base, block, start, { headerRow: false });
  markGridDirty(host);
  renderGrid(host);
  setGridFocus(host, start, false);
  if (!headerWanted) return;
  /* Prism 在 Placement 页显式选「首行作标题」；这里粘贴后问一次，取消就保留为数据。 */
  const withHeader = applyPaste(base, block, start, { headerRow: true });
  const ask = host.askConfirm || ((_text, onOk) => onOk());
  ask(message(host, 'records.grid.paste_header_q'), () => {
    if (!state.grid) return;
    state.grid.value = withHeader;
    renderGrid(host);
    setGridFocus(host, start, false);
    markGridDirty(host);
  });
}

/* b-623：显式加行。行数只在用户点这个按钮（或末行末格按 Enter）时变。 */
function addGridRowUI(host) {
  if (!state.grid) return;
  state.grid.value = addGridRow(state.grid.value);
  const row = state.grid.value.rows.length - 1;
  state.grid.focus = { row, col: 0, sub: 0 };
  state.grid.anchor = { ...state.grid.focus };
  renderGrid(host);
  setGridFocus(host, state.grid.focus, false);
  markGridDirty(host);
}

function addGridColumnUI(host) {
  if (!state.grid) return;
  const count = state.grid.value.columns.length + 1;
  const name = `${label(host, 'records.grid.group_prefix')} ${count}`;
  state.grid.value = addGridColumn(state.grid.value, name);
  renderGrid(host);
  markGridDirty(host);
}

function deleteGridColumnUI(host) {
  if (!state.grid) return;
  const index = state.grid.focus.col;
  const column = state.grid.value.columns[index];
  if (!column) return;
  const count = countColumnValues(state.grid.value, index);
  const ask = host.askConfirm || ((_text, onOk) => onOk());
  ask(message(host, 'records.grid.confirm_del_col', {
    name: column.name || String(index + 1),
    n: count,
  }), () => {
    if (!state.grid) return;
    const prev = state.grid.value;
    const next = deleteGridColumn(state.grid.value, index);
    setCurrentExclusions(remapExclusionsAfterDelete(prev, next, currentExclusions(), { column: index }));
    state.grid.value = next;
    state.grid.focus = { row: 0, col: 0, sub: 0 };
    state.grid.anchor = { ...state.grid.focus };
    renderGrid(host);
    markGridDirty(host);
  });
}

function deleteGridRowUI(host) {
  if (!state.grid) return;
  const index = state.grid.focus.row;
  const count = countRowValues(state.grid.value, index);
  const ask = host.askConfirm || ((_text, onOk) => onOk());
  ask(message(host, 'records.grid.confirm_del_row', { row: index + 1, n: count }), () => {
    if (!state.grid) return;
    const prev = state.grid.value;
    const next = deleteGridRow(state.grid.value, index);
    setCurrentExclusions(remapExclusionsAfterDelete(prev, next, currentExclusions(), { row: index }));
    state.grid.value = next;
    state.grid.focus = { row: 0, col: 0, sub: 0 };
    state.grid.anchor = { ...state.grid.focus };
    renderGrid(host);
    markGridDirty(host);
  });
}

function switchGridShape(host, shape) {
  if (!state.grid) return;
  const result = switchShape(state.grid.value, shape);
  if (result.error) {
    /* b-990：空指标切到需要 series 的形状被拒绝——提示先填指标，而不是「多指标」口径。 */
    const code = result.error === 'empty_series'
      ? 'records.msg.grid_series_required'
      : 'records.msg.grid_switch_failed';
    setGridStatus(host, message(host, code), true);
    renderShapeRadios(host);
    return;
  }
  state.grid.value = result.grid;
  state.grid.focus = { row: 0, col: 0, sub: 0 };
  state.grid.anchor = { ...state.grid.focus };
  syncGridControls(host);
  renderGrid(host);
  markGridDirty(host);
}

function importTsvIntoGrid(host) {
  if (!state.grid) return;
  const textarea = host.$('records-form-rows');
  if (!textarea) return;
  const parsed = parseRows(host, textarea.value);
  if (parsed.error) {
    setGridStatus(host, parsed.error, true);
    return;
  }
  state.grid.value = gridFromRows(parsed.rows);
  state.grid.tsvDirty = false;
  state.grid.focus = { row: 0, col: 0, sub: 0 };
  state.grid.anchor = { ...state.grid.focus };
  syncGridControls(host);
  renderGrid(host);
  setGridStatus(host, message(host, 'records.msg.grid_imported'), false);
}

function renameGridColumn(host, columnIndex) {
  if (!state.grid) return;
  const tableHost = host.$('records-grid-table-host');
  if (!tableHost) return;
  const th = tableHost.querySelector(`.record-grid-col[data-col="${columnIndex}"]`);
  const column = state.grid.value.columns[columnIndex];
  if (!th || !column) return;
  const input = node('input', 'record-grid-col-input');
  input.type = 'text';
  input.value = column.name || '';
  th.textContent = '';
  th.appendChild(input);
  input.focus();
  input.select();
  let done = false;
  const commit = () => {
    if (done) return;
    done = true;
    if (!state.grid) return;
    const columns = state.grid.value.columns.map((item, index) => (
      index === columnIndex ? { name: input.value } : item
    ));
    const prev = state.grid.value;
    const next = Object.assign({}, prev, { columns });
    /* b-880：列名是语义坐标的一部分，改名后把禁用标记重定位到同一格。 */
    setCurrentExclusions(repinExclusions(prev, next, currentExclusions()));
    state.grid.value = next;
    renderGrid(host);
    markGridDirty(host);
  };
  input.addEventListener('blur', commit);
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') {
      event.preventDefault();
      commit();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      done = true;
      renderGrid(host);
    }
  });
}

function closeRowPopover(host) {
  const popover = host.$('records-grid-popover');
  if (state.grid) state.grid.popoverRow = null;
  if (popover) {
    popover.hidden = true;
    popover.innerHTML = '';
  }
}

function popoverField(host, labelCode, value) {
  const field = node('label', 'field');
  field.appendChild(node('span', null, label(host, labelCode)));
  const input = node('input');
  input.type = 'text';
  input.value = value || '';
  field.appendChild(input);
  return { field, input };
}

function openRowPopover(host, rowIndex) {
  const popover = host.$('records-grid-popover');
  if (!popover || !state.grid) return;
  const fields = rowDisplayFields(state.grid.value, rowIndex);
  if (!fields) return;
  state.grid.popoverRow = rowIndex;
  const shape = state.grid.value.shape;
  popover.innerHTML = '';
  popover.hidden = false;
  const head = node('div', 'row record-grid-popover-head');
  head.appendChild(node('strong', null, label(host, 'records.grid.popover_title')));
  const close = node('button', 'secondary mini-btn', label(host, 'records.grid.popover_close'));
  close.type = 'button';
  close.addEventListener('click', () => closeRowPopover(host));
  head.appendChild(close);
  popover.appendChild(head);

  const meta = node('dl', 'meta-list');
  addMeta(
    meta,
    gridTitleHead(host, shape),
    shape === 'list' ? String(fields.repeat) : fields.title,
  );
  addMeta(meta, label(host, 'records.grid.series'), fields.series);
  popover.appendChild(meta);

  /* 单位（b-618）：unit 是逐条长表行的字段。本行所有格子单位一致时给一个
   * 行级输入框；不一致时按格子编辑，并在顶部说明有多少种单位（不静默）。 */
  let rowUnitField = null;
  if (fields.unitMixed) {
    popover.appendChild(node(
      'p',
      'hint record-grid-popover-unit-note',
      message(host, 'records.grid.unit_row_mixed', {
        n: fields.units.length,
        units: fields.units.join(' / '),
      }),
    ));
  } else {
    rowUnitField = popoverField(host, 'records.grid.unit_row', fields.unit);
    rowUnitField.input.classList.add('record-grid-popover-unit');
    popover.appendChild(rowUnitField.field);
  }

  const unitInputs = [];
  if (fields.values.length) {
    const table = node('table', 'record-grid-popover-table');
    const thead = node('thead');
    const headRow = node('tr');
    headRow.appendChild(node('th', null, label(host, 'records.grid.popover_values')));
    headRow.appendChild(node('th', null, label(host, 'records.grid.replicate')));
    headRow.appendChild(node('th', null, label(host, 'records.grid.value')));
    if (fields.unitMixed) {
      headRow.appendChild(node('th', null, label(host, 'records.grid.unit')));
    }
    thead.appendChild(headRow);
    table.appendChild(thead);
    const tbody = node('tbody');
    fields.values.forEach((item) => {
      const tr = node('tr');
      tr.appendChild(node('td', null, item.column));
      tr.appendChild(node('td', null, String(item.sub)));
      tr.appendChild(node('td', null, item.value));
      if (fields.unitMixed) {
        const td = node('td');
        const input = node('input', 'record-grid-popover-cell-unit');
        input.type = 'text';
        input.value = item.unit || '';
        input.dataset.col = item.col;
        input.dataset.sub = item.cellSub;
        td.appendChild(input);
        tr.appendChild(td);
        unitInputs.push({ col: item.col, sub: item.cellSub, input });
      }
      tbody.appendChild(tr);
    });
    table.appendChild(tbody);
    popover.appendChild(table);
  }

  /* b-623：列表第一列是重复序号，没有行标题可编辑；XY/分组才编辑 X / 组。 */
  let titleField = null;
  if (shape !== 'list') {
    titleField = popoverField(host, 'records.grid.popover_title_field', fields.title);
    popover.appendChild(titleField.field);
  }

  const noteField = node('label', 'field');
  noteField.appendChild(node('span', null, label(host, 'records.grid.popover_note')));
  const note = node('textarea', 'record-grid-popover-note');
  note.rows = 2;
  note.value = fields.note || '';
  noteField.appendChild(note);
  popover.appendChild(noteField);

  const save = node('button', 'record-grid-popover-save', label(host, 'records.grid.popover_save'));
  save.type = 'button';
  save.addEventListener('click', () => {
    if (!state.grid) return;
    let next = state.grid.value;
    if (titleField) next = setRowField(next, rowIndex, 'title', titleField.input.value);
    next = setRowField(next, rowIndex, 'note', note.value);
    if (fields.unitMixed) {
      unitInputs.forEach(({ col, sub, input }) => {
        next = setCellUnit(next, rowIndex, col, sub, input.value);
      });
    } else if (rowUnitField) {
      next = setRowUnit(next, rowIndex, rowUnitField.input.value);
    }
    state.grid.value = next;
    renderGrid(host);
    syncGridControls(host);
    markGridDirty(host);
    closeRowPopover(host);
  });
  popover.appendChild(save);

  popover.onkeydown = (event) => {
    if (event.key === 'Escape') {
      event.stopPropagation();
      closeRowPopover(host);
    }
  };
  if (titleField) titleField.input.focus();
}

/* b-585：选照片 → 复制进 assets/records/（服务端校验大小 / 扩展名）→ 记进表单。 */
async function chooseRecordPhoto(host) {
  const app = host.app;
  if (!app.state.project) {
    setFormStatus(host, message(host, 'records.msg.no_project'), true);
    return;
  }
  try {
    /* b-667：手填路径优先（macOS 上原生弹窗可能不可用）。 */
    const manual = ((host.$('records-form-photo-path') || {}).value || '').trim();
    let file = manual;
    if (!file) {
      const body = await app.api(
        '/api/dialog/files',
        app.postOptions({
          filetypes: [
            { label: term('records.l3926_0'), pattern: '*.png *.jpg *.jpeg *.webp *.bmp' },
            { label: term('records.l3927_0'), pattern: '*.*' },
          ],
          initial: app.state.project || undefined,
        }),
      );
      const paths = (body.data && body.data.paths) || [];
      if (!paths.length) return;
      file = paths[0];
    }
    /* b-623：界面上不再有样本字段；照片命名用固定前缀即可。 */
    await addPhotoFromPath(host, file);
    app.showStatus(message(host, 'records.msg.photo_added'), false);
  } catch (err) {
    setFormStatus(
      host,
      message(host, 'records.msg.photo_failed', { message: err.message || '' }),
      true,
    );
  }
}

async function exportRecord(host, recordId) {
  const app = host.app;
  try {
    const url = app.withQuery('/api/records/export', {
      path: app.state.project,
      record_id: recordId,
    });
    await app.downloadFile(url, `${recordId}.xlsx`);
    app.showStatus(message(host, 'records.msg.exported'), false);
  } catch (err) {
    app.handleError(err);
  }
}

export function parseRows(host, raw) {
  const byName = {};
  COLUMNS.forEach(([code, labelCode]) => {
    byName[label(host, labelCode)] = code;
    byName[code] = code;
  });
  const lines = String(raw || '')
    .replace(/\r/g, '')
    .split('\n')
    .filter((line) => line.trim() !== '');
  if (!lines.length) return { error: message(host, 'records.msg.rows_empty') };
  const header = trimTrailing(lines[0].split('\t').map((cell) => cell.trim()));
  const indices = header.map((name) => byName[name] || null);
  const unknown = header.filter((name, index) => !indices[index]);
  if (unknown.length) {
    return {
      error: message(host, 'records.msg.header_unknown', { names: unknown.join(', ') }),
    };
  }
  const required = COLUMNS.slice(0, 3).map(([code]) => code);
  const missing = required.filter((code) => !indices.includes(code));
  if (missing.length) {
    return {
      error: message(host, 'records.msg.header_missing', {
        names: missing.map((code) => byName[code] ? label(host, `records.rows.${code}`) : code).join(', '),
      }),
    };
  }
  const rows = [];
  for (let index = 1; index < lines.length; index += 1) {
    const cells = trimTrailing(lines[index].split('\t').map((cell) => cell.trim()));
    // 行可以比表头短（默认表头 7 列，用户只填前 3 个必填列）——补空，不算列数不符。
    if (cells.length > header.length) {
      return {
        error: message(host, 'records.msg.row_cols', {
          row: index + 1,
          n: cells.length,
          m: header.length,
        }),
      };
    }
    while (cells.length < header.length) cells.push('');
    const row = {};
    indices.forEach((code, cellIndex) => {
      if (code) row[code] = cells[cellIndex];
    });
    // 必填：group / series 必须有值；value 列可空（core 契约允许空值落成 null）。
    const blank = ['group', 'series'].find((code) => !row[code]);
    if (blank) {
      return {
        error: message(host, 'records.msg.row_required', {
          row: index + 1,
          column: label(host, `records.rows.${blank}`),
        }),
      };
    }
    rows.push(row);
  }
  if (!rows.length) return { error: message(host, 'records.msg.rows_empty') };
  return { rows };
}

function setFormStatus(host, textValue, isError) {
  const el = host.$('records-form-status');
  if (!el) return;
  el.textContent = textValue || '';
  el.hidden = !textValue;
  el.className = 'notice' + (isError ? ' error' : '');
}

/* ── b-1452：records 表单草稿写回（只填当前打开表单、不保存）──────────────
 * 校验 / 冲突比较在文件末尾的纯函数（validateDraftApply，不碰 DOM）；这里只做
 * 接线 + 把通过校验的 plan 写入 state / DOM，并在 #records-form-status 给出结果提示。 */

const DRAFT_ERROR_MSG = {
  E_FORM_NOT_OPEN: 'records.msg.draft_form_closed',
  E_FORM_DRAFT_EMPTY: 'records.msg.draft_empty',
  E_RECORD_CHANGED: 'records.msg.draft_record_changed',
  E_CONFLICT: 'records.msg.draft_conflict',
  E_PATCH_INVALID: 'records.msg.draft_invalid',
  E_READ_ONLY_FIELD: 'records.msg.draft_read_only',
  E_KIND_MISMATCH: 'records.msg.draft_kind_mismatch',
  E_APPLY_TIMEOUT: 'records.msg.draft_timeout',
};

function draftFailureMessage(host, result) {
  const code = String((result && result.code) || '');
  const details = (result && result.details) || {};
  const fields = Array.isArray(details.fields) ? details.fields.join('、') : '';
  const field = details.field || fields || '—';
  const labelCode = DRAFT_ERROR_MSG[code] || 'records.msg.draft_failed';
  const vars = {
    fields: fields || field,
    field,
    detail: details.kind || field,
    message: (result && result.message) || code || '',
  };
  return message(host, labelCode, vars);
}

export function applyRecordsDraft(host, detail) {
  const payload = detail || {};
  const current = arguments.length > 2 && arguments[2] ? arguments[2] : state;
  const kindSelect = host.$('records-form-kind');
  const kindOptions = kindSelect
    ? [...kindSelect.options].map((option) => option.value).filter(Boolean)
    : [];
  const draft = current.formOpen
    ? buildRecordsUiState(current).records.draft
    : null;
  const checked = validateDraftApply(
    {
      formOpen: current.formOpen,
      draft,
      kindOptions,
      rnaSeries: RNA_METRICS.map((metric) => metric.series),
    },
    payload,
  );
  const base = {
    window_id: payload.window_id || '',
    command_id: payload.command_id || '',
  };
  if (!checked.ok) {
    setFormStatus(host, draftFailureMessage(host, checked), true);
    return {
      ok: false,
      applied: false,
      ...base,
      code: checked.code,
      message: checked.message,
      details: checked.details || {},
    };
  }
  try {
    applyDraftPlan(host, checked.plan);
  } catch (err) {
    const wrapped = {
      code: 'E_PATCH_INVALID',
      message: err && err.message ? err.message : '草稿写回失败',
      details: {},
    };
    setFormStatus(host, draftFailureMessage(host, wrapped), true);
    return { ok: false, applied: false, ...base, ...wrapped };
  }
  setFormStatus(
    host,
    message(host, 'records.msg.draft_applied', { count: checked.changed.length }),
    false,
  );
  /* 让 ui-inspector 的观察者按既有防抖重报刷新 state（不调用保存、不落盘）。 */
  emitUiEvent('draft.changed', { area: 'records', source: 'draft-apply' });
  return {
    ok: true,
    applied: true,
    ...base,
    editing_id: current.editingId || null,
    changed: checked.changed,
  };
}

function applyDraftPlan(host, plan) {
  if (plan.kind) {
    const kindSelect = host.$('records-form-kind');
    if (kindSelect) kindSelect.value = plan.kind;
    syncKindPanels(host);
  }
  /* b-1675（N2）：purpose 是 objective_text 富文本的派生纯文本；表单只有
     #records-form-objective-text（无 records-form-purpose），两者都写到同一富文本。
     四个富文本字段名用下划线，DOM id 用连字符，也在此映射。 */
  const scalarTargets = {
    purpose: 'records-form-objective-text',
    objective_text: 'records-form-objective-text',
    materials_text: 'records-form-materials-text',
    results_text: 'records-form-results-text',
    analysis_text: 'records-form-analysis-text',
  };
  Object.keys(plan.scalars || {}).forEach((field) => {
    const input = host.$(scalarTargets[field] || `records-form-${field}`);
    if (!input) return;
    let value = plan.scalars[field];
    if (field === 'date' && isIsoDate(value)) value = formatDateDisplay(value);
    setFieldValue(input, value);
  });
  if (plan.tables) {
    plan.tables.forEach((item, index) => {
      const table = state.formTables[index];
      if (!table || !table.grid) return;
      table.grid.value = gridFromRows(item.rows, table.grid.value.shape);
      table.grid.tsvDirty = false;
      table.grid.dirty = false;
      table.exclusions = [];
      if (item.name !== undefined) table.name = item.name;
    });
    state.grid = state.formTables[state.activeTable]
      ? state.formTables[state.activeTable].grid
      : state.grid;
  }
  if (plan.rows) {
    const table = state.formTables[state.activeTable];
    if (!table || !table.grid) throw new Error('当前没有可写回的表');
    table.grid.value = gridFromRows(plan.rows, table.grid.value.shape);
    table.grid.tsvDirty = false;
    table.grid.dirty = false;
    table.exclusions = [];
    state.grid = table.grid;
  }
  if (plan.tables || plan.rows) {
    const grid = state.grid;
    if (grid) {
      grid.focus = { row: 0, col: 0, sub: 0 };
      grid.anchor = { ...grid.focus };
      grid.editing = null;
      grid.popoverRow = null;
    }
    renderTableBar(host);
    syncGridControls(host);
    syncTsvText(host);
    renderGrid(host);
    schedulePreprocess(host, true);
  }
  if (plan.rnaRows) {
    const previous = state.rnaGrid || {};
    state.rnaGrid = {
      source: previous.source || '',
      groups: Array.isArray(previous.groups) ? previous.groups.slice() : [],
      rows: plan.rnaRows,
    };
    renderRnaGrid(host);
  }
  if (plan.variables || plan.formulas) {
    if (plan.variables) state.formVariables = plan.variables;
    if (plan.formulas) state.formFormulas = plan.formulas;
    renderPreprocess(host);
    schedulePreprocess(host, true);
  }
  if (plan.lc50) {
    if (!state.lc50) state.lc50 = createLc50State([]);
    const next = { ...plan.lc50 };
    const currentMode = normalizeEntryMode(state.lc50.entryMode);
    const nextMode = plan.lc50.entryMode ? normalizeEntryMode(plan.lc50.entryMode) : currentMode;
    const columns = ((state.lc50.model && state.lc50.model.columns) || []).slice();
    if (next.model) {
      const outcomeKey = nextMode === 'survival' ? 'nsurvival' : 'ndead';
      const rows = next.model.rows.map((row) => {
        const out = { ntested: Array.isArray(row.ntested) ? row.ntested.slice() : columns.map(() => '') };
        out[outcomeKey] = Array.isArray(row[outcomeKey])
          ? row[outcomeKey].slice()
          : columns.map(() => '');
        return out;
      });
      next.model = { columns, rows };
    } else if (plan.lc50.entryMode && nextMode !== currentMode) {
      next.model = switchEntryMode(state.lc50.model, nextMode);
    }
    if (next.entryMode !== undefined) next.entryMode = nextMode;
    if (next.controls !== undefined) next.controls = normalizeControls(next.controls);
    state.lc50 = { ...state.lc50, ...next };
    renderLc50Panel(host);
  }
}

function gridIssueMessage(host, issue) {
  const code = String((issue && issue.code) || '');
  return message(host, `records.msg.${code}`, issue || {});
}

/* b-623：保存成功后**不关表单**，方便同一实验连续录多条：
 * 清空网格录入内容与目的 / 摘要 / 备注 / 照片；保留所属实验、测量方法、仪器、
 * 日期、操作者、类型、关联引用与单位。 */
function resetFormAfterSave(host) {
  if (!state.grid) return;
  if (state.rnaGrid) {
    state.rnaGrid = Object.assign(emptyRnaGrid(state.rnaGrid.groups), {
      source: state.rnaGrid.source,
    });
  }
  if (state.qpcr) {
    /* 保存后保留实验 / 板 / 口径偏好，只清导入文件与计算结果。 */
    state.qpcr.importPath = '';
    state.qpcr.rawAsset = '';
    state.qpcr.results = null;
    state.qpcr.fromRecord = false;
    state.qpcr.recomputed = false;
    setQpcrStatus(host, '', false);
    renderQpcrPanel(host);
  }
  if (state.antioxidant) {
    const preserved = {
      plates: state.antioxidant.plates,
      library: state.antioxidant.library,
      loadedExp: state.antioxidant.loadedExp,
      loadedLibraryExp: state.antioxidant.loadedLibraryExp,
      proteinRecords: state.antioxidant.proteinRecords,
      proteinLoadedExp: state.antioxidant.proteinLoadedExp,
    };
    state.antioxidant = Object.assign(
      createAntioxState(state.antioxidant.experiment),
      preserved,
    );
    ensureAntioxInitialItem(state.antioxidant);
    renderAntioxPanel(host);
  }
  if (state.lc50) {
    /* b-1109：保存后保留 series 名 / 对数底 / LC 水平偏好，清空宽表格子。 */
    const groupsInfo = state.experimentDesigns.get(
      `${host.app.state.project || ''}\u0000${state.gridExperiment || ''}`,
    );
    state.lc50 = Object.assign({}, state.lc50, {
      model: defaultWideTable((groupsInfo && groupsInfo.groups) || [], {
        rowCount: defaultLc50RowCount(groupsInfo && groupsInfo.biological),
        entryMode: state.lc50.entryMode,
      }),
      controls: [],
      splitSuggestion: false,
      splitCount: null,
      splitNote: '',
    });
    renderLc50Panel(host);
  }
  state.formTables.forEach((table) => {
    const grid = table.grid;
    grid.value = clearGridData(grid.value);
    grid.focus = { row: 0, col: 0, sub: 0 };
    grid.anchor = { ...grid.focus };
    grid.editing = null;
    grid.popoverRow = null;
    grid.tsvDirty = false;
    grid.dirty = false;
    /* b-880：保存后继续录入下一条，禁用标记随数据一起清空。 */
    table.exclusions = [];
  });
  state.activeTable = 0;
  state.grid = state.formTables[0] ? state.formTables[0].grid : state.grid;
  closeRowPopover(host);
  ['records-form-summary', 'records-form-notes'].forEach((id) => {
    const field = host.$(id);
    if (field) field.value = '';
  });
  ['records-form-objective-text', 'records-form-materials-text',
    'records-form-results-text', 'records-form-analysis-text'].forEach((id) => {
    const field = host.$(id);
    if (field) field.innerHTML = '';
  });
  state.formPhotos = [];
  renderPhotoList(host);
  renderTableBar(host);
  syncTsvText(host);
  setFormStatus(host, '', false);
  syncGridControls(host);
  renderGrid(host);
  if (state.rnaGrid) renderRnaGrid(host);
  setGridStatus(host, message(host, 'records.grid.hint'), false);
  focusGridCell(host, state.grid.focus);
}

function openLc50Result(host, analysisId, recordId) {
  const key = resultTabKey('probit', [recordId]);
  const title = resultTabTitle(term('acute.probit', 'LC50分析'), 'probit 输入');
  const tabs = host.shell && Array.isArray(host.shell.tabs) ? host.shell.tabs : [];
  host.activateView('analysis-result', {
    ...resultTabOpenOptions(tabs, key, title),
    analysisId,
  });
}

async function saveForm(host) {
  /* b-1671：返回 {ok, error} 供 GUI「保存并关闭」判定成功与否（校验/请求失败时已写表单状态）。 */
  const fail = (textValue) => {
    setFormStatus(host, textValue, true);
    return { ok: false, error: String(textValue == null ? '' : textValue) };
  };
  const app = host.app;
  const save = host.$('records-form-save');
  const editingId = state.editingId;
  if (!app.state.project) {
    return fail(message(host, 'records.msg.no_project'));
  }
  let rows = null;
  let tablesPayload = null;
  const kindValue = host.$('records-form-kind').value || 'general';
  const isQpcr = kindValue === 'qpcr';
  const isLc50 = kindValue === 'lc50';
  const isAntiox = kindValue === 'antioxidant_enzyme';
  if (isAntiox) {
    if (editingId) {
      if (state.antioxidant && state.antioxidant.recomputed) {
        return fail(message(host, 'records.msg.antioxidant_revise'));
      }
      rows = state.editingRows || [];
    } else {
      const st = state.antioxidant;
      if (!st || !Array.isArray(st.items) || !st.items.length) {
        return fail(message(host, 'records.msg.antioxidant_no_items'));
      }
      const dupName = findDuplicateImportName(st.items);
      if (dupName) {
        return fail(message(host, 'records.msg.antioxidant_name_duplicate') + `（${dupName}）`);
      }
      const incompleteIndex = st.items.findIndex((item) => !item.file || !item.plate);
      if (incompleteIndex >= 0) {
        return fail(message(host, 'records.msg.antioxidant_item_incomplete')
          + `（导入${incompleteIndex + 1}）`);
      }
      const notComputedIndex = st.items.findIndex((item) => !item.computed);
      if (notComputedIndex >= 0) {
        return fail(message(host, 'records.msg.antioxidant_not_computed')
          + `（导入${notComputedIndex + 1}）`);
      }
      rows = [];
    }
  } else if (isQpcr) {
    /* b-638：qPCR 记录由计算结果生成（服务端把 qpcr_results 转长表）；
       不给 rows——两者同时给会被服务端拒绝。 */
    if (!state.qpcr || !state.qpcr.results) {
      return fail(message(host, 'records.msg.qpcr_empty'));
    }
    if (editingId && state.qpcr.recomputed) {
      /* revise 端点只收长表；重算后的新结果请新建一条记录。 */
      return fail(message(host, 'records.msg.qpcr_revise'));
    }
  } else if (kindValue === 'rna') {
    if (!state.rnaGrid) {
      return fail(message(host, 'records.msg.rna_empty'));
    }
    const issues = validateRnaGrid(state.rnaGrid);
    if (issues.length) {
      return fail(gridIssueMessage(host, issues[0]));
    }
    rows = rnaGridToRows(state.rnaGrid);
    if (!rows.length) {
      return fail(message(host, 'records.msg.rna_empty'));
    }
  } else if (isLc50) {
    /* b-1109 / 092252：LC50 记录由两块宽表按 replicate 逐重复展开成 7 列长表
       （同列第 r 行 → replicate=r+1；两侧都空的 (行,剂量) 不出行）；分析按剂量聚合。
       提交后跑 probit 分析。 */
    if (!state.lc50) state.lc50 = createLc50State([]);
    if (!state.lc50.model.columns.length) {
      return fail(msg('acute.l461_0'));
    }
    const issues = validateProbitInput(state.lc50.model, {
      ntestedSeries: state.lc50.ntestedSeries,
      ndeadSeries: state.lc50.ndeadSeries,
      entryMode: state.lc50.entryMode,
    }).concat(validateControls(state.lc50.controls));
    if (issues.length) {
      return fail(issues.map(lc50IssueText).join('；'));
    }
    rows = expandToLongRows(state.lc50.model, {
      ntestedSeries: state.lc50.ntestedSeries,
      ndeadSeries: state.lc50.ndeadSeries,
      entryMode: state.lc50.entryMode,
    });
    if (!rows.length) {
      return fail(msg('acute.l597_0'));
    }
  } else if (state.formTables.length > 1) {
    /* b-844：多张表 → 每张各自校验、各自转长表；payload 只给 tables，不给 rows。 */
    if (!flushTsv(host)) return { ok: false, error: '' };
    const collected = [];
    for (let index = 0; index < state.formTables.length; index += 1) {
      const table = state.formTables[index];
      const issues = validateGrid(table.grid.value);
      if (issues.length) {
        state.activeTable = index;
        state.grid = state.formTables[index].grid;
        syncGridControls(host);
        syncTsvText(host);
        renderGrid(host);
        return fail(gridIssueMessage(host, issues[0]));
      }
      const tableRows = gridToRows(table.grid.value);
      if (!tableRows.length) {
        state.activeTable = index;
        state.grid = state.formTables[index].grid;
        syncGridControls(host);
        syncTsvText(host);
        renderGrid(host);
        return fail(message(host, 'records.msg.rows_empty'));
      }
      collected.push({ name: tableSeriesName(index), rows: tableRows });
    }
    tablesPayload = collected;
  } else if (state.grid && state.grid.tsvDirty) {
    /* 用户改过「高级：批量粘贴」文本框 → 走旧 TSV 路径（既有行为不变）。 */
    const parsed = parseRows(host, host.$('records-form-rows').value);
    if (parsed.error) {
      return fail(parsed.error);
    }
    rows = parsed.rows;
  } else if (state.grid && state.grid.value) {
    const issues = validateGrid(state.grid.value);
    if (issues.length) {
      return fail(gridIssueMessage(host, issues[0]));
    }
    rows = gridToRows(state.grid.value);
    if (!rows.length) {
      return fail(message(host, 'records.msg.rows_empty'));
    }
  } else {
    const parsed = parseRows(host, host.$('records-form-rows').value);
    if (parsed.error) {
      return fail(parsed.error);
    }
    rows = parsed.rows;
  }
  const experiment = host.$('records-form-experiment').value.trim();
  if (!experiment) {
    return fail(message(host, 'records.msg.experiment_required'));
  }
  const lc50Params = isLc50 ? buildProbitParams({
    ntestedSeries: state.lc50.ntestedSeries,
    ndeadSeries: state.lc50.ndeadSeries,
    doseColumn: 'group',
    logBase: state.lc50.logBase,
    level: state.lc50.level,
    figure: true,
  }) : null;
  const notesRaw = host.$('records-form-notes').value.trim();
  const notesValue = kindValue === 'rna' && state.rnaGrid
    ? [msg('records.l4190_0', { source: state.rnaGrid.source || term('records.l4190_90') })].concat(notesRaw ? [notesRaw] : []).join('；')
    : notesRaw;
  const platesValue = selectedRefValues(host, 'records-form-ref-plates');
  if (isAntiox && state.antioxidant && Array.isArray(state.antioxidant.items)) {
    state.antioxidant.items.forEach((item) => {
      if (item.plate && !platesValue.includes(item.plate)) platesValue.push(item.plate);
    });
  }
  if (isQpcr && !editingId && !platesValue.length && state.qpcr.plate) {
    /* 录入时选了板就记进 refs；用户在关联板下拉里的选择优先。 */
    platesValue.push(state.qpcr.plate);
  }
  /* b-1535 attempt-3：日期文本先解析（单日任意非减号分隔 / 减号区间）；
     任一段不合法就报错并阻止保存。 */
  const dateParsed = validateDateField(host);
  if (dateParsed.error) {
    const dateField = host.$('records-form-date');
    if (dateField && typeof dateField.focus === 'function') dateField.focus();
    return fail(dateParsed.message);
  }
  const payload = {
    path: app.state.project,
    experiment,
    kind: kindValue,
    date: dateParsed.date,
    date_end: dateParsed.dateEnd || '',
    /* b-812：观察时点（整数天）；留空即不写该字段。 */
    timepoint: host.$('records-form-timepoint').value === ''
      ? null
      : Number(host.$('records-form-timepoint').value),
    operator: host.$('records-form-operator').value.trim(),
    /* b-1535 attempt-2：页头标题 + 四部分富文本正文（空值服务端不落键）；
       实验目的只有一个富文本输入，purpose 纯文本由正文派生（列表 / 搜索兼容）。 */
    title: host.$('records-form-title').value.trim(),
    purpose: richTextPlain(readRichEditorValue(host.$('records-form-objective-text'))).trim(),
    summary: host.$('records-form-summary').value.trim(),
    objective_text: readRichEditorValue(host.$('records-form-objective-text')),
    materials_text: readRichEditorValue(host.$('records-form-materials-text')),
    results_text: readRichEditorValue(host.$('records-form-results-text')),
    analysis_text: readRichEditorValue(host.$('records-form-analysis-text')),
    notes: notesValue,
    method: host.$('records-form-method').value.trim(),
    instrument: host.$('records-form-instrument').value.trim(),
    photos: state.formPhotos.map((photo) => ({ path: photo.path, sha256: photo.sha256 })),
    refs: {
      plates: platesValue,
      reagents: selectedRefValues(host, 'records-form-ref-reagents'),
      entities: selectedRefValues(host, 'records-form-ref-entities'),
      /* b-769：关联的其他实验记录（结果录入 → 所属记录）。 */
      records: selectedRefValues(host, 'records-form-ref-records'),
      /* 界面已去除此字段；旧记录的值藏在 state 里原样写回，不静默丢。 */
      samples: state.formRefSamples.slice(),
    },
  };
  /* b-1109 attempt-2：LC50 录入参数随 kind=lc50 记录落盘（顶层 lc50 对象）；
     其他 kind 不写该键。 */
  if (isLc50) {
    payload.lc50 = buildLc50RecordPayload({
      logBase: lc50Params.log_base,
      level: lc50Params.level,
      entryMode: state.lc50.entryMode,
      controls: state.lc50.controls,
    });
  }
  /* b-836：变量 / 公式随记录保存（空行丢弃；空数组表示清空）。 */
  const preprocess = preprocessSavePayload();
  payload.variables = preprocess.variables;
  payload.formulas = preprocess.formulas;
  /* b-880：数据禁用标记（记录级 exclusions）。修订时即使已清空也要显式给空数组，
     否则服务端会沿用旧版本的禁用标记、用户撤不掉；新建时空数组不落键。 */
  const exclusionsPayload = collectExclusions();
  if (editingId || exclusionsPayload.length) payload.exclusions = exclusionsPayload;
  if (isQpcr) {
    /* 新增：qpcr_results（服务端转长表）；修订：原长表原样写回。 */
    if (editingId) payload.rows = state.editingRows || [];
    else payload.qpcr_results = state.qpcr.results;
    /* b-752：qPCR 链路把导入时落盘的原始文件相对路径并入 refs.raw；
       别的记录类型没有原始文件，payload 里不出现 raw 键。 */
    if (state.qpcr && state.qpcr.rawAsset) payload.raw = state.qpcr.rawAsset;
  } else if (tablesPayload) {
    /* b-844：多表记录只送 tables（服务端按表号落 data.csv / data.N.csv）。 */
    payload.tables = tablesPayload;
  } else {
    payload.rows = rows;
  }
  if (save) save.disabled = true;
  setFormStatus(host, label(host, 'records.loading'), false);
  try {
    let requestUrl = editingId ? '/api/records/revise' : '/api/records/add';
    let body = editingId ? Object.assign({}, payload, { record_id: editingId }) : payload;
    if (isAntiox && !editingId) {
      requestUrl = '/api/records/import-instrument/commit';
      body = buildAntioxCommitPayload(host, payload);
    }
    const result = await app.api(requestUrl, app.postOptions(body));
    /* b-1092：写成功只发通知；最新状态由 record.query / design.read 服务查询。 */
    emit('records.changed', {
      project: app.state.project,
      record_id: result && result.data ? result.data.record_id : null,
      experiment: body.experiment,
      action: editingId ? 'revise' : 'add',
    });
    const savedId = result && result.data ? result.data.record_id : null;
    state.refMaps = null;
    /* b-1535：保存后当前记录标签切到新 record_id 并刷新为已保存的记录页
       （新建与修订同一页面；修订只增不改，旧版本保留）。 */
    if (savedId) {
      const tab = activeRecordTab(host);
      const oldTabKey = state.tabKey;
      const nextKey = `record:${savedId}`;
      const displayName = recordDisplayName({
        ...payload,
        record_id: savedId,
      }) || savedId;
      if (tab && tab.view === 'records' && tab.key) {
        tab.key = nextKey;
        tab.title = displayName;
        if (oldTabKey && oldTabKey !== nextKey) tabCache.delete(oldTabKey);
        state.tabKey = nextKey;
        if (typeof host.refreshTabs === 'function') host.refreshTabs();
      } else {
        state.tabKey = nextKey;
      }
      if (typeof host.refreshTree === 'function') {
        try { await host.refreshTree(); } catch (err) { /* 树刷新失败不影响保存 */ }
      }
      await openRecordPage(host, savedId);
    } else {
      closeForm(host);
      await loadList(host);
    }
    /* b-1109：LC50 记录保存后立刻跑 probit（logBase / level 取自录入面板），
       结果开新标签页；分析失败不影响记录已落盘。 */
    let analysisData = null;
    let analysisError = '';
    if (isLc50 && savedId) {
      try {
        const run = await app.api('/api/analysis/run', app.postOptions({
          path: app.state.project,
          exp: body.experiment,
          method: 'probit',
          record_ids: [savedId],
          params: lc50Params,
        }));
        analysisData = (run && run.data) || {};
      } catch (err) {
        analysisError = err.message || '';
      }
    }
    if (isLc50 && analysisData && analysisData.analysis_id) {
      openLc50Result(host, analysisData.analysis_id, savedId);
      app.showStatus(msg('acute.l722_0', { analysis_id: analysisData.analysis_id }), false);
    } else if (analysisError) {
      app.showStatus(msg('records.lc50.analysis_failed', { message: analysisError }), true);
    } else if (editingId) {
      app.showStatus(message(host, 'records.msg.revised'), false);
    } else {
      app.showStatus(message(host, 'records.msg.saved'), false);
    }
    return { ok: true, error: '' };
  } catch (err) {
    setFormStatus(
      host,
      message(host, editingId ? 'records.msg.revise_failed' : 'records.msg.save_failed', {
        message: err.message || '',
      }),
      true,
    );
    return { ok: false, error: err && err.message ? err.message : '' };
  } finally {
    if (save) save.disabled = false;
  }
}

/* ── b-1550 / b-1554：抗氧化酶活性面板（多导入）──
 * 每条导入独立选文件 / 板 / 指标 / 参数；计算后显示设计板 + 结果板（每孔酶活性数值）
 * + 孔详情（Ctrl 单击或 Shift 拖动多选看均值/SD）+ 分组结果表。
 * 已存记录默认全部收起、展开懒加载且只读（修订只改文本，重算新建）。
 * 纯逻辑在 antioxidant_entry.mjs；板图/分组表复用 qpcr_analysis.mjs。 */

function createAntioxState(exp) {
  return {
    experiment: exp || '',
    library: [],
    loadedLibraryExp: '',
    plates: [],
    loadedExp: '',
    proteinRecords: [],
    proteinLoadedExp: '',
    items: [],
    nextKey: 1,
    fromRecord: false,
    recomputed: false,
  };
}

function newAntioxItem(st, overrides) {
  const source = overrides || {};
  const item = createImportItem(source);
  item.name = String(source.name || '').trim() || nextImportName(st.items || []);
  item.key = source.key || `ai-${st.nextKey++}`;
  if (!item.plate && !st.fromRecord && (st.plates || []).length && !source.plate) {
    item.plate = st.plates[0].id;
  }
  return item;
}

function ensureAntioxInitialItem(st) {
  if (!st || st.fromRecord) return;
  if (!Array.isArray(st.items)) st.items = [];
  if (!st.items.length) st.items.push(newAntioxItem(st, { collapsed: false }));
}

function detectAssayFromRows(rows) {
  const list = Array.isArray(rows) ? rows : [];
  for (const name of ASSAY_ORDER) {
    if (list.some((row) => String((row && row.series) || '').trim().toUpperCase() === name.toUpperCase())) {
      return name;
    }
  }
  return '';
}

function buildSavedWellInfo(rows, item, isLegacy) {
  const map = {};
  const marker = `导入=${String((item && item.name) || '').trim()}`;
  const scan = (matchName) => {
    (Array.isArray(rows) ? rows : []).forEach((row) => {
      const note = String((row && row.note) || '');
      if (!note.includes('孔位=')) return;
      if (matchName && !note.includes(marker)) return;
      const well = parseWellFromNote(note);
      if (!well) return;
      const entry = map[well] || {
        well,
        group: String(row.group || ''),
        group_type: '',
        replicate: String(row.replicate || ''),
        dilution: null,
        values: {},
      };
      entry.values[String(row.series || '')] = row.value;
      map[well] = entry;
    });
  };
  scan(!isLegacy);
  if (!Object.keys(map).length && !isLegacy) scan(false);
  Object.keys(map).forEach((well) => {
    const entry = map[well];
    const status = ((item && item.wells) || {})[well] || '';
    if (status === 'sc') entry.group_type = 'SC';
    else if (status === 'blank') entry.group_type = '空白';
    else if (status === 'sample') entry.group_type = '样品';
    if (status === 'sc') {
      const sc = ((item && item.standardConcentrations) || {})[entry.group];
      if (sc !== undefined && sc !== '' && Number.isFinite(Number(sc))) {
        entry.dilution = Number(sc);
      }
    }
  });
  return map;
}

function antioxLiveWellInfo(item) {
  const map = {};
  const blocks = (item.parsed && item.parsed.blocks) || [];
  const block = item.block
    ? blocks.find((entry) => entry.name === item.block)
    : (blocks.find((entry) => !entry.empty) || blocks[0]);
  ((block && block.matched) || []).forEach((entry) => {
    if (!entry || !entry.well) return;
    map[entry.well] = {
      well: entry.well,
      group: entry.group,
      group_type: entry.group_type,
      replicate: entry.replicate,
      dilution: entry.dilution,
      values: { ...(entry.values || {}) },
    };
  });
  return map;
}

function antioxStateFromRecord(exp, record, rows) {
  const saved = record && record.antioxidant && typeof record.antioxidant === 'object'
    ? record.antioxidant
    : {};
  const st = createAntioxState(exp);
  st.fromRecord = true;
  st.recomputed = false;
  const refs = (record && record.refs) || {};
  const refRaws = Array.isArray(refs.raw) ? refs.raw : [];
  const refPlates = Array.isArray(refs.plates) ? refs.plates : [];
  const savedImports = Array.isArray(saved.imports) && saved.imports.length
    ? saved.imports
    : null;
  const isLegacy = !savedImports;
  const items = [];
  if (savedImports) {
    savedImports.forEach((imp, index) => {
      const assay = canonicalAssay(imp.assay) || String(imp.assay || '');
      const results = imp.results && typeof imp.results === 'object' ? imp.results : {};
      const impWarnings = Array.isArray(imp.warnings) ? imp.warnings.slice() : [];
      const item = newAntioxItem(st, {
        key: `ai-r-${index + 1}`,
        name: imp.name || `导入${index + 1}`,
        file: imp.file || refRaws[index] || refRaws[0] || '',
        plate: imp.plate || refPlates[0] || '',
        assay,
        block: imp.block || imp.source_block || '',
        params: imp.params || {},
        standardConcentrations: imp.standard_concentrations || {},
        controlGroups: imp.control_groups || {},
        proteinRecordId: imp.protein_record_id || '',
        wells: imp.wells || null,
        wellActivities: imp.well_activities || null,
        qc: imp.qc || null,
        collapsed: true,
      });
      item.savedResults = results;
      item.computed = {
        assay,
        reading_key: imp.reading_key || '',
        block: imp.block || imp.source_block || '',
        params: imp.params || {},
        standard: imp.standard || {},
        controls: {},
        results,
        warnings: impWarnings,
        formula: '',
        protein_record_id: imp.protein_record_id || null,
        wells: imp.wells || null,
        well_activities: imp.well_activities || null,
        control_groups: imp.control_groups || {},
      };
      item.wellInfo = buildSavedWellInfo(rows, item, false);
      items.push(item);
    });
  } else {
    const assay = canonicalAssay(saved.assay) || detectAssayFromRows(rows);
    const resultRows = assay ? extractAssayResults(rows, assay) : [];
    const results = {};
    resultRows.forEach((item) => {
      results[item.group] = { value: item.value, unit: item.unit, warnings: [] };
    });
    const item = newAntioxItem(st, {
      key: 'ai-r-1',
      name: '导入1',
      file: refRaws[0] || '',
      plate: refPlates[0] || '',
      assay,
      block: saved.source_block || '',
      params: saved.params || {},
      standardConcentrations: {},
      controlGroups: {},
      proteinRecordId: saved.protein_record_id || '',
      wells: saved.wells || null,
      wellActivities: saved.well_activities || null,
      collapsed: true,
    });
    item.savedResults = results;
    item.computed = {
      assay,
      reading_key: saved.reading_key || '',
      block: saved.source_block || '',
      params: saved.params || {},
      standard: saved.standard || {},
      controls: saved.controls || {},
      results,
      warnings: Array.isArray(saved.warnings) ? saved.warnings.slice() : [],
      formula: '',
      protein_record_id: saved.protein_record_id || null,
      wells: saved.wells || null,
      well_activities: saved.well_activities || null,
    };
    item.wellInfo = buildSavedWellInfo(rows, item, true);
    items.push(item);
  }
  st.items = items;
  st.nextKey = items.length + 1;
  st.loadedExp = '';
  return st;
}

function applyAntioxLabels(host) {
  const wrap = host.$('records-antiox-wrap');
  if (!wrap) return;
  const title = host.$('records-antiox-title');
  if (title) title.textContent = label(host, 'records.antiox.title');
  const hint = host.$('records-antiox-hint');
  if (hint) hint.textContent = message(host, 'records.antiox.hint');
  const add = host.$('records-antiox-add');
  if (add) add.textContent = label(host, 'records.antiox.add_import');
}

function applyAntioxControlDefaults(item) {
  const roles = controlRolesForAssay(item.assay);
  const blanks = (item.boardGroups || [])
    .filter((group) => String(group.type || '') === '空白')
    .map((group) => group.name)
    .filter(Boolean);
  roles.forEach(({ role }) => {
    if (item.controlGroups[role]) return;
    if (role === 'blank1' || role === 'blank2' || role === 'blank3') {
      const index = Number(role.slice(-1)) - 1;
      if (blanks[index]) item.controlGroups[role] = blanks[index];
    } else if (role === 'blank' && (item.assay === 'GPx' || item.assay === 'CAT')) {
      if (blanks[0]) item.controlGroups.blank = blanks[0];
    }
  });
}

function clearAntioxItemComputed(host, item) {
  if (!item) return;
  item.computed = null;
  item.savedResults = null;
  item.wells = null;
  item.wellActivities = null;
  item.designSvg = null;
  item.statusSvg = null;
  item.statusLegend = [];
  item.boardLoadedFor = '';
  item.selectedWell = '';
  item.selectedWells = [];
}

function resetAntioxItemParsed(item) {
  item.parsed = null;
  item.blocks = [];
  item.block = '';
  item.standardConcentrations = {};
  item.controlGroups = {};
  item.error = '';
  item.status = '';
  clearAntioxItemComputed(null, item);
}

function antioxResultUnit(item) {
  const results = importItemResults(item);
  for (const group of Object.keys(results || {})) {
    const entry = results[group];
    if (entry && entry.unit) return String(entry.unit);
  }
  return ASSAY_UNITS[canonicalAssay(item.assay)] || '';
}

function antioxItemSummaryText(host, item, index) {
  const info = summarizeImportItem(item, index);
  const st = state.antioxidant;
  const plateObj = ((st && st.plates) || []).find((entry) => entry.id === info.plate);
  const parts = [];
  if (info.assay) parts.push(info.assay);
  if (info.plate) parts.push(plateObj ? (plateObj.name || info.plate) : info.plate);
  parts.push(info.computed
    ? `${info.resultCount} 组结果`
    : label(host, 'records.antiox.uncomputed'));
  return `${info.name}：${parts.join(' · ')}`;
}

function antioxItemStatusText(host, item) {
  return item.error || item.status || (item.busy ? label(host, 'records.loading') : '');
}

function updateAntioxItemStatus(itemEl, host, item) {
  if (!itemEl) return;
  const statusEl = itemEl.querySelector('[data-antiox-role="status"]');
  if (!statusEl) return;
  const textValue = antioxItemStatusText(host, item);
  statusEl.textContent = textValue;
  statusEl.hidden = !textValue;
  statusEl.className = 'edit-status' + (item.error ? ' error' : '');
}

function updateAntioxItemSummary(host, itemEl, item, index) {
  if (!itemEl) return;
  const summary = itemEl.querySelector('[data-antiox-role="summary"]');
  if (summary) summary.textContent = antioxItemSummaryText(host, item, index);
}

function antioxItemFromEl(itemEl) {
  const st = state.antioxidant;
  if (!st || !itemEl) return null;
  const key = itemEl.dataset.antioxKey || '';
  let item = st.items.find((entry) => entry.key === key);
  if (!item) {
    const index = Number(itemEl.dataset.antioxItem);
    item = Number.isFinite(index) ? st.items[index] : null;
  }
  return item;
}

function renderAntioxStandards(host, box, item, readOnly) {
  box.innerHTML = '';
  const groups = collectStandardGroups(item.parsed, item.block);
  if (!groups.length) {
    const std = (item.computed && item.computed.standard) || {};
    const concs = Array.isArray(std.concentrations) ? std.concentrations : [];
    if (concs.length) {
      const row = node('div', 'row');
      concs.forEach((conc, index) => {
        const field = node('div', 'field');
        field.appendChild(node('label', null, `SC ${index + 1}`));
        const input = node('input');
        input.type = 'text';
        input.value = String(conc);
        input.disabled = true;
        input.dataset.antioxStd = `SC-${index + 1}`;
        field.appendChild(input);
        row.appendChild(field);
      });
      box.appendChild(row);
      return;
    }
    box.appendChild(node('p', 'hint', label(host, 'records.antiox.std_group')));
    return;
  }
  const row = node('div', 'row');
  groups.forEach((group) => {
    const field = node('div', 'field');
    field.appendChild(node('label', null, group.group));
    const input = node('input');
    input.type = 'text';
    input.inputMode = 'decimal';
    input.dataset.antioxStd = group.group;
    const explicit = item.standardConcentrations[group.group];
    input.value = explicit !== undefined
      ? String(explicit)
      : (group.dilution === null || group.dilution === undefined ? '' : String(group.dilution));
    input.disabled = readOnly || item.busy;
    input.setAttribute('aria-label', `${group.group} ${label(host, 'records.antiox.std_conc')}`);
    field.appendChild(input);
    field.appendChild(node('p', 'hint', label(host, 'records.antiox.std_conc')));
    row.appendChild(field);
  });
  box.appendChild(row);
}

function renderAntioxControls(host, box, item, readOnly) {
  box.innerHTML = '';
  const roles = controlRolesForAssay(item.assay);
  if (!roles.length) {
    box.appendChild(node('p', 'hint', label(host, 'records.antiox.controls')));
    return;
  }
  const groups = item.boardGroups || [];
  roles.forEach(({ role, optional }) => {
    const field = node('div', 'field');
    field.appendChild(node('label', null, label(host, `records.antiox.role.${role}`, role)));
    const select = node('select');
    select.dataset.antioxControl = role;
    const placeholder = node('option');
    placeholder.value = '';
    placeholder.textContent = optional
      ? label(host, 'records.antiox.role_none')
      : label(host, `records.antiox.role.${role}`, role);
    select.appendChild(placeholder);
    groups.forEach((group) => {
      const option = node('option');
      option.value = group.name || group.id;
      option.textContent = `${group.name || group.id}${group.type ? `（${group.type}）` : ''}`;
      if ((item.controlGroups[role] || '') === option.value) option.selected = true;
      select.appendChild(option);
    });
    select.disabled = readOnly || item.busy;
    field.appendChild(select);
    field.appendChild(node('p', 'hint', label(host, `records.antiox.role.${role}`, role)));
    box.appendChild(field);
  });
}

function renderAntioxParams(host, box, item, readOnly) {
  box.innerHTML = '';
  const fields = paramFieldsForAssay(item.assay);
  const defaults = paramDefaultsForAssay(item.assay);
  const current = item.params || {};
  fields.forEach((field) => {
    const wrap = node('div', 'field');
    wrap.dataset.antioxParamField = field.key;
    wrap.appendChild(node('label', null, label(host, field.labelCode)));
    const input = node('input');
    input.type = 'text';
    input.inputMode = 'decimal';
    input.dataset.antioxParam = field.key;
    if (Object.prototype.hasOwnProperty.call(current, field.key)) {
      input.value = String(current[field.key]);
    } else if (Object.prototype.hasOwnProperty.call(defaults, field.key)) {
      input.value = String(defaults[field.key]);
    } else {
      input.value = '';
      input.placeholder = field.key === 'b'
        ? label(host, 'records.antiox.param.b')
        : label(host, 'records.antiox.param.k');
    }
    input.disabled = readOnly || item.busy;
    input.setAttribute('aria-label', label(host, field.labelCode));
    wrap.appendChild(input);
    if (field.unit) wrap.appendChild(node('span', 'unit', field.unit));
    wrap.appendChild(node('p', 'hint', label(host, field.labelCode)));
    box.appendChild(wrap);
  });
}

function renderAntioxProtein(host, section, select, item, st, readOnly) {
  const visible = Boolean(item.assay && item.assay !== 'BCA');
  if (section) section.hidden = !visible;
  if (!select) return;
  select.innerHTML = '';
  const autoOption = node('option');
  autoOption.value = '';
  autoOption.textContent = label(host, 'records.antiox.protein');
  select.appendChild(autoOption);
  const records = (st.proteinRecords || []).slice();
  if (item.proteinRecordId && !records.some((entry) => entry.record_id === item.proteinRecordId)) {
    records.unshift({ record_id: item.proteinRecordId, text: item.proteinRecordId });
  }
  records.forEach((entry) => {
    const option = node('option');
    option.value = entry.record_id;
    option.textContent = entry.text || entry.record_id;
    if (entry.record_id === item.proteinRecordId) option.selected = true;
    select.appendChild(option);
  });
  select.value = item.proteinRecordId || '';
  select.disabled = readOnly || item.busy;
}

function renderAntioxQc(host, box, item) {
  box.innerHTML = '';
  const parsed = item.parsed;
  if (parsed) {
    const blocks = parsed.blocks || [];
    const { fileOnly, missing } = partitionQc(blocks);
    if (fileOnly.length) {
      box.appendChild(node('p', 'hint', `${label(host, 'records.antiox.qc')}：${formatQc(fileOnly).join(', ')}`));
    }
    if (missing.length) {
      box.appendChild(node('p', 'hint', `${label(host, 'records.antiox.qc')}：${formatQc(missing).join(', ')}`));
    }
    (parsed.warnings || []).forEach((text) => box.appendChild(node('p', 'hint', String(text))));
  }
  const qc = item.qc || (item.computed && item.computed.qc);
  if (qc && (qc.unmatched || qc.unmapped || qc.missing_in_result)) {
    const parts = [];
    if ((qc.unmatched || []).length) parts.push(`未对应 ${(qc.unmatched || []).join(',')}`);
    if ((qc.unmapped || []).length) parts.push(`未分组 ${(qc.unmapped || []).join(',')}`);
    if ((qc.missing_in_result || []).length) parts.push(`缺孔 ${(qc.missing_in_result || []).join(',')}`);
    if (parts.length) box.appendChild(node('p', 'hint', `${label(host, 'records.antiox.qc')}：${parts.join('；')}`));
  }
}

function renderAntioxLegend(host, box, legendItems) {
  if (!box) return;
  box.innerHTML = '';
  (legendItems || []).forEach((item) => {
    const row = node('span', 'qpcr-legend-item');
    const swatch = node('span', 'qpcr-swatch');
    swatch.style.background = item.color || '#b8c2cc';
    row.appendChild(swatch);
    row.appendChild(document.createTextNode(item.label || ''));
    box.appendChild(row);
  });
}

function renderAntioxWellDetailForBox(host, box, item) {
  if (!box) return;
  const computed = item.computed || {};
  const results = importItemResults(item);
  const wells = computed.wells || item.wells || {};
  const activities = computed.well_activities || item.wellActivities || {};
  const infoMap = item.wellInfo || {};
  const unit = antioxResultUnit(item);
  const selected = Array.isArray(item.selectedWells) && item.selectedWells.length
    ? item.selectedWells
    : (item.selectedWell ? [item.selectedWell] : []);
  const sections = [];
  if (!selected.length) {
    renderMetaSections({
      box,
      title: label(host, 'records.antiox.well_detail'),
      sections: [{
        rows: [[label(host, 'records.antiox.well_detail_empty'), label(host, 'records.antiox.well_detail')]],
      }],
    });
    return;
  }
  const statusText = (status) => ({
    sample: '样品',
    sc: 'SC',
    blank: '空白',
    unmatched: '未对应',
    unmapped: '未分组',
    missing: '缺孔',
  }[status] || status || '—');
  if (selected.length === 1) {
    const well = selected[0];
    const info = infoMap[well] || {};
    const status = wells[well] || '';
    const odRows = Object.keys(info.values || {}).map(
      (series) => `${series} = ${Number(info.values[series]).toFixed(4)}`,
    );
    const value = activities[well];
    sections.push({
      title: well,
      rows: [
        [label(host, 'records.antiox.well_group'), info.group || '—'],
        [label(host, 'records.antiox.well_type'), info.group_type || statusText(status)],
        [label(host, 'records.antiox.well_replicate'), info.replicate || '—'],
        [label(host, 'records.antiox.well_dilution'), info.dilution === null || info.dilution === undefined ? '—' : String(info.dilution)],
        [label(host, 'records.antiox.well_od'), odRows.length ? odRows.join('；') : '—'],
        [label(host, 'records.antiox.well_activity'), value === undefined || value === null ? '—' : `${qpcrNumText(value, 6)}${unit ? ` ${unit}` : ''}`],
        [label(host, 'records.antiox.well_status'), statusText(status)],
      ],
    });
  }
  const values = selected
    .map((well) => activities[well])
    .filter((value) => typeof value === 'number' && Number.isFinite(value));
  let mean = NaN;
  let sd = NaN;
  if (values.length) {
    mean = values.reduce((sum, value) => sum + value, 0) / values.length;
    if (values.length > 1) {
      sd = Math.sqrt(values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (values.length - 1));
    } else {
      sd = 0;
    }
  }
  sections.push({
    title: label(host, 'records.antiox.selection_count'),
    rows: [
      [label(host, 'records.antiox.selection_count'), String(selected.length)],
      [label(host, 'records.antiox.well_activity'), selected.join('、')],
      [label(host, 'records.antiox.stats_mean'), Number.isFinite(mean) ? `${qpcrNumText(mean, 6)}${unit ? ` ${unit}` : ''}` : '—'],
      [label(host, 'records.antiox.stats_sd'), Number.isFinite(sd) ? `${qpcrNumText(sd, 6)}${unit ? ` ${unit}` : ''}` : '—'],
    ],
  });
  if (selected.length > 1) {
    sections.push({
      title: label(host, 'records.antiox.well_activity'),
      rows: selected.map((well) => {
        const value = activities[well];
        return [well, value === undefined || value === null ? '—' : `${qpcrNumText(value, 6)}${unit ? ` ${unit}` : ''}`];
      }),
    });
  }
  renderMetaSections({
    box,
    title: label(host, 'records.antiox.well_detail'),
    sections,
  });
}

function renderAntioxWellDetail(host, item) {
  const st = state.antioxidant;
  if (!st) return;
  const index = st.items.indexOf(item);
  if (index < 0) return;
  const wrap = host.$('records-antiox-wrap');
  const section = wrap ? wrap.querySelector(`[data-antiox-item="${index}"]`) : null;
  const box = section ? section.querySelector('[data-antiox-role="well-detail"]') : null;
  if (box) renderAntioxWellDetailForBox(host, box, item);
}

function applyAntioxSelection(host, item) {
  const st = state.antioxidant;
  if (!st) return;
  const index = st.items.indexOf(item);
  if (index < 0) return;
  const wrap = host.$('records-antiox-wrap');
  const section = wrap ? wrap.querySelector(`[data-antiox-item="${index}"]`) : null;
  if (!section) return;
  const hosts = Array.from(section.querySelectorAll('[data-antiox-board]'));
  if (!hosts.length) return;
  applyQpcrSelection({
    containers: hosts,
    selectedWell: item.selectedWell,
    selectedWells: Array.isArray(item.selectedWells) ? item.selectedWells : [],
    root: document,
  });
}

function selectAntioxWell(host, item, well, multi) {
  if (!well) return;
  if (multi) {
    const list = Array.isArray(item.selectedWells) ? item.selectedWells.slice() : [];
    const pos = list.indexOf(well);
    if (pos >= 0) {
      list.splice(pos, 1);
      item.selectedWell = list[list.length - 1] || '';
    } else {
      list.push(well);
      item.selectedWell = well;
    }
    item.selectedWells = list;
  } else {
    item.selectedWells = [well];
    item.selectedWell = well;
  }
  applyAntioxSelection(host, item);
  renderAntioxWellDetail(host, item);
}

function renderAntioxItemAnalysis(host, section, item, st, readOnly) {
  const analysis = node('div', 'field');
  analysis.dataset.antioxRole = 'analysis';
  const results = importItemResults(item);
  const computed = item.computed || {};
  const hasComputed = Boolean(item.computed || item.savedResults);
  analysis.hidden = !hasComputed;
  if (!hasComputed) {
    section.appendChild(analysis);
    return;
  }
  const wells = computed.wells || item.wells || null;
  const hasWells = Boolean(wells && Object.keys(wells).length);
  const layout = node('div', 'qpcr-layout');
  const stack = node('div', 'qpcr-board-stack');
  const designWrap = node('div', 'qpcr-board-wrap');
  designWrap.appendChild(node('h3', null, label(host, 'records.antiox.design_board')));
  const designBoard = node('div', 'board-svg qpcr-board');
  designBoard.dataset.antioxRole = 'design-board';
  designBoard.dataset.antioxBoard = 'design';
  designWrap.appendChild(designBoard);
  stack.appendChild(designWrap);
  const statusWrap = node('div', 'qpcr-board-wrap');
  statusWrap.dataset.antioxRole = 'status-wrap';
  statusWrap.hidden = !hasWells;
  statusWrap.appendChild(node('h3', null, label(host, 'records.antiox.status_board')));
  const statusBoard = node('div', 'board-svg qpcr-board');
  statusBoard.dataset.antioxRole = 'status-board';
  statusBoard.dataset.antioxBoard = 'status';
  statusWrap.appendChild(statusBoard);
  const legend = node('div', 'qpcr-legend');
  legend.dataset.antioxRole = 'status-legend';
  statusWrap.appendChild(legend);
  stack.appendChild(statusWrap);
  layout.appendChild(stack);
  const detail = node('aside', 'entity-detail qpcr-well-detail');
  detail.dataset.antioxRole = 'well-detail';
  layout.appendChild(detail);
  analysis.appendChild(layout);
  if (item.designSvg) designBoard.innerHTML = item.designSvg;
  if (item.statusSvg) statusBoard.innerHTML = item.statusSvg;
  renderAntioxLegend(host, legend, item.statusLegend);

  const table = node('table', 'data-table');
  table.dataset.antioxRole = 'groups-table';
  table.hidden = true;
  table.appendChild(node('thead'));
  const tbody = node('tbody');
  tbody.dataset.antioxRole = 'groups-body';
  table.appendChild(tbody);
  analysis.appendChild(table);
  const empty = node('p', 'empty-state');
  empty.dataset.antioxRole = 'groups-empty';
  empty.textContent = message(host, 'records.antiox.empty');
  empty.hidden = true;
  analysis.appendChild(empty);
  const groupLabels = Object.keys(results || {});
  const computedWarnings = formatWarnings(computed.warnings);
  const groupRows = groupLabels.map((group) => {
    const entry = (results || {})[group] || {};
    const warnings = Array.isArray(entry.warnings) && entry.warnings.length
      ? entry.warnings.join('；')
      : (computedWarnings.length ? computedWarnings.join('；') : '—');
    return [
      group,
      entry.value === null || entry.value === undefined ? '—' : String(entry.value),
      entry.unit || '',
      warnings,
    ];
  });
  renderQpcrGroupsTable({
    body: tbody,
    table,
    empty,
    results: null,
    num: qpcrNumText,
    headers: [
      label(host, 'records.antiox.result_group'),
      label(host, 'records.antiox.result_value'),
      label(host, 'records.antiox.result_unit'),
      label(host, 'records.antiox.warnings'),
    ],
    rows: groupRows,
    root: document,
  });

  const std = computed.standard || {};
  if (std.slope !== undefined && std.intercept !== undefined) {
    const fit = node(
      'p',
      'hint',
      `${label(host, 'records.antiox.fit')}：${qpcrNumText(std.slope, 6)} / ${qpcrNumText(std.intercept, 6)} / R² ${qpcrNumText(std.r_squared, 6)}`,
    );
    fit.dataset.antioxRole = 'fit';
    analysis.appendChild(fit);
  }
  const formulaText = String((item.computed && item.computed.formula) || item.formula || '');
  if (formulaText) {
    const formula = node('p', 'hint', formulaText);
    formula.dataset.antioxRole = 'formula';
    analysis.appendChild(formula);
  }
  const warnings = [];
  computedWarnings.forEach((text) => warnings.push(text));
  groupLabels.forEach((group) => {
    const entry = (results || {})[group] || {};
    formatWarnings(entry.warnings).forEach((text) => warnings.push(`${group}: ${text}`));
  });
  const unique = Array.from(new Set(warnings));
  if (unique.length) {
    const warnBox = node('div');
    warnBox.dataset.antioxRole = 'warnings';
    unique.forEach((text) => warnBox.appendChild(node('p', 'field-error', text)));
    analysis.appendChild(warnBox);
  }
  section.appendChild(analysis);
  renderAntioxWellDetailForBox(host, detail, item);
}

function renderAntioxItemBody(host, body, item, index, st) {
  const readOnly = Boolean(st.fromRecord);
  body.innerHTML = '';
  // 名称
  const nameField = node('div', 'field');
  nameField.appendChild(node('label', null, label(host, 'records.antiox.item_name')));
  const nameInput = node('input');
  nameInput.type = 'text';
  nameInput.dataset.antioxRole = 'name';
  nameInput.value = item.name || `导入${index + 1}`;
  nameInput.disabled = readOnly || item.busy;
  nameInput.setAttribute('aria-label', label(host, 'records.antiox.item_name'));
  nameField.appendChild(nameInput);
  nameField.appendChild(node('p', 'hint', label(host, 'records.antiox.item_name')));
  body.appendChild(nameField);
  // 文件 / 浏览 / 素材库
  const fileField = node('div', 'field');
  fileField.appendChild(node('label', null, label(host, 'records.antiox.file')));
  const fileRow = node('div', 'row');
  const fileInput = node('input');
  fileInput.type = 'text';
  fileInput.spellcheck = false;
  fileInput.dataset.antioxRole = 'file';
  fileInput.value = item.file || '';
  fileInput.disabled = readOnly || item.busy;
  fileRow.appendChild(fileInput);
  const browseBtn = node('button', 'secondary mini-btn', label(host, 'records.antiox.browse'));
  browseBtn.type = 'button';
  browseBtn.dataset.antioxRole = 'browse';
  browseBtn.disabled = readOnly || item.busy;
  fileRow.appendChild(browseBtn);
  const previewBtn = node('button', null, label(host, 'records.antiox.preview'));
  previewBtn.type = 'button';
  previewBtn.dataset.antioxRole = 'preview';
  previewBtn.disabled = readOnly || item.busy || !item.file;
  fileRow.appendChild(previewBtn);
  fileField.appendChild(fileRow);
  fileField.appendChild(node('p', 'hint', message(host, 'records.antiox.file')));
  body.appendChild(fileField);
  const libraryField = node('div', 'field');
  libraryField.appendChild(node('label', null, label(host, 'records.antiox.library')));
  const library = node('select');
  library.dataset.antioxRole = 'library';
  const pick = node('option');
  pick.value = '';
  pick.textContent = label(host, 'records.antiox.library_pick');
  library.appendChild(pick);
  (st.library || []).forEach((entry) => {
    const option = node('option');
    option.value = entry.path;
    option.textContent = entry.display_name || entry.alias || entry.name || entry.path;
    if (entry.path === item.file) option.selected = true;
    library.appendChild(option);
  });
  library.value = (st.library || []).some((entry) => entry.path === item.file) ? item.file : '';
  library.disabled = readOnly || item.busy || !(st.library || []).length;
  libraryField.appendChild(library);
  libraryField.appendChild(node('p', 'hint', message(host, 'records.antiox.library_pick')));
  body.appendChild(libraryField);
  // 板 / 指标
  const row = node('div', 'row');
  const plateField = node('div', 'field');
  plateField.appendChild(node('label', null, label(host, 'records.antiox.plate')));
  const plate = node('select');
  plate.dataset.antioxRole = 'plate';
  if (!(st.plates || []).length) {
    const emptyOption = node('option');
    emptyOption.value = '';
    emptyOption.textContent = label(host, 'records.antiox.no_plate');
    plate.appendChild(emptyOption);
  } else {
    st.plates.forEach((entry) => {
      const option = node('option');
      option.value = entry.id;
      option.textContent = entry.text || entry.id;
      if (entry.id === item.plate) option.selected = true;
      plate.appendChild(option);
    });
  }
  plate.value = item.plate || '';
  plate.disabled = readOnly || item.busy || !(st.plates || []).length;
  plateField.appendChild(plate);
  plateField.appendChild(node('p', 'hint', message(host, 'records.antiox.plate')));
  row.appendChild(plateField);
  const assayField = node('div', 'field');
  assayField.appendChild(node('label', null, label(host, 'records.antiox.assay')));
  const assay = node('select');
  assay.dataset.antioxRole = 'assay';
  const assayPlaceholder = node('option');
  assayPlaceholder.value = '';
  assayPlaceholder.textContent = label(host, 'records.antiox.assay');
  assay.appendChild(assayPlaceholder);
  ASSAY_ORDER.forEach((name) => {
    const option = node('option');
    option.value = name;
    option.textContent = name;
    assay.appendChild(option);
  });
  assay.value = item.assay || '';
  assay.disabled = readOnly || item.busy;
  assayField.appendChild(assay);
  assayField.appendChild(node('p', 'hint', message(host, 'records.antiox.assay')));
  row.appendChild(assayField);
  body.appendChild(row);
  // 状态 + QC
  const statusEl = node('p', 'edit-status');
  statusEl.dataset.antioxRole = 'status';
  statusEl.setAttribute('role', 'status');
  const statusText = antioxItemStatusText(host, item);
  statusEl.textContent = statusText;
  statusEl.hidden = !statusText;
  if (item.error) statusEl.classList.add('error');
  body.appendChild(statusEl);
  const qc = node('div');
  qc.dataset.antioxRole = 'qc';
  renderAntioxQc(host, qc, item);
  body.appendChild(qc);
  // 标准曲线
  const standardsField = node('div', 'field');
  standardsField.appendChild(node('h4', null, label(host, 'records.antiox.standards')));
  const standards = node('div');
  standards.dataset.antioxRole = 'standards';
  renderAntioxStandards(host, standards, item, readOnly);
  standardsField.appendChild(standards);
  body.appendChild(standardsField);
  // 空白对照（只从板上组选）
  const controlsField = node('div', 'field');
  controlsField.appendChild(node('h4', null, label(host, 'records.antiox.controls')));
  const controls = node('div');
  controls.dataset.antioxRole = 'controls';
  renderAntioxControls(host, controls, item, readOnly);
  controlsField.appendChild(controls);
  body.appendChild(controlsField);
  // 计算参数
  const paramsField = node('div', 'field');
  paramsField.appendChild(node('h4', null, label(host, 'records.antiox.params')));
  const params = node('div', 'qpcr-form-grid');
  params.dataset.antioxRole = 'params';
  renderAntioxParams(host, params, item, readOnly);
  paramsField.appendChild(params);
  body.appendChild(paramsField);
  // 蛋白来源（非 BCA）
  const proteinField = node('div', 'field');
  proteinField.dataset.antioxRole = 'protein-section';
  proteinField.appendChild(node('label', null, label(host, 'records.antiox.protein')));
  const protein = node('select');
  protein.dataset.antioxRole = 'protein';
  proteinField.appendChild(protein);
  proteinField.appendChild(node('p', 'hint', message(host, 'records.antiox.protein')));
  renderAntioxProtein(host, proteinField, protein, item, st, readOnly);
  body.appendChild(proteinField);
  // 计算按钮
  const computeRow = node('div', 'row');
  const compute = node('button', 'secondary', label(host, 'records.antiox.compute'));
  compute.type = 'button';
  compute.dataset.antioxRole = 'compute';
  compute.disabled = readOnly || item.busy || !item.file || !item.plate;
  computeRow.appendChild(compute);
  body.appendChild(computeRow);
  // 分析区（两板 + 孔详情 + 分组结果）
  renderAntioxItemAnalysis(host, body, item, st, readOnly);
}

function renderAntioxItem(host, item, index, st) {
  const section = node('section', 'antiox-item');
  section.dataset.antioxItem = String(index);
  section.dataset.antioxKey = item.key || '';
  if (item.collapsed) section.classList.add('is-collapsed');
  const head = node('header', 'antiox-item-head');
  const toggle = node('button', 'secondary mini-btn', item.collapsed ? '▸' : '▾');
  toggle.type = 'button';
  toggle.dataset.antioxRole = 'toggle';
  toggle.setAttribute('aria-expanded', item.collapsed ? 'false' : 'true');
  toggle.setAttribute('aria-label', label(host, item.collapsed ? 'records.antiox.expand' : 'records.antiox.collapse'));
  head.appendChild(toggle);
  const summary = node('span', 'antiox-item-summary', antioxItemSummaryText(host, item, index));
  summary.dataset.antioxRole = 'summary';
  head.appendChild(summary);
  const readOnly = Boolean(st.fromRecord);
  const up = node('button', 'secondary mini-btn', '↑');
  up.type = 'button';
  up.dataset.antioxRole = 'up';
  up.title = label(host, 'records.antiox.move_up');
  up.setAttribute('aria-label', label(host, 'records.antiox.move_up'));
  up.disabled = readOnly || index === 0;
  head.appendChild(up);
  const down = node('button', 'secondary mini-btn', '↓');
  down.type = 'button';
  down.dataset.antioxRole = 'down';
  down.title = label(host, 'records.antiox.move_down');
  down.setAttribute('aria-label', label(host, 'records.antiox.move_down'));
  down.disabled = readOnly || index === st.items.length - 1;
  head.appendChild(down);
  const remove = node('button', 'secondary mini-btn', label(host, 'records.antiox.remove'));
  remove.type = 'button';
  remove.dataset.antioxRole = 'remove';
  remove.disabled = readOnly || item.busy;
  head.appendChild(remove);
  section.appendChild(head);
  const body = node('div', 'antiox-item-body');
  body.dataset.antioxRole = 'body';
  body.hidden = Boolean(item.collapsed);
  if (!item.collapsed) renderAntioxItemBody(host, body, item, index, st);
  section.appendChild(body);
  return section;
}

function renderAntioxList(host) {
  const st = state.antioxidant;
  const wrap = host.$('records-antiox-wrap');
  if (!wrap || !st) return;
  const title = host.$('records-antiox-title');
  if (title) title.textContent = label(host, 'records.antiox.title');
  const hint = host.$('records-antiox-hint');
  if (hint) hint.textContent = message(host, 'records.antiox.hint');
  const add = host.$('records-antiox-add');
  if (add) {
    add.textContent = label(host, 'records.antiox.add_import');
    add.disabled = Boolean(st.fromRecord);
  }
  const list = host.$('records-antiox-list');
  const empty = host.$('records-antiox-empty');
  if (empty) {
    empty.hidden = (st.items || []).length > 0;
    empty.textContent = message(host, 'records.msg.antioxidant_no_items');
  }
  if (!list) return;
  list.innerHTML = '';
  (st.items || []).forEach((item, index) => {
    list.appendChild(renderAntioxItem(host, item, index, st));
  });
  (st.items || []).forEach((item) => {
    if (!item.collapsed && (item.computed || item.savedResults)
      && item.designSvg === null && !item.boardsLoading) {
      Promise.resolve().then(() => ensureAntioxItemBoards(host, item, st));
    }
  });
}

function renderAntioxPanel(host) {
  renderAntioxList(host);
}

function antioxItemComputedInfo(item) {
  const computed = item.computed || {};
  const wells = computed.wells || item.wells || null;
  const hasWells = Boolean(wells && Object.keys(wells).length);
  return { wells: hasWells ? wells : null, wellActivities: computed.well_activities || item.wellActivities || {}, unit: antioxResultUnit(item) };
}

async function ensureAntioxItemBoards(host, item, st) {
  if (!item || item.boardsLoading) return;
  if (!item.plate || !st.experiment) return;
  if (!(item.computed || item.savedResults)) return;
  const info = antioxItemComputedInfo(item);
  const doc = typeof document !== 'undefined' ? document : null;
  if (!doc) return;
  item.boardsLoading = true;
  try {
    const designData = await ensureDesignBoard({
      api: host.app.api,
      withQuery: host.app.withQuery,
      project: host.app.state.project,
      exp: st.experiment,
      plate: item.plate,
      container: doc.createElement('div'),
      root: doc,
    });
    if (state.antioxidant !== st || !st.items.includes(item)) return;
    item.designSvg = designData && designData.svg ? designData.svg : '';
    if (info.wells) {
      const statusData = await ensureStatusBoard({
        api: host.app.api,
        postOptions: host.app.postOptions,
        project: host.app.state.project,
        exp: st.experiment,
        plate: item.plate,
        results: info.wells,
        endpoint: '/api/records/import-instrument/board',
        buildPayload: () => ({
          path: host.app.state.project,
          exp: st.experiment,
          plate: item.plate || undefined,
          wells: info.wells,
          well_values: info.wellActivities || {},
          unit: info.unit || '',
        }),
        container: doc.createElement('div'),
        legend: doc.createElement('div'),
        root: doc,
      });
      if (state.antioxidant !== st || !st.items.includes(item)) return;
      item.statusSvg = statusData && statusData.svg ? statusData.svg : '';
      item.statusLegend = statusData && Array.isArray(statusData.legend) ? statusData.legend : [];
    } else {
      item.statusSvg = '';
      item.statusLegend = [];
    }
    item.boardLoadedFor = `${item.plate}|${item.file}|${item.computed ? 'c' : 's'}`;
  } finally {
    item.boardsLoading = false;
    if (state.antioxidant === st && st.items.includes(item)) {
      renderAntioxList(host);
    }
  }
}

let antioxDataSeq = 0;
async function ensureAntioxData(host) {
  const st = state.antioxidant;
  if (!st) return;
  const project = host.app.state.project;
  const seq = ++antioxDataSeq;
  let changed = false;
  if (st.loadedLibraryExp !== st.experiment) {
    try {
      const body = await host.app.api(host.app.withQuery('/api/assets/library', { path: project }));
      const items = (body.data && body.data.assets) || [];
      st.library = items.filter((item) => /\.(xlsx|xls|json)$/i.test(String(item.path || '')));
    } catch (err) {
      st.library = [];
    }
    st.loadedLibraryExp = st.experiment;
    changed = true;
  }
  if (state.antioxidant !== st) return;
  if (st.loadedExp !== st.experiment) {
    try {
      const body = await host.app.api(host.app.withQuery('/api/plates', { path: project, exp: st.experiment }));
      const data = body.data || {};
      const linked = new Set(data.plate_ids || []);
      st.plates = (data.plates || [])
        .filter((item) => linked.has(item.id))
        .map((item) => ({
          id: item.id,
          name: item.name || item.id,
          text: item.name && item.name !== item.id ? `${item.name}（${item.id}）` : item.id,
          assay: item.assay || '',
        }));
    } catch (err) {
      st.plates = [];
    }
    st.loadedExp = st.experiment;
    changed = true;
    if (!st.fromRecord) {
      (st.items || []).forEach((item) => {
        if (!item.plate && st.plates.length) item.plate = st.plates[0].id;
      });
    }
  }
  if (state.antioxidant !== st) return;
  for (const item of st.items || []) {
    if (!item.plate) continue;
    if (item.boardGroupsPlate === item.plate) continue;
    try {
      const body = await host.app.api(
        host.app.withQuery('/api/board', { path: project, exp: st.experiment, plate: item.plate }),
      );
      item.boardGroups = (body.data && body.data.groups) || [];
    } catch (err) {
      item.boardGroups = [];
    }
    item.boardGroupsPlate = item.plate;
    if (!st.fromRecord) applyAntioxControlDefaults(item);
    changed = true;
    if (state.antioxidant !== st) return;
  }
  const needsProtein = (st.items || []).some((item) => item.assay && item.assay !== 'BCA');
  if (needsProtein && !st.fromRecord && st.proteinLoadedExp !== st.experiment) {
    st.proteinLoadedExp = st.experiment;
    st.proteinRecords = [];
    try {
      const listing = await host.app.api(
        host.app.withQuery('/api/records', { path: project, exp: st.experiment }),
      );
      const items = ((listing && listing.data) || []).filter(
        (item) => item.kind === 'antioxidant_enzyme' || item.kind === 'general',
      );
      const candidates = [];
      for (const item of items.slice(0, 20)) {
        try {
          const detail = await host.app.api(
            host.app.withQuery('/api/record', { path: project, record_id: item.record_id, preview: 0 }),
          );
          const payload = (detail.data && detail.data.record) || {};
          const rows = (detail.data && detail.data.rows) || [];
          const antiox = payload.antioxidant;
          const imports = antiox && Array.isArray(antiox.imports) ? antiox.imports : [];
          const isBcaAntiox = payload.kind === 'antioxidant_enzyme'
            && antiox
            && (String(antiox.assay || '').toUpperCase() === 'BCA'
              || imports.some((entry) => String((entry && entry.assay) || '').toUpperCase() === 'BCA'));
          const hasBcaRows = rows.some(
            (row) => String(row.series || '').trim().toUpperCase() === 'BCA'
              && row.value !== null && row.value !== undefined && row.value !== '',
          );
          if (isBcaAntiox || hasBcaRows) {
            candidates.push({
              record_id: item.record_id,
              text: `${item.record_id}${payload.title || payload.summary ? ` · ${payload.title || payload.summary}` : ''}`,
            });
          }
        } catch (err) {
          /* 单条读回失败跳过 */
        }
      }
      st.proteinRecords = candidates;
      changed = true;
    } catch (err) {
      st.proteinRecords = [];
    }
  }
  if (state.antioxidant !== st) return;
  if (changed || seq === antioxDataSeq) renderAntioxList(host);
}

function buildAntioxComputeRequest(host, item, st) {
  const built = buildComputePayload(item);
  const payload = {
    path: host.app.state.project,
    file: item.file,
    experiment: st.experiment,
    plate: item.plate || undefined,
    assay: built.assay || item.assay || undefined,
    params: built.params,
    control_groups: built.control_groups,
    standard_concentrations: built.standard_concentrations,
  };
  if (item.block) payload.block = item.block;
  if (item.proteinRecordId) payload.protein_record_id = item.proteinRecordId;
  return payload;
}

function buildAntioxCommitPayload(host, formPayload) {
  const st = state.antioxidant || createAntioxState('');
  const imports = (st.items || []).map((item) => buildImportPayload(item));
  const refs = Object.assign({}, formPayload.refs || {});
  const plates = Array.isArray(refs.plates) ? refs.plates.slice() : [];
  (st.items || []).forEach((item) => {
    if (item.plate && !plates.includes(item.plate)) plates.push(item.plate);
  });
  refs.plates = plates;
  return {
    path: formPayload.path || host.app.state.project,
    experiment: formPayload.experiment || st.experiment,
    kind: 'antioxidant_enzyme',
    imports,
    title: formPayload.title,
    date: formPayload.date,
    date_end: formPayload.date_end,
    operator: formPayload.operator,
    summary: formPayload.summary,
    notes: formPayload.notes,
    objective_text: formPayload.objective_text,
    materials_text: formPayload.materials_text,
    results_text: formPayload.results_text,
    analysis_text: formPayload.analysis_text,
    method: formPayload.method,
    instrument: formPayload.instrument,
    refs,
  };
}

async function browseAntioxItemFile(host, item) {
  const st = state.antioxidant;
  if (!st || !item || item.busy || st.fromRecord) return;
  try {
    const body = await host.app.api(
      '/api/dialog/files',
      host.app.postOptions({
        filetypes: [
          { label: label(host, 'records.antiox.file'), pattern: '*.xlsx *.xls *.json' },
          { label: label(host, 'records.antiox.all_files', '所有文件'), pattern: '*.*' },
        ],
      }),
    );
    const paths = (body.data && body.data.paths) || [];
    if (paths.length) {
      item.file = paths[0];
      resetAntioxItemParsed(item);
      renderAntioxList(host);
    }
  } catch (err) {
    item.error = err.message || String(err);
    renderAntioxList(host);
  }
}

async function previewAntioxItem(host, item, st) {
  if (!st || !item || item.busy || st.fromRecord) return;
  if (!item.file) {
    item.error = message(host, 'records.msg.antioxidant_no_file');
    renderAntioxList(host);
    return;
  }
  item.busy = true;
  item.error = '';
  item.status = '';
  clearAntioxItemComputed(host, item);
  renderAntioxList(host);
  try {
    const body = await host.app.api(
      '/api/records/import-instrument/parse',
      host.app.postOptions({
        file: item.file,
        path: host.app.state.project,
        experiment: st.experiment,
        plate: item.plate || undefined,
      }),
    );
    if (state.antioxidant !== st || !st.items.includes(item)) return;
    item.parsed = body.data || null;
    item.blocks = (item.parsed && item.parsed.blocks) || [];
    const nonEmpty = item.blocks.filter((block) => !block.empty);
    item.block = nonEmpty.length === 1 ? nonEmpty[0].name : '';
    const meta = (item.parsed && item.parsed.meta) || {};
    const plateObj = (st.plates || []).find((entry) => entry.id === item.plate);
    const detected = detectAssay({
      plateAssay: plateObj && plateObj.assay,
      block: nonEmpty.length === 1 ? nonEmpty[0] : null,
      meta,
    });
    if (detected) item.assay = detected;
    item.standardConcentrations = {};
    item.controlGroups = {};
    applyAntioxControlDefaults(item);
    item.wellInfo = antioxLiveWellInfo(item);
    item.status = nonEmpty.length > 1
      ? label(host, 'records.antiox.assay')
      : label(host, 'records.antiox.qc');
  } catch (err) {
    item.parsed = null;
    item.blocks = [];
    item.error = err.message || String(err);
  } finally {
    item.busy = false;
    if (state.antioxidant === st && st.items.includes(item)) {
      renderAntioxList(host);
      ensureAntioxData(host);
    }
  }
}

async function computeAntioxItem(host, item, st) {
  if (!st || !item || item.busy || st.fromRecord) return;
  const dupName = validateImportNames(st.items);
  if (dupName) {
    item.error = message(host, 'records.msg.antioxidant_name_duplicate') + `（${dupName}）`;
    renderAntioxList(host);
    return;
  }
  if (!item.file) {
    item.error = message(host, 'records.msg.antioxidant_no_file');
    renderAntioxList(host);
    return;
  }
  if (!item.plate) {
    item.error = message(host, 'records.msg.antioxidant_item_incomplete');
    renderAntioxList(host);
    return;
  }
  if (!item.parsed) {
    await previewAntioxItem(host, item, st);
    if (!item.parsed || item.busy) return;
  }
  applyAntioxControlDefaults(item);
  item.busy = true;
  item.error = '';
  renderAntioxList(host);
  try {
    const body = await host.app.api(
      '/api/records/import-instrument/compute',
      host.app.postOptions(buildAntioxComputeRequest(host, item, st)),
    );
    if (state.antioxidant !== st || !st.items.includes(item)) return;
    item.computed = body.data || null;
    if (item.computed) {
      item.assay = item.computed.assay || item.assay;
      item.block = item.computed.block || item.block;
      item.wells = item.computed.wells || null;
      item.wellActivities = item.computed.well_activities || null;
      item.savedResults = null;
      item.designSvg = null;
      item.statusSvg = null;
      item.statusLegend = [];
      item.boardLoadedFor = '';
      item.selectedWell = '';
      item.selectedWells = [];
      item.collapsed = false;
      item.wellInfo = item.parsed ? antioxLiveWellInfo(item) : (item.wellInfo || {});
      item.status = '';
    }
  } catch (err) {
    item.computed = null;
    item.error = err.message || String(err);
  } finally {
    item.busy = false;
    if (state.antioxidant === st && st.items.includes(item)) renderAntioxList(host);
  }
}

let antioxDrag = null;
let antioxDragSuppressUntil = 0;
let antioxGlobalDragBound = false;

function bindAntioxGlobalDrag() {
  if (antioxGlobalDragBound || typeof document === 'undefined') return;
  antioxGlobalDragBound = true;
  document.addEventListener('mousemove', (event) => {
    if (!antioxDrag || !antioxDrag.boxEl) return;
    const left = Math.min(antioxDrag.startX, event.clientX);
    const top = Math.min(antioxDrag.startY, event.clientY);
    const width = Math.abs(event.clientX - antioxDrag.startX);
    const height = Math.abs(event.clientY - antioxDrag.startY);
    antioxDrag.boxEl.style.left = `${left}px`;
    antioxDrag.boxEl.style.top = `${top}px`;
    antioxDrag.boxEl.style.width = `${width}px`;
    antioxDrag.boxEl.style.height = `${height}px`;
    antioxDrag.x = event.clientX;
    antioxDrag.y = event.clientY;
  });
  document.addEventListener('mouseup', (event) => {
    if (!antioxDrag) return;
    const drag = antioxDrag;
    antioxDrag = null;
    const endX = event.clientX === undefined ? drag.x : event.clientX;
    const endY = event.clientY === undefined ? drag.y : event.clientY;
    const left = Math.min(drag.startX, endX);
    const top = Math.min(drag.startY, endY);
    const right = Math.max(drag.startX, endX);
    const bottom = Math.max(drag.startY, endY);
    const picked = [];
    const seen = new Set();
    (drag.boardEl || drag.section).querySelectorAll('[data-well]').forEach((rect) => {
      const well = rect.dataset.well;
      if (!well || seen.has(well)) return;
      const bounds = rect.getBoundingClientRect();
      if (bounds.right >= left && bounds.left <= right
        && bounds.bottom >= top && bounds.top <= bottom) {
        seen.add(well);
        picked.push(well);
      }
    });
    if (picked.length) {
      const rowOrder = 'ABCDEFGH';
      picked.sort((a, b) => {
        const ra = rowOrder.indexOf(a.charAt(0));
        const rb = rowOrder.indexOf(b.charAt(0));
        if (ra !== rb) return ra - rb;
        return Number(a.slice(1)) - Number(b.slice(1));
      });
      drag.item.selectedWells = picked;
      drag.item.selectedWell = picked[picked.length - 1];
      const host = drag.host;
      applyAntioxSelection(host, drag.item);
      renderAntioxWellDetail(host, drag.item);
    }
    if (drag.boxEl && drag.boxEl.parentNode) drag.boxEl.parentNode.removeChild(drag.boxEl);
    antioxDragSuppressUntil = Date.now() + 300;
  });
}

function setupAntioxPanel(host) {
  const wrap = host.$('records-antiox-wrap');
  if (!wrap) return;
  bindAntioxGlobalDrag();
  if (wrap.dataset.antioxBound === '1') return;
  wrap.dataset.antioxBound = '1';
  wrap.addEventListener('mousedown', (event) => {
    if (!event.shiftKey) return;
    const rect = event.target && event.target.closest ? event.target.closest('[data-well]') : null;
    if (!rect) return;
    const section = rect.closest('[data-antiox-item]');
    const item = antioxItemFromEl(section);
    if (!item || !section) return;
    const boardEl = rect.closest('[data-antiox-board]') || section;
    event.preventDefault();
    const boxEl = node('div', 'antiox-drag-box');
    boxEl.style.left = `${event.clientX}px`;
    boxEl.style.top = `${event.clientY}px`;
    boxEl.style.width = '0px';
    boxEl.style.height = '0px';
    document.body.appendChild(boxEl);
    antioxDrag = {
      host,
      item,
      section,
      boardEl,
      boxEl,
      startX: event.clientX,
      startY: event.clientY,
      x: event.clientX,
      y: event.clientY,
    };
  });
  wrap.addEventListener('click', (event) => {
    const st = state.antioxidant;
    const target = event.target;
    if (!st || !target || !target.closest) return;
    if (target.closest('#records-antiox-add')) {
      if (st.fromRecord) return;
      const item = newAntioxItem(st, { collapsed: false });
      st.items.push(item);
      st.recomputed = false;
      renderAntioxList(host);
      const wrapEl = host.$('records-antiox-list');
      const inputs = wrapEl ? wrapEl.querySelectorAll('[data-antiox-role="file"]') : [];
      const last = inputs[inputs.length - 1];
      if (last && typeof last.focus === 'function') last.focus();
      return;
    }
    const rect = target.closest('[data-well]');
    if (rect) {
      const itemEl = rect.closest('[data-antiox-item]');
      const item = antioxItemFromEl(itemEl);
      if (item && (item.computed || item.savedResults)) {
        if (event.shiftKey) return;
        if (Date.now() < antioxDragSuppressUntil) return;
        selectAntioxWell(host, item, rect.dataset.well, Boolean(event.ctrlKey || event.metaKey));
      }
      return;
    }
    const itemEl = target.closest('[data-antiox-item]');
    if (!itemEl) return;
    const item = antioxItemFromEl(itemEl);
    if (!item) return;
    const index = st.items.indexOf(item);
    const roleBtn = target.closest('[data-antiox-role]');
    if (roleBtn && itemEl.contains(roleBtn)) {
      const role = roleBtn.dataset.antioxRole;
      if (role === 'toggle') {
        item.collapsed = !item.collapsed;
        renderAntioxList(host);
        return;
      }
      if (role === 'up') {
        if (st.fromRecord) return;
        st.items = moveImportItem(st.items, index, -1);
        renderAntioxList(host);
        return;
      }
      if (role === 'down') {
        if (st.fromRecord) return;
        st.items = moveImportItem(st.items, index, 1);
        renderAntioxList(host);
        return;
      }
      if (role === 'remove') {
        if (st.fromRecord) return;
        st.items = removeImportItem(st.items, index);
        renderAntioxList(host);
        return;
      }
      if (role === 'browse') {
        browseAntioxItemFile(host, item);
        return;
      }
      if (role === 'preview') {
        previewAntioxItem(host, item, st);
        return;
      }
      if (role === 'compute') {
        computeAntioxItem(host, item, st);
        return;
      }
    }
  });
  wrap.addEventListener('input', (event) => {
    const st = state.antioxidant;
    const target = event.target;
    if (!st || !target || !target.dataset) return;
    const itemEl = target.closest ? target.closest('[data-antiox-item]') : null;
    const item = antioxItemFromEl(itemEl);
    if (!item) return;
    const role = target.dataset.antioxRole;
    if (role === 'name') {
      item.name = target.value;
      const dupName = findDuplicateImportName(st.items);
      if (dupName) {
        item.error = message(host, 'records.msg.antioxidant_name_duplicate') + `（${dupName}）`;
      } else if (item.error && item.error.includes(message(host, 'records.msg.antioxidant_name_duplicate'))) {
        item.error = '';
      }
      updateAntioxItemStatus(itemEl, host, item);
      updateAntioxItemSummary(host, itemEl, item, st.items.indexOf(item));
      return;
    }
    if (role === 'file') {
      item.file = target.value;
      const preview = itemEl.querySelector('[data-antiox-role="preview"]');
      if (preview) preview.disabled = Boolean(st.fromRecord) || item.busy || !item.file;
      clearAntioxItemComputed(host, item);
      const analysis = itemEl.querySelector('[data-antiox-role="analysis"]');
      if (analysis) analysis.hidden = true;
      const compute = itemEl.querySelector('[data-antiox-role="compute"]');
      if (compute) compute.disabled = Boolean(st.fromRecord) || item.busy || !item.file || !item.plate;
      return;
    }
    if (target.dataset.antioxParam) {
      item.params[target.dataset.antioxParam] = target.value;
      clearAntioxItemComputed(host, item);
      const analysis = itemEl.querySelector('[data-antiox-role="analysis"]');
      if (analysis) analysis.hidden = true;
      updateAntioxItemSummary(host, itemEl, item, st.items.indexOf(item));
      return;
    }
    if (target.dataset.antioxStd) {
      item.standardConcentrations[target.dataset.antioxStd] = target.value;
      clearAntioxItemComputed(host, item);
      const analysis = itemEl.querySelector('[data-antiox-role="analysis"]');
      if (analysis) analysis.hidden = true;
      updateAntioxItemSummary(host, itemEl, item, st.items.indexOf(item));
    }
  });
  wrap.addEventListener('change', (event) => {
    const st = state.antioxidant;
    const target = event.target;
    if (!st || !target || !target.dataset) return;
    const itemEl = target.closest ? target.closest('[data-antiox-item]') : null;
    const item = antioxItemFromEl(itemEl);
    if (!item) return;
    const role = target.dataset.antioxRole;
    if (role === 'library') {
      if (!target.value) return;
      item.file = target.value;
      resetAntioxItemParsed(item);
      renderAntioxList(host);
      return;
    }
    if (role === 'plate') {
      if (st.fromRecord) return;
      item.plate = target.value;
      item.boardGroups = [];
      item.boardGroupsPlate = '';
      item.controlGroups = {};
      resetAntioxItemParsed(item);
      renderAntioxList(host);
      ensureAntioxData(host);
      return;
    }
    if (role === 'assay') {
      if (st.fromRecord) return;
      item.assay = target.value;
      item.controlGroups = {};
      clearAntioxItemComputed(host, item);
      applyAntioxControlDefaults(item);
      renderAntioxList(host);
      ensureAntioxData(host);
      return;
    }
    if (role === 'protein') {
      if (st.fromRecord) return;
      item.proteinRecordId = target.value;
      clearAntioxItemComputed(host, item);
      renderAntioxList(host);
      return;
    }
    if (target.dataset.antioxControl) {
      if (st.fromRecord) return;
      item.controlGroups[target.dataset.antioxControl] = target.value;
      clearAntioxItemComputed(host, item);
      renderAntioxList(host);
      return;
    }
    if (target.dataset.antioxParam) {
      item.params[target.dataset.antioxParam] = target.value;
      clearAntioxItemComputed(host, item);
      renderAntioxList(host);
    }
  });
}

/* ── b-1550：记录页 qPCR 分析组件（两板 + 孔详情 + 分组聚合；与 qpcr.js 共用 qpcr_analysis.mjs） ── */

function renderRecordQpcrWellDetail(host) {
  const entry = state.qpcr;
  const box = host.$('records-qpcr-well-detail');
  if (!box) return;
  renderQpcrWellDetail({
    box,
    results: entry && entry.results,
    boardWells: (entry && entry.boardWells) || {},
    selectedWell: (entry && entry.selectedWell) || '',
    term: (code, fallback) => label(host, code, fallback),
    msg: (code, vars) => msg(code, vars),
    opt: (code, fallback) => opt(code, fallback),
    num: qpcrNumText,
  });
}

async function renderRecordQpcrAnalysis(host) {
  if (!host || typeof host.$ !== 'function') return;
  const box = host.$('records-qpcr-analysis');
  if (!box) return;
  const entry = state.qpcr;
  const kindSelect = host.$('records-form-kind');
  const kind = kindSelect ? kindSelect.value : '';
  const results = entry && entry.results ? entry.results : null;
  const shouldShow = Boolean(results && kind === 'qpcr');
  const containerIds = ['records-qpcr-design-board', 'records-qpcr-status-board'];
  if (!shouldShow) {
    box.hidden = true;
    containerIds.forEach((id) => {
      const el = host.$(id);
      if (el) el.innerHTML = '';
    });
    const legend = host.$('records-qpcr-status-legend');
    if (legend) legend.innerHTML = '';
    const body = host.$('records-qpcr-groups-body');
    if (body) body.innerHTML = '';
    const table = host.$('records-qpcr-groups-table');
    if (table) table.hidden = true;
    const empty = host.$('records-qpcr-groups-empty');
    if (empty) {
      empty.hidden = false;
      empty.textContent = message(host, 'records.msg.qpcr_empty');
    }
    const detail = host.$('records-qpcr-well-detail');
    if (detail) detail.innerHTML = '';
    return;
  }
  box.hidden = false;
  const selectedWell = entry.selectedWell || '';
  const onWell = (well) => {
    if (!state.qpcr) return;
    state.qpcr.selectedWell = well;
    applyQpcrSelection({ containerIds, selectedWell: well });
    renderRecordQpcrWellDetail(host);
  };
  bindQpcrWellClick({ containerIds, onWell });
  applyQpcrSelection({ containerIds, selectedWell });
  renderRecordQpcrWellDetail(host);
  renderQpcrGroupsTable({
    body: host.$('records-qpcr-groups-body'),
    table: host.$('records-qpcr-groups-table'),
    empty: host.$('records-qpcr-groups-empty'),
    results,
    num: qpcrNumText,
  });
  const empty = host.$('records-qpcr-groups-empty');
  if (empty) empty.textContent = message(host, 'records.msg.qpcr_empty');
  const project = host.app.state.project;
  const exp = entry.experiment;
  const plate = entry.plate || '';
  if (!exp || !plate) {
    containerIds.forEach((id) => {
      const el = host.$(id);
      if (el) el.textContent = label(host, 'records.qpcr.no_plate');
    });
    return;
  }
  await Promise.all([
    ensureDesignBoard({
      api: host.app.api,
      withQuery: host.app.withQuery,
      project,
      exp,
      plate,
      containerId: 'records-qpcr-design-board',
    }),
    ensureStatusBoard({
      api: host.app.api,
      postOptions: host.app.postOptions,
      project,
      exp,
      plate,
      results,
      containerId: 'records-qpcr-status-board',
      legendId: 'records-qpcr-status-legend',
    }),
  ]);
  if (state.qpcr === entry) {
    applyQpcrSelection({ containerIds, selectedWell: entry.selectedWell || '' });
    renderRecordQpcrWellDetail(host);
  }
}

/** b-1185：记录视图是否有未提交的表单草稿（外部变化到达时不自动重建列表）。 */
export function hasRecordsDraft() {
  return Boolean(state.formOpen);
}

/**
 * b-1657：只读查询某记录标签是否带内存草稿（供 CLI `ui close` 草稿保护判断）。
 * 当前打开的表单（formReady）或切走时缓存的未保存快照（tabCache）都算草稿。
 */
export function recordTabHasDraft(tabKey) {
  const key = String(tabKey || '');
  if (!key) return false;
  if (state.formOpen && state.formReady && state.tabKey === key) return true;
  return tabCache.has(key);
}

/** b-1671：该记录标签当前是否是可保存的活动表单（GUI 关闭确认「保存并关闭」用）。
 *  b-1674：key 为空的合法新建表单仅在显式 active（正被关闭的活动记录标签）时视为可保存。 */
export function recordTabCanSave(tabKey, opts) {
  const key = String(tabKey || '');
  const active = Boolean(opts && opts.active);
  if (!state.formOpen || !state.formReady) return false;
  if (key) return state.tabKey === key;
  return active && !state.tabKey;
}

/** b-1671：GUI「保存并关闭」的记录保存入口；仅活动表单可保存。
 *  返回 {ok, error}（校验失败 / 请求失败的提示已由 saveForm 写到表单状态栏）。 */
export async function saveRecordTab(host) {
  if (!state.formOpen || !state.formReady) {
    return { ok: false, error: 'E_FORM_NOT_OPEN' };
  }
  return saveForm(host);
}

/** b-1671：GUI「不保存关闭 / 保存后关闭」丢弃某记录标签的内存草稿（清快照 + 收起表单），
 *  避免关闭记录标签后切走又把旧表单塞回 tabCache 产生幽灵草稿。
 *  b-1674：空 key 不再代表活动表单——由 planRecordDraftDiscard 按 key 匹配已载入表单或显式
 *  opts.active 判定；空 key 且非 active 时零副作用（不收起任何表单）。
 *  只在 GUI 确认路径调用；CLI `ui close --force` 不接这条清理（保持 b-1657 口径）。 */
export function discardRecordTabDraft(tabKey, opts) {
  const step = planRecordDraftDiscard(tabKey, opts, {
    formOpen: state.formOpen,
    tabKey: state.tabKey,
  });
  step.deleteKeys.forEach((key) => tabCache.delete(key));
  if (!step.closeForm) return;
  const host = { $: (id) => (typeof document !== 'undefined' ? document.getElementById(id) : null) };
  closeForm(host);
  state.tabKey = '';
}

/** b-1185：只读跟随刷新——重拉当前筛选条件下的记录列表（保留已打开表单与草稿）。 */
export function refreshRecordsList(host) {
  return loadList(host);
}

export function renderRecordsView(host, target) {
  /* b-1535：target 为标签页对象（view_records.onShow 传 tab）：key=record:* 渲染记录页，
     key 为空渲染记录概览列表；兼容旧的字符串 preferredKind 直接开新建面板。 */
  setDefaultGroupColumnNames([
    opt('record_grid.group', '1'),
    opt('record_grid.group', '2'),
  ]);
  renderToken += 1;
  ensure(host);
  syncFilterKind(host);
  const section = host.$('view-records');
  if (target && typeof target === 'object') {
    const key = target.key || '';
    if (key.startsWith('record:')) {
      if (section) section.classList.add('records-record-mode');
      return renderRecordPage(host, target);
    }
  }
  if (state.tabKey && state.formOpen) {
    const snap = snapshotFormState(host);
    if (snap) tabCache.set(state.tabKey, snap);
  }
  state.tabKey = '';
  if (section) section.classList.remove('records-record-mode');
  closeForm(host);
  if (typeof target === 'string' && target) {
    return loadList(host).then(() => openForm(host, null, target));
  }
  return loadList(host);
}

/* b-1187：向宿主 UI 状态 hook 提供记录筛选 / 详情 / 表单草稿实际值。 */
function recordDraftInput(id) {
  if (typeof document === 'undefined') return null;
  const el = document.getElementById(id);
  if (!el) return null;
  if (isRichEditor(el)) return el.innerHTML;
  return el.value;
}

/* b-1405（C3 092253）：当前记录/编辑中表单关联的照片 → 只读 {name, path, sha256} 列表。
   表单打开取 state.formPhotos（编辑旧记录时为原 photos + 本次增删），否则取详情里的已保存记录。 */
export function currentRecordPhotos(formOpen, formPhotos, detailRecord) {
  const source = formOpen
    ? (Array.isArray(formPhotos) ? formPhotos : [])
    : (detailRecord && Array.isArray(detailRecord.photos) ? detailRecord.photos : []);
  return source.map((photo) => {
    if (!photo) return null;
    const photoPath = photo.path ? String(photo.path) : '';
    const slash = Math.max(photoPath.lastIndexOf('/'), photoPath.lastIndexOf('\\'));
    const name = photo.name
      ? String(photo.name)
      : (slash >= 0 ? photoPath.slice(slash + 1) : photoPath);
    return { name, path: photoPath, sha256: photo.sha256 ? String(photo.sha256) : '' };
  }).filter(Boolean);
}

/* b-1609 C2：kind=lc50 记录顶层 lc50 对象（保存 payload 与退回编辑共用）。
   全空对照行由 normalizeControls 丢弃、不落键；部分填写缺 label 的行在保存前由
   validateControls 拦下，与后端 normalize_lc50「label 非空」一致。 */
export function buildLc50RecordPayload({ logBase, level, entryMode, controls } = {}) {
  const payload = { log_base: logBase, level };
  /* b-1604 F04：录入模式（缺省 death 不落键，旧记录不回溯）与剂量 0 对照（不进 probit）。 */
  if (normalizeEntryMode(entryMode) === 'survival') {
    payload.entry_mode = 'survival';
  }
  const rows = normalizeControls(controls);
  if (rows.length) payload.controls = rows;
  return payload;
}

registerUiStateProvider('records', () => buildRecordsUiState(state));

/* b-1405（C3）：provider 实体抽成可导出纯函数，真实宿主 getUiState 与测试共用同一产出。 */
export function buildRecordsUiState(state) {
  let draft = null;
  if (state.formOpen) {
    const gridRows = state.grid && state.grid.value ? gridToRows(state.grid.value) : [];
    const tables = (state.formTables || []).map((table, index) => ({
      name: table && table.name ? table.name : `#${index + 1}`,
      rows: table && table.grid && table.grid.value ? gridToRows(table.grid.value) : [],
    }));
    draft = {
      editingId: state.editingId || null,
      experiment: recordDraftInput('records-form-experiment'),
      kind: recordDraftInput('records-form-kind'),
      date: recordDraftInput('records-form-date'),
      timepoint: recordDraftInput('records-form-timepoint'),
      operator: recordDraftInput('records-form-operator'),
      /* b-1535：标题与四部分自由文本。 */
      title: recordDraftInput('records-form-title'),
      summary: recordDraftInput('records-form-summary'),
      objective_text: recordDraftInput('records-form-objective-text'),
      materials_text: recordDraftInput('records-form-materials-text'),
      results_text: recordDraftInput('records-form-results-text'),
      analysis_text: recordDraftInput('records-form-analysis-text'),
      purpose: richTextPlain(recordDraftInput('records-form-objective-text') || ''),
      notes: recordDraftInput('records-form-notes'),
      method: recordDraftInput('records-form-method'),
      instrument: recordDraftInput('records-form-instrument'),
      rows: gridRows,
      tables,
      activeTable: state.activeTable || 0,
      /* b-1403（093727 只读增强）：照片带完整 {name, path, sha256}；只读，不可写回 GUI。 */
      photos: (state.formPhotos || []).map((photo) => {
        if (!photo) return null;
        const photoPath = photo.path ? String(photo.path) : '';
        const slash = Math.max(photoPath.lastIndexOf('/'), photoPath.lastIndexOf('\\'));
        const name = photo.name
          ? String(photo.name)
          : (slash >= 0 ? photoPath.slice(slash + 1) : photoPath);
        return { name, path: photoPath, sha256: photo.sha256 ? String(photo.sha256) : '' };
      }).filter(Boolean),
      variables: Array.isArray(state.formVariables) ? state.formVariables.slice() : [],
      formulas: Array.isArray(state.formFormulas) ? state.formFormulas.slice() : [],
      rnaRows: state.rnaGrid && Array.isArray(state.rnaGrid.rows)
        ? state.rnaGrid.rows.slice() : null,
      lc50: state.lc50
        ? {
            logBase: state.lc50.logBase,
            level: state.lc50.level,
            ntestedSeries: state.lc50.ntestedSeries,
            ndeadSeries: state.lc50.ndeadSeries,
            entryMode: normalizeEntryMode(state.lc50.entryMode),
            controls: normalizeControls(state.lc50.controls),
            /* b-1403（093727）：两块宽表快照（列 = 剂量组，行 = 每档计数），只读。 */
            model: {
              columns: ((state.lc50.model && state.lc50.model.columns) || []).map((column) => ({
                dose: column && column.dose,
                unit: (column && column.unit) || '',
                label: (column && column.label) || '',
              })),
              rows: ((state.lc50.model && state.lc50.model.rows) || []).map((row) => ({
                ntested: row && Array.isArray(row.ntested) ? row.ntested.slice() : [],
                ndead: row && Array.isArray(row.ndead) ? row.ndead.slice() : [],
                nsurvival: row && Array.isArray(row.nsurvival) ? row.nsurvival.slice() : [],
              })),
            },
          }
        : null,
    };
  }
  const detailRecord = state.detail && state.detail.record ? state.detail.record : null;
  const currentPhotos = currentRecordPhotos(state.formOpen, state.formPhotos, detailRecord);
  return {
    records: {
      kindFilter: state.kind || '',
      since: state.since || '',
      until: state.until || '',
      query: state.q || '',
      itemCount: state.items ? state.items.length : null,
      detailOpen: Boolean(state.detail),
      detailId: detailRecord ? detailRecord.record_id || null : null,
      formOpen: Boolean(state.formOpen),
      editingId: state.editingId || null,
      /* b-1405（C3 092253）：当前记录/编辑表单照片（相对路径）进 ui state，空则省略。 */
      ...(currentPhotos.length ? { photos: currentPhotos } : {}),
      draft,
    },
  };
}

/* ── b-1452：records 表单草稿写回纯校验 / 冲突比较 ───────────────────────
 * 不碰 document / 网络：records.js 的 applyRecordsDraft 把 payload 和当前草稿交给
 * validateDraftApply，校验全部通过后拿到 plan 再写 state / DOM。node --test
 * 也可在最小 document 桩下 import records.js 使用这些纯函数。
 * 口径：只填当前打开的表单、不保存；expected.editingId 必须匹配 state.editingId；
 * 每个 patch 键必须带 base 旧值并深比较，不等 → E_CONFLICT（零部分修改）；
 * photos / editingId / activeTable / experiment / refs / qpcr 只读；kind 限当前
 * 选项表；rows/tables/rnaRows/variables/formulas 整数组替换；lc50 只改允许字段
 * 与 model.rows 单元格（columns 不可改）。 */
export const DRAFT_KINDS = Object.freeze(['general', 'rna', 'qpcr', 'lc50', 'antioxidant_enzyme']);
export const DRAFT_SCALAR_FIELDS = Object.freeze([
  'date',
  'timepoint',
  'operator',
  'title',
  'purpose',
  'summary',
  'objective_text',
  'materials_text',
  'results_text',
  'analysis_text',
  'notes',
  'method',
  'instrument',
]);
export const DRAFT_READ_ONLY_FIELDS = Object.freeze([
  'photos',
  'editingId',
  'activeTable',
  'experiment',
  'refs',
  'qpcr',
  'antioxidant',
]);
export const DRAFT_STRUCTURED_FIELDS = Object.freeze([
  'kind',
  'rows',
  'tables',
  'rnaRows',
  'variables',
  'formulas',
  'lc50',
]);
const ALLOWED_PATCH_FIELDS = new Set([
  ...DRAFT_SCALAR_FIELDS,
  ...DRAFT_STRUCTURED_FIELDS,
]);
const GRID_COLUMNS = Object.freeze([
  'group',
  'series',
  'value',
  'unit',
  'replicate',
  'sample',
  'note',
]);
const RNA_KEYS = Object.freeze(['group', 'instrument', 'well', 'blank', 'values']);
const DEFAULT_RNA_SERIES = Object.freeze([
  'A230',
  'A260',
  'A280',
  'A260/280',
  'A260/230',
  '浓度',
]);
const SCALAR_LIMITS = {
  date: 64,
  timepoint: 10,
  operator: 200,
  title: 400,
  purpose: 1000,
  summary: 4000,
  objective_text: 200000,
  materials_text: 400000,
  results_text: 400000,
  analysis_text: 400000,
  notes: 8000,
  method: 200,
  instrument: 200,
};
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const DIGITS_RE = /^\d+$/;
const MAX_ROWS = 10000;
const MAX_TABLE_ROWS = 10000;

function isPlainObject(value) {
  return Boolean(value) && typeof value === 'object' && !Array.isArray(value);
}

function has(object, key) {
  return Object.prototype.hasOwnProperty.call(object, key);
}

/** 深比较（数组按序、对象键集合无关）；base 与当前草稿同形值逐项比较用。 */
export function deepEqualDraftValue(left, right) {
  if (left === right) return true;
  if (Array.isArray(left) || Array.isArray(right)) {
    if (!Array.isArray(left) || !Array.isArray(right)) return false;
    if (left.length !== right.length) return false;
    return left.every((item, index) => deepEqualDraftValue(item, right[index]));
  }
  if (isPlainObject(left) || isPlainObject(right)) {
    if (!isPlainObject(left) || !isPlainObject(right)) return false;
    const leftKeys = Object.keys(left);
    const rightKeys = Object.keys(right);
    if (leftKeys.length !== rightKeys.length) return false;
    return leftKeys.every((key) => has(right, key) && deepEqualDraftValue(left[key], right[key]));
  }
  return false;
}

function fail(code, message, details) {
  return { ok: false, code, message, details: details || {} };
}

function scalarText(value, field, labelName) {
  if (typeof value !== 'string') {
    return { error: `${labelName}（${field}）必须是字符串` };
  }
  if (value.length > SCALAR_LIMITS[field]) {
    return { error: `${labelName}（${field}）超过长度上限 ${SCALAR_LIMITS[field]}` };
  }
  if (field === 'date' && value !== '') {
    const isoOk = DATE_RE.test(value);
    const parsed = parseRecordDateInput(value);
    if (!isoOk && parsed.error) {
      return { error: 'date 需为空、YYYY-MM-DD，或可识别的日期文本（如 2026.1.1 / 2026.1.1-2026.2.2）' };
    }
  }
  if (field === 'timepoint' && value !== '' && !DIGITS_RE.test(value)) {
    return { error: 'timepoint 需为空串或非负整数' };
  }
  return { value };
}

function normalizeCell(raw) {
  if (raw === null || raw === undefined) return { value: '' };
  if (typeof raw === 'string') return { value: raw };
  if (typeof raw === 'number' && Number.isFinite(raw)) return { value: String(raw) };
  return { error: '格子取值必须是字符串、数字或 null' };
}

function validateRowsArray(value, fieldName) {
  if (!Array.isArray(value)) return { error: `${fieldName} 必须是数组` };
  if (value.length > MAX_ROWS) return { error: `${fieldName} 行数超过上限 ${MAX_ROWS}` };
  const rows = [];
  for (let index = 0; index < value.length; index += 1) {
    const row = value[index];
    if (!isPlainObject(row)) return { error: `${fieldName}[${index}] 必须是对象` };
    const keys = Object.keys(row);
    for (const key of keys) {
      if (!GRID_COLUMNS.includes(key)) {
        return { error: `${fieldName}[${index}] 含未知列 ${key}` };
      }
    }
    const out = {};
    for (const key of keys) {
      const raw = row[key];
      if (raw !== null && typeof raw !== 'string' && typeof raw !== 'number') {
        return { error: `${fieldName}[${index}].${key} 必须是字符串、数字或 null` };
      }
      if (typeof raw === 'string' && raw.length > 4000) {
        return { error: `${fieldName}[${index}].${key} 过长` };
      }
      out[key] = raw;
    }
    rows.push(out);
  }
  return { rows };
}

function validateTables(value, currentTables) {
  if (!Array.isArray(value)) return { error: 'tables 必须是数组' };
  const expected = Array.isArray(currentTables) ? currentTables.length : 0;
  if (!expected) return { error: '当前表单没有可替换的表' };
  if (value.length !== expected) {
    return { error: `tables 长度须等于当前表数量 ${expected}（不能新增或删除表）` };
  }
  const tables = [];
  for (let index = 0; index < value.length; index += 1) {
    const item = value[index];
    if (!isPlainObject(item)) return { error: `tables[${index}] 必须是对象` };
    const keys = Object.keys(item);
    for (const key of keys) {
      if (key !== 'name' && key !== 'rows') {
        return { error: `tables[${index}] 含未知键 ${key}` };
      }
    }
    if (!has(item, 'rows')) return { error: `tables[${index}] 缺少 rows` };
    const rowsResult = validateRowsArray(item.rows, `tables[${index}].rows`);
    if (rowsResult.error) return rowsResult;
    if (rowsResult.rows.length > MAX_TABLE_ROWS) {
      return { error: `tables[${index}].rows 超过上限 ${MAX_TABLE_ROWS}` };
    }
    const entry = { rows: rowsResult.rows };
    if (has(item, 'name')) {
      if (typeof item.name !== 'string' || item.name.length > 100) {
        return { error: `tables[${index}].name 必须是不超过 100 字的字符串` };
      }
      entry.name = item.name;
    }
    tables.push(entry);
  }
  return { tables };
}

function validateRnaRows(value, allowedSeries) {
  if (!Array.isArray(value)) return { error: 'rnaRows 必须是数组' };
  if (value.length < 1) return { error: 'rnaRows 不能为空数组' };
  if (value.length > 1000) return { error: `rnaRows 行数超过上限 1000` };
  const series = Array.isArray(allowedSeries) && allowedSeries.length
    ? allowedSeries
    : DEFAULT_RNA_SERIES;
  const rows = [];
  for (let index = 0; index < value.length; index += 1) {
    const row = value[index];
    if (!isPlainObject(row)) return { error: `rnaRows[${index}] 必须是对象` };
    for (const key of Object.keys(row)) {
      if (!RNA_KEYS.includes(key)) return { error: `rnaRows[${index}] 含未知键 ${key}` };
    }
    const out = { group: '', instrument: '', well: '', blank: false, values: {} };
    for (const field of ['group', 'instrument', 'well']) {
      if (!has(row, field)) continue;
      const raw = row[field];
      if (raw !== null && typeof raw !== 'string') {
        return { error: `rnaRows[${index}].${field} 必须是字符串或 null` };
      }
      if (typeof raw === 'string' && raw.length > 200) {
        return { error: `rnaRows[${index}].${field} 过长` };
      }
      out[field] = raw === null ? '' : raw;
    }
    if (has(row, 'blank')) {
      if (typeof row.blank !== 'boolean') {
        return { error: `rnaRows[${index}].blank 必须是布尔值` };
      }
      out.blank = row.blank;
    }
    if (has(row, 'values')) {
      if (!isPlainObject(row.values)) {
        return { error: `rnaRows[${index}].values 必须是对象` };
      }
      for (const key of Object.keys(row.values)) {
        if (!series.includes(key)) {
          return { error: `rnaRows[${index}].values 含未知指标 ${key}` };
        }
        const raw = row.values[key];
        if (raw !== null && typeof raw !== 'string' && typeof raw !== 'number') {
          return { error: `rnaRows[${index}].values.${key} 必须是字符串、数字或 null` };
        }
        if (typeof raw === 'string' && raw.length > 200) {
          return { error: `rnaRows[${index}].values.${key} 过长` };
        }
        out.values[key] = raw === null || raw === undefined ? '' : String(raw);
      }
    }
    series.forEach((key) => {
      if (!has(out.values, key)) out.values[key] = '';
    });
    rows.push(out);
  }
  return { rows };
}

function validateVariables(value) {
  if (!Array.isArray(value)) return { error: 'variables 必须是数组' };
  if (value.length > 500) return { error: 'variables 条数超过上限 500' };
  const items = [];
  for (let index = 0; index < value.length; index += 1) {
    const item = value[index];
    if (!isPlainObject(item)) return { error: `variables[${index}] 必须是对象` };
    for (const key of Object.keys(item)) {
      if (key !== 'name' && key !== 'value' && key !== 'unit') {
        return { error: `variables[${index}] 含未知键 ${key}` };
      }
    }
    const out = { name: '', value: '', unit: '' };
    for (const field of ['name', 'unit']) {
      if (!has(item, field)) continue;
      if (typeof item[field] !== 'string') {
        return { error: `variables[${index}].${field} 必须是字符串` };
      }
      if (item[field].length > 200) return { error: `variables[${index}].${field} 过长` };
      out[field] = item[field];
    }
    if (has(item, 'value')) {
      const raw = item.value;
      if (raw !== null && raw !== undefined && typeof raw !== 'string' && typeof raw !== 'number') {
        return { error: `variables[${index}].value 必须是字符串、数字或 null` };
      }
      if (typeof raw === 'string' && raw.length > 4000) {
        return { error: `variables[${index}].value 过长` };
      }
      out.value = raw === null || raw === undefined ? '' : String(raw);
    }
    items.push(out);
  }
  return { variables: items };
}

function validateFormulas(value, tableCount) {
  if (!Array.isArray(value)) return { error: 'formulas 必须是数组' };
  if (value.length > 500) return { error: 'formulas 条数超过上限 500' };
  const items = [];
  for (let index = 0; index < value.length; index += 1) {
    const item = value[index];
    if (!isPlainObject(item)) return { error: `formulas[${index}] 必须是对象` };
    for (const key of Object.keys(item)) {
      if (!['name', 'expression', 'unit', 'table'].includes(key)) {
        return { error: `formulas[${index}] 含未知键 ${key}` };
      }
    }
    const out = { name: '', expression: '', unit: '', table: 1 };
    for (const field of ['name', 'expression', 'unit']) {
      if (!has(item, field)) continue;
      if (typeof item[field] !== 'string') {
        return { error: `formulas[${index}].${field} 必须是字符串` };
      }
      const limit = field === 'expression' ? 4000 : 200;
      if (item[field].length > limit) return { error: `formulas[${index}].${field} 过长` };
      out[field] = item[field];
    }
    if (has(item, 'table')) {
      const table = item.table;
      if (!Number.isInteger(table) || table < 1 || table > Math.max(1, tableCount)) {
        return { error: `formulas[${index}].table 须为 1–${Math.max(1, tableCount)} 的整数` };
      }
      out.table = table;
    }
    items.push(out);
  }
  return { formulas: items };
}

const LC50_DRAFT_ROW_KEYS = Object.freeze(['ntested', 'ndead', 'nsurvival']);
const LC50_DRAFT_CONTROL_KEYS = Object.freeze(['label', 'dose', 'unit', 'ntested', 'nsurvival', 'note']);

function lc50DraftCell(text, path) {
  if (text === '' || text === null || text === undefined) return { value: '' };
  if (typeof text === 'number') {
    if (!Number.isInteger(text) || text < 0) {
      return { error: 'lc50 单元格必须为空串或非负整数' };
    }
    return { value: String(text) };
  }
  if (typeof text === 'string') {
    if (text === '') return { value: '' };
    if (!DIGITS_RE.test(text) || text.length > 12) {
      return { error: 'lc50 单元格必须为空串或非负整数' };
    }
    return { value: text };
  }
  return { error: 'lc50 单元格必须为空串或非负整数' };
}

function validateLc50ControlsDraft(value) {
  if (!Array.isArray(value)) return { error: 'lc50.controls 必须是数组' };
  if (value.length > 200) return { error: 'lc50.controls 最多 200 行' };
  const controls = [];
  for (let index = 0; index < value.length; index += 1) {
    const item = value[index];
    if (!isPlainObject(item)) return { error: `lc50.controls[${index}] 必须是对象` };
    for (const key of Object.keys(item)) {
      if (!LC50_DRAFT_CONTROL_KEYS.includes(key)) {
        return { error: `lc50.controls[${index}] 含未知键 ${key}` };
      }
    }
    const out = { label: '', dose: '0', unit: '', ntested: '', nsurvival: '', note: '' };
    for (const field of ['label', 'unit', 'note']) {
      if (!has(item, field)) continue;
      const raw = item[field];
      if (raw !== null && raw !== undefined && typeof raw !== 'string') {
        return { error: `lc50.controls[${index}].${field} 必须是字符串或 null` };
      }
      if (typeof raw === 'string' && raw.length > 200) {
        return { error: `lc50.controls[${index}].${field} 过长` };
      }
      /* b-1609 C2：与后端 _optional_text 一致去首尾空白（纯空白 label 视同空）。 */
      out[field] = raw === null || raw === undefined ? '' : raw.trim();
    }
    if (has(item, 'dose')) {
      const raw = item.dose;
      if (raw !== null && raw !== undefined && raw !== '' && raw !== 0 && raw !== '0') {
        return { error: `lc50.controls[${index}].dose 必须为 0（对照）` };
      }
    }
    for (const field of ['ntested', 'nsurvival']) {
      if (!has(item, field)) continue;
      const checked = lc50DraftCell(item[field], `lc50.controls[${index}].${field}`);
      if (checked.error) return { error: `lc50.controls[${index}].${field} ${checked.error}` };
      out[field] = checked.value;
    }
    if (out.ntested !== '' && out.nsurvival !== '' && Number(out.nsurvival) > Number(out.ntested)) {
      return { error: `lc50.controls[${index}] 存活数不能大于受试数` };
    }
    const hasAny = out.label !== '' || out.unit !== '' || out.ntested !== ''
      || out.nsurvival !== '' || out.note !== '';
    /* b-1609 C2：全空对照项直接丢弃（不进入 draft.apply 结果、不落盘）；部分填写缺 label 报错。 */
    if (!hasAny) continue;
    if (out.label === '') {
      return { error: `lc50.controls[${index}].label 不能为空` };
    }
    controls.push(out);
  }
  return { controls };
}

function validateLc50(value, currentLc50) {
  if (!isPlainObject(value)) return { error: 'lc50 必须是对象' };
  const keys = Object.keys(value);
  if (!keys.length) return { error: 'lc50 不能为空对象' };
  for (const key of keys) {
    if (!['logBase', 'level', 'ntestedSeries', 'ndeadSeries', 'entryMode', 'controls', 'model']
      .includes(key)) {
      return { error: `lc50 含未知键 ${key}` };
    }
  }
  const currentModel = (currentLc50 && currentLc50.model) || {};
  const columns = Array.isArray(currentModel.columns) ? currentModel.columns : [];
  const out = {};
  if (has(value, 'logBase')) {
    const raw = value.logBase;
    const text = String(raw);
    if (raw === 10 || text === '10') out.logBase = '10';
    else if (text === 'e') out.logBase = 'e';
    else return { error: "lc50.logBase 只能是 '10' 或 'e'" };
  }
  if (has(value, 'level')) {
    const raw = value.level;
    if (typeof raw !== 'string' && typeof raw !== 'number') {
      return { error: 'lc50.level 必须是 0–1 的数值' };
    }
    const number = Number(raw);
    if (String(raw) === '' || !Number.isFinite(number) || number < 0 || number > 1) {
      return { error: 'lc50.level 必须是 0–1 的数值' };
    }
    out.level = raw;
  }
  for (const field of ['ntestedSeries', 'ndeadSeries']) {
    if (!has(value, field)) continue;
    const raw = value[field];
    if (typeof raw !== 'string' || !raw.trim() || raw.length > 100) {
      return { error: `lc50.${field} 必须是非空字符串（≤100 字）` };
    }
    out[field] = raw;
  }
  if (has(value, 'entryMode')) {
    const raw = value.entryMode;
    if (raw !== 'death' && raw !== 'survival') {
      return { error: "lc50.entryMode 只能是 'death' 或 'survival'" };
    }
    out.entryMode = raw;
  }
  if (has(value, 'controls')) {
    const checkedControls = validateLc50ControlsDraft(value.controls);
    if (checkedControls.error) return { error: checkedControls.error };
    out.controls = checkedControls.controls;
  }
  if (has(value, 'model')) {
    const model = value.model;
    if (!isPlainObject(model)) return { error: 'lc50.model 必须是对象' };
    for (const key of Object.keys(model)) {
      if (key !== 'columns' && key !== 'rows') {
        return { error: `lc50.model 含未知键 ${key}` };
      }
    }
    if (has(model, 'columns') && !deepEqualDraftValue(model.columns, columns)) {
      return { readonly: true, error: 'lc50.model.columns 不可改' };
    }
    if (has(model, 'rows')) {
      if (!Array.isArray(model.rows)) return { error: 'lc50.model.rows 必须是数组' };
      // b-1604 F05：lc50.model.rows 是 LC50 草稿的权威；允许增删行（≥1 行），列数仍须等于 columns.length。
      if (model.rows.length < 1) {
        return { error: 'lc50.model.rows 至少 1 行（可增删；不能为空）' };
      }
      if (model.rows.length > 500) {
        return { error: 'lc50.model.rows 最多 500 行' };
      }
      const rows = [];
      for (let rowIndex = 0; rowIndex < model.rows.length; rowIndex += 1) {
        const row = model.rows[rowIndex];
        if (!isPlainObject(row)) return { error: `lc50.model.rows[${rowIndex}] 必须是对象` };
        for (const key of Object.keys(row)) {
          if (!LC50_DRAFT_ROW_KEYS.includes(key)) {
            return { error: `lc50.model.rows[${rowIndex}] 含未知键 ${key}` };
          }
        }
        const outRow = {};
        for (const kind of LC50_DRAFT_ROW_KEYS) {
          if (!has(row, kind)) continue;
          const cells = row[kind];
          if (!Array.isArray(cells)) {
            return { error: `lc50.model.rows[${rowIndex}].${kind} 必须是数组` };
          }
          if (cells.length !== columns.length) {
            return {
              error: `lc50.model.rows[${rowIndex}].${kind} 长度须为 ${columns.length}（与列数一致）`,
            };
          }
          const line = [];
          for (let colIndex = 0; colIndex < cells.length; colIndex += 1) {
            const checkedCell = lc50DraftCell(cells[colIndex], `rows[${rowIndex}].${kind}[${colIndex}]`);
            if (checkedCell.error) return { error: checkedCell.error };
            line.push(checkedCell.value);
          }
          outRow[kind] = line;
        }
        if (!has(outRow, 'ntested')) {
          outRow.ntested = columns.map(() => '');
        }
        rows.push(outRow);
      }
      out.model = { rows };
    }
  }
  return { lc50: out };
}

/**
 * 校验一条写回请求。
 *
 * @param {{formOpen:boolean, draft:object|null, kindOptions?:string[], rnaSeries?:string[]}} current
 * @param {{expected?:object, base?:object, patch?:object}} payload
 * @returns {{ok:true, plan:object, changed:string[]} | {ok:false, code:string, message:string, details:object}}
 */
export function validateDraftApply(current, payload) {
  const ctx = current || {};
  const draft = ctx.draft;
  if (!ctx.formOpen) {
    return fail('E_FORM_NOT_OPEN', '记录表单没有打开，无法写回草稿');
  }
  if (!isPlainObject(draft)) {
    return fail('E_FORM_DRAFT_EMPTY', '记录表单已打开但草稿为空，无法写回草稿');
  }
  const request = isPlainObject(payload) ? payload : {};
  const expected = request.expected;
  const base = request.base;
  const patch = request.patch;
  if (!isPlainObject(expected) || !has(expected, 'editingId')) {
    return fail('E_PATCH_INVALID', '缺少 expected.editingId（null 表示新建）', { field: 'expected' });
  }
  if (expected.editingId !== null && typeof expected.editingId !== 'string') {
    return fail('E_PATCH_INVALID', 'expected.editingId 必须是字符串或 null', { field: 'expected' });
  }
  if (!isPlainObject(base)) {
    return fail('E_PATCH_INVALID', 'base 必须是对象（每个 patch 键都要有旧值）', { field: 'base' });
  }
  if (!isPlainObject(patch) || !Object.keys(patch).length) {
    return fail('E_PATCH_INVALID', 'patch 必须是非空对象', { field: 'patch' });
  }
  const currentEditingId = draft.editingId === undefined ? null : draft.editingId;
  if (expected.editingId !== currentEditingId) {
    return fail('E_RECORD_CHANGED', '当前编辑的记录已变化，未写回草稿', {
      expected: expected.editingId,
      actual: currentEditingId,
    });
  }

  const patchKeys = Object.keys(patch);
  for (const key of patchKeys) {
    if (DRAFT_READ_ONLY_FIELDS.includes(key)) {
      return fail('E_READ_ONLY_FIELD', `字段 ${key} 只读，不能写回`, { field: key });
    }
    if (!ALLOWED_PATCH_FIELDS.has(key)) {
      return fail('E_PATCH_INVALID', `patch 含未知字段 ${key}`, { field: key });
    }
    if (!has(base, key)) {
      return fail('E_PATCH_INVALID', `base 缺少 patch 键 ${key} 的旧值`, { field: key });
    }
  }
  if (has(patch, 'rows') && has(patch, 'tables')) {
    return fail('E_PATCH_INVALID', 'rows 与 tables 不能同时在同一次 patch 中给出', {
      field: 'tables',
    });
  }

  let effectiveKind = draft.kind || 'general';
  if (has(patch, 'kind')) {
    const options = Array.isArray(ctx.kindOptions) && ctx.kindOptions.length
      ? ctx.kindOptions
      : DRAFT_KINDS;
    if (
      typeof patch.kind !== 'string'
      || !DRAFT_KINDS.includes(patch.kind)
      || !options.includes(patch.kind)
    ) {
      return fail('E_KIND_MISMATCH', `记录类型 ${patch.kind} 不在当前可选项内`, {
        field: 'kind',
        kind: patch.kind,
      });
    }
    effectiveKind = patch.kind;
  }

  const plan = { scalars: {} };
  const changed = [];
  const conflicts = [];
  const tableCount = Array.isArray(draft.tables) ? draft.tables.length : 0;

  for (const key of patchKeys) {
    const value = patch[key];
    if (DRAFT_SCALAR_FIELDS.includes(key)) {
      const checked = scalarText(value, key, key);
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: key });
      plan.scalars[key] = checked.value;
    } else if (key === 'kind') {
      plan.kind = value;
    } else if (key === 'rows') {
      if (effectiveKind !== 'general') {
        return fail('E_KIND_MISMATCH', 'rows 仅适用于 general 记录类型', {
          field: 'rows',
          kind: effectiveKind,
        });
      }
      const checked = validateRowsArray(value, 'rows');
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: 'rows' });
      plan.rows = checked.rows;
    } else if (key === 'tables') {
      if (effectiveKind !== 'general') {
        return fail('E_KIND_MISMATCH', 'tables 仅适用于 general 记录类型', {
          field: 'tables',
          kind: effectiveKind,
        });
      }
      const checked = validateTables(value, draft.tables);
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: 'tables' });
      plan.tables = checked.tables;
    } else if (key === 'rnaRows') {
      if (effectiveKind !== 'rna') {
        return fail('E_KIND_MISMATCH', 'rnaRows 仅适用于 rna 记录类型', {
          field: 'rnaRows',
          kind: effectiveKind,
        });
      }
      const checked = validateRnaRows(value, ctx.rnaSeries);
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: 'rnaRows' });
      plan.rnaRows = checked.rows;
    } else if (key === 'variables') {
      const checked = validateVariables(value);
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: 'variables' });
      plan.variables = checked.variables;
    } else if (key === 'formulas') {
      const checked = validateFormulas(value, tableCount);
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: 'formulas' });
      plan.formulas = checked.formulas;
    } else if (key === 'lc50') {
      if (effectiveKind !== 'lc50') {
        return fail('E_KIND_MISMATCH', 'lc50 仅适用于 lc50 记录类型', {
          field: 'lc50',
          kind: effectiveKind,
        });
      }
      const checked = validateLc50(value, draft.lc50);
      if (checked.readonly) {
        return fail('E_READ_ONLY_FIELD', checked.error, { field: 'lc50.model.columns' });
      }
      if (checked.error) return fail('E_PATCH_INVALID', checked.error, { field: 'lc50' });
      plan.lc50 = checked.lc50;
    }
    const currentValue = key === 'lc50' ? draft.lc50 : draft[key];
    if (!deepEqualDraftValue(base[key], currentValue)) conflicts.push(key);
    changed.push(key);
  }
  if (conflicts.length) {
    return fail('E_CONFLICT', `表单内容已和你读到的不同，未写回：${conflicts.join('、')}`, {
      fields: conflicts,
    });
  }
  return { ok: true, plan, changed };
}
