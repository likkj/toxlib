/* 前端壳层工作台注册表（b-1088 / 插件化批次 2+4）。
 *
 * 统一承载写死在 index.html / shell.js 里的壳层条目：顶部菜单（menu）、菜单项
 * （menu_item）、左侧活动栏（activity_bar）、顶栏布局按钮（layout_control）、
 * 树静态贡献节点（tree_node）、树动态 provider（registerTreeProvider）以及可执行
 * 动作 handler（action）；b-1203 新增标签页头部条目（header_item）与「其他选项」
 * 标签菜单项（tab_menu_item）。
 *
 * 形状与 view_registry / command_registry / slot_registry 一致：显式 Map、重复 id
 * 默认抛错、``{ replace: true }`` 换实现、错误消息带来源插件后缀。
 * 本文件纯数据 / 纯函数，不碰 DOM，可被 node 直接 import。
 *
 * 与运行时 register* 的关系：
 *   - 内置壳项由 shell.js 以 ``builtin: true`` 注册（source='builtin'），是壳层
 *     真源；index.html 只保留空容器。
 *   - manifest ``contributions`` 与插件运行时 ``register*`` 走同一入口：前者由
 *     plugin_contributions.mjs 应用，后者经 plugin_api.mjs 导出。
 *   - 每个 register* 返回可释放句柄 ``{ id, source, builtin, dispose(), unregister() }``。
 *     ``dispose()`` 只注销作者 / 插件条目；内置条目不可删除（dispose 忽略并
 *     console.warn）。插件用 ``{ replace: true }`` 替换内置条目后，dispose 会恢复
 *     被替换的内置条目，不会把核心入口删没。
 *   - 冲突规则：同 id 默认抛 Error（消息含 id 与来源插件后缀）；显式
 *     ``{ replace: true }`` 覆盖旧实现。
 *   - ``hidden: true`` 描述符不参与渲染（插件覆盖内置后可隐藏）。
 *
 * 生命周期：启动加载 / 重启生效；dispose 只服务测试与宿主自省，不承诺热卸载
 * 已渲染 DOM 的交互状态（监听器重渲染会同步更新，但插件私有定时器由插件自理）。
 */

import { currentFrontendSource, sourceSuffix } from './frontend_source.mjs';
import { BUILTIN_MENU_ITEMS } from './shell_builtin.mjs';

export class UnknownWorkbenchItem extends Error {
  constructor(kind, id) {
    super(`unknown ${kind}: ${id}`);
    this.name = 'UnknownWorkbenchItem';
    this.kind = kind;
    this.item_id = id;
  }
}

/* ---------------- 登记与监听 ---------------- */

let listener = null;
let batchDepth = 0;
const pendingKinds = new Set();

function emit(kind) {
  if (!listener) return;
  if (batchDepth > 0) {
    pendingKinds.add(kind);
    return;
  }
  try {
    listener({ kind });
  } catch (error) {
    if (typeof console !== 'undefined' && console.warn) {
      console.warn(`[workbench] 壳层重渲染监听崩溃：${error && error.message ? error.message : error}`);
    }
  }
}

/** 宿主注册唯一监听（壳层 DOM 重渲染）。 */
export function setWorkbenchListener(fn) {
  listener = typeof fn === 'function' ? fn : null;
}

/** 批量应用注册（plugin contributions 用）：结束时只通知一次。 */
export function runWorkbenchBatch(fn) {
  batchDepth += 1;
  try {
    return fn();
  } finally {
    batchDepth -= 1;
    if (batchDepth === 0 && pendingKinds.size && listener) {
      pendingKinds.clear();
      emit('batch');
    }
  }
}

function isBuiltinOption(options) {
  return Boolean(options && options.builtin) && !currentFrontendSource();
}

function currentSource(options) {
  if (isBuiltinOption(options)) return 'builtin';
  return currentFrontendSource() || 'host';
}

function requireString(desc, field, what) {
  if (!desc || typeof desc[field] !== 'string' || !desc[field].trim()) {
    throw new Error(`${what} 缺少字符串字段 ${field}`);
  }
  return desc[field];
}

