/* 前端 slot / 右栏页签注册表（b-526 / P5c）。
 *
 * 形状与 view_registry / command_registry 一致：显式 Map、register* / registered* /
 * get* / Unknown*，重复 key 默认抛错、``replace: true`` 换实现（b-536）。
 * 本文件纯数据 / 纯函数，不碰 DOM、不 import 其它模块，可被 node 直接 import；
 * 也不假设编译期——运行期加载的插件 import 同一个模块即可注册。
 *
 * 两类挂载点由宿主人肉声明（declareSlotHost）：
 *   - static：宿主节点本身不会被任何 render 清空，slot 区域挂上去就一直存在；
 *   - refill：宿主每次 render 被 innerHTML='' 重建，slot_host 用 MutationObserver 在
 *     清空后把宿主自有的 slot 区域重新挂回（保留插件已画的 DOM，不重跑 render）。
 * 插件不自己声明挂载点——位置与类别是宿主的事实，越权声明未知位置直接抛 UnknownSlotHost。
 */

const slots = new Map();
const rightTabs = new Map();
/* b-1092 attempt-2：描述符→来源（WeakMap，不改动描述符形状；宿主运行插件
 * render / mounted / 回调时据此绑定来源上下文）。 */
const slotSources = new WeakMap();
const rightTabSources = new WeakMap();

import { currentFrontendSource, sourceSuffix } from './frontend_source.mjs';
import { getView, isPluginViewSectionId, viewSource } from './view_registry.mjs';
import { isHostBuiltinDomId } from './host_builtin_dom_ids.mjs';

/* b-1088 attempt-4：宿主内置挂载点的 selector 保护基线（不可变、永不删除）。
 * 对内置声明（无插件来源）记下 selector；插件 replace builtin 记录后，原 selector
 * 仍留在基线里，再声明指向同一 selector 的插件挂载点一律被拒。 */
const builtinSlotHostSelectors = new Set();

let slotsListener = null;
let rightTabsListener = null;

export class UnknownSlot extends Error {
  constructor(id) {
    super(`unknown slot: ${id}`);
    this.name = 'UnknownSlot';
    this.slot_id = id;
  }
}

export class UnknownSlotHost extends Error {
  constructor(id) {
    super(`unknown slot host: ${id}`);
    this.name = 'UnknownSlotHost';
    this.slot_host_id = id;
  }
}

export class UnknownRightPanelTab extends Error {
  constructor(id) {
    super(`unknown right panel tab: ${id}`);
    this.name = 'UnknownRightPanelTab';
    this.tab_id = id;
  }
}

function sourceOfCurrent() {
  return currentFrontendSource() || 'builtin';
}

/** slot 描述符（或 id）的注册来源：插件 id 或 'builtin'。 */
export function slotSource(slotOrId) {
  const desc = typeof slotOrId === 'string' ? slots.get(slotOrId) : slotOrId;
  return desc ? (slotSources.get(desc) || 'builtin') : '';
}

/** 右栏页签描述符（或 id）的注册来源：插件 id 或 'builtin'。 */
export function rightTabSource(tabOrId) {
  const desc = typeof tabOrId === 'string' ? rightTabs.get(tabOrId) : tabOrId;
  return desc ? (rightTabSources.get(desc) || 'builtin') : '';
}

function assertString(desc, field, what) {
  if (!desc || typeof desc[field] !== 'string' || !desc[field]) {
    throw new Error(`${what} 缺少字符串字段 ${field}`);
  }
}

/* ---------------- slot 挂载点（宿主声明 / 插件归属域声明） ---------------- */

/* b-1102：插件 selector 只接受严格单个 id 选择器 `#<id>`——id 首字符字母或下划线，
 * 其余字母 / 数字 / `_` / `-`。拒绝任何 CSS 复合 / 组合语法（`.` `[` `]` `#` `*` `:`
 * 空白 `>` `+` `~` 等）。declareSlotHost 与 slot_host.mjs 的 mountHost 共用此解析。 */
