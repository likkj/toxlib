/* qPCR 分析视图（b-638：只做分析）。
 *
 * 录入（导入文件 → 计算 → 存实验记录）已搬到实验记录层的
 * 「qPCR 结果录入」面板（records.js + qpcr_entry.mjs）。本视图只读回
 * 已存记录：板图、孔详情、分组聚合、QC 与三份投影 CSV 下载。
 * b-754 起有内置参考图：对选中记录跑 `qpcr_figures`，三张图先落盘再从磁盘读回渲染；
 * toxfig 侧的导出（A/B/C 三张 + Prism）仍未接入。
 */

import * as app from './app.js';
import { fetchQpcrRecord, loadQpcrDesign, loadQpcrRecords } from './qpcr_entry.mjs';

const $ = (id) => document.getElementById(id);

const view = {
  project: null,
  exp: null,
  plate: null,
  experiments: [],
  plates: [],
  design: null,
  boardWells: {},
  results: null,
  selectedWell: null,
  records: [],
  selectedRecord: '',
  /* b-752：上传并落盘的原始 .xls（项目内相对路径），投影 A 视图据此取逐循环数据。 */
  rawAsset: '',
};

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function term(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.zh) || fallback || '';
}

function termHelp(code, fallback) {
  const entry = app.state.labels[code];
  return (entry && entry.help) || fallback || '';
}

/** 数字显示：None → —，最多 4 位小数，去掉尾零。 */
function num(value, digits) {
  if (value === null || value === undefined || value === '') return '—';
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  const shown = digits === undefined ? numeric : Number(numeric.toFixed(digits));
  return Number.isInteger(shown) ? String(shown) : String(shown);
}

function showError(message) {
  const box = $('qpcr-error');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
}

function showStatus(message, isError) {
  const box = $('qpcr-status');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
  box.className = 'edit-status' + (isError ? ' error' : '');
}

/** 动态字段：label 与 hint 取 labels.json，保证术语单一来源。 */
function field(code, id, control, options) {
  const opts = options || {};
  const wrap = el('div', null, 'field');
  wrap.dataset.field = code;
  const label = el('label', term(code, opts.fallback));
  label.htmlFor = id;
  wrap.appendChild(label);
  wrap.appendChild(control);
  wrap.appendChild(el('p', termHelp(code, opts.help), 'hint'));
  return wrap;
}

function selectControl(id, options, value) {
  const control = document.createElement('select');
  control.id = id;
  Object.keys(options).forEach((key) => {
    const option = document.createElement('option');
    option.value = key;
    option.textContent = options[key];
    control.appendChild(option);
  });
  control.value = value || '';
  return control;
}

/* ---------------- 页面骨架 ---------------- */

function ensureShell() {
  const empty = $('qpcr-empty');
  const content = $('qpcr-content');
  const hasProject = Boolean(app.state.project);
  if (empty) empty.hidden = hasProject;
  if (content) content.hidden = !hasProject;
  return hasProject;
}

function resetView() {
  view.exp = null;
  view.plate = null;
  view.design = null;
  view.boardWells = {};
  view.results = null;
  view.selectedWell = null;
  view.records = [];
  view.selectedRecord = '';
  view.rawAsset = '';
  clearFigures();
}

/* ---------------- 口径条（只选实验 / 板 / 已存记录） ---------------- */

function renderToolbar() {
  const box = $('qpcr-toolbar');
  if (!box) return;
  box.innerHTML = '';

  const expSelect = selectControl(
    'qpcr-experiment',
    Object.fromEntries(
      view.experiments.map((item) => [item.exp_id, item.title || item.exp_id]),
    ),
    view.exp,
  );
  expSelect.addEventListener('change', () => {
    view.exp = expSelect.value;
    view.results = null;
    view.selectedWell = null;
    view.selectedRecord = '';
    selectPlateForExp();
    loadExperiment();
  });
  box.appendChild(field('shell.tree.experiments', 'qpcr-experiment', expSelect, { fallback: '实验' }));

  const plateOptions = { '': app.term('qpcr.l146_0') };
  view.plates.forEach((plate) => {
    plateOptions[plate.id] = plate.name || plate.id;
  });
  const plateSelect = selectControl('qpcr-plate', plateOptions, view.plate || '');
  plateSelect.addEventListener('change', () => {
    view.plate = plateSelect.value || null;
    view.selectedWell = null;
    loadDesign().then(() => {
      if (!view.results) return;
      renderGroups();
      renderQc();
      loadBoard();
      renderWellDetail();
    });
  });
  box.appendChild(field('shell.tree.plates', 'qpcr-plate', plateSelect, { fallback: '板' }));
}

function bytesToBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

/** b-752：选原始 .xls → 上传落盘（/api/assets/raw）→ 记下项目内相对路径。 */
async function uploadRawFile(file) {
  if (!file) return;
  if (!view.exp) {
    showStatus(app.msg('qpcr.l179_0'), true);
    return;
  }
  try {
    showStatus(app.msg('qpcr.l183_0'), false);
    const dataBase64 = bytesToBase64(await file.arrayBuffer());
    const body = await app.api(
      '/api/assets/raw',
      app.postOptions({
        path: app.state.project,
        exp: view.exp,
        filename: file.name,
        data_base64: dataBase64,
      }),
    );
    const asset = (body.data && body.data.asset) || {};
    view.rawAsset = asset.path || '';
    const digest = String(asset.sha256 || '').slice(0, 12);
    showStatus(app.msg('qpcr.l197_0', { path: asset.path, digest: digest }));
    app.pushOutput(app.msg('qpcr.l198_0', { path: asset.path }));
  } catch (err) {
    view.rawAsset = '';
    showStatus(app.msg('qpcr.l201_0'), true);
    app.handleError(err);
  }
}

function renderActions() {
  const box = $('qpcr-actions');
  if (!box) return;
  box.innerHTML = '';

  const exportButton = el('button', term('qpcr.export_projection', '下载投影'), 'secondary');
  exportButton.type = 'button';
  exportButton.id = 'qpcr-export';
  exportButton.disabled = !view.results;
  exportButton.addEventListener('click', downloadProjections);
  box.appendChild(exportButton);

  // b-754：三张图（相对表达量 / 熔解 / 扩增）。先落盘成 figures/<名>.svg，
  // 再从 /api/analysis/read 读回渲染（D4）；只对当前选中的已存记录生成三张图。
  const figuresButton = el('button', term('qpcr.figures'), 'secondary');
  figuresButton.type = 'button';
  figuresButton.id = 'qpcr-figures-run';
  figuresButton.disabled = !view.selectedRecord;
  figuresButton.addEventListener('click', generateFigures);
  box.appendChild(figuresButton);

  const rawInput = el('input');
  rawInput.type = 'file';
  rawInput.accept = '.xls,.xlsx,.csv';
  rawInput.id = 'qpcr-raw-file';
  rawInput.addEventListener('change', () => {
    const file = rawInput.files && rawInput.files[0];
    uploadRawFile(file);
  });
  box.appendChild(field('qpcr.import_data', 'qpcr-raw-file', rawInput));
  if (view.rawAsset) {
    box.appendChild(el('p', app.msg('qpcr.l237_0', { rawAsset: view.rawAsset }), 'hint'));
  }

  // 已保存的 qpcr 记录：分析视图只回看，录入在实验记录层。
  const recordOptions = {
    '': view.records.length ? app.term('qpcr.l242_0') : app.term('qpcr.l242_1'),
  };
  view.records.forEach((item) => {
    const label = app.msg('qpcr.l245_0', { date: item.date || '—', row_count: item.row_count || 0 });
    recordOptions[item.record_id] = label;
  });
  const recordSelect = selectControl('qpcr-records', recordOptions, view.selectedRecord);
  recordSelect.disabled = !view.records.length;
  recordSelect.addEventListener('change', () => {
    view.selectedRecord = recordSelect.value;
    if (view.selectedRecord) openRecord(view.selectedRecord);
  });
  box.appendChild(field('records.kind.qpcr', 'qpcr-records', recordSelect, { fallback: '实验记录' }));
}

/* ---------------- 板设计 ---------------- */

