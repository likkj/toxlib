/* 前端右键菜单注册表（b-545 / P7b）。
 *
 * 形状与 view_registry / command_registry / slot_registry 一致：显式 Map、
 * registerContextMenuItem / registeredContextMenuItems / getContextMenuItem /
 * UnknownContextMenuItem，重复 id 默认抛错、``replace: true`` 换实现。
 * 本文件纯数据 / 纯函数，不碰 DOM、不 import 其它模块，可被 node 直接 import；
 * 内置菜单项在 shell.js 启动时注册，插件经 plugin_api.mjs 注册同一张表。
 *
 * 每条描述符：
 *   - id：全局唯一；
 *   - kind：树节点 kind（如 project / experiments / experiment / plate）；
 *   - label：术语 code（宿主用 ``term(label, fallback || label)`` 取文案；
 *     插件可直接写中文，取不到术语即回退成 label 本身）；
 *   - fallback（可选）：术语缺失时的兜底文案；
 *   - token（可选，默认 'always'）：走 evaluateContext 的上下文 token，
 *     宿主据此置灰并给出原因；
 *   - run(node)：点击后由宿主在关闭菜单之后调用。插件与内置同级——
 *     信任模型是「插件 = 完全信任」，这里不假装隔离故意行为。
 *
 * 同 kind 的项按注册顺序出现（Map 保序）；未知 kind / 无注册项返回空数组，
 * 宿主据此不弹菜单（与迁移前 contextActions 返回 [] 的行为一致）。
 */

const items = new Map();

import { sourceSuffix } from './frontend_source.mjs';

export class UnknownContextMenuItem extends Error {
  constructor(id) {
    super(`unknown context menu item: ${id}`);
    this.name = 'UnknownContextMenuItem';
    this.item_id = id;
  }
}

function assertString(desc, field) {
  if (!desc[field] || typeof desc[field] !== 'string') {
    throw new Error(`context menu item ${desc.id || '?'} 缺少字符串字段 ${field}`);
  }
}

function validate(desc, map, replace = false) {
  if (!desc || typeof desc !== 'object') {
    throw new Error('context menu item 必须是对象');
  }
  assertString(desc, 'id');
  assertString(desc, 'kind');
  assertString(desc, 'label');
  if (desc.token !== undefined && typeof desc.token !== 'string') {
    throw new Error(`context menu item ${desc.id} 的 token 必须是字符串`);
  }
  if (typeof desc.run !== 'function') {
    throw new Error(`context menu item ${desc.id} 的 run 必须是函数`);
  }
  if (map.has(desc.id) && !replace) {
    throw new Error(`duplicate context menu item id: ${desc.id}${sourceSuffix()}`);
  }
}

/**
 * 注册一个右键菜单项。重复 id 默认抛错（消息含 id）；``replace: true`` 时换成新实现。
 * 内置项与插件项走同一入口；``kind`` 未知不会报错（只是菜单不会出现），
 * 这样插件可以先注册、等对应树节点出现。
 */
export function registerContextMenuItem(desc, { replace = false } = {}) {
  validate(desc, items, replace);
  const record = { token: 'always', ...desc };
  items.set(record.id, record);
  return record;
}

export function hasContextMenuItem(id) {
  return items.has(id);
}

export function getContextMenuItem(id) {
  const desc = items.get(id);
  if (!desc) throw new UnknownContextMenuItem(id);
  return desc;
}

/** 按注册顺序返回全部菜单项。 */
export function registeredContextMenuItems() {
  return [...items.values()];
}

/** 某个树节点 kind 的菜单项（注册顺序）；未知 kind 返回空数组。 */
export function itemsFor(kind) {
  return [...items.values()].filter((item) => item.kind === kind);
}
