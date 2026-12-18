/* 术语列表渲染的共享纯函数（b-1128 从 views.mjs 抽出）。
 * 右栏「名词索引」与分析对话框「术语抽屉」共用同一渲染与搜索数据属性。 */
import { msg } from './app.js';

export function glossaryEscape(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

/* ---------------- 开源参考折叠 / 可点击链接（b-1153） ----------------
 * labels.json / messages.json 里的参考标注口径保持"项目名 + URL + license + 参考日期 2026-12-18"
 * 不变（test_labels 逐条断言），渲染层把句子末尾的参考串拆出来：
 * 正文只留说明；参考项目默认收进 <details>，展开后每项一条，项目名是指向 GitHub 的链接。
 */
export function parseReferenceText(text) {
  const raw = String(text || '');
  const marker = /(?:仅)?参考独立[^：:]*[：:]/.exec(raw);
  if (!marker) return { body: raw, refs: [] };
  const body = raw.slice(0, marker.index).trimEnd();
  const headerDateMatch = /参考日期\s*([0-9]{4}-[0-9]{2}-[0-9]{2})/.exec(marker[0]);
  const headerDate = headerDateMatch ? headerDateMatch[1] : '';
  const tail = raw.slice(marker.index + marker[0].length);
  const refs = [];
  const entryRe = /([A-Za-z][A-Za-z0-9_.-]*)\s*[（(]([^）)]*)[）)]/g;
  let found;
  while ((found = entryRe.exec(tail)) !== null) {
    const name = found[1];
    const inside = found[2];
    const urlMatch = /https?:\/\/[^\s,，）)]+/.exec(inside);
    if (!urlMatch) continue;
    const url = urlMatch[0].replace(/[。；;]+$/, '');
    const tokens = inside.split(/[,，]/).map((item) => item.trim()).filter(Boolean);
    let license = '';
    let note = '';
    for (const token of tokens) {
      if (/^https?:\/\//i.test(token)) continue;
      if (/参考日期/.test(token)) continue;
      if (/参考/.test(token) || /公式参考/.test(token)) { note = token; continue; }
      if (!license) license = token;
    }
    const dateMatch = /参考日期\s*([0-9]{4}-[0-9]{2}-[0-9]{2})/.exec(inside);
    refs.push({
      name,
      license,
      note,
      url,
      date: dateMatch ? dateMatch[1] : headerDate,
    });
  }
  if (!refs.length) return { body: raw, refs: [] };
  return { body, refs };
}

export function referenceDetailsHtml(refs) {
  const items = (refs || []).map((item) => {
    const licenseText = item.license
      ? `${item.license}${item.note ? `（${item.note}）` : ''}`
      : '';
    return '<li data-reference-project="' + glossaryEscape(item.name) + '">'
      + `<a href="${glossaryEscape(item.url)}" target="_blank" rel="noopener noreferrer">${glossaryEscape(item.name)}</a>`
      + (licenseText ? ` <span class="reference-license">${glossaryEscape(licenseText)}</span>` : '')
      + ` <span class="reference-url">${glossaryEscape(item.url)}</span>`
      + (item.date ? ` <span class="reference-date">${glossaryEscape(msg('analysis.references.date', { date: item.date }))}</span>` : '')
      + '</li>';
  }).join('');
  const summary = msg('analysis.references.summary', { count: refs.length });
  return `<details class="reference-collapse"><summary>${glossaryEscape(summary)}</summary>`
    + `<ul class="reference-list">${items}</ul></details>`;
}

/** 纯文本 → 正文 + 折叠参考列表（没有参考标注时等价于 glossaryEscape）。 */
export function renderReferenceHtml(text) {
  const parsed = parseReferenceText(text);
  if (!parsed.refs.length) return glossaryEscape(parsed.body);
  return glossaryEscape(parsed.body) + referenceDetailsHtml(parsed.refs);
}