async function loadDesign() {
  view.design = null;
  view.boardWells = {};
  if (!app.state.project || !view.exp) return;
  try {
    const data = await loadQpcrDesign(app, {
      project: app.state.project,
      exp: view.exp,
      plate: view.plate,
    });
    view.design = data.design;
    view.boardWells = data.boardWells;
  } catch (err) {
    view.design = null;
    view.boardWells = {};
  }
}

/* ---------------- 实验结果读回 ---------------- */

async function loadRecords() {
  const items = await loadQpcrRecords(app, app.state.project, view.exp);
  /* 服务端按 id 升序（id 是 UTC 时间戳）；分析视图最新一条排最前。 */
  view.records = items
    .slice()
    .sort((left, right) => String(right.record_id).localeCompare(String(left.record_id)));
}

async function openRecord(recordId) {
  try {
    showStatus(app.msg('qpcr.l289_0'));
    clearFigures();
    const data = await fetchQpcrRecord(app, app.state.project, recordId);
    const results = data.qpcr_results || null;
    if (!results) {
      showStatus('');
      app.notify(app.msg('qpcr.l295_0'));
      return;
    }
    view.results = results;
    view.selectedWell = null;
    view.selectedRecord = recordId;
    renderActions();
    renderGroups();
    renderQc();
    await loadBoard();
    renderWellDetail();
    showStatus(app.msg('qpcr.l306_0', { recordId: recordId, row_count: data.row_count }));
  } catch (err) {
    showStatus('');
    app.handleError(err);
  }
}

/* ---------------- 板图 ---------------- */

async function loadBoard() {
  const host = $('qpcr-board');
  if (!host || !view.results) return;
  try {
    const body = await app.api(
      '/api/qpcr/board',
      app.postOptions({
        path: app.state.project,
        exp: view.exp,
        plate: view.plate || undefined,
        results: view.results,
      }),
    );
    const data = body.data || {};
    host.innerHTML = data.svg || '';
    renderLegend(data.legend || []);
    restoreSelection();
  } catch (err) {
    host.textContent = app.msg('qpcr.l333_0');
    app.handleError(err);
  }
}

function renderLegend(items) {
  const box = $('qpcr-legend');
  if (!box) return;
  box.innerHTML = '';
  items.forEach((item) => {
    const row = el('span', null, 'qpcr-legend-item');
    const swatch = el('span', null, 'qpcr-swatch');
    swatch.style.background = item.color || '#b8c2cc';
    row.appendChild(swatch);
    row.appendChild(document.createTextNode(item.label || ''));
    box.appendChild(row);
  });
}

function restoreSelection() {
  const host = $('qpcr-board');
  if (!host) return;
  host.querySelectorAll('[data-well]').forEach((rect) => {
    rect.classList.toggle('selected', rect.dataset.well === view.selectedWell);
  });
}

function onBoardClick(event) {
  const rect = event.target.closest ? event.target.closest('[data-well]') : null;
  if (!rect) return;
  view.selectedWell = rect.dataset.well;
  restoreSelection();
  renderWellDetail();
}

/* ---------------- 孔详情 ---------------- */

function flagText(flags) {
  if (!flags) return app.term('qpcr.l371_0');
  const names = Object.keys(flags).filter((name) => Boolean(flags[name]));
  return names.length ? names.join(' / ') : app.term('qpcr.l373_0');
}

function metaRows(host, rows) {
  const list = el('dl', null, 'meta-list');
  rows.forEach(([key, value]) => {
    list.appendChild(el('dt', key));
    list.appendChild(el('dd', value === null || value === undefined || value === '' ? '—' : value));
  });
  host.appendChild(list);
}