function optionalString(desc, field, what) {
  if (desc[field] === undefined || desc[field] === null) return undefined;
  if (typeof desc[field] !== 'string') throw new Error(`${what} 的 ${field} 必须是字符串`);
  return desc[field];
}

function optionalOrder(desc, what) {
  if (desc.order === undefined || desc.order === null) return null;
  if (typeof desc.order !== 'number' || !Number.isFinite(desc.order)) {
    throw new Error(`${what} 的 order 必须是数字`);
  }
  return desc.order;
}

function optionalWhen(desc, what) {
  if (desc.when === undefined || desc.when === null) return 'always';
  if (typeof desc.when !== 'string' || !desc.when.trim()) {
    throw new Error(`${what} 的 when 必须是非空字符串`);
  }
  return desc.when;
}

const DISPLAY_KINDS = {
  menu: 'menu',
  menu_item: 'menu item',
  activity_bar: 'activity bar item',
  layout_control: 'layout control',
  tree_node: 'tree node',
  tree_provider: 'tree provider',
  header_item: 'header item',
  tab_menu_item: 'tab menu item',
};

function createRegistry(kind, validate) {
  const display = DISPLAY_KINDS[kind] || kind;
  const entries = new Map();
  let seq = 0;

  function makeHandle(record) {
    const handle = {
      id: record.id,
      get source() {
        return record.source;
      },
      get builtin() {
        return record.builtin;
      },
      dispose() {
        if (record.builtin) {
          if (typeof console !== 'undefined' && console.warn) {
            console.warn(`[workbench] 内置 ${display} ${record.id} 不可删除，dispose 已忽略`);
          }
          return false;
        }
        if (entries.get(record.id) !== record) return false;
        if (record.replaced) entries.set(record.id, record.replaced);
        else entries.delete(record.id);
        emit(kind);
        return true;
      },
    };
    handle.unregister = handle.dispose;
    return Object.freeze(handle);
  }

  function register(desc, options = {}) {
    const opts = options && typeof options === 'object' ? options : {};
    if (!desc || typeof desc !== 'object') throw new Error(`${display} 描述符必须是对象`);
    const replace = Boolean(opts.replace);
    const normalized = validate(desc, opts);
    if (!normalized.pluginId && !isBuiltinOption(opts)) {
      const src = currentFrontendSource();
      if (src) normalized.pluginId = src;
    }
    const existing = entries.get(normalized.id) || null;
    if (existing && !replace) {
      throw new Error(`duplicate ${display} id: ${normalized.id}${sourceSuffix()}`);
    }
    const builtin = isBuiltinOption(opts);
    const record = {
      id: normalized.id,
      desc: normalized,
      source: currentSource(opts),
      builtin,
      origin: opts.origin || 'runtime',
      seq: seq++,
      replaced: replace && existing ? existing : null,
    };
    entries.set(record.id, record);
    emit(kind);
    return makeHandle(record);
  }

  function has(id) {
    return entries.has(String(id));
  }

  function get(id) {
    const record = entries.get(String(id));
    if (!record) throw new UnknownWorkbenchItem(display, String(id));
    return record.desc;
  }

  function all(options = {}) {
    const includeHidden = Boolean(options && options.includeHidden);
    const list = [...entries.values()].filter(
      (record) => includeHidden || record.desc.hidden !== true,
    );
    return list
      .sort((a, b) => {
        const ao = Number.isFinite(a.desc.order) ? a.desc.order : Infinity;
        const bo = Number.isFinite(b.desc.order) ? b.desc.order : Infinity;
        if (ao !== bo) return ao - bo;
        return a.seq - b.seq;
      })
      .map((record) => record.desc);
  }

  function recorded() {
    return [...entries.values()].map((record) => ({
      id: record.id,
      source: record.source,
      builtin: record.builtin,
      origin: record.origin,
      desc: record.desc,
    }));
  }

  return { register, has, get, all, recorded, entries };
}

/* ---------------- 1. 顶部菜单（menu） ---------------- */

