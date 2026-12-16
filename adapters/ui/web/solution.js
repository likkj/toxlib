/* 溶液配制视图（b-404）：母液配制 / 浓度换算 / 稀释。
 * 计算一律走 /api/solution/*（服务端调用 core），前端只做输入收集与中文渲染。 */

import * as app from './app.js';
import { fillUnitOptions, mountUnitField } from './unit_field.js';
import { getService } from './services.mjs';

const $ = (id) => document.getElementById(id);

const MODES = ['prepare', 'convert', 'dilute'];

/* b-408：从试剂库带参后，哪些字段算「由库带出」；用户手改过的不再覆盖。 */
const REAGENT_DRIVEN = [
  { key: 'conc', input: 'solution-conc', unit: 'solution-conc-unit' },
  { key: 'volume', input: 'solution-volume', unit: 'solution-volume-unit' },
  { key: 'solvent', input: 'solution-solvent' },
];

/* b-692：内置 Water 的选项值；助溶剂从化合物库选，不含 Water。 */
const WATER_VALUE = '__water__';
const reagentManual = new Set();
/** 当前值确实来自试剂库的字段；只有这些字段的手改才需要「不覆盖」。 */
const reagentOrigin = new Set();
let selectedReagent = null;

/* b-407：数值 + 单位控件的挂载点（顺序即界面顺序，单位下拉紧跟在数字框右侧）。 */
const UNIT_FIELDS = [
  {
    host: 'solution-conc-host',
    fieldCode: 'solution.conc',
    inputId: 'solution-conc',
    unitId: 'solution-conc-unit',
    unitLabelCode: 'solution.conc_unit',
    optionsCode: 'solution.units.concentration',
    placeholder: '1',
    defaultUnit: 'mg/ml',
  },
  {
    host: 'solution-volume-host',
    fieldCode: 'solution.volume',
    inputId: 'solution-volume',
    unitId: 'solution-volume-unit',
    unitLabelCode: 'solution.volume_unit',
    optionsCode: 'solution.units.volume',
    placeholder: '10',
    defaultUnit: 'ml',
  },
  {
    host: 'solution-conv-value-host',
    fieldCode: 'solution.conv_value',
    inputId: 'solution-conv-value',
    unitId: 'solution-conv-from',
    unitLabelCode: 'solution.conv_from',
    optionsCode: 'solution.units.concentration',
    placeholder: '1',
    defaultUnit: 'M',
  },
  {
    host: 'solution-stock-conc-host',
    fieldCode: 'solution.stock_conc',
    inputId: 'solution-stock-conc',
    unitId: 'solution-stock-unit',
    unitLabelCode: 'solution.stock_unit',
    optionsCode: 'solution.units.concentration',
    placeholder: '1',
    defaultUnit: 'M',
  },
  {
    host: 'solution-target-conc-host',
    fieldCode: 'solution.target_conc',
    inputId: 'solution-target-conc',
    unitId: 'solution-target-unit',
    unitLabelCode: 'solution.target_unit',
    optionsCode: 'solution.units.concentration',
    placeholder: '0.1',
    defaultUnit: 'M',
  },
  {
    host: 'solution-dilute-volume-host',
    fieldCode: 'solution.volume',
    inputId: 'solution-dilute-volume',
    unitId: 'solution-dilute-volume-unit',
    unitLabelCode: 'solution.volume_unit',
    optionsCode: 'solution.units.volume',
    placeholder: '100',
    defaultUnit: 'ml',
  },
];

const UNIT_TEXT = {
  l: 'L',
  ml: 'mL',
  ul: 'μL',
  nl: 'nL',
  pl: 'pL',
  g: 'g',
  mg: 'mg',
  'μg': 'μg',
  M: 'M',
  mM: 'mM',
  uM: 'μM',
  nM: 'nM',
  pM: 'pM',
  'g/l': 'g/L',
  'mg/ml': 'mg/mL',
  'mg/l': 'mg/L',
  'ug/ml': 'μg/mL',
  'ug/l': 'μg/L',
  'ng/ml': 'ng/mL',
  'ng/l': 'ng/L',
  'w/v%': 'w/v%',
  'wt%': 'wt%',
  'vol%': 'vol%',
};

