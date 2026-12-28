/* qPCR 板图 / 孔详情 / 分组聚合的共享渲染层（b-1550）。
 *
 * 分析视图（qpcr.js）与实验记录页（records.js）共用：中立模块，不带模块级
 * view / results 状态；每次调用显式传入容器 id 与数据。DOM 结构复用既有
 * #qpcr-* / #records-qpcr-* 容器与 .qpcr-layout / .qpcr-board / .plate-svg 样式。
 */

function docOf(root) {
  return root || (typeof document !== 'undefined' ? document : null);
}

function el(doc, tag, text, className) {
  const node = doc.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = String(text);
  if (className) node.className = className;
  return node;
}

function numText(value, digits) {
  if (value === null || value === undefined || value === '') return '—';
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  const shown = digits === undefined ? numeric : Number(numeric.toFixed(digits));
  return Number.isInteger(shown) ? String(shown) : String(shown);
}

function buildQuery(params) {
  const parts = [];
  Object.keys(params || {}).forEach((key) => {
    const value = params[key];
    if (value === undefined || value === null || value === '') return;
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(String(value))}`);
  });
  return parts.join('&');
}

async function fetchBoardSvg({ api, withQuery, project, exp, plate }) {
  const params = { path: project, exp, plate: plate || undefined };
  const url = withQuery
    ? withQuery('/api/board.svg', params)
    : `/api/board.svg?${buildQuery(params)}`;
  const body = await api(url);
  if (typeof body === 'string') return { svg: body };
  return (body && body.data) || {};
}

/** 设计侧 96 孔板（按组别着色 + 完整标签）：GET /api/board.svg。
 *  b-1554：容器可为 id（containerId）或元素引用（container），供多导入卡片复用。 */
export async function ensureDesignBoard({ api, withQuery, project, exp, plate, containerId, container, root }) {
  const doc = docOf(root);
  const host = container || (doc && containerId ? doc.getElementById(containerId) : null);
  if (!host || !project || !exp) return null;
  try {
    const data = await fetchBoardSvg({ api, withQuery, project, exp, plate });
    host.innerHTML = data.svg || '';
    return data;
  } catch (err) {
    host.textContent = String((err && err.message) || err || '');
    return null;
  }
}

/** 状态着色 96 孔板（默认 POST /api/qpcr/board）：返回 {svg, legend, well_labels}。
 *  b-1554：容器/图例可为元素引用，endpoint/buildPayload 可传（抗氧化结果板复用）。 */
export async function ensureStatusBoard({
  api, postOptions, project, exp, plate, results, containerId, legendId, root,
  container, legend, endpoint, buildPayload,
}) {
  const doc = docOf(root);
  const host = container || (doc && containerId ? doc.getElementById(containerId) : null);
  if (!host) return null;
  if (!results && !buildPayload) return null;
  const payload = buildPayload
    ? buildPayload({ project, exp, plate, results })
    : {
      path: project,
      exp,
      plate: plate || undefined,
      results,
    };
  try {
    const options = postOptions
      ? postOptions(payload)
      : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      };
    const body = await api(endpoint || '/api/qpcr/board', options);
    const data = (body && body.data) || {};
    host.innerHTML = data.svg || '';
    renderLegend({ doc, legendId, legend, items: data.legend || [] });
    return data;
  } catch (err) {
    host.textContent = String((err && err.message) || err || '');
    return null;
  }
}

function renderLegend({ doc, legendId, legend, items }) {
  const box = legend || (doc && legendId ? doc.getElementById(legendId) : null);
  if (!box) return;
  box.innerHTML = '';
  (items || []).forEach((item) => {
    const row = el(doc, 'span', null, 'qpcr-legend-item');
    const swatch = el(doc, 'span', null, 'qpcr-swatch');
    swatch.style.background = item.color || '#b8c2cc';
    row.appendChild(swatch);
    row.appendChild(doc.createTextNode(item.label || ''));
    box.appendChild(row);
  });
}

/** 同步多块板上的选中孔（selected 样式）。
 *  b-1554：支持元素数组（containers）与多选（selectedWells）；旧调用不变。 */
export function applySelection({ containerIds, containers, selectedWell, selectedWells, root }) {
  const doc = docOf(root);
  if (!doc) return;
  const hosts = [];
  (containers || []).forEach((host) => {
    if (host) hosts.push(host);
  });
  (containerIds || []).forEach((containerId) => {
    const host = doc.getElementById(containerId);
    if (host) hosts.push(host);
  });
  const multi = Array.isArray(selectedWells);
  const wanted = new Set(multi ? selectedWells : []);
  if (selectedWell) wanted.add(selectedWell);
  hosts.forEach((host) => {
    host.querySelectorAll('[data-well]').forEach((rect) => {
      const on = multi
        ? wanted.has(rect.dataset.well)
        : rect.dataset.well === selectedWell;
      rect.classList.toggle('selected', on);
    });
  });
}

/** 给多块板绑定点击选孔（每块容器只绑一次，回调收到孔名与事件）。
 *  b-1554：容器可为元素数组（containers）或 id 数组；绑定标记键可传（key）。 */
export function bindWellClick({ containerIds, containers, onWell, root, key }) {
  const doc = docOf(root);
  if (!doc) return;
  const hosts = [];
  (containers || []).forEach((host) => {
    if (host) hosts.push(host);
  });
  (containerIds || []).forEach((containerId) => {
    const host = doc.getElementById(containerId);
    if (host) hosts.push(host);
  });
  const flag = key || 'qpcrWellBound';
  hosts.forEach((host) => {
    if (host.dataset[flag] === '1') return;
    host.dataset[flag] = '1';
    host.addEventListener('click', (event) => {
      const rect = event.target && event.target.closest
        ? event.target.closest('[data-well]')
        : null;
      if (!rect) return;
      onWell(rect.dataset.well, event);
    });
  });
}

function flagText(flags, term, msg) {
  if (!flags) return term('qpcr.l371_0');
  const names = Object.keys(flags).filter((name) => Boolean(flags[name]));
  return names.length ? names.join(' / ') : term('qpcr.l373_0');
}

function metaRows(doc, host, rows) {
  const list = el(doc, 'dl', null, 'meta-list');
  rows.forEach(([key, value]) => {
    list.appendChild(el(doc, 'dt', key));
    list.appendChild(el(doc, 'dd', value === null || value === undefined || value === '' ? '—' : value));
  });
  host.appendChild(list);
}

/** 孔详情：结果侧（Ct / amp_status / 熔解 / 基线 / 阈值 / flags）+ 设计侧字段。 */
export function renderWellDetail({
  box, results, boardWells, selectedWell, term, msg, opt, num, root,
}) {
  const doc = docOf(root);
  if (!box || !doc) return;
  const t = term || ((code, fallback) => fallback || code);
  const m = msg || ((code) => code);
  const o = opt || ((code, fallback) => fallback || code);
  const n = num || numText;
  box.innerHTML = '';
  box.appendChild(el(doc, 'h3', t('qpcr.well_detail', '孔详情')));
  const well = selectedWell;
  if (!well) {
    box.appendChild(el(doc, 'p', m('qpcr.l392_0'), 'hint'));
    return;
  }
  const result = ((results && results.wells) || []).find((item) => item.well === well);
  const design = (boardWells || {})[well] || {};
  box.appendChild(el(doc, 'p', well, 'selection-count'));

  box.appendChild(el(doc, 'h4', t('qpcr.l401_0')));
  if (!result) {
    box.appendChild(el(doc, 'p', m('qpcr.l403_0'), 'hint'));
  } else {
    const peaks = (result.melt_peaks || [])
      .map((peak) => `${n(peak.tm)} °C / ${n(peak.height)}`)
      .join('；');
    metaRows(doc, box, [
      ['Ct', n(result.ct)],
      [t('qpcr.l410_0'), result.amp_status || '—'],
      [t('qpcr.l411_0'), result.status || '—'],
      [m('qpcr.l412_0'), peaks || `${n(result.melt_peak_tm)} °C / ${n(result.melt_peak_height)}`],
      [o('qpcr.detail', 'baseline'), `${n(result.baseline_start)} – ${n(result.baseline_end)}`],
      [t('qpcr.l414_0'), n(result.ct_threshold)],
      [t('qpcr.l415_0'), flagText(result.flags, t, m)],
    ]);
  }

  box.appendChild(el(doc, 'h4', t('qpcr.l419_0')));
  const group = result && result.group_label
    ? result.group_label
    : design.group_label || design.group_name || design.group_alias;
  const bio = result && result.replicate_bio !== undefined ? result.replicate_bio : design.replicate_bio;
  const tech = result && result.replicate_tech !== undefined ? result.replicate_tech : design.replicate_tech;
  const repeat = result && result.repeat !== undefined && result.repeat !== null ? result.repeat : null;
  metaRows(doc, box, [
    [t('qpcr.l427_0'), group || '—'],
    [t('qpcr.l428_0'), (result && result.gene) || design.gene || '—'],
    [t('qpcr.l429_0'), n((result && result.dilution) || design.dilution)],
    [t('qpcr.l430_0'), repeat || m('qpcr.l430_1', { bio: n(bio), tech: n(tech) })],
    [t('qpcr.l431_0'), (result && result.well_type) || design.well_type || '—'],
    [t('qpcr.l432_0'), design.full_label || (result && result.full_label) || '—'],
  ]);
  if (result && result.aggregation_included === false) {
    box.appendChild(el(doc, 'p', m('qpcr.l435_0', { skip_reason: result.skip_reason || '—' }), 'hint'));
  }
}

/** 通用 meta 段落列表（b-1554）：title + sections[{title, rows:[[键,值]]}]。 */
export function renderMetaSections({ box, title, sections, root }) {
  const doc = docOf(root);
  if (!box || !doc) return;
  box.innerHTML = '';
  if (title) box.appendChild(el(doc, 'h3', title));
  (sections || []).forEach((section) => {
    if (section.title) box.appendChild(el(doc, 'h4', section.title));
    metaRows(
      doc,
      box,
      (section.rows || []).map(([key, value]) => [
        key,
        value === null || value === undefined || value === '' ? '—' : value,
      ]),
    );
  });
}

/** 分组聚合表（默认 qPCR 9 列：组别/基因/n/有效孔/均值 Ct/SD/ΔCt/ΔΔCt/相对表达量）。
 *  b-1554：传 headers + rows 时按通用列渲染（抗氧化分组结果表复用）。 */
export function renderGroupsTable({ body, table, empty, results, num, root, headers, rows }) {
  const doc = docOf(root);
  if (!body || !table || !empty || !doc) return;
  const n = num || numText;
  body.innerHTML = '';
  if (Array.isArray(headers) && Array.isArray(rows)) {
    empty.hidden = rows.length > 0;
    table.hidden = rows.length === 0;
    const thead = table.querySelector('thead');
    if (thead) {
      thead.innerHTML = '';
      const headRow = doc.createElement('tr');
      headers.forEach((text) => headRow.appendChild(el(doc, 'th', text)));
      thead.appendChild(headRow);
    }
    rows.forEach((cells) => {
      const row = doc.createElement('tr');
      (cells || []).forEach((value) => {
        row.appendChild(el(doc, 'td', value === null || value === undefined ? '—' : value));
      });
      body.appendChild(row);
    });
    return;
  }
  const groups = (results && results.groups) || [];
  empty.hidden = groups.length > 0;
  table.hidden = groups.length === 0;
  groups.forEach((group) => {
    const row = doc.createElement('tr');
    const cells = [
      group.group,
      group.gene,
      n(group.n),
      n(group.valid),
      n(group.mean_ct, 4),
      n(group.sd, 4),
      n(group.dct, 4),
      n(group.ddct, 4),
      n(group.rel_expr, 4),
    ];
    cells.forEach((value) => {
      row.appendChild(el(doc, 'td', value === null || value === undefined ? '—' : value));
    });
    body.appendChild(row);
  });
}

export { numText };
