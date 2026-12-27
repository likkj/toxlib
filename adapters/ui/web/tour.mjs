/* 新手教程聚光灯引擎（b-967）——全自绘，不依赖任何第三方库。
 *
 * 为什么不用原生模态 <dialog> 承载导览：b-720/b-966 实测 ::backdrop 会把 SVG
 * 遮罩挖出的亮框一起压暗（macOS WKWebView 与 Edge 同结论）。这里用 body 里的
 * 固定层自绘遮罩、亮框、卡片，验证过的六模式原型见 tests/ui/proto/tour_proto.html。
 *
 * 只依赖标准 DOM / SVG / CSS。数据在 tour_data.mjs；本文件只做渲染与交互：
 *   - data-tour 锚点 + getBoundingClientRect + 祖先 overflow 裁剪 + 外扩 6px
 *   - 全屏 SVG <mask> 圆角挖洞 + 每块锚点一个独立橙边 div
 *   - 四侧择优卡片、rAF 每帧重测、页面重新可见时强制重测
 *   - scrollIntoView({block:'nearest'})、找不到目标时卡片居中 + missingCallout
 *   - 0.5px 容差、Esc 关闭、←→ 上一步/下一步、Tab 在卡片内循环、点击遮罩吞掉底层
 *
 * 宿主通过 configureTour({ activateView, openProject, onMarkSeen, prepareStep, cleanupStep })
 * 注入能力，避免与 shell.js 互相 import（settings.js / shell.js 都可安全 import 本模块）。
 * b-1272：prepareStep / cleanupStep 为步骤级钩子（临时展开右栏 / 底部面板等），
 * tour.keepView 为真时不切视图（新手指引保持用户当前项目与视图）。
 */

import { TOURS, TOUR_ORDER } from './tour_data.mjs';

const NS = 'http://www.w3.org/2000/svg';
const PAD = 6;
const GAP = 14;
const MARGIN = 12;
const RADIUS = 10;
const DIM = 0.55;
/* b-1517：导览卡片桌面宽 420（380–440），窄视口由 CSS max-width: calc(100vw - 24px) 自适应。 */
const CARD_WIDTH = 420;
const EPS = 0.5;
const Z = 9000;

let maskSeq = 0;

const engine = {
  host: null,
  active: false,
  tour: null,
  index: 0,
  markSeen: false,
  preparedStep: null,
  step: null,
  lastFocus: null,
  layer: null,
  svg: null,
  maskId: '',
  mask: null,
  whiteRect: null,
  dimRect: null,
  holeGroup: null,
  blocker: null,
  card: null,
  spots: [],
  catalog: null,
  raf: 0,
  resizeObserver: null,
  vpTarget: null,
  cache: {
    vw: 0,
    vh: 0,
    rects: [],
    left: null,
    top: null,
  },
};

/* ---------------- 宿主注入 ---------------- */

export function configureTour(host) {
  engine.host = host || null;
}

/* ---------------- 几何 ---------------- */

function clamp(value, min, max) {
  return Math.max(min, Math.min(max, value));
}

function viewport() {
  return {
    width: document.documentElement.clientWidth,
    height: document.documentElement.clientHeight,
  };
}

/** 元素可命中区域：沿父链裁到 overflow != visible 的祖先可见区，再裁到视口。
 *  裁完宽/高 <= 0.5px 视为不存在（跳过该锚点）。 */
function visibleRect(element) {
  if (!element || !element.getClientRects().length) return null;
  const raw = element.getBoundingClientRect();
  const vp = viewport();
  let left = raw.left;
  let top = raw.top;
  let right = raw.right;
  let bottom = raw.bottom;

  let parent = element.parentElement;
  while (parent && parent !== document.body && parent !== document.documentElement) {
    const style = getComputedStyle(parent);
    const clipX = style.overflowX !== 'visible';
    const clipY = style.overflowY !== 'visible';
    if (clipX || clipY) {
      const box = parent.getBoundingClientRect();
      const boxLeft = box.left + parent.clientLeft;
      const boxTop = box.top + parent.clientTop;
      const boxRight = boxLeft + parent.clientWidth;
      const boxBottom = boxTop + parent.clientHeight;
      if (clipX) {
        left = Math.max(left, boxLeft);
        right = Math.min(right, boxRight);
      }
      if (clipY) {
        top = Math.max(top, boxTop);
        bottom = Math.min(bottom, boxBottom);
      }
    }
    parent = parent.parentElement;
  }

  left = Math.max(left, 0);
  top = Math.max(top, 0);
  right = Math.min(right, vp.width);
  bottom = Math.min(bottom, vp.height);

  if (right - left <= EPS || bottom - top <= EPS) return null;
  return { left, top, width: right - left, height: bottom - top };
}

