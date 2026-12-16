/* 前端视图注册表（b-522 / P5a；b-528 收敛两处缺项；b-1088 支持运行时注册 / replace / 注销）。
 *
 * 形状与后端注册表一致：显式 Map、registerView / registeredViews / getView /
 * UnknownView。每个内置视图一个自注册模块（view_<id>.mjs），import 即登记；
 * 插件视图可来自 manifest ``contributions.views``（纯数据声明，origin='contribution'）
 * 或运行时 ``registerView``（可带 render / onShow 实现）。
 * 本文件保持纯数据 / 纯函数，不碰 DOM，可被 node 直接 import。
 *
 * 描述符字段：必填 ``id``，并至少给 ``titleCode`` 或 ``title`` 之一；
 * ``sectionId`` 可省略（默认 ``view-<id>``，宿主在 showView 时按需创建
 * ``<section id="view-<id>" class="editor-view" role="tabpanel">``）。b-1088
 * attempt-3 起，插件来源注册的视图其 ``sectionId``（默认派生与显式自定义）必须
 * 属于插件自有命名空间（``<plugin_id>.`` / ``<plugin_id>-`` 前缀，或带插件前缀
 * view id 的 ``view-<id>`` 派生），不得指向宿主内置 DOM / 其它视图 / 其它插件。
 * 其余可选字段：``icon / order / when / tree / actions / onShow / render / statusText /
 * glossary / habits / tool / restorable / needsRestore / restore / designEditor /
 * reagentCountFields / persistEditor``。
 *
 * 覆盖与注销（b-1088）：
 *   - 同 id 默认抛 ``duplicate view id``（带来源插件后缀）；
 *   - ``{ replace: true }`` 覆盖同 id 实现；替换内置视图后，句柄 dispose 会恢复
 *     原内置视图（内置条目本身不可删除）；
 *   - 同一插件先由 contributions.views 声明、随后运行时 registerView 同 id 时视为
 *     「补实现」：合并描述符，不报重复；
 *   - registerView 返回可释放句柄 ``{ id, view, source, builtin, origin, dispose, unregister }``。
 *
 * 描述符**只描述视图本身**。两项与菜单 / 标签有关的事实**刻意不在描述符里**（b-528）：
 *   - 菜单启用上下文是 DOM 元素上的 ``data-context``（index.html 与工具条共享，
 *     ``applyMenuContext`` 读它），不是视图属性——同一视图可能对应多条菜单项，
 *     也有大量菜单项不对应任何视图（新建项目 / 改名的禁用以项目 / 选中态为准）。
 *   - 标签身份是 ``openTab`` 的 ``key`` 选项（``chooseTab`` 用它去重），不是视图属性。
 */

import { currentFrontendSource, sourceSuffix } from './frontend_source.mjs';
import { isHostBuiltinDomId } from './host_builtin_dom_ids.mjs';

const views = new Map();

export class UnknownView extends Error {
  constructor(id) {
    super(`unknown view: ${id}`);
    this.name = 'UnknownView';
    this.view_id = id;
  }
}

function assertString(desc, field) {
  if (!desc[field] || typeof desc[field] !== 'string') {
    throw new Error(`view descriptor ${desc.id || '?'} 缺少字符串字段 ${field}`);
  }
}

function pluginOwnedName(source, name) {
  return typeof name === 'string'
    && (name.startsWith(`${source}.`) || name.startsWith(`${source}-`));
}

/**
 * 插件视图 `sectionId` 是否落在插件自有命名空间（b-1088 attempt-3）：
 *   - 以 ``<plugin_id>.`` / ``<plugin_id>-`` 开头；或
 *   - 是框架为带插件前缀 view id 派生的默认 ``view-<view id>``。
 * 宿主内置 DOM / 内置视图 sectionId（如 ``overview-summary`` / ``view-settings``）
 * 不属于任何插件命名空间，显式自定义时一律拒绝。
 */
export function isPluginViewSectionId(source, viewId, sectionId) {
  if (typeof source !== 'string' || !source || typeof sectionId !== 'string') return false;
  if (pluginOwnedName(source, sectionId)) return true;
  return pluginOwnedName(source, viewId) && sectionId === `view-${viewId}`;
}

function validate(desc, pluginSource) {
  if (!desc || typeof desc !== 'object') throw new Error('view descriptor 必须是对象');
  assertString(desc, 'id');
  const hasTitleCode = typeof desc.titleCode === 'string' && desc.titleCode.trim();
  const hasTitle = typeof desc.title === 'string' && desc.title.trim();
  if (!hasTitleCode && !hasTitle) {
    throw new Error(`view descriptor ${desc.id} 缺少 titleCode 或 title`);
  }
  if (desc.sectionId !== undefined && (typeof desc.sectionId !== 'string' || !desc.sectionId.trim())) {
    throw new Error(`view descriptor ${desc.id} 的 sectionId 必须是非空字符串`);
  }
  const sectionId = desc.sectionId || `view-${desc.id}`;
  if (pluginSource && (!isPluginViewSectionId(pluginSource, desc.id, sectionId)
      || isHostBuiltinDomId(sectionId))) {
    throw new Error(
      `view ${desc.id} 的 sectionId ${sectionId} 不在插件 ${pluginSource} 的自有命名空间`
      + `（须以 ${pluginSource}. / ${pluginSource}- 开头，或为由带插件前缀的 view id 派生的 view-${desc.id}；`
      + '不得指向宿主内置 DOM / 其它视图 / 其它插件的 sectionId）',
    );
  }
  return {
    ...desc,
    sectionId,
  };
}