const menus = createRegistry('menu', (desc) => {
  const id = requireString(desc, 'id', 'menu descriptor');
  optionalString(desc, 'titleCode', `menu ${id}`);
  optionalString(desc, 'icon', `menu ${id}`);
  if (typeof desc.title !== 'string' && !(desc.titleCode && typeof desc.titleCode === 'string')) {
    throw new Error(`menu ${id} 缺少字符串字段 title（或 titleCode）`);
  }
  return {
    ...desc,
    id,
    title: typeof desc.title === 'string' ? desc.title : '',
    titleCode: typeof desc.titleCode === 'string' ? desc.titleCode : '',
    icon: typeof desc.icon === 'string' ? desc.icon : '',
    order: optionalOrder(desc, `menu ${id}`),
    when: optionalWhen(desc, `menu ${id}`),
  };
});

export function registerMenu(desc, options = {}) {
  return menus.register(desc, options);
}
export function registeredMenus(options = {}) {
  return menus.all(options);
}
export function hasMenu(id) {
  return menus.has(id);
}
export function getMenu(id) {
  return menus.get(id);
}

/* ---------------- 2. 菜单项（menu_item） ---------------- */

const menuItems = createRegistry('menu_item', (desc) => {
  const id = requireString(desc, 'id', 'menu item descriptor');
  const menu = requireString(desc, 'menu', `menu item ${id}`);
  const separator = desc.separator === true;
  if (!separator) {
    const command = optionalString(desc, 'command', `menu item ${id}`);
    const action = optionalString(desc, 'action', `menu item ${id}`);
    if (!command && !action) {
      throw new Error(`menu item ${id} 必须提供 command 或 action 之一`);
    }
  }
  optionalString(desc, 'icon', `menu item ${id}`);
  return {
    ...desc,
    id,
    menu,
    command: typeof desc.command === 'string' ? desc.command : '',
    action: typeof desc.action === 'string' ? desc.action : '',
    title: typeof desc.title === 'string' ? desc.title : '',
    titleCode: typeof desc.titleCode === 'string' ? desc.titleCode : '',
    icon: typeof desc.icon === 'string' ? desc.icon : '',
    group: typeof desc.group === 'string' ? desc.group : '',
    checkbox: desc.checkbox === true,
    separator,
    order: optionalOrder(desc, `menu item ${id}`),
    when: optionalWhen(desc, `menu item ${id}`),
  };
});

export function registerMenuItem(desc, options = {}) {
  return menuItems.register(desc, options);
}
export function registeredMenuItems(options = {}) {
  return menuItems.all(options);
}
export function menuItemsFor(menuId, options = {}) {
  return menuItems.all(options).filter((item) => item.menu === menuId);
}
export function hasMenuItem(id) {
  return menuItems.has(id);
}
export function getMenuItem(id) {
  return menuItems.get(id);
}

/* ---------------- 3. 左侧活动栏（activity_bar） ---------------- */

const activityItems = createRegistry('activity_bar', (desc) => {
  const id = requireString(desc, 'id', 'activity bar item descriptor');
  requireString(desc, 'title', `activity bar item ${id}`);
  const icon = optionalString(desc, 'icon', `activity bar item ${id}`);
  const location = desc.location === undefined || desc.location === null ? 'top' : desc.location;
  if (location !== 'top' && location !== 'bottom') {
    throw new Error(`activity bar item ${id} 的 location 必须是 top 或 bottom`);
  }
  const view = optionalString(desc, 'view', `activity bar item ${id}`) || '';
  const command = optionalString(desc, 'command', `activity bar item ${id}`) || '';
  const behavior = optionalString(desc, 'behavior', `activity bar item ${id}`) || '';
  if (view && command) {
    throw new Error(`activity bar item ${id} 的 view 与 command 只能给一个`);
  }
  if (!view && !command && !behavior) {
    throw new Error(`activity bar item ${id} 必须提供 view 或 command 之一`);
  }
  return {
    ...desc,
    id,
    title: desc.title,
    titleCode: typeof desc.titleCode === 'string' ? desc.titleCode : '',
    icon: typeof icon === 'string' && icon ? icon : '·',
    tooltip: typeof desc.tooltip === 'string' ? desc.tooltip : '',
    ariaLabel: typeof desc.ariaLabel === 'string' ? desc.ariaLabel : '',
    location,
    view,
    command,
    behavior,
    order: optionalOrder(desc, `activity bar item ${id}`),
    when: optionalWhen(desc, `activity bar item ${id}`),
  };
});

