/* 急性毒性设计视图（b-431；b-776 起只读）。
 *
 * 设计字段的唯一编辑入口是设计页的急性区块；本视图只做**判据检查**与**展示**：
 * 实验条件、助溶剂、浓度列表都从实验文件读取，页面里没有任何 design 写回路径。
 * 浓度列表由用户在**设计页**填写，软件**不生成梯度**。
 * 判据仍走 /api/acute/check（服务端读已存设计）；LC50 两块宽表录入走 /api/records/add
 * → /api/analysis/run，与设计无关。
 */

import * as app from './app.js';
import { getService } from './services.mjs';
import { acuteFindingGroups, acuteSummary } from './views.mjs';
import {
  addWideRow,
  buildProbitParams,
  collectWideTable,
  defaultWideTable,
  expandToLongRows,
  removeWideRow,
  validateProbitInput,
} from './probit_entry.mjs';
import { resultTabKey, resultTabOpenOptions, resultTabTitle } from './analysis.js';

const $ = (id) => document.getElementById(id);

function term(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.zh) || fallback || '';
}

function help(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.help) || fallback || '';
}

function values(code) {
  const entry = app.state.labels[code];
  return entry && entry.values ? entry.values : {};
}

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function showError(message) {
  const box = $('acute-error');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
}

function showStatus(message, isError) {
  const box = $('acute-status');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
  box.className = 'edit-status' + (isError ? ' error' : '');
}

/* 只读字段：label + 值 + hint，不建 input / select（b-776）。 */
function readonlyField(spec) {
  const wrap = el('div', null, 'field');
  wrap.dataset.field = spec.code;
  wrap.appendChild(el('label', term(spec.code, spec.fallback)));
  wrap.appendChild(el('p', textValue(spec.value), 'meta-value'));
  wrap.appendChild(el('p', spec.help || help(spec.code, ''), 'hint'));
  return { wrap };
}

function textValue(value) {
  if (value === null || value === undefined || value === '') return '—';
  return String(value);
}

/* 术语表取值 → 中文名；空值回落 fallback（如「不填」）。 */
function labelValue(code, value, fallback) {
  const options = values(code);
  if (options && Object.prototype.hasOwnProperty.call(options, value)) {
    return options[value];
  }
  return value === null || value === undefined || value === ''
    ? (fallback || '—')
    : String(value);
}

/* ---------------- 状态 ---------------- */
/* b-776：本视图只读，设计字段一律从实验文件读；编辑入口只有设计页。 */
let detail = null;
/* b-746：probit 录入复用视图 host（拿 activateView 开结果标签页）。 */
let hostRef = null;
let probitState = null;
let probitWired = false;
/* b-773：LC50 结果录入可关联一篇实验记录（refs.records），不关联也允许提交。 */
let probitLinkedRecord = '';
let probitRecords = [];
let probitOnDone = null;

/* ---------------- 行渲染（只读，b-776） ---------------- */
function groupRow(group) {
  const tbody = $('acute-groups-body');
  if (!tbody) return;
  const valuesIn = group || {};
  const row = document.createElement('tr');
  const cell = (value) => {
    row.appendChild(el('td', textValue(value)));
  };
  cell(valuesIn.id);
  cell(valuesIn.label);
  cell(valuesIn.dose == null
    ? '—'
    : `${valuesIn.dose} ${valuesIn.dose_unit || ''}`.trim());
  cell(valuesIn.animals_per_group);
  cell(labelValue('acute.group_role', valuesIn.role || 'test', '试验'));
  cell(labelValue('acute.control_type', valuesIn.control_type || '', '不填'));
  cell(valuesIn.uses_vehicle ? app.term('acute.l117_0') : app.term('acute.l117_1'));
  cell(valuesIn.vehicle_concentration == null
    ? '—'
    : `${valuesIn.vehicle_concentration} ${valuesIn.vehicle_unit || ''}`.trim());
  cell('');
  tbody.appendChild(row);
}

function renderGroups(groups) {
  const tbody = $('acute-groups-body');
  if (!tbody) return;
  tbody.innerHTML = '';
  const list = groups && groups.length ? groups : [];
  list.forEach(groupRow);
}

