/* 给插件的宿主 API（b-536 / P6b；b-1088 扩到全壳注册表运行时 API；b-1092 加服务/事件）。
 *
 * 只 re-export「注册扩展点」与「只读 / 受控」入口：
 *   - 注册（既有）：registerCommand / registerContextMenuItem / registerSlot /
 *     registerRightPanelTab；
 *   - 注册（壳层运行时，b-1088）：registerView / declareSlotHost / registerMenu /
 *     registerMenuItem / registerActivityBarItem / registerLayoutControl /
 *     registerTreeProvider / registerActionHandler。每个 register* 返回可释放句柄
 *     （{ dispose / unregister }），只注销本插件条目；内置条目不可删除。
 *   - 标签页头部（b-1203）：registerHeaderItem / registerTabMenuItem（24 → 26 个导出）。
 *   - 设置 → 插件页（b-1236）：registerSettingsPanel（26 → 27 个导出）——插件注册
 *     自有设置面板，宿主在「设置 → 插件」页左侧列出、右侧渲染；manifest
 *     ``contributions`` 仍 7 键（不新增 ``contributions.settings``）。
 *   - 视图状态持久化（b-1346）：createPluginViewState（27 → 28 个导出）——在插件
 *     入口顶层创建句柄，把本插件视图状态经宿主内建路由
 *     ``GET/POST /api/plugin-view-state/<plugin_id>`` 存到 E4 状态目录（宿主托管
 *     ``view-state.json``）；不改既有 /api/ui-state 白名单。
 *   - 只读：readOnlyState（深拷贝 + 深冻结的 state 快照）；
 *   - 受控：navigate（view / experiment / plate / project，复用宿主既有流程）；
 *   - 受控请求：api（宿主现成的 JSON 信封 fetch 包装，b-596 起也给 slot ctx）；
 *   - 术语：term（labels 术语翻译）；
 *   - 服务与事件（b-1092）：registerService / getService（正式服务扩展点，内置与插件
 *     统一注册/解析；契约见 docs/插件制作指南.md）、subscribe / emit（进程内事件
 *     通知，异常隔离；**事件只作通知，状态仍以 getService 查询为准**）。
 * 渲染上下文 ctx（view / host / term / state / navigate / api）由宿主动传入
 * render/mounted，其中 ctx.host 是容器注入点——不是本模块的导出。
 *
 * b-1187（E2）新增 UI 状态 / 事件 / 刷新 hook：
 *   - getUiState()：只读 UI 状态快照（视图/标签、对话框、选区、编辑态与未保存草稿
 *     实际值、布局、窗口信息）；
 *   - subscribeUiEvents(handler)：订阅宿主 UI 事件（返回取消订阅函数）；
 *   - refreshView(viewId, {force}) / refreshCurrentView({areas, force})：宿主带 seq
 *     防乱序的公开刷新接口。
 *
 * **刻意不导出**：runAction / runCommand / handleNodeActivate / saveReagentRun
 * （会落盘的动作）、setRightPanelTab（宿主内部操作）、document、全局 fetch。
 * api 是宿主自己的 JSON 信封包装，仍受同一套信任模型约束。
 *
 * 信任模型（用户 2026-12-05 拍板）：**插件 = 完全信任**。同进程同 DOM，
 * 插件可以 `import('../shell.js')`、劫持 `window.fetch`、拿全局 `document`——
 * 本模块只做到「不主动把危险入口递过去」，**不假装防住故意行为**，也没有
 * iframe / Worker 隔离（那会与「插件能改现有视图内部」冲突）。
 * 右键菜单项、菜单 / 活动栏 / 布局 / 树贡献与视图注册同样如此：与内置同级执行，
 * 归属域（<plugin_id>. 前缀）与冲突报错是误操作防护与自省，不是安全边界。
 */

import { api as hostApi } from './app.js';
import { currentFrontendSource } from './frontend_source.mjs';
import {
  declareSlotHost as registryDeclareSlotHost,
} from './slot_registry.mjs';
import { registerView as registryRegisterView } from './view_registry.mjs';
import { registerSettingsPanel as registryRegisterSettingsPanel } from './settings_registry.mjs';

export { registerCommand } from './command_registry.mjs';
export { registerContextMenuItem } from './context_menu_registry.mjs';
export { registerRightPanelTab, registerSlot } from './slot_registry.mjs';
export {
  registerHeaderItem,
  registerMenu,
  registerMenuItem,
  registerTabMenuItem,
  registerActivityBarItem,
  registerLayoutControl,
  registerTreeProvider,
  registerActionHandler,
} from './workbench_registry.mjs';
export { term } from './app.js';
export { api } from './app.js';
export { navigate, readOnlyState } from './slot_host.mjs';
export { getService, registerService } from './services.mjs';
export { emit, subscribe } from './events.mjs';
export {
  getUiState,
  subscribeUiEvents,
  refreshView,
  refreshCurrentView,
} from './ui_host.mjs';