export function registerActivityBarItem(desc, options = {}) {
  return activityItems.register(desc, options);
}
export function registeredActivityBarItems(options = {}) {
  return activityItems.all(options);
}
export function hasActivityBarItem(id) {
  return activityItems.has(id);
}
export function getActivityBarItem(id) {
  return activityItems.get(id);
}

/* ---------------- 4. 顶栏布局按钮（layout_control） ---------------- */

const layoutControls = createRegistry('layout_control', (desc) => {
  const id = requireString(desc, 'id', 'layout control descriptor');
  requireString(desc, 'title', `layout control ${id}`);
  requireString(desc, 'command', `layout control ${id}`);
  const icon = optionalString(desc, 'icon', `layout control ${id}`);
  return {
    ...desc,
    id,
    title: desc.title,
    icon: typeof icon === 'string' && icon ? icon : '▥',
    command: desc.command,
    order: optionalOrder(desc, `layout control ${id}`),
  };
});

export function registerLayoutControl(desc, options = {}) {
  return layoutControls.register(desc, options);
}
export function registeredLayoutControls(options = {}) {
  return layoutControls.all(options);
}
export function hasLayoutControl(id) {
  return layoutControls.has(id);
}
export function getLayoutControl(id) {
  return layoutControls.get(id);
}

/* ---------------- 5. 树静态贡献节点（tree_node） ---------------- */

const treeNodes = createRegistry('tree_node', (desc) => {
  const id = requireString(desc, 'id', 'tree node descriptor');
  const parent = requireString(desc, 'parent', `tree node ${id}`);
  const kind = requireString(desc, 'kind', `tree node ${id}`);
  const label = optionalString(desc, 'label', `tree node ${id}`) || '';
  const labelCode = optionalString(desc, 'labelCode', `tree node ${id}`)
    || optionalString(desc, 'label_code', `tree node ${id}`)
    || '';
  if (!label && !labelCode) {
    throw new Error(`tree node ${id} 缺少 label 或 label_code 之一`);
  }
  const opens = optionalString(desc, 'opens', `tree node ${id}`) || '';
  const command = optionalString(desc, 'command', `tree node ${id}`) || '';
  if (opens && command) {
    throw new Error(`tree node ${id} 的 opens 与 command 不能同时给`);
  }
  return {
    ...desc,
    id,
    parent,
    kind,
    label,
    labelCode,
    icon: typeof desc.icon === 'string' && desc.icon ? desc.icon : '',
    opens,
    command,
    when: optionalWhen(desc, `tree node ${id}`),
    order: optionalOrder(desc, `tree node ${id}`),
  };
});

export function registerTreeNode(desc, options = {}) {
  return treeNodes.register(desc, options);
}
export function registeredTreeNodes(options = {}) {
  return treeNodes.all({ includeHidden: true, ...(options || {}) });
}
export function hasTreeNode(id) {
  return treeNodes.has(id);
}

/* ---------------- 6. 树动态 provider（registerTreeProvider） ---------------- */

const treeProviders = createRegistry('tree_provider', (desc) => {
  const id = requireString(desc, 'id', 'tree provider descriptor');
  if (typeof desc.getChildren !== 'function') {
    throw new Error(`tree provider ${id} 的 getChildren 必须是函数`);
  }
  const parent = optionalString(desc, 'parent', `tree provider ${id}`) || 'root';
  return {
    ...desc,
    id,
    parent,
    order: optionalOrder(desc, `tree provider ${id}`),
  };
});