function term(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.zh) || fallback || '';
}

/** 结果句式：模板只从术语表取，前端只做占位符插值，不硬写中文句子。 */
function template(code, values) {
  const entry = app.state.labels[code];
  const text = (entry && entry.template) || '';
  return text.replace(/\{(\w+)\}/g, (_, key) => {
    const value = values[key];
    return value === undefined || value === null ? '' : String(value);
  });
}

function qtyValues(pair, displayUnit) {
  if (!pair) return { value: '—', unit: '' };
  const shown = convertVolume(pair, displayUnit);
  return { value: fmt(shown.value), unit: unitText(shown.unit) };
}

function unitText(unit) {
  return UNIT_TEXT[unit] || unit || '';
}

/* b-407：结果按用户选的体积单位显示。core / API 一律按 mL 计算与返回，
 * 这里只做显示层换算（不重算公式），选 µL / L 时结果单位与选择一致。 */
const VOLUME_KEY_BY_LABEL = { mL: 'ml', 'μL': 'ul', L: 'l' };
const VOLUME_PER_ML = { ml: 1, ul: 1000, l: 0.001 };

function selectedVolumeUnit(selectId) {
  const el = $(selectId);
  return el && VOLUME_PER_ML[el.value] ? el.value : 'ml';
}

/** 把 (值, 单位) 里的体积量换算到显示单位；非体积量原样返回。 */
function convertVolume(pair, displayUnit) {
  if (!pair || !displayUnit) return pair;
  const fromKey = VOLUME_KEY_BY_LABEL[pair.unit];
  if (!fromKey || !VOLUME_PER_ML[displayUnit]) return pair;
  if (fromKey === displayUnit) return pair;
  return {
    value: pair.value * (VOLUME_PER_ML[displayUnit] / VOLUME_PER_ML[fromKey]),
    unit: displayUnit,
  };
}

function mlIn(displayUnit, millilitres) {
  const number = Number(millilitres);
  if (!Number.isFinite(number)) return millilitres;
  return number * VOLUME_PER_ML[displayUnit];
}

/** 去掉浮点尾差，保留可读小数。 */
function fmt(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return '—';
  return String(Math.round(number * 1e6) / 1e6);
}

function qty(pair, displayUnit) {
  if (!pair) return '—';
  const shown = convertVolume(pair, displayUnit);
  return `${fmt(shown.value)} ${unitText(shown.unit)}`;
}

/** 输入框数字：空串 / 非数字都按「未填」交给服务端校验。 */
function numberOrUndefined(id) {
  const raw = ($(id) ? $(id).value : '').trim();
  if (!raw) return undefined;
  const number = Number(raw);
  return Number.isFinite(number) ? number : raw;
}

/** 从下拉取「名称 + 来源」；空选项返回 null。 */
function selectedNamedOption(selectId) {
  const select = $(selectId);
  if (!select) return null;
  const option = select.options[select.selectedIndex];
  if (!option || !option.value) return null;
  const source = option.dataset.source || (option.value === WATER_VALUE ? 'water' : 'entity');
  return { name: (option.dataset.name || option.textContent || '').trim(), source };
}

function setMode(mode) {
  MODES.forEach((name) => {
    const panel = $(`solution-panel-${name}`);
    if (panel) panel.hidden = name !== mode;
    const button = document.querySelector(`[data-solution-mode="${name}"]`);
    if (button) {
      const active = name === mode;
      button.classList.toggle('active', active);
      button.setAttribute('aria-selected', active ? 'true' : 'false');
    }
  });
}

function showError(message) {
  const el = $('solution-error');
  if (!el) return;
  el.textContent = message || '';
  el.hidden = !message;
}

function clearResult() {
  const box = $('solution-result');
  if (!box) return;
  box.innerHTML = '';
  box.classList.add('empty-state');
}