/**
 * 声明插件自有挂载点（b-1088）。归属域校验在 slot_registry.mjs 执行：
 *   - 只能在插件前端入口顶层（加载期间）调用；来源插件 id 由加载器上下文给出；
 *   - id 必须以 ``<plugin_id>.`` 开头；
 *   - selector 必须是单个 id 选择器，且落在自有视图（host.view 为本插件视图）
 *     或 ``<plugin_id>.`` / ``<plugin_id>-`` 前缀节点内。
 * 返回可释放句柄；插件挂载点 dispose 后卸载，内置挂载点不可删除。
 */
export function declareSlotHost(host, options = {}) {
  const source = currentFrontendSource();
  if (!source) {
    throw new Error('declareSlotHost 只能在插件前端加载期间（入口顶层）调用');
  }
  return registryDeclareSlotHost(host, {
    replace: Boolean(options && options.replace),
    builtin: false,
  });
}

/**
 * 注册插件视图（b-1088 attempt-4）：plugin_api 面**始终**按插件视图处理——来源缺失
 * （加载期之外的异步续段 / 回调）一律拒绝，不回落成宿主视图、不绕过 view_registry
 * 的插件命名空间与宿主内置 DOM 校验。
 */
export function registerView(desc, options = {}) {
  const source = currentFrontendSource();
  if (!source) {
    throw new Error(
      'registerView 只能在插件前端加载期间（入口顶层，或有插件来源绑定的同步回调）调用：'
      + '无法确认来源插件，拒绝注册为宿主视图',
    );
  }
  return registryRegisterView(desc, options);
}

/**
 * 注册插件设置面板（b-1236）：在「设置 → 插件」页左侧列出（按 order 升序）、
 * 右侧由选中面板自渲染。plugin_api 面**始终**按插件来源处理——来源缺失
 * （加载期之外的异步续段 / 回调）一律拒绝；命名空间（``<plugin_id>.`` /
 * ``<plugin_id>-``）、宿主内置 DOM id 保护与跨插件覆盖限制在 settings_registry.mjs
 * 执行。描述符：``{ id, title?, titleCode?, order?, render(ctx), mounted?(el, ctx), cleanup?(ctx) }``。
 */
export function registerSettingsPanel(desc, options = {}) {
  const source = currentFrontendSource();
  if (!source) {
    throw new Error(
      'registerSettingsPanel 只能在插件前端加载期间（入口顶层，或有插件来源绑定的同步回调）调用：'
      + '无法确认来源插件，拒绝注册设置面板',
    );
  }
  return registryRegisterSettingsPanel(desc, options);
}

/**
 * 创建插件视图状态句柄（b-1346）。只能在插件前端入口顶层（加载期间）调用：
 * ``currentFrontendSource()`` 缺失直接抛错；``pluginId`` 在调用时由加载器上下文
 * 捕获进闭包，之后加载器清空来源（plugin_frontends.mjs 的 finally），异步回调里
 * 句柄仍只绑定本插件 id，不会误写其它插件，也不把 pluginId 暴露成可覆盖参数。
 *
 * 返回 ``{ pluginId, async get(), async save(state) }``：
 *   - ``get()`` → GET ``/api/plugin-view-state/<pluginId>``，返回信封 data
 *     （``{schemaVersion, pluginId, updatedAt, state}``；缺失 / 损坏时 state 为 null）；
 *   - ``save(state)`` → POST 同 URL（``Content-Type: application/json``，body
 *     ``{schemaVersion: 1, state}``），返回 data
 *     （``{pluginId, schemaVersion, updatedAt, bytes}``）。
 * 宿主校验：state 必须是普通 JSON 对象、compact UTF-8 ≤ 32768 字节、嵌套 ≤16 层；
 * 多窗口按后写覆盖（last-write-wins），以响应 updatedAt 为准。
 */
export function createPluginViewState() {
  const pluginId = currentFrontendSource();
  if (!pluginId) {
    throw new Error(
      'createPluginViewState 只能在插件前端加载期间（入口顶层，或有插件来源绑定的同步回调）调用：'
      + '无法确认来源插件，拒绝创建视图状态句柄',
    );
  }
  const url = `/api/plugin-view-state/${encodeURIComponent(pluginId)}`;
  return {
    pluginId,
    async get() {
      const body = await hostApi(url);
      return body && body.data;
    },
    async save(state) {
      const body = await hostApi(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ schemaVersion: 1, state }),
      });
      return body && body.data;
    },
  };
}