export function registerTreeProvider(provider, options = {}) {
  return treeProviders.register(provider, options);
}
export function registeredTreeProviders(options = {}) {
  return treeProviders.all({ includeHidden: true, ...(options || {}) });
}
export function hasTreeProvider(id) {
  return treeProviders.has(id);
}

/**
 * 异步汇总树贡献：静态 contributions.nodes + 每个 provider.getChildren(node, ctx)。
 * provider 抛错 / 返回非数组只 console.warn，不阻断其它 provider 与树渲染。
 */
export async function resolveTreeContributions(context) {
  const items = registeredTreeNodes().map((desc) => ({ ...desc }));
  for (const provider of registeredTreeProviders()) {
    try {
      const parentNode = { id: provider.parent || 'root', kind: 'root' };
      const produced = await Promise.resolve(provider.getChildren(parentNode, context));
      if (!Array.isArray(produced)) {
        if (typeof console !== 'undefined' && console.warn && produced != null) {
          console.warn(`[workbench] tree provider ${provider.id} 未返回数组，已跳过`);
        }
        continue;
      }
      produced.forEach((item) => {
        if (!item || typeof item !== 'object') {
          if (typeof console !== 'undefined' && console.warn) {
            console.warn(`[workbench] tree provider ${provider.id} 返回了非对象条目，已跳过`);
          }
          return;
        }
        items.push({
          parent: provider.parent || 'root',
          ...item,
        });
      });
    } catch (error) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn(
          `[workbench] tree provider ${provider.id} 执行失败：`
            + `${error && error.message ? error.message : error}`,
        );
      }
    }
  }
  return items;
}

/* ---------------- 7. 动作 handler（action） ---------------- */

const actionHandlers = new Map();
const actionErrors = [];
let actionSeq = 0;

/* 内置动作保护（b-1088 attempt-2）：壳层内置动作（NON_VIEW_ACTIONS 键 + 内置
 * 视图 actions）默认只增不改，插件未经显式 { replace: true } 不得遮蔽。
 * 静态基线从 shell_builtin 菜单项 action 派生（让直接 import 本模块的测试/探针也
 * 识别 run 等内置动作）；shell.js 在模块加载时再调用 registerBuiltinActions 补齐
 * 快捷键专用 / 视图动作等完整集合。 */
const builtinActions = new Set(
  (Array.isArray(BUILTIN_MENU_ITEMS) ? BUILTIN_MENU_ITEMS : [])
    .map((item) => (item && typeof item.action === 'string' ? item.action.trim() : ''))
    .filter(Boolean),
);

/** 宿主内部：登记内置动作名（不创建 handler 记录，只作覆盖保护）。 */
export function registerBuiltinActions(actions) {
  if (!actions || typeof actions[Symbol.iterator] !== 'function') return 0;
  let added = 0;
  for (const action of actions) {
    const id = typeof action === 'string' ? action.trim() : '';
    if (id && !builtinActions.has(id)) {
      builtinActions.add(id);
      added += 1;
    }
  }
  return added;
}

export function isBuiltinAction(action) {
  return builtinActions.has(String(action));
}

export function registeredBuiltinActions() {
  return [...builtinActions].sort();
}

function parseActionArgs(actionOrDesc, handlerOrOptions, maybeOptions) {
  const first = actionOrDesc;
  if (first && typeof first === 'object') {
    const action = first.action || first.id;
    const handler = first.handler || first.run;
    return {
      action,
      handler,
      replace: Boolean(first.replace),
    };
  }
  let handler = handlerOrOptions;
  let replace = false;
  if (typeof handlerOrOptions === 'function') {
    replace = Boolean(maybeOptions && maybeOptions.replace);
  } else if (handlerOrOptions && typeof handlerOrOptions === 'object') {
    handler = handlerOrOptions.handler || handlerOrOptions.run;
    replace = Boolean(handlerOrOptions.replace);
  }
  return { action: first, handler, replace };
}