function renderWellDetail() {
  const box = $('qpcr-well-detail');
  if (!box) return;
  box.innerHTML = '';
  box.appendChild(el('h3', term('qpcr.well_detail', '孔详情')));
  const well = view.selectedWell;
  if (!well) {
    box.appendChild(el('p', app.msg('qpcr.l392_0'), 'hint'));
    return;
  }
  const result = (view.results && view.results.wells ? view.results.wells : []).find(
    (item) => item.well === well,
  );
  const design = view.boardWells[well] || {};
  box.appendChild(el('p', well, 'selection-count'));

  box.appendChild(el('h4', app.term('qpcr.l401_0')));
  if (!result) {
    box.appendChild(el('p', app.msg('qpcr.l403_0'), 'hint'));
  } else {
    const peaks = (result.melt_peaks || [])
      .map((peak) => `${num(peak.tm)} °C / ${num(peak.height)}`)
      .join('；');
    metaRows(box, [
      ['Ct', num(result.ct)],
      [app.term('qpcr.l410_0'), result.amp_status || '—'],
      [app.term('qpcr.l411_0'), result.status || '—'],
      [app.msg('qpcr.l412_0'), peaks || `${num(result.melt_peak_tm)} °C / ${num(result.melt_peak_height)}`],
      [app.opt('qpcr.detail', 'baseline'), `${num(result.baseline_start)} – ${num(result.baseline_end)}`],
      [app.term('qpcr.l414_0'), num(result.ct_threshold)],
      [app.term('qpcr.l415_0'), flagText(result.flags)],
    ]);
  }

  box.appendChild(el('h4', app.term('qpcr.l419_0')));
  const group = result && result.group_label
    ? result.group_label
    : design.group_label || design.group_name || design.group_alias;
  const bio = result && result.replicate_bio !== undefined ? result.replicate_bio : design.replicate_bio;
  const tech = result && result.replicate_tech !== undefined ? result.replicate_tech : design.replicate_tech;
  const repeat = result && result.repeat !== undefined && result.repeat !== null ? result.repeat : null;
  metaRows(box, [
    [app.term('qpcr.l427_0'), group || '—'],
    [app.term('qpcr.l428_0'), (result && result.gene) || design.gene || '—'],
    [app.term('qpcr.l429_0'), num((result && result.dilution) || design.dilution)],
    [app.term('qpcr.l430_0'), repeat || app.msg('qpcr.l430_1', { bio: num(bio), tech: num(tech) })],
    [app.term('qpcr.l431_0'), (result && result.well_type) || design.well_type || '—'],
    [app.term('qpcr.l432_0'), design.full_label || (result && result.full_label) || '—'],
  ]);
  if (result && result.aggregation_included === false) {
    box.appendChild(el('p', app.msg('qpcr.l435_0', { skip_reason: result.skip_reason || '—' }), 'hint'));
  }
}

/* ---------------- 分组聚合 / QC ---------------- */

function renderGroups() {
  const body = $('qpcr-groups-body');
  const empty = $('qpcr-groups-empty');
  const table = $('qpcr-groups-table');
  if (!body || !empty || !table) return;
  body.innerHTML = '';
  const groups = (view.results && view.results.groups) || [];
  empty.hidden = groups.length > 0;
  table.hidden = groups.length === 0;
  groups.forEach((group) => {
    const row = document.createElement('tr');
    const cells = [
      group.group,
      group.gene,
      num(group.n),
      num(group.valid),
      num(group.mean_ct, 4),
      num(group.sd, 4),
      num(group.dct, 4),
      num(group.ddct, 4),
      num(group.rel_expr, 4),
    ];
    cells.forEach((value) => {
      row.appendChild(el('td', value === null || value === undefined ? '—' : value));
    });
    body.appendChild(row);
  });
}

function qcSection(title, nodes) {
  const section = el('section', null, 'qpcr-qc-section');
  section.appendChild(el('h4', title));
  if (!nodes.length) {
    section.appendChild(el('p', app.term('qpcr.l474_0'), 'hint'));
    return section;
  }
  nodes.forEach((node) => section.appendChild(node));
  return section;
}

