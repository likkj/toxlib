/* 环境暴露四合一拆分（b-1051，原 b-425 单页视图拆为四个单一职责视图）。
 * - 登记 exposure-register：只登记表单 + 共享库提示/去设置 + 结果
 * - 数据库 exposure：只读筛选 / 列表 / 详情（保留旧 view id / section 兼容）
 * - 换算 exposure-convert：基准选择 + 参数 + 换算结果
 * - 引用 exposure-reference：基准 / 实验选择 + 引用到实验 / 项目
 * 所有请求一律走 /api/exposure/*；前端只做输入收集与中文渲染。 */

import * as app from './app.js';
import { mountUnitField } from './unit_field.js';

const $ = (id) => document.getElementById(id);

/* b-906：介质 / 基准 / DOI 状态的显示名迁到 options.json（机器码不动），用 app.opt 取。 */
const DOI_CLASS = {
  verified: 'doi-ok',
  not_registered: 'doi-bad',
  unknown: 'doi-warn',
  unchecked: 'doi-muted',
};

const state = {
  selectedBaselineId: null,
  database: [],
  convert: [],
  reference: [],
};

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function number(value) {
  if (value === null || value === undefined || value === '') return '—';
  const numeric = Number(value);
  return Number.isFinite(numeric) ? String(Math.round(numeric * 1e12) / 1e12) : String(value);
}

function layerText(layer) {
  if (layer === 'shared') return '共享库';
  if (layer === 'project') return '项目内';
  if (layer === 'builtin') return '内置';
  return layer || '—';
}

function setError(id, message) {
  const box = $(id);
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
}

function showRegisterError(message) { setError('exposure-register-error', message); }
function showDatabaseError(message) { setError('exposure-error', message); }
function showConvertError(message) { setError('exposure-convert-error', message); }
function showRefError(message) { setError('exposure-ref-error', message); }

function emptyBox(id, text, hint) {
  const box = $(id);
  if (!box) return;
  box.className = 'empty-state';
  box.innerHTML = '';
  box.appendChild(el('p', text));
  if (hint) box.appendChild(el('p', hint, 'hint'));
}

/* ---------------- 渲染：基准详情 / 换算结果 ---------------- */

function doiBadge(entry) {
  const doiState = entry.doi_state || 'unchecked';
  return el(
    'span',
    app.opt('exposure.doi_status', doiState, app.term('exposure.l63_0')),
    'badge ' + (DOI_CLASS[doiState] || 'doi-muted'),
  );
}

function appendMetaRow(list, key, value) {
  list.appendChild(el('dt', key));
  list.appendChild(el('dd', value));
}

function renderBaselineDetail(entry) {
  const box = $('exposure-detail');
  if (!box) return;
  box.className = 'exposure-card';
  box.innerHTML = '';
  box.appendChild(el('h3', (entry.compound && entry.compound.name) || entry.id));
  const list = el('dl', null, 'meta-list');
  appendMetaRow(list, '基准编号', entry.id || '—');
  appendMetaRow(list, app.term('exposure.l73_0'), app.opt('exposure.medium', entry.medium, entry.medium));
  appendMetaRow(list, app.term('exposure.conc'), `${number(entry.concentration)} ${entry.unit || ''}`);
  appendMetaRow(list, app.term('exposure.l75_0'), app.opt('exposure.basis', entry.basis, '—'));
  appendMetaRow(list, app.term('exposure.l76_0'), entry.site || '—');
  appendMetaRow(list, app.term('exposure.l77_0'), entry.sampled_at || '—');
  appendMetaRow(list, app.term('exposure.l78_0'), entry.doi || app.term('exposure.l78_1'));
  if (entry.layer) appendMetaRow(list, '写入层', layerText(entry.layer));
  if (entry.notes) appendMetaRow(list, '说明', entry.notes);
  box.appendChild(list);
  const doiLine = el('p', app.term('exposure.l86_0'), 'hint');
  doiLine.appendChild(doiBadge(entry));
  box.appendChild(doiLine);
}

function doiStateLabel(record) {
  if (!record || !record.verdict) return app.term('exposure.l92_0');
  return app.hasOpt('exposure.doi_status', record.verdict)
    ? app.opt('exposure.doi_status', record.verdict)
    : app.term('exposure.l93_0');
}

function doiStateClass(record) {
  if (!record || !record.verdict) return 'doi-muted';
  const key = { exists: 'verified', not_found: 'not_registered', error: 'unknown' }[record.verdict];
  return DOI_CLASS[key] || 'doi-warn';
}