/* ---------------- 表单（只读展示，b-776） ---------------- */
function totalAnimalsText(design) {
  const perUnit = parseInt(design.animals_per_unit, 10);
  const n = parseInt(design.replicates && design.replicates.biological, 10);
  if (!Number.isInteger(perUnit) || !Number.isInteger(n) || perUnit < 1 || n < 1) return '—';
  return app.msg('acute.l138_0', { n: perUnit * n, perUnit: perUnit, n1: n });
}

function renderFields(design) {
  const host = $('acute-fields');
  host.innerHTML = '';
  const grid = el('div', null, 'design-edit-grid');
  const fields = [
    ['acute.phase', labelValue('shell.design.phase_values', design.phase || '', '不填')],
    ['acute.observation_hours',
      design.observation_hours == null ? '—' : `${design.observation_hours} h`],
    ['acute.exposure_mode',
      labelValue('acute.exposure_mode_values', design.exposure_mode || '', '不填')],
    ['acute.renewal_frequency', textValue(design.renewal_frequency)],
    ['acute.group_n', textValue((design.replicates && design.replicates.biological) || 1)],
    ['acute.animals_per_unit', textValue(design.animals_per_unit)],
    ['acute.total_animals', totalAnimalsText(design)],
  ];
  fields.forEach(([code, value]) => grid.appendChild(readonlyField({ code, value }).wrap));
  host.appendChild(grid);
  host.appendChild(readonlyField({
    code: 'acute.observation',
    value: (design.observation || []).join('、') || '—',
  }).wrap);
  const source = el('p', null, 'hint');
  const sourceEntry = app.state.labels['acute.source_note'];
  source.textContent = sourceEntry && sourceEntry.help ? sourceEntry.help : '';
  host.appendChild(source);
}

function renderVehicle(design) {
  const host = $('acute-vehicle-fields');
  host.innerHTML = '';
  const vehicle = design.vehicle || {};
  const fields = [
    ['acute.vehicle_preset', textValue(vehicle.entity_id)],
    ['acute.vehicle_name', textValue(vehicle.name)],
    ['acute.vehicle_source', labelValue('acute.vehicle_source', vehicle.source || '', '手工')],
    ['acute.vehicle_concentration',
      vehicle.concentration == null
        ? '—'
        : `${vehicle.concentration} ${vehicle.unit || ''}`.trim()],
  ];
  fields.forEach(([code, value]) => host.appendChild(readonlyField({ code, value }).wrap));
}

function renderButtons() {
  const host = $('acute-actions');
  host.innerHTML = '';
  const check = el('button', term('acute.check', '检查判据'));
  check.type = 'button';
  check.addEventListener('click', () => checkNow(true));
  host.appendChild(check);

  const reload = el('button', term('acute.reload', '重新载入'), 'secondary');
  reload.type = 'button';
  reload.addEventListener('click', load);
  host.appendChild(reload);

  /* b-746：急性 probit / LC50 的两块宽表录入入口（与设计无关，保留）。 */
  const probit = el('button', term('acute.probit', 'LC50分析'), 'secondary');
  probit.type = 'button';
  probit.addEventListener('click', openProbitDialog);
  host.appendChild(probit);
}

/* ---------------- 判据提示区 ---------------- */
const RULE_LABELS = {
  'TG202-14-02': 'acute.rule_14_02',
  'TG202-14-03': 'acute.rule_14_03',
  'TG202-16-01A': 'acute.rule_16_01a',
  'TG202-16-01B': 'acute.rule_16_01b',
};

function ruleLabel(ruleId) {
  return term(RULE_LABELS[ruleId], ruleId);
}

function renderApplicability(data) {
  const host = $('acute-applicability');
  if (!host) return;
  host.innerHTML = '';
  const defaults = data.not_applicable_default || [];
  if (!defaults.length) return;
  const enabled = new Set(data.enabled_rules || []);
  host.appendChild(el('h3', term('acute.applicability', '判据适用性')));
  defaults.forEach((ruleId) => {
    const row = el('div', null, 'applicability-row');
    row.dataset.rule = ruleId;
    row.textContent =
      `${ruleId} · ${ruleLabel(ruleId)} — ` +
      (enabled.has(ruleId)
        ? term('acute.enabled')
        : term('acute.not_applicable', '不适用')) +
      `（${term('acute.read_only')}）`;
    host.appendChild(row);
  });
}

