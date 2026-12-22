/* 运行期插件前端加载器（b-536 / P6b）。
 *
 * boot 里读 ``/api/plugins``，对「已启用 + manifest 通过 + 有前端入口」的插件动态
 * ``import()`` 其模块；模块通过 plugin_api.mjs 注册 slot / 右栏页签 / 命令。
 *
 * 失败隔离（硬要求）：browser_check 的 ``static_problems``（静态资源必须 200）与
 * ``errors``（无 console.error / 未捕获异常）是**全局聚合断言**，一个插件的坏模块
 * 不能让整页验收挂掉。因此：
 *   1. **请求前确认目标存在**：是否可加载由服务端 ``frontend_url`` 决定，只有文件
 *      真实存在时才非空——加载器对缺失入口根本不发请求，不产生 404；
 *   2. import 抛异常自己 catch，记成插件级错误（``pluginLoadErrors()``），用
 *      console.warn（不是 error）输出，不影响宿主与其它插件。
 *
 * 顺序语义：内置注册发生在 boot 之前；运行期插件在 syncRightPanelTabs /
 * mountSlotHosts 之前或之后注册都生效（slot_registry 的 listener 会补 DOM）。
 *
 * 信任模型：插件 = 完全信任（同进程同 DOM），这里只做失败隔离，不做沙箱。
 */
import { api as hostApi, term, msg } from './app.js';
import { clearFrontendSource, setFrontendSource } from './frontend_source.mjs';
import { applyPluginContributions } from './plugin_contributions.mjs';
import { rememberPluginRecords } from './plugin_manager.mjs';

const loadErrors = [];

/** 单个插件 import 的默认超时：顶层 await 卡住时不能把整个壳的启动一直拖住。 */
export const DEFAULT_IMPORT_TIMEOUT_MS = 5000;

function withTimeout(promise, ms) {
  if (!ms || ms <= 0) return promise;
  let timer = null;
  const timeout = new Promise((_resolve, reject) => {
    timer = setTimeout(
      () => reject(new Error(msg('plugin_frontends.l32_0', { ms: ms }))),
      ms,
    );
  });
  return Promise.race([promise, timeout]).finally(() => {
    if (timer !== null) clearTimeout(timer);
  });
}

function remember(record, error) {
  const pluginId = (record && record.plugin_id) || '(unknown)';
  const message = error && error.message ? error.message : String(error);
  loadErrors.push({ plugin_id: pluginId, phase: 'frontend', message });
  /* console.warn 而非 error：errors() 只把 error/assert 当失败，坏插件不该拖垮整页。 */
  if (typeof console !== 'undefined' && typeof console.warn === 'function') {
    console.warn(`[plugin] ${pluginId} 前端加载失败：${message}`);
  }
}

/** 本次会话已记录的插件前端加载错误（排障 / 后续设置页用）。 */
export function pluginLoadErrors() {
  return loadErrors.slice();
}

/**
 * 加载全部启用的插件前端。``options`` 只为测试注入：``api``（默认 app.api）与
 * ``importModule``（默认全局动态 import）。返回 ``{loaded, failed, skipped}``。
 */
export async function loadPluginFrontends(options = {}) {
  const call = typeof options.api === 'function' ? options.api : hostApi;
  const importer =
    typeof options.importModule === 'function' ? options.importModule : (url) => import(url);
  const timeoutMs =
    options.importTimeoutMs == null
      ? DEFAULT_IMPORT_TIMEOUT_MS
      : options.importTimeoutMs;
  const result = { loaded: [], failed: [], skipped: [] };

  let body;
  try {
    body = await call('/api/plugins');
  } catch (error) {
    /* 列表本身拉不到：宿主导航照常，不把插件机制变成启动硬依赖。 */
    remember({ plugin_id: '/api/plugins' }, error);
    return result;
  }

  const records = (body && body.data && body.data.plugins) || [];
  /* b-1289：设置页左栏插件分组 / 启用隐藏复用本次快照，不另发请求。 */
  rememberPluginRecords(records);
  for (const record of records) {
    const pluginId = record.plugin_id;
    const url = record.frontend_url;
    /* 未启用 / manifest 非法：贡献与前端入口都不加载（b-1088）。 */
    if (!record.enabled || record.manifest_error) {
      result.skipped.push(pluginId);
      continue;
    }
    /* b-1088：先消费声明式 contributions（菜单 / 菜单项 / 活动栏 / 布局 / 视图 /
       树），再导入前端入口；入口顶层的运行时 register* 可补实现 / replace。
       纯 contributions、没有前端入口的插件也会生效。 */
    try {
      setFrontendSource(pluginId);
      applyPluginContributions(record);
    } catch (error) {
      remember(record, error);
    } finally {
      clearFrontendSource();
    }
    if (!url) {
      result.skipped.push(pluginId);
      continue;
    }
    try {
      setFrontendSource(pluginId);
      await withTimeout(importer(url), timeoutMs, pluginId);
      result.loaded.push(pluginId);
    } catch (error) {
      result.failed.push(pluginId);
      remember(record, error);
    } finally {
      clearFrontendSource();
    }
  }
  return result;
}
