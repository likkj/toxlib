/* slot 宿主渲染器（b-526 / P5c）。
 *
 * 宿主与插件内容的分离沿用 renderRightTerms 的形状：宿主拥有挂载点，插件只提供
 * 「位置 + 渲染函数」。本文件负责把注册的 slot 画进宿主，并保证：
 *   - static 挂载点：区域挂上去就不会被清（宿主节点本身不在任何 render 的 innerHTML 清空范围）；
 *   - refill 挂载点：宿主每次 render 会 innerHTML='' 重建目标，MutationObserver 在目标被清空后
 *     把宿主自有的 slot 区域重新挂回——保留插件已经画出的 DOM（不重跑 render，避免丢失交互态）。
 *
 * 插件 API 与「为测试导出的内部符号」分开：
 *   - 给插件：registerSlot / registerRightPanelTab（slot_registry.mjs）、term / navigate /
 *     readOnlyState / api（本文件导出）、ctx（render 参数）。api 是受控的 JSON 信封
 *     fetch 包装（app.js 的 api），b-596 起也进 ctx。
 *   - 不给插件：document、全局 fetch、shell.tabs / uiState、runAction / runCommand /
 *     handleNodeActivate、state 的导航身份 / 手势 / 回调字段（见 readOnlyState 白名单）。
 */

import { GLOSSARY_CODES, api, state, term, msg } from './app.js';
import { declareSlotHost, parseSingleIdSelector, registeredSlotHosts, slotHostIsBuiltin, slotsFor, slotSource } from './slot_registry.mjs';
import { isHostBuiltinDomId } from './host_builtin_dom_ids.mjs';
import { getViewContext } from './view_context.mjs';
import { serviceContext, serviceContextFor } from './services.mjs';
import { eventContext, eventContextFor } from './events.mjs';
import { withFrontendSource } from './frontend_source.mjs';

/* ---------------- 宿主声明的挂载点 ---------------- */

declareSlotHost({
  id: 'overview.summary',
  kind: 'refill',
  view: 'overview',
  selector: '#overview-summary',
});
declareSlotHost({
  id: 'overview.content',
  kind: 'static',
  view: 'overview',
  selector: '#overview-content',
});
declareSlotHost({
  id: 'project.summary',
  kind: 'refill',
  view: 'project',
  /* b-775：5A（b-759）把项目页改成可编辑表单 #project-form，旧的 #project-summary
   * 已不存在——挂载点跟着改，否则插件照文档挂这个槽会挂不上。 */
  selector: '#project-form',
});
declareSlotHost({
  id: 'reagents.table',
  kind: 'refill',
  view: 'reagents',
  selector: '#reagents-body',
});
declareSlotHost({
  id: 'analysis.content',
  kind: 'static',
  view: 'analysis',
  /* b-611：清单从主区搬进右栏「本页信息」。挂载点仍由宿主声明、插件照旧注册，
   * 只换目标节点；shell.js 只在分析视图下显示它，且插件缺席时用宿主清单兜底。 */
  selector: '#right-info-plugin',
});
declareSlotHost({
  /* b-615：分析页的「插件操作」区域。宿主任意不认具体外部工具；插件缺席时
   * 用 empty 文案显示中文空态（不是报错，也不是空白）。 */
  id: 'analysis.actions',
  kind: 'static',
  view: 'analysis',
  selector: '#analysis-plugin-actions',
  empty: 'slot_host.l64_0',
});
declareSlotHost({
  /* b-1376：分析结果页顶部的中性插件动作区。宿主不预设具体工具，只提供挂载点与
   * 结果页只读上下文（context()），按钮 / 文案 / 构建全部由插件自己决定。 */
  id: 'analysis.result.actions',
  kind: 'static',
  view: 'analysis-result',
  selector: '#analysis-result-plugin-actions',
});

/* b-1203：标签页头部静态挂载点（自由 HTML 逃生口）。#tab-header-path /
 * #tab-header-mode 插件缺席时 :empty 隐藏，不显示死 UI 文案；#tab-header-start /
 * #tab-header-end 由 renderTabHeader 渲染注册表条目并保留 .slot-region 不动。 */
declareSlotHost({
  id: 'header.start',
  kind: 'static',
  selector: '#tab-header-start',
});
declareSlotHost({
  id: 'header.path',
  kind: 'static',
  selector: '#tab-header-path',
});
declareSlotHost({
  id: 'header.mode',
  kind: 'static',
  selector: '#tab-header-mode',
});
declareSlotHost({
  id: 'header.end',
  kind: 'static',
  selector: '#tab-header-end',
});
/* b-1512：状态栏最右下角的内置挂载点（仿 Windows 通知中心）：region 追加在
 * .status-right 之后；通知铃铛与右下角弹层由插件自渲染。 */