function renderFindings(data) {
  const host = $('acute-findings');
  host.innerHTML = '';
  const findings = data.findings || [];
  const summary = acuteSummary(findings);
  const heading = el(
    'h3',
    `${term('acute.findings', '判据提示')} · ${summary.total}`,
  );
  host.appendChild(heading);
  host.appendChild(
    el(
      'p',
      app.msg('acute.l250_0', { active: summary.active, deferred: summary.deferred }) +
        app.msg('acute.l251_0', { notApplicable: summary.notApplicable }),
      'hint',
    ),
  );
  if (!findings.length) {
    host.appendChild(el('p', term('acute.findings_empty', '暂无提示'), 'empty-state'));
    return;
  }
  const overrides = data.overrides || {};
  acuteFindingGroups(findings).forEach((group) => {
    const details = document.createElement('details');
    details.className = 'acute-rule-group';
    details.open = !group.deferred && !group.notApplicable;
    const summaryEl = document.createElement('summary');
    summaryEl.textContent = `${group.ruleId} · ${group.items[0].source || ''}`;
    details.appendChild(summaryEl);
    group.items.forEach((item) => {
      const notApplicable = item.applicable === false;
      const box = el(
        'div',
        'acute-finding' +
          (item.deferred ? ' deferred' : '') +
          (notApplicable ? ' not-applicable' : ''),
      );
      box.appendChild(el('p', item.message));
      const meta = el('p', null, 'hint');
      const parts = [];
      if (item.user_value !== null && item.user_value !== undefined) {
        parts.push(`${term('acute.user_value', '你的值')}：${item.user_value}`);
      }
      if (item.reference_value !== null && item.reference_value !== undefined) {
        parts.push(`${term('acute.reference_value', '参考值')}：${item.reference_value}`);
      }
      if (item.ratio_or_delta) {
        parts.push(`${term('acute.ratio', '倍数或差值')}：${item.ratio_or_delta}`);
      }
      if (notApplicable) parts.push(term('acute.not_applicable', '不适用'));
      else if (item.deferred) parts.push(term('acute.deferred', '无法判定'));
      meta.textContent = parts.join(' · ');
      box.appendChild(meta);
      if (!item.deferred && !notApplicable
          && Object.prototype.hasOwnProperty.call(overrides, group.ruleId)) {
        /* b-776 / b-777：覆盖只读展示；编辑入口在**设计页**急性区块，
           这里读的是 design.acute_overrides（服务端从实验文件读回）。 */
        const reason = overrides[group.ruleId];
        box.appendChild(el(
          'p',
          `${term('acute.override', '覆盖')}：${typeof reason === 'string' && reason ? reason : '—'}`,
          'hint',
        ));
      }
      details.appendChild(box);
    });
    host.appendChild(details);
  });
}

function renderInlineHint(data) {
  const box = $('acute-inline-hint');
  if (!box) return;
  const findings = data.findings || [];
  const summary = acuteSummary(findings);
  if (!findings.length) {
    box.hidden = true;
    box.textContent = '';
    return;
  }
  box.hidden = false;
  const first = findings.slice(0, 2).map((item) => item.message);
  box.textContent =
    `${term('acute.inline_hint', '就地提示')}：共 ${summary.total} 条` +
    (summary.deferred ? app.msg('acute.l322_0', { deferred: summary.deferred }) : '') +
    (summary.notApplicable ? app.msg('acute.l323_0', { notApplicable: summary.notApplicable }) : '') +
    (first.length ? `；${first.join('；')}` : '');
}