function renderLines(title, lines) {
  const box = $('solution-result');
  if (!box) return;
  box.innerHTML = '';
  box.classList.remove('empty-state');
  const heading = document.createElement('h3');
  heading.textContent = title;
  box.appendChild(heading);
  const list = document.createElement('ul');
  list.className = 'solution-lines';
  /* b-968：教程锚点挂在这条「计算结果行」上，而不是恒存在的空态容器
   * #solution-result 上——没点过「计算」时它不存在，教程才会自然触发
   * missingCallout（『先点计算』）。 */
  list.dataset.tour = 'tour-solution-result';
  lines.forEach((line) => {
    const item = document.createElement('li');
    item.textContent = line;
    list.appendChild(item);
  });
  box.appendChild(list);
}

function renderPrepare(data) {
  const input = data.input || {};
  const volUnit = selectedVolumeUnit('solution-volume-unit');
  const conc = `${fmt(input.target_conc)} ${unitText(input.conc_unit)}`;
  const volume = `${fmt(mlIn(volUnit, input.target_vol))} ${unitText(volUnit)}`;
  const lines = [app.msg('solution.l249_0', { conc: conc, volume: volume })];
  if (data.solute_mass) {
    lines.push(app.msg('solution.l251_0', { solute_mass: qty(data.solute_mass) }));
  }
  if (data.solute_volume) {
    lines.push(app.msg('solution.l254_0', { volUnit: qty(data.solute_volume, volUnit) }));
  }
  if (data.cosolvent_volume) {
    const name = input.cosolvent_name || app.term('solution.l257_0');
    lines.push(app.msg('solution.l258_0', { name: name, volUnit: qty(data.cosolvent_volume, volUnit) }));
  }
  const solventName = input.solvent_name ? `（${input.solvent_name}）` : '';
  lines.push(app.msg('solution.l261_0', { solventName: solventName, volUnit: qty(data.solvent_volume, volUnit) }));
  if (Number(input.purity_pct) < 100) {
    lines.push(app.msg('solution.l263_0', { purity_pct: fmt(input.purity_pct) }));
  }
  if (selectedReagent) {
    const line = template('solution.result.reagent', { name: selectedReagent.name });
    const suffix = reagentManual.size
      ? `（${term('solution.reagent.manual', '已手动修改')}）`
      : '';
    lines.push(`${line}${suffix}`);
  }
  renderLines(term('shell.solution.mode.prepare', '配制母液'), lines);
}

function renderConvert(data) {
  const input = data.input || {};
  renderLines(term('shell.solution.mode.convert', '浓度换算'), [
    `${fmt(input.value)} ${unitText(data.from_unit)} = ${fmt(data.value)} ${unitText(
      data.to_unit,
    )}`,
  ]);
}

function renderDilute(data) {
  const steps = data.steps || [];
  const volUnit = selectedVolumeUnit('solution-dilute-volume-unit');
  const multi = steps.length > 1 || data.cumulative_factor !== undefined;
  const lines = [];
  steps.forEach((step) => {
    if (multi) {
      lines.push(
        template('solution.result.step', { index: step.index || '?', factor: step.ratio || '—' }),
      );
    }
    lines.push(template('solution.result.take_stock', qtyValues(step.stock_volume, volUnit)));
    lines.push(
      template('solution.result.add_diluent', qtyValues(step.diluent_volume, volUnit)),
    );
    lines.push(template('solution.result.fill_to', qtyValues(step.final_volume, volUnit)));
  });
  if (multi) {
    lines.push(template('solution.result.cumulative', { factor: data.cumulative_factor || '—' }));
    if (data.final_concentration) {
      lines.push(template('solution.result.final_conc', qtyValues(data.final_concentration)));
    }
  } else {
    lines.push(template('solution.result.factor', { factor: data.dilution_factor || '—' }));
  }
  renderLines(term('shell.solution.mode.dilute', '稀释'), lines);
}

function renderResult(data) {
  if (data.mode === 'prepare') return renderPrepare(data);
  if (data.mode === 'convert') return renderConvert(data);
  if (data.mode === 'dilute') return renderDilute(data);
  return null;
}