/**
 * 注册动作 handler：``registerActionHandler(actionId, handler, { replace })``，
 * 也接受对象形式 ``registerActionHandler({ action | id, handler | run, replace })``。
 * 内置动作（NON_VIEW_ACTIONS / 内置视图 actions）未经显式 ``{ replace: true }``
 * 覆盖抛错；显式覆盖后句柄 dispose 会撤掉插件 handler、恢复内置分发。
 * 返回句柄 ``{ id, action, source, builtin, dispose(), unregister() }``。
 */
export function registerActionHandler(actionOrDesc, handlerOrOptions, maybeOptions) {
  const parsed = parseActionArgs(actionOrDesc, handlerOrOptions, maybeOptions);
  const action = typeof parsed.action === 'string' ? parsed.action.trim() : '';
  if (!action) throw new Error('action handler 缺少非空字符串 action / id');
  if (typeof parsed.handler !== 'function') {
    throw new Error(`action handler ${action} 的 handler 必须是函数`);
  }
  const existing = actionHandlers.get(action) || null;
  if (existing && !parsed.replace) {
    throw new Error(`duplicate action handler: ${action}${sourceSuffix()}`);
  }
  const reserved = builtinActions.has(action);
  if (reserved && !parsed.replace) {
    throw new Error(
      `内置动作 ${action} 不可覆盖：覆盖内置 action 必须显式传 { replace: true }`,
    );
  }
  const record = {
    action,
    handler: parsed.handler,
    source: currentSource({}),
    builtin: false,
    overridesBuiltin: reserved,
    seq: actionSeq++,
    replaced: parsed.replace && existing ? existing : null,
  };
  actionHandlers.set(action, record);

  const handle = {
    id: action,
    action,
    get source() {
      return record.source;
    },
    get builtin() {
      return record.builtin;
    },
    dispose() {
      if (actionHandlers.get(action) !== record) return false;
      if (record.replaced) actionHandlers.set(action, record.replaced);
      else actionHandlers.delete(action);
      emit('action');
      return true;
    },
  };
  handle.unregister = handle.dispose;
  return Object.freeze(handle);
}

export function hasActionHandler(action) {
  return actionHandlers.has(String(action));
}

export function getActionHandler(action) {
  const record = actionHandlers.get(String(action));
  return record ? record.handler : null;
}

/** action handler 的来源（插件 id / builtin）；不存在返回空串（b-1092 attempt-2）。 */
export function actionHandlerSource(action) {
  const record = actionHandlers.get(String(action));
  return record ? record.source : '';
}

export function registeredActionHandlers() {
  return [...actionHandlers.values()].map((record) => ({
    id: record.action,
    action: record.action,
    source: record.source,
    builtin: record.builtin,
  }));
}

/** 宿主 / 动作分发器记录 handler 异常（不阻断其它按钮，供排障与测试）。 */
export function reportActionError(action, error) {
  const message = error && error.message ? error.message : String(error);
  const entry = { action: String(action), message };
  actionErrors.push(entry);
  if (typeof console !== 'undefined' && console.warn) {
    console.warn(`[workbench] action ${entry.action} 执行失败：${message}`);
  }
  return entry;
}

export function registeredActionErrors() {
  return actionErrors.slice();
}

/** 内部测试 / 宿主自省：清掉已记录的 action 异常。 */
export function clearRegisteredActionErrors() {
  actionErrors.length = 0;
}

/* ---------------- 8. 标签页头部条目（header_item，b-1203） ---------------- */

function optionalFunctionOrNull(desc, field, what) {
  if (desc[field] === undefined || desc[field] === null) return null;
  if (typeof desc[field] !== 'function') throw new Error(`${what} 的 ${field} 必须是函数`);
  return desc[field];
}

function optionalDisabled(desc, what) {
  if (desc.disabled === undefined || desc.disabled === null) return null;
  if (typeof desc.disabled === 'boolean' || typeof desc.disabled === 'function') return desc.disabled;
  throw new Error(`${what} 的 disabled 必须是布尔或函数`);
}

function normalizeActionableItem(desc, id, what) {
  const separator = desc.separator === true;
  const command = optionalString(desc, 'command', what) || '';
  const action = optionalString(desc, 'action', what) || '';
  const onActivate = optionalFunctionOrNull(desc, 'onActivate', what);
  if (!separator && !command && !action && !onActivate) {
    throw new Error(`${what} 必须提供 action / command / onActivate 之一`);
  }
  return { separator, command, action, onActivate };
}