function renderResult(data) {
  const box = $('exposure-convert-result');
  if (!box) return;
  box.className = 'exposure-card';
  box.innerHTML = '';
  const base = data.base || {};
  box.appendChild(el('h3', app.msg('exposure.l107_0', { concentration: number(base.concentration), unit: base.unit || '' })));

  const meta = el('dl', null, 'meta-list');
  /* b-968：教程锚点挂在换算结果明细上，而不是恒存在的空态容器上——
   * 没点过「换算」时它不存在，教程才会自然触发 missingCallout（『先选基准并换算』）。 */
  meta.dataset.tour = 'tour-exposure-detail';
  const add = (key, value) => appendMetaRow(meta, key, value);
  add(app.term('exposure.l114_0'), app.opt('exposure.medium', base.medium, base.medium || '—'));
  if (data.partition) {
    add(app.term('exposure.l116_0'), `${number(data.partition.kd_l_per_kg)} L/kg`);
    add(app.term('exposure.l117_0'), `${number(data.partition.c_free)} ${data.partition.c_free_unit}`);
    add(app.term('exposure.l118_0'), `${number(data.partition.c_total)} ${data.partition.c_total_unit}`);
    if (data.partition.c_free_umol_per_l !== null) {
      add(app.term('exposure.l120_0'), `${number(data.partition.c_free_umol_per_l)} µmol/L`);
    }
  }
  const input = data.input || {};
  if (input.logkow !== null && input.logkow !== undefined) {
    add('logKow', number(input.logkow));
  }
  box.appendChild(meta);

  if (input.logkow_doi) {
    const line = el('p', app.msg('exposure.l130_0'), 'hint');
    line.appendChild(el('span', input.logkow_doi.doi, ''));
    line.appendChild(el('span', doiStateLabel(input.logkow_doi), 'badge ' + doiStateClass(input.logkow_doi)));
    box.appendChild(line);
  }

  if (data.method) {
    const method = data.method;
    const line = el('p', null, 'method-line');
    line.appendChild(el('strong', `${method.compound_class}：${method.expression}`));
    const badge = el(
      'span',
      method.verified ? app.term('exposure.l142_0') : app.term('exposure.l142_1'),
      'badge ' + (method.verified ? 'doi-ok' : 'doi-warn'),
    );
    line.appendChild(badge);
    box.appendChild(line);
    box.appendChild(el('p', app.msg('exposure.l147_0', { doi: method.doi }), 'hint'));
    if (method.note) box.appendChild(el('p', method.note, 'hint'));
  }

  const levels = el('table', null, 'exposure-levels');
  const head = el('tr');
  head.appendChild(el('th', app.term('exposure.l153_0')));
  head.appendChild(el('th', app.term('exposure.l154_0')));
  levels.appendChild(head);
  (data.levels || []).forEach((item) => {
    const row = el('tr');
    row.appendChild(el('td', `${number(item.factor)}×`));
    row.appendChild(el('td', `${number(item.concentration)} ${item.unit || ''}`));
    levels.appendChild(row);
  });
  box.appendChild(levels);

  const citation = data.basis_citation || {};
  box.appendChild(
    el('p', app.msg('exposure.l166_0', { message: citation.message || app.term('exposure.l166_90') }), 'hint'),
  );
  if (data.level_doi) {
    const line = el('p', app.term('exposure.l169_0'), 'hint');
    line.appendChild(el('span', data.level_doi.doi, ''));
    line.appendChild(el('span', doiStateLabel(data.level_doi), 'badge ' + doiStateClass(data.level_doi)));
    box.appendChild(line);
  }
  if (data.record_id) box.appendChild(el('p', app.msg('exposure.l174_0', { record_id: data.record_id }), 'hint'));
}

/* ---------------- ① 环境暴露登记 ---------------- */

async function refreshRegisterHint() {
  const hint = $('exposure-config-hint');
  if (!hint) return;
  try {
    const body = await app.api('/api/settings/effective');
    const configured = Boolean(body.data && body.data.shared_library_configured);
    hint.hidden = configured;
  } catch (err) {
    hint.hidden = true;
  }
}

