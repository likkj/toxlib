/* toxlib 工作台外壳（b-379）：标题栏 / 活动栏 / 资源管理器 / 多标签编辑器 /
 * 底部问题与输出面板 / 状态栏 / 欢迎视图与最近项目。
 * 只负责导航与挂载；板编辑器的 DOM、手势、渲染都在 app.js 与 selection.mjs。 */

import * as app from './app.js';
import { iconSvg, hasIcon } from './icons.mjs';
import { term } from './app.js';
import * as settingsPanel from './settings.js';
import { downloadPluginGuide } from './plugin_guide.mjs';
import { openFeedbackDialog } from './feedback.js';
import * as solutionView from './solution.js';
import * as exposureView from './exposure.js';
import * as acuteView from './acute.js';
import * as qpcrView from './qpcr.js';
import * as rnaView from './rna.js';
import {
  renderRecordsView,
  hasRecordsDraft,
  recordTabHasDraft,
  recordTabCanSave,
  discardRecordTabDraft,
  saveRecordTab,
  refreshRecordsList,
  openRecordTab,
} from './records.js';
import { planTabClose, createTabCloseGuard, dirtyCloseTargets } from './tab_close_guard.mjs';
import {
  emitUiEvent,
  getUiState,
  installUiHostObservers,
  registerUiStateProvider,
  registerViewRefresher,
} from './ui_host.mjs';
import {
  hasAnalysisDraft,
  clearAnalysisResultStore,
  refreshAnalysisHistory,
  refreshAnalysisRecords,
  renderAnalysisResult,
  openAnalysisResultById as openAnalysisResultByIdImpl,
} from './analysis.js';
import {
  createWorkbenchOpenBridge,
  readWorkbenchToken,
} from './workbench_open.mjs';
import { fillUnitOptions, mountUnitField } from './unit_field.js';
import {
  buildForest,
  filterTree,
  renderTree,
  defaultExpanded,
  treePrefix,
  projectNodeId,
  currentTreeNodeId,
  ASSET_CATEGORIES,
  assetCategoryOf,
  assetCategoryLabel,
} from './tree.js';
import {
  highlightHtml,
  rankPaletteEntries,
} from './palette.mjs';
import {
  acuteFindingGroups,
  evaluateContext,
  hasCalculator,
  runSummary,
  designRows,
  chooseTab,
  toolGate,
  glossaryHtml,
} from './views.mjs';
import { habitsHtml } from './habits_data.mjs';
import {
  getView,
  hasView,
  isBuiltinView,
  isPluginView,
  registeredViews,
  viewForTreeKind,
  viewForAction,
  viewSource,
} from './view_registry.mjs';
import {
  actionHandlerSource,
  getActionHandler,
  hasActionHandler,
  registerActivityBarItem,
  registerBuiltinActions,
  registerHeaderItem,
  registerLayoutControl,
  registerMenu,
  registerMenuItem,
  registerTabMenuItem,
  registeredActivityBarItems,
  registeredHeaderItems,
  registeredLayoutControls,
  registeredMenus,
  registeredTabMenuItems,
  menuItemsFor,
  reportActionError,
  resolveTreeContributions,
  setWorkbenchListener,
} from './workbench_registry.mjs';
import {
  BUILTIN_ACTIVITY_BAR,
  BUILTIN_HEADER_ITEMS,
  BUILTIN_LAYOUT_CONTROLS,
  BUILTIN_MENUS,
  BUILTIN_MENU_ITEMS,
  BUILTIN_TAB_MENU_ITEMS,
} from './shell_builtin.mjs';
import {
  canBack as canGoBack,
  canForward as canGoForward,
  canReopen as canReopenClosedTab,
  createTabHistory,
  clearForward as clearTabForward,
  historyDepth,
  recordClosed as recordClosedTab,
  recordReplace as recordReplacedTab,
  reopenClosed as popClosedTab,
  resetHistory as resetTabHistoryState,
  sameEntry as sameTabEntry,
  snapshotTab as snapshotTabEntry,
  stepBack as stepTabBack,
  stepForward as stepTabForward,
} from './tab_history.mjs';
import { BASE_SCOPE, dispatchScopes, registeredCommands } from './command_registry.mjs';
import {
  itemsFor as contextItemsFor,
  registerContextMenuItem,
} from './context_menu_registry.mjs';
import {
  declareSlotHost,
  getRightPanelTab,
  hasRightPanelTab,
  hasSlotHost,
  registerRightPanelTab,
  registeredRightPanelTabs,
  rightTabSource,
  setRightPanelTabsListener,
  setSlotsListener,
  slotsFor,
} from './slot_registry.mjs';
import { configureSlotHost, mountSlotHosts, navigate, readOnlyState } from './slot_host.mjs';
import { loadPluginFrontends } from './plugin_frontends.mjs';
import { getService, serviceContext, serviceContextFor } from './services.mjs';
import {
  TEXT_SELECTION_DEBOUNCE_MS,
  getTextSelectionSnapshot,
  installTextSelectionActions,
  normalizeSelectedText,
  selectTourDemoText,
} from './text_selection.mjs';
import { emit, eventContext, eventContextFor } from './events.mjs';
import { withFrontendSource } from './frontend_source.mjs';
import { configureTour, isTourActive, openTour, openTourCatalog } from './tour.mjs';
import { TOURS, TOUR_ORDER } from './tour_data.mjs';

const $ = (id) => document.getElementById(id);

/* ---------------- 内置壳层注册（b-1088） ----------------
 * 顶部菜单 / 菜单项 / 活动栏 / 布局按钮原先写死在 index.html；现在以单一真源
 * shell_builtin.mjs 注册进 workbench_registry（source='builtin'），由
 * renderShellChrome() 渲染到 index.html 的空容器。插件 contributions 与运行时
 * register* 走同一入口；内置条目不可删除，只能被显式 replace:true 覆盖。 */
function registerBuiltinShellChrome() {
  BUILTIN_MENUS.forEach((desc) => registerMenu(desc, { builtin: true }));
  BUILTIN_MENU_ITEMS.forEach((desc) => registerMenuItem(desc, { builtin: true }));
  BUILTIN_ACTIVITY_BAR.forEach((desc) => registerActivityBarItem(desc, { builtin: true }));
  BUILTIN_LAYOUT_CONTROLS.forEach((desc) => registerLayoutControl(desc, { builtin: true }));
  BUILTIN_HEADER_ITEMS.forEach((desc) => registerHeaderItem(desc, { builtin: true }));
  BUILTIN_TAB_MENU_ITEMS.forEach((desc) => registerTabMenuItem(desc, { builtin: true }));
}
registerBuiltinShellChrome();

const ONBOARDING_TOUR_ID = 'onboarding';
const TUTORIAL_SEEN_VERSION_LIMIT = 10;
/* b-1320：右栏 Agent 引导 / Agent 设置页引导与宿主事件通道（插件经 document 自定义事件请求）。 */
const AGENT_CHAT_TOUR_ID = 'agent-panel-chat';
const AGENT_SETTINGS_TOUR_ID = 'agent-panel-settings';
const AGENT_SETTINGS_PANEL_ID = 'agent-panel.settings';
const AGENT_ONBOARDING_KEY_PREFIX = 'agent-panel:';
/* b-1389：右栏 Agent 引导完成后「去设置页配置」一次性提示的已读键前缀。 */
const AGENT_SETTINGS_PROMPT_KEY_PREFIX = 'agent-panel-settings-prompt:';
const HOST_EVENT_OPEN_TOUR = 'toxlib:open-tour';
const HOST_EVENT_OPEN_SETTINGS_PANEL = 'toxlib:open-settings-panel';
/* b-1326：启动/引导状态必须声明在任何顶层调用之前——模块求值时
 * registerRightPanelTab → syncRightPanelTabs → setRightPanelTab 会调用
 * maybeAutoShowAgentOnboarding()；若 let 声明在后面会触发 TDZ ReferenceError，
 * 使 shell.js 求值中断、boot() 永不执行（整个界面空白）。 */
let bootUiStateLoaded = false;
let bootSettled = false;

const DEFAULT_UI_STATE = {
  last_editor: null,
  last_board: null,
  panel_height: 0,
  sidebar_width: 260,
  tree_expanded: {},
  about_star_dismissed: false,
  explorer_collapsed: false,
  right_panel_open: false,
  right_panel_width: 320,
  right_panel_tab: 'terms',
  recent_palette: [],
  /* b-967：新手教程是否看过（每机器一次）。
   * 必须与 server.py 的 UI_STATE_DEFAULTS 同名成对，只改一端会被服务端静默丢弃。 */
  tutorial_seen: false,
  /* b-1272：新手指引已读版本列表（按机器记录，上限 10 条；门控以它为准，
   * tutorial_seen 保留为兼容别名并在写已读时同时置 true）。 */
  tutorial_seen_versions: [],
  /* b-1493：风格包与外观（必须与 server.py 的 UI_STATE_DEFAULTS 同名成对）。
   * 缺包 / 无效包由服务端回退内置 classic。 */
  theme: 'lap',
  appearance: 'system',
  /* b-1512：设置页左栏宽度（必须与 server.py UI_STATE_DEFAULTS 同名成对）。 */
  settings_nav_width: 168,
  /* b-1573：宿主界面字号倍率（0.85–1.25 步进 0.05；必须与 server.py UI_STATE_DEFAULTS
   * 同名成对；非法值回落 1，由 applyFontScaleToDocument 写入根变量）。 */
  font_scale: 1,
};

const shell = {
  uiState: { ...DEFAULT_UI_STATE },
  uiVersionNumber: '',
  expanded: new Set(),
  selectedNodeId: null,
  /* b-979：选中节点的**对象本身**。节点 id 自 b-976 起带 ``project:<path>:`` 前缀，
     而 Windows 盘符路径本身含冒号，按冒号切分无法可靠还原 kind / expId / plateId；
     这里直接留结构化字段（tree.js 的节点已带 kind / expId / plateId）。 */
  selectedNode: null,
  filter: '',
  /* b-976：多项目注册表（/api/projects）；树按它画森林，一次只活动一个项目。 */
  projects: [],
  tabs: [], // {id, view, title, closable, exp, plate}
  tabSeq: 0,
  activeTabId: null,
  /* b-1203：标签页导航历史（back/forward/closed；仅内存、上限 50）。 */
  tabHistory: createTabHistory(),
  projectData: null,
  /* b-817：项目表单脏值检测。基线与路径是「上一次按服务端数据重建后」的快照；
     组字态与提示开合态决定重建前要不要问用户。 */
  projectFormPath: null,
  projectBaseline: null,
  projectComposing: false,
  projectDirtyPrompt: false,
  panelTab: 'problems',
  saveTimer: null,
  activeView: 'welcome',
  glossaryOpen: {}, // b-485：右栏名词索引按视图记住展开态
  runsContextKey: null, // b-486：右栏运行记录上次加载的 project+exp，用来给切实验去重
  overviewDetail: null,
  designDetail: null,
  /* b-768：设计页本轮的字段显隐（按目的声明）与试剂库快照。 */
  designColumns: null,
  designLibrary: [],
  designExpRefs: [],
  calcVersion: '',
  navToken: 0,
  treeNodes: null, // b-490：树最近一次构建的模型，命令面板复用它列实验与板
  /* b-1535：记录归类（record_groups.json 读回）与记录列表（树平铺记录用）。 */
  recordGroups: { groups: [], assignments: {} },
  recordsItems: [],
  /* b-1543：项目素材库结构化列表（三类 / 归类 / 别名）；素材拖文件上传弹窗状态。 */
  assetLibrary: { assets: [], folders: [], categories: [] },
  assetDrop: null,
  palette: {
    open: false,
    opener: null,
    index: 0,
    options: [], // 扁平的可选项 li（不含分组标题）
    runs: [],
    runsSeq: 0,
    runsTimer: null,
    runsProject: null,
  },
};

export function viewTitle(view) {
  const desc = hasView(view) ? getView(view) : null;
  if (!desc) return term(undefined, view);
  if (desc.titleCode) return term(desc.titleCode, desc.title || desc.titleCode);
  return desc.title || term(undefined, view);
}

/**
 * 欢迎页工具目录（b-432，用户拍板「工具优先」）：由视图描述符的 ``tool`` 字段派生
 * （b-522），顺序按 ``tool.order``。``runs`` 不是独立视图，是右栏运行记录页签的入口。
 */
const PANEL_TOOLS = [
  {
    key: 'runs',
    order: 8,
    labelCode: 'shell.tool.runs',
    panel: 'runs',
    needsProject: true,
    needsExperiment: true,
  },
];

/** 工具目录按注册表现算（b-522）：运行时注册的新视图也立刻出现在工具卡 / 命令面板。 */
function toolCatalogEntries() {
  return [
    ...registeredViews()
      .filter((desc) => desc.tool)
      .map((desc) => ({ key: desc.id, view: desc.id, ...desc.tool })),
    ...PANEL_TOOLS,
  ]
    .sort((a, b) => (a.order || 0) - (b.order || 0))
    .map(({ order, ...tool }) => tool);
}

/** 供测试 / 命令面板读取的工具目录（b-522）。 */
export function toolCatalog() {
  return toolCatalogEntries().map((tool) => ({ ...tool }));
}

/* ---------------- 视图与标签 ---------------- */
/** 插件 / 动态注册视图：宿主按 sectionId 按需创建 editor-view section（b-1088）。
 *  b-1088 attempt-3：插件视图只复用由本宿主为同一视图创建的 section（带 dataset.viewId
 *  归属标记），不复用宿主内置 / 其它视图已有元素。 */
function ensureViewSection(desc) {
  if (!desc || typeof document === 'undefined') return null;
  const target = desc.sectionId || `view-${desc.id}`;
  const pluginView = isPluginView(desc.id);
  let section = typeof document.getElementById === 'function' ? document.getElementById(target) : null;
  if (section) {
    if (pluginView && section.dataset.viewId !== desc.id) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn(`[view] 插件视图 ${desc.id} 的 sectionId ${target} 已被宿主或其它视图占用，拒绝复用`);
      }
      return null;
    }
    return section;
  }
  const container = typeof document.querySelector === 'function'
    ? document.querySelector('#editor-views')
    : null;
  if (!container || typeof document.createElement !== 'function') return null;
  section = document.createElement('section');
  section.id = target;
  section.className = 'editor-view';
  section.setAttribute('role', 'tabpanel');
  section.setAttribute('aria-label', viewTitle(desc.id));
  if (pluginView) section.dataset.viewId = desc.id;
  container.appendChild(section);
  return section;
}

export function showView(view) {
  const desc = hasView(view) ? getView(view) : null;
  const target = desc ? (desc.sectionId || `view-${desc.id}`) : `view-${view}`;
  const pluginView = desc ? isPluginView(desc.id) : false;
  if (desc) ensureViewSection(desc);
  document.querySelectorAll('.editor-view').forEach((section) => {
    const owned = !pluginView || section.dataset.viewId === desc.id;
    section.classList.toggle('active', owned && section.id === target);
  });
}

function renderTabs() {
  const box = $('editor-tabs');
  box.innerHTML = '';
  shell.tabs.forEach((tab) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'editor-tab' + (tab.id === shell.activeTabId ? ' active' : '');
    button.setAttribute('role', 'tab');
    button.setAttribute('aria-selected', tab.id === shell.activeTabId ? 'true' : 'false');
    button.dataset.tabId = tab.id;
    button.title = tab.title || '';
    /* b-1403：标签标题过长（方法名 + 记录摘要）时只在展示层截断；tab.title 保留原文
       供 h2 / 状态栏 / 关闭 aria-label 复用，悬停看完整标题。 */
    const label = document.createElement('span');
    label.className = 'editor-tab-label';
    label.textContent = tab.title;
    button.appendChild(label);
    if (tab.closable) {
      const close = document.createElement('span');
      close.className = 'tab-close';
      close.setAttribute('role', 'button');
      close.setAttribute('aria-label', app.msg('shell.l180_0', { title: tab.title }));
      renderIconHolder(close, 'x', { size: 14 });
      close.addEventListener('click', (event) => {
        event.stopPropagation();
        /* b-1671：GUI 关闭入口先过草稿确认（底层 closeTab 保持立即关闭给 CLI 桥）。 */
        requestCloseTab(tab.id);
      });
      button.appendChild(close);
    }
    button.addEventListener('click', () => activateTab(tab.id));
    box.appendChild(button);
  });
  emitUiEvent('tabs.changed', {
    activeTabId: shell.activeTabId || null,
    count: shell.tabs.length,
    tabs: shell.tabs.map((tab) => ({ id: tab.id, view: tab.view, key: tab.key || null })),
  });
  renderTabHeader();
}

function newTabId(view) {
  shell.tabSeq += 1;
  return `${view}#${shell.tabSeq}`;
}

/**
 * 标签页策略（b-432，用户拍板）：同类已开 → 切过去；否则替换当前活动页；
 * Ctrl / 中键 / 右键菜单 → 强制新开。板页额外记 ``exp`` / ``plate``，切换时恢复那块板。
 * b-485：``options.key`` 是视图内的身份（单次运行详情 = run id），同 key 切过去、不重开。
 */
function openTab(view, title, options) {
  const opts = options || {};
  const key = opts.key || null;
  const restoring = opts.history === 'restore';
  const decision = chooseTab(shell.tabs, shell.activeTabId, view, Boolean(opts.forceNew), key);
  if (decision.mode === 'switch') {
    if (!restoring) clearTabForward(shell.tabHistory);
    const tab = shell.tabs[decision.index];
    if (title) tab.title = title;
    /* 标签携带的上下文（板视图的 exp/plate）按新参数刷新；其它视图不传即不变。 */
    if (opts.exp) tab.exp = opts.exp;
    if (opts.plate) tab.plate = opts.plate;
    /* b-639：实验记录子项带录入面板键（rna / qpcr）；普通入口显式清空。 */
    tab.recordKind = opts.recordKind || null;
    /* b-735：结果标签页记住磁盘上的 analysis_id，内存态丢失时据此回读。 */
    tab.analysisId = opts.analysisId || null;
    shell.activeTabId = tab.id;
    return tab;
  }
  const tab = {
    id: newTabId(view),
    view,
    key,
    title: title || viewTitle(view),
    closable: true,
    exp: opts.exp || null,
    plate: opts.plate || null,
    recordKind: opts.recordKind || null,
    analysisId: opts.analysisId || null,
  };
  if (decision.mode === 'replace') {
    /* b-1203：历史只记被覆盖——replace 时把被覆盖的旧标签压入 back 并清空 forward。 */
    if (!restoring) recordReplacedTab(shell.tabHistory, shell.tabs[decision.index]);
    shell.tabs[decision.index] = tab;
  } else {
    if (!restoring) clearTabForward(shell.tabHistory);
    const at = shell.tabs.findIndex((item) => item.id === shell.activeTabId);
    if (at >= 0) shell.tabs.splice(at + 1, 0, tab);
    else shell.tabs.push(tab);
  }
  shell.activeTabId = tab.id;
  return tab;
}

/** 带上下文恢复的标签（如板页的 exp/plate）：由描述符声明 needsRestore / restore。 */
async function restoreTabView(desc, tab) {
  const token = shell.navToken;
  if (desc.restore) await desc.restore(tab, viewHost());
  if (token !== shell.navToken) return;
  onViewShown(tab.view, tab);
}

function activateTab(id, options) {
  const opts = options || {};
  const tab = shell.tabs.find((item) => item.id === id);
  if (!tab) return;
  /* b-1203：点击标签 / 切到已开标签属于新导航——清空 forward，不入 back；
   * 历史恢复（opts.history === 'restore'）不触碰历史栈。 */
  if (opts.history !== 'restore') clearTabForward(shell.tabHistory);
  shell.navToken += 1;
  shell.activeTabId = tab.id;
  showView(tab.view);
  renderTabs();
  const desc = hasView(tab.view) ? getView(tab.view) : null;
  if (desc && desc.needsRestore && desc.needsRestore(tab, viewHost())) {
    restoreTabView(desc, tab);
    return;
  }
  onViewShown(tab.view, tab);
}

export function activateView(view, options) {
  shell.navToken += 1;
  const tab = openTab(view, options && options.title, options);
  showView(view);
  renderTabs();
  onViewShown(view, tab);
}

function closeTab(id) {
  const index = shell.tabs.findIndex((item) => item.id === id);
  if (index < 0) return;
  const closing = shell.tabs[index];
  /* b-1203：关闭可关闭标签进入独立 closed 栈（供「重新打开关闭的标签页」），
   * 并清空 forward；关闭不参与 back/forward。 */
  recordClosedTab(shell.tabHistory, closing);
  const wasActive = shell.activeTabId === id;
  shell.tabs.splice(index, 1);
  if (wasActive) {
    const next = shell.tabs[index] || shell.tabs[index - 1];
    if (next) {
      activateTab(next.id);
    } else {
      shell.activeTabId = null;
      showView('empty');
      renderTabs();
      onViewShown('empty');
    }
  } else {
    renderTabs();
  }
}

/* ---------------- 标签页历史恢复（b-1203） ---------------- */

function activeTabEntry() {
  const tab = shell.tabs.find((item) => item.id === shell.activeTabId) || null;
  return tab ? snapshotTabEntry(tab) : null;
}

function findRestorableTab(entry) {
  return shell.tabs.find((tab) => sameTabEntry(tab, entry)) || null;
}

/**
 * 按历史快照恢复标签：同 view+key（板另比 exp/plate）的现有标签存在则切过去；
 * 否则重建：板先切实验 + 板（openBoard 语义，避免裸 activateView 显示错板），
 * run 传 key=run_id，analysis-result 传 key + analysisId。
 */
async function restoreTabEntry(entry) {
  if (!entry || !hasView(entry.view)) return false;
  const existing = findRestorableTab(entry);
  if (existing) {
    activateTab(existing.id, { history: 'restore' });
    return true;
  }
  if (entry.view === 'board' && entry.exp) {
    /* 递增 navToken 使并发 / 过期的板恢复在 openBoard 的 token 检查处放弃。 */
    shell.navToken += 1;
    await openBoard(entry.exp, entry.plate || null, { forceNew: true, history: 'restore' });
    return true;
  }
  activateView(entry.view, {
    forceNew: true,
    key: entry.key,
    title: entry.title,
    exp: entry.exp,
    plate: entry.plate,
    analysisId: entry.analysisId,
    history: 'restore',
  });
  return true;
}

async function goBackTab() {
  const entry = stepTabBack(shell.tabHistory, activeTabEntry(), {
    canRestore: (item) => hasView(item.view),
  });
  if (!entry) {
    renderTabHeader();
    return;
  }
  await restoreTabEntry(entry);
}

async function goForwardTab() {
  const entry = stepTabForward(shell.tabHistory, activeTabEntry(), {
    canRestore: (item) => hasView(item.view),
  });
  if (!entry) {
    renderTabHeader();
    return;
  }
  await restoreTabEntry(entry);
}

async function reopenClosedTab() {
  const entry = popClosedTab(shell.tabHistory, {
    canRestore: (item) => hasView(item.view),
  });
  if (!entry) {
    renderTabHeader();
    return null;
  }
  await restoreTabEntry(entry);
  return entry;
}

/**
 * b-1657：标签关闭前的只读草稿检查（供 CLI `ui close` 草稿保护；不改 GUI 关闭行为）。
 * 口径：记录标签有内存草稿（打开中的记录表单 / tabCache 快照）；项目页有未保存修改
 * （GUI 切项目会弹确认的那一项）；分析页有编辑中的输入或打开的对话框；设计页有
 * 未落盘 / 保存中的修改；板编辑器有输入焦点 / 粘贴 / 批量编辑等待落盘状态。
 */
function tabDraftState(tab) {
  try {
    if (!tab || typeof tab !== 'object') return { dirty: false, reason: '', kind: '' };
    if (tab.view === 'records') {
      if (tab.key) {
        if (recordTabHasDraft(tab.key)) {
          return { dirty: true, reason: '记录表单有未保存草稿（关闭会丢弃内存草稿）', kind: 'records' };
        }
      } else if (tab.id === shell.activeTabId && hasRecordsDraft()) {
        /* b-1674：key 为空的活动记录表单（新建未保存标签的合法情形）同样有草稿。 */
        return { dirty: true, reason: '记录表单有未保存草稿（关闭会丢弃内存草稿）', kind: 'records' };
      }
    }
    if (tab.view === 'project') {
      const draft = projectDraftNow();
      if (draft && draft.dirty) return { dirty: true, reason: '项目页有未保存修改', kind: 'project' };
    }
    if (tab.view === 'design' && designIsEditing()) {
      return { dirty: true, reason: '设计页有未保存或保存中的修改', kind: 'design' };
    }
    if (tab.view === 'analysis' && hasAnalysisDraft()) {
      return {
        dirty: true,
        reason: '分析页有正在编辑的输入或打开的对话框',
        kind: 'analysis',
      };
    }
    if (tab.view === 'board' && boardHasUnsavedInput()) {
      return { dirty: true, reason: '板编辑器有正在编辑的输入或待落盘操作', kind: 'board' };
    }
  } catch (_) {
    /* 只读探测失败视为无草稿，避免关闭链路被状态读取异常拖垮 */
  }
  return { dirty: false, reason: '', kind: '' };
}

function boardHasUnsavedInput() {
  return Boolean(
    app.state.drag || app.state.pendingAssign || app.state.pendingPaste
      || app.state.pendingCopyAlias || app.state.segmentEdit
      || focusInsideInput('#view-board'),
  );
}

function closeOtherTabs() {
  const activeId = shell.activeTabId;
  shell.tabs
    .filter((tab) => tab.id !== activeId && tab.view !== 'welcome')
    .map((tab) => tab.id)
    .forEach((id) => closeTab(id));
}

function closeRightTabs() {
  const at = shell.tabs.findIndex((tab) => tab.id === shell.activeTabId);
  if (at < 0) return;
  shell.tabs
    .slice(at + 1)
    .map((tab) => tab.id)
    .forEach((id) => closeTab(id));
}

/* ---------------- b-1671：GUI 关闭标签的草稿确认 ----------------
 * 底层 closeTab / closeOtherTabs / closeRightTabs 保持同步立即关闭（CLI `ui close`
 * 桥接仍直接调用它们，不弹窗）；所有 GUI 人工入口走这里的 requestClose*：
 * 无脏标签直接底层关闭；有脏标签弹原生 <dialog> 确认（单标签可保存给
 * 保存并关闭 / 不保存关闭 / 取消，不可保存与批量只给 不保存关闭 / 取消）。 */

function tabCloseTargetsFor(mode, id) {
  if (mode === 'single') {
    const tab = shell.tabs.find((item) => item.id === id);
    return tab ? [tab] : [];
  }
  if (mode === 'others') {
    const activeId = shell.activeTabId;
    return shell.tabs.filter((tab) => tab.id !== activeId && tab.view !== 'welcome');
  }
  if (mode === 'right') {
    const at = shell.tabs.findIndex((tab) => tab.id === shell.activeTabId);
    return at < 0 ? [] : shell.tabs.slice(at + 1);
  }
  return [];
}

/** 该标签能否在确认弹窗里「保存并关闭」：活动 records 表单 / project / design。 */
function canSaveTabForClose(tab) {
  if (!tab || typeof tab !== 'object') return '';
  if (tab.view === 'records') {
    if (tab.id !== shell.activeTabId) return '';
    return recordTabCanSave(tab.key || '', { active: true }) ? 'records' : '';
  }
  if (tab.view === 'project') return typeof document !== 'undefined' && $('project-form') ? 'project' : '';
  if (tab.view === 'design') return typeof document !== 'undefined' && $('design-content') ? 'design' : '';
  return '';
}

function closeTabsLowLevel(ids) {
  (ids || []).forEach((id) => closeTab(id));
}

/** 「不保存关闭 / 保存后关闭」的 GUI 草稿清理（不动 CLI --force 路径）。
 *  b-1674：只清本次真正被关闭且在 plan.dirty 里的标签；干净目标（如 records 概览 key=null）
 *  不做任何清理。records 按 tab 身份显式传 active，避免空 key 被当作活动表单。 */
function cleanupClosedTabs(plan) {
  const dirtyTabs = dirtyCloseTargets(plan);
  let hasDesign = false;
  let hasProject = false;
  dirtyTabs.forEach((tab) => {
    if (!tab || typeof tab !== 'object') return;
    if (tab.view === 'records') {
      discardRecordTabDraft(tab.key || '', { active: tab.id === shell.activeTabId });
    }
    if (tab.view === 'design') hasDesign = true;
    if (tab.view === 'project') hasProject = true;
  });
  if (hasDesign) discardDesignPendingSave();
  if (hasProject) discardProjectDraft();
  /* board 的 pendingAssign/Paste/CopyAlias/segmentEdit 是等待用户决定的中间态，
     不能替用户丢弃或替其做决定；弹窗对 board 只给「不保存关闭 / 取消」并说明原因。 */
}

/** b-1671：丢弃项目表单的未保存修改（按服务端值重建表单，不写盘）。 */
function discardProjectDraft() {
  shell.projectData = null;
  shell.projectComposing = false;
  try {
    const pending = renderProject({ force: true });
    if (pending && typeof pending.catch === 'function') pending.catch(() => {});
  } catch (_) {
    /* 重建失败不阻断关闭 */
  }
}

const tabCloseGuard = createTabCloseGuard({
  save: (kind, plan) => saveTabForClose(kind, plan),
  cleanup: (plan) => cleanupClosedTabs(plan),
  close: (plan) => closeTabsLowLevel(plan.targets.map((tab) => tab.id)),
});

async function saveTabForClose(kind, plan) {
  if (kind === 'records') {
    const result = await saveRecordTab(viewHost());
    return Boolean(result && result.ok);
  }
  if (kind === 'project') return Boolean(await saveProject());
  if (kind === 'design') return Boolean(await flushDesignSave());
  return false;
}

function tabCloseDialogEl() {
  if (typeof document === 'undefined') return null;
  return $('tab-close-confirm-dialog');
}

function closeTabCloseConfirmDialog() {
  const dialog = tabCloseDialogEl();
  if (!dialog || !dialog.open) return;
  try {
    dialog.close();
  } catch (_) {
    dialog.removeAttribute('open');
  }
}

function setTabCloseConfirmBusy(busy) {
  const dialog = tabCloseDialogEl();
  if (!dialog) return;
  ['tab-close-confirm-save', 'tab-close-confirm-discard', 'tab-close-confirm-cancel'].forEach((id) => {
    const button = $(id);
    if (button) button.disabled = Boolean(busy);
  });
  const closeBtn = dialog.querySelector('.dialog-close');
  if (closeBtn) closeBtn.disabled = Boolean(busy);
  const saveButton = $('tab-close-confirm-save');
  if (saveButton) {
    saveButton.textContent = busy
      ? app.msg('shell.tab_close.saving')
      : app.term('shell.tab_close.save');
  }
}

function renderTabCloseConfirm(plan) {
  const counts = plan.counts || { total: 0, dirty: 0 };
  const title = $('tab-close-confirm-title');
  const body = $('tab-close-confirm-body');
  const reason = $('tab-close-confirm-reason');
  const saveButton = $('tab-close-confirm-save');
  const discardButton = $('tab-close-confirm-discard');
  const cancelButton = $('tab-close-confirm-cancel');
  if (title) title.textContent = app.msg('shell.tab_close.title');
  if (reason) {
    reason.hidden = true;
    reason.textContent = '';
  }
  if (body) {
    if (plan.single && plan.savable) {
      body.textContent = app.msg('shell.tab_close.single_body', {
        title: plan.dirtyTitles[0] || '',
      });
    } else if (plan.single) {
      body.textContent = app.msg('shell.tab_close.single_unsavable_body', {
        title: plan.dirtyTitles[0] || '',
      });
      if (reason) {
        reason.textContent = plan.reasonKey ? app.msg(plan.reasonKey) : '';
        reason.hidden = !reason.textContent;
      }
    } else {
      body.textContent = app.msg('shell.tab_close.batch_body', {
        total: counts.total,
        dirty: counts.dirty,
        titles: plan.dirtyTitles.join(app.term('shell.tab_close.list_sep') || '、'),
      });
    }
  }
  if (saveButton) {
    saveButton.hidden = !plan.savable;
    saveButton.disabled = false;
    saveButton.textContent = app.term('shell.tab_close.save');
  }
  if (discardButton) {
    discardButton.disabled = false;
    discardButton.textContent = plan.single
      ? app.term('shell.tab_close.discard')
      : app.msg('shell.tab_close.discard_n', { count: counts.dirty });
  }
  if (cancelButton) {
    cancelButton.disabled = false;
    cancelButton.textContent = app.term('shell.dialog.cancel');
  }
}

function openTabCloseConfirm(plan) {
  if (!tabCloseGuard.request(plan)) return false;
  const dialog = tabCloseDialogEl();
  if (!dialog) {
    /* 没有弹窗骨架的极端环境（DOM 桩）：直接按不保存关闭，避免卡住关闭动作。 */
    tabCloseGuard.discard();
    return true;
  }
  renderTabCloseConfirm(plan);
  if (typeof dialog.showModal === 'function') {
    try {
      dialog.showModal();
    } catch (_) {
      dialog.setAttribute('open', '');
    }
  } else {
    dialog.setAttribute('open', '');
  }
  const cancelButton = $('tab-close-confirm-cancel');
  if (cancelButton) cancelButton.focus();
  return true;
}

function requestCloseTabs(mode, id) {
  /* 弹窗打开 / 保存中：忽略再次触发（含 Ctrl+W 走 global 作用域），不叠第二个弹窗。 */
  if (tabCloseGuard.isOpen()) return false;
  const targets = tabCloseTargetsFor(mode, id);
  if (!targets.length) return false;
  const plan = planTabClose(targets, {
    getDraft: (tab) => tabDraftState(tab),
    canSave: (tab) => canSaveTabForClose(tab),
  });
  if (plan.action !== 'confirm') {
    closeTabsLowLevel(targets.map((tab) => tab.id));
    return true;
  }
  return openTabCloseConfirm(plan);
}

function requestCloseTab(id) {
  return requestCloseTabs('single', id);
}

function requestCloseActiveTab() {
  if (!shell.activeTabId) return false;
  return requestCloseTabs('single', shell.activeTabId);
}

function requestCloseOtherTabs() {
  return requestCloseTabs('others');
}

function requestCloseRightTabs() {
  return requestCloseTabs('right');
}

function bindTabCloseConfirm() {
  const dialog = tabCloseDialogEl();
  if (!dialog) return;
  const saveButton = $('tab-close-confirm-save');
  const discardButton = $('tab-close-confirm-discard');
  const cancelButton = $('tab-close-confirm-cancel');
  if (saveButton) {
    saveButton.addEventListener('click', async () => {
      if (tabCloseGuard.phase !== 'asking') return;
      setTabCloseConfirmBusy(true);
      await tabCloseGuard.saveAndClose();
      /* 无论成功（已 cleanup + close）还是失败（保留标签、沿用各页错误提示）都关弹窗。 */
      closeTabCloseConfirmDialog();
      setTabCloseConfirmBusy(false);
    });
  }
  if (discardButton) {
    discardButton.addEventListener('click', () => {
      if (tabCloseGuard.phase !== 'asking') return;
      tabCloseGuard.discard();
      closeTabCloseConfirmDialog();
    });
  }
  if (cancelButton) {
    cancelButton.addEventListener('click', () => {
      if (!tabCloseGuard.cancel()) return;
      closeTabCloseConfirmDialog();
    });
  }
  /* Esc / 右上角 X / 遮罩外关闭都走原生 close：当「取消」处理（零副作用）。保存中不取消。 */
  dialog.addEventListener('close', () => {
    if (tabCloseGuard.phase === 'asking') tabCloseGuard.cancel();
    setTabCloseConfirmBusy(false);
  });
  dialog.addEventListener('cancel', (event) => {
    if (tabCloseGuard.isSaving()) event.preventDefault();
  });
}

/**
 * 右栏「本页信息」（b-611，原名「名词索引」）：上半是当前视图术语，下半是分析视图
 * 的可用后端清单。后端清单宿主直取 /api/analysis/methods，插件缺席也能显示；
 * 插件装了就把清单渲染到 #right-info-plugin，宿主兜底清单让位。
 */
function rightInfoEscape(value) {
  const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => map[ch]);
}

let rightBackendsSeq = 0;

async function fillRightBackends() {
  const list = $('right-info-backend-list');
  if (!list) return;
  const seq = ++rightBackendsSeq;
  list.innerHTML = app.msg('shell.l309_0');
  try {
    const body = await app.api('/api/analysis/methods');
    if (seq !== rightBackendsSeq) return;
    const data = (body && body.data) || {};
    if (!data.available) {
      list.innerHTML = app.msg('shell.l315_0')
        + `${rightInfoEscape(data.message || app.term('shell.l316_90'))}</li>`;
      return;
    }
    const methods = data.methods || [];
    list.innerHTML = methods.length
      ? methods.map((item) => '<li>'
          + `<code>${rightInfoEscape(item.key)}</code>`
          + `${item.version ? ` v${rightInfoEscape(item.version)}` : ''}`
          + `${item.description ? ` — ${rightInfoEscape(item.description)}` : ''}`
          + '</li>').join('')
      : app.msg('shell.l326_0');
  } catch (error) {
    if (seq !== rightBackendsSeq) return;
    list.innerHTML = app.msg('shell.l329_0')
      + `${rightInfoEscape(error && error.message ? error.message : error)}</li>`;
  }
}

function renderRightInfo(view) {
  const isAnalysis = view === 'analysis';
  const hostSection = $('right-info-backends');
  const pluginSection = $('right-info-plugin');
  const hasPlugin = slotsFor('analysis.content').length > 0;
  if (pluginSection) pluginSection.hidden = !isAnalysis;
  if (hostSection) hostSection.hidden = !isAnalysis || hasPlugin;
  if (isAnalysis && !hasPlugin) fillRightBackends();
}

/**
 * 右栏「本页信息」（b-441 / b-485 / b-611）：host 是右栏 terms 页签里的静态节点，
 * 不在任何会被 innerHTML 清空的容器里；切换视图时只重填 host 的内容。
 * 展开态按视图记在 shell.glossaryOpen，切走再切回来仍保持（b-710 默认展开）。
 * 试剂计划页排除 plan-glossary 已列条目；无领域术语的视图显示中文空态。
 */
function filterGlossary(host, query) {
  const details = host.querySelector('details.view-glossary');
  if (!details) return;
  const needle = String(query || '').trim().toLowerCase();
  let shown = 0;
  details.querySelectorAll('dt[data-glossary-text]').forEach((dt) => {
    const match = !needle || String(dt.dataset.glossaryText || '').includes(needle);
    dt.hidden = !match;
    const dd = dt.nextElementSibling;
    if (dd && dd.tagName === 'DD') dd.hidden = !match;
    if (match) shown += 1;
  });
  const empty = details.querySelector('[data-glossary-empty]');
  if (empty) empty.hidden = shown > 0;
  const clear = details.querySelector('[data-glossary-clear]');
  if (clear) clear.hidden = !needle;
}

function bindGlossarySearch(host) {
  const input = host.querySelector('[data-glossary-search]');
  if (!input) return;
  input.addEventListener('input', () => filterGlossary(host, input.value));
  const clear = host.querySelector('[data-glossary-clear]');
  if (clear) {
    clear.addEventListener('click', () => {
      input.value = '';
      filterGlossary(host, '');
      input.focus();
    });
  }
}

/** b-1432 路径 A：把选中文字填入右栏名词索引搜索框（复用既有 filterGlossary）。 */
function searchTermIndexForText(text) {
  const query = normalizeSelectedText(text);
  if (!query) return false;
  const panel = $('right-panel');
  if (panel && panel.classList.contains('hidden')) toggleRightPanel(true);
  setRightPanelTab('terms');
  const host = $('right-terms-host');
  if (!host) return false;
  const details = host.querySelector('details.view-glossary');
  if (details) {
    details.open = true;
    shell.glossaryOpen[shell.activeView] = true;
  }
  const input = host.querySelector('[data-glossary-search]');
  if (!input) return false;
  input.value = query;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.focus();
  return true;
}

/** b-1432 路径 B：把选中文字作为 text.quote 事件发给右栏 Agent，并展开切换到 Agent 页签。 */
function quoteSelectionToAgent(text) {
  const quote = normalizeSelectedText(text);
  if (!quote) return false;
  const panel = $('right-panel');
  if (panel && panel.classList.contains('hidden')) toggleRightPanel(true);
  setRightPanelTab('agent-panel');
  emitUiEvent('text.quote', {
    text: quote,
    view: shell.activeView || '',
    tabId: shell.activeTabId || null,
  });
  return true;
}

/** 当前视图对应的标签页教程（b-1048）：只认 group==='标签页教程'，每个视图至多一条。 */
function tabTourForView(view) {
  for (const id of TOUR_ORDER) {
    const tour = TOURS[id];
    if (tour && tour.group === '标签页教程' && tour.view === view) return tour;
  }
  return null;
}

/** b-1532：右栏名词索引 sticky 头（标题/教程 + 过滤输入）在父 details 触底后仍保持置顶，
 * 通过补偿位移继续贴在滚动容器顶部，直到滚完整个右栏。 */
let rightTermsPinFrame = 0;
function syncRightTermsSticky() {
  const body = document.querySelector('.right-panel-body');
  const host = $('right-terms-host');
  if (!body || !host) return;
  const details = host.querySelector('details.view-glossary');
  const summary = details ? details.querySelector('summary') : null;
  const filter = details ? details.querySelector('.glossary-filter') : null;
  if (!summary) return;
  summary.style.transform = '';
  if (filter) filter.style.transform = '';
  if (details && details.open === false) return;
  const bodyRect = body.getBoundingClientRect();
  if (!(bodyRect.height > 0)) return;
  const bodyPadTop = parseFloat(getComputedStyle(body).paddingTop) || 0;
  const top = bodyRect.top + bodyPadTop;
  const pinOne = (node, target) => {
    if (!node) return;
    const rect = node.getBoundingClientRect();
    const delta = Math.max(0, Math.round(target - rect.top));
    if (delta > 0) node.style.transform = `translateY(${delta}px)`;
  };
  pinOne(summary, top);
  if (filter) pinOne(filter, top + 30);
}
function scheduleRightTermsSticky() {
  if (rightTermsPinFrame || typeof requestAnimationFrame !== 'function') {
    if (typeof requestAnimationFrame !== 'function') syncRightTermsSticky();
    return;
  }
  rightTermsPinFrame = requestAnimationFrame(() => {
    rightTermsPinFrame = 0;
    syncRightTermsSticky();
  });
}

/** 名词索引标题右侧的当前页教程按钮（b-1048）：不改 glossaryHtml 纯函数输出。 */
function attachGlossaryTourButton(summary, tour) {
  const title = document.createElement('span');
  title.className = 'glossary-title';
  while (summary.firstChild) title.appendChild(summary.firstChild);
  summary.appendChild(title);
  const button = document.createElement('button');
  button.type = 'button';
  button.id = 'right-terms-tour';
  button.className = 'glossary-tour-btn mini-btn secondary';
  button.dataset.glossaryTour = tour.id;
  const entry = app.state.labels['shell.glossary.tour'];
  button.textContent = app.term('shell.glossary.tour', '本页教程');
  button.setAttribute(
    'aria-label',
    (entry && entry.definition) || '打开当前标签页的新手教程',
  );
  button.title = (entry && entry.help) || '查看当前页的分步引导';
  button.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    openTour(tour.id, { markSeen: false });
  });
  summary.appendChild(button);
}

function renderRightTerms(view) {
  const host = $('right-terms-host');
  if (!host) return;
  const previousView = host.dataset.glossaryView || '';
  const previous = host.querySelector('details');
  if (previousView) shell.glossaryOpen[previousView] = Boolean(previous && previous.open);
  const desc = hasView(view) ? getView(view) : null;
  const exclude = desc && desc.glossaryExclude ? desc.glossaryExclude({ app }) : [];
  const html = glossaryHtml(view, app.state.labels, exclude);
  host.innerHTML = html;
  host.dataset.glossaryView = view;
  const details = host.querySelector('details');
  const remembered = shell.glossaryOpen[view];
  if (details && remembered !== undefined) details.open = Boolean(remembered);
  const summary = details && details.querySelector('summary');
  const tour = html && summary ? tabTourForView(view) : null;
  if (summary && tour) attachGlossaryTourButton(summary, tour);
  bindGlossarySearch(host);
  if (details) details.addEventListener('toggle', scheduleRightTermsSticky);
  scheduleRightTermsSticky();
  const empty = $('right-terms-empty');
  if (empty) empty.hidden = Boolean(html);
  renderRightInfo(view);
  renderRightHabits(view);
}

/** 右栏「通用习惯 / 本页习惯」（b-1054）：独立 host，不占用名词索引节点。 */
function renderRightHabits(view) {
  const host = $('right-habits-host');
  if (!host) return;
  const desc = hasView(view) ? getView(view) : null;
  const viewCodes = (desc && desc.habits) || [];
  host.innerHTML = habitsHtml(view, app.state.labels, viewCodes);
  host.dataset.habitsView = view;
}

/** 当前活动视图的描述符；未知视图返回 null。 */
function activeDescriptor() {
  return hasView(shell.activeView) ? getView(shell.activeView) : null;
}

/**
 * 渲染 / 状态上下文（b-522）：视图描述符不 import 宿主模块，只通过这个上下文取
 * 需要的能力。新增视图若要复用宿主渲染器，就在这里加一项，而不是在 shell 里加分支。
 */
function viewHost() {
  return {
    app,
    term,
    shell,
    $,
    designRows,
    settingsPanel,
    solutionView,
    exposureView,
    acuteView,
    qpcrView,
    rnaView,
    renderOverview,
    renderProject,
    renderDesign,
    renderRunDetail,
    renderReagentList,
    renderAssetList,
    renderTrashList,
    renderRecordList: (recordKind) => renderRecordsView(viewHost(), recordKind),
    /* b-1535：记录页（新建 / 打开旧记录同一渲染器，按 tab.key 路由）。 */
    renderRecordPage: (tab) => renderRecordsView(viewHost(), tab),
    /* b-617：记录录入网格的删列 / 删行 / 粘贴标题确认复用宿主确认面板。 */
    askConfirm: app.askConfirm,
    renderRecent,
    refreshRunsIfContextChanged,
    updateBoardTitle,
    openBoard,
    selectExperiment,
    /* b-613：分析页把运行结果开成新标签页，复用外壳既有的标签机制。 */
    activateView,
    /* b-1535：记录页保存后更新标签身份 / 关闭记录标签 / 刷新树。 */
    refreshTabs: renderTabs,
    closeTab: (id) => closeTab(id),
    /* b-1671：记录表单「关闭标签」走 GUI 关闭确认（有草稿弹窗，无草稿直接关）。 */
    requestCloseTab: (id) => requestCloseTab(id),
    /* b-1657：CLI `ui close` 复用宿主既有标签关闭 / 重开与只读草稿检查。 */
    closeOtherTabs: () => closeOtherTabs(),
    closeRightTabs: () => closeRightTabs(),
    reopenClosedTab: () => reopenClosedTab(),
    getTabDraft: (tab) => tabDraftState(tab),
    refreshTree,
  };
}

/* ---------------- b-1611：CLI → 工作台打开标签（方案 B：SSE + ack） -------------- */

/** 按 run id 打开运行详情标签（先 GET /api/run 取摘要生成标题；不存在抛 E_RUN_NOT_FOUND）。 */
async function openRunTabById(runId, options) {
  const opts = options || {};
  const project = app.state.project;
  if (!project) {
    const err = new Error('未打开项目');
    err.code = 'E_PROJECT_MISMATCH';
    throw err;
  }
  const body = await app.api(app.withQuery('/api/run', { path: project, run_id: runId }));
  const data = (body && body.data) || {};
  const run = data.run || data;
  const title = opts.title || `${shortTime(run.created_at)} · ${
    run.summary || app.runStatusLabel(run.status)
  }`;
  activateView('run', {
    key: run.run_id || runId,
    title,
    forceNew: Boolean(opts.forceNew),
  });
}

/** 按记录 id 打开记录标签（先 /api/record 校验存在；不存在抛 E_NOT_FOUND）。 */
async function openRecordTabById(recordId, options) {
  const opts = options || {};
  const project = app.state.project;
  if (!project) {
    const err = new Error('未打开项目');
    err.code = 'E_PROJECT_MISMATCH';
    throw err;
  }
  const body = await app.api(app.withQuery('/api/record', { path: project, record_id: recordId }));
  const record = (body && body.data && body.data.record) || {};
  const summary = record.summary || record.kind || recordId;
  openRecordTab(viewHost(), recordId, {
    forceNew: Boolean(opts.forceNew),
    title: opts.title || summary,
  });
}

/** 检查板是否存在（在当前实验板列表里；懒加载失败返回 null 交给 openBoard 自身报错）。 */
async function workbenchHasPlate(expId, plateId) {
  try {
    const body = await app.api(app.withQuery('/api/plates', { path: app.state.project, exp: expId }));
    const data = (body && body.data) || {};
    const plates = Array.isArray(data.plates) ? data.plates : (Array.isArray(data) ? data : null);
    if (!plates) return null;
    return plates.some((item) => item && (item.id === plateId || item.plate_id === plateId));
  } catch (_) {
    return null;
  }
}

function startWorkbenchOpenBridge() {
  if (typeof document === 'undefined') return null;
  const token = readWorkbenchToken(document);
  if (!token) return null;
  const postAck = (ack) => fetch('/api/ui/open-tab/ack', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Tox-Token': token },
    body: JSON.stringify(ack),
  }).then((resp) => resp.json()).catch(() => null);
  const bridge = createWorkbenchOpenBridge({
    hasView: (view) => hasView(view),
    getProject: () => app.state.project || '',
    getState: () => app.state,
    getTabs: () => shell.tabs,
    getActiveTab: () => shell.tabs.find((tab) => tab.id === shell.activeTabId) || null,
    activateView,
    activateExperiment: app.activateExperiment,
    openBoard,
    openRecordTab: openRecordTabById,
    openRunTabById,
    openAnalysisResultById: (analysisId, options) => openAnalysisResultByIdImpl(viewHost(), analysisId, options),
    hasPlate: workbenchHasPlate,
    /* b-1657：关闭 / 重开标签与草稿保护（复用宿主既有 closeTab / closeOtherTabs /
     * closeRightTabs / reopenClosedTab；getTabDraft 只读）。 */
    closeTab: (id) => closeTab(id),
    closeOtherTabs: () => closeOtherTabs(),
    closeRightTabs: () => closeRightTabs(),
    reopenClosedTab: () => reopenClosedTab(),
    canReopen: () => canReopenClosedTab(shell.tabHistory),
    getTabDraft: (tab) => tabDraftState(tab),
    getToken: () => token,
    getWindowId: () => {
      try {
        return getUiState().window.id || '';
      } catch (_) {
        return '';
      }
    },
    postAck,
  });
  bridge.start();
  return bridge;
}

/** 插件视图的窄宿主上下文（b-1088）：不暴露 viewHost() 的宿主内部对象。 */
function pluginViewContext(desc, tab) {
  const section = ensureViewSection(desc);
  const source = viewSource(desc.id);
  const plugin = source && source !== 'builtin' && source !== 'host' ? source : '';
  return Object.freeze({
    viewId: desc.id,
    view: desc.id,
    section,
    container: section,
    tab: tab || null,
    term,
    api: app.api,
    navigate,
    state: readOnlyState(),
    openView: (viewId, options) => activateView(viewId, options),
    /* b-1092 attempt-2：插件视图 ctx 按插件 id 绑定服务 / 事件来源（运行期与
     * 异步段调用 emit / register 都记为该插件）。 */
    services: plugin ? serviceContextFor(plugin) : serviceContext,
    events: plugin ? eventContextFor(plugin) : eventContext,
    whenReady: null,
  });
}

function reportViewError(viewId, phase, error) {
  const message = error && error.message ? error.message : String(error);
  if (typeof console !== 'undefined' && console.warn) {
    console.warn(`[view] ${viewId} ${phase} 失败：${message}`);
  }
}

/** 运行插件视图的 render(ctx) / onShow(tab, ctx)；异常隔离不阻断外壳切换（b-1088）。 */
function renderPluginView(desc, tab) {
  const ctx = pluginViewContext(desc, tab);
  const source = viewSource(desc.id) || 'builtin';
  if (typeof desc.render === 'function') {
    try {
      const output = withFrontendSource(source, () => desc.render(ctx));
      const section = ctx.section;
      /* b-1088 attempt-4：只向本视图归属的 section 写入（插件视图须带同 viewId 标记）。 */
      const targetId = desc.sectionId || `view-${desc.id}`;
      const owned = section && section.id === targetId
        && (!isPluginView(desc.id) || section.dataset.viewId === desc.id);
      if (owned) {
        if (typeof output === 'string') section.innerHTML = output;
        else if (output && typeof output === 'object' && typeof section.appendChild === 'function') {
          section.innerHTML = '';
          section.appendChild(output);
        }
      }
    } catch (error) {
      reportViewError(desc.id, 'render', error);
    }
  }
  if (typeof desc.onShow === 'function') {
    try {
      withFrontendSource(source, () => desc.onShow(tab, ctx));
    } catch (error) {
      reportViewError(desc.id, 'onShow', error);
    }
  }
}

export function onViewShown(view, tab) {
  shell.activeView = view;
  emitUiEvent('view.changed', {
    view,
    activeTabId: shell.activeTabId || null,
    tab: tab ? { id: tab.id || null, view: tab.view || view, key: tab.key || null } : null,
  });
  const desc = hasView(view) ? getView(view) : null;
  if (desc && isBuiltinView(desc.id)) {
    if (desc.onShow) desc.onShow(tab, viewHost());
  } else if (desc && (typeof desc.render === 'function' || typeof desc.onShow === 'function')) {
    renderPluginView(desc, tab);
  }
  const persistEditor = desc
    ? desc.persistEditor !== false
    : view !== 'welcome' && view !== 'empty';
  if (persistEditor) persist({ last_editor: view });
  renderRightTerms(view);
  syncTreeCurrent();
  updateStatus();
  applyMenuContext();
}

/* ---------------- 欢迎 / 最近项目 ---------------- */
async function renderRecent() {
  const list = $('recent-list');
  const empty = $('recent-empty');
  try {
    const body = await app.api('/api/recent');
    const items = body.data || [];
    list.innerHTML = '';
    if (!items.length) {
      empty.hidden = false;
      return;
    }
    empty.hidden = true;
    items.forEach((item) => {
      const li = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      const name = document.createElement('span');
      name.textContent = item.name;
      const path = document.createElement('span');
      path.className = 'recent-path';
      const when = item.last_opened_at || '—';
      path.textContent = app.msg('shell.l479_0', { path: item.path, when: when, exists: item.exists ? '' : app.term('shell.l479_90') });
      button.appendChild(name);
      button.appendChild(path);
      button.addEventListener('click', () => openProjectFlow(item.path));
      li.appendChild(button);
      list.appendChild(li);
    });
  } catch (err) {
    app.handleError(err);
  }
}

async function showWelcome() {
  /* b-1203：欢迎页 / 关闭项目 = 项目上下文切换，清空标签历史（含 closed）。 */
  resetTabHistoryState(shell.tabHistory);
  shell.tabs = shell.tabs.filter((tab) => tab.view === 'welcome');
  shell.treeNodes = [];
  shell.palette.runs = [];
  activateView('welcome');
  $('title-project').textContent = app.term('shell.l496_0');
  $('explorer-empty').hidden = false;
  $('tree-empty').hidden = true;
  $('tree').innerHTML = '';
  updateStatus();
}

/* ---------------- 欢迎页工具卡片（b-432） ---------------- */
function openExperimentPicker(tool) {
  const list = $('tool-experiment-list');
  if (!list) return;
  list.innerHTML = '';
  const exps = app.state.exps || [];
  $('tool-experiment-empty').hidden = exps.length > 0;
  exps.forEach((exp) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'tool-exp-item';
    button.textContent = exp.title || exp.exp_id;
    button.addEventListener('click', async () => {
      $('tool-experiment-dialog').close();
      selectExperiment(exp.exp_id);
      await app.loadPlates();
      openTool(tool.key);
    });
    list.appendChild(button);
  });
  $('tool-experiment-dialog').showModal();
}

function openTool(key, forceNew) {
  const tool = toolCatalogEntries().find((item) => item.key === key);
  if (!tool) return;
  const gate = toolGate(tool, {
    project: Boolean(app.state.project),
    exp: Boolean(app.state.exp),
  });
  if (gate === 'project') {
    openOpenDialog();
    return;
  }
  if (gate === 'experiment') {
    openExperimentPicker(tool);
    return;
  }
  /* b-1512：运行记录搬到底栏第三个页签；工具卡展开底栏并切到运行记录。 */
  if (tool.panel === 'runs') {
    openPanelRuns();
    return;
  }
  activateView(tool.view, forceNew ? { forceNew: true } : undefined);
}

/* ---------------- 打开 / 关闭项目 ---------------- */
/** b-976：多项目注册表；树按它画森林。 */
async function loadProjects() {
  try {
    const body = await app.api('/api/projects');
    shell.projects = (body.data || []).filter((item) => item && item.path);
  } catch (err) {
    shell.projects = [];
  }
  return shell.projects;
}

/** 切换项目前的项目页脏值确认（b-976）：同一项目重新打开不拦。 */
function projectSwitchNeedsConfirm(value) {
  return Boolean(
    app.state.project
      && app.state.project !== value
      && shell.projectBaseline !== null
      && shell.projectFormPath === app.state.project
      && projectFieldsDirty(shell.projectBaseline, projectFormSnapshot()),
  );
}

async function openProjectFlow(path) {
  const value = String(path || '').trim();
  if (!value) {
    app.notify(app.msg('shell.l553_0'));
    return false;
  }
  if (projectSwitchNeedsConfirm(value)) {
    app.askConfirm(
      app.term(
        'shell.project.switch_dirty',
        '当前项目页有未保存的修改，切换项目将放弃这些修改。继续？',
      ),
      () => {
        app.closeConfirm();
        openProjectFlowConfirmed(value);
      },
      {
        okText: app.term('shell.dialog.switch_project', '切换'),
        cancelText: app.term('shell.dialog.cancel', '取消'),
        focusCancel: true,
      },
    );
    return false;
  }
  return openProjectFlowConfirmed(value);
}

async function openProjectFlowConfirmed(value) {
  try {
    const body = await app.api('/api/project/open', app.postOptions({ path: value }));
    const switching = Boolean(app.state.project && app.state.project !== value);
    if (switching) {
      /* 先落旧项目的展开态，再关掉旧项目除欢迎页外的标签，并清掉编辑器恢复点。 */
      persistTree();
      shell.tabs = shell.tabs.filter((tab) => tab.view === 'welcome');
      persist({ last_editor: null, last_board: null });
    } else {
      shell.tabs = shell.tabs.filter((tab) => tab.view !== 'welcome');
    }
    /* b-1203：打开 / 切换项目后旧项目的历史快照不再有效，统一清空。 */
    resetTabHistoryState(shell.tabHistory);
    await applyProject(body.data);
    app.resetProblems();
    app.showStatus(app.msg('shell.l561_0'));
    return true;
  } catch (err) {
    if (!app.state.project) {
      await showWelcome();
    }
    /* b-1516：不再写顶部 #error-summary；结构化进入底部问题面板（带 code/action/分类）。 */
    app.handleError(err);
    return false;
  }
}

/** b-998：流程教程用 '@sample' 指向随包示例。服务端 ensure 会复制并注册，
 *  这里只取可打开的真实路径；不可用时返回空串，由教程的 missingCallout 兜底。 */
async function sampleProjectRoot() {
  try {
    const body = await app.api('/api/sample/experiments');
    const data = body.data || {};
    if (!data.available || !data.path) return '';
    await loadProjects();
    return data.path;
  } catch (err) {
    return '';
  }
}

/** b-976：重置示例项目（旧示例移入 state_home/trash，再复制干净的一份）。 */
function resetSampleProject() {
  app.askConfirm(
    app.term(
      'shell.project.reset_sample_confirm',
      '重置示例项目会把当前示例整体移入回收站，并复制一份干净的示例。继续？',
    ),
    async () => {
      app.closeConfirm();
      try {
        await app.api('/api/projects/reset-sample', app.postOptions({}));
        await loadProjects();
        if (app.state.project) await openProjectFlow(app.state.project);
        else await refreshTree();
        app.notify(app.term('shell.project.reset_sample_done', '示例项目已重置'));
      } catch (err) {
        app.handleError(err);
      }
    },
    {
      okText: app.term('shell.dialog.reset', '重置'),
      cancelText: app.term('shell.dialog.cancel', '取消'),
      focusCancel: true,
    },
  );
}

async function closeProject() {
  try {
    await app.api('/api/project/close', app.postOptions({}));
  } catch (err) {
    app.handleError(err);
    return;
  }
  app.state.project = null;
  app.state.exp = null;
  app.state.plate = null;
  app.state.exps = [];
  app.state.plates = [];
  app.state.selections = {};
  app.state.anchors = {};
  app.state.groups = [];
  app.state.reagentPlanExp = null;
  app.resetCopiedGroup();
  shell.projectData = null;
  /* b-817：关闭项目 = 表单上下文失效；下次打开按「首次」处理，不触发脏值询问。 */
  shell.projectFormPath = null;
  shell.projectBaseline = null;
  shell.selectedNodeId = null;
  shell.selectedNode = null;
  shell.overviewDetail = null;
  shell.designDetail = null;
  resetTabHistoryState(shell.tabHistory);
  setLocked(false);
  refreshRunsList();
  emitUiEvent('project.changed', { project: null });
  app.showErrorSummary('');
  await showWelcome();
  app.notify(app.msg('shell.l603_0'));
}

/** b-976：tree_expanded 按项目分组；兼容旧版扁平布尔 map（升级时映射到当前项目）。 */
function expandedForProject(path) {
  const raw = shell.uiState.tree_expanded;
  if (!raw || typeof raw !== 'object' || !path) return [];
  const bucket = raw[path];
  if (bucket && typeof bucket === 'object') {
    return Object.keys(bucket).filter((key) => bucket[key]);
  }
  const flat = Object.keys(raw).filter((key) => raw[key] === true);
  return flat.map((key) => `${treePrefix(path)}${key}`);
}

/** b-1051：顶层共享入口（shared:*）的展开态独立存 __shared__ 桶，跨项目共用。
 *  没有这个桶时返回 null，调用方回落到 defaultExpanded 的默认展开。 */
function expandedShared() {
  const raw = shell.uiState.tree_expanded;
  if (!raw || typeof raw !== 'object') return null;
  const bucket = raw.__shared__;
  if (!bucket || typeof bucket !== 'object') return null;
  return Object.keys(bucket).filter((key) => bucket[key]);
}

async function applyProject(data) {
  shell.projectData = data;
  app.state.project = data.root;
  app.state.exp = null;
  app.state.plate = null;
  app.state.selections = {};
  app.state.anchors = {};
  app.state.groups = [];
  app.state.reagentPlanExp = null;
  app.resetCopiedGroup();
  shell.selectedNodeId = null;
  shell.selectedNode = null;
  shell.overviewDetail = null;
  shell.designDetail = null;
  $('title-project').textContent = data.study_id || data.root;
  setLocked(Boolean(data.locked));
  if (data.locked) showLockBanner(data);
  else app.showErrorSummary('');

  await loadProjects();
  await app.loadExperiments();
  await app.loadPlates();
  shell.expanded = new Set([
    ...defaultExpanded(app.state.exp, treePrefix(app.state.project)),
    ...expandedForProject(app.state.project),
  ]);
  const sharedStored = expandedShared();
  if (sharedStored !== null) {
    shell.expanded.delete('shared:exposure');
    sharedStored.forEach((id) => shell.expanded.add(id));
  }
  await refreshTree();
  await restoreEditor();
  refreshRunsList();
  markSaved();
  updateStatus();
  applyMenuContext();
  emitUiEvent('project.changed', { project: app.state.project });
}

async function restoreEditor() {
  const last = shell.uiState.last_editor;
  const board = shell.uiState.last_board;
  /* 需要额外上下文才能恢复的视图（板页）由描述符自己处理。 */
  for (const desc of registeredViews()) {
    if (desc.restoreEditor && (await desc.restoreEditor({ last, board }, viewHost()))) {
      return;
    }
  }
  /* 其余可直接按 last_editor 重开的视图：restorable 由描述符声明。 */
  const direct = registeredViews().find((desc) => desc.restorable && desc.id === last);
  if (direct) {
    activateView(direct.id);
    return;
  }
  activateView('overview');
}

function showLockBanner(data) {
  const el = $('error-summary');
  el.className = 'error-summary lock-banner';
  el.innerHTML = '';
  const text = document.createElement('span');
  text.textContent = app.msg('shell.l661_0');
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'secondary';
  button.textContent = app.term('shell.l665_0');
  button.addEventListener('click', () => openProjectFlow(data.root));
  el.appendChild(text);
  el.appendChild(button);
  el.hidden = false;
}

function setLocked(locked) {
  const badge = $('title-badge');
  const status = $('status-lock');
  if (badge) badge.hidden = !locked;
  if (status) {
    status.textContent = locked ? app.term('shell.l676_0') : app.term('shell.l676_1');
    /* b-1512：状态栏极简——只有只读时才显示该条，可写常态隐藏。 */
    status.hidden = !locked;
  }
}

/* ---------------- 资源管理器树 ---------------- */
async function collectTreeData() {
  const exps = app.state.exps || [];
  const platesByExp = {};
  let allPlates = null;
  let plateReadsOk = true;
  const linkedPlateIds = new Set();
  let latestCalc = null;
  await Promise.all(
    exps.map(async (exp) => {
      const [plateBody, runBody] = await Promise.all([
        app
          .api(app.withQuery('/api/plates', { path: app.state.project, exp: exp.exp_id }))
          .catch(() => null),
        app
          .api(app.withQuery('/api/runs', { path: app.state.project, exp: exp.exp_id }))
          .catch(() => null),
      ]);
      const items = plateBody ? (plateBody.data.plates || []) : [];
      if (!plateBody) plateReadsOk = false;
      if (plateBody && !allPlates) allPlates = items;
      items.forEach((plate) => {
        if (plate.linked) linkedPlateIds.add(plate.id);
      });
      const linked = items.filter((plate) => plate.linked);
      platesByExp[exp.exp_id] = linked;
      const runs = runBody ? runBody.data || [] : [];
      if (!latestCalc && runs.length) {
        const calc = runs[0].calc_version || {};
        const label = Object.values(calc).filter(Boolean).join(' / ');
        if (label) latestCalc = label;
      }
    }),
  );
  /* b-1569：未挂接板 = 项目全部板 − 各实验 /api/plates?exp= 的 linked 并集。
   * 无实验项目直接取 /api/plates 全量（全部未挂接）；有实验读取失败时宁可不出分组，
   * 不把读不到挂接关系的板误报为未挂接。 */
  if (!exps.length) {
    const body = await app
      .api(app.withQuery('/api/plates', { path: app.state.project }))
      .catch(() => null);
    allPlates = body ? body.data.plates || [] : [];
    plateReadsOk = Boolean(body);
  }
  const unlinkedPlates = plateReadsOk && allPlates
    ? allPlates.filter((plate) => !linkedPlateIds.has(plate.id))
    : [];
  /* b-1535：树里实验记录节点下平铺全部记录 + 归类文件夹；
     b-1543：素材库结构化列表（三类 / 归类 / 别名）并行拉取，失败不阻断树。 */
  let recordsByExp = {};
  let recordGroups = { groups: [], assignments: {} };
  let assetLibrary = { assets: [], folders: [], categories: [] };
  try {
    const [recordsBody, groupsBody, libraryBody] = await Promise.all([
      app.api(app.withQuery('/api/records', { path: app.state.project, exp: 'all' })),
      app.api(app.withQuery('/api/record-groups', { path: app.state.project })),
      app.api(app.withQuery('/api/assets/library', { path: app.state.project })).catch(() => null),
    ]);
    const items = (recordsBody && recordsBody.data) || [];
    shell.recordsItems = Array.isArray(items) ? items : [];
    shell.recordsItems.forEach((item) => {
      if (!item || !item.experiment) return;
      if (!recordsByExp[item.experiment]) recordsByExp[item.experiment] = [];
      recordsByExp[item.experiment].push(item);
    });
    if (groupsBody && groupsBody.data) {
      recordGroups = {
        groups: groupsBody.data.groups || [],
        assignments: groupsBody.data.assignments || {},
      };
    }
    if (libraryBody && libraryBody.data) assetLibrary = libraryBody.data;
  } catch (error) {
    // 记录 / 归类读取失败不阻断树渲染（树退回无记录状态）。
  }
  shell.recordGroups = recordGroups;
  shell.assetLibrary = assetLibrary;
  return { platesByExp, unlinkedPlates, latestCalc, recordsByExp, recordGroups, assetLibrary };
}

/** 当前活动视图对应的树节点 id（b-1048）：按当前实验 / 板上下文推导，不改选中态。 */
function currentTreeId() {
  return currentTreeNodeId(shell.treeNodes, shell.activeView, {
    expId: app.state.exp || null,
    plateId: app.state.plate || null,
    selectedNodeId: shell.selectedNodeId,
  });
}

/** 切换视图时只在现有 DOM 上轻量同步 .current / aria-current（不重拉树）。 */
function syncTreeCurrent() {
  const currentId = currentTreeId();
  document.querySelectorAll('#tree .tree-row').forEach((row) => {
    const match = Boolean(currentId) && row.dataset.nodeId === currentId;
    row.classList.toggle('current', match);
    if (match) row.setAttribute('aria-current', 'page');
    else row.removeAttribute('aria-current');
  });
}

async function refreshTree() {
  resetTreeDrag();
  const tree = $('tree');
  const empty = $('explorer-empty');
  const treeEmpty = $('tree-empty');
  if (!app.state.project) {
    tree.innerHTML = '';
    shell.treeNodes = [];
    empty.hidden = false;
    treeEmpty.hidden = true;
    return;
  }
  empty.hidden = true;
  /* b-979：恢复 0 实验项目的「新建实验…」空态（6eecc28 语义）。但不把树清空——
     b-978 的「新建实验 → 从示例开始」要在 0 实验项目的「实验」分组上右键，
     清空森林会掐掉这条入口（browser_check check_sample_copy_dialog 实测）。 */
  treeEmpty.hidden = Boolean((app.state.exps || []).length);
  const { platesByExp, unlinkedPlates, latestCalc, recordsByExp, recordGroups, assetLibrary } = await collectTreeData();
  if (latestCalc) $('status-calc').textContent = `calc_version ${latestCalc}`;
  if (!shell.projects.length && !(await loadProjects()).length) {
    /* 注册表不可用时退化为当前项目单节点，树仍可用。 */
    shell.projects = [{ path: app.state.project, name: app.state.project, exists: true }];
  }
  /* 活动项目的 study_id / 试剂 / 素材以 shell.projectData 为准（注册表摘要不含这些）。 */
  const projects = shell.projects.map((item) => (
    item.path === app.state.project && shell.projectData
      ? {
          ...item,
          study_id: shell.projectData.study_id || item.study_id,
          reagents: shell.projectData.reagents || [],
          assets: shell.projectData.assets || [],
        }
      : item
  ));
  /* b-1088：静态 contributions.tree + 动态 tree provider 进入同一棵树；
     provider 失败已逐个隔离（console.warn），不阻断树渲染。 */
  const treeContext = buildContext();
  const treeContributions = await resolveTreeContributions(treeContext);
  const nodes = buildForest(
    {
      projects,
      activePath: app.state.project,
      experiments: app.state.exps,
      platesByExp,
      unlinkedPlates,
      experimentTypes: app.state.experimentTypes,
      labels: app.state.labels,
      recordsByExp,
      recordGroups,
      assetLibrary,
    },
    { contributions: treeContributions, context: treeContext },
  );
  shell.treeNodes = nodes;
  const visible = filterTree(nodes, shell.filter);
  renderTree($('tree'), visible, {
    expanded: shell.expanded,
    selectedId: shell.selectedNodeId,
    currentId: currentTreeId(),
    onActivate: handleNodeActivate,
    onToggle: handleNodeToggle,
    onContext: showContextMenu,
  });
}

function handleNodeToggle(node) {
  if (shell.expanded.has(node.id)) {
    shell.expanded.delete(node.id);
  } else {
    shell.expanded.add(node.id);
    /* b-1543：展开素材分组时把三类一并展开（素材节点直接可见；类别仍可单独收起）。 */
    if (node.kind === 'assets') {
      const prefix = treePrefix(app.state.project || '');
      ASSET_CATEGORIES.forEach((category) => shell.expanded.add(`${prefix}assets:category:${category}`));
    }
  }
  refreshTree();
  persistTree();
}

/** 当前上下文：菜单、工具条、右键菜单共用同一判据。 */
function buildContext(overrides) {
  const extra = overrides || {};
  const expId = extra.exp !== undefined ? extra.exp : app.state.exp;
  const exps = app.state.exps || [];
  const plate = extra.plate !== undefined ? extra.plate : app.state.plate;
  const currentPlate = plate && plate === app.state.plate;
  return {
    project: Boolean(app.state.project),
    exp: expId,
    hasCalculator: hasCalculator(exps, expId),
    planReady: Boolean(expId && app.state.reagentPlanExp === expId),
    plate,
    plateHasGroups: Boolean(currentPlate && (app.state.groups || []).length),
    selected: Boolean(expId || plate),
  };
}

function disabledReason(reason) {
  return term(`shell.disabled.${reason}`, '当前不可用');
}

/** 按上下文刷新菜单 / 工具条的禁用态；切换视图时立即调用。 */
export function applyMenuContext() {
  const items = document.querySelectorAll('[data-context]');
  if (!items.length) return;
  const ctx = buildContext();
  items.forEach((el) => {
    if (el.dataset.baseTitle === undefined) el.dataset.baseTitle = el.getAttribute('title') || '';
    const result = evaluateContext(el.dataset.context, ctx);
    el.disabled = !result.enabled;
    el.setAttribute('aria-disabled', result.enabled ? 'false' : 'true');
    if (result.enabled) {
      delete el.dataset.contextReason;
      el.title = el.dataset.baseTitle;
    } else {
      el.dataset.contextReason = result.reason;
      el.title = disabledReason(result.reason);
    }
  });
}

/** 树里只是「分组展开」的节点 kind，不打开视图。 */
const TREE_GROUP_KINDS = new Set([
  'projects',
  'project',
  'projects_other',
  'experiments',
  'plates',
  'reagents',
  'assets',
  'exposure_group',
  /* b-1512：实验父节点只负责展开 / 折叠，实验概览改由首位子节点打开。 */
  'experiment',
  /* b-1535：记录归类文件夹节点只负责展开 / 折叠。 */
  'record_group',
  /* b-1545：实验记录节点本身只负责展开 / 折叠，概览改由首位子节点打开。 */
  'records_entry',
  /* b-1543：素材库类别 / 归类文件夹节点只负责展开 / 折叠。 */
  'asset_category',
  'asset_folder',
  /* b-1569：项目级「未挂接板」分组只负责展开 / 折叠。 */
  'unlinked_plates',
]);

/** 树节点激活的宿主上下文（b-522）：节点 → 视图的分派来自描述符。 */
function treeHost(desc, forceNew) {
  return {
    app,
    shell,
    forceNew,
    viewId: desc ? desc.id : null,
    navToken: () => shell.navToken,
    selectExperiment,
    openBoard,
    openUnlinkedPlate,
    activateSelf: (options) => activateView(desc.id, options),
  };
}

async function handleNodeActivate(node, event) {
  shell.selectedNodeId = node.id;
  /* b-979：选中态同时留节点对象——重命名 / 显示所在文件夹按它取 kind / expId / plateId。 */
  shell.selectedNode = node;
  const forceNew = Boolean(event && (event.ctrlKey || event.metaKey || event.button === 1));
  if (node.disabled) {
    app.notify(app.msg('shell.l825_0', { label: node.label }));
    return;
  }
  /* b-976：点非活动项目节点 = 切换项目（复用 openProjectFlow，含脏值确认）。 */
  if (node.kind === 'project' && node.projectPath && node.projectPath !== app.state.project) {
    await openProjectFlow(node.projectPath);
    return;
  }
  if (TREE_GROUP_KINDS.has(node.kind)) {
    handleNodeToggle(node);
    return;
  }
  if (node.kind === 'empty') {
    activateView(hasView(node.emptyFor) ? node.emptyFor : 'reagents', { forceNew });
    return;
  }
  /* b-1088：树贡献节点（contributions.tree / provider）走 opens=view 或 command。 */
  if (node.contributed) {
    if (node.command) {
      executeCommandById(node.command, event);
      return;
    }
    if (node.opens) {
      activateView(node.opens, forceNew ? { forceNew: true } : undefined);
      return;
    }
  }
  const desc = viewForTreeKind(node.kind);
  if (desc && desc.tree && desc.tree.activate) {
    await desc.tree.activate(node, treeHost(desc, forceNew));
  }
}

/** 切换当前实验：清掉与该实验绑定的设计 / 计划 / 板组缓存。 */
function selectExperiment(expId) {
  if (app.state.exp !== expId) {
    app.state.reagentPlanExp = null;
    app.state.groups = [];
    shell.overviewDetail = null;
    shell.designDetail = null;
  }
  app.state.exp = expId;
  const select = $('board-exp');
  if (select) select.value = expId;
  /* 切实验后右栏若正停在运行记录就刷新；面板收起 / 别的页签由打开时再拉。 */
  refreshRunsOnExperimentChange();
  updateStatus();
  applyMenuContext();
}

async function openBoard(expId, plateId, options) {
  const token = shell.navToken;
  const forceNew = Boolean(options && options.forceNew);
  shell.selectedNodeId = `${treePrefix(app.state.project || '')}exp:${expId}:plate:${plateId}`;
  /* b-979：程序化打开板时也维护节点对象，重命名才能命中板而不是实验。 */
  shell.selectedNode = {
    id: shell.selectedNodeId,
    kind: 'plate',
    expId,
    plateId,
  };
  if (app.state.exp !== expId) {
    app.state.reagentPlanExp = null;
    shell.overviewDetail = null;
    shell.designDetail = null;
  }
  await app.activateExperiment(expId, plateId);
  if (shell.navToken !== token) return;
  activateView('board', {
    forceNew,
    exp: expId,
    plate: plateId,
    history: options && options.history,
  });
  persist({ last_editor: 'board', last_board: { exp: expId, plate: plateId } });
  await refreshTree();
}

/* b-1569：打开未挂接板（无 expId 节点）——板编辑器以当前活动实验为上下文按板 id 读取；
 * 项目没有实验时提示先新建实验（board_data 需要实验上下文）。 */
async function openUnlinkedPlate(plateId, options) {
  const exps = app.state.exps || [];
  const expId = (app.state.exp && exps.some((item) => item.exp_id === app.state.exp))
    ? app.state.exp
    : (exps[0] ? exps[0].exp_id : null);
  if (!expId) {
    app.notify(app.msg('shell.app.plate_open_need_exp'));
    return;
  }
  const token = shell.navToken;
  const forceNew = Boolean(options && options.forceNew);
  if (app.state.exp !== expId) {
    app.state.reagentPlanExp = null;
    shell.overviewDetail = null;
    shell.designDetail = null;
  }
  await app.activateExperiment(expId, plateId);
  if (shell.navToken !== token) return;
  activateView('board', {
    forceNew,
    exp: expId,
    plate: plateId,
  });
  persist({ last_editor: 'board', last_board: { exp: expId, plate: plateId } });
  await refreshTree();
}

/* ---------------- 树节点上下文菜单 ---------------- */
function closeContextMenu() {
  const menu = $('tree-menu');
  menu.hidden = true;
  menu.innerHTML = '';
}

function setExperiment(expId) {
  selectExperiment(expId);
  app.loadPlates();
}

/* 内置右键菜单项（b-545 / P7b）：菜单来源是注册表，插件经 plugin_api 注册同一张表。
 * run 收 node（菜单打开时就确定节点，点击时宿主再传回来）；label 是术语 code，
 * fallback 是术语缺失时的兜底。 */
function collapseTree() {
  const prefix = treePrefix(app.state.project || '');
  shell.expanded = new Set(['projects', `${prefix}project`, `${prefix}group:experiments`]);
  refreshTree();
  persistTree();
}

/* b-1535：实验记录归类文件夹（右击「实验记录」节点新建；右击记录节点归入 / 移出）。 */
function promptNewRecordGroup(node) {
  if (!node || !node.expId) return;
  app.openRenameDialog('record_group_new', node.expId, '');
}
function promptRenameRecordGroup(node) {
  if (!node || !node.groupId) return;
  app.openRenameDialog('record_group', node.groupId, node.label || '');
}
async function postRecordGroup(payload) {
  const body = await app.api('/api/record-groups', app.postOptions({
    path: app.state.project,
    ...payload,
  }));
  await refreshTree();
  return body && body.data;
}
async function createRecordGroup(expId, name) {
  return postRecordGroup({ action: 'create', experiment: expId, name });
}
async function renameRecordGroup(groupId, name) {
  return postRecordGroup({ action: 'rename', group_id: groupId, name });
}
async function deleteRecordGroup(groupId) {
  return postRecordGroup({ action: 'delete', group_id: groupId });
}
async function assignRecordToGroup(recordId, groupId) {
  return postRecordGroup({ action: 'assign', record_id: recordId, group_id: groupId || '' });
}
app.registerRenameHandler('record_group_new', (target, value) => createRecordGroup(target.id, value));
app.registerRenameHandler('record_group', (target, value) => renameRecordGroup(target.id, value));
registerContextMenuItem({
  id: 'tree.records.new_group',
  kind: 'records_entry',
  label: 'records.group.new',
  fallback: '新建归类',
  token: 'project',
  run: (node) => promptNewRecordGroup(node),
});
registerContextMenuItem({
  id: 'tree.record_group.rename',
  kind: 'record_group',
  label: 'shell.action.rename',
  fallback: '重命名',
  token: 'project',
  run: (node) => promptRenameRecordGroup(node),
});
registerContextMenuItem({
  id: 'tree.record_group.delete',
  kind: 'record_group',
  label: 'records.group.delete',
  fallback: '删除归类',
  token: 'project',
  run: (node) => {
    if (!node || !node.groupId) return;
    app.askConfirm(
      '删除这个归类文件夹？其中的记录回到未分类，记录本身不会删除。',
      async () => {
        app.closeConfirm();
        await deleteRecordGroup(node.groupId);
      },
      { okText: term('records.group.delete', '删除归类'), focusCancel: true },
    );
  },
});

/* b-1543：记录归类文件夹快捷上移 / 下移（与拖拽排序等价）。 */
function recordGroupsForExperiment(expId) {
  return ((shell.recordGroups && shell.recordGroups.groups) || [])
    .filter((group) => group.experiment === expId)
    .slice()
    .sort((a, b) => (a.order || 0) - (b.order || 0));
}
function recordGroupCanMove(node, delta) {
  if (!node || !node.groupId) return false;
  const groups = recordGroupsForExperiment(node.expId);
  const index = groups.findIndex((group) => group.id === node.groupId);
  if (index < 0) return false;
  const next = index + delta;
  return next >= 0 && next < groups.length;
}
async function moveRecordGroupBy(node, delta) {
  if (!recordGroupCanMove(node, delta)) return;
  const groups = recordGroupsForExperiment(node.expId);
  const index = groups.findIndex((group) => group.id === node.groupId);
  const ids = groups.map((group) => group.id);
  const [moved] = ids.splice(index, 1);
  ids.splice(index + delta, 0, moved);
  await postRecordGroup({ action: 'reorder', experiment: node.expId, ids });
}
registerContextMenuItem({
  id: 'tree.record_group.move_up',
  kind: 'record_group',
  label: '上移',
  fallback: '上移',
  token: 'project',
  disabled: (node) => !recordGroupCanMove(node, -1),
  run: (node) => moveRecordGroupBy(node, -1),
});
registerContextMenuItem({
  id: 'tree.record_group.move_down',
  kind: 'record_group',
  label: '下移',
  fallback: '下移',
  token: 'project',
  disabled: (node) => !recordGroupCanMove(node, 1),
  run: (node) => moveRecordGroupBy(node, 1),
});

/* b-1543：项目素材库 — 归类 / 别名 / 移出（sidecar asset_folders.json）。 */
function assetFoldersForCategory(category) {
  return ((shell.assetLibrary && shell.assetLibrary.folders) || [])
    .filter((folder) => folder.category === category)
    .slice()
    .sort((a, b) => ((a.order || 0) - (b.order || 0)) || String(a.id).localeCompare(String(b.id)));
}
async function postAssetFolder(payload) {
  const body = await app.api('/api/assets/folders', app.postOptions({
    path: app.state.project,
    ...payload,
  }));
  await refreshTree();
  if (shell.activeView === 'assets') await renderAssetList();
  return body && body.data;
}
async function createAssetFolder(category, name) {
  return postAssetFolder({ action: 'create', category, name });
}
async function renameAssetFolder(folderId, name) {
  return postAssetFolder({ action: 'rename', folder_id: folderId, name });
}
async function deleteAssetFolder(folderId) {
  return postAssetFolder({ action: 'delete', folder_id: folderId });
}
async function assignAssetToFolder(assetPath, folderId) {
  return postAssetFolder({ action: 'assign', asset_path: assetPath, folder_id: folderId || '' });
}
async function renameAssetAlias(assetPath, alias) {
  return postAssetFolder({ action: 'alias', asset_path: assetPath, alias });
}
async function removeAssetFromLibrary(assetPath) {
  return postAssetFolder({ action: 'remove', asset_path: assetPath });
}
async function reorderAssetFolders(category, ids) {
  return postAssetFolder({ action: 'reorder', category, ids });
}
function promptNewAssetFolder(node) {
  if (!node || !node.category) return;
  app.openRenameDialog('asset_folder_new', node.category, '');
}
function promptRenameAssetFolder(node) {
  if (!node || !node.folderId) return;
  app.openRenameDialog('asset_folder', node.folderId, node.label || '');
}
function promptRenameAsset(node) {
  if (!node || !node.assetPath) return;
  const library = shell.assetLibrary || { assets: [] };
  const item = (library.assets || []).find((asset) => asset.path === node.assetPath);
  const current = item ? (item.alias || item.name || '') : (node.label || '');
  app.openRenameDialog('asset_alias', node.assetPath, current);
}
function assetFolderCanMove(node, delta) {
  if (!node || !node.folderId) return false;
  const folders = assetFoldersForCategory(node.category);
  const index = folders.findIndex((folder) => folder.id === node.folderId);
  if (index < 0) return false;
  const next = index + delta;
  return next >= 0 && next < folders.length;
}
async function moveAssetFolderBy(node, delta) {
  if (!assetFolderCanMove(node, delta)) return;
  const folders = assetFoldersForCategory(node.category);
  const index = folders.findIndex((folder) => folder.id === node.folderId);
  const ids = folders.map((folder) => folder.id);
  const [moved] = ids.splice(index, 1);
  ids.splice(index + delta, 0, moved);
  await reorderAssetFolders(node.category, ids);
}
app.registerRenameHandler('asset_folder_new', (target, value) => createAssetFolder(target.id, value));
app.registerRenameHandler('asset_folder', (target, value) => renameAssetFolder(target.id, value));
app.registerRenameHandler('asset_alias', (target, value) => renameAssetAlias(target.id, value));
registerContextMenuItem({
  id: 'tree.asset_category.new_folder',
  kind: 'asset_category',
  label: 'records.group.new',
  fallback: '新建归类',
  token: 'project',
  run: (node) => promptNewAssetFolder(node),
});
registerContextMenuItem({
  id: 'tree.asset_folder.rename',
  kind: 'asset_folder',
  label: 'shell.action.rename',
  fallback: '重命名',
  token: 'project',
  run: (node) => promptRenameAssetFolder(node),
});
registerContextMenuItem({
  id: 'tree.asset_folder.delete',
  kind: 'asset_folder',
  label: 'records.group.delete',
  fallback: '删除归类',
  token: 'project',
  run: (node) => {
    if (!node || !node.folderId) return;
    app.askConfirm(
      '删除这个素材归类文件夹？其中的素材回到未归类，素材本身不会被移出或删除。',
      async () => {
        app.closeConfirm();
        await deleteAssetFolder(node.folderId);
      },
      { okText: term('records.group.delete', '删除归类'), focusCancel: true },
    );
  },
});
registerContextMenuItem({
  id: 'tree.asset_folder.move_up',
  kind: 'asset_folder',
  label: '上移',
  fallback: '上移',
  token: 'project',
  disabled: (node) => !assetFolderCanMove(node, -1),
  run: (node) => moveAssetFolderBy(node, -1),
});
registerContextMenuItem({
  id: 'tree.asset_folder.move_down',
  kind: 'asset_folder',
  label: '下移',
  fallback: '下移',
  token: 'project',
  disabled: (node) => !assetFolderCanMove(node, 1),
  run: (node) => moveAssetFolderBy(node, 1),
});
registerContextMenuItem({
  id: 'tree.asset.rename',
  kind: 'asset',
  label: 'shell.action.rename',
  fallback: '重命名',
  token: 'project',
  run: (node) => promptRenameAsset(node),
});
registerContextMenuItem({
  id: 'tree.asset.reveal',
  kind: 'asset',
  label: 'shell.action.reveal',
  fallback: '在文件夹中显示',
  token: 'project',
  run: (node) => app.revealInFileManager(node.assetPath || ''),
});
registerContextMenuItem({
  id: 'tree.asset.remove',
  kind: 'asset',
  label: '移出素材库',
  fallback: '移出素材库',
  token: 'project',
  run: (node) => {
    if (!node || !node.assetPath) return;
    app.askConfirm(
      '把这个素材移出素材库？只从素材库列表与树隐藏，磁盘文件不会删除，已引用它的记录不受影响。',
      async () => {
        app.closeConfirm();
        await removeAssetFromLibrary(node.assetPath);
      },
      { okText: '移出素材库', focusCancel: true },
    );
  },
});

registerContextMenuItem({
  id: 'tree.project.new_experiment',
  kind: 'project',
  label: 'shell.action.new_experiment',
  fallback: '新建实验',
  token: 'project',
  run: () => app.openExperimentDialog(),
});
registerContextMenuItem({
  id: 'tree.project.open_folder',
  kind: 'project',
  label: 'shell.action.open_folder',
  fallback: '打开文件夹',
  token: 'always',
  run: () => openOpenDialog(),
});
registerContextMenuItem({
  id: 'tree.project.close',
  kind: 'project',
  label: 'shell.action.close_project',
  fallback: '关闭项目',
  token: 'project',
  run: () => closeProject(),
});
registerContextMenuItem({
  id: 'tree.project.reveal',
  kind: 'project',
  label: 'shell.action.reveal',
  fallback: '在文件夹中显示',
  token: 'project',
  run: () => app.revealInFileManager(''),
});
registerContextMenuItem({
  id: 'tree.project.collapse',
  kind: 'project',
  label: 'shell.action.collapse_all',
  fallback: '折叠全部',
  token: 'project',
  run: () => collapseTree(),
});
registerContextMenuItem({
  id: 'tree.experiments.new_experiment',
  kind: 'experiments',
  label: 'shell.action.new_experiment',
  fallback: '新建实验',
  token: 'project',
  run: () => app.openExperimentDialog(),
});
registerContextMenuItem({
  id: 'tree.experiment.new_plate',
  kind: 'experiment',
  label: 'shell.action.new_plate',
  fallback: '新建板',
  token: 'project',
  run: (node) => {
    setExperiment(node.expId);
    app.openPlateDialog();
  },
});
registerContextMenuItem({
  id: 'tree.experiment.attach_plate',
  kind: 'experiment',
  label: 'shell.action.attach_plate',
  fallback: '挂接已有板',
  token: 'project',
  run: (node) => app.openAttachDialog(node.expId),
});
registerContextMenuItem({
  id: 'tree.experiment.reagent',
  kind: 'experiment',
  label: 'shell.action.reagent',
  fallback: '计算试剂',
  token: 'calculator',
  run: (node) => {
    setExperiment(node.expId);
    activateView('reagent', { forceNew: true });
  },
});
registerContextMenuItem({
  id: 'tree.experiment.run',
  kind: 'experiment',
  label: 'shell.action.run',
  fallback: '运行',
  token: 'experiment',
  run: (node) => app.runExperiment(node.expId),
});
registerContextMenuItem({
  id: 'tree.experiment.rename',
  kind: 'experiment',
  label: 'shell.action.rename',
  fallback: '重命名',
  token: 'selected',
  run: (node) => app.openRenameDialog('experiment', node.expId, node.label),
});
registerContextMenuItem({
  id: 'tree.experiment.delete',
  kind: 'experiment',
  label: 'shell.action.delete_experiment',
  fallback: '删除实验…',
  token: 'experiment',
  run: (node) => app.openDeleteExperimentDialog(node.expId),
});
registerContextMenuItem({
  id: 'tree.experiment.reveal',
  kind: 'experiment',
  label: 'shell.action.reveal',
  fallback: '在文件夹中显示',
  token: 'project',
  run: (node) => app.revealInFileManager(node.file || ''),
});
registerContextMenuItem({
  id: 'tree.plate.new_plate',
  kind: 'plate',
  label: 'shell.action.new_plate',
  fallback: '新建板',
  token: 'project',
  run: (node) => {
    /* b-643：作用于板所属实验（不是当前选中实验）。 */
    setExperiment(node.expId);
    app.openPlateDialog();
  },
});
registerContextMenuItem({
  id: 'tree.plate.open_board',
  kind: 'plate',
  label: 'shell.action.open_board',
  fallback: '打开板编辑器',
  token: 'project',
  run: (node) => openBoard(node.expId, node.plateId, { forceNew: true }),
});
registerContextMenuItem({
  id: 'tree.plate.rename',
  kind: 'plate',
  label: 'shell.action.rename',
  fallback: '重命名',
  token: 'selected',
  run: (node) => app.openRenameDialog('plate', node.plateId, node.label),
});
registerContextMenuItem({
  id: 'tree.plate.export_csv',
  kind: 'plate',
  label: 'shell.action.export_csv',
  fallback: '导出7列CSV',
  token: 'plate_groups',
  run: (node) => app.exportPlateCsv(node.expId, node.plateId),
});
registerContextMenuItem({
  id: 'tree.plate.export_svg',
  kind: 'plate',
  label: 'shell.action.export_svg',
  fallback: '导出 SVG',
  token: 'plate',
  run: (node) => app.exportPlateSvg(node.expId, node.plateId),
});
registerContextMenuItem({
  id: 'tree.plate.export_labels',
  kind: 'plate',
  label: 'shell.action.export_labels',
  fallback: '导出标签映射',
  token: 'plate',
  run: (node) => app.exportPlateLabels(node.expId, node.plateId),
});
registerContextMenuItem({
  id: 'tree.plate.detach',
  kind: 'plate',
  label: 'shell.action.detach',
  fallback: '从实验移出',
  token: 'plate',
  run: (node) => app.detachPlateFromExperiment(node.expId, node.plateId),
});
/* b-1569：项目级未挂接板节点右键「挂接到实验…」（只列声明 plates 步骤的实验）。 */
registerContextMenuItem({
  id: 'tree.unlinked_plate.attach',
  kind: 'unlinked_plate',
  label: 'shell.action.attach_to_experiment',
  fallback: '挂接到实验…',
  token: 'project',
  run: (node) => app.openAttachToExperimentDialog(node.plateId),
});

function showContextMenu(node, event) {
  /* b-976：非活动项目节点只有「点击切换」一个动作，不套用活动项目的右键菜单。 */
  if (node.kind === 'project' && node.projectPath && node.projectPath !== app.state.project) {
    closeContextMenu();
    return;
  }
  let actions = contextItemsFor(node.kind);
  /* b-1535：记录节点右键——按实验归类动态列出「归入归类」/「移出归类」。 */
  if (node.kind === 'record_entry' && node.recordId) {
    const groups = ((shell.recordGroups && shell.recordGroups.groups) || [])
      .filter((group) => group.experiment === node.expId)
      .slice()
      .sort((a, b) => (a.order || 0) - (b.order || 0));
    const assignments = (shell.recordGroups && shell.recordGroups.assignments) || {};
    const current = assignments[node.recordId] || '';
    actions = actions.concat(
      groups.map((group) => ({
        label: `归入「${group.name}」`,
        fallback: `归入「${group.name}」`,
        token: 'project',
        run: () => assignRecordToGroup(node.recordId, group.id),
      })),
      current
        ? [{
            label: 'records.group.unassign',
            fallback: '移出归类',
            token: 'project',
            run: () => assignRecordToGroup(node.recordId, ''),
          }]
        : [],
    );
  }
  /* b-1543：素材节点右键——按类别动态列出「归入归类」/「移出归类」。 */
  if (node.kind === 'asset' && node.assetPath) {
    const category = node.category || assetCategoryOf(node.assetPath);
    const folders = assetFoldersForCategory(category);
    const current = node.folderId || '';
    actions = actions.concat(
      folders.map((folder) => ({
        label: `归入「${folder.name}」`,
        fallback: `归入「${folder.name}」`,
        token: 'project',
        run: () => assignAssetToFolder(node.assetPath, folder.id),
      })),
      current
        ? [{
            label: 'records.group.unassign',
            fallback: '移出归类',
            token: 'project',
            run: () => assignAssetToFolder(node.assetPath, ''),
          }]
        : [],
    );
  }
  const menu = $('tree-menu');
  menu.innerHTML = '';
  if (!actions.length) {
    closeContextMenu();
    return;
  }
  const ctx = buildContext({
    exp: node.expId || app.state.exp,
    plate: node.plateId || app.state.plate,
  });
  actions.forEach((action) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.setAttribute('role', 'menuitem');
    button.textContent = term(action.label, action.fallback || action.label);
    const state = evaluateContext(action.token || 'always', ctx);
    const extraDisabled = typeof action.disabled === 'function' && action.disabled(node);
    if (!state.enabled || extraDisabled) {
      button.disabled = true;
      button.setAttribute('aria-disabled', 'true');
      button.title = !state.enabled
        ? disabledReason(state.reason)
        : button.textContent;
    }
    button.addEventListener('click', async () => {
      if (button.disabled) return;
      closeContextMenu();
      await action.run(node);
    });
    menu.appendChild(button);
  });
  menu.style.left = `${event.clientX}px`;
  menu.style.top = `${event.clientY}px`;
  menu.hidden = false;
}

/* ---------------- 概览 / 项目信息 / 实验设计 / 运行记录 ---------------- */
function metaRows(target, rows) {
  target.innerHTML = '';
  rows.forEach(([key, value]) => {
    const dt = document.createElement('dt');
    dt.textContent = key;
    const dd = document.createElement('dd');
    dd.textContent = value == null || value === '' ? '—' : String(value);
    target.appendChild(dt);
    target.appendChild(dd);
  });
}

function shortTime(value) {
  if (!value) return '—';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const pad = (n) => String(n).padStart(2, '0');
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

function humanValue(value) {
  if (value == null || value === '') return '—';
  if (typeof value === 'object') {
    if (value.name) return String(value.name);
    const parts = Object.entries(value).map(([key, item]) => `${key}: ${item}`);
    return parts.length ? parts.join(' · ') : '—';
  }
  return String(value);
}

function expName(expId) {
  const exp = (app.state.exps || []).find((item) => item.exp_id === expId);
  return exp ? exp.title || exp.exp_id : expId || '';
}

function setTabTitle(view, text) {
  const tab =
    shell.tabs.find((item) => item.id === shell.activeTabId && item.view === view) ||
    shell.tabs.find((item) => item.view === view);
  if (tab) {
    tab.title = text;
    renderTabs();
  }
}

async function renderOverview() {
  const empty = $('overview-empty');
  const content = $('overview-content');
  const expId = app.state.exp;
  const exp = (app.state.exps || []).find((item) => item.exp_id === expId);
  const title = viewTitle('overview');
  $('overview-title').textContent = expId ? `${title} · ${expName(expId)}` : title;
  setTabTitle('overview', $('overview-title').textContent);
  if (!app.state.project || !exp) {
    empty.hidden = false;
    content.hidden = true;
    shell.overviewDetail = null;
    return;
  }
  empty.hidden = true;
  content.hidden = false;
  const summary = $('overview-summary');
  if (!summary) return;
  try {
    /* b-1092：概览设计数据经 design.read 服务读取（快照保留 detail 兼容字段）。 */
    const [detail, runsBody] = await Promise.all([
      getService('design.read').getDesign(expId, { path: app.state.project }),
      app.api(app.withQuery('/api/runs', { path: app.state.project, exp: expId })).catch(() => null),
    ]);
    shell.overviewDetail = detail;
    const plates = (detail.plates || []).map((plate) => plate.name || plate.id);
    metaRows(summary, [
      [term('shell.overview.goal', '实验目的'), app.experimentTypeLabel(detail.goal)],
      [term('shell.overview.title', '标题'), detail.title],
      [term('shell.overview.units', '实验单元数'), detail.units],
      [term('shell.overview.technical', '技术重复数'), detail.technical],
      [term('shell.overview.biological', '生物学重复数'), detail.biological],
      [term('shell.overview.indicators', '检测指标'), (detail.selected || []).join(' / ')],
      [term('shell.overview.plates', '板列表'), plates.join('、')],
    ]);
    appendRunRow(summary, expId, runsBody ? runsBody.data || [] : []);
  } catch (err) {
    app.handleError(err);
  }
  updateStatus();
  applyMenuContext();
}

/** 运行记录收成信息表的一行：摘要 + 可点入口（b-388）。 */
function appendRunRow(summary, expId, runs) {
  const dt = document.createElement('dt');
  dt.textContent = term('shell.overview.runs', '运行记录');
  const dd = document.createElement('dd');
  dd.id = 'overview-runs-line';
  const info = runSummary(runs);
  if (info) {
    const text = document.createElement('span');
    text.textContent = app.msg('shell.l1200_0', { count: info.count, latest: shortTime(info.latest), calc: info.calc });
    dd.appendChild(text);
  } else {
    const text = document.createElement('span');
    text.textContent = term('shell.overview.runs_none', '暂无');
    dd.appendChild(text);
  }
  const action = document.createElement('button');
  action.type = 'button';
  action.className = 'link-btn';
  if (info) {
    action.textContent = term('shell.overview.runs_open', '查看明细');
    /* b-1512：不再展开右栏，改为展开底栏并切到「运行记录」页签。 */
    action.addEventListener('click', () => openPanelRuns());
  } else {
    action.textContent = term('shell.overview.runs_start', '运行');
    action.addEventListener('click', () => app.runExperiment(expId));
  }
  dd.appendChild(action);
  summary.appendChild(dt);
  summary.appendChild(dd);
}

/* b-759：背景 / 立足点的结构化四子项（各自可选；选型只记在界面层）。 */
const PROJECT_BACKGROUND_KEYS = [
  'problem',
  'objective',
  'hypothesis',
  'assessment_endpoints',
];

const PROJECT_BLOCKS = {
  background: {
    get label() { return term('shell.project.background'); },
    get hint() { return app.msg('shell.project.background_hint'); },
  },
  rationale: {
    get label() { return term('shell.project.stance'); },
    get hint() { return app.msg('shell.project.stance_hint'); },
  },
};

/** 从契约值 + extras 暂存槽还原两种形态；当前形态按契约里实际存的类型判别。
 *  主字段为空（None / ''）但 alt 是字符串时也回显 alt——否则前端显示空，
 *  下一次保存会把那段自由文本清掉（b-766 甲2）。 */
export function projectBlockState(value, alt) {
  if (value && typeof value === 'object') {
    return {
      mode: 'structured',
      structured: { ...value },
      text: typeof alt === 'string' ? alt : '',
    };
  }
  let text = typeof value === 'string' ? value : '';
  if (!text && typeof alt === 'string') text = alt;
  return {
    mode: 'text',
    text,
    structured: alt && typeof alt === 'object' ? { ...alt } : {},
  };
}

function projectField(labelText, control, hintText) {
  const field = document.createElement('div');
  field.className = 'field';
  const label = document.createElement('label');
  if (control.id) label.htmlFor = control.id;
  label.textContent = labelText;
  const hint = document.createElement('p');
  hint.className = 'hint';
  hint.textContent = hintText || '';
  field.appendChild(label);
  field.appendChild(control);
  field.appendChild(hint);
  return field;
}

function captureProjectBlock(key) {
  const state = shell.projectEdit && shell.projectEdit[key];
  if (!state) return;
  if (state.mode === 'structured') {
    const values = {};
    document.querySelectorAll(`#project-${key}-body [data-bg-key]`).forEach((input) => {
      const value = input.value.trim();
      if (value) values[input.dataset.bgKey] = value;
    });
    state.structured = values;
  } else {
    const area = $(`project-${key}-text`);
    state.text = area ? area.value : '';
  }
}

function renderProjectBlockBody(key) {
  const state = shell.projectEdit && shell.projectEdit[key];
  const body = $(`project-${key}-body`);
  if (!state || !body) return;
  body.innerHTML = '';
  if (state.mode === 'structured') {
    PROJECT_BACKGROUND_KEYS.forEach((sub) => {
      const input = document.createElement('input');
      input.type = 'text';
      input.id = `project-${key}-${sub}`;
      input.dataset.bgKey = sub;
      input.value = state.structured[sub] || '';
      body.appendChild(projectField(app.opt('shell.project_block', sub), input, app.term('shell.l1305_0')));
    });
  } else {
    const area = document.createElement('textarea');
    area.id = `project-${key}-text`;
    area.rows = 3;
    area.value = state.text || '';
    body.appendChild(projectField(app.term('shell.l1312_0'), area, app.term('shell.l1312_1')));
  }
}

function buildProjectBlock(key) {
  const meta = PROJECT_BLOCKS[key];
  const wrap = document.createElement('div');
  wrap.className = 'field';
  const label = document.createElement('label');
  label.htmlFor = `project-${key}-mode`;
  label.textContent = meta.label;
  const mode = document.createElement('select');
  mode.id = `project-${key}-mode`;
  ['text', 'structured'].forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = app.opt('shell.section_type', value);
    mode.appendChild(option);
  });
  mode.value = shell.projectEdit[key].mode;
  mode.addEventListener('change', () => {
    captureProjectBlock(key);
    shell.projectEdit[key].mode = mode.value;
    renderProjectBlockBody(key);
  });
  const body = document.createElement('div');
  body.id = `project-${key}-body`;
  const hint = document.createElement('p');
  hint.className = 'hint';
  hint.textContent = meta.hint;
  wrap.appendChild(label);
  wrap.appendChild(mode);
  wrap.appendChild(body);
  wrap.appendChild(hint);
  return wrap;
}

async function fillProjectEntities(selectedId) {
  const select = $('project-field-compound-entity');
  if (!select) return;
  select.innerHTML = '';
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = app.term('shell.l1358_0');
  select.appendChild(blank);
  if (app.state.project) {
    try {
      /* b-1092：项目受试物关联下拉经 compound.library 服务读取。 */
      const rows = await getService('compound.library').list({
        path: app.state.project,
        q: '',
      });
      (rows || []).forEach((item) => {
        const option = document.createElement('option');
        option.value = item.id;
        const name = item.name || {};
        option.textContent = name.zh || name.en || item.id;
        select.appendChild(option);
      });
    } catch (err) {
      /* 化合物库不可用时仍可保存项目，只是不能重新关联。 */
    }
  }
  /* 已关联但当前库里没有（如已归档）时保留该值，避免保存时被静默清掉。 */
  if (selectedId) {
    const known = Array.from(select.options).some((option) => option.value === selectedId);
    if (!known) {
      const option = document.createElement('option');
      option.value = selectedId;
      option.textContent = selectedId;
      select.appendChild(option);
    }
  }
  select.value = selectedId || '';
}

/** b-817：项目页脏值判定用的规范化快照。
 *
 *  服务端可能缺字段、给 `null` / `undefined`，而表单里显示的是空串 `''`；保存时
 *  又统一 `trim()`（`collectProjectPayload`）。这里把两条路径规整成同一形状：
 *  文本一律 `String(value ?? '')`，标量再 `trim()`；结构化块只保留非空子项并按
 *  键名排序。这样「什么都没改」时表单值必定等于按同一规则得到的基线，不产生假阳性。
 */
export function normalizeProjectFields(fields) {
  const source = fields || {};
  const text = (value) => String(value == null ? '' : value).trim();
  const block = (value) => {
    const state = value || {};
    const raw = state.structured || {};
    const structured = {};
    Object.keys(raw)
      .sort()
      .forEach((key) => {
        const item = text(raw[key]);
        if (item) structured[key] = item;
      });
    return {
      mode: state.mode === 'structured' ? 'structured' : 'text',
      /* 自由文本按保存口径保留原文（不 trim），只把缺值归一成 ''。 */
      text: String(state.text == null ? '' : state.text),
      structured,
    };
  };
  return {
    study_id: text(source.study_id),
    title: text(source.title),
    purpose: text(source.purpose),
    compound_name: text(source.compound_name),
    compound_entity: text(source.compound_entity),
    ethics: text(source.ethics),
    site: text(source.site),
    period_start: text(source.period_start),
    period_end: text(source.period_end),
    background: block(source.background),
    rationale: block(source.rationale),
  };
}

/** b-817：两次规范化快照是否有差异（即是否有未保存修改）。 */
export function projectFieldsDirty(baseline, current) {
  return (
    JSON.stringify(normalizeProjectFields(baseline))
    !== JSON.stringify(normalizeProjectFields(current))
  );
}

/** 表单当前值的快照；与 `buildProjectForm` 建立基线时走同一条路径。 */
function projectFormSnapshot() {
  /* 结构化块的值只存在 DOM 里，先按保存时的同一函数收回 `shell.projectEdit`。 */
  captureProjectBlock('background');
  captureProjectBlock('rationale');
  const value = (id) => {
    const el = $(id);
    return el ? el.value : '';
  };
  const blockState = (key) => (shell.projectEdit && shell.projectEdit[key]) || {};
  return normalizeProjectFields({
    study_id: value('project-field-study-id'),
    title: value('project-field-title'),
    purpose: value('project-field-purpose'),
    compound_name: value('project-field-compound-name'),
    compound_entity: value('project-field-compound-entity'),
    ethics: value('project-field-ethics'),
    site: value('project-field-site'),
    period_start: value('project-field-period-start'),
    period_end: value('project-field-period-end'),
    background: blockState('background'),
    rationale: blockState('rationale'),
  });
}

/** b-817：切回本页发现未保存修改 → 先问；不静默覆盖。 */
function askProjectDirtyPrompt() {
  shell.projectDirtyPrompt = true;
  app.askConfirm(
    app.msg('shell.l1468_0')
      + app.msg('shell.l1469_0'),
    () => {
      shell.projectDirtyPrompt = false;
      app.closeConfirm();
      renderProject({ force: true });
    },
    {
      okText: app.msg('shell.l1476_0'),
      cancelText: app.msg('shell.l1477_0'),
      focusCancel: true,
      onCancel: () => {
        shell.projectDirtyPrompt = false;
      },
    },
  );
}

function buildProjectForm(data) {
  const form = $('project-form');
  if (!form) return;
  form.innerHTML = '';
  shell.projectEdit = {
    background: projectBlockState(data.background, data.background_alt),
    rationale: projectBlockState(data.rationale, data.rationale_alt),
  };
  const addText = (key, label, value, hint) => {
    const input = document.createElement('input');
    input.type = 'text';
    input.id = `project-field-${key}`;
    input.value = value == null ? '' : String(value);
    form.appendChild(projectField(label, input, hint));
    return input;
  };
  addText('study-id', term('shell.project.study_id', '研究编号'), data.study_id, '小写字母 / 数字 / 连字符，3–64 字符');
  addText('title', term('shell.project.title', '研究标题'), data.title, '一句话标题');
  const purpose = document.createElement('textarea');
  purpose.id = 'project-field-purpose';
  purpose.rows = 2;
  purpose.value = data.purpose || '';
  form.appendChild(projectField(term('shell.project.purpose', '研究目的'), purpose, '研究要回答的问题'));
  addText('compound-name', app.term('shell.l1509_0'), (data.compound || {}).name, app.term('shell.l1509_1'));
  const entity = document.createElement('select');
  entity.id = 'project-field-compound-entity';
  const compoundField = projectField(app.msg('shell.l1512_0'), entity, app.msg('shell.l1512_1'));
  /* b-863：与暴露基准同款蓝色跳转链接，入口直达化合物库；下拉本身不变。 */
  compoundField.appendChild(
    projectJumpLink('shell.project.entities_link', app.term('shell.l1515_0'), () => openTool('entities')),
  );
  form.appendChild(compoundField);
  addText('ethics', app.msg('shell.l1518_0'), data.ethics_approval, app.msg('shell.l1518_1'));
  addText('site', app.msg('shell.l1519_0'), data.site, app.msg('shell.l1519_1'));
  addText('period-start', app.msg('shell.l1520_0'), (data.period || {}).start, app.msg('shell.l1520_1'));
  addText('period-end', app.msg('shell.l1521_0'), (data.period || {}).end, app.msg('shell.l1521_1'));
  form.appendChild(buildProjectBlock('background'));
  form.appendChild(buildProjectBlock('rationale'));
  renderProjectBlockBody('background');
  renderProjectBlockBody('rationale');
}

function showProjectStatus(text, isError) {
  const el = $('project-edit-status');
  if (!el) return;
  el.textContent = text || '';
  el.hidden = !text;
  el.classList.toggle('is-error', Boolean(isError));
  el.classList.toggle('is-ok', Boolean(text && !isError));
}

function renderProjectWarnings(data) {
  const box = $('project-warnings');
  if (!box) return;
  const messages = [];
  if (!(data.compound || {}).entity_id) {
    messages.push(app.msg('shell.l1542_0'));
  }
  box.textContent = messages.join('；');
  box.hidden = !messages.length;
}

/** 项目页关联区的蓝色跳转链接（b-863）：与暴露基准同一 class 与点击语义。 */
function projectJumpLink(code, fallback, onClick) {
  const jump = document.createElement('button');
  jump.type = 'button';
  jump.className = 'link-btn';
  jump.textContent = term(code, fallback);
  jump.addEventListener('click', onClick);
  return jump;
}

/** 暴露基准只给引用与入口，不复制浓度数字（A7：叙述与定量分开）。 */
function renderProjectBaselines(data) {
  const host = $('project-baselines');
  if (!host) return;
  host.innerHTML = '';
  const baselines = data.exposure_baselines || [];
  const text = document.createElement('span');
  text.textContent = baselines.length
    ? app.msg('shell.l1566_0', { length: baselines.length })
    : app.term('shell.l1567_0');
  host.appendChild(text);
  const jump = document.createElement('button');
  jump.type = 'button';
  jump.className = 'link-btn';
  jump.textContent = baselines.length ? app.term('shell.l1572_0') : app.term('shell.l1572_1');
  jump.addEventListener('click', () => openTool('exposure'));
  host.appendChild(jump);
  if (baselines.length) {
    const names = document.createElement('span');
    names.textContent = `：${baselines.map((item) => item.name || item.id).join('、')}`;
    host.appendChild(names);
  }
}

/** 试剂与素材区的蓝色跳转链接（b-863）：直达试剂列表，与暴露基准同款。 */
function renderProjectAssetsLink() {
  const host = $('project-assets-link');
  if (!host) return;
  host.innerHTML = '';
  host.appendChild(
    projectJumpLink('shell.project.reagents_link', app.term('shell.l1588_0'), () => openTool('reagents')),
  );
}

function collectProjectPayload() {
  const value = (id) => {
    const el = $(id);
    return el ? el.value.trim() : '';
  };
  captureProjectBlock('background');
  captureProjectBlock('rationale');
  const payload = {
    path: app.state.project,
    study_id: value('project-field-study-id'),
    title: value('project-field-title'),
    purpose: value('project-field-purpose'),
    ethics_approval: value('project-field-ethics'),
    site: value('project-field-site'),
    period: {
      start: value('project-field-period-start'),
      end: value('project-field-period-end'),
    },
    compound: {
      name: value('project-field-compound-name'),
      entity_id: value('project-field-compound-entity'),
    },
  };
  const attach = (key) => {
    const state = shell.projectEdit[key];
    if (state.mode === 'structured') {
      payload[key] = { ...state.structured };
      payload[`${key}_alt`] = state.text;
    } else {
      payload[key] = state.text;
      payload[`${key}_alt`] = { ...state.structured };
    }
  };
  attach('background');
  attach('rationale');
  return payload;
}

async function saveProject() {
  /* b-1671：返回是否保存成功（GUI 关闭确认「保存并关闭」据此决定是否关闭标签）。 */
  if (!app.state.project) return false;
  try {
    await app.api('/api/project/update', app.postOptions(collectProjectPayload()));
    shell.projectData = null;
    /* b-817：保存是显式用户意图，且此刻表单值已落盘——必须重建，不问。 */
    await renderProject({ force: true });
    showProjectStatus(app.msg('shell.l1637_0'), false);
    app.notify(app.msg('shell.l1638_0'));
    return true;
  } catch (err) {
    showProjectStatus(err && err.message ? err.message : app.msg('shell.l1640_0'), true);
    app.handleError(err);
    return false;
  }
}

/**
 * 渲染项目信息页。b-817：每次 onShow 仍会拉 `/api/project`（外部改动要能反映），
 * 但重建表单前先判脏——
 *
 * - `force`（保存后 / 用户点「重新载入」→ 显式意图）直接重建；
 * - 首次打开、换项目（表单属于别的 path）直接重建；
 * - 同一项目且表单值与基线一致 → 重建（静默刷新服务端数据）；
 * - 同一项目且值有差异 → 弹确认：保留修改（不重建）或放弃修改并刷新（`force` 重建）；
 * - 输入法组字中（composition）→ 不判定、不弹窗、不重建，避免冲掉中间态。
 */
async function renderProject(options) {
  const force = Boolean(options && options.force);
  const empty = $('project-empty');
  const content = $('project-content');
  const studyId = shell.projectData ? shell.projectData.study_id : '';
  $('project-title').textContent = studyId
    ? `${viewTitle('project')} · ${studyId}`
    : viewTitle('project');
  setTabTitle('project', $('project-title').textContent);
  if (!app.state.project) {
    shell.projectFormPath = null;
    shell.projectBaseline = null;
    empty.hidden = false;
    content.hidden = true;
    updateStatus();
    applyMenuContext();
    return;
  }
  empty.hidden = true;
  content.hidden = false;
  let data = {};
  try {
    const body = await app.api(app.withQuery('/api/project', { path: app.state.project }));
    if (body.data) data = body.data;
  } catch (err) {
    app.handleError(err);
  }
  const sameProject =
    shell.projectBaseline !== null && shell.projectFormPath === app.state.project;
  if (!force && sameProject) {
    if (shell.projectComposing) return;
    if (projectFieldsDirty(shell.projectBaseline, projectFormSnapshot())) {
      askProjectDirtyPrompt();
      return;
    }
  }
  /* 走到这里必定重建；若上一轮的脏值提示还开着（例如用户直接换了项目），先收起。 */
  if (shell.projectDirtyPrompt) {
    shell.projectDirtyPrompt = false;
    app.closeConfirm();
  }
  shell.projectData = data;
  buildProjectForm(data);
  shell.projectFormPath = app.state.project;
  /* b-1503：基线必须在任何 await 之前同步取，且用服务端返回的关联受试物——
   * fillProjectEntities() 异步补齐下拉选项（compound.library RPC）。若等它返回再取快照，
   * 用户/测试在这期间输入的内容会被算进基线，脏值检测失效（切项目时静默丢失未保存修改）。 */
  shell.projectBaseline = {
    ...projectFormSnapshot(),
    compound_entity: String((data.compound || {}).entity_id || ''),
  };
  await fillProjectEntities((data.compound || {}).entity_id);
  renderProjectWarnings(data);
  renderProjectBaselines(data);
  const reagents = data.reagents || [];
  const assets = data.assets || [];
  metaRows($('project-assets'), [
    [
      term('shell.project.reagents', '试剂'),
      reagents.length ? app.msg('shell.l1708_0', { length: reagents.length, join: reagents.map(humanValue).join('、') }) : app.msg('shell.l1708_1'),
    ],
    [
      term('shell.project.assets', '素材'),
      assets.length ? app.msg('shell.l1712_0', { length: assets.length, join: assets.join('、') }) : app.msg('shell.l1712_1'),
    ],
  ]);
  renderProjectAssetsLink();
  updateStatus();
  applyMenuContext();
}

/* ---------------- 试剂 / 素材列表视图（b-390） ---------------- */
async function loadProjectListData() {
  let data = shell.projectData || {};
  if (app.state.project) {
    try {
      const body = await app.api(app.withQuery('/api/project', { path: app.state.project }));
      if (body.data) {
        data = body.data;
        shell.projectData = data;
      }
    } catch (err) {
      app.handleError(err);
    }
  }
  return data;
}

function setListViewTitle(view, id) {
  const title = $(id);
  if (!title) return;
  title.textContent = viewTitle(view);
  setTabTitle(view, title.textContent);
}

const REAGENT_UNIT_TEXT = {
  l: 'L',
  ml: 'mL',
  ul: 'μL',
  g: 'g',
  mg: 'mg',
  'μg': 'μg',
  M: 'M',
  mM: 'mM',
  uM: 'μM',
  nM: 'nM',
  pM: 'pM',
  'g/l': 'g/L',
  'mg/ml': 'mg/mL',
  'mg/l': 'mg/L',
  'ug/ml': 'μg/mL',
  'ug/l': 'μg/L',
  'ng/ml': 'ng/mL',
  'ng/l': 'ng/L',
  'w/v%': 'w/v%',
  'wt%': 'wt%',
  'vol%': 'vol%',
};

function reagentUnitText(unit) {
  return REAGENT_UNIT_TEXT[unit] || unit || '—';
}

function reagentKindText(kind) {
  return kind ? term(`shell.reagents.kind.${kind}`, kind) : '—';
}

function reagentSourceText(source) {
  return source ? term(`shell.reagents.source.${source}`, source) : '—';
}

function reagentName(item) {
  return (item && (item.name || item.id)) || '—';
}

function reagentCell(value) {
  return value === null || value === undefined || value === '' ? '—' : String(value);
}

function reagentConcText(item) {
  if (item.target_conc === null || item.target_conc === undefined) return '—';
  return `${item.target_conc} ${reagentUnitText(item.target_unit)}`;
}

function reagentSolventText(item) {
  const solvent = item && item.solvent;
  if (!solvent) return '—';
  if (typeof solvent === 'string') return solvent;
  return solvent.name || '—';
}

/** 详情用：溶剂名称 + 可选的助溶剂浓度（b-885）；表单回填仍只用名称。 */
function reagentSolventDetailText(item) {
  const name = reagentSolventText(item);
  const solvent = item && item.solvent;
  if (!solvent || typeof solvent !== 'object') return name;
  if (solvent.concentration === null || solvent.concentration === undefined) return name;
  const unit = solvent.unit ? ` ${solvent.unit}` : '';
  return app.msg('shell.l1807_0', { name: name, concentration: solvent.concentration, unit: unit });
}

/** 试剂详情：13 字段 + 来源层级（b-408）；修订记录与编辑入口（b-693）。 */
let reagentDetailItem = null;

function reagentRevisionValue(value) {
  if (value === null || value === undefined || value === '') return app.term('shell.l1814_0');
  if (typeof value === 'object') return value.name || JSON.stringify(value);
  return String(value);
}

const REAGENT_REVISION_FIELDS = [
  'reagent_type',
  'target_conc',
  'target_unit',
  'solvent',
  'volume_ml',
  'batch',
  'prepared_on',
  'expires_on',
  'entity_id',
];

function renderReagentRevisions(revisions) {
  const list = $('reagent-revisions-list');
  const title = $('reagent-revisions-title');
  if (!list) return;
  list.innerHTML = '';
  const rows = Array.isArray(revisions) ? revisions : [];
  if (!rows.length) {
    list.hidden = true;
    if (title) title.hidden = true;
    return;
  }
  [...rows].reverse().forEach((revision) => {
    const changes = (revision && revision.changes) || {};
    const dt = document.createElement('dt');
    dt.textContent = `${reagentCell(revision && revision.revised_at)} · ${reagentCell(
      revision && revision.reason,
    )}`;
    const dd = document.createElement('dd');
    const parts = Object.keys(changes).map((key) => {
      const label = app.opt('shell.reagent_revision', key, key);
      const change = changes[key] || {};
      return `${label}：${reagentRevisionValue(change.old)} → ${reagentRevisionValue(change.new)}`;
    });
    dd.textContent = parts.join('；') || app.term('shell.l1854_0');
    list.appendChild(dt);
    list.appendChild(dd);
  });
  list.hidden = false;
  if (title) title.hidden = false;
}

function openReagentDetail(item) {
  const list = $('reagent-detail-list');
  if (!list) return;
  reagentDetailItem = item || null;
  const revisions = (item && Array.isArray(item.revisions)) ? item.revisions : [];
  list.innerHTML = '';
  const rows = [
    [term('shell.reagents.id', '试剂编号'), reagentName(item)],
    [term('shell.reagents.kind', '种类'), reagentKindText(item.reagent_type)],
    [term('shell.reagents.conc', '浓度'), reagentConcText(item)],
    [term('shell.reagents.solvent', '溶剂'), reagentSolventDetailText(item)],
    [
      term('shell.reagents.volume', '体积'),
      item.volume_ml === null || item.volume_ml === undefined
        ? '—'
        : `${item.volume_ml} ${reagentUnitText('ml')}`,
    ],
    [term('shell.reagents.batch', '批号'), reagentCell(item.batch)],
    [term('shell.reagents.prepared_on', '配制日期'), reagentCell(item.prepared_on)],
    [term('shell.reagents.expires_on', '有效期'), reagentCell(item.expires_on)],
    [
      term('shell.reagents.entity', '关联化合物'),
      item.entity_name || item.entity_id || '—',
    ],
    [term('shell.reagents.source', '来源'), reagentSourceText(item.source)],
    [term('shell.reagents.notes', '备注'), reagentCell(item.notes)],
    [term('shell.reagents.revision_count', '修订次数'), String(revisions.length)],
  ];
  if (item && item.source_record_id) {
    rows.push([
      term('shell.reagents.source_record', '来源产物'),
      `baselines/${item.source_record_id}`,
    ]);
  }
  rows.forEach(([label, value]) => {
    const dt = document.createElement('dt');
    dt.textContent = label;
    const dd = document.createElement('dd');
    dd.textContent = value;
    list.appendChild(dt);
    list.appendChild(dd);
  });
  renderReagentRevisions(revisions);
  $('reagent-detail-dialog').showModal();
}

async function loadReagentsForList() {
  if (!app.state.project) return [];
  try {
    /* b-1092：试剂页列表经 reagent.library 服务读取。 */
    const rows = await getService('reagent.library').list({
      path: app.state.project,
      q: '',
    });
    return Array.isArray(rows) ? rows : [];
  } catch (err) {
    app.handleError(err);
    return [];
  }
}

async function renderReagentList() {
  setListViewTitle('reagents', 'reagents-title');
  const reagents = await loadReagentsForList();
  const tbody = $('reagents-body');
  if (tbody) {
    tbody.innerHTML = '';
    reagents.forEach((item) => {
      const row = document.createElement('tr');
      row.tabIndex = 0;
      row.dataset.reagentId = item.id;
      [
        reagentName(item),
        reagentKindText(item.reagent_type),
        reagentConcText(item),
        reagentSolventText(item),
        item.volume_ml === null || item.volume_ml === undefined
          ? '—'
          : `${item.volume_ml} ${reagentUnitText('ml')}`,
        reagentCell(item.batch),
        reagentCell(item.expires_on),
      ].forEach((value) => {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.appendChild(cell);
      });
      row.addEventListener('click', () => openReagentDetail(item));
      row.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          openReagentDetail(item);
        }
      });
      tbody.appendChild(row);
    });
  }
  $('reagents-table').hidden = reagents.length === 0;
  $('reagents-empty').hidden = reagents.length > 0;
  updateStatus();
  applyMenuContext();
}

/* ---------------- 新增试剂（b-408） ---------------- */
let reagentFieldsMounted = false;

function mountReagentFields() {
  if (reagentFieldsMounted) return;
  reagentFieldsMounted = true;
  mountUnitField($('reagent-conc-host'), {
    fieldCode: 'shell.reagents.conc',
    inputId: 'reagent-conc',
    unitId: 'reagent-conc-unit',
    unitLabelCode: 'solution.conc_unit',
    optionsCode: 'solution.units.concentration',
    placeholder: '10',
    defaultUnit: 'mg/ml',
  });
  mountUnitField($('reagent-volume-host'), {
    fieldCode: 'shell.reagents.volume',
    inputId: 'reagent-volume',
    unitId: 'reagent-volume-unit',
    unitLabelCode: 'solution.volume_unit',
    optionsCode: 'solution.units.volume',
    placeholder: '50',
    defaultUnit: 'ml',
  });
  /* b-885：助溶剂浓度（可选）；留空表示不记录，服务端不补 concentration / unit 键。 */
  mountUnitField($('reagent-solvent-conc-host'), {
    fieldCode: 'shell.reagents.solvent_conc',
    inputId: 'reagent-solvent-conc',
    unitId: 'reagent-solvent-conc-unit',
    unitLabelCode: 'solution.conc_unit',
    optionsCode: 'solution.units.concentration',
    placeholder: app.term('shell.l1993_0'),
    defaultUnit: 'mM',
  });
}

function fillReagentKinds() {
  const select = $('reagent-kind');
  if (!select) return;
  select.innerHTML = '';
  ['stock', 'working', 'kit', 'buffer'].forEach((kind) => {
    const option = document.createElement('option');
    option.value = kind;
    option.textContent = reagentKindText(kind);
    select.appendChild(option);
  });
}

async function fillReagentEntities(selectedId) {
  const select = $('reagent-entity');
  if (!select) return;
  select.innerHTML = '';
  const blank = document.createElement('option');
  blank.value = '';
  blank.textContent = app.term('shell.l2016_0');
  select.appendChild(blank);
  if (!app.state.project) return;
  try {
    /* b-1092：试剂关联化合物下拉经 compound.library 服务读取。 */
    const rows = await getService('compound.library').list({
      path: app.state.project,
      q: '',
    });
    (rows || []).forEach((item) => {
      const option = document.createElement('option');
      option.value = item.id;
      const name = item.name || {};
      option.textContent = name.zh || name.en || item.id;
      select.appendChild(option);
    });
  } catch (err) {
    /* 化合物库不可用时仍可保存试剂，只是不能关联化合物。 */
  }
  /* b-693：编辑回填时把已关联的化合物选回去。 */
  select.value = selectedId || '';
}

function todayIso() {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

/* b-693：编辑态保存原试剂 id；null 表示新增。 */
let reagentEditingId = null;
/* b-867：从溶液配制产物导入时暂存来源记录 id；null 表示不是导入。 */
let pendingSolutionRecordId = null;

function openReagentDialog() {
  pendingSolutionRecordId = null;
  const note = $('reagent-source-note');
  if (note) {
    note.textContent = '';
    note.hidden = true;
  }
  openReagentForm(null);
}

function openReagentEditDialog(item) {
  openReagentForm(item || null);
}

function openReagentForm(item) {
  if (!app.state.project) {
    app.handleError(new Error(app.msg('shell.l2064_0')));
    return;
  }
  const editing = Boolean(item);
  reagentEditingId = editing ? item.id : null;
  mountReagentFields();
  const title = $('reagent-dialog-title');
  if (title) {
    title.textContent = editing
      ? term('shell.reagents.edit_title', '编辑试剂')
      : term('shell.reagents.add', '新增试剂');
  }
  $('reagent-id').value = editing ? item.id : '';
  $('reagent-id').readOnly = editing;
  $('reagent-conc').value =
    item && item.target_conc !== null && item.target_conc !== undefined
      ? String(item.target_conc)
      : '';
  $('reagent-conc-unit').value = (item && item.target_unit) || 'mg/ml';
  $('reagent-volume').value =
    item && item.volume_ml !== null && item.volume_ml !== undefined
      ? String(item.volume_ml)
      : '';
  $('reagent-volume-unit').value = 'ml';
  const solvent = item ? reagentSolventText(item) : '—';
  $('reagent-solvent').value = solvent === '—' ? '' : solvent;
  /* b-885：回填助溶剂浓度 / 单位；老试剂没有该字段时留空，保存也不会长出新键。 */
  const solventPart = item && item.solvent && typeof item.solvent === 'object' ? item.solvent : {};
  $('reagent-solvent-conc').value =
    solventPart.concentration === null || solventPart.concentration === undefined
      ? ''
      : String(solventPart.concentration);
  $('reagent-solvent-conc-unit').value = solventPart.unit || 'mM';
  $('reagent-batch').value = item && item.batch ? item.batch : '';
  $('reagent-prepared').value = item && item.prepared_on ? item.prepared_on : todayIso();
  $('reagent-expires').value = item && item.expires_on ? item.expires_on : '';
  $('reagent-reason').value = '';
  $('reagent-reason-field').hidden = !editing;
  const error = $('reagent-error');
  if (error) {
    error.textContent = '';
    error.hidden = true;
  }
  fillReagentKinds();
  if (item && item.reagent_type) $('reagent-kind').value = item.reagent_type;
  fillReagentEntities(item ? item.entity_id : null);
  $('reagent-dialog').showModal();
  if (editing) {
    $('reagent-solvent').focus();
  } else {
    $('reagent-id').focus();
  }
}

/* ---------------- 从溶液配制产物导入（b-867） ---------------- */
function solutionImportSummary(record) {
  const p = record.reagent_prefill || {};
  const conc =
    p.conc === null || p.conc === undefined
      ? '—'
      : `${p.conc} ${p.unit || ''}`.trim();
  const vol =
    p.volume_ml === null || p.volume_ml === undefined ? '—' : `${p.volume_ml} mL`;
  const solvent = p.solvent || app.term('shell.l2127_0');
  // b-872：带上记录 id，同秒同参数的两次配制才分得清（record_id 自带 sol- 前缀）。
  const rid = record.record_id || '—';
  return `${rid} · ${conc} × ${vol} · ${solvent} · ${record.created_at || ''}`;
}

function prefillReagentFromSolution(record) {
  if (!app.state.project) return;
  pendingSolutionRecordId = record.record_id || null;
  openReagentForm(null);
  const p = record.reagent_prefill || {};
  $('reagent-id').value = `sol-${record.record_id}`;
  $('reagent-kind').value = p.kind || 'stock';
  $('reagent-conc').value =
    p.conc === null || p.conc === undefined ? '' : String(p.conc);
  $('reagent-conc-unit').value = p.unit || 'mg/ml';
  $('reagent-volume').value =
    p.volume_ml === null || p.volume_ml === undefined ? '' : String(p.volume_ml);
  $('reagent-volume-unit').value = 'ml';
  $('reagent-solvent').value = p.solvent || '';
  /* b-885：从溶液产物导入只带溶剂名称，助溶剂浓度留空（不猜）。 */
  if ($('reagent-solvent-conc')) $('reagent-solvent-conc').value = '';
  if ($('reagent-solvent-conc-unit')) $('reagent-solvent-conc-unit').value = 'mM';
  $('reagent-batch').value = p.batch || '';
  $('reagent-prepared').value = p.prepared_on || todayIso();
  $('reagent-expires').value = p.expires_on || '';
  if (p.entity_id) $('reagent-entity').value = p.entity_id;
  const note = $('reagent-source-note');
  if (note) {
    note.textContent = `${term('shell.reagents.source_note', '来源')}：baselines/${
      record.record_id
    }`;
    note.hidden = false;
  }
  $('reagent-id').focus();
}

async function openSolutionImport() {
  if (!app.state.project) {
    app.handleError(new Error(app.msg('shell.l2166_0')));
    return;
  }
  const dialog = $('solution-import-dialog');
  const list = $('solution-import-list');
  const empty = $('solution-import-empty');
  if (!dialog || !list) return;
  list.innerHTML = '';
  let records = [];
  try {
    const body = await app.api(
      app.withQuery('/api/solution/records', { path: app.state.project }),
    );
    records = (body.data && body.data.records) || [];
  } catch (err) {
    app.handleError(err);
    return;
  }
  if (empty) {
    empty.textContent = records.length
      ? ''
      : term('shell.reagents.import_empty', '暂无可导入的溶液配制产物');
    empty.hidden = records.length > 0;
  }
  records.forEach((record) => {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'solution-import-item';
    item.textContent = solutionImportSummary(record);
    item.addEventListener('click', () => {
      dialog.close();
      prefillReagentFromSolution(record);
    });
    list.appendChild(item);
  });
  dialog.showModal();
}

function reagentDialogError(text) {
  const error = $('reagent-error');
  if (!error) return;
  error.textContent = text || '';
  error.hidden = !text;
}

async function saveReagent() {
  const editing = Boolean(reagentEditingId);
  const id = $('reagent-id').value.trim();
  if (!id) {
    reagentDialogError(app.msg('shell.l2215_0'));
    $('reagent-id').focus();
    return;
  }
  const conc = Number($('reagent-conc').value);
  if (!Number.isFinite(conc) || conc <= 0) {
    reagentDialogError(app.msg('shell.l2221_0'));
    $('reagent-conc').focus();
    return;
  }
  const volumeInput = Number($('reagent-volume').value);
  if (!Number.isFinite(volumeInput) || volumeInput <= 0) {
    reagentDialogError(app.msg('shell.l2227_0'));
    $('reagent-volume').focus();
    return;
  }
  const volumeUnit = $('reagent-volume-unit').value || 'ml';
  const factor = { ul: 1e-3, ml: 1, l: 1e3 }[volumeUnit] || 1;
  const payload = {
    path: app.state.project,
    id,
    kind: $('reagent-kind').value,
    conc,
    unit: $('reagent-conc-unit').value,
    solvent: $('reagent-solvent').value.trim(),
    volume_ml: volumeInput * factor,
    batch: $('reagent-batch').value.trim(),
    prepared_on: $('reagent-prepared').value,
    expires_on: $('reagent-expires').value,
    entity_id: $('reagent-entity').value || undefined,
  };
  if (!editing && pendingSolutionRecordId) {
    payload.source_record_id = pendingSolutionRecordId;
  }
  if (!payload.solvent) {
    reagentDialogError(app.msg('shell.l2250_0'));
    $('reagent-solvent').focus();
    return;
  }
  /* b-885：助溶剂浓度可选；填了就必须是正数并带单位，非法值先在前端挡一下。 */
  const solventConcInput = $('reagent-solvent-conc');
  const solventConcRaw = solventConcInput ? solventConcInput.value.trim() : '';
  if (solventConcRaw) {
    const solventConc = Number(solventConcRaw);
    if (!Number.isFinite(solventConc) || solventConc <= 0) {
      reagentDialogError(app.msg('shell.l2260_0'));
      solventConcInput.focus();
      return;
    }
    payload.solvent_conc = solventConc;
    payload.solvent_unit = $('reagent-solvent-conc-unit').value;
  }
  if (editing) {
    payload.reason = $('reagent-reason').value.trim();
    if (!payload.reason) {
      reagentDialogError(app.msg('shell.l2270_0'));
      $('reagent-reason').focus();
      return;
    }
  }
  try {
    await app.api(
      editing ? '/api/reagent/update' : '/api/reagent/add',
      app.postOptions(payload),
    );
    emit('reagents.changed', {
      project: app.state.project,
      id,
      action: editing ? 'update' : 'add',
    });
    $('reagent-dialog').close();
    pendingSolutionRecordId = null;
    const sourceNote = $('reagent-source-note');
    if (sourceNote) {
      sourceNote.textContent = '';
      sourceNote.hidden = true;
    }
    app.showStatus(
      term(
        editing ? 'shell.reagents.saved_edit' : 'shell.reagents.saved',
        editing ? app.msg('shell.l2290_0') : app.msg('shell.l2290_1'),
      ),
    );
    await renderReagentList();
    await loadProjectListData();
    await refreshTree();
    if (editing) {
      /* 修改成功后重新打开详情，让修订记录立即可见。 */
      const fresh = await loadReagentsForList();
      const updated = fresh.find((row) => row.id === id);
      if (updated) openReagentDetail(updated);
    }
  } catch (err) {
    reagentDialogError(err.message || app.msg('shell.l2303_0'));
  }
}

function initReagentViews() {
  if ($('reagents-add')) $('reagents-add').addEventListener('click', openReagentDialog);
  if ($('reagents-import-solution')) {
    $('reagents-import-solution').addEventListener('click', openSolutionImport);
  }
  if ($('solution-import-close')) {
    $('solution-import-close').addEventListener('click', () => {
      const dialog = $('solution-import-dialog');
      if (dialog) dialog.close();
    });
  }
  if ($('reagent-save')) $('reagent-save').addEventListener('click', saveReagent);
  if ($('reagent-detail-edit')) {
    $('reagent-detail-edit').addEventListener('click', () => {
      if (!reagentDetailItem) return;
      $('reagent-detail-dialog').close();
      openReagentEditDialog(reagentDetailItem);
    });
  }
}

let assetTableBound = false;

async function loadAssetLibrary(projectPath) {
  const target = projectPath || app.state.project;
  if (!target) return { assets: [], folders: [], categories: [] };
  try {
    const body = await app.api(app.withQuery('/api/assets/library', { path: target }));
    return (body && body.data) || { assets: [], folders: [], categories: [] };
  } catch (err) {
    return { assets: [], folders: [], categories: [] };
  }
}

function assetCategoryText(category) {
  const labels = (app.state && app.state.labels) || {};
  return assetCategoryLabel(labels, category);
}

async function renderAssetList() {
  setListViewTitle('assets', 'assets-title');
  ensureAssetTableBound();
  let library = await loadAssetLibrary();
  if (Array.isArray(library.categories) && library.categories.length) shell.assetLibrary = library;
  let assets = Array.isArray(library.assets) ? library.assets.slice() : [];
  const folders = Array.isArray(library.folders) ? library.folders.slice() : [];
  if (!assets.length && !folders.length) {
    /* 接口不可用时退回 /api/project 的路径数组，保证旧项目仍可见。 */
    const data = await loadProjectListData();
    const paths = Array.isArray(data.assets) ? data.assets : [];
    assets = paths.map((value) => {
      const path = typeof value === 'string' ? value : String((value && value.path) || '');
      const parts = path.replace(/\\/g, '/').split('/').filter(Boolean);
      return {
        path,
        name: parts.length ? parts[parts.length - 1] : path,
        alias: '',
        category: assetCategoryOf(path),
        folder_id: '',
      };
    }).filter((item) => item.path);
  }
  const folderById = new Map(folders.map((folder) => [folder.id, folder]));
  const tbody = $('assets-body');
  if (tbody) {
    tbody.innerHTML = '';
    const makeCell = (target, text) => {
      const td = document.createElement('td');
      if (text !== undefined && text !== null) td.textContent = String(text);
      target.appendChild(td);
      return td;
    };
    const makeButton = (target, labelText, dataKey, dataValue, extraClass) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = `secondary mini-btn${extraClass ? ` ${extraClass}` : ''}`;
      button.textContent = labelText;
      button.dataset[dataKey] = dataValue;
      target.appendChild(button);
      return button;
    };
    const renderAssetRow = (item) => {
      const row = document.createElement('tr');
      row.className = 'asset-row';
      row.dataset.assetPath = item.path;
      const display = item.alias || item.name || item.path;
      const nameCell = makeCell(row, display);
      if (item.alias && item.name && item.alias !== item.name) {
        const raw = document.createElement('span');
        raw.className = 'hint asset-raw-name';
        raw.textContent = `（${item.name}）`;
        nameCell.appendChild(raw);
      }
      makeCell(row, assetCategoryText(item.category || assetCategoryOf(item.path)));
      const folder = folderById.get(item.folder_id);
      makeCell(row, folder ? folder.name : '—');
      const pathCell = makeCell(row, item.path);
      pathCell.className = 'asset-path-cell';
      const actionCell = makeCell(row, '');
      makeButton(actionCell, term('shell.action.reveal', '在文件夹中显示'), 'assetReveal', item.path);
      makeButton(actionCell, '重命名', 'assetRename', item.path);
      makeButton(actionCell, '移出素材库', 'assetRemove', item.path);
      tbody.appendChild(row);
    };
    ASSET_CATEGORIES.forEach((category) => {
      const catFolders = folders
        .filter((folder) => folder.category === category)
        .slice()
        .sort((a, b) => ((a.order || 0) - (b.order || 0)) || String(a.id).localeCompare(String(b.id)));
      const catAssets = assets.filter((item) => (item.category || assetCategoryOf(item.path)) === category);
      const knownFolderIds = new Set(catFolders.map((folder) => folder.id));
      const unassigned = catAssets.filter((item) => !knownFolderIds.has(item.folder_id));
      if (!catFolders.length && !catAssets.length) return;
      const head = document.createElement('tr');
      head.className = 'asset-category-row';
      head.dataset.assetCategory = category;
      const headCell = makeCell(head, `${assetCategoryText(category)}（${catAssets.length}）`);
      headCell.colSpan = 4;
      const headAction = makeCell(head, '');
      makeButton(headAction, '新建归类', 'assetNewFolder', category);
      tbody.appendChild(head);
      catFolders.forEach((folder) => {
        const folderRow = document.createElement('tr');
        folderRow.className = 'asset-folder-row';
        folderRow.dataset.assetFolderId = folder.id;
        const members = catAssets.filter((item) => item.folder_id === folder.id);
        const cell = makeCell(folderRow, `${folder.name}（${members.length}）`);
        cell.colSpan = 4;
        const folderAction = makeCell(folderRow, '');
        makeButton(folderAction, '重命名', 'assetRenameFolder', folder.id);
        makeButton(folderAction, '删除', 'assetDeleteFolder', folder.id);
        tbody.appendChild(folderRow);
        members.forEach(renderAssetRow);
      });
      unassigned.forEach(renderAssetRow);
    });
  }
  const empty = assets.length === 0 && folders.length === 0;
  $('assets-table').hidden = empty;
  $('assets-empty').hidden = !empty;
  updateStatus();
  applyMenuContext();
}

function ensureAssetTableBound() {
  if (assetTableBound) return;
  const tbody = $('assets-body');
  if (!tbody) return;
  assetTableBound = true;
  tbody.addEventListener('click', async (event) => {
    const button = event.target.closest('button');
    if (!button) return;
    if (button.dataset.assetNewFolder) {
      promptNewAssetFolder({ category: button.dataset.assetNewFolder });
      return;
    }
    if (button.dataset.assetRenameFolder) {
      const folder = ((shell.assetLibrary && shell.assetLibrary.folders) || [])
        .find((item) => item.id === button.dataset.assetRenameFolder);
      promptRenameAssetFolder({ folderId: button.dataset.assetRenameFolder, label: (folder && folder.name) || '' });
      return;
    }
    if (button.dataset.assetDeleteFolder) {
      const folderId = button.dataset.assetDeleteFolder;
      app.askConfirm(
        '删除这个素材归类文件夹？其中的素材回到未归类，素材本身不会被移出或删除。',
        async () => {
          app.closeConfirm();
          await deleteAssetFolder(folderId);
        },
        { okText: term('records.group.delete', '删除归类'), focusCancel: true },
      );
      return;
    }
    if (button.dataset.assetReveal) {
      app.revealInFileManager(button.dataset.assetReveal);
      return;
    }
    if (button.dataset.assetRename) {
      promptRenameAsset({ assetPath: button.dataset.assetRename });
      return;
    }
    if (button.dataset.assetRemove) {
      const assetPath = button.dataset.assetRemove;
      app.askConfirm(
        '把这个素材移出素材库？只从素材库列表与树隐藏，磁盘文件不会删除，已引用它的记录不受影响。',
        async () => {
          app.closeConfirm();
          await removeAssetFromLibrary(assetPath);
        },
        { okText: '移出素材库', focusCancel: true },
      );
    }
  });
}

/* ---------------- b-1543：全站拖入文件 → 弹窗选择目标项目素材库 ---------------- */
function eventHasFiles(event) {
  const dt = event && event.dataTransfer;
  if (!dt) return false;
  const types = Array.from(dt.types || []);
  return types.includes('Files') || Boolean(dt.files && dt.files.length);
}

function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || '');
      const comma = text.indexOf(',');
      resolve(comma >= 0 ? text.slice(comma + 1) : text);
    };
    reader.onerror = () => reject(reader.error || new Error('读取文件失败'));
    reader.readAsDataURL(file);
  });
}

function ensureAssetDropDialog() {
  return $('asset-drop-dialog');
}

function renderAssetDropDialog() {
  const entry = shell.assetDrop;
  const dialog = ensureAssetDropDialog();
  if (!entry || !dialog) return;
  const body = $('asset-drop-body');
  const projectSelect = $('asset-drop-project');
  if (projectSelect) {
    const current = entry.target || app.state.project || '';
    projectSelect.innerHTML = '';
    const seen = new Set();
    (entry.projects || []).forEach((project) => {
      if (!project || !project.path || seen.has(project.path)) return;
      seen.add(project.path);
      const option = document.createElement('option');
      option.value = project.path;
      option.textContent = project.name || project.study_id || project.path;
      if (project.path === current) option.selected = true;
      projectSelect.appendChild(option);
    });
    if (current && !seen.has(current)) {
      const option = document.createElement('option');
      option.value = current;
      option.textContent = current;
      option.selected = true;
      projectSelect.appendChild(option);
    }
  }
  if (!body) return;
  body.innerHTML = '';
  const list = document.createElement('div');
  list.className = 'asset-drop-list';
  const folders = (entry.library && entry.library.folders) || [];
  entry.files.forEach((item, index) => {
    const row = document.createElement('div');
    row.className = 'asset-drop-row';
    row.dataset.assetDropIndex = String(index);
    const name = document.createElement('span');
    name.className = 'asset-drop-name';
    name.textContent = item.name;
    row.appendChild(name);
    const category = document.createElement('span');
    category.className = 'asset-drop-category';
    category.textContent = assetCategoryText(item.category);
    row.appendChild(category);
    const select = document.createElement('select');
    select.className = 'asset-drop-folder';
    select.dataset.assetDropIndex = String(index);
    select.disabled = Boolean(entry.busy);
    const none = document.createElement('option');
    none.value = '';
    none.textContent = '不归入归类';
    select.appendChild(none);
    folders
      .filter((folder) => folder && folder.category === item.category)
      .forEach((folder) => {
        const option = document.createElement('option');
        option.value = folder.id;
        option.textContent = folder.name;
        if (folder.id === item.folder_id) option.selected = true;
        select.appendChild(option);
      });
    row.appendChild(select);
    list.appendChild(row);
  });
  body.appendChild(list);
  if (entry.error) {
    const err = document.createElement('p');
    err.className = 'notice error';
    err.textContent = entry.error;
    body.appendChild(err);
  }
  const confirm = $('asset-drop-confirm');
  if (confirm) confirm.disabled = Boolean(entry.busy) || !entry.files.length;
  const cancel = $('asset-drop-cancel');
  if (cancel) cancel.disabled = Boolean(entry.busy);
}

async function reloadAssetDropFolders() {
  const entry = shell.assetDrop;
  if (!entry) return;
  entry.library = await loadAssetLibrary(entry.target);
  entry.files.forEach((item) => {
    const folders = (entry.library.folders || []).filter((folder) => folder.category === item.category);
    if (!folders.some((folder) => folder.id === item.folder_id)) item.folder_id = '';
  });
}

async function openAssetDropDialog(fileList) {
  const files = Array.from(fileList || []).filter(Boolean);
  if (!files.length) return;
  await loadProjects();
  const target = app.state.project || '';
  shell.assetDrop = {
    target,
    projects: (shell.projects || []).slice(),
    files: files.map((file) => ({
      file,
      name: file.name || '未命名文件',
      size: Number(file.size) || 0,
      category: assetCategoryOf(file.name || ''),
      folder_id: '',
    })),
    library: { assets: [], folders: [], categories: [] },
    busy: false,
    error: '',
  };
  const entry = shell.assetDrop;
  if (target) await reloadAssetDropFolders();
  const dialog = ensureAssetDropDialog();
  if (!dialog) return;
  const projectSelect = $('asset-drop-project');
  if (projectSelect && !projectSelect.dataset.assetDropBound) {
    projectSelect.dataset.assetDropBound = '1';
    projectSelect.addEventListener('change', async () => {
      const state = shell.assetDrop;
      if (!state || state.busy) return;
      state.target = projectSelect.value;
      await reloadAssetDropFolders();
      renderAssetDropDialog();
    });
  }
  const confirm = $('asset-drop-confirm');
  if (confirm && !confirm.dataset.assetDropBound) {
    confirm.dataset.assetDropBound = '1';
    confirm.addEventListener('click', () => confirmAssetDropUpload());
  }
  const cancel = $('asset-drop-cancel');
  if (cancel && !cancel.dataset.assetDropBound) {
    cancel.dataset.assetDropBound = '1';
    cancel.addEventListener('click', () => {
      const dialogEl = ensureAssetDropDialog();
      if (dialogEl) dialogEl.close();
    });
  }
  const body = $('asset-drop-body');
  if (body && !body.dataset.assetDropBound) {
    body.dataset.assetDropBound = '1';
    body.addEventListener('change', (event) => {
      const state = shell.assetDrop;
      const select = event.target.closest('.asset-drop-folder');
      if (!state || !select) return;
      const index = Number(select.dataset.assetDropIndex);
      if (Number.isInteger(index) && state.files[index]) state.files[index].folder_id = select.value;
    });
  }
  renderAssetDropDialog();
  if (!dialog.open) dialog.showModal();
}

async function confirmAssetDropUpload() {
  const entry = shell.assetDrop;
  if (!entry || entry.busy || !entry.target || !entry.files.length) return;
  entry.busy = true;
  entry.error = '';
  renderAssetDropDialog();
  try {
    for (const item of entry.files) {
      const dataBase64 = await fileToBase64(item.file);
      const body = await app.api('/api/assets/library', app.postOptions({
        path: entry.target,
        filename: item.name,
        data_base64: dataBase64,
        folder_id: item.folder_id || undefined,
      }));
      if (!body || !body.ok) throw new Error((body && body.error && body.error.message) || '上传失败');
    }
    const target = entry.target;
    entry.busy = false;
    const dialog = ensureAssetDropDialog();
    if (dialog) dialog.close();
    shell.assetDrop = null;
    app.notify('素材已上传到素材库');
    if (target === app.state.project) {
      await loadProjectListData();
      await refreshTree();
      if (shell.activeView === 'assets') await renderAssetList();
    }
  } catch (err) {
    entry.busy = false;
    entry.error = (err && err.body && err.body.error && err.body.error.message) || (err && err.message) || '上传失败';
    renderAssetDropDialog();
  }
}

function initGlobalAssetDrop() {
  const hasFiles = (event) => eventHasFiles(event);
  window.addEventListener('dragenter', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
  });
  window.addEventListener('dragover', (event) => {
    if (!hasFiles(event)) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
  });
  window.addEventListener('drop', (event) => {
    if (!hasFiles(event)) return;
    const target = event.target;
    /* 记录表单照片区优先走既有照片 drop 逻辑，不重复弹素材库上传。 */
    if (target && target.closest && target.closest('#records-photo-drop')) return;
    event.preventDefault();
    const files = Array.from((event.dataTransfer && event.dataTransfer.files) || []);
    if (files.length) void openAssetDropDialog(files);
  });
}

/* ---------------- 回收站（b-799） ---------------- */
function trashSizeText(bytes) {
  const size = Number(bytes) || 0;
  if (size >= 1024 * 1024) return `${(size / 1024 / 1024).toFixed(1)} MB`;
  if (size >= 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${size} B`;
}

function trashStatusText(status) {
  return status === 'partial' ? app.term('shell.l2367_0') : app.term('shell.l2367_1');
}

async function renderTrashList() {
  setListViewTitle('trash', 'trash-title');
  const tbody = $('trash-body');
  let entries = [];
  if (app.state.project) {
    try {
      const body = await app.api(app.withQuery('/api/trash', { path: app.state.project }));
      entries = (body.data && body.data.entries) || [];
    } catch (err) {
      app.handleError(err);
    }
  }
  if (tbody) {
    tbody.innerHTML = '';
    entries.forEach((entry) => {
      const row = document.createElement('tr');
      const pick = document.createElement('td');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.className = 'trash-check';
      box.value = entry.trash_id;
      pick.appendChild(box);
      row.appendChild(pick);
      const cells = [
        entry.exp_title || entry.exp_id || '—',
        entry.exp_id || '—',
        entry.deleted_at || '—',
        String(entry.item_count || 0),
        trashSizeText(entry.size),
        trashStatusText(entry.status),
      ];
      cells.forEach((value) => {
        const cell = document.createElement('td');
        cell.textContent = value;
        row.appendChild(cell);
      });
      tbody.appendChild(row);
    });
  }
  if ($('trash-table')) $('trash-table').hidden = entries.length === 0;
  if ($('trash-empty')) $('trash-empty').hidden = entries.length > 0;
  updateStatus();
  applyMenuContext();
}

function selectedTrashIds() {
  return Array.from(document.querySelectorAll('#trash-body input.trash-check'))
    .filter((box) => box.checked)
    .map((box) => box.value);
}

async function restoreSelectedTrash() {
  const ids = selectedTrashIds();
  if (!ids.length) {
    app.notify(app.msg('shell.l2424_0'));
    return;
  }
  try {
    const body = await app.api(
      '/api/trash/restore',
      app.postOptions({ path: app.state.project, trash_ids: ids }),
    );
    const restored = ((body.data && body.data.restored) || []).length;
    app.notify(restored ? app.msg('shell.l2433_0', { restored: restored }) : app.msg('shell.l2433_1'));
    await app.loadExperiments();
    await app.loadPlates();
    if (app.state.onDataChanged) await app.state.onDataChanged();
    await renderTrashList();
  } catch (err) {
    app.handleError(err);
  }
}

function purgeSelectedTrash() {
  const ids = selectedTrashIds();
  if (!ids.length) {
    app.notify(app.msg('shell.l2446_0'));
    return;
  }
  app.askConfirm(
    app.msg('shell.l2450_0', { length: ids.length }),
    async () => {
      try {
        await app.api(
          '/api/trash/purge',
          app.postOptions({ path: app.state.project, trash_ids: ids }),
        );
        app.notify(app.msg('shell.l2457_0'));
        await renderTrashList();
      } catch (err) {
        app.handleError(err);
      }
    },
  );
}

/* ---------------- 实验设计编辑器（b-390） ---------------- */
/* ── b-768：设计页按目的声明显隐 + 两层试剂引用（A5 / A6 / B-2） ──────── */

/* — 急性设计区块的字段键（b-773）：只有声明了其中任一项的目的才显示急性区块。
 *   这里只做「声明 → 显隐」映射，不判断实验目的字面串。 — */
const ACUTE_DESIGN_KEYS = [
  'phase', 'observation_hours', 'observation', 'exposure_mode',
  'renewal_frequency', 'animals_per_unit', 'acute_enabled_rules', 'vehicle',
];

/* — 慢性设计区块的字段键（b-812）：只有声明了其中任一项的目的才显示慢性区块。
 *   **刻意不复用 `observation`**：它在 ACUTE_DESIGN_KEYS 里，复用会整块点亮急性 UI。
 *   这里只做「声明 → 显隐」映射，不判断实验目的字面串。 — */
const CHRONIC_DESIGN_KEYS = [
  'period', 'dosing_frequency', 'observation_timepoints', 'endpoints',
  'duration_days', 'protocol',
];

/**
 * 设计页各块是否可见（B-2）。真源是 `/api/experiment-types` 的
 * ``design_fields`` 声明——前端**不判断 purpose 字面串**，也不自带「哪个目的
 * 有哪些字段」的第二套映射。
 *
 * 兜底：声明缺失 / 接口不可用 / 空清单 → 退回既有那套列（分组 / 组内动物数 /
 * 角色 / 剂量 / 重复），试剂选择器不出现，避免界面开天窗。
 * ``route`` 不在这里：本轮无论声明与否都无条件显示（见 ``#design-route``）。
 */
export function designFieldVisibility(designFields) {
  const declared =
    Array.isArray(designFields) && designFields.length
      ? new Set(designFields)
      : null;
  if (!declared) {
    return {
      declared: false,
      groups: true,
      animals_per_group: true,
      role: true,
      dose: true,
      replicates: true,
      reagent_refs: false,
      acute: false,
      chronic: false,
      control_type: false,
      uses_vehicle: false,
      vehicle_concentration: false,
    };
  }
  return {
    declared: true,
    groups: declared.has('groups'),
    animals_per_group: declared.has('animals_per_group'),
    role: declared.has('role'),
    dose: declared.has('dose'),
    replicates: declared.has('replicates'),
    reagent_refs: declared.has('reagent_refs'),
    acute: ACUTE_DESIGN_KEYS.some((key) => declared.has(key)),
    chronic: CHRONIC_DESIGN_KEYS.some((key) => declared.has(key)),
    control_type: declared.has('control_type'),
    uses_vehicle: declared.has('uses_vehicle'),
    /* 浓度与单位是一个「数值 + 单位」控件：任一声明就显示。 */
    vehicle_concentration:
      declared.has('vehicle_concentration') || declared.has('vehicle_unit'),
  };
}

function refValueText(value) {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'object') {
    return value.name === null || value.name === undefined ? '—' : String(value.name);
  }
  return String(value);
}

/**
 * 引用快照（A5）：**选择那一刻**从试剂库投影，之后库改不回流——这是可复现性的
 * 代价，不是 bug；界面靠 ``reagentRefDiffs`` 让人看得见差异。
 */
export function reagentRefSnapshot(item) {
  /* b-1092：引用快照契约由 reagent.library 服务提供（内置实现与后端同口径）。 */
  return getService('reagent.library').snapshotFromItem(item);
}

/** 快照与库当前值比较的字段（名称顺序即展示顺序）。 */

/**
 * 快照与库当前值的差异（A5「库中已改为 X」提示）。
 * 不比较 ``name``：`/api/reagents` 的名称投影就是 id，拿它比会把 CLI 写入的旧
 * 引用全部误报成「库中变了」；名称不同由触发按钮的摘要体现。
 */
export function reagentRefDiffs(snapshot, current) {
  if (!snapshot || !current) return [];
  /* b-1092：差异规则下沉到 reagent.library 服务；这里只补界面标签。 */
  return getService('reagent.library')
    .diff(snapshot, current)
    .map((row) => ({
      ...row,
      label: app.opt('shell.reagent_field', row.field),
    }));
}

/** 「库中已改为 X」的摘要值：浓度（含单位）优先，否则取第一处差异的库值。 */
export function reagentRefChangedText(current, diffs) {
  if (!current || !diffs || !diffs.length) return '';
  const touchConc = diffs.some(
    (row) => row.field === 'target_conc' || row.field === 'target_unit',
  );
  if (touchConc && current.target_conc !== null && current.target_conc !== undefined) {
    const unit = refValueText(current.target_unit);
    return `${current.target_conc}${unit === '—' ? '' : ` ${unit}`}`;
  }
  return diffs[0].after;
}

function designEditorValues() {
  return {
    treatnum: parseInt($('design-treatnum').value, 10),
    biological: parseInt($('design-biological').value, 10),
    technical: parseInt($('design-technical').value, 10),
  };
}

/**
 * 设计页保存的公共 payload（b-768）：route 从可写控件取；试剂引用只在当前目的
 * 声明了 ``reagent_refs`` 时提交——**没声明就整个不带键**，让服务端按旧值回落，
 * 免得设计页保存把另一个入口（急性视图）写过的引用或 route 抹掉。
 */
function designWritePayload(values, rows) {
  const payload = {
    path: app.state.project,
    exp: app.state.exp,
    treatnum: values.treatnum,
    biological: values.biological,
    technical: values.technical,
    groups: rows,
    route: designRouteValue(),
  };
  if (shell.designColumns && shell.designColumns.reagent_refs) {
    payload.reagent_refs = designExpReagentRefs();
  }
  /* b-773：急性区块与通用区块同页一次保存——声明了急性字段的目的才带这些键；
     没声明就**整个不带**，让服务端按旧值回落（与 reagent_refs / route 同口径）。 */
  if (shell.designColumns && shell.designColumns.acute) {
    const hours = designAcuteText('design-acute-hours');
    const perUnit = designAcuteText('design-acute-animals-per-unit');
    payload.phase = designAcuteText('design-acute-phase') || null;
    payload.observation_hours = hours === '' ? null : Number(hours);
    payload.observation = designAcuteText('design-acute-observation');
    payload.exposure_mode = designAcuteText('design-acute-exposure-mode') || null;
    payload.renewal_frequency = designAcuteText('design-acute-renewal');
    payload.animals_per_unit = perUnit === '' ? null : Number(perUnit);
    payload.acute_enabled_rules = designAcuteEnabledRules();
    payload.vehicle = designAcuteVehiclePayload();
    /* b-777：覆盖理由随同一次保存提交；控件还没渲染时**整键不带**，
       让服务端按旧值回落（与 reagent_refs / route 同口径）。 */
    const overrides = designAcuteOverridesPayload();
    if (overrides !== null) payload.acute_overrides = overrides;
  }
  /* b-812：慢性区块同样「声明了才带键」——否则整键不带，服务端按旧值回落。 */
  if (shell.designColumns && shell.designColumns.chronic) {
    const duration = designAcuteText('design-chronic-duration');
    payload.period = designAcuteText('design-chronic-period') || null;
    payload.duration_days = duration === '' ? null : Number(duration);
    payload.dosing_frequency = designAcuteText('design-chronic-frequency');
    payload.observation_timepoints = designAcuteText('design-chronic-timepoints');
    payload.protocol = designAcuteText('design-chronic-protocol');
    payload.endpoints = designChronicEndpointsPayload();
  }
  return payload;
}

function designRouteValue() {
  const el = $('design-route');
  const value = el && el.value ? el.value.trim() : '';
  return value || null;
}

function designExpReagentRefs() {
  const selector = document.querySelector(
    '#design-reagents-host [data-role="exp-reagents"]',
  );
  return selector ? selectorRefs(selector, 'exp') : [];
}

/* ── 两层试剂选择器（b-768）：折叠式多选，快照在选择时取 ─────────────── */

/** 选择器里存的是 ``Map<试剂 id, 引用快照>``；保存时按它序列化。 */
function selectorRefs(selector, level) {
  if (!selector || !selector._refs) return [];
  return [...selector._refs.values()].map((ref) => {
    const out = {
      id: ref.id,
      name: ref.name || ref.id,
      target_conc: ref.target_conc === undefined ? null : ref.target_conc,
      target_unit: ref.target_unit === undefined ? null : ref.target_unit,
      solvent: ref.solvent === undefined ? null : ref.solvent,
      batch: ref.batch === undefined ? null : ref.batch,
    };
    if (level === 'group' && ref.parent_id) out.parent_id = ref.parent_id;
    return out;
  });
}

/** 实验级当前已选引用（组级「母液来源」下拉的候选之一）。 */
function currentExpRefs() {
  const selector = document.querySelector(
    '#design-reagents-host [data-role="exp-reagents"]',
  );
  if (selector && selector._refs) return [...selector._refs.values()];
  return shell.designExpRefs || [];
}

/**
 * 组级「母液来源」候选（b-881）：实验级引用 ∪ 试剂库里的母液（``reagent_type=stock``），
 * 按 id 去重、排除当前引用自身。这样实验级只放了工作液时，仍能选出「这瓶工作液由哪瓶
 * 母液配来」——候选范围变宽，不改变 ``parent_id`` 的语义。
 */
function parentCandidates(ref) {
  const seen = new Set();
  const out = [];
  const push = (item) => {
    if (!item || !item.id || item.id === ref.id || seen.has(item.id)) return;
    seen.add(item.id);
    out.push(item);
  };
  currentExpRefs().forEach(push);
  (shell.designLibrary || [])
    .filter((item) => item && item.reagent_type === 'stock')
    .forEach(push);
  return out;
}

/** 术语名称 + 一句帮助（帮助补足「该放什么 / 放错会怎样」；只提示，不拦）。 */
function reagentTipText(code, fallback) {
  const entry = app.state.labels[code];
  const name = term(code, fallback);
  const help = entry && entry.help ? entry.help : '';
  return help ? `${name}：${help}` : name;
}

/**
 * 层级提示：``reagent_type`` 与层级**不硬绑**（A6）——放错层只提示、不禁止。
 */
function reagentLevelTip(level, kind) {
  if (!kind) return '';
  if (level === 'exp' && kind !== 'stock') {
    return reagentTipText('shell.design.reagents_belongs_group', app.msg('shell.l2765_0'));
  }
  if (level === 'group' && kind === 'stock') {
    return reagentTipText('shell.design.reagents_belongs_exp', app.msg('shell.l2768_0'));
  }
  return '';
}

/** 单位下拉补一个选项（库里的单位可能不在既定选项表中，如 mg/ml），再选中。 */
function selectUnitValue(select, unit) {
  if (!select || !unit) return;
  const exists = Array.prototype.some.call(
    select.options,
    (option) => option.value === unit,
  );
  if (!exists) {
    const option = document.createElement('option');
    option.value = unit;
    option.textContent = unit;
    select.appendChild(option);
  }
  select.value = unit;
}

/**
 * b-881：勾选组级工作液时同步一次——目标浓度 → 该组剂量，助溶剂浓度 →
 * 该组助溶剂浓度。只管「刚勾选」这一刻；缺字段（老试剂 / 列未声明）就跳过，
 * 不清空、不填 0。重渲染不调用，所以用户手改过的值不会被覆盖。
 */
function syncGroupFromReagent(item, fields) {
  if (!item || item.reagent_type !== 'working') return;
  if (fields.dose && item.target_conc !== null && item.target_conc !== undefined) {
    fields.dose.value = String(item.target_conc);
  }
  if (fields.doseUnit && item.target_unit) {
    selectUnitValue(fields.doseUnit, item.target_unit);
  }
  const solvent = item.solvent;
  if (!solvent || typeof solvent !== 'object') return;
  if (
    fields.vehicle &&
    solvent.concentration !== null &&
    solvent.concentration !== undefined &&
    solvent.concentration !== ''
  ) {
    fields.vehicle.value = String(solvent.concentration);
  }
  if (fields.vehicleUnit && solvent.unit) {
    selectUnitValue(fields.vehicleUnit, solvent.unit);
  }
}

function reagentOptionLabel(item) {
  const conc =
    item.target_conc === null || item.target_conc === undefined
      ? ''
      : ` · ${item.target_conc} ${reagentUnitText(item.target_unit)}`;
  return `${reagentName(item)} · ${reagentKindText(item.reagent_type)}${conc}`;
}

function buildReagentOption(id, text, checked) {
  const li = document.createElement('li');
  const label = document.createElement('label');
  label.className = 'design-reagent-option';
  const input = document.createElement('input');
  input.type = 'checkbox';
  input.dataset.reagentId = id;
  input.checked = Boolean(checked);
  label.appendChild(input);
  label.appendChild(document.createTextNode(text));
  li.appendChild(label);
  return li;
}

function buildRefDiffNote(ref, current, diffs) {
  const box = document.createElement('details');
  box.className = 'design-reagent-diff';
  const summary = document.createElement('summary');
  summary.textContent = `${term('shell.design.reagents_changed', '库中已改为')} ${reagentRefChangedText(
    current,
    diffs,
  )}`;
  box.appendChild(summary);
  const ul = document.createElement('ul');
  diffs.forEach((row) => {
    const li = document.createElement('li');
    li.textContent = `${row.label}：${row.before} → ${row.after}`;
    ul.appendChild(li);
  });
  box.appendChild(ul);
  return box;
}

function buildParentSelect(ref, onChange) {
  const wrap = document.createElement('label');
  wrap.className = 'design-reagent-parent';
  wrap.appendChild(
    document.createTextNode(`${term('shell.design.reagents_parent', '母液来源')}：`),
  );
  const select = document.createElement('select');
  select.dataset.parentFor = ref.id;
  const none = document.createElement('option');
  none.value = '';
  none.textContent = term('shell.design.reagents_parent_none', '不指定');
  select.appendChild(none);
  const parents = parentCandidates(ref);
  parents.forEach((parent) => {
    const option = document.createElement('option');
    option.value = parent.id;
    option.textContent = parent.name || parent.id;
    select.appendChild(option);
  });
  select.value = ref.parent_id || '';
  select.disabled = parents.length === 0;
  select.addEventListener('change', () => {
    ref.parent_id = select.value || null;
    if (onChange) onChange();
  });
  wrap.appendChild(select);
  return wrap;
}

/**
 * 折叠式多选（无浮层，``<details>`` 原生展开）：
 * - 选项来自试剂库；已选项即使不在库里也回显（标注「不在库中」）。
 * - 勾选那一刻取快照（``reagentRefSnapshot``）；库改不回流，差异另行提示。
 * - 组级每个已选项带「母液来源」下拉，写 ``parent_id``（A6）。
 */
function buildReagentSelector(level, refs, options) {
  const library = (options && options.library) || [];
  const byId = new Map(library.map((item) => [item.id, item]));
  const chosen = new Map();
  (refs || []).forEach((ref) => {
    if (!ref || !ref.id) return;
    const copy = {
      id: ref.id,
      name: ref.name || ref.id,
      target_conc: ref.target_conc === undefined ? null : ref.target_conc,
      target_unit: ref.target_unit === undefined ? null : ref.target_unit,
      solvent: ref.solvent === undefined ? null : ref.solvent,
      batch: ref.batch === undefined ? null : ref.batch,
    };
    if (level === 'group') copy.parent_id = ref.parent_id || null;
    chosen.set(copy.id, copy);
  });

  const root = document.createElement('details');
  root.className = `design-reagent design-reagent--${level}`;
  root.dataset.role = level === 'group' ? 'group-reagents' : 'exp-reagents';
  root._refs = chosen;

  const summary = document.createElement('summary');
  summary.className = 'design-reagent-summary';
  root.appendChild(summary);

  const body = document.createElement('div');
  body.className = 'design-reagent-body';
  root.appendChild(body);

  const optionList = document.createElement('ul');
  optionList.className = 'design-reagent-options';
  body.appendChild(optionList);

  const empty = document.createElement('p');
  empty.className = 'hint design-reagent-empty';
  empty.textContent = term(
    'shell.design.reagents_empty',
    app.msg('shell.l2932_0'),
  );
  empty.hidden = library.length > 0;
  body.appendChild(empty);

  const chips = document.createElement('ul');
  chips.className = 'design-reagent-chips';
  body.appendChild(chips);

  const updateSummary = () => {
    const names = [...chosen.values()].map((ref) => ref.name || ref.id);
    summary.textContent = names.length
      ? names.join('、')
      : (options && options.placeholder) || term('shell.design.reagents_none', '未选择');
    root.classList.toggle('is-empty', names.length === 0);
  };

  const rebuildChips = () => {
    chips.innerHTML = '';
    [...chosen.values()].forEach((ref) => {
      const current = byId.get(ref.id);
      const li = document.createElement('li');
      li.className = 'design-reagent-chip';
      const text = document.createElement('span');
      const conc =
        ref.target_conc === null || ref.target_conc === undefined
          ? ''
          : ` ${ref.target_conc}${ref.target_unit ? ` ${ref.target_unit}` : ''}`;
      text.textContent = `${ref.name || ref.id}${conc}`;
      li.appendChild(text);
      if (level === 'group') {
        li.appendChild(buildParentSelect(ref));
      }
      if (current) {
        const diffs = reagentRefDiffs(ref, current);
        if (diffs.length) li.appendChild(buildRefDiffNote(ref, current, diffs));
        const tip = reagentLevelTip(level, current.reagent_type);
        if (tip) {
          const tipEl = document.createElement('span');
          tipEl.className = 'design-reagent-tip';
          tipEl.textContent = tip;
          li.appendChild(tipEl);
        }
      }
      chips.appendChild(li);
    });
  };

  const refresh = () => {
    updateSummary();
    rebuildChips();
  };

  library.forEach((item) => {
    optionList.appendChild(
      buildReagentOption(item.id, reagentOptionLabel(item), chosen.has(item.id)),
    );
  });
  [...chosen.values()].forEach((ref) => {
    if (byId.has(ref.id)) return;
    optionList.appendChild(
      buildReagentOption(ref.id, app.msg('shell.l2993_0', { id: ref.name || ref.id }), true),
    );
  });

  optionList.addEventListener('change', (event) => {
    const input = event.target.closest && event.target.closest('input[data-reagent-id]');
    if (!input) return;
    const id = input.dataset.reagentId;
    if (input.checked) {
      const item = byId.get(id);
      const snapshot = item ? reagentRefSnapshot(item) : { id, name: id };
      if (level === 'group') {
        snapshot.parent_id = (chosen.get(id) || {}).parent_id || null;
      }
      chosen.set(id, snapshot);
      /* b-881：只在「用户刚勾选」这一刻通知一次，重渲染不回调（不覆盖手改值）。 */
      if (item && options && typeof options.onPick === 'function') {
        options.onPick(item);
      }
    } else {
      chosen.delete(id);
    }
    refresh();
  });

  root._refresh = refresh;
  refresh();
  return root;
}

/** 实验级选择变了：组级「母液来源」候选要跟着变（已存 parent_id 不静默丢）。 */
function refreshGroupParentSelects() {
  document
    .querySelectorAll('#design-groups-body [data-role="group-reagents"]')
    .forEach((node) => {
      if (typeof node._refresh === 'function') node._refresh();
    });
}

/**
 * 按目的声明显隐组表列 / 重复设置。``columns`` 为 ``null``（还没渲染完）时
 * 视为既有那套列。
 */
function applyDesignColumns(columns) {
  const visible = (col) => {
    if (!columns) return col !== 'reagent_refs';
    if (col === 'id' || col === 'label' || col === 'actions') return Boolean(columns.groups);
    if (col === 'reagent_refs') return Boolean(columns.reagent_refs);
    return Boolean(columns[col]);
  };
  document
    .querySelectorAll('#design-groups-table [data-col]')
    .forEach((node) => {
      node.hidden = !visible(node.dataset.col);
    });
  const groupsOn = !columns || columns.groups !== false;
  ['design-groups-title', 'design-groups-table', 'design-groups-hint'].forEach((id) => {
    const node = $(id);
    if (node) node.hidden = !groupsOn;
  });
  const addRow = $('design-add-group-row');
  if (addRow) addRow.hidden = !groupsOn;
  if (!groupsOn) {
    const empty = $('design-groups-empty');
    if (empty) empty.hidden = true;
  }
  const replicatesOn = !columns || columns.replicates !== false;
  ['design-replicates-title', 'design-replicates'].forEach((id) => {
    const node = $(id);
    if (node) node.hidden = !replicatesOn;
  });
}

/** 渲染实验级母液块（只在目的声明了 reagent_refs 时出现）。 */
function renderDesignReagents(design, library, columns) {
  const block = $('design-reagents-block');
  const host = $('design-reagents-host');
  if (!block || !host) return;
  host.innerHTML = '';
  const show = Boolean(columns && columns.reagent_refs);
  block.hidden = !show;
  shell.designExpRefs = show ? (design.reagent_refs || []) : [];
  if (!show) return;
  const selector = buildReagentSelector('exp', shell.designExpRefs, {
    library,
    placeholder: term('shell.design.reagents_none', '未选择'),
  });
  selector.addEventListener('change', () => {
    shell.designExpRefs = selectorRefs(selector, 'exp');
    refreshGroupParentSelects();
  });
  host.appendChild(selector);
  /* b-881：只说清这一栏该放什么、放错会怎样；不报错、不禁止选择。 */
  const scope = document.createElement('p');
  scope.className = 'hint design-reagent-scope';
  scope.textContent = reagentTipText('shell.design.reagents_scope_hint', app.msg('shell.l3088_0'));
  host.appendChild(scope);
}

async function loadDesignReagentLibrary() {
  if (!app.state.project) return [];
  try {
    /* b-1092：设计页试剂选择器经 reagent.library 服务读取。 */
    const rows = await getService('reagent.library').list({
      path: app.state.project,
      q: '',
    });
    return Array.isArray(rows) ? rows : [];
  } catch (err) {
    /* 试剂库取不到时按空库处理：选择器显示可读提示，设计页其余部分照常可编辑。 */
    return [];
  }
}

/* ── 设计页的急性区块（b-773 · 6-2） ─────────────────────────────────
 * 用户 2026-12-08 拍板：急性专属字段进「设计」子树，与通用设计区块**同页一次保存**。
 * 字段显隐仍由 `design_fields` 声明驱动；判据检查与浓度列表留在急性视图，这里只放
 * 一个打开它的按钮（单一入口）。b-777：判据**覆盖理由**的编辑入口也在这个区块
 * （急性视图只读后不能把写覆盖的能力丢掉）。 */
let designAcuteState = { enabledRules: [], vehicle: null, overrides: {} };

function labelValues(code) {
  const entry = app.state.labels[code];
  return entry && entry.values ? entry.values : {};
}

function designAcuteWrap(labelText, control, hintText) {
  const wrap = document.createElement('div');
  wrap.className = 'field';
  const label = document.createElement('label');
  label.textContent = labelText;
  if (control.id) label.htmlFor = control.id;
  wrap.appendChild(label);
  wrap.appendChild(control);
  const hint = document.createElement('p');
  hint.className = 'hint';
  hint.textContent = hintText || '';
  wrap.appendChild(hint);
  return wrap;
}

function designAcuteInput(id, type, value, extra) {
  const input = document.createElement('input');
  input.id = id;
  input.type = type || 'text';
  Object.assign(input, extra || {});
  input.value = value === null || value === undefined ? '' : String(value);
  return input;
}

function designAcuteSelect(id, options, selected) {
  const select = document.createElement('select');
  select.id = id;
  Object.keys(options).forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    option.textContent = options[value];
    select.appendChild(option);
  });
  select.value = selected === null || selected === undefined ? '' : String(selected);
  return select;
}

/** 实验级急性字段 + 组级助溶剂（组级列在组表里，见 addDesignGroupRow）。 */
function renderDesignAcute(design, columns) {
  const block = $('design-acute-block');
  const fields = $('design-acute-fields');
  const vehicleHost = $('design-acute-vehicle');
  const rulesHost = $('design-acute-rules');
  if (!block || !fields || !vehicleHost || !rulesHost) return;
  const show = Boolean(columns && columns.acute);
  block.hidden = !show;
  designAcuteState = {
    enabledRules: Array.isArray(design.acute_enabled_rules)
      ? design.acute_enabled_rules.slice()
      : [],
    vehicle: design.vehicle || null,
    overrides: design.acute_overrides || {},
  };
  fields.innerHTML = '';
  vehicleHost.innerHTML = '';
  rulesHost.innerHTML = '';
  if (!show) return;

  const phaseOptions = Object.assign({ '': app.term('shell.l3175_0') }, labelValues('shell.design.phase_values'));
  fields.appendChild(designAcuteWrap(
    term('acute.phase', '阶段'),
    designAcuteSelect('design-acute-phase', phaseOptions, design.phase || ''),
    app.msg('shell.l3179_0'),
  ));
  fields.appendChild(designAcuteWrap(
    term('acute.observation_hours', '观察期'),
    designAcuteInput('design-acute-hours', 'number', design.observation_hours, {
      inputMode: 'decimal',
      min: '0',
      step: 'any',
    }),
    app.msg('shell.l3188_0'),
  ));
  fields.appendChild(designAcuteWrap(
    term('acute.exposure_mode', '暴露方式'),
    designAcuteSelect(
      'design-acute-exposure-mode',
      labelValues('acute.exposure_mode_values'),
      design.exposure_mode || '',
    ),
    app.msg('shell.l3197_0'),
  ));
  fields.appendChild(designAcuteWrap(
    term('acute.renewal_frequency', '换液频率'),
    designAcuteInput('design-acute-renewal', 'text', design.renewal_frequency, {
      placeholder: app.term('shell.l3202_0'),
    }),
    app.msg('shell.l3204_0'),
  ));
  fields.appendChild(designAcuteWrap(
    term('acute.animals_per_unit', '每皿只数'),
    designAcuteInput('design-acute-animals-per-unit', 'number', design.animals_per_unit, {
      inputMode: 'numeric',
      min: '1',
      step: '1',
    }),
    app.msg('shell.l3213_0'),
  ));
  fields.appendChild(designAcuteWrap(
    term('acute.observation', '观察指标'),
    designAcuteInput('design-acute-observation', 'text', (design.observation || []).join('、'), {
      placeholder: app.msg('shell.l3218_0'),
    }),
    app.msg('shell.l3220_0'),
  ));

  const vehicle = design.vehicle || {};
  vehicleHost.appendChild(designAcuteWrap(
    app.term('shell.l3225_0'),
    designAcuteInput('design-acute-vehicle-name', 'text', vehicle.name || ''),
    app.term('shell.l3227_0'),
  ));
  const concWrap = document.createElement('div');
  concWrap.className = 'unit-field';
  concWrap.appendChild(designAcuteInput(
    'design-acute-vehicle-concentration', 'number', vehicle.concentration,
    { min: '0', step: 'any' },
  ));
  const unitSelect = document.createElement('select');
  unitSelect.id = 'design-acute-vehicle-unit';
  unitSelect.className = 'unit-field-unit';
  fillUnitOptions(unitSelect, 'acute.vehicle_units', vehicle.unit || 'vol%');
  concWrap.appendChild(unitSelect);
  vehicleHost.appendChild(designAcuteWrap(app.msg('shell.l3240_0'), concWrap, app.msg('shell.l3240_1')));
  vehicleHost.appendChild(designAcuteWrap(
    app.term('shell.l3242_0'),
    designAcuteSelect('design-acute-vehicle-source', labelValues('acute.vehicle_source'), vehicle.source || 'manual'),
    app.msg('shell.l3244_0'),
  ));

  loadDesignAcuteRules(rulesHost);
}

/** 慢性设计区块（b-812）：周期档位 / 周期天数 / 给药频率 / 观察时点 / 终点 / 流程。 */
function renderDesignChronic(design, columns) {
  const block = $('design-chronic-block');
  const fields = $('design-chronic-fields');
  const endpointsBody = $('design-chronic-endpoints-body');
  if (!block || !fields || !endpointsBody) return;
  const show = Boolean(columns && columns.chronic);
  block.hidden = !show;
  fields.innerHTML = '';
  endpointsBody.innerHTML = '';
  if (!show) return;

  const periodOptions = Object.assign(
    { '': term('chronic.period_empty', '不填') },
    labelValues('chronic.period'),
  );
  fields.appendChild(designAcuteWrap(
    term('chronic.period', '周期档位'),
    designAcuteSelect('design-chronic-period', periodOptions, design.period || ''),
    app.msg('shell.l3269_0'),
  ));
  fields.appendChild(designAcuteWrap(
    term('chronic.duration_days', '周期（天）'),
    designAcuteInput('design-chronic-duration', 'number', design.duration_days, {
      inputMode: 'numeric', min: '0', step: 'any',
    }),
    app.msg('shell.l3276_0'),
  ));

  /* 给药频率：预设（datalist）+ 自定义文本 */
  const freqInput = designAcuteInput(
    'design-chronic-frequency', 'text', design.dosing_frequency,
    { placeholder: app.msg('shell.l3282_0') },
  );
  freqInput.setAttribute('list', 'design-chronic-frequency-presets');
  const freqWrap = designAcuteWrap(
    term('chronic.dosing_frequency', '给药频率'), freqInput, '可选预设，也可自定义',
  );
  const datalist = document.createElement('datalist');
  datalist.id = 'design-chronic-frequency-presets';
  Object.keys(labelValues('chronic.dosing_frequency')).forEach((value) => {
    const option = document.createElement('option');
    option.value = value;
    datalist.appendChild(option);
  });
  freqWrap.appendChild(datalist);
  fields.appendChild(freqWrap);

  fields.appendChild(designAcuteWrap(
    term('chronic.observation_timepoints', '观察时点'),
    designAcuteInput(
      'design-chronic-timepoints', 'text',
      (design.observation_timepoints || []).join('、'),
      { placeholder: app.msg('shell.l3303_0') },
    ),
    app.msg('shell.l3305_0')
      + app.msg('shell.l3306_0'),
  ));

  /* 实验流程（本批把 protocol 的写路径打通）：每行一步 */
  const protocol = document.createElement('textarea');
  protocol.id = 'design-chronic-protocol';
  protocol.rows = 4;
  protocol.value = (design.protocol || []).join('\n');
  fields.appendChild(designAcuteWrap(
    term('shell.design.protocol', '实验流程'), protocol, '每行一步，可留空',
  ));

  const endpoints = Array.isArray(design.endpoints) ? design.endpoints : [];
  if (!endpoints.length) {
    addDesignEndpointRow({});
  } else {
    endpoints.forEach((endpoint) => addDesignEndpointRow(endpoint));
  }
  const addBtn = $('design-chronic-endpoint-add');
  if (addBtn) addBtn.onclick = () => addDesignEndpointRow({});
}

/** 终点表的一行：名称（与记录 series 对齐）/ 单位 / 该终点自己的观察时点。 */
function addDesignEndpointRow(endpoint) {
  const tbody = $('design-chronic-endpoints-body');
  if (!tbody) return;
  const values = endpoint || {};
  const row = document.createElement('tr');
  const makeCell = (field, placeholder) => {
    const cell = document.createElement('td');
    const input = document.createElement('input');
    input.type = 'text';
    input.dataset.endpointField = field;
    input.placeholder = placeholder;
    input.value = field === 'timepoints'
      ? (values.timepoints || []).join('、')
      : (values[field] == null ? '' : String(values[field]));
    cell.appendChild(input);
    return cell;
  };
  row.appendChild(makeCell('name', app.term('shell.l3346_0')));
  row.appendChild(makeCell('unit', app.term('shell.l3347_0')));
  row.appendChild(makeCell('timepoints', app.term('shell.l3348_0')));
  const action = document.createElement('td');
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'secondary mini-btn';
  remove.textContent = term('chronic.endpoint_remove', '删除');
  remove.onclick = () => row.remove();
  action.appendChild(remove);
  row.appendChild(action);
  tbody.appendChild(row);
}

/** 终点表的提交值：名称为空的行丢弃（与 validation 的必填口径一致）。 */
function designChronicEndpointsPayload() {
  const tbody = $('design-chronic-endpoints-body');
  if (!tbody) return [];
  const value = (row, field) => {
    const input = row.querySelector(`[data-endpoint-field="${field}"]`);
    return input ? String(input.value || '').trim() : '';
  };
  return [...tbody.querySelectorAll('tr')]
    .map((row) => ({
      name: value(row, 'name'),
      unit: value(row, 'unit') || null,
      timepoints: value(row, 'timepoints'),
    }))
    .filter((item) => item.name);
}

async function loadDesignAcuteRules(rulesHost) {
  const expId = app.state.exp;
  if (!app.state.project || !expId) return;
  try {
    const body = await app.api(
      app.withQuery('/api/acute/check', { path: app.state.project, exp: expId }),
    );
    /* 切实验后迟到的响应不覆盖新实验的勾选。 */
    if (app.state.exp !== expId) return;
    const data = body.data || {};
    const defaults = data.not_applicable_default || [];
    const enabled = new Set(data.enabled_rules || designAcuteState.enabledRules);
    designAcuteState.enabledRules = [...enabled];
    rulesHost.innerHTML = '';
    if (!defaults.length) {
      const empty = document.createElement('p');
      empty.className = 'hint';
      empty.textContent = term('shell.app.no_criteria_enabled');
      rulesHost.appendChild(empty);
      renderDesignAcuteOverrides(rulesHost, data);
      return;
    }
    defaults.forEach((ruleId) => {
      const row = document.createElement('div');
      row.className = 'applicability-row';
      const label = document.createElement('label');
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.dataset.enableRule = ruleId;
      box.checked = enabled.has(ruleId);
      label.appendChild(box);
      label.appendChild(document.createTextNode(
        `${ruleId}（${box.checked ? app.term('shell.l3409_90') : app.term('shell.l3409_91')}）`,
      ));
      row.appendChild(label);
      rulesHost.appendChild(row);
    });
    renderDesignAcuteOverrides(rulesHost, data);
  } catch (err) {
    /* 判据取不到时保留已存值：保存仍带上 design.acute_enabled_rules，不清空。 */
  }
}

/**
 * b-777：判据覆盖理由的编辑控件（形状照搬急性视图只读化前的那一块：
 * ``.override-row`` + 勾选 ``data-override-rule`` + 理由框 ``data-override-reason``）。
 * 只给「本轮判据真触发」的规则，以及已存覆盖的规则（让旧覆盖仍可改 / 清）。
 */
function renderDesignAcuteOverrides(host, data) {
  const overrides = data.overrides || designAcuteState.overrides || {};
  designAcuteState.overrides = { ...overrides };
  const groups = acuteFindingGroups(data.findings || []).filter(
    (group) => !group.deferred && !group.notApplicable,
  );
  const ruleIds = groups.map((group) => group.ruleId);
  Object.keys(overrides).forEach((ruleId) => {
    if (!ruleIds.includes(ruleId)) ruleIds.push(ruleId);
  });
  if (!ruleIds.length) return;
  const heading = document.createElement('h4');
  heading.textContent = term('acute.override', '覆盖');
  host.appendChild(heading);
  ruleIds.forEach((ruleId) => {
    const row = document.createElement('div');
    row.className = 'override-row';
    const label = document.createElement('label');
    label.className = 'inline-check';
    const checkbox = document.createElement('input');
    checkbox.type = 'checkbox';
    checkbox.dataset.overrideRule = ruleId;
    checkbox.checked = Object.prototype.hasOwnProperty.call(overrides, ruleId);
    label.appendChild(checkbox);
    label.appendChild(document.createTextNode(`${ruleId} · ${term('acute.override', '覆盖')}`));
    row.appendChild(label);
    const reason = document.createElement('input');
    reason.type = 'text';
    reason.placeholder = term('acute.override_reason', '覆盖理由');
    reason.dataset.overrideReason = ruleId;
    reason.value = typeof overrides[ruleId] === 'string' ? overrides[ruleId] : '';
    row.appendChild(reason);
    host.appendChild(row);
  });
}

function designAcuteText(id) {
  const node = $(id);
  return node ? String(node.value || '').trim() : '';
}

function designAcuteEnabledRules() {
  const boxes = document.querySelectorAll('#design-acute-rules [data-enable-rule]');
  if (!boxes.length) return designAcuteState.enabledRules.slice();
  return [...boxes].filter((box) => box.checked).map((box) => box.dataset.enableRule);
}

/* b-777：勾选中的覆盖 → ``{rule_id: 理由}``；没有控件时返回 null（=不提交该键）。 */
function designAcuteOverridesPayload() {
  const boxes = document.querySelectorAll('#design-acute-rules [data-override-rule]');
  if (!boxes.length) return null;
  const result = {};
  boxes.forEach((box) => {
    const ruleId = box.dataset.overrideRule;
    const reasonInput = document.querySelector(
      `#design-acute-rules [data-override-reason="${ruleId}"]`,
    );
    if (box.checked) {
      result[ruleId] = (reasonInput && reasonInput.value.trim()) || '';
    }
  });
  return result;
}

function designAcuteVehiclePayload() {
  const name = designAcuteText('design-acute-vehicle-name');
  if (!name) return null;
  const saved = designAcuteState.vehicle || {};
  const concNode = $('design-acute-vehicle-concentration');
  const raw = concNode && concNode.value !== '' ? parseFloat(concNode.value) : null;
  return {
    entity_id: saved.name === name ? saved.entity_id || null : null,
    name,
    concentration: Number.isFinite(raw) ? raw : null,
    unit: ($('design-acute-vehicle-unit') || {}).value || null,
    source: ($('design-acute-vehicle-source') || {}).value || 'manual',
  };
}

function currentDesignRows() {
  const rows = [];
  const priorGroups =
    shell.designDetail && shell.designDetail.design && shell.designDetail.exp_id === app.state.exp
      ? shell.designDetail.design.groups || []
      : [];
  document.querySelectorAll('#design-groups-body tr').forEach((tr) => {
    const get = (name) => tr.querySelector(`[data-group="${name}"]`);
    const doseEl = get('dose');
    const unitEl = get('dose_unit');
    const animalsEl = get('animals_per_group');
    const roleEl = get('role');
    const id = (get('id') || {}).value || '';
    /* b-768：列可能按目的声明隐藏——没显示的列不改值，原样带回旧组的对应字段，
       别让「隐藏」等于「静默清空」。 */
    const prior = priorGroups.find((group) => group.id === id) || null;
    /* b-429：本轮界面只编辑剂量与单位；组级助溶剂 / 对照细分先原样带着走，
       避免保存设计时静默丢字段。b-773：声明了急性组级列时优先读控件，
       没声明的目的仍按 groupExtra 原样带回旧值。 */
    const extra = tr.dataset.groupExtra ? JSON.parse(tr.dataset.groupExtra) : {};
    const controlEl = get('control_type');
    const usesEl = get('uses_vehicle');
    const concEl = get('vehicle_concentration');
    const concUnitEl = get('vehicle_unit');
    const row = {
      id,
      label: (get('label') || {}).value || '',
      animals_per_group: animalsEl
        ? parseInt(animalsEl.value, 10)
        : prior && prior.animals_per_group != null
          ? prior.animals_per_group
          : NaN,
      role: (roleEl && roleEl.value) || (prior && prior.role) || 'test',
      dose: doseEl
        ? doseEl.value !== ''
          ? parseFloat(doseEl.value)
          : null
        : prior && prior.dose != null
          ? prior.dose
          : null,
      dose_unit: doseEl
        ? unitEl && unitEl.value
          ? unitEl.value
          : null
        : (prior && prior.dose_unit) || null,
      control_type: controlEl ? controlEl.value || null : extra.control_type || null,
      uses_vehicle: usesEl ? Boolean(usesEl.checked) : Boolean(extra.uses_vehicle),
      vehicle_concentration: concEl
        ? concEl.value === ''
          ? null
          : parseFloat(concEl.value)
        : extra.vehicle_concentration == null
          ? null
          : extra.vehicle_concentration,
      vehicle_unit: concUnitEl ? concUnitEl.value || null : extra.vehicle_unit || null,
    };
    /* b-768：组级试剂引用只在目的声明了 reagent_refs 时提交；没声明就不带键，
       服务端按组 id 回落旧值，避免设计页保存抹掉别的入口写过的引用。 */
    if (shell.designColumns && shell.designColumns.reagent_refs) {
      const selector = tr.querySelector('[data-role="group-reagents"]');
      row.reagent_refs = selector ? selectorRefs(selector, 'group') : [];
    }
    rows.push(row);
  });
  return rows;
}

function syncDesignTreatnumFromRows() {
  const el = $('design-treatnum');
  if (el) el.value = String(document.querySelectorAll('#design-groups-body tr').length);
}

/* b-627：组内动物数与生物学重复数各自独立，不再随它联动。 */

function addDesignGroupRow(showDose, group) {
  const tbody = $('design-groups-body');
  if (!tbody) return;
  tbody.dataset.showDose = showDose ? '1' : '0';
  const used = new Set(currentDesignRows().map((row) => row.id));
  let id = group && group.id;
  if (!id) {
    let index = 1;
    while (used.has(`G${index}`)) index += 1;
    id = `G${index}`;
  }
  const values = {
    id,
    /* b-825：组标签可留空——已有组保留原标签（含空串），新行也给空，靠 placeholder 提示。 */
    label: (group && group.label) || '',
    animals_per_group:
      group && group.animals_per_group != null
        ? group.animals_per_group
        : designEditorValues().biological || 3,
    role: (group && group.role) || 'test',
    dose: group && group.dose != null ? group.dose : null,
    dose_unit: (group && group.dose_unit) || null,
  };

  const row = document.createElement('tr');
  row.dataset.groupExtra = JSON.stringify({
    control_type: (group && group.control_type) || null,
    uses_vehicle: Boolean(group && group.uses_vehicle),
    vehicle_concentration:
      group && group.vehicle_concentration != null ? group.vehicle_concentration : null,
    vehicle_unit: (group && group.vehicle_unit) || null,
  });
  const textCell = (name, value) => {
    const td = document.createElement('td');
    td.dataset.col = name;
    const input = document.createElement('input');
    input.type = 'text';
    input.dataset.group = name;
    input.value = value == null ? '' : String(value);
    if (name === 'id') input.setAttribute('aria-label', term('shell.design.group_id', '组编号'));
    if (name === 'label') {
      input.setAttribute('aria-label', term('shell.design.group_label', '组标签'));
      input.placeholder = app.term('shell.l3620_0'); /* b-825 */
    }
    td.appendChild(input);
    row.appendChild(td);
  };
  textCell('id', values.id);
  textCell('label', values.label);

  const animalsCell = document.createElement('td');
  animalsCell.dataset.col = 'animals_per_group';
  const animalsInput = document.createElement('input');
  animalsInput.type = 'number';
  animalsInput.min = '1';
  animalsInput.dataset.group = 'animals_per_group';
  animalsInput.setAttribute(
    'aria-label',
    term('shell.design.group_animals', '组内动物数'),
  );
  animalsInput.value = values.animals_per_group == null ? '' : String(values.animals_per_group);
  animalsCell.appendChild(animalsInput);
  row.appendChild(animalsCell);

  const roleCell = document.createElement('td');
  roleCell.dataset.col = 'role';
  const roleSelect = document.createElement('select');
  roleSelect.dataset.group = 'role';
  roleSelect.setAttribute('aria-label', term('shell.design.group_role', '角色'));
  ['control', 'test'].forEach((role) => {
    const option = document.createElement('option');
    option.value = role;
    option.textContent = roleLabel(role);
    roleSelect.appendChild(option);
  });
  roleSelect.value = values.role === 'control' ? 'control' : 'test';
  roleCell.appendChild(roleSelect);
  row.appendChild(roleCell);

  /* b-881：组级选择器勾选工作液时要同步的输入框；列未声明时为 null（跳过同步）。 */
  const syncFields = { dose: null, doseUnit: null, vehicle: null, vehicleUnit: null };

  /* b-773：急性组级字段（对照类型 / 用助溶剂 / 组助溶剂浓度）。只在目的声明时出现；
     未声明时不渲染控件，currentDesignRows 按 groupExtra 原样带回旧值。 */
  if (shell.designColumns && shell.designColumns.control_type) {
    const controlCell = document.createElement('td');
    controlCell.dataset.col = 'control_type';
    const controlSelect = document.createElement('select');
    controlSelect.dataset.group = 'control_type';
    controlSelect.setAttribute('aria-label', term('acute.control_type', '对照类型'));
    const controlValues = labelValues('acute.control_type');
    Object.keys(controlValues).forEach((value) => {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = controlValues[value];
      controlSelect.appendChild(option);
    });
    controlSelect.value = group && group.control_type ? group.control_type : '';
    const syncControlType = (clear) => {
      const isControl = roleSelect.value === 'control';
      controlSelect.disabled = !isControl;
      if (clear && !isControl) controlSelect.value = '';
    };
    roleSelect.addEventListener('change', () => syncControlType(true));
    /* 首次渲染不清已有值（b-764 口径）：只禁用，用户改角色时才清空。 */
    syncControlType(false);
    controlCell.appendChild(controlSelect);
    row.appendChild(controlCell);
  }

  if (shell.designColumns && shell.designColumns.uses_vehicle) {
    const vehicleCell = document.createElement('td');
    vehicleCell.dataset.col = 'uses_vehicle';
    const labelEl = document.createElement('label');
    labelEl.className = 'inline-check';
    const check = document.createElement('input');
    check.type = 'checkbox';
    check.dataset.group = 'uses_vehicle';
    check.setAttribute('aria-label', term('acute.uses_vehicle', '用助溶剂'));
    check.checked = Boolean(group && group.uses_vehicle);
    labelEl.appendChild(check);
    labelEl.appendChild(document.createTextNode(term('acute.uses_vehicle', '用助溶剂')));
    vehicleCell.appendChild(labelEl);
    row.appendChild(vehicleCell);
  }

  if (shell.designColumns && shell.designColumns.vehicle_concentration) {
    const concCell = document.createElement('td');
    concCell.dataset.col = 'vehicle_concentration';
    const concWrap = document.createElement('div');
    concWrap.className = 'unit-field';
    const concInput = document.createElement('input');
    concInput.type = 'number';
    concInput.min = '0';
    concInput.step = 'any';
    concInput.dataset.group = 'vehicle_concentration';
    concInput.setAttribute('aria-label', term('acute.vehicle_concentration', '助溶剂浓度'));
    concInput.value = group && group.vehicle_concentration != null
      ? String(group.vehicle_concentration)
      : '';
    concWrap.appendChild(concInput);
    const concUnit = document.createElement('select');
    concUnit.dataset.group = 'vehicle_unit';
    concUnit.className = 'unit-field-unit';
    concUnit.setAttribute('aria-label', term('acute.vehicle_units'));
    fillUnitOptions(concUnit, 'acute.vehicle_units', (group && group.vehicle_unit) || 'vol%');
    concWrap.appendChild(concUnit);
    concCell.appendChild(concWrap);
    row.appendChild(concCell);
    syncFields.vehicle = concInput;
    syncFields.vehicleUnit = concUnit;
  }

  if (showDose) {
    const doseCell = document.createElement('td');
    doseCell.dataset.col = 'dose';
    const doseWrap = document.createElement('div');
    doseWrap.className = 'unit-field';
    const doseInput = document.createElement('input');
    doseInput.type = 'number';
    doseInput.step = '0.01';
    doseInput.min = '0';
    doseInput.dataset.group = 'dose';
    doseInput.setAttribute('aria-label', term('shell.design.group_dose', '剂量'));
    doseInput.value = values.dose == null ? '' : String(values.dose);
    doseWrap.appendChild(doseInput);
    const unitSelect = document.createElement('select');
    unitSelect.dataset.group = 'dose_unit';
    unitSelect.setAttribute(
      'aria-label',
      term('shell.design.group_dose_unit', '剂量单位'),
    );
    fillUnitOptions(unitSelect, 'shell.design.dose_units', values.dose_unit || 'mg/l');
    doseWrap.appendChild(unitSelect);
    doseCell.appendChild(doseWrap);
    row.appendChild(doseCell);
    syncFields.dose = doseInput;
    syncFields.doseUnit = unitSelect;
  }

  /* b-768：组级试剂引用（工作液 / 试剂盒 / 缓冲液）——补充实验级母液，不覆盖。 */
  if (shell.designColumns && shell.designColumns.reagent_refs) {
    const reagentCell = document.createElement('td');
    reagentCell.dataset.col = 'reagent_refs';
    const selector = buildReagentSelector('group', group && group.reagent_refs, {
      library: shell.designLibrary || [],
      placeholder: term('shell.design.reagents_none', '未选择'),
      onPick: (item) => syncGroupFromReagent(item, syncFields),
    });
    reagentCell.appendChild(selector);
    row.appendChild(reagentCell);
  }

  const actionCell = document.createElement('td');
  actionCell.dataset.col = 'actions';
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'secondary mini-btn';
  remove.textContent = term('shell.design.remove_group', '删除本组');
  remove.addEventListener('click', () => {
    row.remove();
    syncDesignTreatnumFromRows();
  });
  actionCell.appendChild(remove);
  row.appendChild(actionCell);

  tbody.appendChild(row);
  syncDesignTreatnumFromRows();
}

function syncDesignRowsToTreatnum() {
  const rowCount = document.querySelectorAll('#design-groups-body tr').length;
  const target = designEditorValues().treatnum;
  if (!Number.isInteger(target) || target < 1) return;
  const showDose = $('design-groups-body').dataset.showDose === '1';
  while (document.querySelectorAll('#design-groups-body tr').length < target) {
    addDesignGroupRow(showDose);
  }
  while (document.querySelectorAll('#design-groups-body tr').length > target) {
    const rows = document.querySelectorAll('#design-groups-body tr');
    rows[rows.length - 1].remove();
  }
  if (rowCount !== target) syncDesignTreatnumFromRows();
}

function showDesignStatus(text, isError) {
  const el = $('design-edit-status');
  if (!el) return;
  el.textContent = text || '';
  el.hidden = !text;
  el.classList.toggle('is-error', Boolean(isError));
  el.classList.toggle('is-ok', Boolean(text && !isError));
}

/** b-434：设计与输入的完整性校验；返回问题、字段级红字目标与提交所需的值。 */
function collectDesignProblems() {
  const values = designEditorValues();
  const rows = currentDesignRows();
  const rowEls = Array.from(document.querySelectorAll('#design-groups-body tr'));
  const problems = [];
  const invalid = [];
  const mark = (selector) => {
    const node = $(selector);
    if (node) invalid.push(node);
  };
  if (!Number.isInteger(values.treatnum) || values.treatnum < 1) {
    problems.push(`${term('shell.design.treatnum', '处理数')}必须是正整数`);
    mark('design-treatnum');
  }
  if (!Number.isInteger(values.biological) || values.biological < 1) {
    problems.push(`${term('shell.design.biological', '生物学重复数')}必须是正整数`);
    mark('design-biological');
  }
  if (!Number.isInteger(values.technical) || values.technical < 1) {
    problems.push(`${term('shell.design.technical', '技术重复数')}必须是正整数`);
    mark('design-technical');
  }
  rows.forEach((row, index) => {
    const tr = rowEls[index];
    const field = (name) => (tr ? tr.querySelector(`[data-group="${name}"]`) : null);
    if (!row.id) {
      problems.push(app.msg('shell.l3839_0', { index: index + 1 }));
      invalid.push(field('id'));
    }
    /* b-825：组标签可留空——不再拦空 label（记录列会退回只用组编号）。 */
    if (!Number.isInteger(row.animals_per_group) || row.animals_per_group < 1) {
      problems.push(app.msg('shell.l3844_0', { index: index + 1 }));
      invalid.push(field('animals_per_group'));
    }
  });
  if (Number.isInteger(values.treatnum) && values.treatnum !== rows.length) {
    problems.push(app.msg('shell.l3849_0', { treatnum: values.treatnum, length: rows.length }));
    mark('design-treatnum');
  }
  if (!rows.length) problems.push(app.msg('shell.l3852_0'));
  /* b-627：组内动物数与生物学重复数各自独立，不做相等校验。 */
  return { values, rows, problems, invalid: invalid.filter(Boolean) };
}

function markDesignInvalid(elements) {
  document
    .querySelectorAll('#design-content .is-error')
    .forEach((node) => node.classList.remove('is-error'));
  elements.forEach((node) => node.classList.add('is-error'));
}

async function saveDesign() {
  const expId = app.state.exp;
  if (!app.state.project || !expId) {
    showDesignStatus(term('shell.disabled.no_experiment', '先选实验'), true);
    return;
  }
  /* 显式保存立即执行；取消排队的自动保存，避免同一状态写两次。 */
  clearTimeout(designAutosaveTimer);
  designAutosaveTimer = null;
  const { values, rows, problems, invalid } = collectDesignProblems();
  if (problems.length) {
    markDesignInvalid(invalid);
    showDesignStatus(problems.join('；'), true);
    return;
  }
  const summary =
    app.msg('shell.l3880_0', { length: rows.length, biological: values.biological, technical: values.technical });
  app.askConfirm(
    app.msg('shell.l3882_0', { summary: summary, expId: expId }),
    async () => {
      app.closeConfirm();
      try {
        const body = await app.api(
          '/api/experiment/design',
          app.postOptions(designWritePayload(values, rows)),
        );
        emit('design.changed', { project: app.state.project, exp_id: expId });
        app.notify(`${term('shell.design.saved', '设计已保存')}：${body.data.treatnum} 组`);
        markSaved();
        markDesignInvalid([]);
        shell.designDetail = null;
        if (app.state.onContextChanged) app.state.onContextChanged();
        await renderDesign();
        showDesignStatus(term('shell.design.saved', '设计已保存'), false);
      } catch (err) {
        app.handleError(err);
        const details = err && err.body && err.body.error && err.body.error.details;
        const issues = details && details.issues;
        if (issues && issues.length) {
          showDesignStatus(
            issues.map((issue) => `${issue.path}：${issue.message}`).join('；'),
            true,
          );
        }
      }
    },
  );
}

/* ---------------- 设计态自动保存 + 撤销快照（b-434） ---------------- */
const DESIGN_AUTOSAVE_MS = 500;
let designAutosaveTimer = null;
let designSaveInFlight = false;
let designSaveQueued = false;
/* b-1671：在途保存 promise（可 await；供「保存并关闭」flushDesignSave 等待）。 */
let designSavePromise = null;

function scheduleDesignAutosave() {
  if (!app.state.project || !app.state.exp) return;
  clearTimeout(designAutosaveTimer);
  designAutosaveTimer = setTimeout(() => {
    designAutosaveTimer = null;
    autoSaveDesign();
  }, DESIGN_AUTOSAVE_MS);
}

/** b-775：设计落盘后重取一次判据，刷新覆盖候选（改浓度组 → 新触发的判据不必重开页面）。
 * 只重建判据区（``loadDesignAcuteRules``），不动其它 DOM；正在判据区里输入或还有
 * 排队的保存时跳过——留到下一次保存后的重取，避免输入态被清掉。
 */
async function refreshDesignAcuteRules() {
  if (designSaveQueued) return;
  const block = $('design-acute-block');
  const rulesHost = $('design-acute-rules');
  if (!block || block.hidden || !rulesHost) return;
  const active = document.activeElement;
  if (active && rulesHost.contains(active)) return;
  await loadDesignAcuteRules(rulesHost);
}

/** 校验通过才落盘；失败保留用户输入并标红，不重渲染。
 *  b-1671：返回是否落盘成功（boolean），并记在途 promise 供 flushDesignSave 等待。 */
async function autoSaveDesign() {
  const expId = app.state.exp;
  if (!app.state.project || !expId) return false;
  if (designSaveInFlight) {
    designSaveQueued = true;
    return designSavePromise ? await designSavePromise : false;
  }
  const { values, rows, problems, invalid } = collectDesignProblems();
  if (problems.length) {
    markDesignInvalid(invalid);
    showDesignStatus(
      `${term('shell.design.save_failed', '保存失败')}（校验未通过）：${problems.join('；')}`,
      true,
    );
    return false;
  }
  markDesignInvalid([]);
  designSaveInFlight = true;
  showDesignStatus(term('shell.design.autosaving', '保存中…'), false);
  let ok = false;
  const run = (async () => {
    try {
      await app.api(
        '/api/experiment/design',
        app.postOptions(designWritePayload(values, rows)),
      );
      emit('design.changed', { project: app.state.project, exp_id: expId });
      markSaved();
      showDesignStatus(
        `${term('shell.design.autosaved', '已保存')} ${new Date().toLocaleTimeString()}`,
        false,
      );
      if (app.state.onContextChanged) app.state.onContextChanged();
      refreshDesignAcuteRules();
      ok = true;
    } catch (err) {
      const body = err && err.body ? err.body : null;
      const error = body && body.error ? body.error : null;
      const details = error && error.details;
      const issues = details && details.issues;
      const message = issues && issues.length
        ? issues.map((issue) => `${issue.path}：${issue.message}`).join('；')
        : (error && error.message) || (err && err.message) || app.msg('shell.l3980_0');
      showDesignStatus(
        `${term('shell.design.save_failed', '保存失败')}（校验未通过）：${message}`,
        true,
      );
      app.pushProblem({
        code: error ? error.code : '',
        message,
        action: error ? error.action : app.msg('shell.l3988_0'),
        severity: 'error',
      });
    } finally {
      designSaveInFlight = false;
      designSavePromise = null;
      if (designSaveQueued) {
        designSaveQueued = false;
        scheduleDesignAutosave();
      }
    }
  })();
  designSavePromise = run;
  await run;
  return ok;
}

/** b-1671：可 await 的设计保存（GUI 关闭确认「保存并关闭」用）。不调用带 askConfirm 的
 *  saveDesign（#confirm-panel 在 modal backdrop 之下不可见）。取消防抖定时器 → 等待在途
 *  保存 → 按当前编辑态立即落盘一次；校验失败 / 请求失败返回 false（错误提示沿用自动保存）。 */
async function flushDesignSave() {
  clearTimeout(designAutosaveTimer);
  designAutosaveTimer = null;
  designSaveQueued = false;
  if (designSaveInFlight && designSavePromise) {
    let inflightOk = false;
    try {
      inflightOk = await designSavePromise;
    } catch (_) {
      inflightOk = false;
    }
    if (!inflightOk) return false;
  }
  clearTimeout(designAutosaveTimer);
  designAutosaveTimer = null;
  designSaveQueued = false;
  return autoSaveDesign();
}

/** b-1671：「不保存关闭 / 保存后关闭」取消尚未触发的设计自动保存（在途请求无法撤销）。 */
function discardDesignPendingSave() {
  clearTimeout(designAutosaveTimer);
  designAutosaveTimer = null;
  designSaveQueued = false;
}

/** 输入框内的 Ctrl+Z 不拦截（保留原生撤销）；只在设计面板聚焦时接管。 */
function designShortcutBlocked() {
  const active = document.activeElement;
  if (active) {
    if (active.isContentEditable) return true;
    const tag = (active.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return true;
  }
  if ($('confirm-panel') && !$('confirm-panel').hidden) return true;
  if ($('copy-alias-panel') && !$('copy-alias-panel').hidden) return true;
  if ($('copy-alias-input') && active === $('copy-alias-input')) return true;
  return !(activeDescriptor() && activeDescriptor().designEditor);
}

function snapshotClock(savedAt) {
  if (!savedAt) return app.term('shell.l4015_0');
  const moment = new Date(savedAt);
  return Number.isNaN(moment.getTime()) ? savedAt : moment.toLocaleTimeString();
}

async function applyDesignSnapshot(mode, payload) {
  try {
    const body = await app.api(
      '/api/experiment/design/undo',
      app.postOptions({ ...payload, mode, apply: true }),
    );
    emit('design.changed', { project: app.state.project, exp_id: payload.exp });
    markSaved();
    const verb = mode === 'redo' ? app.term('shell.l4027_0') : app.term('shell.l4027_1');
    app.notify(app.msg('shell.l4028_0', { verb: verb, saved_at: snapshotClock(body.data.saved_at) }));
    shell.designDetail = null;
    await renderDesign();
    showDesignStatus(
      app.msg('shell.l4032_0', { verb: verb, saved_at: snapshotClock(body.data.saved_at) }),
      false,
    );
  } catch (err) {
    app.handleError(err);
  }
}

async function undoDesign() {
  const expId = app.state.exp;
  if (!app.state.project || !expId) return;
  if (designSaveInFlight) {
    showDesignStatus(app.msg('shell.l4044_0'), true);
    return;
  }
  try {
    const body = await app.api(
      '/api/experiment/design/undo',
      app.postOptions({ path: app.state.project, exp: expId, mode: 'undo', apply: false }),
    );
    if (!body.data.can_undo) {
      showDesignStatus(term('shell.design.undo_none', '没有可回退的快照'), true);
      return;
    }
    const target = body.data.target || {};
    clearTimeout(designAutosaveTimer);
    designAutosaveTimer = null;
    app.askConfirm(
      app.msg('shell.l4060_0', { expId: expId, saved_at: snapshotClock(target.saved_at) }) +
        app.msg('shell.l4061_0', { groups: target.groups || 0 }),
      () => {
        app.closeConfirm();
        applyDesignSnapshot('undo', { path: app.state.project, exp: expId });
      },
    );
  } catch (err) {
    app.handleError(err);
  }
}

async function redoDesign() {
  const expId = app.state.exp;
  if (!app.state.project || !expId) return;
  if (designSaveInFlight) {
    showDesignStatus(app.msg('shell.l4076_0'), true);
    return;
  }
  try {
    const body = await app.api(
      '/api/experiment/design/undo',
      app.postOptions({ path: app.state.project, exp: expId, mode: 'redo', apply: false }),
    );
    if (!body.data.can_redo) {
      showDesignStatus(term('shell.design.redo_none', '没有可回退撤销的快照'), true);
      return;
    }
    const target = body.data.target || {};
    app.askConfirm(
      app.msg('shell.l4090_0', { expId: expId, saved_at: snapshotClock(target.saved_at) }) +
        app.msg('shell.l4091_0', { groups: target.groups || 0 }),
      () => {
        app.closeConfirm();
        applyDesignSnapshot('redo', { path: app.state.project, exp: expId });
      },
    );
  } catch (err) {
    app.handleError(err);
  }
}

async function renderDesign() {
  const empty = $('design-empty');
  const content = $('design-content');
  if (content) content.dataset.designPending = '1';
  shell.designColumns = null;
  shell.designLibrary = [];
  shell.designExpRefs = [];
  const expId = app.state.exp;
  $('design-title').textContent = expId
    ? `${viewTitle('design')} · ${expName(expId)}`
    : viewTitle('design');
  setTabTitle('design', $('design-title').textContent);
  const exp = (app.state.exps || []).find((item) => item.exp_id === expId);
  if (!app.state.project || !exp) {
    empty.hidden = false;
    content.hidden = true;
    if (content) content.dataset.designPending = '0';
    shell.designDetail = null;
    return;
  }
  empty.hidden = true;
  content.hidden = false;
  try {
    /* b-1092：设计页经 design.read 服务读取设计快照。 */
    const detail = await getService('design.read').getDesign(expId, {
      path: app.state.project,
    });
    shell.designDetail = detail;
    const design = detail.design || {};
    const groups = Array.isArray(design.groups) ? design.groups : [];
    const replicates = design.replicates || {};
    const biological = replicates.biological == null ? 3 : replicates.biological;
    const technical = replicates.technical == null ? 3 : replicates.technical;
    /* b-768（B-2）：设计字段显隐按目的声明走——真源是 /api/experiment-types
       的 design_fields，前端不判断 purpose 字面串；声明缺失/不可用时兜底既有列。 */
    const typeKey = detail.purpose || detail.type || (exp && exp.type);
    const typeInfo = app.state.experimentTypes
      ? app.state.experimentTypes[typeKey]
      : null;
    const columns = designFieldVisibility(typeInfo && typeInfo.design_fields);
    shell.designColumns = columns;
    shell.designLibrary = columns.reagent_refs
      ? await loadDesignReagentLibrary()
      : [];
    /* b-768：route 改成可写控件（实验级），与「其它设计」不再有第二处只读展示。
       本轮无条件显示——目前没有目的声明 route，按声明显隐会让它永远写不进去。 */
    const routeInput = $('design-route');
    if (routeInput) routeInput.value = design.route == null ? '' : String(design.route);
    renderDesignReagents(design, shell.designLibrary, columns);
    /* b-773：急性区块（声明了急性字段的目的才有）；与通用区块共用同一次保存。 */
    renderDesignAcute(design, columns);
    /* b-812：慢性区块（声明了慢性字段的目的才有）；同一页、同一次保存。 */
    renderDesignChronic(design, columns);
    /* b-762：剂量列默认显示（用户 2026-12-08 拍板）——没填 dose 的组留空即可；
       不再按「有没有组填了剂量」决定是否显示，否则默认新建设计里根本没有剂量入口。 */
    const showDose = columns.dose !== false;
    $('design-treatnum').value = String(groups.length || 1);
    $('design-biological').value = String(biological);
    $('design-technical').value = String(technical);
    const tbody = $('design-groups-body');
    tbody.innerHTML = '';
    if (groups.length) {
      groups.forEach((group) =>
        addDesignGroupRow(showDose, {
          id: group.id,
          label: group.label,
          animals_per_group:
            group.animals_per_group == null ? biological : group.animals_per_group,
          role: group.role,
          dose: group.dose,
          dose_unit: group.dose_unit,
          control_type: group.control_type,
          uses_vehicle: group.uses_vehicle,
          vehicle_concentration: group.vehicle_concentration,
          vehicle_unit: group.vehicle_unit,
          reagent_refs: group.reagent_refs,
        }),
      );
    } else {
      addDesignGroupRow(showDose, {
        id: 'G1',
        label: app.term('shell.l4183_0'),
        animals_per_group: biological,
        role: 'test',
      });
    }
    applyDesignColumns(columns);
    /* b-773：从设计子树的「急性设计」节点进来时，滚到急性区块（同一页，不是新页面）。 */
    if (shell.designFocus === 'acute' && !$('design-acute-block').hidden) {
      $('design-acute-block').scrollIntoView({ block: 'start' });
      const first = $('design-acute-phase');
      if (first) first.focus();
    }
    /* b-812：从「慢性设计」节点进来时滚到慢性区块。 */
    if (shell.designFocus === 'chronic' && !$('design-chronic-block').hidden) {
      $('design-chronic-block').scrollIntoView({ block: 'start' });
      const first = $('design-chronic-period');
      if (first) first.focus();
    }
    shell.designFocus = null;
    const view = designRows(detail.design);
    const phaseEntry = app.state.labels['shell.design.phase_values'];
    const phaseValue = view.phase || 'definitive';
    const phaseText =
      (phaseEntry && phaseEntry.values && phaseEntry.values[phaseValue]) || '—';
    const hoursText =
      view.observationHours == null ? '—' : app.msg('shell.l4208_0', { observationHours: view.observationHours });
    const vehicleText = view.vehicle && view.vehicle.name
      ? `${view.vehicle.name}${
          view.vehicle.concentration == null
            ? ''
            : ` ${view.vehicle.concentration}${view.vehicle.unit || ''}`
        }`
      : '—';
    metaRows($('design-details'), [
      [term('shell.design.n_per_group', '每组数量'), view.nPerGroup],
      [term('shell.design.duration', '实验周期'), view.duration],
      [term('shell.design.phase', '阶段'), phaseText],
      [term('shell.design.observation_hours', '观察期（小时）'), hoursText],
      [term('shell.design.vehicle', '助溶剂'), vehicleText],
      [term('shell.design.observation', '观察指标'), view.observation.join('、')],
      [term('shell.design.protocol', '实验流程'), view.protocol.join('；')],
    ]);
    showDesignStatus('');
  } catch (err) {
    app.handleError(err);
  }
  if (content) {
    content.dataset.designPending = '0';
    content.dataset.designReady = String(Date.now());
  }
  updateStatus();
  applyMenuContext();
}

function roleLabel(role) {
  const entry = app.state.labels['shell.design.role_values'];
  if (entry && entry.values && role && entry.values[role]) return entry.values[role];
  return role || '—';
}

/** 单次运行详情视图（b-485）：标题「时间 · 摘要」，内容由 app.loadRunDetail 填充。 */
function renderRunDetail(tab) {
  $('run-title').textContent = (tab && tab.title) || viewTitle('run');
  updateStatus();
  applyMenuContext();
  if (tab && tab.key) app.loadRunDetail(tab.key);
}

/** 右栏点一条运行记录：按 run id 开标签页；已开则切过去（身份 = run id）。 */
function openRunTab(run, forceNew) {
  const title = `${shortTime(run.created_at)} · ${
    run.summary || app.runStatusLabel(run.status)
  }`;
  activateView('run', { key: run.run_id, title, forceNew: Boolean(forceNew) });
}

/** 右栏运行记录当前上下文（project + exp）；同一实验的板切换不应重复请求。 */
function runsContextKey() {
  return `${app.state.project || ''}\u0000${app.state.exp || ''}`;
}

/** 显式刷新右栏运行记录，并记住这次加载的上下文。 */
function refreshRunsList() {
  shell.runsContextKey = runsContextKey();
  app.refreshRuns();
}

/** 当前实验的列表已加载过就跳过（例如 selectExperiment 刚刷过，概览不再重复请求）。 */
function refreshRunsIfContextChanged() {
  if (shell.runsContextKey === runsContextKey()) return;
  refreshRunsList();
}

/**
 * 切实验的汇聚点（b-486 / b-1512）：onDataChanged 与 activateExperiment 都会调用。
 * 运行记录在底栏「运行记录」页签：只在底栏展开且停在该页签、且 project/exp 真的变了时
 * 才请求；底栏收起 / 别的页签不发无谓请求，展开或切到该页签时再补拉（保证最新）。
 */
function refreshRunsOnExperimentChange() {
  const panel = $('panel');
  if (!panel || panel.classList.contains('collapsed')) return;
  if (shell.panelTab !== 'runs') return;
  if (shell.runsContextKey === runsContextKey()) return;
  refreshRunsList();
}

/** 概览「查看明细」/ 欢迎页运行记录卡：展开底栏并切到「运行记录」页签。 */
function openPanelRuns() {
  setPanelTab('runs');
  if ($('panel').classList.contains('collapsed')) {
    /* 展开时若正停在 runs 页签，togglePanel 会刷新一次列表。 */
    togglePanel(false);
  } else {
    refreshRunsList();
  }
}

/* ---------------- 底部面板 ---------------- */
function setPanelTab(name) {
  shell.panelTab = name;
  document.querySelectorAll('.panel-tab').forEach((tab) => {
    const active = tab.dataset.panelTab === name;
    tab.classList.toggle('active', active);
    tab.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  document.querySelectorAll('.panel-view[data-panel-view]').forEach((view) => {
    view.hidden = view.dataset.panelView !== name;
  });
  $('problems-list').hidden = name !== 'problems';
  $('problems-empty').hidden =
    name !== 'problems' || ($('problems-list').children.length > 0);
  $('output-log').hidden = name !== 'output';
  $('output-empty').hidden = name !== 'output' || Boolean($('output-log').textContent.trim());
}

function togglePanel(force) {
  const panel = $('panel');
  const collapsed = force === undefined ? !panel.classList.contains('collapsed') : force;
  panel.classList.toggle('collapsed', collapsed);
  $('panel-toggle').setAttribute('aria-expanded', collapsed ? 'false' : 'true');
  $('panel-toggle').setAttribute('aria-label', collapsed ? app.term('shell.l4317_0') : app.term('shell.l4317_1'));
  if (collapsed) {
    panel.style.height = '';
    persist({ panel_height: 0 });
  } else {
    const height = shell.uiState.panel_height || 220;
    panel.style.height = `${height}px`;
    persist({ panel_height: height });
    /* 展开即最新：停在运行记录页签时重新拉当前实验的列表。 */
    if (shell.panelTab === 'runs') refreshRunsList();
  }
  syncMenuChecks();
}

function toggleExplorer(force) {
  const explorer = $('explorer');
  const hidden = force === undefined ? !explorer.classList.contains('hidden') : !force;
  explorer.classList.toggle('hidden', hidden);
  document
    .querySelector('[data-activity="explorer"]')
    .classList.toggle('active', !hidden);
  syncMenuChecks();
  persist({ explorer_collapsed: hidden });
}

/** 视图菜单勾选态 + 顶栏布局按钮（b-493）：两者都显示当前开合，共用一次计算。 */
function syncMenuChecks() {
  const explorer = $('explorer');
  const panel = $('panel');
  const rightPanel = $('right-panel');
  const states = [
    ['explorer', !explorer.classList.contains('hidden')],
    ['panel', !panel.classList.contains('collapsed')],
    ['right-panel', Boolean(rightPanel && !rightPanel.classList.contains('hidden'))],
  ];
  const menuSelectors = {
    explorer: '[data-action="toggle-explorer"]',
    panel: '[data-action="toggle-panel"]',
    'right-panel': '[data-action="toggle-right-panel"]',
  };
  states.forEach(([key, checked]) => {
    const button = document.querySelector(menuSelectors[key]);
    if (!button) return;
    button.setAttribute('aria-checked', checked ? 'true' : 'false');
    button.dataset.checked = checked ? 'true' : 'false';
  });
  syncLayoutButtons(states);
}

/** 顶栏布局按钮（b-1088）：按钮集合来自 layout_control 注册表，复用现有 toggle 状态。 */
function syncLayoutButtons(states) {
  const pressed = Object.fromEntries(states);
  registeredLayoutControls().forEach((item) => {
    const button = document.querySelector(`.layout-btn[data-layout="${item.id}"]`);
    if (!button) return;
    if (Object.prototype.hasOwnProperty.call(pressed, item.id)) {
      button.setAttribute('aria-pressed', pressed[item.id] ? 'true' : 'false');
    }
    const commandId = item.command;
    const chord = settingsPanel.effectiveChord(commandId);
    const name = app.opt('shell.toggle', item.id, item.title);
    const label = chord ? `${name}（${chord}）` : name;
    button.title = label;
    button.setAttribute('aria-label', label);
  });
}

/* ---------------- 宿主界面字号缩放（b-1573） ----------------
 * ui-state.font_scale（0.85–1.25，步进 0.05）→ html 根变量 --tox-ui-font-scale；
 * 宿主 --tox-font-size-* 用法全部是 calc(var(--tox-font-size-X) * var(--tox-ui-font-scale))，
 * 主题覆盖的 --tox-font-size-* 作为基数仍生效；非法值回落 1。 */
const FONT_SCALE_PERCENT_MIN = 85;
const FONT_SCALE_PERCENT_MAX = 125;
const FONT_SCALE_PERCENT_STEP = 5;

function normalizeFontScale(value) {
  const num = Number(value);
  if (!Number.isFinite(num)) return 1;
  const percent = Math.round(num * 100);
  if (Math.abs(num * 100 - percent) > 1e-6) return 1;
  if (
    percent < FONT_SCALE_PERCENT_MIN ||
    percent > FONT_SCALE_PERCENT_MAX ||
    (percent - FONT_SCALE_PERCENT_MIN) % FONT_SCALE_PERCENT_STEP !== 0
  ) {
    return 1;
  }
  return Math.round(percent) / 100;
}

function applyFontScaleToDocument(value) {
  const scale = normalizeFontScale(value);
  const root = typeof document !== 'undefined' ? document.documentElement : null;
  if (root && root.style && typeof root.style.setProperty === 'function') {
    root.style.setProperty('--tox-ui-font-scale', String(scale));
  }
  return scale;
}

/* ---------------- 左侧资源管理器拖宽（b-1516） ----------------
 * 右边缘 .explorer-resizer（class-only，无静态 id）：宽度 200..400，持久化到
 * ui-state.sidebar_width（默认 260）；拖动中只改样式，pointerup / pointercancel 才落盘。 */
const EXPLORER_MIN_WIDTH = 200;
const EXPLORER_MAX_WIDTH = 400;
const EXPLORER_DEFAULT_WIDTH = 260;

function clampExplorerWidth(width) {
  const value = Number.isFinite(Number(width)) ? Number(width) : EXPLORER_DEFAULT_WIDTH;
  return Math.round(Math.min(EXPLORER_MAX_WIDTH, Math.max(EXPLORER_MIN_WIDTH, value)));
}

function applyExplorerWidth(width) {
  const explorer = $('explorer');
  if (!explorer) return;
  explorer.style.width = `${clampExplorerWidth(width)}px`;
}

function bindExplorerResizer() {
  const resizer = document.querySelector('.explorer-resizer');
  const explorer = $('explorer');
  if (!resizer || !explorer) return;
  let dragging = false;
  let startX = 0;
  let startWidth = 0;
  resizer.addEventListener('pointerdown', (event) => {
    dragging = true;
    startX = event.clientX;
    startWidth = explorer.getBoundingClientRect().width;
    resizer.setPointerCapture(event.pointerId);
    document.body.classList.add('explorer-resizing');
    event.preventDefault();
  });
  resizer.addEventListener('pointermove', (event) => {
    if (!dragging) return;
    applyExplorerWidth(startWidth + (event.clientX - startX));
  });
  const finish = (event) => {
    if (!dragging) return;
    dragging = false;
    if (resizer.hasPointerCapture(event.pointerId)) {
      resizer.releasePointerCapture(event.pointerId);
    }
    document.body.classList.remove('explorer-resizing');
    persist({ sidebar_width: clampExplorerWidth(explorer.getBoundingClientRect().width) });
  };
  resizer.addEventListener('pointerup', finish);
  resizer.addEventListener('pointercancel', finish);
}

/* ---------------- 设置页左栏拖宽（b-1512） ----------------
 * 宽度持久化到 ui-state.settings_nav_width（默认 168），范围 140..360，且不超过
 * 设置布局的可用宽度；拖动中只改样式，pointerup / pointercancel 才落盘。 */
const SETTINGS_NAV_MIN_WIDTH = 140;
const SETTINGS_NAV_MAX_WIDTH = 360;
const SETTINGS_NAV_DEFAULT_WIDTH = 168;
/* 右侧正文 + 分隔条 + 布局 gap 至少要留出的宽度（正文 220 + resizer 5 + gap 20）。 */
const SETTINGS_NAV_RESERVED_WIDTH = 245;

function clampSettingsNavWidth(width) {
  const value = Number.isFinite(Number(width)) ? Number(width) : SETTINGS_NAV_DEFAULT_WIDTH;
  let max = SETTINGS_NAV_MAX_WIDTH;
  const layout = document.querySelector('.settings-layout');
  const available = layout ? (layout.getBoundingClientRect().width || layout.clientWidth || 0) : 0;
  if (available > 0) {
    max = Math.min(max, Math.max(SETTINGS_NAV_MIN_WIDTH, available - SETTINGS_NAV_RESERVED_WIDTH));
  }
  return Math.round(Math.min(max, Math.max(SETTINGS_NAV_MIN_WIDTH, value)));
}

function applySettingsNavWidth(width) {
  const tabs = $('settings-tabs');
  if (!tabs) return;
  /* b-1516：≤900px 媒体把设置页签栏改为顶部横排（width:auto）；启动/窗口 resize 写入的内联
     width 会压过媒体规则，左栏保持 168px 窄列占满高度让正文高度塌成 0。窄视口下清掉内联宽度。 */
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      && window.matchMedia('(max-width: 900px)').matches) {
    tabs.style.width = '';
    return;
  }
  tabs.style.width = `${clampSettingsNavWidth(width)}px`;
}

function bindSettingsNavResizer() {
  const resizer = document.querySelector('.settings-nav-resizer');
  const tabs = $('settings-tabs');
  if (!resizer || !tabs) return;
  let dragging = false;
  let startX = 0;
  let startWidth = 0;
  resizer.addEventListener('pointerdown', (event) => {
    dragging = true;
    startX = event.clientX;
    startWidth = tabs.getBoundingClientRect().width;
    resizer.setPointerCapture(event.pointerId);
    document.body.classList.add('settings-resizing');
    event.preventDefault();
  });
  resizer.addEventListener('pointermove', (event) => {
    if (!dragging) return;
    applySettingsNavWidth(startWidth + (event.clientX - startX));
  });
  const finish = (event) => {
    if (!dragging) return;
    dragging = false;
    if (resizer.hasPointerCapture(event.pointerId)) {
      resizer.releasePointerCapture(event.pointerId);
    }
    document.body.classList.remove('settings-resizing');
    persist({ settings_nav_width: clampSettingsNavWidth(tabs.getBoundingClientRect().width) });
  };
  resizer.addEventListener('pointerup', finish);
  resizer.addEventListener('pointercancel', finish);
}

/* ---------------- 右侧栏（b-481 / b-526） ----------------
 * 页签集合由 slot_registry 的右栏页签注册表派生；index.html 里的三个内置页签骨架保持
 * 不变，syncRightPanelTabs 只补齐后注册的页签（按钮 + section），并给新 section 声明
 * 静态 slot 挂载点。setRightPanelTab 对未知页签仍回退 terms（b-1512 起右栏只剩
 * 「本页信息 + Agent」两个页签，运行记录 / 素材已移出右栏）。
 */
const RIGHT_PANEL_MIN_WIDTH = 220;
const RIGHT_PANEL_MAX_WIDTH = 640;

function clampRightPanelWidth(width) {
  const value = Number.isFinite(Number(width)) ? Number(width) : 320;
  return Math.round(Math.min(RIGHT_PANEL_MAX_WIDTH, Math.max(RIGHT_PANEL_MIN_WIDTH, value)));
}

function applyRightPanelWidth(width) {
  const panel = $('right-panel');
  if (!panel) return;
  panel.style.width = `${clampRightPanelWidth(width)}px`;
}

/** 注册的右栏页签 → DOM：内置的按钮 / section 已在 index.html，缺的由宿主补建。 */
const wiredRightTabs = new WeakSet();

function syncRightPanelTabs() {
  if (typeof document === 'undefined') return;
  const list = document.querySelector('.right-panel-tabs');
  const body = document.querySelector('.right-panel-body');
  if (!list || !body) return;
  registeredRightPanelTabs().forEach((tab, index) => {
    let button = list.querySelector(`[data-right-tab="${tab.id}"]`);
    if (!button) {
      button = document.createElement('button');
      button.type = 'button';
      button.className = 'right-panel-tab';
      button.dataset.rightTab = tab.id;
      button.setAttribute('role', 'tab');
      button.setAttribute('aria-selected', 'false');
      button.textContent = app.term(tab.label, tab.label);
      const anchor = list.children[index] || null;
      if (anchor) list.insertBefore(button, anchor);
      else list.appendChild(button);
    } else {
      /* 运行期 registerRightPanelTab(..., {replace:true})：文字跟着新描述符走，
       * 不留旧标签（b-537 ③）。 */
      button.textContent = app.term(tab.label, tab.label);
    }
    if (!wiredRightTabs.has(button)) {
      button.addEventListener('click', () => setRightPanelTab(tab.id));
      wiredRightTabs.add(button);
    }
    if (!body.querySelector(`[data-right-view="${tab.id}"]`)) {
      const section = document.createElement('section');
      section.id = `right-tab-${tab.id}`;
      section.className = 'right-panel-view';
      section.dataset.rightView = tab.id;
      section.setAttribute('role', 'tabpanel');
      section.hidden = true;
      body.appendChild(section);
    }
    /* 每个页签 section 都是 refill 挂载点（b-528）：页签若同时定义了 render，
     * setRightPanelTab 会 section.innerHTML 重填，静态区域会被抹掉；refill 让
     * MutationObserver 在清空后把宿主自有的 slot 区域挂回，插件内容不丢。 */
    const hostId = `right.${tab.id}`;
    if (!hasSlotHost(hostId)) {
      declareSlotHost(
        {
          id: hostId,
          kind: 'refill',
          view: null,
          selector: `#right-tab-${tab.id}`,
        },
        { builtin: true },
      );
    }
    /* 当前正显示的页签被 replace：立刻按新 render 重填，不留旧 DOM（b-537 ③）。 */
    if (button.classList.contains('active')) {
      setRightPanelTab(tab.id, { silent: true });
    }
  });
  mountSlotHosts();
}

/* b-529：导出给行为测试用——「未注册页签名回退 assets」的 DOM 断言要真的调它。
 * 这是宿主内部操作，不进插件 API（P6 收窄导出面时一并评估）。 */
export function setRightPanelTab(name, options) {
  const tabId = hasRightPanelTab(name) ? name : 'terms';
  document.querySelectorAll('.right-panel-tab').forEach((button) => {
    const active = button.dataset.rightTab === tabId;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', active ? 'true' : 'false');
  });
  document.querySelectorAll('.right-panel-view').forEach((view) => {
    view.hidden = view.dataset.rightView !== tabId;
  });
  if (hasRightPanelTab(tabId)) {
    const tab = getRightPanelTab(tabId);
    const source = rightTabSource(tab) || 'builtin';
    const plugin = source && source !== 'builtin' && source !== 'host' ? source : '';
    if (typeof tab.render === 'function') {
      const section = document.querySelector(`[data-right-view="${tabId}"]`);
      if (section) {
        section.innerHTML = String(
          withFrontendSource(source, () => tab.render(
            Object.freeze({
              view: null,
              host: section,
              term,
              state: readOnlyState(),
              navigate,
              services: plugin ? serviceContextFor(plugin) : serviceContext,
              events: plugin ? eventContextFor(plugin) : eventContext,
            }),
          )) || '',
        );
      }
    }
    if (typeof tab.onActivate === 'function') {
      withFrontendSource(source, () => tab.onActivate());
    }
  }
  if (!(options && options.silent)) persist({ right_panel_tab: tabId });
  maybeAutoShowAgentOnboarding();
}

/* 内置页签在模块加载时登记（P6 运行期插件走同一个 registerRightPanelTab）。
 * 注册后监听器立即补齐 DOM，所以运行期注册的新页签会出现在页签栏。 */
setRightPanelTabsListener(() => syncRightPanelTabs());
setSlotsListener(() => {
  mountSlotHosts();
  /* 插件在 boot 之后才注册 slot（b-611）：分析视图下让插件清单顶替宿主兜底清单。 */
  if (shell.activeView === 'analysis') renderRightInfo('analysis');
});
registerRightPanelTab({ id: 'terms', label: 'shell.l4513_0', order: 0 });

/* 受控导航注入（b-526）：复用宿主既有流程，不给插件裸写 state。 */
configureSlotHost({
  view: (viewId, options) => activateView(viewId, options),
  experiment: async (expId) => {
    selectExperiment(expId);
    await app.loadPlates();
  },
  plate: (expId, plateId) => openBoard(expId, plateId, {}),
  project: () => openOpenDialog(),
});

function toggleRightPanel(force) {
  const panel = $('right-panel');
  const open = force === undefined ? panel.classList.contains('hidden') : Boolean(force);
  panel.classList.toggle('hidden', !open);
  const button = document.querySelector('[data-activity="right-panel"]');
  if (button) button.classList.toggle('active', open);
  syncMenuChecks();
  persist({ right_panel_open: open });
  maybeAutoShowAgentOnboarding();
}

/** 左边缘拖宽：拖动中只改样式，松手才落盘（不每帧写盘）。 */
function bindRightPanelResizer() {
  const resizer = $('right-panel-resizer');
  const panel = $('right-panel');
  const body = document.querySelector('.right-panel-body');
  if (body) body.addEventListener('scroll', scheduleRightTermsSticky, { passive: true });
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('resize', scheduleRightTermsSticky);
  }
  if (!resizer || !panel) return;
  let dragging = false;
  let startX = 0;
  let startWidth = 0;
  resizer.addEventListener('pointerdown', (event) => {
    dragging = true;
    startX = event.clientX;
    startWidth = panel.getBoundingClientRect().width;
    resizer.setPointerCapture(event.pointerId);
    document.body.classList.add('right-panel-resizing');
    event.preventDefault();
  });
  resizer.addEventListener('pointermove', (event) => {
    if (!dragging) return;
    applyRightPanelWidth(startWidth + (startX - event.clientX));
  });
  const finish = (event) => {
    if (!dragging) return;
    dragging = false;
    if (resizer.hasPointerCapture(event.pointerId)) {
      resizer.releasePointerCapture(event.pointerId);
    }
    document.body.classList.remove('right-panel-resizing');
    persist({ right_panel_width: clampRightPanelWidth(panel.getBoundingClientRect().width) });
  };
  resizer.addEventListener('pointerup', finish);
  resizer.addEventListener('pointercancel', finish);
}

/* ---------------- 壳层动态渲染（b-1088） ----------------
 * 顶部菜单 / 菜单项 / 活动栏 / 布局按钮的唯一真源是 workbench_registry（内置条目
 * 来自 shell_builtin.mjs，插件来自 contributions 与运行时 register*）。index.html
 * 只留 .menubar / #activity-bar / .layout-controls 三个空容器；本段按注册表生成
 * 原样的 class / data-* / role / aria-* 结构，保持既有选择器与可见行为不变。
 * 重渲染保留当前活动栏高亮与布局按下态；单条非法 / 冲突条目在注册阶段已跳过。 */

function looksLikeIconPath(icon) {
  return typeof icon === 'string'
    && icon.length > 0
    && (icon.includes('/') || /\.[A-Za-z0-9]+$/.test(icon));
}

/* b-1501：宿主统一图标（lucide 单源，icons.mjs）。内置条目 icon 字段写 lucide 名；
 * 插件 icon 仍是包内图片路径或旧字形（未知名回落文字，不破坏现有插件贡献）。 */
function renderIconHolder(holder, name, options) {
  holder.classList.add('tox-icon');
  holder.setAttribute('aria-hidden', 'true');
  holder.innerHTML = iconSvg(name, options || {});
  return holder;
}

function makeIconNode(name, options) {
  const span = document.createElement('span');
  return renderIconHolder(span, name, options);
}

function hydrateStaticIcons(root) {
  const scope = root || document;
  if (!scope || typeof scope.querySelectorAll !== 'function') return;
  Array.from(scope.querySelectorAll('[data-icon]')).forEach((el) => {
    const data = el.dataset || {};
    if (data.iconReady === '1' || !hasIcon(data.icon)) return;
    renderIconHolder(el, data.icon, { size: Number(data.iconSize) || 16 });
    data.iconReady = '1';
  });
}

function appendIcon(target, icon, pluginId) {
  if (!icon) return;
  if (looksLikeIconPath(icon) && pluginId) {
    const img = document.createElement('img');
    img.className = 'item-icon-img';
    img.src = `/plugins/${pluginId}/${icon}`;
    img.alt = '';
    target.appendChild(img);
    return;
  }
  if (target.children && target.children.length) {
    const span = document.createElement('span');
    if (hasIcon(icon)) renderIconHolder(span, icon, { size: 16 });
    else span.textContent = icon;
    target.appendChild(span);
  } else if (hasIcon(icon)) {
    target.appendChild(makeIconNode(icon, { size: 16 }));
  } else {
    target.textContent = icon;
  }
}

function menuTitleOf(menu) {
  if (menu.titleCode) return term(menu.titleCode, menu.title || menu.titleCode);
  return menu.title || menu.titleCode || menu.id;
}

function menuItemLabel(item) {
  if (item.titleCode) return term(item.titleCode, item.title || item.titleCode);
  if (item.title) return item.title;
  if (item.command) {
    const command = findCommandDescriptor(item.command);
    if (command && command.title) return command.title;
  }
  return item.command || item.action || item.id;
}

function renderMenus() {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
  const bar = document.querySelector('.menubar');
  if (!bar) return;
  bar.innerHTML = '';
  registeredMenus().forEach((menu) => {
    const wrap = document.createElement('div');
    wrap.className = 'menu';
    const trigger = document.createElement('button');
    trigger.type = 'button';
    trigger.className = 'menu-trigger';
    trigger.dataset.menu = menu.id;
    if (menu.tour) trigger.dataset.tour = menu.tour;
    trigger.setAttribute('aria-haspopup', 'true');
    trigger.setAttribute('aria-expanded', 'false');
    if (menu.when && menu.when !== 'always') trigger.dataset.context = menu.when;
    const label = menuTitleOf(menu);
    if (menu.icon) {
      appendIcon(trigger, menu.icon, menu.pluginId);
      const text = document.createElement('span');
      text.className = 'menu-title';
      text.textContent = label;
      trigger.appendChild(text);
    } else {
      trigger.textContent = label;
    }
    trigger.addEventListener('click', (event) => {
      event.stopPropagation();
      toggleMenu(trigger);
    });

    const list = document.createElement('ul');
    list.className = 'menu-list';
    list.setAttribute('role', 'menu');
    list.hidden = true;
    menuItemsFor(menu.id).forEach((item) => {
      const li = document.createElement('li');
      if (item.separator) {
        li.className = 'menu-separator';
        li.setAttribute('role', 'separator');
        list.appendChild(li);
        return;
      }
      li.setAttribute('role', 'none');
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('role', item.checkbox ? 'menuitemcheckbox' : 'menuitem');
      if (item.checkbox) {
        button.setAttribute('aria-checked', item.checked ? 'true' : 'false');
      }
      const actionKey = item.action || item.command || '';
      if (actionKey) button.dataset.action = actionKey;
      if (item.command) button.dataset.command = item.command;
      button.dataset.context = item.when || 'always';
      const text = menuItemLabel(item);
      if (item.icon) {
        appendIcon(button, item.icon, item.pluginId);
        const textSpan = document.createElement('span');
        textSpan.className = 'menu-item-title';
        textSpan.textContent = text;
        button.appendChild(textSpan);
      } else {
        button.textContent = text;
      }
      button.addEventListener('click', (event) => {
        if (button.disabled) return;
        event.stopPropagation();
        closeMenus();
        dispatchMenuItem(item, event);
      });
      li.appendChild(button);
      list.appendChild(li);
    });
    wrap.appendChild(trigger);
    wrap.appendChild(list);
    bar.appendChild(wrap);
  });
}

function handleActivityItemClick(item, button, event) {
  const forceNew = Boolean(event && (event.ctrlKey || event.metaKey));
  const wasActive = button.classList.contains('active');
  document
    .querySelectorAll('.activity-btn')
    .forEach((other) => other.classList.toggle('active', other === button));
  const behavior = item.behavior || '';
  if (behavior === 'explorer') {
    /* b-482：左栏图标无条件切换——可见就收起、收起就展开，不看是否为活动项。 */
    toggleExplorer();
    return;
  }
  if (behavior === 'right-panel') {
    if (wasActive) toggleRightPanel();
    else toggleRightPanel(true);
    return;
  }
  if (behavior === 'search') {
    toggleExplorer(true);
    const filterField = $('tree-filter-field');
    if (filterField) filterField.hidden = false;
    const filterInput = $('tree-filter');
    if (filterInput) filterInput.focus();
    return;
  }
  if (item.view) {
    activateView(item.view, { forceNew });
    return;
  }
  if (item.command) executeCommandById(item.command, event);
}

function renderActivityBar() {
  if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  const bar = document.getElementById('activity-bar');
  if (!bar) return;
  const existing = typeof document.querySelectorAll === 'function'
    ? Array.from(document.querySelectorAll('.activity-btn'))
    : [];
  const hadButtons = existing.length > 0;
  const activeIds = new Set(
    existing.filter((el) => el.classList.contains('active')).map((el) => el.dataset.activity),
  );
  bar.innerHTML = '';
  registeredActivityBarItems().forEach((item) => {
    const button = document.createElement('button');
    button.type = 'button';
    const active = hadButtons ? activeIds.has(item.id) : Boolean(item.active);
    button.className = `activity-btn${item.location === 'bottom' ? ' activity-bottom' : ''}${active ? ' active' : ''}`;
    button.dataset.activity = item.id;
    const label = item.titleCode ? term(item.titleCode, item.title || item.titleCode) : item.title;
    const aria = item.ariaLabel || label;
    button.setAttribute('aria-label', aria);
    button.title = item.tooltip || aria;
    if (item.when && item.when !== 'always') button.dataset.context = item.when;
    if (looksLikeIconPath(item.icon) && item.pluginId) {
      const img = document.createElement('img');
      img.className = 'activity-icon-img';
      img.src = `/plugins/${item.pluginId}/${item.icon}`;
      img.alt = '';
      button.appendChild(img);
    } else if (hasIcon(item.icon)) {
      button.appendChild(makeIconNode(item.icon, { size: 18, className: 'activity-icon' }));
    } else {
      button.textContent = item.icon || '';
    }
    if (item.badgeId) {
      const badge = document.createElement('span');
      badge.id = item.badgeId;
      badge.className = 'badge';
      badge.hidden = true;
      button.appendChild(badge);
    }
    button.addEventListener('click', (event) => handleActivityItemClick(item, button, event));
    bar.appendChild(button);
  });
}

function renderLayoutControls() {
  if (typeof document === 'undefined' || typeof document.querySelector !== 'function') return;
  const box = document.querySelector('.layout-controls');
  if (!box) return;
  const existing = typeof document.querySelectorAll === 'function'
    ? Array.from(document.querySelectorAll('.layout-btn'))
    : [];
  const hadButtons = existing.length > 0;
  const pressedNow = {};
  existing.forEach((el) => {
    pressedNow[el.dataset.layout] = el.getAttribute('aria-pressed') === 'true';
  });
  box.innerHTML = '';
  registeredLayoutControls().forEach((item) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'layout-btn';
    button.dataset.layout = item.id;
    const pressed = hadButtons ? Boolean(pressedNow[item.id]) : Boolean(item.pressed);
    button.setAttribute('aria-pressed', pressed ? 'true' : 'false');
    button.setAttribute('aria-label', item.ariaLabel || item.title);
    button.title = item.tooltip || item.title;
    if (looksLikeIconPath(item.icon) && item.pluginId) {
      const img = document.createElement('img');
      img.className = 'layout-icon-img';
      img.src = `/plugins/${item.pluginId}/${item.icon}`;
      img.alt = '';
      button.appendChild(img);
    } else if (hasIcon(item.icon)) {
      button.appendChild(makeIconNode(item.icon, { size: 16, className: 'layout-icon' }));
    } else {
      button.textContent = item.icon || '';
    }
    button.addEventListener('click', () => executeCommandById(item.command));
    box.appendChild(button);
  });
}

/* ---------------- 标签页头部与「其他选项」菜单（b-1203） ---------------- */

function workbenchItemText(item) {
  if (item.titleCode) {
    const viaLabel = term(item.titleCode, '');
    if (viaLabel) return viaLabel;
  }
  if (item.messageCode) {
    const viaMessage = app.msg(item.messageCode, {});
    if (viaMessage && viaMessage !== item.messageCode) return viaMessage;
  }
  return item.title || item.id || '';
}

function workbenchItemTooltip(item, label) {
  if (item.tooltip) return item.tooltip;
  const entry = item.titleCode && app.state.labels ? app.state.labels[item.titleCode] : null;
  return (entry && entry.help) || label;
}

/** 标签页头部 / 标签菜单共用只读上下文（when / visible / disabled / onActivate 的入参）。 */
function tabHeaderContext() {
  const activeTab = shell.tabs.find((item) => item.id === shell.activeTabId) || null;
  const depth = historyDepth(shell.tabHistory);
  const ctx = {
    activeTab: activeTab ? tabSnapshot(activeTab) : null,
    activeTabId: shell.activeTabId || null,
    tabs: shell.tabs.map(tabSnapshot),
    view: shell.activeView,
    project: app.state.project || null,
    exp: app.state.exp || null,
    plate: app.state.plate || null,
    history: {
      canBack: canGoBack(shell.tabHistory),
      canForward: canGoForward(shell.tabHistory),
      canReopen: canReopenClosedTab(shell.tabHistory),
      backDepth: depth.back,
      forwardDepth: depth.forward,
      closedDepth: depth.closed,
    },
  };
  ctx.actions = Object.freeze({
    back: () => goBackTab(),
    forward: () => goForwardTab(),
    closeActive: () => requestCloseActiveTab(),
    closeOthers: () => requestCloseOtherTabs(),
    closeRight: () => requestCloseRightTabs(),
    reopenClosed: () => reopenClosedTab(),
  });
  return Object.freeze(ctx);
}

function headerItemState(item, ctx) {
  if (item.separator) return { visible: true, disabled: false, reason: '' };
  let visible = true;
  if (typeof item.visible === 'function') {
    try {
      visible = Boolean(withFrontendSource(item.pluginId, () => item.visible(ctx)));
    } catch (error) {
      reportActionError(item.id, error);
      visible = false;
    }
  }
  if (!visible) return { visible: false, disabled: true, reason: '' };
  let disabled = false;
  let reason = '';
  if (item.when && item.when !== 'always') {
    const verdict = evaluateContext(item.when, buildContext());
    if (!verdict.enabled) {
      disabled = true;
      reason = disabledReason(verdict.reason);
    }
  }
  if (!disabled && item.disabled !== null && item.disabled !== undefined) {
    if (typeof item.disabled === 'boolean') {
      disabled = item.disabled;
    } else if (typeof item.disabled === 'function') {
      try {
        const verdict = withFrontendSource(item.pluginId, () => item.disabled(ctx));
        if (typeof verdict === 'string') {
          disabled = true;
          reason = verdict;
        } else {
          disabled = Boolean(verdict);
        }
      } catch (error) {
        reportActionError(item.id, error);
        disabled = true;
      }
    }
  }
  return { visible: true, disabled, reason };
}

/** 分发头部条目 / 标签菜单项：action（优先）→ command → onActivate；异常隔离不崩宿主。 */
function dispatchHeaderOrMenuItem(item, event) {
  if (!item) return undefined;
  try {
    if (item.action) return runAction(item.action, false);
    if (item.command) return executeCommandById(item.command, event);
    if (typeof item.onActivate === 'function') {
      const result = withFrontendSource(item.pluginId, () => item.onActivate(event, tabHeaderContext()));
      if (result && typeof result.then === 'function') {
        return result.catch((error) => {
          reportActionError(item.id, error);
          return undefined;
        });
      }
      return result;
    }
  } catch (error) {
    reportActionError(item.id, error);
  }
  return undefined;
}

function createHeaderElement(item, ctx) {
  const state = headerItemState(item, ctx);
  if (!state.visible) return null;
  if (item.separator) {
    const sep = document.createElement('span');
    sep.className = 'tab-header-separator';
    sep.setAttribute('role', 'separator');
    return sep;
  }
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'tab-header-btn';
  button.dataset.headerId = item.id;
  if (item.action === 'tab-more-options') {
    button.dataset.tabMoreTrigger = '1';
    button.setAttribute('aria-haspopup', 'true');
    button.setAttribute('aria-expanded', 'false');
  }
  const label = workbenchItemText(item);
  const tooltip = workbenchItemTooltip(item, label);
  const aria = item.ariaLabel || tooltip || label;
  button.setAttribute('aria-label', aria);
  button.title = state.disabled && state.reason ? state.reason : tooltip;
  if (item.icon) {
    const icon = document.createElement('span');
    icon.className = 'tab-header-icon';
    icon.setAttribute('aria-hidden', 'true');
    if (hasIcon(item.icon)) renderIconHolder(icon, item.icon, { size: 16 });
    else icon.textContent = item.icon;
    button.appendChild(icon);
  }
  if (label) {
    const text = document.createElement('span');
    text.className = 'tab-header-label';
    text.textContent = label;
    button.appendChild(text);
  }
  if (state.disabled) {
    button.disabled = true;
    button.setAttribute('aria-disabled', 'true');
  }
  button.addEventListener('click', (event) => {
    if (button.disabled) return;
    event.stopPropagation();
    dispatchHeaderOrMenuItem(item, event);
  });
  return button;
}

function createTabMenuItemElement(item, ctx) {
  const state = headerItemState(item, ctx);
  if (!state.visible) return null;
  if (item.separator) {
    const sep = document.createElement('div');
    sep.className = 'tab-menu-separator';
    sep.setAttribute('role', 'separator');
    return sep;
  }
  const button = document.createElement('button');
  button.type = 'button';
  button.setAttribute('role', 'menuitem');
  button.dataset.tabMenuId = item.id;
  const label = workbenchItemText(item);
  if (item.icon) {
    const icon = document.createElement('span');
    icon.className = 'tab-menu-icon';
    icon.setAttribute('aria-hidden', 'true');
    if (hasIcon(item.icon)) renderIconHolder(icon, item.icon, { size: 14 });
    else icon.textContent = `${item.icon} `;
    button.appendChild(icon);
    const text = document.createElement('span');
    text.className = 'menu-item-title';
    text.textContent = label;
    button.appendChild(text);
  } else {
    button.textContent = label;
  }
  if (state.disabled) {
    button.disabled = true;
    button.setAttribute('aria-disabled', 'true');
    if (state.reason) button.title = state.reason;
  }
  button.addEventListener('click', (event) => {
    if (button.disabled) return;
    event.stopPropagation();
    closeTabMoreMenu();
    dispatchHeaderOrMenuItem(item, event);
  });
  return button;
}

function renderTabMoreMenu(ctxArg) {
  if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  const menu = $('tab-more-menu');
  if (!menu) return;
  const ctx = ctxArg || tabHeaderContext();
  menu.innerHTML = '';
  registeredTabMenuItems().forEach((item) => {
    const el = createTabMenuItemElement(item, ctx);
    if (el) menu.appendChild(el);
  });
}

function renderTabHeader() {
  if (typeof document === 'undefined' || typeof document.getElementById !== 'function') return;
  const start = $('tab-header-start');
  const end = $('tab-header-end');
  if (!start && !end) return;
  const ctx = tabHeaderContext();
  const items = registeredHeaderItems();
  const fill = (box, area) => {
    if (!box) return;
    const region = Array.from(box.children || [])
      .find((child) => child && child.classList && child.classList.contains('slot-region')) || null;
    Array.from(box.children || []).forEach((child) => {
      if (child === region) return;
      box.removeChild(child);
    });
    items.forEach((item) => {
      if ((item.area || 'end') !== area) return;
      const el = createHeaderElement(item, ctx);
      if (!el) return;
      if (region && region.parentNode === box) box.insertBefore(el, region);
      else box.appendChild(el);
    });
  };
  fill(start, 'start');
  fill(end, 'end');
  const menu = $('tab-more-menu');
  if (menu && menu.hidden === false) renderTabMoreMenu(ctx);
}

function positionTabMoreMenu() {
  const menu = $('tab-more-menu');
  if (!menu) return;
  const trigger = typeof document.querySelector === 'function'
    ? document.querySelector('[data-tab-more-trigger]')
    : null;
  if (!trigger || typeof trigger.getBoundingClientRect !== 'function') return;
  const rect = trigger.getBoundingClientRect();
  if (!rect || !Number.isFinite(rect.left) || !Number.isFinite(rect.bottom)) return;
  const viewport = typeof window !== 'undefined' && Number.isFinite(window.innerWidth)
    ? window.innerWidth
    : 0;
  const estimatedWidth = 220;
  const left = viewport > 0
    ? Math.max(4, Math.min(rect.left, viewport - estimatedWidth - 4))
    : Math.max(0, rect.left);
  menu.style.left = `${left}px`;
  menu.style.top = `${rect.bottom + 2}px`;
}

function closeTabMoreMenu() {
  const menu = $('tab-more-menu');
  if (menu) {
    menu.hidden = true;
    menu.innerHTML = '';
  }
  document.querySelectorAll('[data-tab-more-trigger]').forEach((button) => {
    button.setAttribute('aria-expanded', 'false');
  });
}

function openTabMoreMenu() {
  const menu = $('tab-more-menu');
  if (!menu) return;
  renderTabMoreMenu();
  menu.hidden = false;
  positionTabMoreMenu();
  document.querySelectorAll('[data-tab-more-trigger]').forEach((button) => {
    button.setAttribute('aria-expanded', 'true');
  });
}

function toggleTabMoreMenu() {
  const menu = $('tab-more-menu');
  if (!menu) return;
  if (menu.hidden) openTabMoreMenu();
  else closeTabMoreMenu();
}

/** 剪贴板复制（b-1203）：优先 navigator.clipboard.writeText，失败降级 textarea + execCommand。 */
async function copyTextToClipboard(text) {
  const value = String(text == null ? '' : text);
  try {
    if (
      typeof navigator !== 'undefined'
      && navigator.clipboard
      && typeof navigator.clipboard.writeText === 'function'
    ) {
      await navigator.clipboard.writeText(value);
      return true;
    }
  } catch (_) {
    /* 权限 / 非安全上下文失败：走降级路径 */
  }
  try {
    if (
      typeof document === 'undefined'
      || typeof document.execCommand !== 'function'
      || !document.body
      || typeof document.createElement !== 'function'
    ) return false;
    const area = document.createElement('textarea');
    area.value = value;
    area.setAttribute('readonly', 'readonly');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    if (typeof area.select === 'function') area.select();
    const copied = document.execCommand('copy');
    document.body.removeChild(area);
    return Boolean(copied);
  } catch (_) {
    return false;
  }
}

async function copyProjectPath() {
  const path = app.state.project || '';
  if (!path) return false;
  const copied = await copyTextToClipboard(path);
  app.notify(copied
    ? app.msg('shell.tab_menu.copied_path', { path })
    : app.msg('shell.tab_menu.copy_failed'));
  return copied;
}

/** 重渲染全部壳层容器（boot 首次调用；贡献 / 运行时注册变更时由监听器调用）。 */
function renderShellChrome() {
  if (typeof document === 'undefined') return;
  hydrateStaticIcons(document);
  renderMenus();
  renderActivityBar();
  renderLayoutControls();
  renderTabHeader();
}

setWorkbenchListener(() => {
  renderShellChrome();
  try {
    syncMenuChecks();
  } catch (_) {
    /* 启动早期 / 测试 DOM stub 缺节点：跳过开合态同步，不阻断渲染 */
  }
  try {
    applyMenuContext();
  } catch (_) {
    /* 同上 */
  }
});

/* ---------------- 菜单 ---------------- */
function closeMenus() {
  document.querySelectorAll('.menu-trigger').forEach((trigger) => {
    trigger.setAttribute('aria-expanded', 'false');
    const list = trigger.parentElement.querySelector('.menu-list');
    if (list) list.hidden = true;
  });
}

function toggleMenu(trigger) {
  const expanded = trigger.getAttribute('aria-expanded') === 'true';
  closeMenus();
  syncMenuChecks();
  applyMenuContext();
  trigger.setAttribute('aria-expanded', expanded ? 'false' : 'true');
  const list = trigger.parentElement.querySelector('.menu-list');
  if (list) list.hidden = expanded;
}

function openOpenDialog() {
  $('project-path').value = app.state.project || '';
  $('open-dialog').showModal();
  $('project-path').focus();
}

function openNewProjectDialog() {
  $('new-project-path').value = '';
  $('new-study-id').value = '';
  $('new-project-dialog').showModal();
  $('new-project-path').focus();
}

async function browseInto(inputId) {
  const input = $(inputId);
  try {
    const body = await app.api(
      '/api/dialog/folder',
      app.postOptions({ initial: input.value.trim() }),
    );
    if (body.data && body.data.path) {
      input.value = body.data.path;
      app.showStatus(app.msg('shell.l4614_0'));
    } else {
      app.showStatus(app.msg('shell.l4616_0'));
    }
  } catch (err) {
    app.handleError(err);
    input.focus();
  }
}

async function initProjectFlow() {
  const path = $('new-project-path').value.trim();
  if (!path) {
    app.showStatus(app.msg('shell.l4627_0'), true);
    $('new-project-path').focus();
    return;
  }
  const payload = { path };
  const studyId = $('new-study-id').value.trim();
  if (studyId) payload.study_id = studyId;
  try {
    await app.api('/api/project/init', app.postOptions(payload));
    $('new-project-dialog').close();
    await openProjectFlow(path);
  } catch (err) {
    app.handleError(err);
  }
}

/** 当前选中对象（重命名 / 导出用）：优先看树里选中的节点，其次看板编辑器状态。
 *  b-979：用节点自带的结构化字段（kind / expId / plateId）判定，不按 id 冒号切分——
 *  ``project:<path>:exp:<exp>:plate:<plate>`` 的 path 是 Windows 绝对路径，自带盘符冒号。 */
function selectedObject() {
  const node = shell.selectedNode;
  if (node && node.kind === 'plate' && node.plateId) {
    const plate = (app.state.plates || []).find((item) => item.id === node.plateId);
    return {
      kind: 'plate',
      id: node.plateId,
      label: plate ? plate.name || plate.id : node.plateId,
    };
  }
  const expId = (node && node.expId) || app.state.exp;
  const exp = (app.state.exps || []).find((item) => item.exp_id === expId);
  if (exp) return { kind: 'experiment', id: exp.exp_id, label: exp.title || exp.exp_id };
  if (app.state.plate) {
    const plate = (app.state.plates || []).find((item) => item.id === app.state.plate);
    return {
      kind: 'plate',
      id: app.state.plate,
      label: plate ? plate.name || plate.id : app.state.plate,
    };
  }
  return null;
}

function renameSelected() {
  const target = selectedObject();
  if (!target) return;
  app.openRenameDialog(target.kind, target.id, target.label);
}

function revealSelected() {
  const expId = (shell.selectedNode && shell.selectedNode.expId) || app.state.exp;
  const exp = (app.state.exps || []).find((item) => item.exp_id === expId);
  app.revealInFileManager(exp ? exp.file || '' : '');
}

/**
 * 反馈上下文（b-647）：当前项目 / 实验 / 视图只活在前端内存，服务端不知道，
 * 必须由外壳在这里组装后随反馈一起提交。无项目时各字段留空即可。
 */
function feedbackContext() {
  const exp = (app.state.exps || []).find((item) => item.exp_id === app.state.exp);
  const active = document.querySelector('.editor-view.active');
  return {
    project: app.state.project || '',
    project_name: (shell.projectData && shell.projectData.study_id) || '',
    exp: app.state.exp || '',
    exp_name: (exp && (exp.title || exp.exp_id)) || '',
    view: (active && active.id) || shell.activeView || '',
  };
}

/** b-1516：底部问题面板「报告问题」→ 打开反馈对话框，预填描述并把 error 放进 context。 */
function reportProblemFromUi(problem) {
  const info = problem && typeof problem === 'object' ? problem : {};
  const context = feedbackContext();
  const error = {
    code: info.code || '',
    message: info.message || '',
    kind: info.kind || '',
    category: info.category || 'bug',
    action: info.action || '',
    view: context.view || '',
    settings_tab: (settingsPanel.panel && settingsPanel.panel.tab) || '',
    project: context.project || '',
    project_name: context.project_name || '',
    exp: context.exp || '',
    exp_name: context.exp_name || '',
    plate: app.state.plate || '',
    at: new Date().toISOString(),
  };
  const prefill = [
    `[错误报告] ${error.code || '（无错误码）'}：${error.message}`,
    `界面：${error.view || '—'}${error.settings_tab ? `（设置页签：${error.settings_tab}）` : ''}`,
    '复现步骤 / 期望：',
  ].join('\n');
  openFeedbackDialog({ ...context, error }, { prefill });
}

/**
 * 非视图动作表（b-522 / P5b）：键是**动作名**，不是命令 id——命令描述符
 * （commands.json 的 ``action`` 字段）按动作名路由到这里。视图动作由
 * view_registry 的 ``viewForAction`` 处理，因此新增命令不必再写 handler 分支。
 * 菜单 data-action 与本表共用同一套动作词汇。
 */
const NON_VIEW_ACTIONS = {
  'open-folder': () => openOpenDialog(),
  'new-project': () => openNewProjectDialog(),
  'close-project': () => closeProject(),
  /* b-981：文件 → 导出 / 导入项目包（zip）。 */
  'export-project': () => app.openExportProjectDialog(),
  'import-project': () => app.openImportProjectDialog(),
  'clear-selection': () => app.clearSelection(),
  unassign: () => app.unassignViaMenu(),
  'toggle-explorer': () => toggleExplorer(),
  'toggle-panel': () => togglePanel(),
  'toggle-right-panel': () => toggleRightPanel(),
  'new-experiment': () => app.openExperimentDialog(),
  /* b-799：删除实验必须走弹窗（选关联项），不直接删。 */
  'delete-experiment': () => app.openDeleteExperimentDialog(app.state.exp),
  'open-trash': () => activateView('trash'),
  'new-plate': () => app.openPlateDialog(),
  run: () => app.runExperiment(app.state.exp),
  rename: () => renameSelected(),
  'export-csv': () => app.exportPlateCsv(app.state.exp, app.state.plate),
  'export-svg': () => app.exportPlateSvg(app.state.exp, app.state.plate),
  'export-labels': () => app.exportPlateLabels(app.state.exp, app.state.plate),
  detach: () => app.detachPlateFromExperiment(app.state.exp, app.state.plate),
  reveal: () => revealSelected(),
  /* b-647：「帮助 → 使用体验反馈…」对话框入口；上下文由外壳组装。 */
  feedback: () => openFeedbackDialog(feedbackContext()),
  /* b-967：「帮助 → 新手教程…」打开教程目录（复看不写 tutorial_seen）。 */
  'tour-help': () => openTourCatalog(),
  /* b-1272：「帮助 → 新手指引…」直接重播新手指引（复看不写已读版本）。 */
  'tour-onboarding': () => openTour(ONBOARDING_TOUR_ID, { markSeen: false }),
  /* b-976：「帮助 → 重置示例项目…」：旧示例移入回收站后重新复制。 */
  'reset-sample': () => resetSampleProject(),
  /* b-610：「参考」菜单的对外规范下载，与参考视图 / 设置插件页同一端点。 */
  'plugin-guide': () => downloadPluginGuide(),
  /* 只由快捷键触发的动作（b-524）：命令描述符引用这些动作名。 */
  'tree-filter-focus': () => {
    const active = document.activeElement;
    /* b-490：对话框与输入框内一律不劫持，把 Ctrl+F 留给浏览器原生查找。 */
    if (document.querySelector('dialog[open]')) return false;
    if (isEditableElement(active)) return false;
    if (active && active.closest && active.closest('#explorer')) {
      toggleExplorer(true);
      $('tree-filter-field').hidden = false;
      $('tree-filter').focus();
      return undefined;
    }
    openCommandPalette();
  },
  'palette-open': () => openCommandPalette(),
  'tab-close': () => requestCloseActiveTab(),
  /* b-1203：标签页头部 / 「其他选项」菜单动作（只走按钮与菜单，不新增 commands.json 条目）。 */
  'tab-back': () => goBackTab(),
  'tab-forward': () => goForwardTab(),
  'tab-more-options': () => toggleTabMoreMenu(),
  'tab-refresh-view': () => performViewRefresh(shell.activeView, { force: true }),
  'tab-copy-project-path': () => copyProjectPath(),
  'tab-reveal-project': () => app.revealInFileManager(''),
  'tab-close-others': () => requestCloseOtherTabs(),
  'tab-close-right': () => requestCloseRightTabs(),
  'tab-reopen-closed': () => reopenClosedTab(),
  /* b-1057：Ctrl+T 新开一个欢迎标签页（复用 welcome 视图，不新增视图/教程）。 */
  'open-tab': () => activateView('welcome', { forceNew: true }),
  'document-save': () => {
    if (activeDescriptor() && activeDescriptor().designEditor && app.state.project && app.state.exp) {
      saveDesign();
      return;
    }
    markSaved();
    app.notify(app.msg('shell.l4748_0'));
  },
  'design-snapshot-back': () => (designShortcutBlocked() ? false : undoDesign()),
  'design-snapshot-forward': () => (designShortcutBlocked() ? false : redoDesign()),
  'overlay-dismiss': () => {
    closeMenus();
    closeContextMenu();
    closeTabMoreMenu();
    /* b-1617：板内右键菜单也是浮层，Esc 一起收（焦点在菜单里时回焦板图）。 */
    app.closeBoardMenu();
    /* b-817：确认面板也是浮层——Esc 等同点「取消」（保留未保存内容）。
       键盘事件在 document 捕获阶段已被命令分发接管，这里跟着全局 Esc 一起收。 */
    if ($('confirm-panel') && !$('confirm-panel').hidden) app.cancelConfirm();
    /* b-645：记录表单的关联引用多选下拉也是浮层，Esc 一起收；焦点原本在浮层里才还给触发器。 */
    document.querySelectorAll('.ref-multi-trigger[aria-expanded="true"]').forEach((trigger) => {
      const inside = trigger.parentElement && trigger.parentElement.contains(document.activeElement);
      trigger.setAttribute('aria-expanded', 'false');
      const list = document.getElementById(`${trigger.id}-list`);
      if (list) list.hidden = true;
      if (inside) trigger.focus();
    });
  },
  'dialog-close': () => {
    // b-860：Esc 与右上角 X 走同一入口——只关最上层，脏值弹窗先给内联确认。
    // b-1671：标签关闭确认弹窗正在保存时，Esc 忽略（等保存结果，不中途关掉）。
    if (tabCloseGuard.isSaving()) return undefined;
    app.requestDialogClose();
  },
  'board-command': (event, command) => app.handleBoardCommand(command.id),
  /* b-1054：实验记录视图专属命令（scope=view:records）点现有 DOM 按钮，不另开入口。 */
  'records-open-form': () => {
    const button = $('records-create');
    if (button) button.click();
  },
};

/* b-1088 attempt-2：登记内置动作全集（非视图动作表 + 内置视图 actions）供
 * workbench_registry 的内置保护使用；插件未经 { replace: true } 不得覆盖。 */
registerBuiltinActions([
  ...Object.keys(NON_VIEW_ACTIONS),
  ...registeredViews()
    .filter((desc) => isBuiltinView(desc.id))
    .flatMap((desc) => (Array.isArray(desc.actions) ? desc.actions : []))
    .map((spec) => (spec && typeof spec.action === 'string' ? spec.action : ''))
    .filter(Boolean),
]);

/** 执行插件注册的 action handler（b-1088）：返回 {handled, result}；异常记录后吞掉。 */
function invokeActionHandler(action, event, command) {
  const handler = getActionHandler(action);
  if (typeof handler !== 'function') return { handled: false, result: undefined };
  try {
    return {
      handled: true,
      result: withFrontendSource(actionHandlerSource(action), () => handler(event, command)),
    };
  } catch (error) {
    reportActionError(action, error);
    return { handled: true, result: undefined };
  }
}

function runAction(action, forceNew) {
  /* 解析顺序（b-1088）：registerActionHandler 注册的 handler → 视图动作 →
   * 内置 NON_VIEW_ACTIONS；任一 handler 抛错只记录，不阻断其它按钮。 */
  if (hasActionHandler(action)) {
    const event = forceNew ? { forceNew: true } : undefined;
    return invokeActionHandler(action, event, { action }).result;
  }
  const opts = forceNew ? { forceNew: true } : undefined;
  const match = viewForAction(action);
  if (match) {
    if (match.action.tab) settingsPanel.panel.tab = match.action.tab;
    const actionOpts = match.action.ignoreForceNew ? undefined : opts;
    activateView(match.view.id, actionOpts);
    if (match.action.after && typeof app[match.action.after] === 'function') {
      app[match.action.after]();
    }
    return undefined;
  }
  const handler = NON_VIEW_ACTIONS[action];
  if (!handler) return undefined;
  try {
    return handler();
  } catch (error) {
    reportActionError(action, error);
    return undefined;
  }
}

/** 执行一条命令描述符（b-524）：插件 action handler → 视图动作 → 内置动作表。 */
function runCommand(command, event) {
  if (!command || !command.action) return undefined;
  if (hasActionHandler(command.action)) {
    return invokeActionHandler(command.action, event, command).result;
  }
  const match = viewForAction(command.action);
  if (match) {
    runAction(command.action);
    return undefined;
  }
  const handler = NON_VIEW_ACTIONS[command.action];
  if (!handler) return undefined;
  try {
    return handler(event, command);
  } catch (error) {
    reportActionError(command.action, error);
    return undefined;
  }
}

/** 按命令 id 取描述符（/api/commands + 插件 contributions.commands 合并后的快照）。 */
function findCommandDescriptor(commandId) {
  const list = (settingsPanel.panel && settingsPanel.panel.commands) || [];
  const found = list.find((item) => item && item.id === commandId);
  if (found) return found;
  return registeredCommands().find((item) => item && item.id === commandId) || null;
}

/** 菜单项 / 活动栏 / 布局按钮点击：command 优先按命令描述符分发。 */
function executeCommandById(commandId, event, forceNew) {
  if (!commandId) return undefined;
  const command = findCommandDescriptor(commandId);
  if (!command) return runAction(commandId, Boolean(forceNew));
  if (forceNew) {
    const match = viewForAction(command.action);
    if (match) return runAction(command.action, true);
  }
  return runCommand(command, event);
}

function dispatchMenuItem(item, event) {
  if (!item) return undefined;
  const forceNew = Boolean(event && (event.ctrlKey || event.metaKey));
  /* 同时给 action 与 command 时 action 优先（与 docs/插件制作指南.md 一致）。 */
  if (item.action) return runAction(item.action, forceNew);
  return executeCommandById(item.command, event, forceNew);
}

/** 打开设置视图；``tab`` 指定页签（general / shortcuts / storage / run / about）。 */
function openSettings(tab, forceNew) {
  if (tab) settingsPanel.panel.tab = tab;
  activateView('settings', forceNew ? { forceNew: true } : undefined);
}

/* ---------------- 状态栏 ---------------- */
function updateStatus() {
  const project = app.state.project
    ? (shell.projectData && shell.projectData.study_id) || app.state.project
    : app.term('shell.l4812_0');
  $('status-project').textContent = project;
  $('title-project').textContent = project;
  const crumbs = [];
  if (app.state.exp) crumbs.push(expName(app.state.exp));
  if (app.state.plate) crumbs.push(app.state.plate);
  $('status-crumbs').textContent = crumbs.join(' › ');
  updateStatusCenter();
}

/** 状态栏中间只显示当前视图相关的内容（b-388 / b-522：文案由视图描述符提供）。 */
function updateStatusCenter() {
  const el = $('status-selection');
  if (!el) return;
  const desc = hasView(shell.activeView) ? getView(shell.activeView) : null;
  let text = '';
  if (desc && typeof desc.statusText === 'function') {
    try {
      const ctx = !isBuiltinView(desc.id) ? pluginViewContext(desc, null) : viewHost();
      const value = withFrontendSource(
        viewSource(desc.id) || 'builtin',
        () => desc.statusText(ctx),
      );
      text = value == null ? '' : String(value);
    } catch (error) {
      /* b-1088 attempt-2：插件视图 statusText 抛错只记录，不阻断后续壳层更新。 */
      reportViewError(desc.id, 'statusText', error);
      text = '';
    }
  }
  el.hidden = !text;
  el.textContent = text;
}

function markSaved() {
  const el = $('status-saved');
  if (!el) return;
  el.textContent = app.msg('shell.l4833_0', { toLocaleTimeString: new Date().toLocaleTimeString() });
  /* b-1512：初始隐藏，保存后才在状态栏显示时间。 */
  el.hidden = false;
}

function updateBoardTitle() {
  const base = term('shell.view.board', '板编辑器');
  const plate = (app.state.plates || []).find((item) => item.id === app.state.plate);
  const plateName = plate ? plate.name || plate.id : app.state.plate;
  const parts = [base];
  if (plateName) parts.push(plateName);
  if (app.state.exp) parts.push(app.state.exp);
  $('board-view-title').textContent = parts.join(' · ');
  const tab =
    shell.tabs.find((item) => item.id === shell.activeTabId && item.view === shell.activeView) ||
    shell.tabs.find((item) => item.view === shell.activeView);
  if (tab) {
    tab.title = $('board-view-title').textContent;
    renderTabs();
  }
}

/* ---------------- UI 态持久化 ---------------- */
function persist(patch) {
  Object.assign(shell.uiState, patch);
  clearTimeout(shell.saveTimer);
  shell.saveTimer = setTimeout(async () => {
    try {
      await app.api('/api/ui-state', app.postOptions(shell.uiState));
    } catch (err) {
      /* 本机态写失败不阻断操作 */
    }
  }, 300);
}

/* b-1272：门控写入（关闭 / 跳过 / Esc 记已读版本）立即 POST，不等 300ms 防抖，
 * 避免用户关掉窗口时版本尚未落盘导致下次启动再弹一次。 */
function persistNow(patch) {
  Object.assign(shell.uiState, patch);
  clearTimeout(shell.saveTimer);
  shell.saveTimer = null;
  try {
    return Promise.resolve(app.api('/api/ui-state', app.postOptions(shell.uiState))).catch(
      () => {},
    );
  } catch (err) {
    return Promise.resolve();
  }
}

function persistTree() {
  const raw = shell.uiState.tree_expanded;
  const all = raw && typeof raw === 'object' ? { ...raw } : {};
  /* 旧版是扁平布尔 map；升级后第一次写时丢弃，改存按项目的嵌套结构（b-976）。 */
  for (const key of Object.keys(all)) {
    if (typeof all[key] !== 'object' || all[key] === null) delete all[key];
  }
  if (app.state.project) {
    const bucket = {};
    shell.expanded.forEach((id) => {
      if (!id.startsWith('shared:')) bucket[id] = true;
    });
    all[app.state.project] = bucket;
  }
  const sharedBucket = {};
  shell.expanded.forEach((id) => {
    if (id.startsWith('shared:')) sharedBucket[id] = true;
  });
  all.__shared__ = sharedBucket;
  persist({ tree_expanded: all });
}

/* ---------------- 顶栏命令面板（b-490） ----------------
 * 条目：功能（TOOL_CATALOG + index.html 的 data-action）→ 实验与板 → 运行记录（跨实验）。
 * Ctrl+F 按焦点分派：焦点在资源管理器内仍聚焦树筛选；在可编辑控件 / 对话框内不劫持；
 * 其它位置打开本面板。面板自己处理 ↑/↓/Enter/Esc。 */

function isEditableElement(el) {
  if (!el) return false;
  if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA' || el.tagName === 'SELECT') {
    return true;
  }
  if (el.isContentEditable) return true;
  return Boolean(el.closest && el.closest('[contenteditable="true"]'));
}

function menuLabelFor(action) {
  const button = document.querySelector(`.menu-list button[data-action="${action}"]`);
  if (!button) return '';
  return String(button.textContent || '')
    .replace(/[…\.…]+$/, '')
    .trim();
}

export function paletteFunctionItems() {
  const items = [];
  const catalog = toolCatalogEntries();
  const toolKeys = new Set(catalog.map((tool) => tool.key));
  catalog.forEach((tool) => {
    const entry = app.state.labels[tool.labelCode] || {};
    const id = `tool:${tool.key}`;
    const menuLabel = menuLabelFor(tool.key);
    items.push({
      id,
      group: 'tool',
      name: entry.zh || tool.key,
      desc: entry.help || '',
      aliases: [...(app.opt('palette.alias', id, []) || []), ...(entry.aliases || []), menuLabel],
      commandId: null,
      run: (forceNew) => openTool(tool.key, forceNew),
    });
  });
  const seen = new Set();
  document.querySelectorAll('.menu-list button[data-action]').forEach((button) => {
    const action = button.dataset.action;
    if (!action || seen.has(action)) return;
    seen.add(action);
    /* 与工具卡重复的动作（计算试剂 / 急性设计 / qPCR / 参考）由工具条目承担，
       菜单里的字面已作为工具条目的别名，不重复列两行。 */
    if (toolKeys.has(action)) return;
    const command = settingsPanel.panel.commands.find((item) => item.id === action);
    const commandId = button.dataset.command || '';
    const label = menuLabelFor(action) || action;
    const menu = button.closest('.menu');
    const trigger = menu ? menu.querySelector('.menu-trigger') : null;
    items.push({
      id: `action:${action}`,
      group: 'tool',
      name: label,
      desc: trigger ? app.msg('shell.l4930_0', { trim: trigger.textContent.trim() }) : '',
      aliases: [
        ...(app.opt('palette.alias', `action:${action}`, []) || []),
        ...(command && command.title ? [command.title] : []),
      ],
      commandId: commandId || action,
      run: (forceNew) => (
        commandId
          ? executeCommandById(commandId, forceNew ? { forceNew: true } : undefined, forceNew)
          : runAction(action, forceNew)
      ),
    });
  });
  return items;
}

function paletteObjectItems() {
  const nodes = shell.treeNodes || [];
  const expLabels = new Map();
  const walk = (list) => {
    (list || []).forEach((node) => {
      if (node.kind === 'experiment') {
        expLabels.set(node.expId, node.label);
        walk(node.children);
      } else if (node.kind === 'plate') {
        /* 板节点的实验名在第二遍里由 expLabels 补。 */
      } else {
        walk(node.children);
      }
    });
  };
  walk(nodes);
  const items = [];
  const emit = (list) => {
    (list || []).forEach((node) => {
      if (node.kind === 'experiment') {
        /* b-1512：实验父节点在树上只展开 / 折叠；命令面板选实验仍打开实验概览
         * （走首位子节点 overview_entry 的激活路径）。 */
        const overviewChild = (node.children || []).find((child) => child.kind === 'overview_entry') || node;
        items.push({
          id: node.id,
          group: 'object',
          name: node.label,
          desc: node.tooltip || term('shell.tree.experiments', '实验'),
          aliases: [node.expId],
          commandId: null,
          run: (forceNew) => handleNodeActivate(overviewChild, { ctrlKey: forceNew }),
        });
        emit((node.children || []).filter((child) => child.kind !== 'overview_entry'));
      } else if (node.kind === 'plate') {
        const expLabel = expLabels.get(node.expId) || node.expId;
        items.push({
          id: node.id,
          group: 'object',
          name: node.label,
          desc: `${term('shell.tree.experiments', '实验')}：${expLabel}`,
          aliases: [node.plateId, expLabel],
          commandId: null,
          run: (forceNew) => handleNodeActivate(node, { ctrlKey: forceNew }),
        });
      } else {
        emit(node.children);
      }
    });
  };
  emit(nodes);
  return items;
}

function paletteRunItems() {
  const exps = app.state.exps || [];
  const titles = new Map(exps.map((exp) => [exp.exp_id, exp.title || exp.exp_id]));
  return (shell.palette.runs || []).map((run) => {
    const expTitle = titles.get(run.exp_id) || run.exp_id;
    const status = app.runStatusLabel(run.status);
    return {
      id: `run:${run.run_id}`,
      group: 'run',
      name: `${shortTime(run.created_at)} · ${run.summary || status}`,
      desc: `${term('shell.tree.experiments', '实验')}：${expTitle} · ${status}`,
      aliases: [run.run_id, run.summary || '', expTitle, status],
      expId: run.exp_id,
      commandId: null,
      run: (forceNew) => openRunTab(run, forceNew),
    };
  });
}

/* b-1036：教程条目（私有，不新增 shell 导出面）。运行时走 openTour，不改 tutorial_seen。 */
function paletteTourItems() {
  return TOUR_ORDER.filter((id) => TOURS[id]).map((id) => {
    const tour = TOURS[id];
    return {
      id: `tour:${tour.id}`,
      group: 'tour',
      name: tour.title,
      desc: tour.description || '',
      aliases: [
        tour.id,
        tour.group || '',
        tour.description || '',
        ...(tour.steps || []).map((step) => step.title || ''),
      ],
      commandId: null,
      run: () => openTour(tour.id, { markSeen: false }),
    };
  });
}

function paletteAllItems() {
  return [
    ...paletteFunctionItems(),
    ...paletteObjectItems(),
    ...paletteRunItems(),
    ...paletteTourItems(),
  ];
}

function recentPaletteItems(all) {
  const byId = new Map(all.map((item) => [item.id, item]));
  return (shell.uiState.recent_palette || [])
    .map((id) => byId.get(id))
    .filter(Boolean)
    .slice(0, 8);
}

/** 把条目切成「分组小节」：无输入时最近使用置顶，有输入时按相关度分组。 */
function paletteSections(query) {
  const all = paletteAllItems();
  if (!query) {
    const recent = recentPaletteItems(all);
    const recentIds = new Set(recent.map((item) => item.id));
    const sections = [];
    if (recent.length) {
      sections.push({ label: app.term('shell.l5031_0'), items: recent.map((item) => ({ item, match: null })) });
    }
    ['tool', 'object', 'run', 'tour'].forEach((group) => {
      const items = all
        .filter((item) => item.group === group && !recentIds.has(item.id))
        .map((item) => ({ item, match: null }));
      if (items.length) sections.push({ label: app.opt('palette.group', group), items });
    });
    return sections;
  }
  const ranked = rankPaletteEntries(all, query);
  const sections = [];
  ['tool', 'object', 'run', 'tour'].forEach((group) => {
    const items = ranked.filter((entry) => entry.item.group === group);
    if (items.length) sections.push({ label: app.opt('palette.group', group), items });
  });
  return sections;
}

function setPaletteIndex(index) {
  const input = $('command-palette-input');
  const options = shell.palette.options;
  if (!input) return;
  if (!options.length) {
    shell.palette.index = 0;
    input.setAttribute('aria-activedescendant', '');
    return;
  }
  const next = Math.max(0, Math.min(index, options.length - 1));
  shell.palette.index = next;
  options.forEach((li, i) => {
    const selected = i === next;
    li.classList.toggle('selected', selected);
    li.setAttribute('aria-selected', selected ? 'true' : 'false');
  });
  const active = options[next];
  input.setAttribute('aria-activedescendant', active.id);
  active.scrollIntoView({ block: 'nearest' });
}

function renderPalette(options) {
  if (!shell.palette.open) return;
  const opts = options || {};
  const input = $('command-palette-input');
  const list = $('command-palette-list');
  const empty = $('command-palette-empty');
  if (!input || !list || !empty) return;
  const previous =
    !opts.reset && shell.palette.options[shell.palette.index]
      ? shell.palette.options[shell.palette.index].dataset.paletteId
      : '';
  const query = input.value.trim();
  const sections = paletteSections(query);
  list.innerHTML = '';
  shell.palette.options = [];
  sections.forEach((section) => {
    const header = document.createElement('li');
    header.className = 'palette-section';
    header.setAttribute('role', 'presentation');
    header.textContent = section.label;
    list.appendChild(header);
    section.items.forEach((entry) => {
      const item = entry.item;
      const index = shell.palette.options.length;
      const li = document.createElement('li');
      li.id = `palette-opt-${index}`;
      li.className = 'palette-option';
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', 'false');
      li.dataset.paletteGroup = item.group;
      li.dataset.paletteId = item.id;
      if (item.expId) li.dataset.exp = item.expId;
      li._paletteItem = item;

      const name = document.createElement('span');
      name.className = 'palette-name';
      name.title = item.name;
      const hit = entry.match && entry.match.field === 'name' ? entry.match.positions : null;
      name.innerHTML = highlightHtml(item.name, hit);
      li.appendChild(name);

      if (entry.match && entry.match.field === 'alias') {
        const alias = document.createElement('span');
        alias.className = 'palette-alias';
        alias.innerHTML = app.msg('shell.l5115_0', { positions: highlightHtml(entry.match.alias, entry.match.positions) });
        li.appendChild(alias);
      }
      if (item.desc) {
        const desc = document.createElement('span');
        desc.className = 'palette-desc';
        desc.textContent = item.desc;
        desc.title = item.desc;
        li.appendChild(desc);
      }
      const chord = item.commandId ? settingsPanel.effectiveChord(item.commandId) : '';
      if (chord) {
        const hint = document.createElement('span');
        hint.className = 'palette-hint';
        hint.textContent = chord;
        li.appendChild(hint);
      }
      /* 鼠标悬停不改变选中项：指针停在列表上时仍可用 ↑/↓ 连续移动，
         不让 hover 把键盘刚选中的行抢回去（点击仍按行执行）。 */
      li.addEventListener('click', (event) => {
        shell.palette.index = index;
        paletteExecute(Boolean(event.ctrlKey || event.metaKey));
      });
      list.appendChild(li);
      shell.palette.options.push(li);
    });
  });
  const hasOptions = shell.palette.options.length > 0;
  empty.hidden = hasOptions;
  if (!hasOptions) {
    empty.textContent = query
      ? app.msg('shell.l5146_0', { query: query })
      : app.msg('shell.l5147_0');
  }
  input.setAttribute('aria-expanded', 'true');
  if (previous) {
    const at = shell.palette.options.findIndex((li) => li.dataset.paletteId === previous);
    setPaletteIndex(at >= 0 ? at : 0);
  } else {
    setPaletteIndex(0);
  }
}

function schedulePaletteRuns(immediate) {
  clearTimeout(shell.palette.runsTimer);
  const load = () => {
    shell.palette.runsTimer = null;
    if (!shell.palette.open) return;
    const project = app.state.project;
    if (!project) {
      shell.palette.runs = [];
      shell.palette.runsProject = null;
      renderPalette();
      return;
    }
    /* 序号守卫照抄右栏：晚到的旧项目响应不能盖掉新结果。 */
    const seq = (shell.palette.runsSeq || 0) + 1;
    shell.palette.runsSeq = seq;
    app
      .api(app.withQuery('/api/runs', { path: project }))
      .then((body) => {
        if (seq !== shell.palette.runsSeq) return;
        if (app.state.project !== project) return;
        const runs = (body.data || []).slice().sort((a, b) =>
          String(b.created_at || '').localeCompare(String(a.created_at || '')),
        );
        shell.palette.runs = runs;
        shell.palette.runsProject = project;
        renderPalette();
      })
      .catch(() => {
        /* 运行记录取不到不影响功能 / 实验条目。 */
      });
  };
  if (immediate) load();
  else shell.palette.runsTimer = setTimeout(load, 180);
}

function rememberPaletteItem(id) {
  const recent = [id, ...(shell.uiState.recent_palette || []).filter((item) => item !== id)].slice(
    0,
    8,
  );
  persist({ recent_palette: recent });
}

function paletteExecute(forceNew) {
  const selected = shell.palette.options[shell.palette.index];
  const item = selected && selected._paletteItem;
  if (!item) return;
  rememberPaletteItem(item.id);
  closePalette();
  item.run(forceNew);
}

function openCommandPalette() {
  const box = $('command-palette');
  const input = $('command-palette-input');
  if (!box || !input) return;
  if (shell.palette.open) {
    input.focus();
    return;
  }
  shell.palette.open = true;
  shell.palette.opener = document.activeElement;
  box.classList.add('open');
  input.value = '';
  input.setAttribute('aria-expanded', 'true');
  input.setAttribute('aria-controls', 'command-palette-list');
  input.setAttribute('aria-activedescendant', '');
  renderPalette({ reset: true });
  input.focus();
  schedulePaletteRuns(true);
}

function closePalette() {
  if (!shell.palette.open) return;
  shell.palette.open = false;
  clearTimeout(shell.palette.runsTimer);
  shell.palette.runsTimer = null;
  const box = $('command-palette');
  const input = $('command-palette-input');
  if (box) box.classList.remove('open');
  if (input) {
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-controls');
    input.setAttribute('aria-activedescendant', '');
  }
  const opener = shell.palette.opener;
  shell.palette.opener = null;
  shell.palette.options = [];
  if (opener && opener.isConnected && typeof opener.focus === 'function') opener.focus();
}

/** 面板打开时接管 ↑/↓/Enter/Esc；其余按键（含 Ctrl+F）放行。 */
function paletteHandleKey(event) {
  if (!shell.palette.open) return false;
  /* b-493：中文输入法组合态（isComposing / keyCode 229）不接管，
     否则用 Enter 选词 / 上屏会误执行当前选中项。 */
  if (event.isComposing || event.keyCode === 229) return false;
  if (event.key === 'ArrowDown') {
    setPaletteIndex(shell.palette.index + 1);
    return true;
  }
  if (event.key === 'ArrowUp') {
    setPaletteIndex(shell.palette.index - 1);
    return true;
  }
  if (event.key === 'Enter') {
    paletteExecute(Boolean(event.ctrlKey || event.metaKey));
    return true;
  }
  if (event.key === 'Escape') {
    closePalette();
    return true;
  }
  return false;
}


/* ---------------- 事件绑定 ---------------- */
function closeActiveTab() {
  if (shell.activeTabId) requestCloseTab(shell.activeTabId);
}

/**
 * 快捷键上下文（b-524）：最内层优先，未命中落到 BASE_SCOPE（global）。
 * 这些是「哪种 UI 上下文正在焦点里」的判定，不是 scope 白名单——scope 集合
 * 从命令注册表派生（command_registry.dispatchScopes）。
 */
const KEY_CONTEXTS = [
  ['dialog', () => Boolean(document.querySelector('dialog[open]'))],
  [
    'board',
    () => {
      const active = document.activeElement;
      return Boolean(active && active.closest && active.closest('#board-svg'));
    },
  ],
];

function activeScope() {
  for (const [scope, isActive] of KEY_CONTEXTS) {
    if (isActive()) return scope;
  }
  /* b-1054：当前标签页专属作用域（view:<id>），未注册时 dispatchScopes 自动回落 global。 */
  return shell.activeView ? `view:${shell.activeView}` : BASE_SCOPE;
}

/** 该命令的 action 是否真的有人接管（没人接管就继续找外层 scope，保持旧语义）。 */
function hasCommandHandler(command) {
  return Boolean(
    command &&
      command.action &&
      (hasActionHandler(command.action) ||
        viewForAction(command.action) ||
        NON_VIEW_ACTIONS[command.action]),
  );
}

/** 按注册表派生的 scope 优先级（dialog→global / board→global / global）查命令。 */
function commandForChord(scope, chord) {
  for (const candidate of dispatchScopes(scope)) {
    const command = settingsPanel.commandForChord(candidate, chord);
    if (hasCommandHandler(command)) return command;
  }
  return null;
}

/** keydown 单点分发：dialog → board → global（注册表与用户覆盖都来自设置）。 */
function dispatchKey(event) {
  if (settingsPanel.isRecording()) return;
  /* b-490：面板打开时先由它接管 ↑/↓/Enter/Esc；Ctrl+F 等仍走下面的命令注册表。 */
  if (paletteHandleKey(event)) {
    event.preventDefault();
    event.stopPropagation();
    return;
  }
  const chord = settingsPanel.chordFromEvent(event);
  if (!chord) return;
  const command = commandForChord(activeScope(), chord);
  if (!command) return;
  /* b-434：handler 返回 false = 这次不接管（例如输入框内的 Ctrl+Z），
     保留浏览器原生行为，不能 preventDefault。 */
  const result = runCommand(command, event);
  if (result === false) return;
  event.preventDefault();
  event.stopPropagation();
}

/** 对话框打开后把焦点送到第一个输入框（b-386 缺陷 ③）。 */
function focusFirstField(dialog) {
  if (!dialog) return;
  const target = dialog.querySelector(
    'input:not([type="hidden"]):not([disabled]), select:not([disabled]), textarea:not([disabled])',
  );
  if (target) target.focus();
}

/* ---------------- b-1057：左树行鼠标左键长按拖到主编辑区 → 新标签打开 ----------------
 * 复用现有 forceNew 链路（handleNodeActivate(node, { ctrlKey: true })）；pointer events、
 * 无第三方库、不改 tree.js 事件结构。只在 #tree 上做一次委托，不按行重复绑定。 */
const TREE_DRAG_DELAY = 100;
const TREE_DRAG_SLOP = 6;
/* b-1543：树内拖拽的起点白名单：record_entry 与 record_group（文件夹）；
 * asset 与 asset_folder（素材归类）；其余分组 kind 仍只展开 / 折叠。 */
const TREE_DRAGGABLE_GROUP_KINDS = new Set(['record_group', 'asset_folder']);
const TREE_DROP_MARK_CLASSES = ['tree-drop-target', 'tree-drop-before', 'tree-drop-after', 'tree-drop-invalid'];
const treeDrag = {
  pointerId: null,
  node: null,
  row: null,
  startX: 0,
  startY: 0,
  timer: null,
  armed: false,
  dragging: false,
  suppressClick: false,
  suppressTimer: null,
  dropRow: null,
  dropPlan: null,
};

function findTreeNode(id) {
  if (!id) return null;
  let found = null;
  const walk = (list) => {
    for (const node of list || []) {
      if (found) return;
      if (!node) continue;
      if (node.id === id) {
        found = node;
        return;
      }
      if (node.children && node.children.length) walk(node.children);
    }
  };
  walk(shell.treeNodes || []);
  return found;
}

function clearTreeDragMarks() {
  const area = document.querySelector('.editor-area');
  if (area) area.classList.remove('drop-target');
  if (treeDrag.row) treeDrag.row.classList.remove('drag-armed');
  if (treeDrag.dropRow) {
    TREE_DROP_MARK_CLASSES.forEach((name) => treeDrag.dropRow.classList.remove(name));
  }
  document.querySelectorAll('.tree-row.tree-drop-target, .tree-row.tree-drop-before, .tree-row.tree-drop-after, .tree-row.tree-drop-invalid')
    .forEach((row) => TREE_DROP_MARK_CLASSES.forEach((name) => row.classList.remove(name)));
  treeDrag.dropRow = null;
  treeDrag.dropPlan = null;
}

function resetTreeDrag() {
  if (treeDrag.timer) clearTimeout(treeDrag.timer);
  clearTreeDragMarks();
  treeDrag.pointerId = null;
  treeDrag.node = null;
  treeDrag.row = null;
  treeDrag.startX = 0;
  treeDrag.startY = 0;
  treeDrag.timer = null;
  treeDrag.armed = false;
  treeDrag.dragging = false;
}

function suppressTreeDragClick() {
  treeDrag.suppressClick = true;
  if (treeDrag.suppressTimer) clearTimeout(treeDrag.suppressTimer);
  treeDrag.suppressTimer = setTimeout(() => {
    treeDrag.suppressClick = false;
    treeDrag.suppressTimer = null;
  }, 400);
}

function treeDropAreaAt(x, y) {
  const el = document.elementFromPoint(x, y);
  return el && el.closest ? el.closest('.editor-area') : null;
}

function treeRowTargetAt(x, y) {
  const el = document.elementFromPoint(x, y);
  const row = el && el.closest ? el.closest('#tree .tree-row') : null;
  if (!row) return null;
  const node = findTreeNode(row.dataset.nodeId);
  return node ? { row, node } : null;
}

function recordCurrentGroupId(recordId) {
  return ((shell.recordGroups && shell.recordGroups.assignments) || {})[recordId] || '';
}

/** b-1543：拖拽落点判定（纯函数式，不改数据）。
 *  规则：
 *  - 记录 → 同实验归类文件夹（assign 到该组）/ 同实验「实验记录」节点（移出归类）；
 *  - 归类文件夹 → 同实验另一个归类文件夹，按落点相对行中点决定前插 / 后插；
 *  - 素材 → 所属类别的归类文件夹（归入）/ 所属类别节点（移出归类）；
 *  - 素材归类文件夹 → 同类别另一个归类文件夹（前插 / 后插）；
 *  - 跨实验 / 跨类别 / 其他目标一律 invalid（前端提示，不改数据）。 */
function treeDropPlanFor(node, x, y, target) {
  if (!node || !target || !target.node) return { type: 'none' };
  const targetNode = target.node;
  if (node.kind === 'record_entry') {
    if (targetNode.kind === 'record_group') {
      if (targetNode.expId !== node.expId) {
        return { type: 'invalid', message: '只能把记录归入同一实验的归类文件夹' };
      }
      if (recordCurrentGroupId(node.recordId) === targetNode.groupId) return { type: 'noop' };
      return {
        type: 'record-assign',
        recordId: node.recordId,
        groupId: targetNode.groupId,
        expandId: targetNode.id,
      };
    }
    if (targetNode.kind === 'records_entry') {
      if (targetNode.expId !== node.expId) {
        return { type: 'invalid', message: '记录只能拖到同一实验的「实验记录」节点' };
      }
      if (!recordCurrentGroupId(node.recordId)) return { type: 'noop' };
      return {
        type: 'record-assign',
        recordId: node.recordId,
        groupId: '',
        expandId: targetNode.id,
      };
    }
    return { type: 'invalid', message: '记录只能拖到同一实验的归类文件夹或「实验记录」节点' };
  }
  if (node.kind === 'record_group') {
    if (targetNode.kind !== 'record_group') {
      return { type: 'invalid', message: '归类文件夹只能拖到同一实验的另一个归类文件夹' };
    }
    if (targetNode.expId !== node.expId) {
      return { type: 'invalid', message: '只能在同一实验内排序归类文件夹' };
    }
    if (targetNode.groupId === node.groupId) return { type: 'noop' };
    const rect = target.row.getBoundingClientRect();
    const position = y < rect.top + rect.height / 2 ? 'before' : 'after';
    return {
      type: 'record-group-reorder',
      experiment: node.expId,
      groupId: node.groupId,
      targetId: targetNode.groupId,
      position,
    };
  }
  if (node.kind === 'asset') {
    if (targetNode.kind === 'asset_folder') {
      if (targetNode.category !== node.category) {
        return { type: 'invalid', message: '素材只能归入所属类别的归类文件夹' };
      }
      if ((node.folderId || '') === targetNode.folderId) return { type: 'noop' };
      return {
        type: 'asset-assign',
        assetPath: node.assetPath,
        folderId: targetNode.folderId,
        expandId: targetNode.id,
      };
    }
    if (targetNode.kind === 'asset_category') {
      if (targetNode.category !== node.category) {
        return { type: 'invalid', message: '素材只能拖到所属类别的类别节点' };
      }
      if (!node.folderId) return { type: 'noop' };
      return {
        type: 'asset-assign',
        assetPath: node.assetPath,
        folderId: '',
        expandId: targetNode.id,
      };
    }
    return { type: 'invalid', message: '素材只能拖到所属类别的归类文件夹或类别节点' };
  }
  if (node.kind === 'asset_folder') {
    if (targetNode.kind !== 'asset_folder') {
      return { type: 'invalid', message: '归类文件夹只能拖到同一类别的另一个归类文件夹' };
    }
    if (targetNode.category !== node.category) {
      return { type: 'invalid', message: '归类文件夹只能在同一类别内排序' };
    }
    if (targetNode.folderId === node.folderId) return { type: 'noop' };
    const rect = target.row.getBoundingClientRect();
    const position = y < rect.top + rect.height / 2 ? 'before' : 'after';
    return {
      type: 'asset-folder-reorder',
      category: node.category,
      folderId: node.folderId,
      targetId: targetNode.folderId,
      position,
    };
  }
  return { type: 'none' };
}

function applyTreeDropHighlight(target, plan) {
  if (treeDrag.dropRow && (!target || treeDrag.dropRow !== target.row)) {
    TREE_DROP_MARK_CLASSES.forEach((name) => treeDrag.dropRow.classList.remove(name));
    treeDrag.dropRow = null;
  }
  treeDrag.dropPlan = plan || null;
  if (!target || !plan) return;
  treeDrag.dropRow = target.row;
  if (plan.type === 'record-group-reorder' || plan.type === 'asset-folder-reorder') {
    target.row.classList.add(plan.position === 'before' ? 'tree-drop-before' : 'tree-drop-after');
  } else if (plan.type === 'invalid') {
    target.row.classList.add('tree-drop-invalid');
  } else if (plan.type !== 'none' && plan.type !== 'noop') {
    target.row.classList.add('tree-drop-target');
  }
}

async function applyTreeDropPlan(node, plan) {
  if (!plan || plan.type === 'none' || plan.type === 'noop') return;
  if (plan.type === 'invalid') {
    app.notify(plan.message || '不能拖到这里');
    return;
  }
  try {
    if (plan.type === 'record-assign') {
      if (plan.expandId) shell.expanded.add(plan.expandId);
      await assignRecordToGroup(plan.recordId, plan.groupId);
      persistTree();
      return;
    }
    if (plan.type === 'record-group-reorder') {
      const groups = recordGroupsForExperiment(plan.experiment);
      const ids = groups.map((group) => group.id).filter((id) => id !== plan.groupId);
      let index = ids.indexOf(plan.targetId);
      if (index < 0) return;
      if (plan.position === 'after') index += 1;
      ids.splice(index, 0, plan.groupId);
      await postRecordGroup({ action: 'reorder', experiment: plan.experiment, ids });
      return;
    }
    if (plan.type === 'asset-assign') {
      if (plan.expandId) shell.expanded.add(plan.expandId);
      await postAssetFolder({ action: 'assign', asset_path: plan.assetPath, folder_id: plan.folderId });
      persistTree();
      return;
    }
    if (plan.type === 'asset-folder-reorder') {
      const folders = assetFoldersForCategory(plan.category);
      const ids = folders.map((folder) => folder.id).filter((id) => id !== plan.folderId);
      let index = ids.indexOf(plan.targetId);
      if (index < 0) return;
      if (plan.position === 'after') index += 1;
      ids.splice(index, 0, plan.folderId);
      await reorderAssetFolders(plan.category, ids);
    }
  } catch (err) {
    app.handleError(err);
    await refreshTree();
  }
}

function onTreePointerDown(event) {
  if (event.button !== 0) return;
  if (event.pointerType === 'touch') return;
  const target = event.target;
  if (!target || !target.closest) return;
  if (target.closest('.tree-twisty')) return;
  const row = target.closest('.tree-row');
  if (!row) return;
  const node = findTreeNode(row.dataset.nodeId);
  if (!node || node.disabled) return;
  if (TREE_GROUP_KINDS.has(node.kind) && !TREE_DRAGGABLE_GROUP_KINDS.has(node.kind)) return;
  if (node.kind === 'project' && node.projectPath && node.projectPath !== app.state.project) return;
  resetTreeDrag();
  treeDrag.pointerId = event.pointerId;
  treeDrag.node = node;
  treeDrag.row = row;
  treeDrag.startX = event.clientX;
  treeDrag.startY = event.clientY;
  treeDrag.timer = setTimeout(() => {
    treeDrag.timer = null;
    if (!treeDrag.node || !treeDrag.row) return;
    treeDrag.armed = true;
    treeDrag.row.classList.add('drag-armed');
  }, TREE_DRAG_DELAY);
}

function onTreePointerMove(event) {
  if (!treeDrag.node) return;
  if (treeDrag.pointerId !== null && event.pointerId !== treeDrag.pointerId) return;
  const dist = Math.hypot(event.clientX - treeDrag.startX, event.clientY - treeDrag.startY);
  if (!treeDrag.armed) {
    if (dist > TREE_DRAG_SLOP) resetTreeDrag();
    return;
  }
  if (!treeDrag.dragging) {
    if (dist <= TREE_DRAG_SLOP) return;
    treeDrag.dragging = true;
  }
  const area = document.querySelector('.editor-area');
  const overEditor = Boolean(treeDropAreaAt(event.clientX, event.clientY));
  if (area) area.classList.toggle('drop-target', overEditor);
  if (overEditor) {
    applyTreeDropHighlight(null, null);
    return;
  }
  const target = treeRowTargetAt(event.clientX, event.clientY);
  if (!target || target.row === treeDrag.row) {
    applyTreeDropHighlight(null, null);
    return;
  }
  const plan = treeDropPlanFor(treeDrag.node, event.clientX, event.clientY, target);
  applyTreeDropHighlight(target, plan);
}

function finishTreeDrag(event) {
  if (!treeDrag.node) return;
  if (event && treeDrag.pointerId !== null && event.pointerId !== treeDrag.pointerId) return;
  const node = treeDrag.node;
  const dragging = treeDrag.dragging;
  const isUp = Boolean(event && event.type === 'pointerup');
  const dropped = Boolean(dragging && isUp && treeDropAreaAt(event.clientX, event.clientY));
  let plan = null;
  if (dragging && isUp && !dropped) {
    const target = treeRowTargetAt(event.clientX, event.clientY);
    if (target && target.row !== treeDrag.row) {
      plan = treeDropPlanFor(node, event.clientX, event.clientY, target);
    }
  }
  resetTreeDrag();
  if (dragging) suppressTreeDragClick();
  if (dropped) {
    if (!TREE_GROUP_KINDS.has(node.kind)) void handleNodeActivate(node, { ctrlKey: true });
    return;
  }
  if (plan) void applyTreeDropPlan(node, plan);
}

function bindShellEvents() {
  /* b-1671：标签关闭确认弹窗的三按钮 + 关闭（Esc/X）= 取消。 */
  bindTabCloseConfirm();
  /* b-1057：左树行长按拖动到主编辑区 → 新标签打开（委托 + 一次性 click 抑制）。 */
  initGlobalAssetDrop();
  const treeBox = $('tree');
  if (treeBox) treeBox.addEventListener('pointerdown', onTreePointerDown);
  document.addEventListener('pointermove', onTreePointerMove);
  document.addEventListener('pointerup', finishTreeDrag);
  document.addEventListener('pointercancel', () => resetTreeDrag());
  if (typeof window !== 'undefined' && window.addEventListener) {
    window.addEventListener('blur', () => resetTreeDrag());
  }
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape') resetTreeDrag();
  }, true);
  document.addEventListener('click', (event) => {
    if (!treeDrag.suppressClick) return;
    treeDrag.suppressClick = false;
    event.preventDefault();
    event.stopPropagation();
  }, true);
  /* b-1088：活动栏 / 布局按钮 / 菜单与菜单项的点击监听由 renderShellChrome() 在
   * 创建元素时按注册表描述符直接挂载（支持运行期新增条目），这里不再二次绑定。 */

  document.addEventListener('click', (event) => {
    if (!event.target.closest('.menu')) closeMenus();
    if (!event.target.closest('#tree-menu')) closeContextMenu();
    if (!event.target.closest('#tab-more-menu') && !event.target.closest('[data-tab-more-trigger]')) {
      closeTabMoreMenu();
    }
    /* b-490：点面板外面收起；点顶栏搜索按钮本身不算外面。 */
    if (
      shell.palette.open &&
      !event.target.closest('#command-palette') &&
      !event.target.closest('#palette-open')
    ) {
      closePalette();
    }
  });
  const paletteButton = $('palette-open');
  if (paletteButton) paletteButton.addEventListener('click', () => openCommandPalette());
  const paletteInput = $('command-palette-input');
  if (paletteInput) {
    paletteInput.addEventListener('input', () => {
      renderPalette({ reset: true });
      schedulePaletteRuns(false);
    });
  }
  const paletteList = $('command-palette-list');
  if (paletteList) {
    /* 点选项时不要先 blur 输入框：焦点始终留在 combobox 上（WAI-ARIA APG）。 */
    paletteList.addEventListener('mousedown', (event) => event.preventDefault());
  }
  document.addEventListener('keydown', dispatchKey, true);
  document.addEventListener(
    'toggle',
    (event) => {
      const dialog = event.target;
      if (dialog && dialog.tagName === 'DIALOG' && dialog.open) {
        setTimeout(() => {
          if (!dialog.isConnected || !dialog.open) return;
          /* b-1510：弹窗打开时已自行聚焦（如试剂编辑聚焦「溶剂」/ 保存前已滚到按钮），
           * 不再异步抢回第一个输入框——抢焦点会把可滚动弹窗滚回顶部并把保存按钮挪走。 */
          if (dialog.contains(document.activeElement)) return;
          focusFirstField(dialog);
        }, 0);
      }
    },
    true,
  );
  syncMenuChecks();

  $('tree-filter').addEventListener('input', (event) => {
    shell.filter = event.target.value;
    refreshTree();
  });
  $('tree-empty-new').addEventListener('click', () => app.openExperimentDialog());

  $('welcome-open').addEventListener('click', openOpenDialog);
  $('welcome-new').addEventListener('click', openNewProjectDialog);
  $('recent-open').addEventListener('click', openOpenDialog);
  document.querySelectorAll('[data-tool]').forEach((button) => {
    button.addEventListener('click', (event) => {
      openTool(button.dataset.tool, event.ctrlKey || event.metaKey);
    });
  });
  if ($('tool-experiment-new')) {
    $('tool-experiment-new').addEventListener('click', () => {
      $('tool-experiment-dialog').close();
      app.openExperimentDialog();
    });
  }
  $('explorer-open').addEventListener('click', openOpenDialog);
  $('empty-open').addEventListener('click', openOpenDialog);
  $('empty-welcome').addEventListener('click', () => activateView('welcome'));
  $('overview-new-exp').addEventListener('click', () => app.openExperimentDialog());

  /* b-799：回收站视图的两个动作（静态按钮，只接一次）。 */
  if ($('trash-restore')) $('trash-restore').addEventListener('click', restoreSelectedTrash);
  if ($('trash-purge')) $('trash-purge').addEventListener('click', purgeSelectedTrash);

  $('browse-project').addEventListener('click', () => browseInto('project-path'));
  $('open-project').addEventListener('click', async () => {
    const ok = await openProjectFlow($('project-path').value.trim());
    if (ok) $('open-dialog').close();
  });
  $('browse-new-project').addEventListener('click', () => browseInto('new-project-path'));
  $('init-project').addEventListener('click', initProjectFlow);

  document.querySelectorAll('.panel-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      setPanelTab(tab.dataset.panelTab);
      if (tab.dataset.panelTab === 'runs' && !$('panel').classList.contains('collapsed')) {
        refreshRunsIfContextChanged();
      }
    });
  });
  $('panel-toggle').addEventListener('click', () => togglePanel());
  /* 右栏页签的点击由 syncRightPanelTabs 统一接线（b-526）：内置与运行期注册的页签同一入口。 */
  if ($('right-panel-close')) {
    $('right-panel-close').addEventListener('click', () => toggleRightPanel(false));
  }
  bindExplorerResizer();
  bindRightPanelResizer();
  bindSettingsNavResizer();

  const selection = $('selection-count');
  if (selection) {
    new MutationObserver(() => {
      if (hasView(shell.activeView)) updateStatusCenter();
    }).observe(selection, {
      childList: true,
      characterData: true,
      subtree: true,
    });
  }
  if ($('design-reveal')) {
    $('design-reveal').addEventListener('click', revealSelected);
  }
  if ($('design-save')) {
    $('design-save').addEventListener('click', saveDesign);
  }
  /* b-773：判据检查与浓度列表留在急性视图；这里只给一个入口（菜单 / 工具卡已删）。 */
  if ($('design-acute-check')) {
    $('design-acute-check').addEventListener('click', () => activateView('acute'));
  }
  /* b-434：字段 change / blur 后防抖自动保存；按钮增删行也触发。 */
  const designContent = $('design-content');
  if (designContent) {
    const onEdit = (event) => {
      const target = event.target;
      if (!target || target.closest('#design-save, #design-reload, #design-reveal, #design-acute-check')) return;
      scheduleDesignAutosave();
    };
    designContent.addEventListener('input', onEdit);
    designContent.addEventListener('change', onEdit);
    designContent.addEventListener('click', (event) => {
      const button = event.target.closest('button');
      if (button && !button.closest('#design-save, #design-reload, #design-reveal, #design-acute-check')) {
        scheduleDesignAutosave();
      }
    });
  }
  if ($('design-reload')) {
    $('design-reload').addEventListener('click', () => {
      clearTimeout(designAutosaveTimer);
      designAutosaveTimer = null;
      renderDesign();
    });
  }
  if ($('design-add-group')) {
    $('design-add-group').addEventListener('click', () => {
      const showDose = $('design-groups-body').dataset.showDose === '1';
      addDesignGroupRow(showDose);
    });
  }
  if ($('design-treatnum')) {
    $('design-treatnum').addEventListener('input', syncDesignRowsToTreatnum);
  }
  /* b-627：改生物学重复数不再联动各组「组内动物数」。 */
  if ($('design-new-exp')) {
    $('design-new-exp').addEventListener('click', () => app.openExperimentDialog());
  }
  if ($('project-open')) {
    $('project-open').addEventListener('click', openOpenDialog);
  }
  if ($('project-save')) {
    $('project-save').addEventListener('click', saveProject);
  }
  if ($('project-reload')) {
    $('project-reload').addEventListener('click', () => {
      shell.projectData = null;
      /* b-817：「重新载入」是用户显式要求取服务端数据——直接重建，不再二次确认。 */
      renderProject({ force: true });
    });
  }
  /* b-817：输入法组字期间切走再切回不判定脏值、不弹窗，也不重建（会打断 composition）。 */
  if ($('project-form')) {
    $('project-form').addEventListener('compositionstart', () => {
      shell.projectComposing = true;
    });
    $('project-form').addEventListener('compositionend', () => {
      shell.projectComposing = false;
    });
  }
}

/* ---------------- 宿主 UI 状态 / 刷新 hook（b-1187，E2） ----------------
 * 插件经 plugin_api.mjs 调用 getUiState / subscribeUiEvents / refreshView /
 * refreshCurrentView。私有 render/refresh 在此收敛为公开刷新接口（带 seq 防乱序，
 * 由 ui_host.mjs 串行化）；UI 状态 provider 汇总视图 / 标签 / 对话框 / 布局 /
 * 编辑态标记与未保存草稿实际值。实时连接与提示条 UI 由 live-follow 插件自建。
 */
let uiHostObserversInstalled = false;

function activeTabForView(view) {
  const target = String(view || '');
  return (
    shell.tabs.find((item) => item.id === shell.activeTabId && (!target || item.view === target))
    || shell.tabs.find((item) => item.view === target)
    || null
  );
}

const VIEW_AREA_AFFINITY = {
  board: ['board', 'design', 'tree'],
  overview: ['design', 'board', 'runs', 'records', 'tree'],
  design: ['design', 'tree'],
  records: ['records', 'tree'],
  analysis: ['analysis', 'records', 'tree', 'design'],
  'analysis-result': ['analysis'],
  project: ['tree', 'library'],
  run: ['runs'],
  reagents: ['library', 'tree'],
  entities: ['library', 'tree'],
  trash: ['tree', 'records', 'analysis', 'board', 'design', 'runs'],
  assets: ['tree'],
};

const viewRefreshSeq = new Map();

/** 公开刷新某个视图（带 seq 防乱序；实际串行化由 ui_host.refreshView 完成）。 */
async function performViewRefresh(view, options = {}) {
  const target = String(view || shell.activeView || '');
  if (!target) return { view: target, refreshed: false };
  const force = Boolean(options && options.force);
  const seq = (viewRefreshSeq.get(target) || 0) + 1;
  viewRefreshSeq.set(target, seq);
  const tab = activeTabForView(target);
  const host = viewHost();
  if (target === 'project') {
    await renderProject({ force });
  } else if (target === 'design') {
    if (force) {
      clearTimeout(designAutosaveTimer);
      designAutosaveTimer = null;
    }
    shell.designDetail = null;
    await renderDesign();
  } else if (target === 'board') {
    await app.refreshBoard();
  } else if (target === 'records') {
    await refreshRecordsList(host);
  } else if (target === 'analysis') {
    await Promise.all([refreshAnalysisRecords(host), refreshAnalysisHistory(host)]);
  } else if (target === 'analysis-result') {
    clearAnalysisResultStore();
    if (tab) await renderAnalysisResult(tab, host, { force: true });
  } else if (target === 'overview') {
    shell.overviewDetail = null;
    await renderOverview();
  } else if (target === 'run') {
    if (tab) renderRunDetail(tab);
  } else if (target === 'reagents') {
    await renderReagentList();
  } else if (target === 'entities') {
    await app.loadEntities();
  } else if (target === 'trash') {
    await renderTrashList();
  } else if (target === 'assets') {
    await renderAssetList();
  } else {
    const desc = hasView(target) ? getView(target) : null;
    if (desc && typeof desc.onShow === 'function') await desc.onShow(tab, host);
  }
  return { view: target, seq, refreshed: viewRefreshSeq.get(target) === seq };
}

/** 宿主注册给 ui_host 的刷新回调：view = 指定视图；current = 按 areas 刷新数据与当前视图。 */
async function hostRefresh(kind, viewId, options = {}) {
  if (kind === 'view') return performViewRefresh(viewId, options || {});
  if (!app.state.project) return { skipped: true, project: null };
  const opts = options || {};
  const areas = Array.isArray(opts.areas) ? Array.from(new Set(opts.areas.map(String))) : null;
  if (!areas || areas.some((area) => ['tree', 'design', 'board', 'library'].includes(area))) {
    await app.loadExperiments();
    await refreshTree();
  }
  if (!areas || areas.includes('runs')) refreshRunsList();
  if (opts.skipView) return { view: shell.activeView, viewSkipped: true, skipped: true };
  const view = shell.activeView;
  if (areas) {
    const wanted = VIEW_AREA_AFFINITY[view];
    if (!wanted || !wanted.some((area) => areas.includes(area))) {
      return { view, skipped: true };
    }
  }
  return performViewRefresh(view, { force: Boolean(opts.force) });
}

registerViewRefresher(hostRefresh);

function focusInsideInput(selector) {
  if (typeof document === 'undefined') return false;
  const active = document.activeElement;
  if (!active) return false;
  const id = typeof selector === 'string' ? selector.replace(/^#/, '') : selector;
  const host = typeof id === 'string' ? $(id) : id;
  if (!host || !host.contains(active)) return false;
  const tag = (active.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select' || Boolean(active.isContentEditable);
}

function focusAnyInput() {
  if (typeof document === 'undefined' || !document.activeElement) return false;
  const active = document.activeElement;
  if (active.isContentEditable) return true;
  const tag = (active.tagName || '').toLowerCase();
  return tag === 'input' || tag === 'textarea' || tag === 'select';
}

function hasBlockingOverlay() {
  if (typeof document === 'undefined') return false;
  if (document.querySelector('dialog[open]')) return true;
  return ['confirm-panel', 'copy-alias-panel', 'conflict-panel'].some((id) => {
    const el = $(id);
    return Boolean(el && !el.hidden);
  });
}

function designIsEditing() {
  if (designAutosaveTimer !== null || designSaveInFlight || designSaveQueued) return true;
  return focusInsideInput('#design-content');
}

function boardIsEditing() {
  const plateId = app.state.plate;
  const selection = plateId && app.state.selections ? app.state.selections[plateId] : null;
  const selected = selection && (selection.size !== undefined
    ? selection.size
    : (Array.isArray(selection) ? selection.length : 0));
  if (selected) return true;
  if (app.state.drag || app.state.pendingAssign || app.state.pendingPaste
      || app.state.pendingCopyAlias || app.state.segmentEdit) return true;
  return focusInsideInput('#view-board');
}

function openDialogList() {
  if (typeof document === 'undefined') return [];
  const out = [];
  document.querySelectorAll('dialog').forEach((dialog) => {
    if (dialog.open) {
      out.push({
        id: dialog.id || '',
        open: true,
        modal: Boolean(dialog.open),
      });
    }
  });
  return out;
}

function openOverlayList() {
  if (typeof document === 'undefined') return [];
  const out = [];
  ['confirm-panel', 'copy-alias-panel', 'conflict-panel'].forEach((id) => {
    const el = $(id);
    if (el && !el.hidden) out.push({ id, open: true });
  });
  return out;
}

function projectDraftNow() {
  if (typeof document === 'undefined' || !$('project-form')) return null;
  try {
    captureProjectBlock('background');
    captureProjectBlock('rationale');
    const value = (id) => {
      const el = $(id);
      return el ? el.value : null;
    };
    const block = (key) => {
      const state = shell.projectEdit && shell.projectEdit[key];
      if (!state) return null;
      return {
        mode: state.mode === 'structured' ? 'structured' : 'text',
        text: String(state.text == null ? '' : state.text),
        structured: { ...(state.structured || {}) },
      };
    };
    return {
      fields: {
        study_id: value('project-field-study-id'),
        title: value('project-field-title'),
        purpose: value('project-field-purpose'),
        compound_name: value('project-field-compound-name'),
        compound_entity: value('project-field-compound-entity'),
        ethics: value('project-field-ethics'),
        site: value('project-field-site'),
        period_start: value('project-field-period-start'),
        period_end: value('project-field-period-end'),
      },
      background: block('background'),
      rationale: block('rationale'),
      dirty: shell.projectBaseline
        ? projectFieldsDirty(shell.projectBaseline, projectFormSnapshot())
        : false,
      composing: Boolean(shell.projectComposing),
      promptOpen: Boolean(shell.projectDirtyPrompt),
    };
  } catch (_) {
    return null;
  }
}

function designDraftNow() {
  if (typeof document === 'undefined' || !$('design-content')) return null;
  try {
    const values = designEditorValues();
    const rows = currentDesignRows();
    return {
      values,
      rows,
      route: designRouteValue(),
      columns: shell.designColumns,
      payload: shell.designColumns ? designWritePayload(values, rows) : null,
      autosavePending: designAutosaveTimer !== null,
      saveInFlight: designSaveInFlight,
      saveQueued: designSaveQueued,
      focusInInput: focusInsideInput('#design-content'),
    };
  } catch (_) {
    return null;
  }
}

function tabSnapshot(tab) {
  if (!tab) return null;
  return {
    id: tab.id,
    view: tab.view,
    key: tab.key || null,
    title: tab.title || '',
    closable: Boolean(tab.closable),
    exp: tab.exp || null,
    plate: tab.plate || null,
    recordKind: tab.recordKind || null,
    analysisId: tab.analysisId || null,
  };
}

/* b-1405（C3 092253）：已登记 study.assets → ui state 顶层 assets 路径字符串（只读）。
   /api/project 的 assets 投影是路径字符串数组，也兼容 {path} 对象。 */
export function uiStateAssets(projectData) {
  const raw = projectData && Array.isArray(projectData.assets) ? projectData.assets : [];
  const paths = [];
  raw.forEach((item) => {
    if (typeof item === 'string') {
      if (item) paths.push(item);
    } else if (item && typeof item.path === 'string' && item.path) {
      paths.push(item.path);
    }
  });
  return paths;
}

registerUiStateProvider('shell', () => {
  const panel = typeof document !== 'undefined' ? $('panel') : null;
  const explorer = typeof document !== 'undefined' ? $('explorer') : null;
  const rightPanel = typeof document !== 'undefined' ? $('right-panel') : null;
  const activeTab = shell.tabs.find((item) => item.id === shell.activeTabId) || null;
  return {
    project: app.state.project || null,
    exp: app.state.exp || null,
    plate: app.state.plate || null,
    /* b-1405（C3 092253）：真实宿主暴露已登记素材路径（仅路径，不含内容）。 */
    assets: uiStateAssets(shell.projectData),
    activeView: shell.activeView,
    view: { id: shell.activeView, title: viewTitle(shell.activeView) },
    activeTabId: shell.activeTabId || null,
    activeTab: tabSnapshot(activeTab),
    tabs: shell.tabs.map(tabSnapshot),
    /* b-1432：只读文本选区快照（仅主区标签页正文；无选区时 text 为空）。 */
    textSelection: getTextSelectionSnapshot({
      view: shell.activeView,
      tabId: shell.activeTabId || null,
    }),
    tree: {
      filter: shell.filter || '',
      selectedNodeId: shell.selectedNodeId || null,
      selectedKind: shell.selectedNode ? shell.selectedNode.kind || null : null,
    },
    dialogs: openDialogList(),
    overlays: openOverlayList(),
    editing: {
      overlay: hasBlockingOverlay(),
      projectDirty: Boolean(shell.projectBaseline) && projectDraftNow()
        ? Boolean(projectDraftNow().dirty)
        : false,
      projectPrompt: Boolean(shell.projectDirtyPrompt),
      design: designIsEditing(),
      board: boardIsEditing(),
      records: hasRecordsDraft() || focusInsideInput('#records-form'),
      analysis: hasAnalysisDraft() || focusInsideInput('#analysis-data')
        || focusInsideInput('#analysis-table-host'),
      focusedInInput: focusAnyInput(),
    },
    drafts: {
      project: projectDraftNow(),
      design: designDraftNow(),
    },
    layout: {
      panelHeight: panel && panel.style ? panel.style.height || '' : '',
      panelCollapsed: panel ? panel.classList.contains('collapsed') : false,
      explorerCollapsed: explorer ? explorer.classList.contains('hidden') : false,
      rightPanelOpen: rightPanel ? !rightPanel.classList.contains('hidden') : false,
      rightPanelWidth: shell.uiState.right_panel_width || 320,
      rightPanelTab: shell.uiState.right_panel_tab || 'terms',
      panelTab: shell.panelTab || 'problems',
      sidebarWidth: shell.uiState.sidebar_width || 260,
      treeExpanded: Object.keys(shell.uiState.tree_expanded || {}),
      glossaryOpen: { ...(shell.glossaryOpen || {}) },
    },
    shell: {
      calcVersion: shell.calcVersion || '',
      designAutosaveMs: DESIGN_AUTOSAVE_MS,
      designPending: Boolean(shell.designDetail === null && shell.activeView === 'design'),
    },
  };
});

/* ---------------- 版本标识 ---------------- */
/** b-1272：把 /api/ui-version 的版本戳归一成纯版本号（1.6.0）。
 *  优先用服务端 version_number，旧服务没有该字段时才从 'toxlib 1.6.0' 去前缀。 */
function uiVersionNumberFrom(data) {
  if (!data) return '';
  const raw = data.version_number || data.version || '';
  return String(raw).trim().replace(/^toxlib\s+/i, '').trim();
}

async function loadUiVersion() {
  try {
    const body = await app.api('/api/ui-version');
    const data = (body && body.data) || {};
    const display = data.display;
    const el = $('status-version');
    if (el && display) el.textContent = app.msg('shell.l5575_0', { display: display });
    shell.uiVersionNumber = uiVersionNumberFrom(data);
  } catch (err) {
    /* 旧服务没有此接口时不阻断；读不到版本时门控 fail-safe（不自动弹新手指引）。 */
    shell.uiVersionNumber = '';
  }
}

function tutorialSeenVersions() {
  return Array.isArray(shell.uiState.tutorial_seen_versions)
    ? shell.uiState.tutorial_seen_versions.filter((item) => typeof item === 'string' && item)
    : [];
}

function onboardingAlreadySeen() {
  const version = shell.uiVersionNumber || '';
  if (!version) return true; // 版本读不到 → fail-safe 不弹，避免每次启动误弹
  return tutorialSeenVersions().includes(version);
}

function anyOpenDialog() {
  return Boolean(document.querySelector('dialog[open]'));
}

/** b-1272：按机器已读版本自动播放一次新手指引；若启动时有原生对话框（如实现冲突）
 *  已打开，等它关闭后再弹，避免 top layer 压住自绘遮罩。 */
function maybeAutoShowOnboarding() {
  if (!bootUiStateLoaded || onboardingAlreadySeen()) return;
  if (anyOpenDialog()) {
    const open = Array.from(document.querySelectorAll('dialog[open]'));
    let remaining = open.length;
    const onClose = () => {
      remaining -= 1;
      if (remaining > 0) return;
      if (!bootUiStateLoaded || onboardingAlreadySeen()) return;
      if (anyOpenDialog()) {
        maybeAutoShowOnboarding();
        return;
      }
      openTour(ONBOARDING_TOUR_ID, { markSeen: true });
    };
    open.forEach((dialog) => dialog.addEventListener('close', onClose, { once: true }));
    return;
  }
  openTour(ONBOARDING_TOUR_ID, { markSeen: true });
}

/** b-1320：右栏 Agent 引导按版本门控自动播放一次（键写进同一 tutorial_seen_versions，
 *  形如 `agent-panel:<版本>`，与宿主新手指引的纯版本键互不覆盖）。读不到版本 fail-safe 不弹；
 *  宿主指引 / 原生对话框 / 右栏未展开时跳过，下次展开或切到 Agent 页签再判断。 */
function agentOnboardingAlreadySeen() {
  const version = shell.uiVersionNumber || '';
  if (!version) return true;
  return tutorialSeenVersions().includes(`${AGENT_ONBOARDING_KEY_PREFIX}${version}`);
}

function maybeAutoShowAgentOnboarding() {
  if (!bootSettled || agentOnboardingAlreadySeen()) return;
  if (isTourActive() || anyOpenDialog()) return;
  const panel = $('right-panel');
  if (!panel || panel.classList.contains('hidden')) return;
  const active = document.querySelector('.right-panel-tab.active');
  if (!active || active.dataset.rightTab !== 'agent-panel') return;
  openTour(AGENT_CHAT_TOUR_ID, { markSeen: true });
}

function hostEventDetail(event) {
  return event && event.detail && typeof event.detail === 'object' ? event.detail : {};
}

/** b-1389：一次性标记仍写入 tutorial_seen_versions（与版本键成对，只走 viewState 持久化）。 */
function agentSettingsPromptAlreadySeen() {
  const version = shell.uiVersionNumber || '';
  if (!version) return true;
  return tutorialSeenVersions().includes(`${AGENT_SETTINGS_PROMPT_KEY_PREFIX}${version}`);
}

function markAgentSettingsPromptSeen() {
  const version = shell.uiVersionNumber || '';
  if (!version) return;
  const key = `${AGENT_SETTINGS_PROMPT_KEY_PREFIX}${version}`;
  const seen = tutorialSeenVersions().slice();
  if (!seen.includes(key)) {
    seen.push(key);
    while (seen.length > TUTORIAL_SEEN_VERSION_LIMIT) seen.shift();
  }
  shell.uiState.tutorial_seen = true;
  shell.uiState.tutorial_seen_versions = seen;
  persistNow({ tutorial_seen: true, tutorial_seen_versions: seen });
}

/** b-1389：右栏 Agent 引导完成（非跳过）后弹一次「去设置页配置」对话框。
 *  确认后打开 Agent 面板设置并启动 agent-panel-settings 引导；重播不重复弹。 */
function openAgentSettingsPromptDialog() {
  if (!bootUiStateLoaded || agentSettingsPromptAlreadySeen()) return false;
  if (anyOpenDialog()) return false;
  markAgentSettingsPromptSeen();
  const dialog = document.createElement('dialog');
  dialog.className = 'dialog';
  dialog.setAttribute('aria-label', '去设置页配置');
  const title = document.createElement('h2');
  title.textContent = '去设置页配置';
  dialog.appendChild(title);
  const desc = document.createElement('p');
  desc.textContent = '右栏 Agent 引导已完成。可到「Agent 面板设置 → 安装与依赖」复制提示词让你的 agent 配置，也可以自己逐项配置；现在去设置页继续引导吗？';
  dialog.appendChild(desc);
  const row = document.createElement('div');
  row.className = 'row';
  const go = document.createElement('button');
  go.type = 'button';
  go.className = 'primary';
  go.textContent = '去设置页配置';
  const later = document.createElement('button');
  later.type = 'button';
  later.className = 'secondary';
  later.textContent = '稍后再说';
  row.appendChild(go);
  row.appendChild(later);
  dialog.appendChild(row);
  const closeDialog = () => {
    try {
      if (typeof dialog.close === 'function' && dialog.open) dialog.close();
    } catch (err) {
      /* ignore */
    }
    if (typeof dialog.remove === 'function') dialog.remove();
  };
  go.addEventListener('click', () => {
    closeDialog();
    settingsPanel.panel.pluginSettingsSelected = AGENT_SETTINGS_PANEL_ID;
    openSettings(`plugin:${AGENT_SETTINGS_PANEL_ID}`);
    openTour(AGENT_SETTINGS_TOUR_ID, { markSeen: false });
  });
  later.addEventListener('click', closeDialog);
  dialog.addEventListener('close', () => {
    if (typeof dialog.remove === 'function') dialog.remove();
  });
  dialog.addEventListener('click', (event) => {
    if (event && event.target === dialog) closeDialog();
  });
  document.body.appendChild(dialog);
  if (typeof dialog.showModal === 'function') {
    try {
      dialog.showModal();
    } catch (err) {
      /* 回退：保持非模态打开（DOM 桩 / 不支持 showModal 的环境） */
      if (typeof dialog.setAttribute === 'function') dialog.setAttribute('open', '');
    }
  } else if (typeof dialog.setAttribute === 'function') {
    dialog.setAttribute('open', '');
  }
  return true;
}

/** b-1320：插件「新手引导」按钮经 document 自定义事件请求宿主打开对应引导（不扩 plugin_api 导出面）。 */
function onHostTourEvent(event) {
  const detail = hostEventDetail(event);
  const tourId = String(detail.tour || detail.id || '');
  if (tourId === AGENT_CHAT_TOUR_ID || tourId === AGENT_SETTINGS_TOUR_ID) {
    openTour(tourId, { markSeen: false });
  }
}

function onHostSettingsPanelEvent(event) {
  const detail = hostEventDetail(event);
  const panelId = String(detail.panel || '');
  if (panelId !== AGENT_SETTINGS_PANEL_ID) return;
  settingsPanel.panel.pluginSettingsSelected = panelId;
  openSettings(`plugin:${panelId}`);
}

async function loadHealth() {
  try {
    const body = await app.api('/api/health');
    const version = body.data && body.data.calc_version;
    if (version) {
      shell.calcVersion = String(version);
      const el = $('status-calc');
      if (el) el.textContent = `calc_version ${version}`;
    }
  } catch (err) {
    /* 旧服务没有 calc_version 时状态栏显示破折号 */
  }
}

/* ---------------- 启动 ---------------- */
async function boot() {
  await loadHealth();
  try {
    await app.loadLabels();
  } catch (err) {
    app.handleError(err);
  }
  /* b-910：版本号文案走 messages（shell.l5575_0），必须在 loadLabels 之后渲染，
     否则 msg() 缺条目会显示原始 code。 */
  await loadUiVersion();
  /* b-1088：按壳层注册表渲染内置菜单 / 活动栏 / 布局按钮（此时术语表已载入）。 */
  renderShellChrome();
  /* b-1187：宿主通用 UI 观察者（输入 / 原生 dialog 开合 / 窗口焦点）。 */
  installUiHostObservers();
  uiHostObserversInstalled = true;
  /* b-1432：恢复正文文字选择后的选区浮动工具条与右键菜单（不写静态 id）。 */
  installTextSelectionActions({
    term: (code, fallback) => term(code, fallback),
    searchTermIndex: searchTermIndexForText,
    quoteToAgent: quoteSelectionToAgent,
  });
  /* b-667：窗口模式里导出靠 <a download>，WKWebView 存到系统下载文件夹；
     状态栏说明落点，避免用户以为没反应。 */
  const downloadHint = $('status-download');
  if (downloadHint) downloadHint.textContent = term('shell.download.hint', '存到下载文件夹');
  app.initBoardEditor();
  app.initDataViews();
  initReagentViews();
  settingsPanel.initSettings({
    onSaved: () => {
      updateStatus();
      syncMenuChecks();
    },
    /* b-1528：主题/外观切换由设置模块写入服务端后同步宿主 uiState，避免防抖持久化回写旧值。 */
    onUiStateSync: (patch) => {
      if (!patch) return;
      Object.assign(shell.uiState, patch);
      /* 按旧 uiState 排队的 300ms 防抖写盘可能携带旧 theme：丢弃并按已同步的新值重排，其它待写字段不丢。 */
      if (shell.saveTimer) {
        clearTimeout(shell.saveTimer);
        shell.saveTimer = null;
        persist({});
      }
    },
  });
  /* b-397：快捷键冷启动可用——命令注册表与用户覆盖必须在 __toxready 前就位。 */
  await settingsPanel.ensureLoaded();
  app.state.onDataChanged = async () => {
    app.state.reagentPlanExp = null;
    shell.overviewDetail = null;
    shell.designDetail = null;
    if (app.state.exp && app.state.plate) {
      shell.selectedNodeId = `${treePrefix(app.state.project || '')}exp:${app.state.exp}:plate:${app.state.plate}`;
      shell.selectedNode = {
        id: shell.selectedNodeId,
        kind: 'plate',
        expId: app.state.exp,
        plateId: app.state.plate,
      };
    } else if (app.state.exp) {
      shell.selectedNodeId = `${treePrefix(app.state.project || '')}exp:${app.state.exp}`;
      shell.selectedNode = {
        id: shell.selectedNodeId,
        kind: 'experiment',
        expId: app.state.exp,
      };
    }
    await refreshTree();
    markSaved();
    updateStatus();
    applyMenuContext();
    /* b-486：板顶部实验下拉 / 新建实验等改 state.exp 的路径都会走到这里；
       右栏停在运行记录时按新实验刷新（同实验的板切换由 key 去重跳过）。 */
    refreshRunsOnExperimentChange();
  };
  app.state.onDesignChanged = async () => {
    shell.designDetail = null;
    shell.overviewDetail = null;
    if (activeDescriptor() && activeDescriptor().designEditor) await renderDesign();
    await refreshTree();
    markSaved();
    updateStatus();
    applyMenuContext();
  };
  app.state.onRequestOpenProject = openOpenDialog;
  app.state.onRequestInitProject = openNewProjectDialog;
  app.state.onRequestView = (view) => activateView(view);
  app.state.onOpenRun = (run) => openRunTab(run);
  app.state.onExperimentChanged = () => refreshRunsOnExperimentChange();
  app.state.onRequestSettings = (tab) => openSettings(tab);
  app.state.onReportProblem = reportProblemFromUi;
  app.state.onProblem = (severity) => {
    if (severity === 'error') {
      togglePanel(false);
      setPanelTab('problems');
    }
    updateStatus();
  };
  app.state.onProblemAction = (code) => {
    if (code === 'E_PROJECT_NOT_FOUND' || code === 'E_PROJECT_EXISTS') openOpenDialog();
    else if (code === 'E_PROJECT_LOCKED') openOpenDialog();
    else if (code === 'E_EXP_NOT_FOUND' || code === 'E_EXP_EXISTS') app.openExperimentDialog();
    else if (code === 'E_PLATE_NOT_FOUND' || code === 'E_PLATE_EXISTS') app.openPlateDialog();
    else if (code === 'W_RULES_EMPTY') activateView('reference');
    else togglePanel(false);
  };
  app.state.onContextChanged = () => {
    updateStatus();
    applyMenuContext();
  };
  bindShellEvents();
  window.addEventListener('resize', () => {
    const tabs = $('settings-tabs');
    const current = tabs ? parseFloat(tabs.style.width) || shell.uiState.settings_nav_width || SETTINGS_NAV_DEFAULT_WIDTH : SETTINGS_NAV_DEFAULT_WIDTH;
    applySettingsNavWidth(current);
  });
  applyMenuContext();
  /* b-967：教程引擎只经宿主注入拿导航与「看过」写入，不 import shell 本身。
   * b-1272：步骤钩子临时展开默认收起的右栏 / 底部面板并在切步 / 关闭时恢复；
   * onMarkSeen 把当前版本追加进 tutorial_seen_versions（上限 10）并置兼容别名。 */
  let tourView = null;
  let tourReveal = null;
  let tourAgentPopover = '';
  let tourSelectionDemo = null;
  let tourStepTimers = [];
  const clearTourStepTimers = () => {
    tourStepTimers.forEach((timer) => clearTimeout(timer));
    tourStepTimers = [];
  };
  const clearTourSelectionDemo = () => {
    if (!tourSelectionDemo) return;
    tourSelectionDemo = null;
    try {
      const selection = window.getSelection ? window.getSelection() : null;
      if (selection && typeof selection.removeAllRanges === 'function') selection.removeAllRanges();
    } catch (err) {
      /* 清理选区失败不阻断切步 / 关闭 */
    }
  };
  /* b-1440：新手引导等步骤展示时程序化选中正文文字并回填名词索引搜索框。
   * 选区走 text_selection.mjs 的 selectTourDemoText（真实 Selection API/Range，
   * 触发 b-1432 浮动工具条）；回填复用 searchTermIndexForText。 */
  const startTourSelectionDemo = () => {
    const schedule = (fn, delay) => {
      const id = setTimeout(fn, delay);
      tourStepTimers.push(id);
    };
    let left = 40;
    const attempt = () => {
      if (tourSelectionDemo) return;
      const allowFallback = left <= 0;
      const text = selectTourDemoText({ allowFallback });
      if (!text) {
        if (left > 0) {
          left -= 1;
          schedule(attempt, 100);
        }
        return;
      }
      let range = null;
      try {
        const selection = window.getSelection();
        if (selection && selection.rangeCount) range = selection.getRangeAt(0).cloneRange();
      } catch (err) {
        range = null;
      }
      const demo = { text, range };
      tourSelectionDemo = demo;
      schedule(() => {
        if (tourSelectionDemo !== demo) return;
        const applied = searchTermIndexForText(text);
        if (applied && demo.range) {
          try {
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(demo.range);
          } catch (err) {
            /* 搜索框回填已生效；选区恢复失败不阻断演示 */
          }
        }
      }, TEXT_SELECTION_DEBOUNCE_MS + 60);
    };
    schedule(attempt, 60);
  };
  const runTourStepRetry = (attempt) => {
    let left = 40;
    const tick = () => {
      let done = false;
      try {
        done = attempt() === true;
      } catch (err) {
        done = false;
      }
      if (done || left <= 0) return;
      left -= 1;
      tourStepTimers.push(setTimeout(tick, 100));
    };
    tick();
  };
  const closeTourAgentPopover = () => {
    if (!tourAgentPopover) return;
    const name = tourAgentPopover;
    tourAgentPopover = '';
    const chip = document.querySelector(
      name === 'mode' ? '[data-ap-mode-chip]' : '[data-ap-action="toggle-model-pop"]',
    );
    const pop = document.querySelector(
      name === 'mode' ? '[data-ap-mode-popover]' : '[data-ap-model-popover]',
    );
    if (chip && pop && !pop.hidden) {
      try {
        chip.click();
      } catch (err) {
        /* 关闭弹层失败不阻断清理 */
      }
    }
  };
  const restoreTourReveal = () => {
    if (!tourReveal) return;
    const state = tourReveal;
    tourReveal = null;
    if (state.kind === 'right-panel') {
      if (state.previousTab) setRightPanelTab(state.previousTab, { silent: true });
      if (state.panelHidden) {
        const panel = $('right-panel');
        if (panel) panel.classList.add('hidden');
      }
    } else if (state.kind === 'bottom-panel') {
      const panel = $('panel');
      if (panel) {
        panel.classList.add('collapsed');
        panel.style.height = '';
      }
      const toggle = $('panel-toggle');
      if (toggle) {
        toggle.setAttribute('aria-expanded', 'false');
        toggle.setAttribute('aria-label', app.term('shell.l4317_0'));
      }
    }
    syncMenuChecks();
  };
  const prepareTourRightPanel = (tabId) => {
    const panel = $('right-panel');
    if (!panel) return;
    const panelHidden = panel.classList.contains('hidden');
    const active = document.querySelector('.right-panel-tab.active');
    const currentTab = active ? String(active.dataset.rightTab || '') : '';
    const needTab = Boolean(tabId) && currentTab !== tabId;
    if (!panelHidden && !needTab) return;
    if (!tourReveal) {
      tourReveal = {
        kind: 'right-panel',
        panelHidden,
        previousTab: needTab ? currentTab : '',
      };
    }
    if (panelHidden) {
      panel.classList.remove('hidden');
      syncMenuChecks();
    }
    if (needTab) setRightPanelTab(tabId, { silent: true });
  };
  const showTourPluginSettings = (panelId) => {
    if (!panelId) return;
    const tabId = `plugin:${panelId}`;
    settingsPanel.panel.pluginSettingsSelected = panelId;
    settingsPanel.panel.tab = tabId;
    if (shell.activeView !== 'settings') {
      activateView('settings');
    } else if (typeof settingsPanel.render === 'function') {
      settingsPanel.render();
    }
  };
  configureTour({
    activateView: (view) => {
      tourView = view;
      const currentTab = shell.tabs.find((item) => item.id === shell.activeTabId);
      /* b-1048：带 key 的标签（run / analysis-result）已是目标视图时不重新激活——
         openTab 找不到同 key 标签会替换当前标签；无 key 视图仍走 activateView，
         以便 onShow 刷新（如回收站教程需要重载回收站表）。 */
      if (
        shell.activeView === view
        && currentTab
        && currentTab.view === view
        && currentTab.key
      ) return;
      activateView(view);
    },
    /* b-976：教程可要求先打开某个项目；b-998 增加 '@sample'（随包示例）。
     * b-1008：流程教程同时给出示例实验，打开后切过去——applyProject 会清空
     * state.exp 并由 loadExperiments 选列表第一条，不切就全落在急性示例上。 */
    openProject: async (path, sample) => {
      const raw = String(path || '');
      const target = raw === '@sample' ? await sampleProjectRoot() : raw;
      if (!target) return false;
      const opened = await openProjectFlow(target);
      if (opened && sample && (app.state.exps || []).some((exp) => exp.exp_id === sample)) {
        selectExperiment(sample);
      }
      /* 打开项目会顺带恢复上次视图，把教程自己的视图盖掉；这里补一次。 */
      if (opened && tourView) activateView(tourView);
      return opened;
    },
    /* b-1272：步骤级布局准备——仅当目标区域默认收起时临时展开，不写 ui-state；
     * 切步 / 关闭时由 cleanupStep 恢复。b-1320：支持 rightTab 切右栏页签、设置页
     * 插件面板 / 子页签切换、agentPopover 临时打开模型或权限弹层（缺元素时定时重试）。 */
    prepareStep: (step) => {
      clearTourStepTimers();
      const wantRight = Boolean(step && (step.reveal === 'right-panel' || step.rightTab));
      const wantBottom = Boolean(step && step.reveal === 'bottom-panel');
      if (tourReveal) {
        if (tourReveal.kind === 'right-panel' && !wantRight) restoreTourReveal();
        else if (tourReveal.kind === 'bottom-panel' && !wantBottom) restoreTourReveal();
      }
      if (!step) return;
      if (wantRight) {
        prepareTourRightPanel(String(step.rightTab || ''));
      } else if (step.reveal === 'right-panel') {
        const panel = $('right-panel');
        if (panel && panel.classList.contains('hidden')) {
          panel.classList.remove('hidden');
          tourReveal = { kind: 'right-panel', panelHidden: true, previousTab: '' };
          syncMenuChecks();
        }
      }
      if (step.reveal === 'bottom-panel' && !(tourReveal && tourReveal.kind === 'bottom-panel')) {
        const panel = $('panel');
        if (panel && panel.classList.contains('collapsed')) {
          panel.classList.remove('collapsed');
          panel.style.height = `${shell.uiState.panel_height || 220}px`;
          tourReveal = { kind: 'bottom-panel' };
          const toggle = $('panel-toggle');
          if (toggle) {
            toggle.setAttribute('aria-expanded', 'true');
            toggle.setAttribute('aria-label', app.term('shell.l4317_1'));
          }
          syncMenuChecks();
        }
      }
      /* b-1440：文字选中演示步骤——程序化选中正文并回填名词索引搜索框。 */
      if (step.selectTextDemo) startTourSelectionDemo();
      if (step.settingsPanel) showTourPluginSettings(String(step.settingsPanel));
      if (step.settingsSubTab) {
        const subTab = String(step.settingsSubTab);
        /* b-1519：provider 子步骤（claude/codex/dsh/hermes）的切换按钮位于默认 hidden 的
         * 「提供商」顶层页内——按钮可能已带 active（activeProvider 默认 claude）但所在顶层
         * pane 仍 hidden；必须按目标 pane 的实际 hidden 状态先切到 providers 顶层页，
         * 再切对应 provider，而不是只看按钮 active 类。 */
        runTourStepRetry(() => {
          const root = document.querySelector('.agent-panel-settings');
          if (!root) return false;
          let providerBtn = root.querySelector(`[data-ap-provider-tab="${subTab}"]`);
          if (providerBtn) {
            const topPane = root.querySelector('[data-ap-settings-pane="providers"]');
            const topBtn = root.querySelector('.agent-panel-tab[data-ap-settings-tab="providers"]');
            if (topPane && topPane.hidden) {
              if (!topBtn) return false;
              topBtn.click();
              providerBtn = root.querySelector(`[data-ap-provider-tab="${subTab}"]`);
              if (!providerBtn) return false;
            }
            const providerPane = root.querySelector(`[data-ap-provider-pane="${subTab}"]`);
            if ((providerPane && providerPane.hidden) || !providerBtn.classList.contains('active')) {
              providerBtn.click();
              providerBtn = root.querySelector(`[data-ap-provider-tab="${subTab}"]`);
              if (!providerBtn) return false;
            }
            const shownTop = root.querySelector('[data-ap-settings-pane="providers"]');
            const shownPane = root.querySelector(`[data-ap-provider-pane="${subTab}"]`);
            return !(shownTop && shownTop.hidden)
              && !(shownPane && shownPane.hidden)
              && providerBtn.classList.contains('active');
          }
          const btn = root.querySelector(`.agent-panel-tab[data-ap-settings-tab="${subTab}"]`);
          if (!btn) return false;
          if (btn.classList.contains('active')) return true;
          btn.click();
          return true;
        });
      }
      if (step.agentPopover) {
        const name = String(step.agentPopover);
        if (name !== tourAgentPopover) closeTourAgentPopover();
        tourAgentPopover = name;
        runTourStepRetry(() => {
          const chip = document.querySelector(
            name === 'mode' ? '[data-ap-mode-chip]' : '[data-ap-action="toggle-model-pop"]',
          );
          const pop = document.querySelector(
            name === 'mode' ? '[data-ap-mode-popover]' : '[data-ap-model-popover]',
          );
          if (!chip || !pop) return false;
          if (pop.hidden) {
            try {
              chip.click();
            } catch (err) {
              return false;
            }
          }
          return !pop.hidden;
        });
      } else {
        closeTourAgentPopover();
      }
    },
    cleanupStep: () => {
      clearTourStepTimers();
      clearTourSelectionDemo();
      closeTourAgentPopover();
      restoreTourReveal();
    },
    /* b-1297：第 8 步按当前激活视图选变体——欢迎页按钮可见时走 welcome 文案与锚点，
     * 其余（有项目主工作台 / 板编辑器等）走 workspace 文案，只聚光文件菜单。 */
    stepVariant: (step) => {
      if (!step || !step.variants) return '';
      return shell.activeView === 'welcome' ? 'welcome' : 'workspace';
    },
    onMarkSeen: (tourId) => {
      shell.uiState.tutorial_seen = true;
      const seen = tutorialSeenVersions().slice();
      const version = shell.uiVersionNumber || '';
      const key = version
        ? (tourId === AGENT_CHAT_TOUR_ID ? `${AGENT_ONBOARDING_KEY_PREFIX}${version}` : version)
        : '';
      if (key && !seen.includes(key)) {
        seen.push(key);
        while (seen.length > TUTORIAL_SEEN_VERSION_LIMIT) seen.shift();
      }
      shell.uiState.tutorial_seen_versions = seen;
      persistNow({ tutorial_seen: true, tutorial_seen_versions: seen });
      maybeAutoShowAgentOnboarding();
    },
    /* b-1389：只对右栏 Agent 引导完成（非跳过）触发；跳过 / Esc 不回调。 */
    onComplete: (tourId) => {
      if (tourId !== AGENT_CHAT_TOUR_ID) return;
      openAgentSettingsPromptDialog();
    },
  });
  document.addEventListener(HOST_EVENT_OPEN_TOUR, onHostTourEvent);
  document.addEventListener(HOST_EVENT_OPEN_SETTINGS_PANEL, onHostSettingsPanelEvent);

  try {
    const body = await app.api('/api/ui-state');
    shell.uiState = { ...DEFAULT_UI_STATE, ...body.data };
    bootUiStateLoaded = true;
  } catch (err) {
    shell.uiState = { ...DEFAULT_UI_STATE };
    bootUiStateLoaded = false;
  }
  /* b-1493：外观与主题属性以 ui-state 为准（服务端已首屏注入，这里兜底同步）。 */
  if (['system', 'light', 'dark'].includes(shell.uiState.appearance)) {
    document.documentElement.dataset.appearance = shell.uiState.appearance;
  }
  /* b-1573：字号倍率以 ui-state 为准（服务端已首屏注入，这里兜底同步并归一非法值）。 */
  shell.uiState.font_scale = applyFontScaleToDocument(shell.uiState.font_scale);
  /* b-1493：主题列表只在启动时拉一次，设置 → 通用渲染时同步读取（渲染不触发请求）。 */
  try {
    const themeBody = await app.api('/api/themes');
    app.state.themes = themeBody.data || null;
  } catch (err) {
    app.state.themes = null;
  }
  if (shell.uiState.panel_height) {
    $('panel').classList.remove('collapsed');
    $('panel').style.height = `${shell.uiState.panel_height}px`;
    $('panel-toggle').setAttribute('aria-expanded', 'true');
    $('panel-toggle').setAttribute('aria-label', app.term('shell.l5683_0'));
  }
  applyExplorerWidth(shell.uiState.sidebar_width || EXPLORER_DEFAULT_WIDTH);
  applySettingsNavWidth(shell.uiState.settings_nav_width || SETTINGS_NAV_DEFAULT_WIDTH);
  /* b-481：右侧栏开合 / 宽度 / 页签与左栏收起态按 ui-state 恢复。 */
  applyRightPanelWidth(shell.uiState.right_panel_width || 320);
  /* b-536：运行期插件前端（注册 slot / 右栏页签 / 命令）。放在 syncRightPanelTabs /
   * mountSlotHosts 之前：插件注册在首轮挂载时就位；失败已由加载器隔离。 */
  await loadPluginFrontends();
  /* b-603（2c）：有未决实现冲突时弹窗让用户选；等它落定再继续，便于门控避开
   * 原生 dialog（b-1272：冲突弹窗在 top layer，会压住自绘导览遮罩）。 */
  try {
    await app.openRegistryConflicts();
  } catch (err) {
    /* 冲突弹窗失败不阻断启动 */
  }
  /* b-526：右栏页签按注册表现算（运行期注册的新页签也补齐），再挂载插件 slot。 */
  syncRightPanelTabs();
  mountSlotHosts();
  setRightPanelTab(shell.uiState.right_panel_tab || 'terms', { silent: true });
  if (shell.uiState.right_panel_open) {
    $('right-panel').classList.remove('hidden');
    const rightButton = document.querySelector('[data-activity="right-panel"]');
    if (rightButton) rightButton.classList.add('active');
    /* b-482：活动栏同一时刻只有一个高亮；右栏恢复为活动项时清掉 explorer 的初始高亮。 */
    document.querySelector('[data-activity="explorer"]').classList.remove('active');
  }
  if (shell.uiState.explorer_collapsed) {
    $('explorer').classList.add('hidden');
    document.querySelector('[data-activity="explorer"]').classList.remove('active');
  }
  syncMenuChecks();
  shell.expanded = new Set(Object.keys(shell.uiState.tree_expanded || {}));
  setPanelTab('problems');
  refreshRunsList();

  let bootSettings = null;
  try {
    const body = await app.api('/api/settings');
    bootSettings = body.data.settings;
  } catch (err) {
    bootSettings = null;
  }

  const params = new URLSearchParams(window.location.search);
  const requested = params.get('project');
  let opened = false;
  if (requested) {
    opened = await openProjectFlow(requested);
  } else {
    try {
      const current = await app.api('/api/project');
      if (current.data && current.data.root) {
        await applyProject(current.data);
        opened = true;
      }
    } catch (err) {
      opened = false;
    }
    if (!opened) {
      if (bootSettings && bootSettings.general.reopen_last_project === false) {
        const fallback = bootSettings.general.default_project;
        if (fallback) opened = await openProjectFlow(fallback);
      } else {
        let recent = [];
        try {
          const body = await app.api('/api/recent');
          recent = body.data || [];
        } catch (err) {
          recent = [];
        }
        const first = recent.find((item) => item.exists);
        if (first) opened = await openProjectFlow(first.path);
      }
    }
  }
  if (!opened) {
    await showWelcome();
  }
  /* b-1272：按机器已读版本自动播一次新手指引——移出 if (!opened)，自动恢复项目的
   * 老用户升级后也会看到；同版本不重弹、老用户只有旧 tutorial_seen 视为未读、
   * 读不到版本 / ui-state 时 fail-safe 不弹。复看入口传 markSeen:false 不写。 */
  bootSettled = true;
  maybeAutoShowOnboarding();
  maybeAutoShowAgentOnboarding();
  /* b-670：设置页签角标（启动检查在服务端延迟几秒跑，这里补拉一次状态）。 */
  settingsPanel.loadUpdateBadge();
  /* b-1611：连接宿主 /api/ui/events，接收 CLI `toxlib ui open` 的 open-tab 指令。 */
  startWorkbenchOpenBridge();
  window.__toxready = true;
}

/* 测试专用入口（b-536）：b-531 Q6 实测这些符号零生产消费者，本阶段从导出面收窄成
 * 模块内部函数；node 检查脚本（command_registry_check / view_registry_check）仍需
 * 真断言它们的行为，所以设置 __TOXLIB_NO_BOOT__ 时挂到 globalThis。生产不设该标志，
 * 全局不出现这组入口。plugin_api.mjs 也不导出它们。 */
if (globalThis.__TOXLIB_NO_BOOT__) {
  globalThis.__TOXLIB_TEST_HOOKS__ = Object.freeze({
    runAction,
    runCommand,
    handleNodeActivate,
    renderRightTerms,
    updateStatusCenter,
    showContextMenu,
    closeContextMenu,
    renderShellChrome,
  });
}

/* 浏览器里启动；node 侧测试用 __TOXLIB_NO_BOOT__ 跳过（只导入函数做行为断言）。 */
if (typeof window !== 'undefined' && typeof document !== 'undefined' && !globalThis.__TOXLIB_NO_BOOT__) {
  boot();
}