function expand(rect) {
  return {
    left: rect.left - PAD,
    top: rect.top - PAD,
    width: rect.width + PAD * 2,
    height: rect.height + PAD * 2,
  };
}

function union(rects) {
  let left = Infinity;
  let top = Infinity;
  let right = -Infinity;
  let bottom = -Infinity;
  rects.forEach((rect) => {
    left = Math.min(left, rect.left);
    top = Math.min(top, rect.top);
    right = Math.max(right, rect.left + rect.width);
    bottom = Math.max(bottom, rect.top + rect.height);
  });
  return { left, top, width: right - left, height: bottom - top };
}

function sameRect(a, b) {
  return (
    a &&
    b &&
    Math.abs(a.left - b.left) <= EPS &&
    Math.abs(a.top - b.top) <= EPS &&
    Math.abs(a.width - b.width) <= EPS &&
    Math.abs(a.height - b.height) <= EPS
  );
}

function sameRects(a, b) {
  if (a.length !== b.length) return false;
  return a.every((rect, index) => sameRect(rect, b[index]));
}

function selectorFor(name) {
  return `[data-tour="${String(name).replace(/"/g, '\\"')}"]`;
}

function findTargets(step) {
  const rects = [];
  (step.targets || []).forEach((name) => {
    const element = document.querySelector(selectorFor(name));
    const rect = element ? visibleRect(element) : null;
    if (rect) rects.push(expand(rect));
  });
  return rects;
}

function firstElement(step) {
  for (const name of step.targets || []) {
    const element = document.querySelector(selectorFor(name));
    if (element) return element;
  }
  return null;
}

/* ---------------- DOM 构建 ---------------- */

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

function svgNode(tag, attrs) {
  const element = document.createElementNS(NS, tag);
  Object.keys(attrs || {}).forEach((key) => element.setAttribute(key, attrs[key]));
  return element;
}

function buildLayer() {
  const vp = viewport();
  maskSeq += 1;
  engine.maskId = `tox-tour-mask-${maskSeq}`;

  const layer = node('div', 'tour-layer');
  layer.style.zIndex = String(Z);

  const svg = svgNode('svg', {
    class: 'tour-overlay',
    width: vp.width,
    height: vp.height,
    viewBox: `0 0 ${vp.width} ${vp.height}`,
    preserveAspectRatio: 'none',
    'aria-hidden': 'true',
  });

  const defs = svgNode('defs');
  const mask = svgNode('mask', {
    id: engine.maskId,
    maskUnits: 'userSpaceOnUse',
    x: 0,
    y: 0,
    width: vp.width,
    height: vp.height,
  });
  const white = svgNode('rect', {
    x: 0,
    y: 0,
    width: vp.width,
    height: vp.height,
    fill: '#fff',
  });
  const holes = svgNode('g');
  mask.appendChild(white);
  mask.appendChild(holes);
  defs.appendChild(mask);

  const dim = svgNode('rect', {
    x: 0,
    y: 0,
    width: vp.width,
    height: vp.height,
    fill: `rgba(0, 0, 0, ${DIM})`,
    mask: `url(#${engine.maskId})`,
  });
  svg.appendChild(defs);
  svg.appendChild(dim);

  const blocker = node('div', 'tour-blocker');
  blocker.setAttribute('aria-hidden', 'true');
  const swallow = (event) => {
    event.preventDefault();
    event.stopPropagation();
  };
  blocker.addEventListener('pointerdown', swallow);
  blocker.addEventListener('mousedown', swallow);
  blocker.addEventListener('click', swallow);

  layer.appendChild(svg);
  layer.appendChild(blocker);
  document.body.appendChild(layer);

  engine.layer = layer;
  engine.svg = svg;
  engine.mask = mask;
  engine.whiteRect = white;
  engine.dimRect = dim;
  engine.holeGroup = holes;
  engine.blocker = blocker;
  engine.spots = [];
  engine.cache = { vw: vp.width, vh: vp.height, rects: [], left: null, top: null };
}

