/* 右栏「本页信息」的操作习惯区（b-1054）。
 * 纯数据 / 纯函数：不碰 DOM，labels.json 是唯一文案来源（code 引用）。
 * 通用习惯来自 GLOBAL_HABIT_CODES；本页习惯由视图描述符的 habits 字段给出。
 */
export const GLOBAL_HABIT_CODES = [
  'habit.global.command_palette',
  'habit.global.open_settings',
  'habit.global.toggle_explorer',
  'habit.global.toggle_panel',
  'habit.global.open_folder',
  'habit.global.new_experiment',
  'habit.global.save',
  'habit.global.close_tab',
  'habit.global.new_tab',
  'habit.global.design_undo',
  'habit.global.dismiss',
  'habit.global.palette_nav',
  'habit.global.tree_keys',
  'habit.global.tree_click_replace',
  'habit.global.tree_click_new',
  'habit.global.tree_drag_new',
  'habit.global.tour_keys',
];

function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function uiText(labels, code, field, fallback) {
  const entry = labels[code];
  return (entry && String(entry[field] || '').trim()) || fallback;
}

function habitRows(codes, labelsByCode) {
  const labels = labelsByCode || {};
  const seen = new Set();
  const rows = [];
  (codes || []).forEach((code) => {
    if (seen.has(code)) return;
    seen.add(code);
    const entry = labels[code];
    const definition = entry && String(entry.definition || '').trim();
    if (!definition) return;
    const name = String(entry.zh || code).trim();
    const keys = String(entry.help || '').trim();
    const searchText = [keys, name, definition].filter(Boolean).join(' ').toLowerCase();
    const keyHtml = keys ? `<kbd>${escapeHtml(keys)}</kbd> ` : '';
    rows.push(
      `<dt data-habit-text="${escapeHtml(searchText)}">` +
        `${keyHtml}${escapeHtml(name)}</dt>` +
        `<dd>${escapeHtml(definition)}</dd>`,
    );
  });
  return rows;
}

/**
 * 渲染右栏「通用习惯（N）」与「本页习惯（N）」两个折叠区。
 * @param {string} view 视图 id
 * @param {Object} labelsByCode labels.json 的 code → 条目
 * @param {string[]} [viewCodes] 视图描述符的 habits code 列表
 * @returns {string}
 */
export function habitsHtml(view, labelsByCode, viewCodes = []) {
  const labels = labelsByCode || {};
  const globalTitle = uiText(labels, 'shell.habits.global', 'zh', '通用习惯');
  const viewTitle = uiText(labels, 'shell.habits.view', 'zh', '本页习惯');
  const emptyText = uiText(labels, 'shell.habits.empty', 'definition', '当前页暂无专属习惯');
  const globalRows = habitRows(GLOBAL_HABIT_CODES, labels);
  const viewRows = habitRows(viewCodes, labels);
  const globalBody = globalRows.length
    ? `<dl class="meta-list">${globalRows.join('')}</dl>`
    : `<p class="habits-empty muted">${escapeHtml(emptyText)}</p>`;
  const viewBody = viewRows.length
    ? `<dl class="meta-list">${viewRows.join('')}</dl>`
    : `<p class="habits-empty muted" data-habits-empty>${escapeHtml(emptyText)}</p>`;
  return (
    `<div class="view-habits-groups" data-habits-view="${escapeHtml(view)}">` +
    `<details class="view-habits" data-habits-group="global" open>` +
    `<summary>${escapeHtml(globalTitle)}（${globalRows.length}）</summary>${globalBody}</details>` +
    `<details class="view-habits" data-habits-group="view" open>` +
    `<summary>${escapeHtml(viewTitle)}（${viewRows.length}）</summary>${viewBody}</details>` +
    `</div>`
  );
}