function normalizeLabelFields(desc, id, what, separator) {
  const title = typeof desc.title === 'string' ? desc.title : '';
  const titleCode = optionalString(desc, 'titleCode', what) || '';
  const messageCode = optionalString(desc, 'messageCode', what) || '';
  if (!separator && !title && !titleCode && !messageCode) {
    throw new Error(`${what} 缺少字符串字段 title（或 titleCode）`);
  }
  return { title, titleCode, messageCode };
}

const headerItems = createRegistry('header_item', (desc) => {
  const id = requireString(desc, 'id', 'header item descriptor');
  const what = `header item ${id}`;
  const area = desc.area === undefined || desc.area === null ? 'end' : desc.area;
  if (area !== 'start' && area !== 'end') {
    throw new Error(`header item ${id} 的 area 必须是 start 或 end`);
  }
  const action = normalizeActionableItem(desc, id, what);
  const label = normalizeLabelFields(desc, id, what, action.separator);
  return {
    ...desc,
    id,
    area,
    separator: action.separator,
    title: label.title,
    titleCode: label.titleCode,
    messageCode: label.messageCode,
    ariaLabel: optionalString(desc, 'ariaLabel', what) || '',
    tooltip: optionalString(desc, 'tooltip', what) || '',
    icon: optionalString(desc, 'icon', what) || '',
    command: action.command,
    action: action.action,
    onActivate: action.onActivate,
    visible: optionalFunctionOrNull(desc, 'visible', what),
    disabled: optionalDisabled(desc, what),
    hidden: desc.hidden === true,
    order: optionalOrder(desc, what),
    when: optionalWhen(desc, what),
  };
});

export function registerHeaderItem(desc, options = {}) {
  return headerItems.register(desc, options);
}
export function registeredHeaderItems(options = {}) {
  return headerItems.all(options);
}
export function hasHeaderItem(id) {
  return headerItems.has(id);
}
export function getHeaderItem(id) {
  return headerItems.get(id);
}

/* ---------------- 9. 「其他选项」标签菜单条目（tab_menu_item，b-1203） ---------------- */

const tabMenuItems = createRegistry('tab_menu_item', (desc) => {
  const id = requireString(desc, 'id', 'tab menu item descriptor');
  const what = `tab menu item ${id}`;
  const action = normalizeActionableItem(desc, id, what);
  const label = normalizeLabelFields(desc, id, what, action.separator);
  return {
    ...desc,
    id,
    separator: action.separator,
    title: label.title,
    titleCode: label.titleCode,
    messageCode: label.messageCode,
    tooltip: optionalString(desc, 'tooltip', what) || '',
    icon: optionalString(desc, 'icon', what) || '',
    command: action.command,
    action: action.action,
    onActivate: action.onActivate,
    visible: optionalFunctionOrNull(desc, 'visible', what),
    disabled: optionalDisabled(desc, what),
    hidden: desc.hidden === true,
    order: optionalOrder(desc, what),
    when: optionalWhen(desc, what),
  };
});

export function registerTabMenuItem(desc, options = {}) {
  return tabMenuItems.register(desc, options);
}
export function registeredTabMenuItems(options = {}) {
  return tabMenuItems.all(options);
}
export function hasTabMenuItem(id) {
  return tabMenuItems.has(id);
}
export function getTabMenuItem(id) {
  return tabMenuItems.get(id);
}

export function workbenchSnapshot() {
  return {
    menus: menus.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    menuItems: menuItems.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    activityBar: activityItems.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    layoutControls: layoutControls.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    treeNodes: treeNodes.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    treeProviders: treeProviders.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    headerItems: headerItems.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    tabMenuItems: tabMenuItems.recorded().map((item) => ({ id: item.id, source: item.source, builtin: item.builtin, origin: item.origin })),
    actionHandlers: registeredActionHandlers(),
  };
}