function paintRects(rects, force) {
  const vp = viewport();
  if (force || vp.width !== engine.cache.vw || vp.height !== engine.cache.vh) {
    engine.svg.setAttribute('width', vp.width);
    engine.svg.setAttribute('height', vp.height);
    engine.svg.setAttribute('viewBox', `0 0 ${vp.width} ${vp.height}`);
    if (engine.mask) {
      engine.mask.setAttribute('x', 0);
      engine.mask.setAttribute('y', 0);
      engine.mask.setAttribute('width', vp.width);
      engine.mask.setAttribute('height', vp.height);
    }
    engine.whiteRect.setAttribute('width', vp.width);
    engine.whiteRect.setAttribute('height', vp.height);
    if (engine.dimRect) {
      engine.dimRect.setAttribute('x', 0);
      engine.dimRect.setAttribute('y', 0);
      engine.dimRect.setAttribute('width', vp.width);
      engine.dimRect.setAttribute('height', vp.height);
    }
    engine.cache.vw = vp.width;
    engine.cache.vh = vp.height;
  }

  if (!force && sameRects(rects, engine.cache.rects)) return;
  engine.cache.rects = rects;

  while (engine.holeGroup.firstChild) engine.holeGroup.removeChild(engine.holeGroup.firstChild);
  rects.forEach((rect) => {
    engine.holeGroup.appendChild(
      svgNode('rect', {
        x: rect.left,
        y: rect.top,
        width: rect.width,
        height: rect.height,
        rx: RADIUS,
        fill: '#000',
      }),
    );
  });

  while (engine.spots.length > rects.length) {
    engine.spots.pop().remove();
  }
  while (engine.spots.length < rects.length) {
    engine.spots.push(node('div', 'tour-spot'));
  }
  rects.forEach((rect, index) => {
    const spot = engine.spots[index];
    spot.style.left = `${rect.left}px`;
    spot.style.top = `${rect.top}px`;
    spot.style.width = `${rect.width}px`;
    spot.style.height = `${rect.height}px`;
    if (!spot.parentNode) engine.layer.appendChild(spot);
  });
  engine.spots.forEach((spot) => {
    if (!spot.parentNode) engine.layer.appendChild(spot);
  });
}

/* ---------------- 卡片 ---------------- */

function placeCard(rects, cardRect) {
  const vp = viewport();
  const width = cardRect.width || CARD_WIDTH;
  const height = cardRect.height || 150;
  if (!rects.length) {
    return {
      left: clamp((vp.width - width) / 2, MARGIN, Math.max(MARGIN, vp.width - width - MARGIN)),
      top: clamp((vp.height - height) / 2, MARGIN, Math.max(MARGIN, vp.height - height - MARGIN)),
    };
  }
  const target = union(rects);
  const space = {
    right: vp.width - (target.left + target.width),
    left: target.left,
    bottom: vp.height - (target.top + target.height),
    top: target.top,
  };
  const need = {
    right: width + GAP,
    left: width + GAP,
    bottom: height + GAP,
    top: height + GAP,
  };
  let side = null;
  for (const candidate of ['right', 'left', 'bottom', 'top']) {
    if (space[candidate] >= need[candidate]) {
      side = candidate;
      break;
    }
  }
  if (!side) side = ['right', 'left', 'bottom', 'top'].sort((a, b) => space[b] - space[a])[0];

  let left = MARGIN;
  let top = MARGIN;
  if (side === 'right') {
    left = target.left + target.width + GAP;
    top = target.top + target.height / 2 - height / 2;
  } else if (side === 'left') {
    left = target.left - GAP - width;
    top = target.top + target.height / 2 - height / 2;
  } else if (side === 'bottom') {
    left = target.left + target.width / 2 - width / 2;
    top = target.top + target.height + GAP;
  } else {
    left = target.left + target.width / 2 - width / 2;
    top = target.top - GAP - height;
  }
  return {
    left: clamp(left, MARGIN, Math.max(MARGIN, vp.width - width - MARGIN)),
    top: clamp(top, MARGIN, Math.max(MARGIN, vp.height - height - MARGIN)),
  };
}