async function calculate(url, payload) {
  showError('');
  app.showErrorSummary('');
  try {
    const body = await app.api(url, app.postOptions(payload));
    const data = body.data || {};
    renderResult(data);
    return data;
  } catch (err) {
    showError(err.message || app.msg('solution.l328_0'));
    app.handleError(err);
    return null;
  }
}

/* b-867：把这次「配制」结果落成项目级产物（baselines/<record_id>/），不写试剂库。
 * 稀释 / 换算不保存——母液→工作液链在实体库议题里仍未定。 */
function setArtifactStatus(text) {
  const el = $('solution-artifact-status');
  if (el) el.textContent = text || '';
}

async function saveArtifact() {
  showError('');
  app.showErrorSummary('');
  setArtifactStatus('');
  const payload = { path: app.state.project, ...preparePayload() };
  try {
    const body = await app.api('/api/solution/publish', app.postOptions(payload));
    const data = body.data || {};
    setArtifactStatus(template('solution.artifact.saved', { id: data.record_id || '' }));
    app.showStatus(term('solution.artifact.save', '已保存为产物'));
    return data;
  } catch (err) {
    showError(err.message || app.msg('solution.l353_0'));
    app.handleError(err);
    return null;
  }
}

function preparePayload() {
  const payload = {
    conc: numberOrUndefined('solution-conc'),
    unit: $('solution-conc-unit') ? $('solution-conc-unit').value : '',
    volume_ml: numberOrUndefined('solution-volume'),
    solute_state: $('solution-state') ? $('solution-state').value : 'solid',
  };
  const volumeUnit = $('solution-volume-unit') ? $('solution-volume-unit').value : 'ml';
  if (volumeUnit !== 'ml') {
    /* 服务端按 mL 收；这里换算成 mL，公式仍只在服务端/core。 */
    const factor = { ul: 1e-3, ml: 1, l: 1e3 }[volumeUnit] || 1;
    if (typeof payload.volume_ml === 'number') payload.volume_ml *= factor;
  }
  const mw = numberOrUndefined('solution-mw');
  const density = numberOrUndefined('solution-density');
  const purity = numberOrUndefined('solution-purity');
  if (mw !== undefined) payload.mw = mw;
  if (density !== undefined) payload.density = density;
  if (purity !== undefined) payload.purity = purity;
  const solvent = selectedNamedOption('solution-solvent');
  if (solvent) {
    payload.solvent_name = solvent.name;
    payload.solvent_source = solvent.source;
  }
  const cosolvent = selectedNamedOption('solution-cosolvent');
  const cosolventPct = numberOrUndefined('solution-cosolvent-pct');
  if (cosolvent) {
    payload.cosolvent_name = cosolvent.name;
    payload.cosolvent_source = cosolvent.source;
  }
  // 没选助溶剂且占比为 0/留空时不提交，避免结果里多一行 0 µL。
  if (cosolventPct !== undefined && (cosolvent || cosolventPct > 0)) {
    payload.cosolvent_pct = cosolventPct;
  }
  if (selectedReagent) payload.reagent_id = selectedReagent.id;
  return payload;
}

function convertPayload() {
  const payload = {
    value: numberOrUndefined('solution-conv-value'),
    from_unit: $('solution-conv-from') ? $('solution-conv-from').value : '',
    to_unit: $('solution-conv-to') ? $('solution-conv-to').value : '',
  };
  const mw = numberOrUndefined('solution-conv-mw');
  const density = numberOrUndefined('solution-conv-density');
  if (mw !== undefined) payload.mw = mw;
  if (density !== undefined) payload.density = density;
  return payload;
}