function renderRegisterResult(body) {
  const box = $('exposure-register-result');
  if (!box) return;
  const data = (body && body.data) || {};
  const baseline = data.baseline || {};
  const warnings = (body && body.warnings) || [];
  box.className = 'exposure-card';
  box.innerHTML = '';
  const name = (baseline.compound && baseline.compound.name) || baseline.id || '—';
  box.appendChild(el('h3', `${name} · 已登记`));
  box.appendChild(el('p', `基准编号：${baseline.id || '—'}`));
  box.appendChild(el('p', `写入层：${layerText(data.layer)}`));
  warnings.forEach((warning) => {
    box.appendChild(el('p', warning.message || app.term('exposure.pending_verification'), 'hint'));
  });
  box.appendChild(el('p', '已写入环境基准库，可在环境暴露数据库查看。', 'hint'));
  const go = el('button', app.term('exposure.action.go_database', '去数据库'), 'link-btn');
  go.type = 'button';
  go.id = 'exposure-register-goto-db';
  go.addEventListener('click', () => {
    if (typeof app.state.onRequestView === 'function') app.state.onRequestView('exposure');
  });
  box.appendChild(go);
}

async function addBaseline() {
  const payload = {
    path: app.state.project,
    compound: $('exposure-add-compound').value,
    name: $('exposure-add-name').value,
    medium: $('exposure-add-medium').value,
    concentration: $('exposure-add-concentration') ? $('exposure-add-concentration').value : '',
    unit: $('exposure-add-unit') ? $('exposure-add-unit').value : '',
    site: $('exposure-add-site').value,
    sampled_at: $('exposure-add-date').value,
    doi: $('exposure-add-doi').value,
  };
  try {
    const body = await app.api('/api/exposure/baseline', app.postOptions(payload));
    showRegisterError('');
    const baseline = body.data && body.data.baseline;
    if (baseline && baseline.id) state.selectedBaselineId = baseline.id;
    renderRegisterResult(body);
  } catch (err) {
    showRegisterError(err.message || app.msg('exposure.l348_0'));
  }
}

export function openRegister() {
  mountRegister();
  refreshRegisterHint();
}

/* ---------------- ② 环境暴露数据库（只读） ---------------- */

function databaseQuery() {
  const params = { path: app.state.project };
  const site = $('exposure-filter-site') ? $('exposure-filter-site').value.trim() : '';
  const after = $('exposure-filter-after') ? $('exposure-filter-after').value.trim() : '';
  const before = $('exposure-filter-before') ? $('exposure-filter-before').value.trim() : '';
  if (site) params.site = site;
  if (after) params.sampled_after = after;
  if (before) params.sampled_before = before;
  return params;
}

function renderDatabaseTable() {
  const body = $('exposure-table-body');
  if (!body) return;
  body.innerHTML = '';
  if (!state.database.length) {
    const row = el('tr');
    const cell = el('td', app.term('exposure.l188_0'), 'hint');
    cell.colSpan = 6;
    row.appendChild(cell);
    body.appendChild(row);
    return;
  }
  state.database.forEach((item) => {
    const row = el('tr', null, 'exposure-row' + (item.id === state.selectedBaselineId ? ' selected' : ''));
    row.dataset.baselineId = item.id;
    const name = (item.compound && item.compound.name) || item.id;
    const cells = [
      name,
      app.opt('exposure.medium', item.medium, item.medium),
      `${number(item.concentration)} ${item.unit || ''}`,
      item.site || '—',
      item.sampled_at || '—',
    ];
    cells.forEach((text) => row.appendChild(el('td', text)));
    const doiCell = el('td');
    doiCell.appendChild(doiBadge(item));
    row.appendChild(doiCell);
    row.addEventListener('click', () => {
      state.selectedBaselineId = item.id;
      renderDatabaseTable();
      renderBaselineDetail(item);
    });
    body.appendChild(row);
  });
}

async function reloadDatabase() {
  showDatabaseError('');
  if (!app.state.project) {
    state.database = [];
    renderDatabaseTable();
    emptyBox('exposure-detail', app.msg('exposure.l252_0'), '');
    return;
  }
  try {
    const found = await app.api(app.withQuery('/api/exposure/baselines', databaseQuery()));
    state.database = found.data || [];
    if (!state.database.some((item) => item.id === state.selectedBaselineId)) {
      state.selectedBaselineId = state.database.length ? state.database[0].id : null;
    }
    renderDatabaseTable();
    const selected = state.database.find((item) => item.id === state.selectedBaselineId);
    if (selected) renderBaselineDetail(selected);
    else emptyBox('exposure-detail', '还没有选择基准', '调整筛选条件或先登记一条环境基准');
  } catch (err) {
    state.database = [];
    renderDatabaseTable();
    emptyBox('exposure-detail', app.msg('exposure.l267_0'), '');
    showDatabaseError(err.message || app.msg('exposure.l268_0'));
  }
}

function clearDatabaseFilters() {
  ['exposure-filter-site', 'exposure-filter-after', 'exposure-filter-before'].forEach((id) => {
    const input = $(id);
    if (input) input.value = '';
  });
  reloadDatabase();
}

export function open() {
  mountDatabase();
  reloadDatabase();
}