/* ---------------- 检查（只读，b-776 不再有保存路径） ---------------- */
async function checkNow(showErrors) {
  if (!app.state.project || !app.state.exp) return;
  try {
    /* 只给 path + exp：服务端从实验文件读已存设计，本视图没有任何未保存输入。 */
    const body = await app.api(
      '/api/acute/check',
      app.postOptions({ path: app.state.project, exp: app.state.exp }),
    );
    renderApplicability(body.data);
    renderFindings(body.data);
    renderInlineHint(body.data);
    if (showErrors) showStatus('');
  } catch (err) {
    if (showErrors) showError(err.message || app.msg('acute.l341_0'));
  }
}

/* ---------------- probit / LC50 两块宽表录入（b-746） ---------------- */

/* 提交前校验的中文文案（code 由 probit_entry.mjs 的 validateProbitInput 给）。 */
const PROBIT_ISSUE_TEXT = {
  probit_series_required: 'shell.acute.probit_series_required',
  probit_series_same: 'shell.acute.probit_series_same',
  probit_dose_invalid: 'shell.acute.probit_dose_invalid',
  probit_dose_duplicate: 'shell.acute.probit_dose_duplicate',
  probit_cell_not_count: 'shell.acute.probit_cell_not_count',
  probit_tested_required: 'shell.acute.probit_tested_required',
  probit_tested_positive: 'shell.acute.probit_tested_positive',
  probit_dead_exceeds: 'shell.acute.probit_dead_exceeds',
  probit_need_three_doses: 'shell.acute.probit_need_three_doses',
};

function probitIssueText(issue) {
  const base = app.msg(PROBIT_ISSUE_TEXT[issue.code] || 'shell.acute.probit_incomplete');
  if (issue.code === 'probit_need_three_doses' && issue.count !== undefined) {
    return app.msg('acute.l363_0', { base: base, count: issue.count });
  }
  if (issue.dose !== undefined && issue.dose !== null && issue.dose !== '') {
    return app.msg('acute.l366_0', { base: base, dose: issue.dose });
  }
  return base;
}

function probitField(labelText, control, hintText) {
  const wrap = el('div', null, 'field');
  const label = el('label', labelText);
  if (control.id) label.htmlFor = control.id;
  wrap.appendChild(label);
  wrap.appendChild(control);
  if (hintText) wrap.appendChild(el('p', hintText, 'hint'));
  return wrap;
}

/* 行数默认取组内受试数（animals_per_group）；取不到回落到 1。 */
function probitRowCount(groups) {
  for (const group of groups || []) {
    const dose = Number(group && group.dose);
    const count = parseInt(group && group.animals_per_group, 10);
    if (Number.isFinite(dose) && dose > 0 && Number.isInteger(count) && count > 0) return count;
  }
  return 1;
}

function openProbitDialog() {
  openProbitEntry(hostRef, {
    groups: detail && detail.design ? detail.design.groups || [] : [],
  });
}

/**
 * 打开 LC50 两块宽表录入（b-773）：急性视图的「LC50分析」与记录树的
 * 「LC50结果录入」共用同一面板，不另写一套。
 *
 * options.groups：设计组（缺省按当前实验读取）；
 * options.linkedRecordId：预选关联的实验记录；
 * options.onDone：提交成功后的回调（记录视图用来刷新列表）。
 */
export async function openProbitEntry(host, options = {}) {
  if (host) hostRef = host;
  wireProbitDialog();
  const dialog = $('acute-probit-dialog');
  if (!dialog) return;
  let groups = options.groups;
  if (!Array.isArray(groups)) {
    groups = [];
    if (app.state.project && app.state.exp) {
      try {
        /* b-1092：LC50 录入的设计组经 design.read 服务读取。 */
        const snapshot = await getService('design.read').getDesign(app.state.exp, {
          path: app.state.project,
        });
        groups = (snapshot && Array.isArray(snapshot.groups) && snapshot.groups) || [];
      } catch (err) {
        groups = [];
      }
    }
  }
  probitState = {
    model: defaultWideTable(groups, { rowCount: probitRowCount(groups) }),
    ntestedSeries: term('acute.probit_ntested', '受试数'),
    ndeadSeries: term('acute.probit_ndead', '死亡数'),
    logBase: 10,
    level: 0.5,
  };
  probitLinkedRecord = options.linkedRecordId || '';
  probitOnDone = typeof options.onDone === 'function' ? options.onDone : null;
  await loadProbitRecords();
  const message = $('acute-probit-message');
  if (message) {
    message.textContent = '';
    message.className = 'muted';
  }
  renderProbitDialog();
  dialog.showModal();
}

