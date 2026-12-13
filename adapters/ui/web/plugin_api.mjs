/* 给插件的宿主 API（b-536 / P6b）。
 *
 * 只 re-export「注册扩展点」与「只读 / 受控」入口：
 *   - 注册：registerCommand / registerContextMenuItem / registerSlot /
 *     registerRightPanelTab（manifest 的 provides.registry 可以是任何
 *     extension_point，含 context_menu；view / declareSlotHost 是 host_ui，
 *     插件不能注册或替换）；
 *   - 只读：readOnlyState（深拷贝 + 深冻结的 state 快照）；
 *   - 受控：navigate（view / experiment / plate / project，复用宿主既有流程）；
 *   - 受控请求：api（宿主现成的 JSON 信封 fetch 包装，b-596 起也给 slot ctx）；
 *   - 术语：term（labels 术语翻译）。
 * 渲染上下文 ctx（view / host / term / state / navigate / api）由宿主动传入
 * render/mounted，其中 ctx.host 是容器注入点——不是本模块的导出。
 *
 * **刻意不导出**：runAction / runCommand / handleNodeActivate / saveReagentRun
 * （会落盘的动作）、setRightPanelTab（宿主内部操作）、registerView / declareSlotHost
 * （host_ui）、document、全局 fetch。api 是宿主自己的 JSON 信封包装，仍受同一套
 * 信任模型约束。
 *
 * 信任模型（用户 2026-12-05 拍板）：**插件 = 完全信任**。同进程同 DOM，
 * 插件可以 `import('../shell.js')`、劫持 `window.fetch`、拿全局 `document`——
 * 本模块只做到「不主动把危险入口递过去」，**不假装防住故意行为**，也没有
 * iframe / Worker 隔离（那会与「插件能改现有视图内部」冲突）。
 * 右键菜单项同样如此：`registerContextMenuItem` 的 run 在内核里与内置菜单项同级执行，
 * 插件能让它触发的动作与宿主自己能触发的一样多。
 */

export { registerCommand } from './command_registry.mjs';
export { registerContextMenuItem } from './context_menu_registry.mjs';
export { registerRightPanelTab, registerSlot } from './slot_registry.mjs';
export { term } from './app.js';
export { api } from './app.js';
export { navigate, readOnlyState } from './slot_host.mjs';