/* ---------------- ③ 环境暴露换算 ---------------- */

function fillMethods(body) {
  const select = $('exposure-method');
  if (!select) return;
  select.innerHTML = '';
  const first = document.createElement('option');
  first.value = '';
  first.textContent = app.term('exposure.l209_0');
  select.appendChild(first);
  (body.methods || []).forEach((method) => {
    const option = document.createElement('option');
    option.value = method.formula_id;
    option.textContent = `${method.compound_class} · ${method.expression}（${method.verified ? app.term('exposure.l214_90') : app.term('exposure.l214_91')}）`;
    select.appendChild(option);
  });
}

function fillConvertBaselines() {
  const select = $('exposure-baseline');
  if (!select) return;
  select.innerHTML = '';
  if (!state.convert.length) {
    select.appendChild(el('option', app.term('exposure.l188_0'), ''));
    select.disabled = true;
    state.selectedBaselineId = null;
    return;
  }
  select.disabled = false;
  state.convert.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.id;
    const name = (item.compound && item.compound.name) || item.id;
    option.textContent = `${name} · ${app.opt('exposure.medium', item.medium, item.medium)} · ${number(item.concentration)} ${item.unit}`;
    select.appendChild(option);
  });
  const preferred = state.convert.find((item) => item.id === state.selectedBaselineId);
  select.value = preferred ? preferred.id : state.convert[0].id;
  state.selectedBaselineId = select.value;
}

async function reloadConvert() {
  showConvertError('');
  if (!app.state.project) {
    state.convert = [];
    fillConvertBaselines();
    emptyBox('exposure-convert-result', app.msg('exposure.l252_0'), '');
    return;
  }
  try {
    const [found, methods] = await Promise.all([
      app.api(app.withQuery('/api/exposure/baselines', { path: app.state.project })),
      app.api('/api/exposure/methods'),
    ]);
    state.convert = found.data || [];
    fillMethods(methods.data || {});
    fillConvertBaselines();
  } catch (err) {
    state.convert = [];
    fillConvertBaselines();
    emptyBox('exposure-convert-result', app.msg('exposure.l267_0'), '');
    showConvertError(err.message || app.msg('exposure.l268_0'));
  }
}

async function convert() {
  const select = $('exposure-baseline');
  const baseline = state.convert.find((item) => item.id === (select ? select.value : ''));
  if (!baseline) {
    showConvertError(app.msg('exposure.l275_0'));
    return;
  }
  showConvertError('');
  const payload = {
    path: app.state.project,
    baseline_id: baseline.id,
    f_oc: $('exposure-foc').value,
    koc: $('exposure-koc').value,
    logkow: $('exposure-logkow').value,
    logkow_doi: $('exposure-logkow-doi') ? $('exposure-logkow-doi').value : '',
    method: $('exposure-method').value || null,
    doc: $('exposure-doc').value,
    multipliers: $('exposure-multipliers').value,
    level_doi: $('exposure-level-doi') ? $('exposure-level-doi').value : '',
  };
  try {
    const body = await app.api('/api/exposure/convert', app.postOptions(payload));
    renderResult(body.data || {});
  } catch (err) {
    showConvertError(err.message || app.msg('exposure.l295_0'));
  }
}

export function openConvert() {
  mountConvert();
  reloadConvert();
}

/* ---------------- ④ 环境暴露引用 ---------------- */

function fillRefBaselines() {
  const select = $('exposure-ref-baseline');
  if (!select) return;
  select.innerHTML = '';
  if (!state.reference.length) {
    select.appendChild(el('option', app.term('exposure.l188_0'), ''));
    select.disabled = true;
    state.selectedBaselineId = null;
    return;
  }
  select.disabled = false;
  state.reference.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.id;
    const name = (item.compound && item.compound.name) || item.id;
    option.textContent = `${name} · ${app.opt('exposure.medium', item.medium, item.medium)} · ${number(item.concentration)} ${item.unit}`;
    select.appendChild(option);
  });
  const preferred = state.reference.find((item) => item.id === state.selectedBaselineId);
  select.value = preferred ? preferred.id : state.reference[0].id;
  state.selectedBaselineId = select.value;
}

function fillExperiments() {
  const select = $('exposure-ref-exp');
  if (!select) return;
  select.innerHTML = '';
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = app.msg('exposure.l236_0');
  select.appendChild(blank);
  (app.state.exps || []).forEach((exp) => {
    const option = document.createElement('option');
    option.value = exp.exp_id;
    option.textContent = exp.title || exp.exp_id;
    select.appendChild(option);
  });
  const ids = (app.state.exps || []).map((exp) => exp.exp_id);
  if (app.state.exp && ids.includes(app.state.exp)) select.value = app.state.exp;
  else if (ids.length) select.value = ids[0];
}

