/* 顶栏命令面板的纯函数（b-490）：匹配阶梯、命中高亮、分组排序。
 * 不碰 DOM，由 `node --test tests/ui/palette.test.mjs` 直接覆盖。
 *
 * 匹配阶梯照 match-sorter 的前几档（完全相等 > 前缀 > 词首 > 包含 > 顺序模糊），
 * 中文可直接比较。功能别名与分组显示名是数据，b-908 起放在 options.json
 * （`palette.alias` / `palette.group`），由 shell.js 取好后传进来，本模块保持纯函数。
 * 例：别名 `'tool:entities': ['化合物', '实体']` 仍在 options.json，只是不再硬编码在源码。 */

export const GROUP_ORDER = { tool: 0, object: 1, run: 2, tour: 3 };

const SEPARATORS = /[\s\-_/\\.,;:!?·、，。；：（）()\[\]{}「」《》<>"'`]/;

export function normalizeQuery(value) {
  return String(value == null ? '' : value).trim().toLowerCase();
}

function isWordStart(text, index) {
  if (index <= 0) return true;
  return SEPARATORS.test(text[index - 1]);
}

function range(start, length) {
  const out = [];
  for (let i = 0; i < length; i += 1) out.push(start + i);
  return out;
}

/**
 * 给一段文字打分。返回 `{score, positions}`；不命中返回 null。
 * positions 是命中字符在原文中的下标（供 <mark> 高亮）。
 */
export function scoreText(text, query) {
  const q = normalizeQuery(query);
  const source = String(text == null ? '' : text);
  const t = source.toLowerCase();
  if (!q || !t) return null;
  const index = t.indexOf(q);
  if (index >= 0) {
    let tier;
    if (t === q) tier = 1000;
    else if (index === 0) tier = 800;
    else if (isWordStart(t, index)) tier = 600;
    else tier = 400;
    return {
      score: tier - Math.min(t.length - q.length, 99) - Math.min(index, 99),
      positions: range(index, q.length),
    };
  }
  /* 顺序模糊：查询的每个字符按序出现即可，跳过的字符扣分。 */
  const positions = [];
  let cursor = 0;
  for (const ch of q) {
    const found = t.indexOf(ch, cursor);
    if (found < 0) return null;
    positions.push(found);
    cursor = found + 1;
  }
  const gaps = positions[positions.length - 1] - positions[0] + 1 - positions.length;
  return { score: 200 - gaps - Math.min(positions[0], 99), positions };
}

/**
 * 条目匹配：名称优先，别名同阶梯参与。命中别名时返回 `field: 'alias'`，
 * 渲染层据此显示「别名：xxx」而不是在名称上打标。
 */
export function matchItem(item, query) {
  const q = normalizeQuery(query);
  if (!q) return { score: 0, positions: [] };
  let best = null;
  const title = scoreText(item.name, q);
  if (title) best = { ...title, field: 'name' };
  (item.aliases || []).forEach((alias) => {
    if (!alias) return;
    const hit = scoreText(alias, q);
    if (hit && (!best || hit.score > best.score)) {
      best = { ...hit, field: 'alias', alias };
    }
  });
  return best;
}

/**
 * 过滤 + 分组排序：功能 → 实验对象 → 运行记录（组内按分数降序）。
 * 运行记录的组内顺序由调用方保证（服务端 created_at 倒序）；JS 排序稳定，
 * 所以这里对 run 返回 0、不重排它们。
 */
export function rankPaletteEntries(items, query) {
  const scored = [];
  items.forEach((item) => {
    const match = matchItem(item, query);
    if (!match) return;
    scored.push({ item, match });
  });
  scored.sort((a, b) => {
    const group = GROUP_ORDER[a.item.group] - GROUP_ORDER[b.item.group];
    if (group !== 0) return group;
    if (a.item.group === 'run') return 0;
    if (a.match.score !== b.match.score) return b.match.score - a.match.score;
    return a.item.name.length - b.item.name.length || a.item.name.localeCompare(b.item.name);
  });
  return scored;
}

export function escapeHtml(text) {
  return String(text == null ? '' : text)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

/** 把 positions 覆盖的连续字符包进 <mark>，其余字符做 HTML 转义。 */
export function highlightHtml(text, positions) {
  const source = String(text == null ? '' : text);
  if (!positions || !positions.length) return escapeHtml(source);
  const hits = new Set(positions);
  let out = '';
  let open = false;
  for (let i = 0; i < source.length; i += 1) {
    const hit = hits.has(i);
    if (hit && !open) {
      out += '<mark>';
      open = true;
    } else if (!hit && open) {
      out += '</mark>';
      open = false;
    }
    out += escapeHtml(source[i]);
  }
  if (open) out += '</mark>';
  return out;
}