/**
 * 通用术语列表（b-1128 从 glossaryHtml 抽出）：按 code 列表渲染术语折叠区，
 * 供右栏「名词索引」与分析对话框术语抽屉共用同一渲染 / 搜索数据属性。
 *
 * @param {string[]} codes 术语 code 列表（labels.json 的 code）
 * @param {Object} labelsByCode labels.json 的 code → 条目
 * @param {Object} [options] view / excludeCodes / detailsClass / textCodes / showEmpty
 * @returns {string}
 */
export function glossaryCodesHtml(codes, labelsByCode, options = {}) {
  const opts = options || {};
  const labels = labelsByCode || {};
  const excludeCodes = opts.excludeCodes || [];
  const uiText = (code, field, fallback) => {
    const entry = labels[code];
    return (entry && String(entry[field] || '').trim()) || fallback;
  };
  const searchCode = opts.searchCode || 'shell.glossary.search';
  const clearCode = opts.clearCode || 'shell.glossary.clear';
  const emptyCode = opts.emptyCode || 'shell.glossary.empty';
  const placeholder = uiText(searchCode, 'definition', '输入关键词过滤术语');
  const searchLabel = uiText(searchCode, 'zh', '搜索术语');
  const clearLabel = uiText(clearCode, 'zh', '清空');
  const emptyLabel = uiText(emptyCode, 'definition');
  const excluded = new Set(excludeCodes);
  const seen = new Set();
  const rows = [];
  (codes || []).forEach((code) => {
    if (excluded.has(code) || seen.has(code)) return;
    seen.add(code);
    const entry = labels[code];
    const definition = entry && String(entry.definition || '').trim();
    if (!definition) return;
    const alt = [entry.en || '']
      .concat(Array.isArray(entry.aliases) ? entry.aliases : [])
      .filter(Boolean)
      .join(' / ');
    const altHtml = alt ? ` <span class="glossary-alt">（${glossaryEscape(alt)}）</span>` : '';
    /* b-710：把术语名 / 英文别名 / 释义一起放进 data 属性，供前端子串过滤。 */
    const helpText = opts.includeHelp && entry.help ? String(entry.help).trim() : '';
    const searchText = [entry.zh || code, alt, definition, helpText].filter(Boolean).join(' ');
    rows.push(
      `<dt data-glossary-text="${glossaryEscape(searchText.toLowerCase())}">` +
        `${glossaryEscape(entry.zh || code)}${altHtml}</dt>` +
        `<dd>${renderReferenceHtml(definition)}</dd>` +
        (helpText ? `<dd class="glossary-help muted">${glossaryEscape(helpText)}</dd>` : ''),
    );
  });
  if (!rows.length) {
    return opts.showEmpty && emptyLabel ? `<p class="muted">${glossaryEscape(emptyLabel)}</p>` : '';
  }
  const viewAttr = opts.view !== undefined
    ? ` data-glossary-view="${glossaryEscape(opts.view)}"`
    : '';
  const detailsClass = opts.detailsClass || 'view-glossary';
  const openAttr = opts.open === false ? '' : ' open';
  return (
    `<details class="${glossaryEscape(detailsClass)}"${viewAttr}${openAttr}>` +
    msg('views.l265_0', { length: rows.length }) +
    '<div class="glossary-filter" style="display:flex;gap:4px;margin:4px 0">' +
    `<input type="search" class="glossary-search" data-glossary-search ` +
    `placeholder="${glossaryEscape(placeholder)}" aria-label="${glossaryEscape(searchLabel)}">` +
    `<button type="button" class="glossary-clear secondary" data-glossary-clear hidden>` +
    `${glossaryEscape(clearLabel)}</button>` +
    '</div>' +
    `<dl class="meta-list">${rows.join('')}</dl>` +
    `<p class="glossary-empty muted" data-glossary-empty hidden>` +
    `${glossaryEscape(emptyLabel)}</p>` +
    '</details>'
  );
}


