/* 前端注册来源（b-603 阶段 2c）。
 *
 * 前端 slot / command / context_menu 是「并存」型，不参与后端的二选一选择；
 * 但**同 id 重复注册是真错误**，错误信息要说清是哪个插件的 id 撞了。plugin_frontends
 * 在动态 import 某个插件模块前后设置 / 清除本上下文，注册表在抛重名错误时带上它。
 *
 * 只有一个模块级变量：加载器顺序 await 每个插件，不存在并发 import，后导入覆盖前值
 * 是可接受的（真正需要并行时应换成 AsyncLocalStorage 式上下文，这里不做）。
 */
let current = null;

export function setFrontendSource(pluginId) {
  current = typeof pluginId === 'string' && pluginId ? pluginId : null;
}

export function clearFrontendSource() {
  current = null;
}

export function currentFrontendSource() {
  return current;
}

/**
 * b-1092 attempt-2：在插件来源上下文里同步执行 fn（宿主调用插件回调 / 视图 render
 * / 动作 handler 时套上），结束后还原之前来源。
 *
 * 只覆盖**同步段**：fn 返回 Promise 后，await 之后的续段不再带来源；需要跨异步的
 * 插件回调请优先用 ctx.events / ctx.services（按插件绑定的上下文）或显式
 * `{ source: '<plugin_id>' }`，宿主不假装 AsyncLocalStorage。
 */
export function withFrontendSource(pluginId, fn) {
  const id = typeof pluginId === 'string' && pluginId ? pluginId : null;
  if (!id || id === 'builtin' || id === 'host' || typeof fn !== 'function') {
    return fn();
  }
  const previous = current;
  current = id;
  try {
    return fn();
  } finally {
    current = previous;
  }
}

/** 显式来源的报错后缀（供 `{ source }` 选项与当前来源两种入口共用）。 */
export function sourceSuffixFor(source) {
  return source && source !== 'builtin' ? `（来源插件 ${source}）` : '';
}

/** 重名错误的来源后缀：有插件 id 就写进去，没有就是空串。
 *  b-1088：本模块不再 import app.js（view_registry / workbench_registry 依赖它，
 *  经 app → views → views_all → view_* → view_registry 会形成 TDZ 循环）。
 *  文案与 messages.json 的 frontend_source.l27_0 保持逐字一致（测试核对）。 */
export function sourceSuffix() {
  return current ? `（来源插件 ${current}）` : '';
}
