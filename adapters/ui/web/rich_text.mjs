/* 记录页四部分富文本：白名单消毒 + 编辑器读写辅助（b-1535 attempt-2）。
 *
 * 后端 core/design/rich_text.py 是落盘消毒的权威实现（CLI / API 都过它）；
 * 这里在前端做同口径的白名单消毒（加载与保存双重保险），并提供：
 *   - sanitizeRichHtml(html)：白名单 HTML 字符串；
 *   - richTextPlain(value)：富文本 → 单行纯文本（purpose 派生用）；
 *   - storedRichToEditorHtml(value)：旧记录纯文本 / 已存 HTML → 可放进
 *     contenteditable 的安全 HTML；
 *   - readRichEditorValue(el)：contenteditable → 落盘字符串；
 *   - RICH_TOOLS：工具栏按钮配置（H / B / I / U / S / A / 列表 / 引用 / 代码 /
 *     表格 / 链接 / 图片 / 分隔线 / 对齐 / Ω / 上标 / 下标）。
 */

export const RICH_ALLOWED_TAGS = Object.freeze([
  'h1', 'h2', 'h3', 'h4', 'p', 'div', 'br', 'hr', 'span',
  'b', 'strong', 'i', 'em', 'u', 's', 'strike', 'del', 'sup', 'sub',
  'blockquote', 'pre', 'code', 'ul', 'ol', 'li',
  'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
  'a', 'img',
]);
const ALLOWED = new Set(RICH_ALLOWED_TAGS);
const VOID = new Set(['br', 'hr', 'img']);
const DROP = new Set([
  'script', 'style', 'iframe', 'object', 'embed', 'noscript', 'template',
  'svg', 'math', 'form', 'input', 'button', 'textarea', 'select', 'option',
  'link', 'meta', 'base',
]);
const ATTRS = {
  a: ['href', 'title', 'target', 'rel'],
  img: ['src', 'alt', 'title', 'width', 'height'],
  td: ['align', 'style', 'colspan', 'rowspan'],
  th: ['align', 'style', 'colspan', 'rowspan'],
  tr: ['align'],
  table: ['align', 'cellpadding', 'cellspacing'],
  p: ['align', 'style'],
  div: ['align', 'style'],
  h1: ['align', 'style'],
  h2: ['align', 'style'],
  h3: ['align', 'style'],
  h4: ['align', 'style'],
  span: ['align', 'style'],
  blockquote: ['style'],
  pre: ['style'],
  code: ['style'],
  ul: ['style'],
  ol: ['style'],
  li: ['style'],
};
const STYLE_PROPS = new Set([
  'color', 'background-color', 'text-align', 'font-weight', 'font-style', 'text-decoration',
]);
const COLOR_RE = /^(?:#[0-9a-fA-F]{3,8}|rgba?\([\d\s.,%]+\)|hsla?\([\d\s.,%deg]+\)|[a-zA-Z]{3,20})$/;
const ALIGN_RE = /^(?:left|center|right|justify)$/i;
const WEIGHT_RE = /^(?:normal|bold|bolder|lighter|[1-9]00)$/i;
const FONT_RE = /^(?:normal|italic|oblique)$/i;
const DECOR_RE = /^(?:none|underline|line-through|overline)(?:\s+(?:underline|line-through|overline))*$/i;
const DIM_RE = /^\d{1,4}%?$/;
const SPAN_RE = /^\d{1,3}$/;
const CONTROL_RE = /[\x00-\x1f\x7f]/;

export function escapeHtmlText(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

export function escapeHtmlAttr(value) {
  return escapeHtmlText(value).replace(/"/g, '&quot;');
}

function cleanStyle(value) {
  const kept = [];
  String(value || '').split(';').forEach((raw) => {
    const colon = raw.indexOf(':');
    if (colon < 0) return;
    const prop = raw.slice(0, colon).trim().toLowerCase();
    const val = raw.slice(colon + 1).trim();
    if (!STYLE_PROPS.has(prop) || !val) return;
    let ok = false;
    if (prop === 'color' || prop === 'background-color') ok = COLOR_RE.test(val);
    else if (prop === 'text-align') ok = ALIGN_RE.test(val);
    else if (prop === 'font-weight') ok = WEIGHT_RE.test(val);
    else if (prop === 'font-style') ok = FONT_RE.test(val);
    else if (prop === 'text-decoration') ok = DECOR_RE.test(val);
    if (ok) kept.push(`${prop}: ${val}`);
  });
  return kept.join('; ');
}

function safeUrl(value, kind) {
  const url = String(value == null ? '' : value).trim();
  if (!url || CONTROL_RE.test(url) || url.includes('<') || url.includes('>')) return '';
  const lower = url.toLowerCase();
  if (lower.startsWith('javascript:') || lower.startsWith('vbscript:') || lower.startsWith('data:')) return '';
  if (kind === 'img') {
    if (lower.startsWith('http://') || lower.startsWith('https://')) return url;
    if (lower.startsWith('//')) return '';
    if (lower.startsWith('/api/photo?') || (!lower.startsWith('/') && !url.split('/').includes('..'))) return url;
    return '';
  }
  if (lower.startsWith('http://') || lower.startsWith('https://') || lower.startsWith('mailto:')) return url;
  if (lower.startsWith('#')) return url;
  if (lower.startsWith('//')) return '';
  if (url.split('/')[0].includes(':')) return '';
  return url;
}

function sanitizeAttrs(el, tag) {
  const allowed = ATTRS[tag] || ['style'];
  const parts = [];
  let hasHref = false;
  let hasSrc = false;
  allowed.forEach((key) => {
    if (!el.hasAttribute || !el.hasAttribute(key)) return;
    const raw = String(el.getAttribute(key) || '').trim();
    if (key === 'style') {
      const cleaned = cleanStyle(raw);
      if (cleaned) parts.push(`style="${escapeHtmlAttr(cleaned)}"`);
    } else if (key === 'href') {
      const safe = safeUrl(raw, 'href');
      if (safe) {
        hasHref = true;
        parts.push(`href="${escapeHtmlAttr(safe)}"`);
      }
    } else if (key === 'src') {
      const safe = safeUrl(raw, 'img');
      if (safe) {
        hasSrc = true;
        parts.push(`src="${escapeHtmlAttr(safe)}"`);
      }
    } else if (key === 'align') {
      if (ALIGN_RE.test(raw)) parts.push(`align="${raw.toLowerCase()}"`);
    } else if (key === 'colspan' || key === 'rowspan') {
      if (SPAN_RE.test(raw) && raw !== '0') parts.push(`${key}="${raw}"`);
    } else if (key === 'width' || key === 'height') {
      if (DIM_RE.test(raw)) parts.push(`${key}="${raw}"`);
    } else if (key === 'cellpadding' || key === 'cellspacing') {
      if (SPAN_RE.test(raw)) parts.push(`${key}="${raw}"`);
    } else if (key === 'target') {
      if (/^_(?:blank|self)$/i.test(raw)) parts.push(`target="${raw.toLowerCase()}"`);
    } else if (key !== 'rel') {
      parts.push(`${key}="${escapeHtmlAttr(raw)}"`);
    }
  });
  if (tag === 'a' && hasHref) {
    if (!parts.some((part) => part.startsWith('target='))) parts.push('target="_blank"');
    parts.push('rel="noopener noreferrer"');
  }
  if (tag === 'img' && !hasSrc) return null;
  return parts;
}

function serializeChildren(node) {
  let out = '';
  let hasText = false;
  let hasMedia = false;
  Array.from(node.childNodes || []).forEach((child) => {
    if (child.nodeType === 3) {
      const text = child.nodeValue || '';
      if (text.trim()) hasText = true;
      out += escapeHtmlText(text);
      return;
    }
    if (child.nodeType !== 1) return;
    const tag = String(child.tagName || '').toLowerCase();
    if (DROP.has(tag)) return;
    if (!ALLOWED.has(tag)) {
      const inner = serializeChildren(child);
      out += inner.html;
      hasText = hasText || inner.hasText;
      hasMedia = hasMedia || inner.hasMedia;
      return;
    }
    if (tag === 'img' || tag === 'hr' || tag === 'table') hasMedia = true;
    const attrs = sanitizeAttrs(child, tag);
    if (attrs === null) return;
    if (tag === 'a' && !attrs.some((part) => part.startsWith('href='))) {
      const inner = serializeChildren(child);
      out += inner.html;
      hasText = hasText || inner.hasText;
      hasMedia = hasMedia || inner.hasMedia;
      return;
    }
    const attrText = attrs.length ? ` ${attrs.join(' ')}` : '';
    if (VOID.has(tag)) {
      out += `<${tag}${attrText}>`;
      return;
    }
    const inner = serializeChildren(child);
    hasText = hasText || inner.hasText;
    hasMedia = hasMedia || inner.hasMedia || tag === 'table';
    out += `<${tag}${attrText}>${inner.html}</${tag}>`;
  });
  return { html: out, hasText, hasMedia };
}

/** 白名单消毒富文本 HTML；不含 `<` 的旧纯文本原样返回（去首尾空白）。 */
export function sanitizeRichHtml(input) {
  const text = String(input == null ? '' : input).trim();
  if (!text) return '';
  if (!text.includes('<')) return text;
  if (typeof document === 'undefined' || typeof document.createElement !== 'function') {
    // 无 DOM 环境（node 纯函数测试）只做最保守的标签剥离兜底。
    return text.replace(/<\/?[a-zA-Z][^>]*>/g, '').trim();
  }
  const tpl = document.createElement('template');
  tpl.innerHTML = text;
  const result = serializeChildren(tpl.content);
  const out = result.html.trim();
  if (!out) return '';
  if (!result.hasText && !result.hasMedia) return '';
  return out;
}

/** 富文本 / 纯文本 → 单行纯文本（purpose 派生与列表搜索口径）。 */
export function richTextPlain(input) {
  const text = String(input == null ? '' : input);
  if (!text.includes('<')) return text.split(/\s+/).filter(Boolean).join(' ');
  if (typeof document !== 'undefined' && typeof document.createElement === 'function') {
    const tpl = document.createElement('template');
    tpl.innerHTML = sanitizeRichHtml(text);
    return String(tpl.content.textContent || '').split(/\s+/).filter(Boolean).join(' ');
  }
  return text
    .replace(/<script[\s\S]*?<\/script>/gi, ' ')
    .replace(/<style[\s\S]*?<\/style>/gi, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .split(/\s+/).filter(Boolean).join(' ');
}

/** 已存记录值 → 可放进 contenteditable 的安全 HTML（旧纯文本转义并保留换行）。 */
export function storedRichToEditorHtml(value) {
  const text = String(value == null ? '' : value).trim();
  if (!text) return '';
  if (!text.includes('<')) {
    return escapeHtmlText(text).replace(/\n/g, '<br>');
  }
  return sanitizeRichHtml(text);
}

/** contenteditable 读取为落盘字符串：纯文本单行原样、带标签则白名单消毒。 */
export function readRichEditorValue(el) {
  if (!el) return '';
  const hasElement = typeof el.querySelector === 'function' ? Boolean(el.querySelector('*')) : false;
  if (!hasElement) return String(el.textContent || '').trim();
  return sanitizeRichHtml(el.innerHTML);
}

/** 工具栏按钮（按显示顺序）；glyph 是可见符号，code 取 labels.json 的 title/aria-label。 */
export const RICH_TOOLS = Object.freeze([
  { cmd: 'heading', code: 'rich.heading', glyph: 'H' },
  { cmd: 'bold', code: 'rich.bold', glyph: 'B', className: 'rich-glyph-bold' },
  { cmd: 'italic', code: 'rich.italic', glyph: 'I', className: 'rich-glyph-italic' },
  { cmd: 'underline', code: 'rich.underline', glyph: 'U', className: 'rich-glyph-underline' },
  { cmd: 'strikeThrough', code: 'rich.strike', glyph: 'S', className: 'rich-glyph-strike' },
  { color: 'foreColor', code: 'rich.color', glyph: 'A', className: 'rich-glyph-color' },
  { color: 'hiliteColor', code: 'rich.highlight', glyph: 'A', className: 'rich-glyph-hilite' },
  { cmd: 'insertUnorderedList', code: 'rich.ul', glyph: '•' },
  { cmd: 'insertOrderedList', code: 'rich.ol', glyph: '1.' },
  { cmd: 'quote', code: 'rich.quote', glyph: '❝' },
  { cmd: 'code', code: 'rich.code', glyph: '</>' },
  { cmd: 'table', code: 'rich.table', glyph: '▦' },
  { cmd: 'link', code: 'rich.link', glyph: '链接' },
  { cmd: 'image', code: 'rich.image', glyph: '图片' },
  { cmd: 'hr', code: 'rich.hr', glyph: '—' },
  { cmd: 'justifyLeft', code: 'rich.align_left', glyph: '⇤' },
  { cmd: 'justifyCenter', code: 'rich.align_center', glyph: '↔' },
  { cmd: 'justifyRight', code: 'rich.align_right', glyph: '⇥' },
  { cmd: 'justifyFull', code: 'rich.align_justify', glyph: '≡' },
  { cmd: 'symbol', code: 'rich.symbol', glyph: 'Ω' },
  { cmd: 'superscript', code: 'rich.sup', glyph: 'x²' },
  { cmd: 'subscript', code: 'rich.sub', glyph: 'x₂' },
]);
