/* manifest ``contributions`` 的前端消费（b-1088 / 插件化批次 2）。
 *
 * plugin_frontends.mjs 对每个「已启用且 manifest 合法」的插件记录调用本模块：
 *   - menus / menuItems / activityBar / layoutControls / tree → workbench_registry 同名
 *     注册表（source=plugin_id，origin='contribution'，不带 replace —— 与内置同 id
 *     冲突会抛错并由这里记为 console.warn 后跳过，不覆盖内置）；显式覆盖内置需插件
 *     入口运行时调用 register*(..., { replace: true })。
 *   - views → view_registry（origin='contribution'）：随后插件入口若运行时
 *     registerView 同 id，会被 view_registry 合并补实现（render / onShow 等）。
 *   - commands 已由服务端合并进 /api/commands 与 /api/command-meta（b-1085），
 *     这里不重复注册；入口模块用 registerActionHandler 为命令的 action 提供 handler。
 *
 * 失败隔离：单条贡献非法 / 冲突只跳过该条并 console.warn，不阻断其它条目与壳层；
 * 未启用 / manifest_error 的插件由加载器直接跳过，不调用本模块。
 */

import { clearFrontendSource, currentFrontendSource, setFrontendSource } from './frontend_source.mjs';
import {
  registerActivityBarItem,
  registerLayoutControl,
  registerMenu,
  registerMenuItem,
  registerTreeNode,
  runWorkbenchBatch,
} from './workbench_registry.mjs';
import { registerView } from './view_registry.mjs';

function warn(pluginId, what, error) {
  const message = error && error.message ? error.message : String(error);
  if (typeof console !== 'undefined' && console.warn) {
    console.warn(`[plugin] ${pluginId} contributions.${what} 已跳过：${message}`);
  }
}

function listOf(contributions, key) {
  const value = contributions && contributions[key];
  return Array.isArray(value) ? value : [];
}

function normalizeViewTree(item) {
  if (!item || typeof item !== 'object') return item;
  if (item.tree === true) return { ...item, tree: { kind: item.id } };
  if (item.tree === false || item.tree == null) {
    const copy = { ...item };
    delete copy.tree;
    return copy;
  }
  if (typeof item.tree === 'object') {
    const tree = { ...item.tree };
    if (tree.kind && !Array.isArray(tree.kinds)) delete tree.kinds;
    return { ...item, tree };
  }
  return item;
}

/**
 * 应用单个插件记录的 contributions。要求 record.contributions 为对象（服务端
 * manifest 合法时固定 7 键数组；非法时为 {}，但加载器不会对 manifest_error 调用）。
 * 返回 { applied, skipped } 计数，便于自省 / 测试。
 */
export function applyPluginContributions(record) {
  const pluginId = record && record.plugin_id ? String(record.plugin_id) : '';
  const result = { applied: 0, skipped: 0 };
  const contributions = record && record.contributions;
  if (!pluginId || !contributions || typeof contributions !== 'object') return result;

  const previous = currentFrontendSource();
  if (previous !== pluginId) setFrontendSource(pluginId);
  try {
    const withPlugin = (item) => ({ ...item, pluginId });
    runWorkbenchBatch(() => {
      const applyEach = (what, items, fn) => {
        items.forEach((item) => {
          if (!item || typeof item !== 'object') {
            result.skipped += 1;
            warn(pluginId, what, '条目不是对象');
            return;
          }
          try {
            fn(withPlugin(item));
            result.applied += 1;
          } catch (error) {
            result.skipped += 1;
            warn(pluginId, what, error);
          }
        });
      };
      applyEach('menus', listOf(contributions, 'menus'), (item) =>
        registerMenu(item, { origin: 'contribution' }),
      );
      applyEach('menuItems', listOf(contributions, 'menuItems'), (item) =>
        registerMenuItem(item, { origin: 'contribution' }),
      );
      applyEach('activityBar', listOf(contributions, 'activityBar'), (item) =>
        registerActivityBarItem(item, { origin: 'contribution' }),
      );
      applyEach('layoutControls', listOf(contributions, 'layoutControls'), (item) =>
        registerLayoutControl(item, { origin: 'contribution' }),
      );
      applyEach('views', listOf(contributions, 'views'), (item) =>
        registerView(normalizeViewTree(withPlugin(item)), { origin: 'contribution' }),
      );
      applyEach('tree', listOf(contributions, 'tree'), (item) => {
        const desc = { ...item };
        if (desc.label_code && !desc.labelCode) desc.labelCode = desc.label_code;
        registerTreeNode(desc, { origin: 'contribution' });
      });
    });
  } finally {
    if (previous !== pluginId) {
      if (previous) setFrontendSource(previous);
      else clearFrontendSource();
    }
  }
  return result;
}