function makeHandle(record) {
  const handle = {
    id: record.id,
    get view() {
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
          console.warn(`[view] 内置视图 ${record.id} 不可删除，dispose 已忽略`);
        }
        return false;
      }
      if (views.get(record.id) !== record) return false;
      if (record.replaced) views.set(record.id, record.replaced);
      else views.delete(record.id);
      return true;
    },
  };
  handle.unregister = handle.dispose;
  return Object.freeze(handle);
}

/**
 * 注册一个视图描述符。重复 id 默认抛错；``{ replace: true }`` 覆盖同 id 实现；
 * 同一来源的 contributions 声明可被后续运行时 registerView 合并补实现。
 * ``{ builtin: true }`` 仅供内置 view_*.mjs 模块使用（必须在无插件来源时）。
 */
export function registerView(desc, options = {}) {
  const opts = options && typeof options === 'object' ? options : {};
  const pluginSource = currentFrontendSource();
  const source = opts.builtin && !pluginSource
    ? 'builtin'
    : (pluginSource || 'host');
  const builtin = Boolean(opts.builtin) && !pluginSource;
  const normalized = validate(desc, pluginSource ? source : null);
  const origin = opts.origin || 'runtime';
  const existing = views.get(normalized.id) || null;
  const replace = Boolean(opts.replace);

  if (existing && !replace) {
    /* 同一插件：contributions.views 先声明数据，运行时 registerView 同 id 补实现。 */
    if (existing.origin === 'contribution' && existing.source === source && origin !== 'contribution') {
      const merged = { ...existing.desc, ...normalized };
      merged.sectionId = existing.desc.sectionId || normalized.sectionId;
      for (const [otherId, other] of views) {
        if (otherId !== normalized.id && other.desc.sectionId === merged.sectionId) {
          throw new Error(`duplicate view sectionId: ${merged.sectionId}`);
        }
      }
      const record = {
        ...existing,
        desc: merged,
        origin: 'runtime',
      };
      views.set(record.id, record);
      return makeHandle(record);
    }
    throw new Error(`duplicate view id: ${normalized.id}${sourceSuffix()}`);
  }

  for (const [otherId, other] of views) {
    if (otherId === normalized.id) continue;
    if (other.desc.sectionId === normalized.sectionId) {
      throw new Error(`duplicate view sectionId: ${normalized.sectionId}`);
    }
  }

  const record = {
    id: normalized.id,
    desc: normalized,
    source,
    builtin,
    origin,
    seq: views.size,
    replaced: replace && existing ? existing : null,
  };
  views.set(record.id, record);
  return makeHandle(record);
}

export function hasView(id) {
  return views.has(id);
}

export function getView(id) {
  const record = views.get(id);
  if (!record) throw new UnknownView(id);
  return record.desc;
}

/** 按注册顺序返回全部描述符。 */
export function registeredViews() {
  return [...views.values()].map((record) => record.desc);
}

/** 视图来源（插件 id / 'builtin' / 'host'）；未知视图返回 null。 */
export function viewSource(id) {
  const record = views.get(id);
  return record ? record.source : null;
}

/** 是否内置视图（view_*.mjs 以 builtin:true 注册）。 */
export function isBuiltinView(id) {
  const record = views.get(id);
  return Boolean(record && record.builtin);
}

/** 是否插件来源视图（既非内置也非宿主自身注册；插件来源 id = plugin_id）。 */
export function isPluginView(id) {
  const record = views.get(id);
  return Boolean(record && record.source !== 'builtin' && record.source !== 'host');
}

/** 自省：全部视图元信息（排障 / 测试用）。 */
export function registeredViewRecords() {
  return [...views.values()].map((record) => ({
    id: record.id,
    source: record.source,
    builtin: record.builtin,
    origin: record.origin,
    sectionId: record.desc.sectionId,
  }));
}

/** 树节点 kind → 视图（每个 kind 至多一个宿主视图）。
 *  b-639：一个视图可登记多个 kind 别名（``tree.kinds``）——实验记录节点的三个子项
 *  共用记录 / qPCR 视图，只是 activate 时带不同的面板键。``tree.kind`` 仍是主 kind，
 *  单 kind 视图不受影响。
 */
export function viewForTreeKind(kind) {
  return (
    registeredViews().find((desc) => {
      if (!desc.tree) return false;
      if (desc.tree.kind === kind) return true;
      return Array.isArray(desc.tree.kinds) && desc.tree.kinds.includes(kind);
    }) || null
  );
}

/** 菜单 / 命令面板动作 → 视图描述符及对应动作规格。 */
export function viewForAction(action) {
  for (const record of views.values()) {
    const spec = (record.desc.actions || []).find((item) => item.action === action);
    if (spec) return { view: record.desc, action: spec };
  }
  return null;
}

/** 状态栏中段：只有视图 id 术语的简单视图用这个生成 statusText。 */
export function statusCode(code) {
  return (ctx) => ctx.term(code, code);
}