/** 关联记录候选：同一实验的当前版本记录（取不到就只显示「不关联」）。 */
async function loadProbitRecords() {
  probitRecords = [];
  if (!app.state.project || !app.state.exp) return;
  try {
    /* b-1092：关联记录候选经 record.query 服务读取。 */
    const rows = await getService('record.query').list({
      path: app.state.project,
      exp: app.state.exp,
    });
    probitRecords = Array.isArray(rows) ? rows : [];
  } catch (err) {
    probitRecords = [];
  }
}

function probitTableHtml(titleText, kind) {
  const wrap = el('div', null, 'probit-table-wrap');
  wrap.appendChild(el('h4', titleText));
  if (!probitState.model.columns.length) {
    wrap.appendChild(el('p', app.msg('acute.l461_0'), 'hint'));
    return wrap;
  }
  const table = el('table', null, 'data-table probit-table');
  const thead = document.createElement('thead');
  const headRow = document.createElement('tr');
  headRow.appendChild(el('th', '#'));
  probitState.model.columns.forEach((column) => {
    headRow.appendChild(el('th', `${column.dose}${column.unit ? ` ${column.unit}` : ''}`));
  });
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = document.createElement('tbody');
  probitState.model.rows.forEach((row, rowIndex) => {
    const tr = document.createElement('tr');
    tr.appendChild(el('th', String(rowIndex + 1)));
    probitState.model.columns.forEach((column, colIndex) => {
      const td = el('td');
      const input = document.createElement('input');
      input.type = 'number';
      input.min = '0';
      input.step = '1';
      input.dataset.probit = kind;
      input.setAttribute('aria-label', app.msg('acute.l484_0', { titleText: titleText, dose: column.dose }));
      input.value = row[kind][colIndex] == null ? '' : String(row[kind][colIndex]);
      input.addEventListener('input', () => {
        row[kind][colIndex] = input.value;
        updateProbitPreview();
      });
      td.appendChild(input);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  });
  table.appendChild(tbody);
  wrap.appendChild(table);
  return wrap;
}

function renderProbitDialog() {
  const body = $('acute-probit-body');
  if (!body) return;
  body.innerHTML = '';
  const state = probitState;

  /* b-773：先选 / 确认关联哪篇实验记录（refs.records）——不关联也允许提交。 */
  const linkedSelect = document.createElement('select');
  linkedSelect.id = 'acute-probit-linked-record';
  const blankOption = document.createElement('option');
  blankOption.value = '';
  blankOption.textContent = app.term('acute.l511_0');
  linkedSelect.appendChild(blankOption);
  let linkedListed = !probitLinkedRecord;
  probitRecords.forEach((record) => {
    const option = document.createElement('option');
    option.value = record.record_id;
    option.textContent = `${record.summary || record.date || record.record_id}（${record.record_id}）`;
    if (record.record_id === probitLinkedRecord) linkedListed = true;
    linkedSelect.appendChild(option);
  });
  if (!linkedListed) {
    /* 预选的记录不在当前实验列表里时仍回显，避免静默改选择。 */
    const option = document.createElement('option');
    option.value = probitLinkedRecord;
    option.textContent = probitLinkedRecord;
    linkedSelect.appendChild(option);
  }
  linkedSelect.value = probitLinkedRecord || '';
  linkedSelect.addEventListener('change', () => {
    probitLinkedRecord = linkedSelect.value;
    updateProbitPreview();
  });
  body.appendChild(probitField(
    app.term('acute.l534_0'),
    linkedSelect,
    probitLinkedRecord
      ? app.msg('acute.l537_0')
      : app.msg('acute.l538_0'),
  ));

  const head = el('div', null, 'design-edit-grid');
  const ntestedSeries = document.createElement('input');
  ntestedSeries.id = 'acute-probit-ntested-series';
  ntestedSeries.value = state.ntestedSeries;
  ntestedSeries.addEventListener('input', () => {
    state.ntestedSeries = ntestedSeries.value;
    updateProbitPreview();
  });
  head.appendChild(probitField(
    `${term('acute.probit_ntested', '受试数')}名称`,
    ntestedSeries,
    app.msg('acute.l552_0'),
  ));

  const ndeadSeries = document.createElement('input');
  ndeadSeries.id = 'acute-probit-ndead-series';
  ndeadSeries.value = state.ndeadSeries;
  ndeadSeries.addEventListener('input', () => {
    state.ndeadSeries = ndeadSeries.value;
    updateProbitPreview();
  });
  head.appendChild(probitField(
    `${term('acute.probit_ndead', '死亡数')}名称`,
    ndeadSeries,
    app.msg('acute.l565_0'),
  ));

  const logBase = document.createElement('select');
  logBase.id = 'acute-probit-log-base';
  ['10', 'e'].forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = app.opt('acute.scale', value);
    logBase.appendChild(option);
  });
  logBase.value = String(state.logBase);
  logBase.addEventListener('change', () => {
    state.logBase = logBase.value;
  });
  head.appendChild(probitField(term('acute.probit_log_base', '对数底'), logBase));

  const level = document.createElement('input');
  level.id = 'acute-probit-level';
  level.type = 'number';
  level.min = '0';
  level.max = '1';
  level.step = '0.05';
  level.value = String(state.level);
  level.addEventListener('input', () => {
    state.level = level.value;
  });
  head.appendChild(probitField(term('acute.probit_level', 'LC 水平'), level, '0–1，默认 0.5 即 LC50'));
  body.appendChild(head);

  body.appendChild(el(
    'p',
    app.msg('acute.l597_0'),
    'hint',
  ));
  body.appendChild(probitTableHtml(term('acute.probit_ntested', '受试数') + '表', 'ntested'));
  body.appendChild(probitTableHtml(term('acute.probit_ndead', '死亡数') + '表', 'ndead'));

  const rowButtons = el('div', null, 'row');
  const addRow = el('button', app.term('acute.l604_0'), 'secondary mini-btn');
  addRow.type = 'button';
  addRow.addEventListener('click', () => {
    state.model = addWideRow(state.model);
    renderProbitDialog();
  });
  const removeRow = el('button', app.term('acute.l610_0'), 'secondary mini-btn');
  removeRow.type = 'button';
  removeRow.addEventListener('click', () => {
    state.model = removeWideRow(state.model);
    renderProbitDialog();
  });
  rowButtons.appendChild(addRow);
  rowButtons.appendChild(removeRow);
  body.appendChild(rowButtons);

  updateProbitPreview();
}