function dilutePayload() {
  const payload = {
    stock_conc: numberOrUndefined('solution-stock-conc'),
    stock_unit: $('solution-stock-unit') ? $('solution-stock-unit').value : '',
    target_conc: numberOrUndefined('solution-target-conc'),
    volume_ml: numberOrUndefined('solution-dilute-volume'),
  };
  const volumeUnit = $('solution-dilute-volume-unit')
    ? $('solution-dilute-volume-unit').value
    : 'ml';
  if (volumeUnit !== 'ml') {
    const factor = { ul: 1e-3, ml: 1, l: 1e3 }[volumeUnit] || 1;
    if (typeof payload.volume_ml === 'number') payload.volume_ml *= factor;
  }
  const purity = numberOrUndefined('solution-dilute-purity');
  const mw = numberOrUndefined('solution-dilute-mw');
  const steps = ($('solution-dilute-steps') ? $('solution-dilute-steps').value : '').trim();
  if (purity !== undefined) payload.purity = purity;
  if (mw !== undefined) payload.mw = mw;
  if (steps) payload.steps = steps;
  // 多步且没填目标浓度：目标单位也不提交，终浓度按母液单位表达（服务端缺省）。
  if (!steps || payload.target_conc !== undefined) {
    payload.target_unit = $('solution-target-unit') ? $('solution-target-unit').value : '';
  }
  return payload;
}

/* ---------------- 从试剂库带参（b-408） ---------------- */
function reagentOptionName(item) {
  return (item && (item.name || item.id)) || '—';
}

function setFieldStatus(inputId, text) {
  const input = $(inputId);
  if (!input) return;
  const field = input.closest('.field');
  if (!field) return;
  let status = field.querySelector('.field-status');
  if (!status) {
    status = document.createElement('p');
    status.className = 'field-status';
    status.setAttribute('aria-live', 'polite');
    field.appendChild(status);
  }
  status.textContent = text || '';
  status.hidden = !text;
}

function clearReagentStatuses() {
  REAGENT_DRIVEN.forEach((spec) => setFieldStatus(spec.input, ''));
}

function ensureUnitOption(select, unit) {
  if (!select || !unit) return;
  const exists = Array.from(select.options).some((option) => option.value === unit);
  if (!exists) {
    const option = document.createElement('option');
    option.value = unit;
    option.textContent = unitText(unit);
    select.appendChild(option);
  }
  select.value = unit;
}

function markReagentManual(key, inputId) {
  // 用户先手填、后来才选试剂时，手填不算「覆盖库带出值」，首次选试剂照常带出。
  if (!reagentOrigin.has(key)) return;
  reagentManual.add(key);
  setFieldStatus(inputId, term('solution.reagent.manual', '已手动修改'));
}

/** 选中试剂后带出浓度 / 溶剂 / 体积；手改过的字段不覆盖。 */
function applyReagentDefaults() {
  const select = $('solution-reagent');
  const option = select && select.options[select.selectedIndex];
  if (!option || !option.value) {
    selectedReagent = null;
    clearReagentStatuses();
    return;
  }
  const name = option.dataset.name || option.value;
  selectedReagent = { id: option.value, name };
  const sourceText = template('solution.reagent.source', { name });
  const manualText = term('solution.reagent.manual', '已手动修改');

  if (!reagentManual.has('conc') && option.dataset.conc) {
    $('solution-conc').value = option.dataset.conc;
    ensureUnitOption($('solution-conc-unit'), option.dataset.unit);
    reagentOrigin.add('conc');
    setFieldStatus('solution-conc', sourceText);
  } else if (reagentManual.has('conc')) {
    setFieldStatus('solution-conc', manualText);
  }

  if (!reagentManual.has('volume') && option.dataset.volume) {
    $('solution-volume').value = option.dataset.volume;
    ensureUnitOption($('solution-volume-unit'), 'ml');
    reagentOrigin.add('volume');
    setFieldStatus('solution-volume', sourceText);
  } else if (reagentManual.has('volume')) {
    setFieldStatus('solution-volume', manualText);
  }

  if (!reagentManual.has('solvent') && option.dataset.solvent) {
    applySolventName(option.dataset.solvent);
    reagentOrigin.add('solvent');
    setFieldStatus('solution-solvent', sourceText);
  } else if (reagentManual.has('solvent')) {
    setFieldStatus('solution-solvent', manualText);
  }
}