const SINGLE_ID_SELECTOR = /^#[A-Za-z_][A-Za-z0-9_-]*$/;

/** 解析严格单个 id 选择器：合法返回去掉 `#` 的 id，否则返回空串。 */
export function parseSingleIdSelector(selector) {
  if (typeof selector !== 'string' || !SINGLE_ID_SELECTOR.test(selector)) return '';
  return selector.slice(1);
}

/**
 * 插件声明挂载点的归属域校验（b-1088；attempt-2 收紧自有视图绕过；b-1102 严格 selector）：
 *   - id 必须以 ``<plugin_id>.`` 开头；
 *   - selector 必须是严格单个 id 选择器（``#<id>``，不接受 CSS 复合 / 组合 /
 *     后代表达式，如 ``#view-settings[id]`` / ``#editor-views.x``）；
 *   - 目标必须在插件自有 DOM 域：目标 id 以 ``<plugin_id>.`` / ``<plugin_id>-``
 *     开头，**或**等于 ``host.view``（必须是本插件注册的视图）的 sectionId
 *     （``desc.sectionId``，默认 ``view-<view id>``）。仅有自有 ``host.view``
 *     不足以接受任意 selector——宿主内置 DOM 与其它视图的 selector 一律拒绝。
 * 宿主内置声明在无插件来源时调用（源码里 currentFrontendSource() 为空），不受此限。
 */
function assertPluginSlotHost(host, source) {
  const prefix = `${source}.`;
  if (!host.id.startsWith(prefix)) {
    throw new Error(`slot host ${host.id} 必须以 ${prefix} 开头（插件归属域）`);
  }
  const targetId = parseSingleIdSelector(host.selector);
  if (!targetId) {
    throw new Error(
      `slot host ${host.id} 的 selector 必须是单个 id 选择器 #<id>（严格匹配 ${SINGLE_ID_SELECTOR}，`
      + '不接受 . [ ] # * : 空白 > + ~ 等复合 / 组合选择器）',
    );
  }
  /* b-1088 attempt-4：拒绝任何指向宿主内置 DOM id 的 selector（index.html 静态 id +
   * 壳层固定动态 id 的不可变基线），即使插件 id 前缀碰巧相同（view/editor/tree/right…）。 */
  if (isHostBuiltinDomId(targetId)) {
    throw new Error(
      `slot host ${host.id} 的 selector ${host.selector} 指向宿主内置 DOM，不在插件 ${source} 的自有 DOM 域，插件不可复用`,
    );
  }
  /* 不得复用宿主内置挂载点的 selector（即使内置记录之后被 replace 覆盖，基线仍在）。 */
  if (builtinSlotHostSelectors.has(host.selector)) {
    throw new Error(
      `slot host ${host.id} 的 selector ${host.selector} 指向宿主内置挂载点，不在插件 ${source} 的自有 DOM 域，插件不可复用`,
    );
  }
  const ownDom = targetId.startsWith(`${source}.`) || targetId.startsWith(`${source}-`);
  let ownViewDom = false;
  if (host.view && viewSource(host.view) === source) {
    const viewDesc = getView(host.view);
    const sectionId = viewDesc.sectionId || `view-${host.view}`;
    /* 双重校验：只有经 view_registry 判定属于插件命名空间的 sectionId 才可作 selector。 */
    ownViewDom = isPluginViewSectionId(source, host.view, sectionId) && targetId === sectionId;
  }
  if (!ownDom && !ownViewDom) {
    throw new Error(
      `slot host ${host.id} 的 selector ${host.selector} 不在插件 ${source} 的自有 DOM 域`
      + `（需目标 id 以 ${source}. / ${source}- 开头，或为 host.view 自有视图的插件命名空间 sectionId）`,
    );
  }
}

const slotHostRecords = new Map();
let slotHostSeq = 0;