function updateProbitPreview() {
  if (!probitState) return;
  const preview = $('acute-probit-preview');
  if (preview) {
    const parts = collectWideTable(probitState.model)
      .filter((cell) => cell.testedFilled > 0 || cell.deadFilled > 0)
      .map((cell) => `${cell.dose}${cell.unit ? ` ${cell.unit}` : ''}：`
        + app.msg('acute.l630_0', { ntested: cell.ntested, ndead: cell.ndead }));
    preview.textContent = parts.length
      ? app.msg('acute.l632_0', { join: parts.join('；') })
      : app.msg('acute.l633_0');
  }
  const message = $('acute-probit-message');
  if (message) {
    const issues = validateProbitInput(probitState.model, {
      ntestedSeries: probitState.ntestedSeries,
      ndeadSeries: probitState.ndeadSeries,
    });
    message.textContent = issues.length ? issues.map(probitIssueText).join('；') : '';
    message.className = 'muted' + (issues.length ? ' error' : '');
  }
}

function openProbitResult(host, analysisId, recordId) {
  const key = resultTabKey('probit', [recordId]);
  const title = resultTabTitle(term('acute.probit', 'LC50分析'), 'probit 输入');
  const tabs = host.shell && Array.isArray(host.shell.tabs) ? host.shell.tabs : [];
  host.activateView('analysis-result', {
    ...resultTabOpenOptions(tabs, key, title),
    analysisId,
  });
}

