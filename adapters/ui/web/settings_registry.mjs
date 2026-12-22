/* 前端插件设置面板注册表（b-1236 / 1.6.0）。
 *
 * 设置 → 插件 页内的「插件设置」扩展点（Obsidian 式：左侧列出提供设置面板的
 * 插件条目，右侧由选中面板自渲染设置内容）。插件前端入口顶层调用
 * ``registerSettingsPanel({ id, title | titleCode, order?, render(ctx), mounted?, cleanup? })``
 * 注册；本模块只存描述符与来源，不碰 DOM，可被 node 直接 import。
 *
 * 归属域与命名空间（沿用 view_registry / slot_registry）：
 *   - 插件来源注册（``currentFrontendSource()`` 非空）的 ``id`` 必须以
 *     ``<plugin_id>.`` 或 ``<plugin_id>-`` 开头，且不得命中宿主内置 DOM id 基线
 *     （``host_builtin_dom_ids.mjs``，含静态 / 动态模板），不得复用宿主内置元素；
 *   - 同 id 默认抛 ``duplicate settings panel id``（带来源插件后缀）；
 *     ``{ replace: true }`` 只允许覆盖**同来源**条目，跨插件 / 覆盖宿主内置一律拒绝；
 *   - 返回可释放句柄 ``{ id, panel, desc, source, builtin, origin, dispose, unregister }``；
 *     dispose 只注销本插件条目（被替换的条目会还原），内置 / 宿主条目不可删除。
 *
 * 生命周期：描述符 ``render(ctx)`` 返回 HTML 字符串或 DOM 节点；可选
 * ``mounted(el, ctx)`` 在插入后绑定事件，可返回清理函数；可选 ``cleanup(ctx)``。
 * 宿主（settings.js）在重渲染 / 切换面板 / 离开设置页时先执行清理，再重画。
 * 渲染由宿主设置页负责，本模块无监听器、无副作用。
 */

import { currentFrontendSource, sourceSuffix } from './frontend_source.mjs';
import { isHostBuiltinDomId } from './host_builtin_dom_ids.mjs';

const panels = new Map();
let panelSeq = 0;

export class UnknownSettingsPanel extends Error {
  constructor(id) {
    super(`unknown settings panel: ${id}`);
    this.name = 'UnknownSettingsPanel';
    this.panel_id = id;
  }
}

function pluginOwnedName(source, name) {
  return typeof name === 'string'
    && (name.startsWith(`${source}.`) || name.startsWith(`${source}-`));
}

function assertString(desc, field) {
  if (!desc[field] || typeof desc[field] !== 'string') {
    throw new Error(`settings panel descriptor ${desc.id || '?'} 缺少字符串字段 ${field}`);
  }
}

function validate(desc, pluginSource) {
  if (!desc || typeof desc !== 'object') throw new Error('settings panel descriptor 必须是对象');
  assertString(desc, 'id');
  const hasTitleCode = typeof desc.titleCode === 'string' && desc.titleCode.trim();
  const hasTitle = typeof desc.title === 'string' && desc.title.trim();
  if (!hasTitleCode && !hasTitle) {
    throw new Error(`settings panel ${desc.id} 缺少 titleCode 或 title`);
  }
  if (typeof desc.render !== 'function') {
    throw new Error(`settings panel ${desc.id} 的 render 必须是函数`);
  }
  if (desc.mounted !== undefined && typeof desc.mounted !== 'function') {
    throw new Error(`settings panel ${desc.id} 的 mounted 必须是函数`);
  }
  if (desc.cleanup !== undefined && typeof desc.cleanup !== 'function') {
    throw new Error(`settings panel ${desc.id} 的 cleanup 必须是函数`);
  }
  if (desc.order !== undefined && (typeof desc.order !== 'number' || !Number.isFinite(desc.order))) {
    throw new Error(`settings panel ${desc.id} 的 order 必须是数字`);
  }
  if (pluginSource) {
    /* 先查宿主内置 DOM 基线：即使插件 id 为 settings / view / records 等合法前缀，
       也不得把面板 id 伪造成宿主内置元素 id（如 settings-plugins）。 */
    if (isHostBuiltinDomId(desc.id)) {
      throw new Error(
        `settings panel ${desc.id} 命中宿主内置 DOM id，不在插件 ${pluginSource} 的自有命名空间`,
      );
    }
    if (!pluginOwnedName(pluginSource, desc.id)) {
      throw new Error(
        `settings panel ${desc.id} 不在插件 ${pluginSource} 的自有命名空间`
        + `（id 须以 ${pluginSource}. / ${pluginSource}- 开头）`,
      );
    }
  }
  return { order: 0, ...desc };
}

