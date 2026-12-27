/* 文本选区与选中消费（b-1432）。
 *
 * 宿主侧只读选区能力 + 浮动工具条 / 选区右键菜单：
 *   - 基于 Selection API / selectionchange（约 180ms 防抖）+ mouseup；
 *   - 作用域仅主区标签页正文 `.editor-views`，排除 input/textarea/contenteditable、
 *     记录网格、孔板、按钮与工具条自身；
 *   - 工具条 / 菜单只用 class + data-*（不写静态 id，保持宿主 DOM id 基线零漂移）；
 *   - 按钮 mousedown/pointerdown preventDefault 保留选区，动作执行用缓存文本。
 * 本模块不 import shell / app，避免循环依赖；动作回调由 shell.js 注入。
 */

import { subscribeUiEvents } from './ui_host.mjs';

export const TEXT_SELECTION_MAX_CHARS = 512;
export const TEXT_SELECTION_DEBOUNCE_MS = 180;

const SCOPE_SELECTOR = '.editor-views';
const EXCLUDE_SELECTOR = [
  'input',
  'textarea',
  'select',
  'button',
  '[contenteditable=""]',
  '[contenteditable="true"]',
  '[contenteditable="plaintext-only"]',
  '.record-grid',
  '.record-grid-cell',
  '.board-svg',
  '.plate-svg',
  '[data-text-selection-toolbar]',
  '[data-text-selection-menu]',
  '.context-menu',
].join(', ');

/** 归一选中文本：折叠空白、trim、按码点上限截断（默认 512）。 */
export function normalizeSelectedText(text, limit = TEXT_SELECTION_MAX_CHARS) {
  if (typeof text !== 'string') return '';
  const collapsed = text.replace(/\s+/g, ' ').trim();
  if (!collapsed) return '';
  const chars = Array.from(collapsed);
  const max = Number.isFinite(limit) && limit > 0 ? Math.floor(limit) : TEXT_SELECTION_MAX_CHARS;
  return chars.length > max ? chars.slice(0, max).join('') : collapsed;
}

function elementOf(node) {
  if (!node) return null;
  if (node.nodeType === 1) return node;
  return node.parentElement || null;
}

function excludedWithin(element, scope) {
  if (!element || !scope) return true;
  if (typeof scope.contains === 'function' && !scope.contains(element)) return true;
  if (typeof element.closest === 'function' && element.closest(EXCLUDE_SELECTOR)) return true;
  return false;
}

/** 读取当前有效选区：仅 `.editor-views` 内、且不在排除区；否则返回 null。 */
export function readTextSelection() {
  if (typeof window === 'undefined' || typeof document === 'undefined') return null;
  const scope = document.querySelector(SCOPE_SELECTOR);
  if (!scope) return null;
  let selection = null;
  try {
    selection = window.getSelection ? window.getSelection() : null;
  } catch (_) {
    selection = null;
  }
  if (!selection || !selection.rangeCount || selection.isCollapsed) return null;
  let range = null;
  try {
    range = selection.getRangeAt(0);
  } catch (_) {
    range = null;
  }
  const nodes = [
    selection.anchorNode,
    selection.focusNode,
    range && range.startContainer,
    range && range.endContainer,
  ].filter(Boolean);
  if (!nodes.length) return null;
  for (let i = 0; i < nodes.length; i += 1) {
    const element = elementOf(nodes[i]);
    if (excludedWithin(element, scope)) return null;
    /* 切走视图后隐藏 section 里的旧选区不再有效（避免浮动工具条用旧坐标残留）。 */
    const section = element && typeof element.closest === 'function'
      ? element.closest('.editor-view')
      : null;
    if (!section || !section.classList.contains('active')) return null;
  }
  const text = normalizeSelectedText(selection.toString());
  if (!text) return null;
  return { text, range, selection };
}

/** b-1440：新手引导步骤的程序化选区演示（真实 Selection API / Range，不是假高亮 DOM）。
 *  优先在当前激活的 .editor-view 正文里选中与右栏名词索引某条术语（中文名 / 别名）一致的
 *  文字，保证随后回填搜索能过滤出结果；allowFallback 为真且没有术语命中时退到正文首个
 *  可读片段（欢迎页等无术语视图）。找不到可读文本时返回 ''。 */