function renderQc() {
  const box = $('qpcr-qc');
  if (!box) return;
  box.innerHTML = '';
  if (!view.results) {
    box.appendChild(el('p', app.msg('qpcr.l486_0'), 'hint'));
    return;
  }
  const qc = view.results.qc || {};

  const skipped = qc.skipped_wells || [];
  const skippedList = el('ul', null, 'plain-list');
  skipped.forEach((item) => {
    skippedList.appendChild(
      el(
        'li',
        `${item.well} · ${item.group || '—'} · ${item.gene || '—'} · ${item.status || '—'}：${item.reason || ''}`,
      ),
    );
  });
  box.appendChild(qcSection(app.msg('qpcr.l501_0', { length: skipped.length }), [skippedList]));

  box.appendChild(
    qcSection(
      app.msg('qpcr.l505_0', { length: (qc.contamination || []).length }),
      (qc.contamination || []).map((text) => el('p', text)),
    ),
  );
  box.appendChild(
    qcSection(
      app.msg('qpcr.l511_0', { length: (qc.suspect_readings || []).length }),
      (qc.suspect_readings || []).map((text) => el('p', text)),
    ),
  );

  const calibratorNodes = [];
  if (qc.calibrator_missing) {
    calibratorNodes.push(el('p', app.msg('qpcr.l518_0')));
  } else {
    calibratorNodes.push(el('p', app.msg('qpcr.l520_0', { join: (qc.calibrators || []).join(' / ') || '—' })));
  }
  box.appendChild(qcSection(app.term('qpcr.l522_0'), calibratorNodes));

  const noTarget = (qc.warnings || []).filter((text) => String(text).includes('没有靶基因'));
  box.appendChild(qcSection(app.term('qpcr.l525_0'), noTarget.map((text) => el('p', text))));

  const joinNodes = [];
  const joinKeys = ['missing_in_result', 'missing_in_design', 'duplicate_in_design'];
  joinKeys.forEach((key) => {
    const items = qc[key] || [];
    if (items.length) {
      joinNodes.push(el('p', `${app.opt('qpcr.match_status', key)}：${items.join('、')}`));
    }
  });
  box.appendChild(qcSection(app.msg('qpcr.l539_0'), joinNodes));

  box.appendChild(
    qcSection(
      `warnings（${(qc.warnings || []).length}）`,
      (qc.warnings || []).map((text) => el('p', text)),
    ),
  );
}

/* ---------------- 三张图（落盘 → 磁盘读回 → 渲染） ---------------- */

/** 图区容器：动态插在操作条下方（不依赖 index.html 的静态结构）。 */
function figuresHost() {
  let box = $('qpcr-figures');
  if (box) return box;
  const anchor = $('qpcr-actions');
  if (!anchor || !anchor.parentNode) return null;
  box = el('section', null, 'qpcr-figures');
  box.id = 'qpcr-figures';
  anchor.parentNode.insertBefore(box, anchor.nextSibling);
  return box;
}

function clearFigures() {
  const box = $('qpcr-figures');
  if (box) box.innerHTML = '';
}

/** 用 /api/analysis/read 的返回（figures 字典）渲染；SVG 全部来自磁盘。 */
function renderFigures(data) {
  const box = figuresHost();
  if (!box) return;
  box.innerHTML = '';
  box.appendChild(el('h3', app.msg('qpcr.l579_0')));
  const figures = (data && data.figures) || {};
  const names = Object.keys(figures);
  if (!names.length) {
    box.appendChild(el('p', app.msg('qpcr.l583_0'), 'hint'));
    return;
  }
  names.forEach((name) => {
    const figure = document.createElement('figure');
    figure.className = 'qpcr-figure';
    figure.dataset.figure = name;
    figure.appendChild(el('figcaption', app.opt('qpcr.figure.captions', name, name)));
    // SVG 字符串来自 /api/analysis/read（经 sha256 校验的落盘文件）。
    figure.insertAdjacentHTML('beforeend', figures[name]);
    box.appendChild(figure);
  });
  const warnings = (data && data.warnings) || [];
  if (warnings.length) {
    const list = el('ul', null, 'qpcr-figure-warnings');
    warnings.forEach((text) => list.appendChild(el('li', text)));
    box.appendChild(list);
  }
}

async function generateFigures() {
  if (!view.selectedRecord) {
    app.notify(app.msg('qpcr.l605_0'));
    return;
  }
  try {
    showStatus(app.msg('qpcr.l609_0'));
    const run = await app.api(
      '/api/analysis/run',
      app.postOptions({
        path: app.state.project,
        exp: view.exp,
        method: 'qpcr_figures',
        record_ids: [view.selectedRecord],
        params: {},
      }),
    );
    const data = (run && run.data) || {};
    if (!data.analysis_id) throw new Error(app.msg('qpcr.l621_0'));
    const read = await app.api(
      app.withQuery('/api/analysis/read', {
        path: app.state.project,
        analysis_id: data.analysis_id,
      }),
    );
    renderFigures((read && read.data) || {});
    showStatus(app.msg('qpcr.l629_0', { analysis_id: data.analysis_id }));
    app.pushOutput(app.msg('qpcr.l630_0', { analysis_id: data.analysis_id }));
  } catch (err) {
    const box = figuresHost();
    if (box) {
      box.innerHTML = '';
      box.appendChild(el('h3', app.msg('qpcr.l635_0')));
      box.appendChild(
        el('p', app.msg('qpcr.l637_0', { err: (err && err.message) || String(err) }), 'field-error'),
      );
    }
    showStatus(app.msg('qpcr.l640_0'), true);
    app.handleError(err);
  }
}