async function runProbit() {
  if (!hostRef || !probitState) return;
  const message = $('acute-probit-message');
  const fail = (text) => {
    if (message) {
      message.textContent = text;
      message.className = 'muted error';
    }
  };
  const state = probitState;
  const issues = validateProbitInput(state.model, {
    ntestedSeries: state.ntestedSeries,
    ndeadSeries: state.ndeadSeries,
  });
  if (issues.length) {
    fail(issues.map(probitIssueText).join('；'));
    return;
  }
  if (!app.state.project || !app.state.exp) {
    fail(app.msg('acute.l675_0'));
    return;
  }
  const rows = expandToLongRows(state.model, {
    ntestedSeries: state.ntestedSeries,
    ndeadSeries: state.ndeadSeries,
  });
  const params = buildProbitParams({
    ntestedSeries: state.ntestedSeries,
    ndeadSeries: state.ndeadSeries,
    doseColumn: 'group',
    logBase: state.logBase,
    level: state.level,
    figure: true,
  });
  const dialog = $('acute-probit-dialog');
  const runButton = $('acute-probit-run');
  if (runButton) runButton.disabled = true;
  if (message) {
    message.textContent = app.msg('acute.l694_0');
    message.className = 'muted';
  }
  try {
    const linkedRecord = probitLinkedRecord;
    const added = await app.api('/api/records/add', app.postOptions({
      path: app.state.project,
      experiment: app.state.exp,
      kind: 'general',
      date: new Date().toISOString().slice(0, 10),
      summary: app.msg('acute.l704_0'),
      rows,
      /* b-773：结果录入关联到某篇实验记录（S4）；未选则空数组，允许先录后补。 */
      refs: { records: linkedRecord ? [linkedRecord] : [] },
    }));
    const recordId = added && added.data ? added.data.record_id : '';
    if (!recordId) throw new Error(app.msg('acute.l710_0'));
    const run = await app.api('/api/analysis/run', app.postOptions({
      path: app.state.project,
      exp: app.state.exp,
      method: 'probit',
      record_ids: [recordId],
      params,
    }));
    const data = (run && run.data) || {};
    if (dialog) dialog.close();
    openProbitResult(hostRef, data.analysis_id, recordId);
    const linkedNote = linkedRecord ? app.msg('acute.l721_0', { linkedRecord: linkedRecord }) : app.msg('acute.l721_1');
    const doneText = app.msg('acute.l722_0', { analysis_id: data.analysis_id, linkedNote: linkedNote });
    showStatus(doneText);
    /* 从记录树的「LC50结果录入」进来时急性页不可见，状态栏也给一条。 */
    if (app.showStatus) app.showStatus(doneText, false);
    if (probitOnDone) {
      const callback = probitOnDone;
      probitOnDone = null;
      callback();
    }
  } catch (error) {
    fail(app.msg('acute.l732_0', { message: error.message }));
  } finally {
    if (runButton) runButton.disabled = false;
  }
}

function wireProbitDialog() {
  if (probitWired) return;
  const run = $('acute-probit-run');
  if (run) run.addEventListener('click', () => { runProbit(); });
  probitWired = true;
}

/* ---------------- 载入 ---------------- */
export async function load() {
  const empty = $('acute-empty');
  const content = $('acute-content');
  if (!app.state.project || !app.state.exp) {
    empty.hidden = false;
    content.hidden = true;
    return;
  }
  empty.hidden = true;
  content.hidden = false;
  showError('');
  try {
    /* b-1092：急性视图设计经 design.read 服务读取（快照保留 detail 兼容字段）。 */
    detail = await getService('design.read').getDesign(app.state.exp, {
      path: app.state.project,
    });
    const design = detail.design || {};
    renderFields(design);
    renderVehicle(design);
    renderGroups(design.groups || []);
    renderButtons();
    await checkNow(false);
  } catch (err) {
    app.handleError(err);
  }
}

export function open(host) {
  if (host) hostRef = host;
  wireProbitDialog();
  load();
}