/**
 * 声明一个宿主挂载点。字段：id / selector / kind（'static' | 'refill'）/ view（可选）/
 * empty（可选，插件缺席时显示的中文空态文案）。
 *
 * 插件加载期间（currentFrontendSource() 非空）调用时执行归属域校验（b-1088，见
 * assertPluginSlotHost）；宿主内置声明不受限。同一 id 重复声明默认抛错，
 * ``{ replace: true }`` 覆盖。返回可释放句柄；内置挂载点不可删除。
 */
export function declareSlotHost(host, options = {}) {
  if (!host || typeof host !== 'object') throw new Error('slot host 必须是对象');
  assertString(host, 'id', 'slot host');
  if (host.kind !== 'static' && host.kind !== 'refill') {
    throw new Error(`slot host ${host.id} 的 kind 必须是 static 或 refill`);
  }
  /* 宿主内置声明的 selector 进入不可变保护基线（replace 也不会移除）。 */
  if (!currentFrontendSource() || (options && options.builtin)) {
    if (typeof host.selector === 'string' && host.selector.startsWith('#')) {
      builtinSlotHostSelectors.add(host.selector);
    }
  }
  if (host.empty !== undefined && typeof host.empty !== 'string') {
    throw new Error(`slot host ${host.id} 的 empty 必须是字符串`);
  }
  /* 宿主内部动态声明（如 shell.js 为右栏页签建 right.<tab.id>）即便处于插件
   * import 上下文也按宿主声明处理；插件入口只能经 plugin_api 的包装调用（包装
   * 固定 builtin:false），不能借用此开关绕过归属域校验。 */
  const hostInternal = Boolean(options && options.builtin);
  const source = hostInternal ? null : currentFrontendSource();
  if (source) assertPluginSlotHost(host, source);
  assertString(host, 'selector', 'slot host');
  const replace = Boolean(options && options.replace);
  const existing = slotHostRecords.get(host.id) || null;
  if (existing && !replace) throw new Error(`duplicate slot host: ${host.id}${sourceSuffix()}`);
  const desc = {
    id: host.id,
    kind: host.kind,
    selector: host.selector,
    view: host.view || null,
    empty: host.empty || '',
  };
  const record = {
    id: desc.id,
    desc,
    source: source || 'builtin',
    builtin: !source,
    seq: slotHostSeq++,
    replaced: replace && existing ? existing : null,
  };
  slotHostRecords.set(desc.id, record);
  const handle = {
    id: desc.id,
    get source() {
      return record.source;
    },
    get builtin() {
      return record.builtin;
    },
    dispose() {
      if (record.builtin) {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn(`[slot] 内置挂载点 ${record.id} 不可删除，dispose 已忽略`);
        }
        return false;
      }
      if (slotHostRecords.get(record.id) !== record) return false;
      if (record.replaced) slotHostRecords.set(record.id, record.replaced);
      else slotHostRecords.delete(record.id);
      return true;
    },
  };
  handle.unregister = handle.dispose;
  return Object.freeze(handle);
}

export function hasSlotHost(id) {
  return slotHostRecords.has(id);
}

export function getSlotHost(id) {
  const record = slotHostRecords.get(id);
  if (!record) throw new UnknownSlotHost(id);
  return record.desc;
}

export function registeredSlotHosts() {
  return [...slotHostRecords.values()]
    .sort((a, b) => a.seq - b.seq)
    .map((record) => record.desc);
}

/** 该挂载点当前记录是否为宿主内置声明（b-1088 attempt-4：mountHost 保护用）。 */
export function slotHostIsBuiltin(id) {
  const record = slotHostRecords.get(id);
  return Boolean(record && record.builtin);
}

/** 受保护的内置挂载点 selector 基线快照（只读，测试 / 排障用）。 */
export function builtinProtectedSelectors() {
  return Object.freeze([...builtinSlotHostSelectors]);
}

/* ---------------- slot 注册（插件 / 内置） ---------------- */