async function reloadReference() {
  showRefError('');
  if (!app.state.project) {
    state.reference = [];
    fillRefBaselines();
    fillExperiments();
    emptyBox('exposure-ref-result', app.msg('exposure.l252_0'), '');
    return;
  }
  try {
    const found = await app.api(app.withQuery('/api/exposure/baselines', { path: app.state.project }));
    state.reference = found.data || [];
    fillRefBaselines();
    fillExperiments();
  } catch (err) {
    state.reference = [];
    fillRefBaselines();
    fillExperiments();
    showRefError(err.message || app.msg('exposure.l268_0'));
  }
}

async function referenceBaseline(target) {
  const select = $('exposure-ref-baseline');
  const baseline = state.reference.find((item) => item.id === (select ? select.value : ''));
  if (!baseline) {
    showRefError(app.msg('exposure.l302_0'));
    return;
  }
  const payload = { path: app.state.project, baseline_id: baseline.id };
  if (target === 'experiment') {
    const expSelect = $('exposure-ref-exp');
    const expId = expSelect ? expSelect.value : '';
    if (!expId) {
      showRefError(app.msg('exposure.l310_0'));
      return;
    }
    payload.exp_id = expId;
  }
  showRefError('');
  try {
    const body = await app.api('/api/exposure/baseline-ref', app.postOptions(payload));
    const ref = (body.data && body.data.ref) || {};
    const where = target === 'experiment' ? app.msg('exposure.l319_0', { exp_id: payload.exp_id }) : app.term('exposure.l319_1');
    const box = $('exposure-ref-result');
    box.className = 'exposure-card';
    box.innerHTML = '';
    box.appendChild(el('h3', app.msg('exposure.l323_0', { where: where })));
    box.appendChild(el('p', app.msg('exposure.l324_0', { id: ref.id || baseline.id, concentration: number(ref.concentration), unit: ref.unit || '' })));
    box.appendChild(el('p', app.msg('exposure.l325_0'), 'hint'));
  } catch (err) {
    showRefError(err.message || app.msg('exposure.l327_0'));
  }
}

export function openReference() {
  mountReference();
  reloadReference();
}

/* ---------------- 事件绑定（每页只绑一次） ---------------- */

let registerMounted = false;
let databaseMounted = false;
let convertMounted = false;
let referenceMounted = false;

function mountRegister() {
  if (registerMounted) return;
  registerMounted = true;
  mountUnitField($('exposure-add-conc-host'), {
    fieldCode: 'exposure.conc',
    inputId: 'exposure-add-concentration',
    unitId: 'exposure-add-unit',
    unitLabelCode: 'exposure.conc_unit',
    optionsCode: 'exposure.units',
    placeholder: '42.5',
    defaultUnit: 'ug/kg dw',
  });
  const addButton = $('exposure-add');
  if (addButton) addButton.addEventListener('click', addBaseline);
  const settings = $('exposure-open-settings');
  if (settings) {
    settings.addEventListener('click', () => {
      if (typeof app.state.onRequestSettings === 'function') app.state.onRequestSettings('storage');
    });
  }
}

function mountDatabase() {
  if (databaseMounted) return;
  databaseMounted = true;
  const filterButton = $('exposure-filter-apply');
  if (filterButton) filterButton.addEventListener('click', reloadDatabase);
  const clearButton = $('exposure-filter-clear');
  if (clearButton) clearButton.addEventListener('click', clearDatabaseFilters);
}

function mountConvert() {
  if (convertMounted) return;
  convertMounted = true;
  const select = $('exposure-baseline');
  if (select) {
    select.addEventListener('change', () => {
      state.selectedBaselineId = select.value;
    });
  }
  const reloadButton = $('exposure-reload');
  if (reloadButton) reloadButton.addEventListener('click', reloadConvert);
  const convertButton = $('exposure-convert');
  if (convertButton) convertButton.addEventListener('click', convert);
}

function mountReference() {
  if (referenceMounted) return;
  referenceMounted = true;
  const select = $('exposure-ref-baseline');
  if (select) {
    select.addEventListener('change', () => {
      state.selectedBaselineId = select.value;
    });
  }
  const refApply = $('exposure-ref-apply');
  if (refApply) refApply.addEventListener('click', () => referenceBaseline('experiment'));
  const refStudy = $('exposure-ref-study');
  if (refStudy) refStudy.addEventListener('click', () => referenceBaseline('study'));
}