/** 试剂库只给溶剂名（不是实体 id）：能对上选项就选中，对不上就补一个临时选项。 */
function applySolventName(name) {
  const select = $('solution-solvent');
  if (!select || !name) return;
  const match = Array.from(select.options).find(
    (option) => option.value && option.dataset.name === name,
  );
  if (match) {
    select.value = match.value;
    return;
  }
  let option = select.querySelector('option[data-reagent-solvent="true"]');
  if (!option) {
    option = document.createElement('option');
    option.dataset.reagentSolvent = 'true';
    option.dataset.source = 'reagent';
    select.appendChild(option);
  }
  option.value = `reagent:${name}`;
  option.textContent = name;
  option.dataset.name = name;
  select.value = option.value;
}

/** 试剂库下拉：只列参数可用的项目 / 共享试剂；旧名称记录只显示、不带参。 */
async function loadReagents() {
  const select = $('solution-reagent');
  if (!select) return;
  const keep = select.value;
  select.innerHTML = '';
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = app.msg('solution.l554_0');
  select.appendChild(blank);
  if (!app.state.project) return;
  try {
    /* b-1092：溶液配制预填的试剂下拉经 reagent.library 服务读取。 */
    const rows = await getService('reagent.library').list({
      path: app.state.project,
      q: '',
    });
    (rows || []).forEach((item) => {
      const option = document.createElement('option');
      option.value = item.id;
      const legacy = item.source === 'legacy';
      option.textContent = legacy
        ? `${reagentOptionName(item)}（${term('shell.reagents.source.legacy', '旧记录')}）`
        : reagentOptionName(item);
      option.dataset.name = reagentOptionName(item);
      if (item.target_conc !== null && item.target_conc !== undefined) {
        option.dataset.conc = String(item.target_conc);
      }
      if (item.target_unit) option.dataset.unit = item.target_unit;
      const solvent = item.solvent || {};
      if (solvent.name) option.dataset.solvent = solvent.name;
      if (item.volume_ml !== null && item.volume_ml !== undefined) {
        option.dataset.volume = String(item.volume_ml);
      }
      select.appendChild(option);
    });
    select.value = keep;
  } catch (err) {
    /* 试剂库不可用时仍可手动填写，不阻断计算。 */
  }
}

/** 溶质下拉：项目实体（名称 + 默认带出摩尔质量 / 密度）。 */
async function loadSolutes() {
  const select = $('solution-solute');
  if (!select) return;
  const keep = select.value;
  select.innerHTML = '';
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = app.msg('solution.l594_0');
  select.appendChild(blank);
  if (!app.state.project) return;
  try {
    /* b-1092：化合物下拉经 compound.library 服务读取。 */
    const rows = await getService('compound.library').list({
      path: app.state.project,
      q: '',
    });
    (rows || []).forEach((item) => {
      const option = document.createElement('option');
      option.value = item.id;
      const name = item.name || {};
      option.textContent = name.zh || name.en || item.id;
      if (item.mw) option.dataset.mw = String(item.mw);
      const density = (item.properties || {}).density;
      if (density) option.dataset.density = String(density);
      select.appendChild(option);
    });
    select.value = keep;
  } catch (err) {
    /* 实体库不可用时仍可手动填写，不阻断计算。 */
  }
}

function applySoluteDefaults() {
  const select = $('solution-solute');
  if (!select) return;
  const option = select.options[select.selectedIndex];
  if (!option || !option.value) return;
  if (option.dataset.mw && !$('solution-mw').value) {
    $('solution-mw').value = option.dataset.mw;
  }
  if (option.dataset.density && !$('solution-density').value) {
    $('solution-density').value = option.dataset.density;
  }
}