function buildCard(step) {
  const total = engine.tour.steps.length;
  const card = node('div', 'tour-card');
  card.setAttribute('role', 'dialog');
  card.setAttribute('aria-modal', 'true');
  card.setAttribute('aria-label', step.title || engine.tour.title);
  card.tabIndex = -1;

  const head = node('div', 'tour-card-head');
  head.appendChild(node('span', 'tour-count', `${engine.index + 1} / ${total}`));
  const skip = node('button', 'tour-skip', '跳过');
  skip.type = 'button';
  skip.hidden = engine.index === total - 1;
  skip.addEventListener('click', () => closeTour({ completed: false }));
  head.appendChild(skip);
  card.appendChild(head);

  card.appendChild(node('h3', 'tour-card-title', step.title || engine.tour.title));

  (step.body || []).forEach((paragraph) => {
    card.appendChild(node('p', 'tour-card-body', paragraph));
  });

  const missing = node('p', 'tour-missing', step.missingCallout || '当前页面上找不到这一步的控件。');
  missing.hidden = true;
  card.appendChild(missing);

  const dots = node('div', 'tour-dots');
  dots.setAttribute('role', 'tablist');
  dots.setAttribute('aria-label', '教程步骤');
  for (let i = 0; i < total; i += 1) {
    const dot = node('button', `tour-dot${i === engine.index ? ' active' : ''}`);
    dot.type = 'button';
    dot.setAttribute('aria-label', `第 ${i + 1} 步`);
    if (i === engine.index) dot.setAttribute('aria-current', 'step');
    dot.addEventListener('click', () => {
      engine.index = i;
      renderStep();
    });
    dots.appendChild(dot);
  }
  card.appendChild(dots);

  const actions = node('div', 'tour-actions');
  const prev = node('button', 'tour-prev secondary', '上一步');
  prev.type = 'button';
  prev.disabled = engine.index === 0;
  prev.addEventListener('click', () => prevStep());
  const next = node('button', 'tour-next', engine.index === total - 1 ? '开始使用' : '下一步');
  next.type = 'button';
  next.addEventListener('click', () => nextStep());
  actions.appendChild(prev);
  actions.appendChild(next);
  card.appendChild(actions);

  return card;
}

/* ---------------- 单步渲染 / 每帧测量 ---------------- */

/** b-1297：步骤变体。第 8 步在欢迎页与有项目主工作台呈现不同文案与锚点；
 *  宿主通过 configureTour 注入 stepVariant(step)，返回 variants 的键（welcome / workspace）。 */
function resolveStep(step) {
  if (!step || !step.variants || typeof step.variants !== 'object') return step;
  let key = '';
  if (engine.host && typeof engine.host.stepVariant === 'function') {
    try {
      key = engine.host.stepVariant(step) || '';
    } catch (err) {
      key = '';
    }
  }
  const variant = key ? step.variants[key] : null;
  return variant ? { ...step, ...variant } : step;
}

/** b-1272：步骤级准备 / 清理钩子。宿主可临时展开右栏 / 底部面板等高亮默认收起的
 *  区域；切步与关闭导览时由引擎回调 cleanupStep，宿主负责恢复原布局。 */
function releasePreparedStep() {
  if (!engine.preparedStep) return;
  const step = engine.preparedStep;
  engine.preparedStep = null;
  if (engine.host && typeof engine.host.cleanupStep === 'function') {
    try {
      engine.host.cleanupStep(step);
    } catch (err) {
      /* 清理失败不阻断关闭 / 切步 */
    }
  }
}