declareSlotHost({
  id: 'statusbar.end',
  kind: 'static',
  selector: '#status-bar',
});

/* ---------------- 只读 projection ---------------- */

/** b-521 Q5-e 的前两类：数据镜像 + 视图瞬态。第三类（写坏不变量）与第四类（11 个回调）不列。 */
const READ_STATE_FIELDS = [
  'exps',
  'plates',
  'labels',
  'runs',
  'referenceDocs',
  'entityItems',
  'experimentTypes',
  'reagentDesign',
  'reagentPlan',
  'reagentPlanInputs',
  'runPlan',
  'showArchived',
  'qpcrPrimerVolume',
];

/**
 * 插件可读的 state 快照：**深拷贝 + 深冻结**（b-528）。
 *
 * 只覆盖数据镜像与视图瞬态，不含 project / exp / plate、选区手势、on* 回调。
 * 早期版本是浅拷贝，嵌套数组 / 对象仍是宿主 state 的活引用——插件改一下就把宿主
 * 改坏了。现在每个字段先结构化克隆（structuredClone），再逐层 Object.freeze；
 * 插件拿到的是独立、只读的副本，改它既改不到宿主，也会在严格模式下抛错。
 * 数据都是 JSON 形态（API 响应 / 计算产物），可安全克隆；含函数 / DOM 的非数据字段
 * 本就不在白名单里。
 */
function cloneValue(value) {
  if (typeof structuredClone === 'function') {
    try {
      return structuredClone(value);
    } catch (_) {
      /* 非克隆值（函数 / DOM）走下面的手动分支，保持引用但不冻结。 */
    }
  }
  if (Array.isArray(value)) return value.map(cloneValue);
  if (value && typeof value === 'object') {
    const copy = {};
    for (const key of Object.keys(value)) copy[key] = cloneValue(value[key]);
    return copy;
  }
  return value;
}

function deepFreeze(value) {
  if (value && typeof value === 'object') {
    Object.values(value).forEach(deepFreeze);
    Object.freeze(value);
  }
  return value;
}

export function readOnlyState() {
  const snapshot = {};
  for (const key of READ_STATE_FIELDS) snapshot[key] = cloneValue(state[key]);
  snapshot.GLOSSARY_CODES = cloneValue(GLOSSARY_CODES);
  return deepFreeze(snapshot);
}

/* ---------------- 受控导航 ---------------- */

let viewSetter = null;
let experimentSetter = null;
let plateSetter = null;
let projectPicker = null;

/**
 * 插件可用的受控导航。宿主在 shell.js 里注入真实实现：
 *   experiment → selectExperiment + loadPlates（清实验相关缓存、刷新树与右栏）
 *   plate      → openBoard（切实验 + 板 + 打开板视图，复用宿主整套流程）
 *   view       → activateView（唯一公开的视图导航入口）
 *   project    → 打开宿主的「打开文件夹」对话框，由用户选路径（不给插件任意路径打开能力）
 * 插件拿不到 project / exp / plate 的直接写入权。
 */
export const navigate = Object.freeze({
  view(viewId, options) {
    if (viewSetter) return viewSetter(viewId, options);
    return undefined;
  },
  experiment(expId) {
    if (experimentSetter) return experimentSetter(expId);
    return undefined;
  },
  plate(expId, plateId) {
    if (plateSetter) return plateSetter(expId, plateId);
    return undefined;
  },
  project() {
    if (projectPicker) return projectPicker();
    return undefined;
  },
});

let configured = false;

/** 宿主专用：注入真实导航实现。只接受第一次配置，插件无法在宿主就位后重定向导航。 */
export function configureSlotHost(setters) {
  if (configured) return;
  const source = setters || {};
  if (typeof source.view === 'function') viewSetter = source.view;
  if (typeof source.experiment === 'function') experimentSetter = source.experiment;
  if (typeof source.plate === 'function') plateSetter = source.plate;
  if (typeof source.project === 'function') projectPicker = source.project;
  configured = true;
}

/* ---------------- slot 渲染 ---------------- */

const regions = new Map(); // hostId → 宿主自有的 slot 区域元素
const observers = new Map(); // hostId → MutationObserver