export function selectTourDemoText(options = {}) {
  if (typeof window === 'undefined' || typeof document === 'undefined') return '';
  if (typeof document.createTreeWalker !== 'function' || typeof document.createRange !== 'function') {
    return '';
  }
  const allowFallback = !options || options.allowFallback !== false;
  const scope = document.querySelector(SCOPE_SELECTOR);
  if (!scope) return '';
  const section = scope.querySelector('.editor-view.active') || scope.querySelector('.editor-view');
  if (!section) return '';
  const nodes = [];
  const walker = document.createTreeWalker(section, NodeFilter.SHOW_TEXT);
  while (walker.nextNode()) {
    const node = walker.currentNode;
    const parent = node.parentElement;
    if (!parent || excludedWithin(parent, section)) continue;
    if (typeof parent.closest === 'function' && parent.closest('script, style, template')) continue;
    const raw = String(node.nodeValue || '');
    if (!raw.trim()) continue;
    let rect = null;
    try {
      const probe = document.createRange();
      probe.selectNodeContents(node);
      rect = probe.getBoundingClientRect();
    } catch (_) {
      rect = null;
    }
    if (!rect || (rect.width <= 0 && rect.height <= 0)) continue;
    nodes.push({ node, raw });
  }
  if (!nodes.length) return '';

  const candidates = [];
  const host = document.getElementById('right-terms-host');
  if (host) {
    host.querySelectorAll('dt[data-glossary-text]').forEach((dt) => {
      const first = dt.firstChild;
      const zh = first ? String(first.nodeValue || '') : String(dt.textContent || '');
      if (zh.trim().length >= 2) candidates.push(zh.trim());
      const alt = dt.querySelector('.glossary-alt');
      if (alt) {
        String(alt.textContent || '')
          .replace(/[（）()]/g, '')
          .split('/')
          .forEach((part) => {
            const value = part.trim();
            if (value.length >= 2) candidates.push(value);
          });
      }
    });
  }

  let hit = null;
  for (const candidate of candidates) {
    const needle = candidate.toLowerCase();
    for (const item of nodes) {
      const index = item.raw.toLowerCase().indexOf(needle);
      if (index < 0) continue;
      hit = { node: item.node, start: index, end: index + candidate.length };
      break;
    }
    if (hit) break;
  }
  if (!hit) {
    if (candidates.length && !allowFallback) return '';
    const item = nodes[0];
    const raw = item.raw;
    let start = 0;
    while (start < raw.length && /\s/.test(raw[start])) start += 1;
    let end = Math.min(raw.length, start + 8);
    while (end > start + 1 && /\s/.test(raw[end - 1])) end -= 1;
    hit = { node: item.node, start, end };
  }

  const range = document.createRange();
  try {
    range.setStart(hit.node, hit.start);
    range.setEnd(hit.node, hit.end);
  } catch (_) {
    return '';
  }
  let selection = null;
  try {
    selection = window.getSelection ? window.getSelection() : null;
  } catch (_) {
    selection = null;
  }
  if (!selection) return '';
  try {
    selection.removeAllRanges();
    selection.addRange(range);
  } catch (_) {
    return '';
  }
  const normalized = normalizeSelectedText(selection.toString());
  return normalized || normalizeSelectedText(range.toString());
}

/** getUiState 快照的只读 textSelection 字段（无有效选区时 text 为空串）。 */
export function getTextSelectionSnapshot(context = {}) {
  const found = readTextSelection();
  const view = context && typeof context.view === 'string' ? context.view : '';
  const tabId = context && context.tabId !== undefined && context.tabId !== null
    ? context.tabId
    : null;
  return { text: found ? found.text : '', view, tabId };
}

function makeButton(doc, className, actionAttr, action, label) {
  const button = doc.createElement('button');
  button.type = 'button';
  button.className = className;
  button.setAttribute(actionAttr, action);
  button.textContent = label;
  return button;
}

function clamp(value, min, max) {
  if (max < min) return min;
  return Math.max(min, Math.min(max, value));
}

const installState = {
  installed: false,
  toolbar: null,
  menu: null,
};