function renderStep() {
  releasePreparedStep();
  const step = resolveStep(engine.tour.steps[engine.index]);
  engine.step = step;
  if (engine.host && typeof engine.host.prepareStep === 'function') {
    engine.preparedStep = step;
    try {
      engine.host.prepareStep(step);
    } catch (err) {
      /* 准备失败按原样测量，找不到锚点时走 missingCallout */
    }
  }
  if (engine.card) engine.card.remove();
  engine.card = buildCard(step);
  engine.layer.appendChild(engine.card);

  const first = firstElement(step);
  if (first && typeof first.scrollIntoView === 'function') {
    first.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  try {
    engine.card.focus({ preventScroll: true });
  } catch (err) {
    engine.card.focus();
  }
  measure(true);
}

function measure(force) {
  if (!engine.active || !engine.card) return;
  const step = engine.step || resolveStep(engine.tour.steps[engine.index]);
  const rects = findTargets(step);

  paintRects(rects, force);

  const missing = rects.length === 0;
  const note = engine.card.querySelector('.tour-missing');
  if (note) note.hidden = !missing;

  const cardRect = engine.card.getBoundingClientRect();
  const position = placeCard(rects, cardRect);
  if (
    force ||
    engine.cache.left == null ||
    Math.abs(position.left - engine.cache.left) > EPS ||
    Math.abs(position.top - engine.cache.top) > EPS
  ) {
    engine.card.style.left = `${position.left}px`;
    engine.card.style.top = `${position.top}px`;
    engine.cache.left = position.left;
    engine.cache.top = position.top;
  }
}

function tick() {
  if (!engine.active) return;
  try {
    measure(false);
  } catch (err) {
    /* 单帧失败不打断导览，下一帧继续 */
  }
  engine.raf = requestAnimationFrame(tick);
}

function startLoop() {
  stopLoop();
  engine.raf = requestAnimationFrame(tick);
}

function stopLoop() {
  if (engine.raf) cancelAnimationFrame(engine.raf);
  engine.raf = 0;
}

/* ---------------- 导航 / 开关 ---------------- */

function nextStep() {
  if (!engine.active) return;
  if (engine.index >= engine.tour.steps.length - 1) {
    closeTour({ completed: true });
    return;
  }
  engine.index += 1;
  renderStep();
}

function prevStep() {
  if (!engine.active || engine.index === 0) return;
  engine.index -= 1;
  renderStep();
}

function teardown() {
  releasePreparedStep();
  detachResizeWatchers();
  engine.active = false;
  stopLoop();
  if (engine.layer) engine.layer.remove();
  engine.layer = null;
  engine.svg = null;
  engine.mask = null;
  engine.whiteRect = null;
  engine.dimRect = null;
  engine.card = null;
  engine.blocker = null;
  engine.step = null;
  engine.spots = [];
  engine.cache = { vw: 0, vh: 0, rects: [], left: null, top: null };
}

export function isTourActive() {
  return Boolean(engine.active);
}

/** 打开一条教程。options：{ markSeen, step }。
 *  markSeen 只在按版本门控自动播放（新手指引 / 右栏 Agent 引导）时为 true：跳过 / 完成 / Esc 都会写
 *  已读版本（b-1272 / b-1320）。从帮助菜单、教程目录、设置或命令面板复看时传 false（或不传）。 */
export function openTour(tourId, options = {}) {
  const tour = TOURS[tourId];
  if (!tour) return false;
  teardown();
  const wasCatalog = engine.catalog;
  if (wasCatalog) {
    try {
      wasCatalog.close();
    } catch (err) {
      /* 已关闭 */
    }
    wasCatalog.remove();
    engine.catalog = null;
  }

  engine.tour = tour;
  engine.index = Math.max(0, Math.min(Number(options.step) || 0, tour.steps.length - 1));
  engine.markSeen = options.markSeen === true;
  engine.lastFocus = document.activeElement;

  /* b-976：教程可指定要先打开的项目（示例 / 流程教程）。
   * b-1008：流程教程的示例实验编号一并交给宿主，打开后切到该实验。
   * 宿主注入 openProject(path, sample)；未就绪视图仍由 missingCallout 兜底。 */
  const projectPath = tour.project || tour.projectPath;
  if (projectPath && engine.host && typeof engine.host.openProject === 'function') {
    try {
      Promise.resolve(engine.host.openProject(projectPath, tour.sample)).catch(() => {});
    } catch (err) {
      /* 打开失败由宿主报错；教程继续，找不到锚点时走 missingCallout。 */
    }
  }

  if (engine.host && typeof engine.host.activateView === 'function' && tour.view && !tour.keepView) {
    engine.host.activateView(tour.view);
  }

  buildLayer();
  attachResizeWatchers();
  engine.active = true;
  renderStep();
  startLoop();
  return true;
}

/** 关闭当前教程。若这次是按版本门控自动播放，会通知宿主写已读版本（含兼容 tutorial_seen）。
 *  options.completed=true 表示走完最后一步「开始使用」；跳过 / Esc / 外部关闭为 false。
 *  b-1389：既有 onMarkSeen 行为不变；另在 completed=true 时回调 host.onComplete(tourId)。 */
export function closeTour(options = {}) {
  const completed = Boolean(options && options.completed);
  const shouldMark = engine.active && engine.markSeen;
  const tourId = engine.tour && engine.tour.id ? String(engine.tour.id) : '';
  teardown();
  engine.markSeen = false;
  const focus = engine.lastFocus;
  engine.lastFocus = null;
  if (focus && typeof focus.focus === 'function' && focus.isConnected) {
    try {
      focus.focus({ preventScroll: true });
    } catch (err) {
      /* 焦点恢复失败不阻断关闭 */
    }
  }
  if (shouldMark && engine.host && typeof engine.host.onMarkSeen === 'function') {
    engine.host.onMarkSeen(tourId);
  }
  if (completed && tourId && engine.host && typeof engine.host.onComplete === 'function') {
    try {
      engine.host.onComplete(tourId);
    } catch (err) {
      /* 完成回调失败不阻断关闭 */
    }
  }
}

/* ---------------- 教程目录（原生 dialog；启动导览前先关闭） ---------------- */

export function openTourCatalog() {
  if (engine.catalog) {
    engine.catalog.remove();
    engine.catalog = null;
  }
  const dialog = document.createElement('dialog');
  dialog.className = 'dialog tour-catalog';

  const head = node('div', 'tour-catalog-head');
  head.appendChild(node('h2', 'tour-catalog-title', '新手教程'));
  const close = node('button', 'tour-catalog-close secondary', '关闭');
  close.type = 'button';
  head.appendChild(close);
  dialog.appendChild(head);
  dialog.appendChild(
    node('p', 'hint', '选一条教程，聚光灯会高亮对应的真实控件。也可以随时从「帮助 → 新手教程…」再打开。'),
  );

  const searchField = node('div', 'field tour-catalog-search-field');
  const searchLabel = node('label', 'sr-only', '搜索教程');
  searchLabel.htmlFor = 'tour-catalog-search';
  const search = document.createElement('input');
  search.id = 'tour-catalog-search';
  search.type = 'search';
  search.placeholder = '搜索教程标题、描述或步骤…';
  search.setAttribute('aria-label', '搜索教程');
  searchField.appendChild(searchLabel);
  searchField.appendChild(search);
  dialog.appendChild(searchField);

  const listBox = node('div', 'tour-catalog-groups');
  const empty = node('p', 'hint tour-catalog-empty', '没有匹配的教程。');
  empty.hidden = true;
  dialog.appendChild(listBox);
  dialog.appendChild(empty);

  const tourHit = (tour, query) => {
    const needle = String(query || '').trim().toLowerCase();
    if (!needle) return true;
    const hay = [
      tour.title,
      tour.group || '',
      tour.description || '',
      ...(tour.steps || []).map((step) => step.title || ''),
    ]
      .join(' ')
      .toLowerCase();
    return hay.includes(needle);
  };

  const renderGroups = (query) => {
    listBox.innerHTML = '';
    const groups = new Map();
    let count = 0;
    TOUR_ORDER.forEach((id) => {
      const tour = TOURS[id];
      if (!tour || !tourHit(tour, query)) return;
      const group = tour.group || '教程';
      if (!groups.has(group)) groups.set(group, []);
      groups.get(group).push(tour);
      count += 1;
    });
    empty.hidden = count > 0;
    if (!count && String(query || '').trim()) empty.textContent = '没有匹配的教程。';
    groups.forEach((tours, groupName) => {
      listBox.appendChild(node('h3', 'tour-catalog-group', groupName));
      const list = node('ul', 'tour-catalog-list');
      tours.forEach((tour) => {
        const item = node('li');
        const button = node('button', 'tour-catalog-item');
        button.type = 'button';
        button.dataset.tourId = tour.id;
        button.appendChild(node('span', 'tour-catalog-name', tour.title));
        if (tour.description) {
          button.appendChild(node('span', 'tour-catalog-desc', tour.description));
        }
        button.appendChild(node('span', 'tour-catalog-meta', `${tour.steps.length} 步`));
        button.addEventListener('click', () => {
          /* 原生 dialog 在 top layer，会压住自绘遮罩；必须先关目录再启动。 */
          try {
            dialog.close();
          } catch (err) {
            /* 已关闭 */
          }
          dialog.remove();
          engine.catalog = null;
          openTour(tour.id, { markSeen: false });
        });
        item.appendChild(button);
        list.appendChild(item);
      });
      listBox.appendChild(list);
    });
  };

  search.addEventListener('input', () => renderGroups(search.value));
  renderGroups('');

  const done = () => {
    dialog.remove();
    if (engine.catalog === dialog) engine.catalog = null;
  };
  close.addEventListener('click', () => dialog.close());
  dialog.addEventListener('close', done);

  document.body.appendChild(dialog);
  engine.catalog = dialog;
  dialog.showModal();
  /* b-1508：showModal() 后浏览器会在下一个任务里把焦点从首焦点（关闭按钮）挪到搜索框，
   * 并把滚动容器拉回顶部；刚滚到列表项就点击会点到别的教程。这里同步聚焦搜索框并禁止
   * 滚动，避免迟到的焦点滚动重置目录滚动位置。 */
  try {
    search.focus({ preventScroll: true });
  } catch (err) {
    try {
      search.focus();
    } catch (err2) {
      /* 聚焦失败不阻断打开目录 */
    }
  }
  return dialog;
}

/* ---------------- 全局键盘 / 可见性 / 视口变化 ---------------- */

function onViewportResize() {
  if (engine.active) measure(true);
}

function attachResizeWatchers() {
  detachResizeWatchers();
  if (typeof ResizeObserver !== 'undefined' && document.documentElement) {
    try {
      engine.resizeObserver = new ResizeObserver(() => {
        if (engine.active) measure(true);
      });
      engine.resizeObserver.observe(document.documentElement);
    } catch (err) {
      engine.resizeObserver = null;
    }
  }
  const vv = typeof window !== 'undefined' ? window.visualViewport : null;
  if (vv && typeof vv.addEventListener === 'function') {
    vv.addEventListener('resize', onViewportResize);
    engine.vpTarget = vv;
  }
}

function detachResizeWatchers() {
  if (engine.resizeObserver) {
    try {
      engine.resizeObserver.disconnect();
    } catch (err) {
      /* 已断开 */
    }
    engine.resizeObserver = null;
  }
  if (engine.vpTarget) {
    try {
      engine.vpTarget.removeEventListener('resize', onViewportResize);
    } catch (err) {
      /* 已移除 */
    }
    engine.vpTarget = null;
  }
}

function trapTab(event) {
  if (!engine.card) return;
  const focusables = Array.from(
    engine.card.querySelectorAll(
      'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.offsetParent !== null || element === document.activeElement);
  if (!focusables.length) {
    event.preventDefault();
    return;
  }
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  const active = document.activeElement;
  if (!engine.card.contains(active)) {
    event.preventDefault();
    first.focus();
    return;
  }
  if (event.shiftKey && active === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && active === last) {
    event.preventDefault();
    first.focus();
  }
}

function onKeyDown(event) {
  if (!engine.active) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    closeTour({ completed: false });
    return;
  }
  if (event.key === 'ArrowRight') {
    event.preventDefault();
    event.stopPropagation();
    nextStep();
    return;
  }
  if (event.key === 'ArrowLeft') {
    event.preventDefault();
    event.stopPropagation();
    prevStep();
    return;
  }
  if (event.key === 'Tab') {
    event.stopPropagation();
    trapTab(event);
  }
}

if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
  document.addEventListener('keydown', onKeyDown, true);
  document.addEventListener('visibilitychange', () => {
    /* b-720/b-966：页面隐藏时 rAF 停；切回必须强制重测一次。 */
    if (engine.active && document.visibilityState === 'visible') measure(true);
  });
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('resize', onViewportResize);
  }
}