function slotContext(host, el, source = '') {
  const plugin = source && source !== 'builtin' && source !== 'host' ? source : '';
  return Object.freeze({
    view: host.view || null,
    host: el,
    term,
    state: readOnlyState(),
    navigate,
    /* 受控 api：只给宿主现成的 JSON 信封 fetch 包装（app.js 的 api），
       不给 document / 全局 fetch / runAction。（b-596） */
    api,
    /* b-615：宿主视图发布的只读上下文快照（如当前选区 / 表型 / 指标）。
       没有发布时返回 null；插件据此决定按钮是否可用。 */
    context: () => getViewContext(host.view),
    /* b-1092：正式服务读取 / 注册与事件通知（事件仅通知，状态以服务查询为准）。
       b-1092 attempt-2：插件 slot 的 ctx 按插件 id 绑定来源（运行期 / 异步段一致）。 */
    services: plugin ? serviceContextFor(plugin) : serviceContext,
    events: plugin ? eventContextFor(plugin) : eventContext,
  });
}

function createBox(slot, host) {
  const box = document.createElement('div');
  box.className = 'slot';
  box.dataset.slotId = slot.id;
  const source = slotSource(slot);
  const ctx = slotContext(host, box, source);
  const html = typeof slot.render === 'function'
    ? withFrontendSource(source, () => slot.render(ctx))
    : '';
  box.innerHTML = html == null ? '' : String(html);
  if (typeof slot.mounted === 'function') {
    withFrontendSource(source, () => slot.mounted(box, ctx));
  }
  /* 记录画这个盒子时用的描述符对象：registerSlot(..., {replace:true}) 会换一个新的
   * 描述符对象，据此识别「同 id 换了实现」，重建盒子而不是留着旧 DOM（b-537 ③）。 */
  box.__slot = slot;
  return box;
}

function ensureBoxes(host, region) {
  const all = slotsFor(host.id);
  const wanted = new Set(all.map((slot) => slot.id));
  Array.from(region.children || []).forEach((box) => {
    if (!wanted.has(box.dataset.slotId)) region.removeChild(box);
  });
  all.forEach((slot, index) => {
    let box =
      Array.from(region.children).find((item) => item.dataset.slotId === slot.id) || null;
    if (box && box.__slot !== slot) {
      region.removeChild(box);
      box = null;
    }
    if (!box) box = createBox(slot, host);
    const anchor = region.children[index] || null;
    if (anchor !== box) region.insertBefore(box, anchor);
  });
}

/** refill 挂载点：目标被清空后把宿主自有的区域挂回去（DOM 原样保留）。 */
function watchRefill(host, target, region) {
  if (observers.has(host.id) || typeof MutationObserver === 'undefined') return;
  const observer = new MutationObserver(() => {
    if (region.parentNode !== target) target.appendChild(region);
  });
  observer.observe(target, { childList: true });
  observers.set(host.id, observer);
}

function mountHost(host) {
  /* b-1088 attempt-4 / b-1102：插件声明的挂载点不得把内容挂进宿主内置 DOM——
   * 与 declareSlotHost 共用同一严格单 id 解析（拒绝 #id[attr] / #id.class 等复合 /
   * 组合选择器）与宿主内置 id 基线（含运行时模板动态 id），即使绕过注册校验。 */
  if (!slotHostIsBuiltin(host.id)) {
    const targetId = parseSingleIdSelector(host.selector);
    if (!targetId) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn(`[slot] 挂载点 ${host.id} 的 selector ${host.selector} 不是严格单个 id 选择器 #<id>，拒绝挂载插件内容`);
      }
      return null;
    }
    if (isHostBuiltinDomId(targetId)) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn(`[slot] 挂载点 ${host.id} 指向宿主内置 DOM ${host.selector}，拒绝向宿主元素挂载插件内容`);
      }
      return null;
    }
  }
  const target = document.querySelector(host.selector);
  if (!target) return null;
  const all = slotsFor(host.id);
  /* b-615：声明了 empty 的挂载点在插件缺席时也要出现，显示中文空态。 */
  if (!all.length && !host.empty) return null;
  let region = regions.get(host.id);
  if (!region) {
    region = document.createElement('div');
    region.className = 'slot-region';
    region.dataset.slotHost = host.id;
    regions.set(host.id, region);
  }
  if (!all.length) {
    region.innerHTML = `<p class="muted slot-empty">${msg(host.empty)}</p>`;
    region.dataset.slotEmpty = '1';
  } else {
    if (region.dataset.slotEmpty === '1') {
      region.innerHTML = '';
      delete region.dataset.slotEmpty;
    }
    ensureBoxes(host, region);
  }
  if (region.parentNode !== target) target.appendChild(region);
  if (host.kind === 'refill') watchRefill(host, target, region);
  return region;
}

/** 挂载所有已声明且有 slot 的挂载点（boot 与 slot 注册后调用）。 */
export function mountSlotHosts() {
  if (typeof document === 'undefined') return;
  for (const host of registeredSlotHosts()) mountHost(host);
}
