/* 环境暴露基准视图（b-425）。
 * 换算一律走 /api/exposure/*（服务端调用 core），前端只做输入收集与中文渲染。
 * 基准库里的 DOI 三态分开展示；经验式标出处、适用域与核验状态。 */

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

let baselines = [];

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

function showError(message) {
  const box = $('exposure-error');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
}

function emptyDetail(text) {
  const box = $('exposure-detail');
  box.className = 'empty-state';
  box.innerHTML = '';
  box.appendChild(el('p', text));
  box.appendChild(el('p', app.msg('exposure.l58_0'), 'hint'));
}

function doiBadge(entry) {
  const state = entry.doi_state || 'unchecked';
  const badge = el('span', app.opt('exposure.doi_status', state, app.term('exposure.l63_0')), 'badge ' + (DOI_CLASS[state] || 'doi-muted'));
  return badge;
}

function renderBaselineDetail(entry) {
  const box = $('exposure-detail');
  box.className = 'exposure-card';
  box.innerHTML = '';
  box.appendChild(el('h3', (entry.compound && entry.compound.name) || entry.id));
  const rows = [
    [app.term('exposure.l73_0'), app.opt('exposure.medium', entry.medium, entry.medium)],
    [app.term('exposure.conc'), `${number(entry.concentration)} ${entry.unit || ''}`],
    [app.term('exposure.l75_0'), app.opt('exposure.basis', entry.basis, '—')],
    [app.term('exposure.l76_0'), entry.site || '—'],
    [app.term('exposure.l77_0'), entry.sampled_at || '—'],
    [app.term('exposure.l78_0'), entry.doi || app.term('exposure.l78_1')],
  ];
  const list = el('dl', null, 'meta-list');
  rows.forEach(([key, value]) => {
    list.appendChild(el('dt', key));
    list.appendChild(el('dd', value));
  });
  box.appendChild(list);
  const doiLine = el('p', app.term('exposure.l86_0'), 'hint');
  doiLine.appendChild(doiBadge(entry));
  box.appendChild(doiLine);
}

function doiStateLabel(record) {
  if (!record || !record.verdict) return app.term('exposure.l92_0');
  return app.hasOpt('exposure.doi_status', record.verdict) ? app.opt('exposure.doi_status', record.verdict) : app.term('exposure.l93_0');
}

function doiStateClass(record) {
  if (!record || !record.verdict) return 'doi-muted';
  const key = { exists: 'verified', not_found: 'not_registered', error: 'unknown' }[record.verdict];
  return DOI_CLASS[key] || 'doi-warn';
}

function renderResult(data) {
  const box = $('exposure-detail');
  box.className = 'exposure-card';
  box.innerHTML = '';
  const base = data.base || {};
  box.appendChild(el('h3', app.msg('exposure.l107_0', { concentration: number(base.concentration), unit: base.unit || '' })));

  const meta = el('dl', null, 'meta-list');
  /* b-968：教程锚点挂在换算结果明细上，而不是恒存在的空态容器
   * #exposure-detail 上——没点过「换算」时它不存在，教程才会自然触发
   * missingCallout（『先选基准并换算』）。 */
  meta.dataset.tour = 'tour-exposure-detail';
  const add = (key, value) => {
    meta.appendChild(el('dt', key));
    meta.appendChild(el('dd', value));
  };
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

function currentBaseline() {
  const select = $('exposure-baseline');
  if (!select || !select.value) return null;
  return baselines.find((item) => item.id === select.value) || null;
}

function fillBaselines() {
  const select = $('exposure-baseline');
  if (!select) return;
  select.innerHTML = '';
  if (!baselines.length) {
    select.appendChild(el('option', app.term('exposure.l188_0'), ''));
    select.disabled = true;
    return;
  }
  select.disabled = false;
  baselines.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.id;
    const name = (item.compound && item.compound.name) || item.id;
    option.textContent = `${name} · ${app.opt('exposure.medium', item.medium, item.medium)} · ${number(item.concentration)} ${item.unit}`;
    select.appendChild(option);
  });
  renderBaselineDetail(baselines[0]);
}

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

