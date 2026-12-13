/* 视图上下文发布器（b-615，通用机制）。
 *
 * 宿主视图在数据 / 选区变化时发布一份快照，插件经 slot ctx 的 ``context()`` 读到。
 * 本模块不认识任何视图语义：key 由宿主视图自己定，值是纯数据快照。
 *
 * 为什么不让插件读 DOM：选区、表型、指标是宿主状态，DOM 只是它的投影；读 DOM
 * 会把插件绑死在当前布局上。这里只提供一份只读快照，插件不能用它改宿主状态。
 */

const contexts = new Map();

export function setViewContext(view, value) {
  contexts.set(String(view), value == null ? null : value);
}

export function getViewContext(view) {
  return contexts.get(String(view)) || null;
}
