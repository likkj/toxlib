/* 前端视图注册表（b-522 / P5a；b-528 收敛两处缺项）。
 *
 * 形状与后端九套注册表一致：显式 Map、registerView / registeredViews / getView /
 * UnknownView，重复 id 抛错。每个视图一个自注册模块（view_<id>.mjs），import 即登记。
 * 本文件保持纯数据 / 纯函数，不碰 DOM，可被 node 直接 import。
 *
 * 描述符**只描述视图本身**。两项与菜单 / 标签有关的事实**刻意不在描述符里**（b-528，
 * 与 P5a 的注册行为一致；由 tests/ui/view_registry_check.mjs 静态守护）：
 *   - 菜单启用上下文是 DOM 元素上的 ``data-context``（index.html 与工具条共享，
 *     ``applyMenuContext`` 读它），不是视图属性——同一视图可能对应多条菜单项，
 *     也有大量菜单项不对应任何视图（新建项目 / 改名的禁用以项目 / 选中态为准）。
 *   - 标签身份是 ``openTab`` 的 ``key`` 选项（``chooseTab`` 用它去重），不是视图属性。
 */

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

/** 注册一个视图描述符。必填字段：id / sectionId / titleCode。
 * 同一 id 重复注册抛错。**没有 replace**：view 在 core/plugins/catalog.py 里是
 * host_ui——视图 section 写死在 index.html，插件只能往挂载点画，不能注册 / 替换
 * 顶层视图（用户 2026-12-05 拍板，b-536）。
 */
export function registerView(desc) {
  if (!desc || typeof desc !== 'object') throw new Error('view descriptor 必须是对象');
  assertString(desc, 'id');
  assertString(desc, 'sectionId');
  assertString(desc, 'titleCode');
  if (views.has(desc.id)) throw new Error(`duplicate view id: ${desc.id}`);
  for (const other of views.values()) {
    if (other.sectionId === desc.sectionId) {
      throw new Error(`duplicate view sectionId: ${desc.sectionId}`);
    }
  }
  views.set(desc.id, desc);
  return desc;
}

export function hasView(id) {
  return views.has(id);
}

export function getView(id) {
  const desc = views.get(id);
  if (!desc) throw new UnknownView(id);
  return desc;
}

/** 按注册顺序返回全部描述符。 */
export function registeredViews() {
  return [...views.values()];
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
  for (const desc of views.values()) {
    const spec = (desc.actions || []).find((item) => item.action === action);
    if (spec) return { view: desc, action: spec };
  }
  return null;
}

/** 状态栏中段：只有视图 id 术语的简单视图用这个生成 statusText。 */
export function statusCode(code) {
  return (ctx) => ctx.term(code, code);
}