function filterQuery() {
  const params = { path: app.state.project };
  const site = $('exposure-filter-site') ? $('exposure-filter-site').value.trim() : '';
  const after = $('exposure-filter-after') ? $('exposure-filter-after').value.trim() : '';
  const before = $('exposure-filter-before') ? $('exposure-filter-before').value.trim() : '';
  if (site) params.site = site;
  if (after) params.sampled_after = after;
  if (before) params.sampled_before = before;
  return params;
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
  if (app.state.exp) select.value = app.state.exp;
}

export async function reload() {
  showError('');
  if (!app.state.project) {
    baselines = [];
    fillBaselines();
    emptyDetail(app.msg('exposure.l252_0'));
    return;
  }
  try {
    const [found, methods] = await Promise.all([
      app.api(app.withQuery('/api/exposure/baselines', filterQuery())),
      app.api('/api/exposure/methods'),
    ]);
    baselines = found.data || [];
    fillMethods(methods.data || {});
    fillExperiments();
    fillBaselines();
  } catch (err) {
    baselines = [];
    fillBaselines();
    emptyDetail(app.msg('exposure.l267_0'));
    showError(err.message || app.msg('exposure.l268_0'));
  }
}

async function convert() {
  const baseline = currentBaseline();
  if (!baseline) {
    showError(app.msg('exposure.l275_0'));
    return;
  }
  showError('');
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
    showError(err.message || app.msg('exposure.l295_0'));
  }
}

async function referenceBaseline(target) {
  const baseline = currentBaseline();
  if (!baseline) {
    showError(app.msg('exposure.l302_0'));
    return;
  }
  const payload = { path: app.state.project, baseline_id: baseline.id };
  if (target === 'experiment') {
    const select = $('exposure-ref-exp');
    const expId = select ? select.value : '';
    if (!expId) {
      showError(app.msg('exposure.l310_0'));
      return;
    }
    payload.exp_id = expId;
  }
  showError('');
  try {
    const body = await app.api('/api/exposure/baseline-ref', app.postOptions(payload));
    const ref = (body.data && body.data.ref) || {};
    const where = target === 'experiment' ? app.msg('exposure.l319_0', { exp_id: payload.exp_id }) : app.term('exposure.l319_1');
    const box = $('exposure-detail');
    box.className = 'exposure-card';
    box.innerHTML = '';
    box.appendChild(el('h3', app.msg('exposure.l323_0', { where: where })));
    box.appendChild(el('p', app.msg('exposure.l324_0', { id: ref.id || baseline.id, concentration: number(ref.concentration), unit: ref.unit || '' })));
    box.appendChild(el('p', app.msg('exposure.l325_0'), 'hint'));
  } catch (err) {
    showError(err.message || app.msg('exposure.l327_0'));
  }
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
    await app.api('/api/exposure/baseline', app.postOptions(payload));
    showError('');
    await reload();
  } catch (err) {
    showError(err.message || app.msg('exposure.l348_0'));
  }
}

export function open() {
  mount();
  reload();
}

let mounted = false;

function mount() {
  if (mounted) return;
  mounted = true;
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
  const select = $('exposure-baseline');
  if (select) {
    select.addEventListener('change', () => {
      const item = currentBaseline();
      if (item) renderBaselineDetail(item);
    });
  }
  const reloadButton = $('exposure-reload');
  if (reloadButton) reloadButton.addEventListener('click', reload);
  const convertButton = $('exposure-convert');
  if (convertButton) convertButton.addEventListener('click', convert);
  const filterButton = $('exposure-filter-apply');
  if (filterButton) filterButton.addEventListener('click', reload);
  const refApply = $('exposure-ref-apply');
  if (refApply) refApply.addEventListener('click', () => referenceBaseline('experiment'));
  const refStudy = $('exposure-ref-study');
  if (refStudy) refStudy.addEventListener('click', () => referenceBaseline('study'));
}
