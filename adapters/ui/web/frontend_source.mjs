/* 前端注册来源（b-603 阶段 2c）。
 *
 * 前端 slot / command / context_menu 是「并存」型，不参与后端的二选一选择；
 * 但**同 id 重复注册是真错误**，错误信息要说清是哪个插件的 id 撞了。plugin_frontends
 * 在动态 import 某个插件模块前后设置 / 清除本上下文，注册表在抛重名错误时带上它。
 *
 * 只有一个模块级变量：加载器顺序 await 每个插件，不存在并发 import，后导入覆盖前值
 * 是可接受的（真正需要并行时应换成 AsyncLocalStorage 式上下文，这里不做）。
 */
import { term, msg } from './app.js';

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

/** 重名错误的来源后缀：有插件 id 就写进去，没有就是空串。 */
export function sourceSuffix() {
  return current ? msg('frontend_source.l27_0', { current: current }) : '';
}