/* b-692：溶剂 / 助溶剂下拉都从化合物库（/api/entities）取；溶剂多一个内置 Water。 */
async function loadLibraryOptions(selectId, { includeWater, emptyText }) {
  const select = $(selectId);
  if (!select) return;
  const keep = select.value;
  select.innerHTML = '';
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = emptyText;
  select.appendChild(blank);
  if (includeWater) {
    const water = document.createElement('option');
    water.value = WATER_VALUE;
    water.textContent = 'Water';
    water.dataset.name = 'Water';
    water.dataset.source = 'water';
    select.appendChild(water);
  }
  if (!app.state.project) return;
  try {
    /* b-1092：溶剂 / 助溶剂下拉经 compound.library 服务读取。 */
    const rows = await getService('compound.library').list({
      path: app.state.project,
      q: '',
    });
    (rows || []).forEach((item) => {
      const option = document.createElement('option');
      option.value = item.id;
      const name = item.name || {};
      const label = name.zh || name.en || item.id;
      option.textContent = label;
      option.dataset.name = label;
      option.dataset.source = 'entity';
      select.appendChild(option);
    });
    // 重建是异步的：等接口期间用户可能已选试剂、带出一个临时溶剂选项；
    // 选中它时不要用加载开始时的旧 keep 覆盖（否则溶剂会退回未选）。
    const chosen = select.options[select.selectedIndex];
    select.value =
      chosen && chosen.dataset.source === 'reagent' ? chosen.value : keep;
  } catch (err) {
    /* 化合物库不可用时仍可用 Water / 留空，不阻断计算。 */
  }
}

function loadSolvents() {
  return loadLibraryOptions('solution-solvent', {
    includeWater: true,
    emptyText: app.msg('solution.l676_0'),
  });
}

function loadCosolvents() {
  return loadLibraryOptions('solution-cosolvent', {
    includeWater: false,
    emptyText: app.msg('solution.l683_0'),
  });
}

let bound = false;
let fieldsMounted = false;

/** 按术语表生成 6 个「数值 + 单位」控件；单位下拉紧跟数字框右侧。 */
function mountUnitFields() {
  if (fieldsMounted) return;
  fieldsMounted = true;
  UNIT_FIELDS.forEach((spec) => mountUnitField($(spec.host), spec));
  const convTo = $('solution-conv-to');
  if (convTo) {
    fillUnitOptions(convTo, 'solution.units.concentration', convTo.value || 'mM');
  }
}

function bind() {
  if (bound) return;
  bound = true;
  mountUnitFields();
  document.querySelectorAll('[data-solution-mode]').forEach((button) => {
    button.addEventListener('click', () => setMode(button.dataset.solutionMode));
  });
  const prepare = $('solution-prepare-calc');
  if (prepare) {
    prepare.addEventListener('click', () => calculate('/api/solution/prepare', preparePayload()));
  }
  const saveArtifactBtn = $('solution-save-artifact');
  if (saveArtifactBtn) saveArtifactBtn.addEventListener('click', saveArtifact);
  const convert = $('solution-convert-calc');
  if (convert) {
    convert.addEventListener('click', () => calculate('/api/solution/convert', convertPayload()));
  }
  const dilute = $('solution-dilute-calc');
  if (dilute) {
    dilute.addEventListener('click', () => calculate('/api/solution/dilute', dilutePayload()));
  }
  const solute = $('solution-solute');
  if (solute) solute.addEventListener('change', applySoluteDefaults);
  const reagent = $('solution-reagent');
  if (reagent) reagent.addEventListener('change', applyReagentDefaults);
  REAGENT_DRIVEN.forEach((spec) => {
    const input = $(spec.input);
    if (input) {
      input.addEventListener('input', () => markReagentManual(spec.key, spec.input));
    }
    if (spec.unit) {
      const unit = $(spec.unit);
      if (unit) {
        unit.addEventListener('change', () => markReagentManual(spec.key, spec.input));
      }
    }
  });
}

/** 视图显示时调用：绑定一次，刷新实体下拉。 */
export function open() {
  bind();
  document.querySelectorAll('[data-solution-mode]').forEach((button) => {
    button.textContent = term(
      `shell.solution.mode.${button.dataset.solutionMode}`,
      button.textContent,
    );
  });
  const saveArtifactBtn = $('solution-save-artifact');
  if (saveArtifactBtn) {
    saveArtifactBtn.textContent = term('solution.artifact.save', saveArtifactBtn.textContent);
  }
  const unsupported = template('solution.artifact.unsupported', {});
  ['solution-convert-note', 'solution-dilute-note'].forEach((id) => {
    const el = $(id);
    if (el) el.textContent = unsupported;
  });
  loadSolutes();
  loadReagents();
  loadSolvents();
  loadCosolvents();
}