/** 安装选区浮动工具条与选区右键菜单；幂等。 */
export function installTextSelectionActions(options = {}) {
  if (typeof document === 'undefined' || typeof window === 'undefined') return null;
  if (installState.installed) return installState;
  const doc = document;
  const host = doc.body || doc.documentElement;
  if (!host) return null;
  const term = typeof options.term === 'function'
    ? options.term
    : (code, fallback) => fallback || code;
  const searchLabel = term('shell.selection.search', '在名词索引中搜索');
  const quoteLabel = term('shell.selection.quote', '引用到Agent');
  const copyLabel = term('shell.selection.copy', '复制');
  const searchTermIndex = typeof options.searchTermIndex === 'function' ? options.searchTermIndex : null;
  const quoteToAgent = typeof options.quoteToAgent === 'function' ? options.quoteToAgent : null;

  const toolbar = doc.createElement('div');
  toolbar.className = 'text-selection-toolbar';
  toolbar.setAttribute('data-text-selection-toolbar', '');
  toolbar.setAttribute('role', 'toolbar');
  toolbar.setAttribute('aria-label', '选中文字操作');
  toolbar.hidden = true;
  toolbar.appendChild(makeButton(doc, 'text-selection-btn', 'data-selection-action', 'search', searchLabel));
  toolbar.appendChild(makeButton(doc, 'text-selection-btn', 'data-selection-action', 'quote', quoteLabel));

  const menu = doc.createElement('div');
  menu.className = 'text-selection-menu';
  menu.setAttribute('data-text-selection-menu', '');
  menu.setAttribute('role', 'menu');
  menu.setAttribute('aria-label', '选区操作菜单');
  menu.hidden = true;
  menu.appendChild(makeButton(doc, 'text-selection-btn', 'data-selection-menu-action', 'search', searchLabel));
  menu.appendChild(makeButton(doc, 'text-selection-btn', 'data-selection-menu-action', 'quote', quoteLabel));
  menu.appendChild(makeButton(doc, 'text-selection-btn', 'data-selection-menu-action', 'copy', copyLabel));

  host.appendChild(toolbar);
  host.appendChild(menu);
  installState.toolbar = toolbar;
  installState.menu = menu;

  let cachedText = '';
  let debounceTimer = null;
  let mouseUpTimer = null;
  let pointerDown = false;

  /* b-1508：新一次按下会作废上一手势遗留的同步定时器；拖选过程中不做同步，
   * 避免把拖到一半的选区（如「母液配制」）当成最终选区缓存并提前弹出工具条。 */
  function cancelPendingSync() {
    if (debounceTimer !== null) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    if (mouseUpTimer !== null) {
      clearTimeout(mouseUpTimer);
      mouseUpTimer = null;
    }
  }

  function hideToolbar() {
    if (!toolbar.hidden) toolbar.hidden = true;
  }

  function hideMenu() {
    if (!menu.hidden) menu.hidden = true;
  }

  function hideAll() {
    hideToolbar();
    hideMenu();
    cachedText = '';
  }

  function rectOf(range) {
    if (!range) return null;
    let rect = null;
    try {
      rect = range.getBoundingClientRect();
    } catch (_) {
      rect = null;
    }
    if (!rect || (!rect.width && !rect.height)) {
      try {
        const rects = range.getClientRects ? range.getClientRects() : null;
        if (rects && rects.length) rect = rects[rects.length - 1];
      } catch (_) {
        rect = null;
      }
    }
    return rect && (rect.width || rect.height) ? rect : null;
  }

  function positionToolbar(rect) {
    const margin = 8;
    toolbar.hidden = false;
    toolbar.style.left = '0px';
    toolbar.style.top = '0px';
    const width = toolbar.offsetWidth || 0;
    const height = toolbar.offsetHeight || 0;
    const viewW = window.innerWidth || 0;
    const viewH = window.innerHeight || 0;
    let left = rect.left + rect.width / 2 - width / 2;
    let top = rect.top - height - 8;
    if (top < margin) top = rect.bottom + 8;
    left = clamp(left, margin, viewW - width - margin);
    top = clamp(top, margin, viewH - height - margin);
    toolbar.style.left = `${Math.round(left)}px`;
    toolbar.style.top = `${Math.round(top)}px`;
  }

  function positionMenu(clientX, clientY) {
    const margin = 8;
    menu.hidden = false;
    menu.style.left = '0px';
    menu.style.top = '0px';
    const width = menu.offsetWidth || 0;
    const height = menu.offsetHeight || 0;
    const viewW = window.innerWidth || 0;
    const viewH = window.innerHeight || 0;
    const left = clamp(clientX, margin, viewW - width - margin);
    const top = clamp(clientY, margin, viewH - height - margin);
    menu.style.left = `${Math.round(left)}px`;
    menu.style.top = `${Math.round(top)}px`;
  }

  function syncFromSelection() {
    if (pointerDown) return;
    const info = readTextSelection();
    if (!info) {
      hideAll();
      return;
    }
    cachedText = info.text;
    if (!menu.hidden) return;
    const rect = rectOf(info.range);
    if (!rect) {
      hideToolbar();
      return;
    }
    positionToolbar(rect);
  }

  function copySelectionText() {
    if (!cachedText) return;
    let copied = false;
    try {
      copied = Boolean(doc.execCommand && doc.execCommand('copy'));
    } catch (_) {
      copied = false;
    }
    if (!copied && typeof navigator !== 'undefined' && navigator.clipboard
      && typeof navigator.clipboard.writeText === 'function') {
      try {
        navigator.clipboard.writeText(cachedText);
      } catch (_) {
        /* 复制失败不弹异常 */
      }
    }
  }

  function executeAction(action) {
    const live = readTextSelection();
    const text = normalizeSelectedText((live && live.text) || cachedText || '');
    if (!text) {
      hideAll();
      return;
    }
    if (action === 'copy') {
      copySelectionText();
      hideAll();
      return;
    }
    hideAll();
    if (action === 'search' && searchTermIndex) searchTermIndex(text);
    else if (action === 'quote' && quoteToAgent) quoteToAgent(text);
  }

  function keepSelection(event) {
    event.preventDefault();
    event.stopPropagation();
  }

  toolbar.addEventListener('mousedown', keepSelection);
  toolbar.addEventListener('pointerdown', keepSelection);
  menu.addEventListener('mousedown', keepSelection);
  menu.addEventListener('pointerdown', keepSelection);

  toolbar.addEventListener('click', (event) => {
    const target = event && event.target;
    const button = target && typeof target.closest === 'function'
      ? target.closest('[data-selection-action]')
      : null;
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    executeAction(String(button.dataset.selectionAction || ''));
  });

  menu.addEventListener('click', (event) => {
    const target = event && event.target;
    const button = target && typeof target.closest === 'function'
      ? target.closest('[data-selection-menu-action]')
      : null;
    if (!button) return;
    event.preventDefault();
    event.stopPropagation();
    executeAction(String(button.dataset.selectionMenuAction || ''));
  });

  doc.addEventListener('selectionchange', () => {
    if (debounceTimer !== null) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(() => {
      debounceTimer = null;
      syncFromSelection();
    }, TEXT_SELECTION_DEBOUNCE_MS);
  });

  const finishPointerInteraction = (event) => {
    const target = event && event.target;
    if (target && (toolbar.contains(target) || menu.contains(target))) return;
    pointerDown = false;
    if (mouseUpTimer !== null) clearTimeout(mouseUpTimer);
    mouseUpTimer = setTimeout(() => {
      mouseUpTimer = null;
      syncFromSelection();
    }, 0);
  };
  doc.addEventListener('mouseup', finishPointerInteraction, true);
  doc.addEventListener('pointerup', finishPointerInteraction, true);
  window.addEventListener('blur', () => {
    pointerDown = false;
    cancelPendingSync();
  });

  doc.addEventListener('pointercancel', () => {
    pointerDown = false;
    cancelPendingSync();
    hideAll();
  }, true);

  function beginPointerInteraction(event) {
    const target = event && event.target;
    if (target && (toolbar.contains(target) || menu.contains(target))) return;
    pointerDown = true;
    cancelPendingSync();
    cachedText = '';
    hideMenu();
    hideToolbar();
  }

  doc.addEventListener('pointerdown', beginPointerInteraction, true);
  doc.addEventListener('mousedown', beginPointerInteraction, true);

  doc.addEventListener('contextmenu', (event) => {
    const target = event && event.target;
    if (!target) return;
    if (toolbar.contains(target) || menu.contains(target)) {
      event.preventDefault();
      return;
    }
    const info = readTextSelection();
    if (!info) return;
    const scope = doc.querySelector(SCOPE_SELECTOR);
    const element = elementOf(target);
    if (excludedWithin(element, scope)) return;
    event.preventDefault();
    event.stopPropagation();
    cachedText = info.text;
    hideToolbar();
    positionMenu(Number(event.clientX) || 0, Number(event.clientY) || 0);
  }, true);

  doc.addEventListener('keydown', (event) => {
    if (event && event.key === 'Escape') {
      cancelPendingSync();
      hideAll();
    }
  }, true);

  const hideOnViewportChange = () => hideAll();
  window.addEventListener('scroll', hideOnViewportChange, true);
  window.addEventListener('resize', hideOnViewportChange);
  /* b-1508：切视图后旧视图选区会被隐藏（selection.toString() 变空且不一定触发
   * selectionchange），悬浮工具条会滞留在新视图上挡住拖选；随宿主 view.changed 立即收起。 */
  subscribeUiEvents((event) => {
    if (!event || event.kind !== 'view.changed') return;
    pointerDown = false;
    cancelPendingSync();
    hideAll();
  });

  installState.installed = true;
  installState.api = {
    hide: hideAll,
    sync: syncFromSelection,
  };
  return installState.api;
}