function makeHandle(record) {
  const handle = {
    id: record.id,
    get panel() {
      return record.desc;
    },
    get desc() {
      return record.desc;
    },
    get source() {
      return record.source;
    },
    get builtin() {
      return record.builtin;
    },
    get origin() {
      return record.origin;
    },
    dispose() {
      if (record.builtin) {
        if (typeof console !== 'undefined' && console.warn) {
          console.warn(`[settings] 内置设置面板 ${record.id} 不可删除，dispose 已忽略`);
        }
        return false;
      }
      if (panels.get(record.id) !== record) return false;
      if (record.replaced) panels.set(record.id, record.replaced);
      else panels.delete(record.id);
      return true;
    },
  };
  handle.unregister = handle.dispose;
  return Object.freeze(handle);
}

/**
 * 注册一个插件设置面板。字段：id / title 或 titleCode / order（可选，数字）/
 * render(ctx) / mounted(el, ctx)（可选）/ cleanup(ctx)（可选）。
 * ``options``：``{ replace, origin }``。插件来源（currentFrontendSource() 非空）时
 * 强制命名空间与宿主内置 DOM 保护；跨来源 replace 一律拒绝。
 */
export function registerSettingsPanel(desc, options = {}) {
  const opts = options && typeof options === 'object' ? options : {};
  const pluginSource = currentFrontendSource();
  const source = pluginSource || (opts.builtin ? 'builtin' : 'host');
  const builtin = Boolean(opts.builtin) && !pluginSource;
  const normalized = validate(desc, pluginSource ? source : null);
  const origin = opts.origin || 'runtime';
  const existing = panels.get(normalized.id) || null;
  const replace = Boolean(opts.replace);

  if (existing && !replace) {
    throw new Error(`duplicate settings panel id: ${normalized.id}${sourceSuffix()}`);
  }
  if (existing && pluginSource && existing.source !== source) {
    throw new Error(
      `settings panel ${normalized.id} 已由 ${existing.source} 注册，`
      + `插件 ${source} 不能覆盖其它插件 / 宿主条目`,
    );
  }

  const record = {
    id: normalized.id,
    desc: normalized,
    source,
    builtin,
    origin,
    seq: panelSeq,
    replaced: replace && existing ? existing : null,
  };
  panelSeq += 1;
  panels.set(record.id, record);
  return makeHandle(record);
}

export function hasSettingsPanel(id) {
  return panels.has(id);
}

export function getSettingsPanel(id) {
  const record = panels.get(id);
  if (!record) throw new UnknownSettingsPanel(id);
  return record.desc;
}

/** 面板描述符（或 id）的注册来源：插件 id / 'builtin' / 'host'；未知返回 ''。 */
export function settingsPanelSource(panelOrId) {
  const record = typeof panelOrId === 'string' ? panels.get(panelOrId) : panels.get(panelOrId && panelOrId.id);
  return record ? record.source : '';
}

/** 按 order 升序返回全部描述符；order 相同按注册顺序。 */
export function registeredSettingsPanels() {
  return [...panels.values()]
    .sort((a, b) => (a.desc.order || 0) - (b.desc.order || 0) || a.seq - b.seq)
    .map((record) => record.desc);
}

/** 自省：全部面板元信息（排障 / 测试用）。 */
export function registeredSettingsPanelRecords() {
  return [...panels.values()].map((record) => ({
    id: record.id,
    source: record.source,
    builtin: record.builtin,
    origin: record.origin,
    order: record.desc.order || 0,
  }));
}
