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
const slotHosts = new Map();
const rightTabs = new Map();

import { sourceSuffix } from './frontend_source.mjs';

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

function assertString(desc, field, what) {
  if (!desc || typeof desc[field] !== 'string' || !desc[field]) {
    throw new Error(`${what} 缺少字符串字段 ${field}`);
  }
}

/* ---------------- slot 挂载点（宿主声明） ---------------- */

/**
 * 声明一个宿主挂载点。字段：id / selector / kind（'static' | 'refill'）/ view（可选）/
 * empty（可选，插件缺席时显示的中文空态文案）。
 * 同一 id 重复声明抛错——挂载点是宿主的事实，不允许插件覆盖。
 */
export function declareSlotHost(host) {
  if (!host || typeof host !== 'object') throw new Error('slot host 必须是对象');
  assertString(host, 'id', 'slot host');
  assertString(host, 'selector', 'slot host');
  if (host.kind !== 'static' && host.kind !== 'refill') {
    throw new Error(`slot host ${host.id} 的 kind 必须是 static 或 refill`);
  }
  if (host.empty !== undefined && typeof host.empty !== 'string') {
    throw new Error(`slot host ${host.id} 的 empty 必须是字符串`);
  }
  if (slotHosts.has(host.id)) throw new Error(`duplicate slot host: ${host.id}`);
  const desc = {
    id: host.id,
    kind: host.kind,
    selector: host.selector,
    view: host.view || null,
    empty: host.empty || '',
  };
  slotHosts.set(desc.id, desc);
  return desc;
}

export function hasSlotHost(id) {
  return slotHosts.has(id);
}

export function getSlotHost(id) {
  const desc = slotHosts.get(id);
  if (!desc) throw new UnknownSlotHost(id);
  return desc;
}

export function registeredSlotHosts() {
  return [...slotHosts.values()];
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
  if (!slotHosts.has(slot.host)) throw new UnknownSlotHost(slot.host);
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