/* ---------------- 投影下载 ---------------- */

async function downloadProjections() {
  if (!view.results) {
    app.notify(app.msg('qpcr.l649_0'));
    return;
  }
  try {
    const payload = { path: app.state.project, results: view.results };
    if (view.rawAsset) payload.xls = view.rawAsset;
    const body = await app.api('/api/qpcr/project', app.postOptions(payload));
    const data = body.data || {};
    app.downloadText(
      '扩增曲线.csv',
      (data.amplification && data.amplification.csv) || '',
      'text/csv;charset=utf-8',
    );
    app.downloadText(
      '孔位状态矩阵.csv',
      (data.plate_matrix && data.plate_matrix.csv) || '',
      'text/csv;charset=utf-8',
    );
    app.downloadText(
      '标准曲线.csv',
      (data.standard_curve && data.standard_curve.csv) || '',
      'text/csv;charset=utf-8',
    );
    app.downloadText(
      '标准曲线拟合摘要.json',
      JSON.stringify(
        {
          fits: data.summary ? data.summary.fits : [],
          issues: data.summary ? data.summary.issues : [],
          n_observations: data.summary ? data.summary.n_observations : 0,
        },
        null,
        2,
      ),
      'application/json;charset=utf-8',
    );
    showStatus(app.msg('qpcr.l685_0'));
    app.pushOutput(app.msg('qpcr.l686_0'));
  } catch (err) {
    app.handleError(err);
  }
}

/* ---------------- 载入 ---------------- */

function selectPlateForExp() {
  const item = view.experiments.find((entry) => entry.exp_id === view.exp);
  view.plates = (item && item.plates) || [];
  const keep = view.plates.some((plate) => plate.id === view.plate);
  if (!keep) view.plate = view.plates.length ? view.plates[0].id : null;
}

async function loadExperiment() {
  await loadDesign();
  await loadRecords();
  renderToolbar();
  renderActions();
  if (view.results) {
    renderGroups();
    renderQc();
    await loadBoard();
    renderWellDetail();
    return;
  }
  if (view.records.length) {
    await openRecord(view.records[0].record_id);
    return;
  }
  renderGroups();
  renderQc();
  renderWellDetail();
  showStatus(app.msg('qpcr.l720_0'));
}

export async function open() {
  if (!ensureShell()) return;
  if (view.project !== app.state.project) {
    resetView();
    view.project = app.state.project;
  }
  showError('');
  showStatus('');
  const host = $('qpcr-board');
  if (host && !host.dataset.bound) {
    host.dataset.bound = '1';
    host.addEventListener('click', onBoardClick);
  }
  try {
    const body = await app.api(
      app.withQuery('/api/qpcr/state', { path: app.state.project }),
    );
    view.experiments = (body.data && body.data.experiments) || [];
    if (!view.experiments.length) {
      if ($('qpcr-content')) $('qpcr-content').hidden = true;
      if ($('qpcr-empty')) $('qpcr-empty').hidden = false;
      return;
    }
    if ($('qpcr-empty')) $('qpcr-empty').hidden = true;
    if ($('qpcr-content')) $('qpcr-content').hidden = false;
    const known = view.experiments.some((item) => item.exp_id === view.exp);
    if (!known) {
      view.exp = view.experiments.some((item) => item.exp_id === app.state.exp)
        ? app.state.exp
        : view.experiments[0].exp_id;
      view.results = null;
      view.selectedWell = null;
      selectPlateForExp();
    } else {
      selectPlateForExp();
    }
    await loadExperiment();
  } catch (err) {
    app.handleError(err);
  }
}