/**
 * 注册一个 slot。字段：id / host（必须是已声明的挂载点）/ render(ctx) → HTML 字符串 /
 * mounted(el, ctx)（可选，插入后拿真实节点挂事件）。
 *
 * 重复 id 默认抛错；``replace: true`` 时换成新实现（形状与后端注册表一致，b-536）。
 *
 * render 的返回值统一为 HTML 字符串（b-521 Q4-c：前端 innerHTML 与 createElement 混用，
 * 契约只选一种，免得插件与宿主各写一套）。需要交互时用 mounted 拿真实节点。
 */
export function registerSlot(slot, { replace = false } = {}) {
  if (!slot || typeof slot !== 'object') throw new Error('slot 必须是对象');
  assertString(slot, 'id', 'slot');
  assertString(slot, 'host', 'slot');
  if (!slotHostRecords.has(slot.host)) throw new UnknownSlotHost(slot.host);
  if (slot.render !== undefined && typeof slot.render !== 'function') {
    throw new Error(`slot ${slot.id} 的 render 必须是函数`);
  }
  if (slot.mounted !== undefined && typeof slot.mounted !== 'function') {
    throw new Error(`slot ${slot.id} 的 mounted 必须是函数`);
  }
  if (slots.has(slot.id) && !replace) {
    throw new Error(`duplicate slot id: ${slot.id}${sourceSuffix()}`);
  }
  const desc = { ...slot };
  slots.set(desc.id, desc);
  slotSources.set(desc, sourceOfCurrent());
  if (slotsListener) slotsListener(desc);
  return desc;
}

export function hasSlot(id) {
  return slots.has(id);
}

export function getSlot(id) {
  const desc = slots.get(id);
  if (!desc) throw new UnknownSlot(id);
  return desc;
}

export function registeredSlots() {
  return [...slots.values()];
}

/** 某个挂载点上的全部 slot（注册顺序）。 */
export function slotsFor(hostId) {
  return [...slots.values()].filter((slot) => slot.host === hostId);
}

/** slot 注册后宿主重新挂载（P6 运行期插件用；内置注册发生在 boot 前）。 */
export function setSlotsListener(fn) {
  slotsListener = typeof fn === 'function' ? fn : null;
}

/* ---------------- 右栏页签注册 ---------------- */

/**
 * 注册一个右栏页签。字段：id / label（页签文字）/ order（数字，升序）/
 * render(ctx)（可选，返回 HTML 字符串，切到该页签时重填页签容器）/
 * onActivate()（可选，切到该页签时由宿主回调，如刷新运行记录）。
 * 重复 id 默认抛错；``replace: true`` 时换成新实现（b-536）。
 */
export function registerRightPanelTab(tab, { replace = false } = {}) {
  if (!tab || typeof tab !== 'object') throw new Error('right panel tab 必须是对象');
  assertString(tab, 'id', 'right panel tab');
  assertString(tab, 'label', 'right panel tab');
  if (tab.render !== undefined && typeof tab.render !== 'function') {
    throw new Error(`right panel tab ${tab.id} 的 render 必须是函数`);
  }
  if (tab.onActivate !== undefined && typeof tab.onActivate !== 'function') {
    throw new Error(`right panel tab ${tab.id} 的 onActivate 必须是函数`);
  }
  if (rightTabs.has(tab.id) && !replace) {
    throw new Error(`duplicate right panel tab: ${tab.id}${sourceSuffix()}`);
  }
  const desc = { order: 0, ...tab };
  rightTabs.set(desc.id, desc);
  rightTabSources.set(desc, sourceOfCurrent());
  if (rightTabsListener) rightTabsListener(desc);
  return desc;
}

export function hasRightPanelTab(id) {
  return rightTabs.has(id);
}

export function getRightPanelTab(id) {
  const desc = rightTabs.get(id);
  if (!desc) throw new UnknownRightPanelTab(id);
  return desc;
}

/** 按 order 升序返回；order 相同按注册顺序（Map 保序）。 */
export function registeredRightPanelTabs() {
  return [...rightTabs.values()].sort((a, b) => (a.order || 0) - (b.order || 0));
}

export function setRightPanelTabsListener(fn) {
  rightTabsListener = typeof fn === 'function' ? fn : null;
}
