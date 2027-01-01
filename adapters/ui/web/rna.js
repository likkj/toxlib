/* RNA 结果录入（b-542）：从 qPCR 视图拆出的独立模块。
 * 只做表单 / 保存 / 列表 / 照片；存储与端点仍是 Experiment.rna_measurements 与
 * /api/qpcr/rna、/api/qpcr/photo（语义未改，照片照旧落 assets/rna/）。
 * 实验由本视图自己选（实验下拉 + host.selectExperiment），不依赖 qpcr.js 的模块状态。 */

import * as app from './app.js';

const $ = (id) => document.getElementById(id);

const view = {
  project: null,
  exp: null,
  experiments: [],
  records: [],
  photoPath: '',
  host: null,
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
  const box = $('rna-error');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
}

function showStatus(message) {
  const box = $('rna-status');
  if (!box) return;
  box.hidden = !message;
  box.textContent = message || '';
}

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

function inputControl(id, type, value, attrs) {
  const control = document.createElement('input');
  control.id = id;
  control.type = type || 'text';
  Object.keys(attrs || {}).forEach((key) => control.setAttribute(key, attrs[key]));
  control.value = value === undefined || value === null ? '' : String(value);
  return control;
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

/* ---------------- 表单 ---------------- */

function renderForm() {
  const host = $('rna-form');
  if (!host || host.dataset.bound) return;
  host.dataset.bound = '1';
  host.innerHTML = '';
  const grid = el('div', null, 'qpcr-form-grid');

  grid.appendChild(field('qpcr.concentration', 'rna-conc',
    inputControl('rna-conc', 'number', '', { step: 'any', min: '0' }), { fallback: '浓度' }));
  grid.appendChild(field('qpcr.a260_280', 'rna-a260-280',
    inputControl('rna-a260-280', 'number', '', { step: 'any', min: '0' }), { fallback: 'A260/280' }));
  grid.appendChild(field('qpcr.a260_230', 'rna-a260-230',
    inputControl('rna-a260-230', 'number', '', { step: 'any', min: '0' }), { fallback: 'A260/230' }));
  grid.appendChild(field('qpcr.measured_date', 'rna-date',
    inputControl('rna-date', 'date', new Date().toISOString().slice(0, 10)), { fallback: '测量日期' }));
  grid.appendChild(field('qpcr.rna_source', 'rna-source',
    selectControl('rna-source', { 手打: '手打', AI: 'AI', 照片: '照片' }, '手打'), { fallback: '来源' }));

  const photoWrap = el('div', null, 'field');
  photoWrap.dataset.field = 'qpcr.photo';
  photoWrap.appendChild(el('label', term('qpcr.photo', '照片')));
  const photoRow = el('div', null, 'row');
  const photoButton = el('button', app.msg('rna.l117_0'), 'secondary mini-btn');
  photoButton.type = 'button';
  photoButton.id = 'rna-photo-button';
  photoButton.addEventListener('click', choosePhoto);
  photoRow.appendChild(photoButton);
  const photoPath = el('span', app.term('rna.l122_0'), 'hint');
  photoPath.id = 'rna-photo-path';
  photoRow.appendChild(photoPath);
  photoWrap.appendChild(photoRow);
  photoWrap.appendChild(el('p', termHelp('qpcr.photo', ''), 'hint'));
  /* b-667：macOS 上原生弹窗可能不可用；保留可编辑路径兜底。b-794：收进默认收起的「高级」。 */
  const manualWrap = el('div', null, 'field');
  const manualLabel = el('label', term('path.manual', '文件路径'));
  manualLabel.htmlFor = 'rna-photo-input';
  manualWrap.appendChild(manualLabel);
  const manualInput = el('input');
  manualInput.type = 'text';
  manualInput.id = 'rna-photo-input';
  manualInput.spellcheck = false;
  manualWrap.appendChild(manualInput);
  manualWrap.appendChild(el('p', termHelp('path.manual', ''), 'hint'));
  const manualDetails = el('details', null, 'record-grid-advanced');
  manualDetails.appendChild(el('summary', term('path.advanced', '高级')));
  manualDetails.appendChild(manualWrap);
  photoWrap.appendChild(manualDetails);
  grid.appendChild(photoWrap);
  host.appendChild(grid);

  const actions = el('div', null, 'row');
  const save = el('button', app.term('rna.l146_0'));
  save.type = 'button';
  save.id = 'rna-save';
  save.addEventListener('click', saveRecord);
  actions.appendChild(save);
  host.appendChild(actions);
  host.appendChild(
    el('p', app.msg('rna.l153_0'), 'hint'),
  );
}

async function choosePhoto() {
  try {
    /* b-667：手填路径优先（macOS 上原生弹窗可能不可用）。 */
    const manual = (($('rna-photo-input') || {}).value || '').trim();
    let file = manual;
    if (!file) {
      const body = await app.api(
        '/api/dialog/files',
        app.postOptions({
          filetypes: [
            { label: app.term('rna.l167_0'), pattern: '*.png *.jpg *.jpeg *.webp *.bmp' },
            { label: app.term('rna.l168_0'), pattern: '*.*' },
          ],
          initial: app.state.project || undefined,
        }),
      );
      const paths = (body.data && body.data.paths) || [];
      if (!paths.length) return;
      file = paths[0];
    }
    const measured = (($('rna-date') || {}).value || '').trim();
    const saved = await app.api(
      '/api/qpcr/photo',
      app.postOptions({
        path: app.state.project,
        file,
        sample_id: 'rna',
        measured_date: measured || undefined,
      }),
    );
    view.photoPath = saved.data.path;
    const label = $('rna-photo-path');
    if (label) label.textContent = app.msg('rna.l189_0', { path: saved.data.path });
    app.notify(app.msg('rna.l190_0'));
  } catch (err) {
    app.handleError(err);
  }
}

async function saveRecord() {
  showError('');
  showStatus('');
  if (!app.state.project || !view.exp) {
    showError(app.msg('rna.l200_0'));
    return;
  }
  const concentration = ($('rna-conc') || {}).value || '';
  if (concentration === '') {
    showError(app.msg('rna.l205_0'));
    return;
  }
  /* b-634：界面不再有「样本」输入项，也不再写 sample_id。旧视图按一行批记录
     提交（组留空 → 记录层归为「未分组」），存进实验记录层 kind=rna。 */
  const values = { '浓度': Number(concentration) };
  const ratio1 = ($('rna-a260-280') || {}).value || '';
  const ratio2 = ($('rna-a260-230') || {}).value || '';
  if (ratio1 !== '') values['A260/280'] = Number(ratio1);
  if (ratio2 !== '') values['A260/230'] = Number(ratio2);
  const payload = {
    path: app.state.project,
    exp: view.exp,
    rows: [{ group: '', instrument: '', well: '', blank: false, values }],
    measured_date: (($('rna-date') || {}).value || '').trim(),
    source: ($('rna-source') || {}).value || '手打',
  };
  if (view.photoPath) payload.photo_path = view.photoPath;
  try {
    await app.api('/api/qpcr/rna', app.postOptions(payload));
    view.photoPath = '';
    const label = $('rna-photo-path');
    if (label) label.textContent = app.term('rna.l227_0');
    showStatus(app.msg('rna.l228_0'));
    app.notify(app.msg('rna.l229_0'));
    await loadList();
  } catch (err) {
    app.handleError(err);
  }
}

/* ---------------- 列表 ---------------- */

async function loadList() {
  if (!app.state.project || !view.exp) return;
  try {
    const body = await app.api(
      app.withQuery('/api/qpcr/rna', { path: app.state.project, exp: view.exp }),
    );
    view.records = (body.data && body.data.measurements) || [];
  } catch (err) {
    view.records = [];
  }
  renderList();
}

function renderList() {
  const body = $('rna-body');
  const empty = $('rna-list-empty');
  if (!body || !empty) return;
  body.innerHTML = '';
  empty.hidden = view.records.length > 0;
  view.records.forEach((record) => {
    const row = document.createElement('tr');
    row.appendChild(el('td', record.group || '—'));
    row.appendChild(el('td', record.well || '—'));
    row.appendChild(el('td', record.replicate != null ? String(record.replicate) : '—'));
    row.appendChild(el('td', num(record.a230)));
    row.appendChild(el('td', num(record.a260)));
    row.appendChild(el('td', num(record.a280)));
    row.appendChild(el('td', `${num(record.concentration_ng_ul)} ng/µL`));
    row.appendChild(el('td', record.measured_date || '—'));
    row.appendChild(el('td', record.source || '—'));
    const photoCell = el('td');
    if (record.photo && record.photo.path) {
      photoCell.appendChild(el('p', record.photo.path, 'hint'));
      /* b-795：与记录照片一致，改用应用内弹窗预览，不打开外部查看器。 */
      const preview = el('button', app.term('rna.l267_0'), 'secondary mini-btn');
      preview.type = 'button';
      preview.addEventListener('click', () => {
        if (typeof app.openImagePreview === 'function') {
          app.openImagePreview(app.state.project, record.photo.path);
        }
      });
      photoCell.appendChild(preview);
    } else {
      photoCell.textContent = '—';
    }
    row.appendChild(photoCell);
    const actionCell = el('td');
    const fill = el('button', app.term('rna.l280_0'), 'secondary mini-btn');
    fill.type = 'button';
    fill.addEventListener('click', () => {
      if ($('rna-conc') && record.concentration_ng_ul != null) {
        $('rna-conc').value = num(record.concentration_ng_ul);
      }
      if ($('rna-a260-280') && record.a260_280 != null) {
        $('rna-a260-280').value = num(record.a260_280);
      }
      if ($('rna-a260-230') && record.a260_230 != null) {
        $('rna-a260-230').value = num(record.a260_230);
      }
      if ($('rna-date')) $('rna-date').value = record.measured_date || '';
      if ($('rna-source')) $('rna-source').value = record.source || '手打';
    });
    actionCell.appendChild(fill);
    row.appendChild(actionCell);
    body.appendChild(row);
  });
}

/* ---------------- 载入 ---------------- */

function ensureShell() {
  const hasProject = Boolean(app.state.project);
  const empty = $('rna-empty');
  const content = $('rna-content');
  if (empty) empty.hidden = hasProject;
  if (content) content.hidden = !hasProject;
  return hasProject;
}

function currentExperiments() {
  return view.experiments.map((item) => item.exp_id);
}

function fillExperimentSelect() {
  const select = $('rna-exp');
  if (!select) return;
  select.innerHTML = '';
  view.experiments.forEach((item) => {
    const option = document.createElement('option');
    option.value = item.exp_id;
    option.textContent = item.title || item.exp_id;
    select.appendChild(option);
  });
  select.value = view.exp || '';
}

function bindOnce() {
  const select = $('rna-exp');
  if (select && !select.dataset.bound) {
    select.dataset.bound = '1';
    select.addEventListener('change', () => {
      view.exp = select.value;
      if (view.host && view.host.selectExperiment) view.host.selectExperiment(view.exp);
      loadList();
    });
  }
  renderForm();
}

export async function open(host) {
  if (host) view.host = host;
  if (!ensureShell()) return;
  if (view.project !== app.state.project) {
    view.project = app.state.project;
    view.exp = null;
    view.experiments = [];
    view.records = [];
    view.photoPath = '';
  }
  showError('');
  showStatus('');
  bindOnce();
  try {
    const body = await app.api(
      app.withQuery('/api/qpcr/state', { path: app.state.project }),
    );
    view.experiments = (body.data && body.data.experiments) || [];
  } catch (err) {
    view.experiments = [];
  }
  const empty = $('rna-empty');
  const content = $('rna-content');
  if (!view.experiments.length) {
    if (empty) empty.hidden = false;
    if (content) content.hidden = true;
    return;
  }
  if (empty) empty.hidden = true;
  if (content) content.hidden = false;
  const ids = currentExperiments();
  /* 独立视图自己定实验：优先当前实验（若它是 qPCR 目的），否则保留 / 取第一个。 */
  if (ids.includes(app.state.exp)) view.exp = app.state.exp;
  else if (!ids.includes(view.exp)) view.exp = ids[0];
  fillExperimentSelect();
  if (view.host && view.host.selectExperiment && app.state.exp !== view.exp) {
    view.host.selectExperiment(view.exp);
  }
  await loadList();
}
