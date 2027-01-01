/* agent-panel 设置面板（1.6.0 / b-1244 + b-1278 Claudian 对齐 + CC Switch 风格安装页）。
 *
 * 注册在 设置 → 插件 →「Agent 面板设置」（id 'agent-panel.settings'），遵循
 * registerSettingsPanel 的 mounted(el, ctx) / cleanup(ctx) 生命周期。
 * 内部页签：通用 / 提供商 / 安装与依赖（b-1516；「提供商」页内切换 Claude / Codex / dsh / Hermes；纯 DOM 切换，
 * 不重渲染，不丢用户未保存输入；修改时显示「有未保存修改」）。模块加载与 render/mounted 首行调用 ensureStyle()
 * 加载 plugins/agent-panel/web/style.css。
 *
 * 保存只走同源 E1 路由：POST settings；来源 GET sources；模型发现 GET models；检查更新
 * GET updates；官网入口 POST open-external（只传目标 id）；安装
 * POST install/plan → 确认框（取消按钮优先聚焦）→ POST install/start →
 * install/events SSE + install/job 轮询 → POST install/cancel。
 * 全部升级：对可升级目标按 node→npm→dsh→claude→codex 预生成计划，一次合并确认框核对后
 * 串行 plan→confirm→start，失败 / blocked / 计划过期 / 忙即停止并保留未执行项。
 * 所有动态内容用 textContent / DOM 构建写入，不使用 innerHTML；不自管凭据/不展示凭据 UI。
 */

import {
  AGENT_SETTINGS_TOUR_ID,
  BASE,
  CC_SWITCH_ROW,
  CODEX_REASONING_SUMMARIES,
  CODEX_RESPONSE_STYLES,
  CODEX_RESPONSE_VERBOSITIES,
  CODEX_SAFE_MODES,
  EFFORT_OPTIONS,
  ENV_PREFIXES,
  ENV_SNIPPET_SCOPES,
  INSTALL_ROW_TARGETS,
  PERMISSION_MODES,
  PLUGIN_ID,
  PROVIDERS,
  PROVIDER_LABELS,
  PROVIDER_MODEL_NAMES,
  SENSITIVE_ENV_HINTS,
  SETTINGS_PANEL_ID,
  SETTINGS_PANEL_TITLE,
  buildGeneralSettingsPatch,
  buildModelSettingsPatch,
  buildProviderSettingsPatch,
  buildSnippetPatch,
  defaultPermissionFor,
  errorInfo,
  escapeHtml,
  formatAliases,
  formatEnvText,
  formatError,
  formatModelsText,
  formatPresetPluginsYaml,
  makeSnippetId,
  mergeEnvText,
  modelDefaultIdFor,
  modelUnavailableFor,
  parseAliasesText,
  parseEnvText,
  parseModelsText,
  parsePresetPluginsYaml,
  providerSettingsOf,
  requestHostTour,
  validateCliPathText,
} from './shared.mjs';
import {
  batchPlanTargets,
  describeBatch,
  describeBatchOutcome,
  describeJob,
  describePlan,
  describeSources,
  describeUpdates,
  errorGuidance,
  formatPlanValidity,
  installRowGroups,
  isPlanExpired,
  isTerminalPhase,
  planTtlSeconds,
  sourceLabelText,
  targetLabel,
} from './install.mjs';
import { agentIcon } from './icons.mjs';
import { ensureStyle } from './tab.mjs';

export { SETTINGS_PANEL_ID, SETTINGS_PANEL_TITLE };

const JSON_HEADERS = { 'Content-Type': 'application/json' };
/* b-1516：Claudian 式层级——顶层只留 通用 | 提供商 | 安装与依赖；provider 在「提供商」页内切换。 */
const TABS = ['general', 'providers', 'install'];
const TAB_LABELS = {
  general: '通用',
  providers: '提供商',
  install: '安装与依赖',
};
/* b-1320：引导锚点（每个名字在源文件里只定义一次）。provider 锚点挂在「提供商」页内的切换按钮上，
 * 切换按钮同时保留 data-ap-settings-tab=<provider> 兼容宿主 tour prepareStep 选择器。 */
const PROVIDER_TOUR_ANCHORS = {
  claude: 'tour-agent-settings-tab-claude',
  codex: 'tour-agent-settings-tab-codex',
  dsh: 'tour-agent-settings-tab-dsh',
  hermes: 'tour-agent-settings-tab-hermes',
};
const TAB_TOUR_ANCHORS = {
  install: 'tour-agent-settings-tab-install',
};
/* b-1516：provider 切换器短名（标签只用简短名，不带括号说明）。 */
const PROVIDER_TAB_LABELS = {
  claude: 'Claude',
  codex: 'Codex',
  dsh: 'dsh',
  hermes: 'Hermes',
};
/* b-1516：单色 currentColor 极简图标（icons.mjs 内 lucide 几何）；不引入品牌彩色 / hex。 */
const PROVIDER_ICONS = {
  claude: 'sparkles',
  codex: 'terminal',
  dsh: 'bot',
  hermes: 'orbit',
};
const SCOPE_LABELS = {
  shared: '共享（所有 provider）',
  claude: 'Claude',
  codex: 'Codex',
  dsh: 'dsh',
  hermes: 'Hermes',
};

function newDiscoveryState() {
  return { status: 'idle', error: null, errorText: '', discoveredAt: 0, cached: false, count: 0, source: '' };
}

function newModelDraft() {
  return { claude: null, codex: null, dsh: null, hermes: null };
}

function newDiscoveryMap() {
  return { claude: newDiscoveryState(), codex: newDiscoveryState(), dsh: newDiscoveryState(), hermes: newDiscoveryState() };
}

const settingsUi = {
  state: null,
  stateError: '',
  notice: '',
  noticeError: false,
  activeTab: 'general',
  activeProvider: 'claude',
  providerPicked: false,
  dirty: false,
  abort: null,
  loadSeq: 0,
  sources: { node: null, npm: null },
  plan: null,
  guidancePlan: null,
  job: null,
  jobId: '',
  installSse: null,
  installPollTimer: null,
  planTimer: null,
  jobWaiters: {},
  updates: null,
  updatesError: '',
  updatesLoading: false,
  updatesAutoChecked: false,
  batch: null,
  installBusy: false,
  confirmEl: null,
  promptDialogEl: null,
  confirmError: '',
  lastPlanRequest: null,
  expiredPlan: null,
  dragModel: null,
  modelDraft: newModelDraft(),
  discovery: newDiscoveryMap(),
  snippets: [],
  snippetEditing: null,
};

function stopPlanTimer() {
  if (settingsUi.planTimer !== null) {
    try {
      clearInterval(settingsUi.planTimer);
    } catch (_) {
      /* ignore */
    }
    settingsUi.planTimer = null;
  }
}

function closeInstallWatch() {
  if (settingsUi.installSse) {
    try {
      settingsUi.installSse.close();
    } catch (_) {
      /* ignore */
    }
    settingsUi.installSse = null;
  }
  if (settingsUi.installPollTimer !== null) {
    clearInterval(settingsUi.installPollTimer);
    settingsUi.installPollTimer = null;
  }
}

function closeConfirmDialogNode(node) {
  if (!node) return;
  const wasOpen = Boolean(node.open);
  if (wasOpen && typeof node.close === 'function') {
    try {
      node.close();
    } catch (_) {
      /* ignore */
    }
  }
  if (typeof node.removeAttribute === 'function') node.removeAttribute('open');
  try {
    node.open = false;
  } catch (_) {
    /* ignore */
  }
}

function openConfirmDialogNode(node) {
  if (!node) return;
  if (node.open) return;
  if (typeof node.showModal === 'function') {
    try {
      node.showModal();
      return;
    } catch (_) {
      /* 回退到 open 属性（不支持模态的环境 / DOM 桩） */
    }
  }
  if (typeof node.setAttribute === 'function') node.setAttribute('open', '');
  try {
    node.open = true;
  } catch (_) {
    /* ignore */
  }
}

export function releaseSettingsUi() {
  stopPlanTimer();
  if (settingsUi.abort) {
    try {
      settingsUi.abort.abort();
    } catch (_) {
      /* ignore */
    }
    settingsUi.abort = null;
  }
  closeInstallWatch();
  settingsUi.loadSeq += 1;
  settingsUi.plan = null;
  settingsUi.guidancePlan = null;
  settingsUi.batch = null;
  settingsUi.installBusy = false;
  settingsUi.confirmError = '';
  settingsUi.lastPlanRequest = null;
  settingsUi.expiredPlan = null;
  settingsUi.dragModel = null;
  settingsUi.modelDraft = newModelDraft();
  settingsUi.discovery = newDiscoveryMap();
  const confirmEl = settingsUi.confirmEl;
  settingsUi.confirmEl = null;
  closeConfirmDialogNode(confirmEl);
  const promptDialogEl = settingsUi.promptDialogEl;
  settingsUi.promptDialogEl = null;
  if (promptDialogEl) {
    clearNode(promptDialogEl);
    closeConfirmDialogNode(promptDialogEl);
  }
  settingsUi.job = null;
  settingsUi.jobId = '';
  settingsUi.jobWaiters = {};
  settingsUi.updatesLoading = false;
  settingsUi.updatesAutoChecked = false;
  settingsUi.snippetEditing = null;
  settingsUi.activeProvider = 'claude';
  settingsUi.providerPicked = false;
}

/* ---------------- 静态 HTML（仅常量 / 转义拼接） ---------------- */

function toggleRowHtml(field, checked, title, desc, extraAttr = '') {
  return `<label class="agent-panel-toggle-row"${extraAttr}>
    <input type="checkbox" class="agent-panel-toggle-input" data-ap-field="${escapeHtml(field)}"${checked ? ' checked' : ''}>
    <span class="agent-panel-toggle-text">
      <span class="agent-panel-toggle-title">${escapeHtml(title)}</span>
      <span class="agent-panel-meta">${escapeHtml(desc)}</span>
    </span>
  </label>`;
}

function providerPaneHtml(provider) {
  const label = escapeHtml(PROVIDER_LABELS[provider]);
  /* b-1320：引导锚点只挂在 Claude 面板的具名元素上，避免同一模板三份渲染出重复 data-tour。 */
  const claudeTour = (name) => (provider === 'claude' ? ` data-tour="${name}"` : '');
  const permOptions = (PERMISSION_MODES[provider] || [])
    .map((item) => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`)
    .join('');
  let extras = '';
  if (provider === 'claude') {
    extras = `
      <div class="agent-panel-section">
        <div class="agent-panel-section-title">响应与交互</div>
        ${toggleRowHtml('promptSuggestions', false, '启用提示建议', '向 Claude CLI 传入 promptSuggestionEnabled（--settings）；字段 promptSuggestions。')}
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">输出风格</span>
          <span class="agent-panel-field-desc">覆盖 Claude Code 的 outputStyle（--settings）；留空继承默认。</span>
          <select class="agent-panel-input" data-ap-field="outputStyle"></select>
        </label>
        <div class="agent-panel-meta">已发现的输出风格（discoveredOutputStyles）：<span data-ap-output-styles></span></div>
      </div>
      <div class="agent-panel-section">
        <div class="agent-panel-section-title">配置与实验性</div>
        ${toggleRowHtml('loadUserSettings', true, '加载用户设置', '开启 → --setting-sources user,project,local；关闭 → project,local。字段 loadUserSettings。')}
        ${toggleRowHtml('enableChrome', false, '启用 Chrome 集成（实验性）', '向 Claude CLI 传入 --chrome。字段 enableChrome。')}
      </div>`;
  }
  if (provider === 'codex') {
    const safeOptions = CODEX_SAFE_MODES
      .map((item) => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`)
      .join('');
    const styleOptions = CODEX_RESPONSE_STYLES
      .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`)
      .join('');
    const verbosityOptions = CODEX_RESPONSE_VERBOSITIES
      .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`)
      .join('');
    const summaryOptions = CODEX_REASONING_SUMMARIES
      .map((value) => `<option value="${escapeHtml(value)}">${escapeHtml(value)}</option>`)
      .join('');
    extras = `
      <div class="agent-panel-section">
        <div class="agent-panel-section-title">Codex 专属</div>
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">沙箱模式</span>
          <span class="agent-panel-field-desc">按 Claudian 仅支持 workspace-write / read-only（safeMode）。</span>
          <select class="agent-panel-input" data-ap-field="safeMode">${safeOptions}</select>
        </label>
        ${toggleRowHtml('enableUltraEffort', false, '允许 ultra 推理强度', '开启后 Codex 模型可选 ultra（enableUltraEffort）。')}
        <div class="agent-panel-field-grid">
          <label class="agent-panel-field">
            <span class="agent-panel-field-title">回复风格</span>
            <span class="agent-panel-field-desc">responseStyle（pragmatic / friendly / none）</span>
            <select class="agent-panel-input" data-ap-field="responseStyle">${styleOptions}</select>
          </label>
          <label class="agent-panel-field">
            <span class="agent-panel-field-title">回复详细程度</span>
            <span class="agent-panel-field-desc">responseVerbosity（default / low / medium / high）</span>
            <select class="agent-panel-input" data-ap-field="responseVerbosity">${verbosityOptions}</select>
          </label>
          <label class="agent-panel-field">
            <span class="agent-panel-field-title">推理摘要</span>
            <span class="agent-panel-field-desc">reasoningSummary（auto / concise / detailed / none）</span>
            <select class="agent-panel-input" data-ap-field="reasoningSummary">${summaryOptions}</select>
          </label>
        </div>
      </div>`;
  }
  if (provider === 'dsh') {
    extras = `
      <div class="agent-panel-section">
        <div class="agent-panel-section-title">dsh 专属</div>
        ${toggleRowHtml('codeMode', false, '代码模式', '开启 → both，关闭 → native（字段 codeMode）。')}
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">预设插件</span>
          <span class="agent-panel-field-desc">YAML 插件行列表：每行需 id 与 name；旧版 - 插件id 简写仍兼容；不能覆盖内置行 / 内置包（presetPlugins）。</span>
          <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="presetPlugins" rows="4" placeholder="- id: tool-todo&#10;  name: '@deepseek-ai/dsh-tool-todo'&#10;  config:&#10;    allowParallelInProgress: true"></textarea>
        </label>
        <div class="agent-panel-meta" data-ap-preset-preview></div>
      </div>`;
  }
  if (provider === 'hermes') {
    extras = `
      <div class="agent-panel-section" data-ap-hermes-notes>
        <div class="agent-panel-section-title">Hermes ACP 说明（必读）</div>
        <div class="agent-panel-meta">协议：ACP over stdio（hermes-acp / hermes acp），CLI 路径见上方探测卡片，可用环境变量 HERMES_HOME 指定安装根；环境变量仅允许 HERMES_ 前缀。</div>
        <div class="agent-panel-meta">权限：ACP 三模式 default（逐次审批）/ accept_edits（自动接受工作区编辑）/ dont_ask（本会话不再询问编辑）；yolo 经子进程环境 HERMES_YOLO_MODE=1 生效（运行中不可切换，需新建会话）。</div>
        <div class="agent-panel-meta">模型：来自 session/new 的 models（可点「发现模型」）；运行中切换走 ACP set_session_model，仅会话空闲时可用。</div>
        <div class="agent-panel-meta">推理强度（effort）：Hermes ACP 无该切口，本页隐藏且不发送 effort。</div>
        <div class="agent-panel-meta">上下文 / 压缩 / 分叉：usage_update 驱动上下文环；手动压缩经 /compress（仅空闲）；整会话分叉经 session/fork（需 initialize 声明 fork 能力）。</div>
        <div class="agent-panel-meta">附件：支持图片（png / jpg / jpeg）与文本（txt / md / csv）；pdf / xlsx 明确返回 E_ATTACHMENT_UNSUPPORTED。</div>
      </div>`;
  }
  const iconName = PROVIDER_ICONS[provider] || 'settings';
  const providerTabLabel = escapeHtml(PROVIDER_TAB_LABELS[provider] || label);
  const providerHeadName = escapeHtml(PROVIDER_MODEL_NAMES[provider] || PROVIDER_LABELS[provider] || provider);
  return `<div class="agent-panel-provider-pane" data-ap-provider-pane="${escapeHtml(provider)}" data-ap-provider="${escapeHtml(provider)}" role="tabpanel" hidden>
    <section class="agent-panel-card agent-panel-cli-card agent-panel-provider-head">
      <div class="agent-panel-provider-head-row">
        <span class="agent-panel-provider-icon" aria-hidden="true">${agentIcon(iconName, 20)}</span>
        <span class="agent-panel-provider-name">${providerHeadName}</span>
        <span class="agent-panel-cli-dot" data-ap-cli-dot data-state="checking" aria-hidden="true"></span>
        <span class="agent-panel-cli-version" data-ap-cli-version></span>
        <span class="agent-panel-badge" data-ap-cli-source-badge data-mode="auto">自动</span>
        <span class="agent-panel-meta" data-ap-cli-status>检测中…</span>
      </div>
      <span class="agent-panel-provider-head-toggle">${toggleRowHtml('enabled', true, '启用该 provider', '关闭后 Agent 页签不显示该 provider；安装页「显示」开关同步（enabled）。', claudeTour('tour-agent-claude-enabled'))}</span>
      <details class="agent-panel-cli-details" data-ap-cli-details${claudeTour('tour-agent-claude-cli')}>
        <summary class="agent-panel-cli-summary">CLI 路径与检测详情（${providerTabLabel}）</summary>
        <div class="agent-panel-cli-body">
          <div class="agent-panel-meta">检测路径：<span data-ap-cli-path>尚未探测</span></div>
          <label class="agent-panel-field">
            <span class="agent-panel-field-title">CLI 路径（留空 = 自动检测）</span>
            <span class="agent-panel-field-desc">本机自定义可执行文件绝对路径；留空时按 PATH、常见安装目录与 Windows 注册表自动检测。</span>
            <input class="agent-panel-input" type="text" data-ap-field="cliPath" autocomplete="off" placeholder="留空 = 自动检测；或填自定义可执行文件绝对路径">
          </label>
          <div class="agent-panel-row">
            <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="clear-cli-path" data-provider="${escapeHtml(provider)}"${claudeTour('tour-agent-claude-clear-cli-path')}>清空并恢复自动检测</button>
            <span class="agent-panel-meta">保存时校验绝对路径与非法字符；自定义路径不会自动清空。</span>
          </div>
          <div class="agent-panel-warn agent-panel-cli-candidate-warning" data-ap-cli-candidate-warning hidden></div>
          <div class="agent-panel-error" data-ap-cli-error role="alert" hidden></div>
          ${provider === 'dsh' ? '<div class="agent-panel-meta" data-ap-cli-desktop></div>' : ''}
        </div>
      </details>
      <div class="agent-panel-field-row">
        <label class="agent-panel-field agent-panel-field-inline">
          <span class="agent-panel-field-title">安装方式</span>
          <span class="agent-panel-field-desc">安装 / 升级时使用的形态（installationMethod）。</span>
          <select class="agent-panel-input" data-ap-field="installationMethod">
            <option value="native-windows">Native Windows（暂不支持 WSL）</option>
          </select>
        </label>
      </div>
    </section>
    <div class="agent-panel-warn agent-panel-model-warning" data-ap-model-warning role="alert" hidden></div>
    <section class="agent-panel-card agent-panel-models-card"${claudeTour('tour-agent-claude-models')}>
      <div class="agent-panel-card-head">
        <div>
          <h4 class="agent-panel-title">可见模型</h4>
          <div class="agent-panel-card-desc">选择出现在 Agent 页签模型选择器中的模型；拖动 ⋮⋮ 或聚焦把手后按 ↑ / ↓ 调整顺序。模型选择、排序、别名、移除与全部清除会立即保存。</div>
        </div>
        <button type="button" class="agent-panel-btn" data-ap-action="discover-models" data-provider="${escapeHtml(provider)}"${claudeTour('tour-agent-claude-discover')}>发现模型</button>
      </div>
      <div class="agent-panel-model-discovery" data-ap-model-discovery-status role="status" aria-live="polite"></div>
      <div class="agent-panel-meta agent-panel-model-summary" data-ap-model-summary></div>
      <div class="agent-panel-row agent-panel-row-between agent-panel-selected-head">
        <span class="agent-panel-section-title" data-ap-selected-title>已选模型（0）</span>
        <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-model-clear-all${claudeTour('tour-agent-claude-clear-models')}>全部清除</button>
      </div>
      <div class="agent-panel-model-list" data-ap-visible-models></div>
      <details class="agent-panel-model-catalog" data-ap-model-catalog-details>
        <summary data-ap-model-catalog-summary>浏览模型</summary>
        <div class="agent-panel-row agent-panel-catalog-tools">
          <input class="agent-panel-input agent-panel-catalog-search" type="search" data-ap-model-search placeholder="按模型名、provider 或 ID 搜索…" autocomplete="off">
          <select class="agent-panel-input agent-panel-input-small" data-ap-model-provider-filter aria-label="按 provider 筛选">
            <option value="">全部 provider</option>
          </select>
          <button type="button" class="agent-panel-btn agent-panel-btn-small" data-ap-action="discover-models" data-provider="${escapeHtml(provider)}" data-ap-discover-in-browse="1">刷新</button>
        </div>
        <div class="agent-panel-meta" data-ap-model-catalog-meta></div>
        <div class="agent-panel-model-list" data-ap-model-catalog-list></div>
      </details>
      <details class="agent-panel-model-legacy">
        <summary>自定义模型与别名（兼容旧配置）</summary>
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">模型列表（兼容旧配置）</span>
          <span class="agent-panel-field-desc">每行一个：模型id 或 模型id | 显示名。</span>
          <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="models" rows="3" placeholder="每行一个模型 id"></textarea>
        </label>
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">模型别名</span>
          <span class="agent-panel-field-desc">每行：模型id=别名。</span>
          <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="aliases" rows="2" placeholder="模型id=别名"></textarea>
        </label>
      </details>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">默认模型（优先）</span>
        <span class="agent-panel-field-desc">留空时自动使用首个可用已选模型（Claudian 语义）；显式选择优先作为默认模型（defaultModel）。</span>
        <select class="agent-panel-input" data-ap-field="defaultModel"${claudeTour('tour-agent-claude-default-model')}></select>
      </label>
      ${provider === 'hermes' ? '' : `<div class="agent-panel-field" data-ap-efforts-label${claudeTour('tour-agent-claude-efforts')}>
        <span class="agent-panel-field-title">每模型推理强度</span>
        <div class="agent-panel-efforts" data-ap-efforts></div>
      </div>`}
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">权限模式 / 专属项</h4>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">默认权限模式</span>
        <span class="agent-panel-field-desc">新会话启动时默认使用的权限模式（permissionMode）。</span>
        <select class="agent-panel-input" data-ap-field="permissionMode"${claudeTour('tour-agent-claude-permission')}>${permOptions}</select>
      </label>
      ${extras}
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">环境变量</h4>
      <div class="agent-panel-meta">每行 KEY=VALUE；${escapeHtml(provider)} 只允许前缀：${escapeHtml((ENV_PREFIXES[provider] || []).join(' / '))}；键名含 ${escapeHtml(SENSITIVE_ENV_HINTS.join(' / '))} 等敏感字样一律拒绝。本插件不自管 API key / 凭据，凭据由外部凭据工具或原生 CLI 配置。</div>
      <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="env"${claudeTour('tour-agent-claude-env')} rows="3" placeholder="${escapeHtml((ENV_PREFIXES[provider] || [''])[0])}EXAMPLE=..."></textarea>
    </section>
    <div class="agent-panel-row agent-panel-save-row">
      <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-save="${escapeHtml(provider)}"${claudeTour('tour-agent-claude-save')}>保存 ${label} 设置</button>
      <button type="button" class="agent-panel-btn" data-ap-action="reprobe">重新探测</button>
      <span class="agent-panel-meta">保存按钮保存本页其余字段；模型选择 / 排序 / 别名 / 移除 / 全部清除会立即保存。</span>
    </div>
  </div>`;
}

export function renderSettingsPanel() {
  ensureStyle();
  const activeTab = TABS.includes(settingsUi.activeTab) ? settingsUi.activeTab : 'general';
  const activeProvider = PROVIDERS.includes(settingsUi.activeProvider) ? settingsUi.activeProvider : 'claude';
  const tabButtons = TABS.map((tab) => {
    const on = tab === activeTab;
    const tourAttr = TAB_TOUR_ANCHORS[tab] ? ` data-tour="${TAB_TOUR_ANCHORS[tab]}"` : '';
    return `<button type="button" role="tab" class="agent-panel-tab${on ? ' active' : ''}" data-ap-settings-tab="${tab}" aria-selected="${on ? 'true' : 'false'}"${tourAttr}>${escapeHtml(TAB_LABELS[tab])}</button>`;
  }).join('');
  const providerTabButtons = PROVIDERS.map((provider) => {
    const on = provider === activeProvider;
    const tabLabel = escapeHtml(PROVIDER_TAB_LABELS[provider] || PROVIDER_LABELS[provider] || provider);
    const tourAttr = PROVIDER_TOUR_ANCHORS[provider] ? ` data-tour="${PROVIDER_TOUR_ANCHORS[provider]}"` : '';
    const iconName = PROVIDER_ICONS[provider] || 'settings';
    return `<button type="button" role="tab" class="agent-panel-provider-tab${on ? ' active' : ''}" data-ap-provider-tab="${escapeHtml(provider)}" data-ap-settings-tab="${escapeHtml(provider)}" aria-selected="${on ? 'true' : 'false'}"${tourAttr}><span class="agent-panel-provider-icon" aria-hidden="true">${agentIcon(iconName, 16)}</span><span class="agent-panel-provider-tab-label">${tabLabel}</span></button>`;
  }).join('');
  const providerPanes = PROVIDERS.map((provider) => providerPaneHtml(provider)).join('\n  ');
  const generalOptions = PROVIDERS
    .map((provider) => `<option value="${escapeHtml(provider)}">${escapeHtml(PROVIDER_LABELS[provider])}</option>`)
    .join('');
  const scopeOptions = ENV_SNIPPET_SCOPES
    .map((scope) => `<option value="${escapeHtml(scope)}">${escapeHtml(SCOPE_LABELS[scope] || scope)}</option>`)
    .join('');
  // 文案中的目标 / provider 名称按列表映射，避免硬编码 Claude / Codex / dsh
  const providerNameList = PROVIDERS.map((provider) => PROVIDER_LABELS[provider] || provider).join(' / ');
  const installTargetNames = INSTALL_ROW_TARGETS.map((item) => item.label).join(' / ');
  const npmTargetNames = ['claude', 'codex'].map((id) => targetLabel(id)).join(' / ');
  return `<div class="agent-panel-settings" data-ap-settings-root data-tour="tour-agent-settings-root">
  <div class="agent-panel-tabs" role="tablist" aria-label="Agent 面板设置子页签" data-tour="tour-agent-settings-tabs">${tabButtons}</div>
  <div class="agent-panel-settings-bar">
    <span class="agent-panel-meta" data-ap-dirty></span>
    <div class="agent-panel-settings-actions">
      <button type="button" class="agent-panel-btn" data-ap-action="tour-guide" data-tour="tour-agent-settings-guide">新手引导</button>
      <button type="button" class="agent-panel-btn" data-ap-action="reprobe" data-tour="tour-agent-settings-reprobe">重新探测环境</button>
    </div>
  </div>
  <div class="agent-panel-notice" data-ap-settings-notice role="status" aria-live="polite"></div>

  <div class="agent-panel-settings-pane" data-tour="tour-agent-settings-general" data-ap-settings-pane="general" role="tabpanel"${activeTab === 'general' ? '' : ' hidden'}>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">通用</h4>
      <div class="agent-panel-card-desc">默认 provider、下载来源与代理、管理员安装权限和全局系统提示。</div>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">默认 provider</span>
        <span class="agent-panel-field-desc">打开 Agent 页签时预选（defaultProvider）。</span>
        <select class="agent-panel-input" data-ap-general="defaultProvider" data-tour="tour-agent-settings-default-provider">${generalOptions}</select>
      </label>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">下载来源模式</span>
        <span class="agent-panel-field-desc">安装 / 更新时选择下载来源的策略（sourceMode）。</span>
        <select class="agent-panel-input" data-ap-general="sourceMode">
          <option value="auto">auto（自动排序 + 失败回退；默认）</option>
          <option value="official">official（官方优先）</option>
          <option value="mirror">mirror（镜像优先）</option>
          <option value="custom">custom（按手选 / 顺序）</option>
        </select>
      </label>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">代理 URL</span>
        <span class="agent-panel-field-desc">显式代理地址（proxyUrl），不读取系统代理；留空 = 直连。</span>
        <input class="agent-panel-input" type="text" data-ap-general="proxyUrl" autocomplete="off" placeholder="例：方案://主机:端口（留空 = 直连；仅 http / https）">
      </label>
      <label class="agent-panel-toggle-row">
        <input type="checkbox" class="agent-panel-toggle-input" data-ap-general="allowAdmin">
        <span class="agent-panel-toggle-text">
          <span class="agent-panel-toggle-title">允许需要管理员权限的安装</span>
          <span class="agent-panel-meta">allowAdmin：仍会弹出系统 UAC 与确认框；关闭时直接阻止提权步骤。</span>
        </span>
      </label>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">后台保活上限</span>
        <span class="agent-panel-field-desc">后台会话保活软上限（session.maxBackgroundSessions，0..8，默认 4）；超过后自动终止最久空闲的后台会话，不提供手动终止入口。</span>
        <input class="agent-panel-input" type="number" min="0" max="8" step="1" data-ap-general="maxBackgroundSessions" data-tour="tour-agent-settings-max-background">
      </label>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">全局系统提示</span>
        <span class="agent-panel-field-desc">对 ${escapeHtml(providerNameList)} 共 ${PROVIDERS.length} 个 provider 均生效；追加为 CLI 系统提示，不污染用户消息正文（systemPrompt）。</span>
        <textarea class="agent-panel-input agent-panel-textarea" data-ap-general="systemPrompt" data-tour="tour-agent-settings-system-prompt" rows="3" placeholder="可留空"></textarea>
      </label>
      <div class="agent-panel-row">
        <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-save="general" data-tour="tour-agent-settings-save-general">保存通用设置</button>
      </div>
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">共享环境变量与环境片段</h4>
      <div class="agent-panel-card-desc">共享变量每行 KEY=VALUE，对所有 provider 生效；敏感键（含 ${escapeHtml(SENSITIVE_ENV_HINTS.join(' / '))}）一律拒绝。片段可插入到共享变量或对应 provider 的环境变量文本框。</div>
      <label class="agent-panel-field">
        <span class="agent-panel-field-title">共享环境变量</span>
        <span class="agent-panel-field-desc">写入 sharedEnvironmentVariables；不含凭据。</span>
        <textarea class="agent-panel-input agent-panel-textarea" data-ap-general="sharedEnvironmentVariables" data-tour="tour-agent-settings-shared-env" rows="3" placeholder="KEY=VALUE"></textarea>
      </label>
      <div class="agent-panel-row">
        <label class="agent-panel-field agent-panel-field-inline">
          <span class="agent-panel-field-title">片段范围</span>
          <select class="agent-panel-input" data-ap-snippet-scope>${scopeOptions}</select>
        </label>
        <button type="button" class="agent-panel-btn" data-ap-snippet-save-current>保存当前 env 为片段</button>
        <button type="button" class="agent-panel-btn" data-ap-snippet-new>新建片段</button>
      </div>
      <div class="agent-panel-snippets" data-ap-snippets-list data-tour="tour-agent-settings-snippets"></div>
      <div class="agent-panel-snippet-editor" data-ap-snippet-editor hidden>
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">片段名称</span>
          <input class="agent-panel-input" type="text" data-ap-snippet-name autocomplete="off" placeholder="例如：Bedrock 运行时">
        </label>
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">说明（可选）</span>
          <input class="agent-panel-input" type="text" data-ap-snippet-description autocomplete="off" placeholder="说明">
        </label>
        <label class="agent-panel-field">
          <span class="agent-panel-field-title">环境变量（KEY=VALUE）</span>
          <textarea class="agent-panel-input agent-panel-textarea" data-ap-snippet-env rows="3" placeholder="KEY=VALUE"></textarea>
        </label>
        <div class="agent-panel-meta">片段范围：<span data-ap-snippet-editor-scope></span></div>
        <div class="agent-panel-row">
          <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-snippet-save>保存片段</button>
          <button type="button" class="agent-panel-btn" data-ap-snippet-cancel>取消</button>
        </div>
      </div>
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">状态</h4>
      <div class="agent-panel-meta" data-ap-general-status>正在读取状态…</div>
    </section>
  </div>

  <div class="agent-panel-settings-pane" data-ap-settings-pane="providers" role="tabpanel"${activeTab === 'providers' ? '' : ' hidden'}>
    <div class="agent-panel-provider-tabs" role="tablist" aria-label="选择提供商">${providerTabButtons}</div>
    ${providerPanes}
  </div>

  <div class="agent-panel-settings-pane" data-tour="tour-agent-install-pane" data-ap-settings-pane="install" role="tabpanel"${activeTab === 'install' ? '' : ' hidden'}>
    <section class="agent-panel-card">
      <div class="agent-panel-card-head">
        <div>
          <h4 class="agent-panel-title">安装与依赖</h4>
          <div class="agent-panel-card-desc">只读检测本机 ${escapeHtml(installTargetNames)}；安装与升级先生成只读计划，核对确认框后再执行。</div>
        </div>
        <button type="button" class="agent-panel-btn" data-ap-action="copy-prompt" data-tour="tour-agent-install-copy-prompt">复制提示词</button>
      </div>
      <div class="agent-panel-row agent-panel-row-between agent-panel-updates-bar">
        <div class="agent-panel-meta" data-ap-updates-last>尚未检查更新</div>
        <div class="agent-panel-row">
          <button type="button" class="agent-panel-btn" data-ap-action="check-updates" data-tour="tour-agent-install-check-updates">检查更新</button>
          <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-action="upgrade-all" disabled data-tour="tour-agent-install-upgrade-all">全部升级 (0)</button>
          <button type="button" class="agent-panel-btn" data-ap-action="reprobe">重新探测</button>
        </div>
      </div>
      <div class="agent-panel-meta" data-ap-updates-status></div>
      <div data-ap-install-groups></div>
      <div class="agent-panel-meta">dsh 强制 npm @deepseek-ai/dsh@0.3.0-rc.4 且 Node ^24.22.3 || >=26.13.1；${escapeHtml(npmTargetNames)} 使用 npm 最新。Hermes 无 npm 包：未安装时仅提供官网下载入口（插件不自动静默安装 Hermes-Setup.exe），已安装时升级会先生成只读计划、确认后执行 hermes update --yes；更新可用性未联网检查（未知）。本插件不自动安装：所有安装/升级都先生成只读计划、核对确认框后再开始；「显示」开关复用 providers.&lt;p&gt;.enabled（Node/npm/CC Switch 暂无开关；Claude/Codex/dsh/Hermes 可用）；CC Switch 仅只读检测 / 官网下载入口。</div>
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">下载来源</h4>
      <div class="agent-panel-card-desc">Node 5 源 / npm 4 registry；默认 auto 排序（官方优先，失败自动回退到其余源）；可手选一个来源，仍保留其余源做回退。Node 安装包校验同源 SHASUMS256.txt 并与内置 pin 交叉比对；npm 包校验 registry dist.integrity。</div>
      <div class="agent-panel-row">
        <button type="button" class="agent-panel-btn" data-ap-action="load-sources" data-target="node">加载 / 刷新 Node 来源</button>
        <button type="button" class="agent-panel-btn" data-ap-action="save-source" data-target="node">保存 Node 来源选择</button>
      </div>
      <div class="agent-panel-sources" data-ap-sources="node"></div>
      <div class="agent-panel-row">
        <button type="button" class="agent-panel-btn" data-ap-action="load-sources" data-target="npm">加载 / 刷新 npm 来源</button>
        <button type="button" class="agent-panel-btn" data-ap-action="save-source" data-target="npm">保存 npm 来源选择</button>
      </div>
      <div class="agent-panel-sources" data-ap-sources="npm"></div>
    </section>
    <section class="agent-panel-card agent-panel-progress-card" data-ap-install-progress hidden></section>
  </div>
  <dialog class="dialog agent-panel-confirm" data-ap-install-confirm aria-label="安装计划确认"></dialog>
  <dialog class="dialog agent-panel-confirm agent-panel-prompt-dialog" data-ap-copy-prompt-dialog aria-label="复制提示词"></dialog>
</div>`;
}

/* ---------------- 绑定 / 生命周期 ---------------- */

function makeNode(doc, tag, className, text) {
  const node = doc.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function appendKv(doc, parent, label, value) {
  const row = makeNode(doc, 'div', 'agent-panel-kv');
  row.appendChild(makeNode(doc, 'span', 'agent-panel-kv-label', label));
  row.appendChild(makeNode(doc, 'span', 'agent-panel-kv-value', value));
  parent.appendChild(row);
  return row;
}

function clearNode(node) {
  while (node && node.firstChild) node.removeChild(node.firstChild);
}

function deepCopy(value) {
  return JSON.parse(JSON.stringify(value == null ? null : value));
}

function normalizeEffortList(raw) {
  const out = [];
  (Array.isArray(raw) ? raw : []).forEach((item) => {
    const value = typeof item === 'string'
      ? item
      : (item && (item.id || item.value || item.effort || item.reasoningEffort || item.name)) || '';
    const text = String(value || '').trim();
    if (text && !out.includes(text)) out.push(text);
  });
  return out;
}

export function bindSettingsPanel(el, ctx) {
  ensureStyle();
  releaseSettingsUi();
  settingsUi.abort = new AbortController();
  const signal = settingsUi.abort.signal;
  const doc = (el && el.ownerDocument) || document;
  const find = (selector) => el.querySelector(selector);
  const all = (selector) => Array.from(el.querySelectorAll(selector));
  const allIn = (root, selector) => Array.from(root.querySelectorAll(selector));
  const call = (url, options) => ctx.api(url, options);
  const currentSettings = () => (settingsUi.state && settingsUi.state.settings) || {};
  const currentEnv = () => (settingsUi.state && settingsUi.state.env) || {};
  const setStateSettings = (settings) => {
    settingsUi.state = { ...(settingsUi.state || {}), settings };
  };

  const setNotice = (text, isError, options = {}) => {
    settingsUi.notice = String(text || '');
    settingsUi.noticeError = Boolean(isError);
    const node = find('[data-ap-settings-notice]');
    if (!node) return;
    node.dataset.kind = settingsUi.noticeError ? 'error' : 'info';
    if (typeof doc.createElement === 'function') {
      clearNode(node);
      if (!settingsUi.notice) return;
      const textEl = doc.createElement('span');
      textEl.className = 'agent-panel-notice-text';
      textEl.textContent = settingsUi.notice;
      node.appendChild(textEl);
      if (options && options.retry) {
        const retryBtn = doc.createElement('button');
        retryBtn.type = 'button';
        retryBtn.className = 'agent-panel-btn agent-panel-btn-small';
        retryBtn.dataset.apNoticeRetry = '';
        retryBtn.textContent = '重试';
        node.appendChild(retryBtn);
      }
      return;
    }
    node.textContent = settingsUi.notice;
  };
  const markDirty = () => {
    settingsUi.dirty = true;
    const node = find('[data-ap-dirty]');
    if (node) node.textContent = '有未保存修改';
  };
  const markClean = () => {
    settingsUi.dirty = false;
    const node = find('[data-ap-dirty]');
    if (node) node.textContent = '';
  };

  /* 取消 / 关闭确认弹窗：清空 plan/batch/过期态与错误，停倒计时并关闭原生 dialog。 */
  const cancelConfirmState = (notify) => {
    stopPlanTimer();
    const host = find('[data-ap-install-confirm]');
    const hadBatch = Boolean(settingsUi.batch);
    const hadPlan = Boolean(settingsUi.plan || settingsUi.expiredPlan);
    settingsUi.plan = null;
    settingsUi.batch = null;
    settingsUi.expiredPlan = null;
    settingsUi.confirmError = '';
    if (host) {
      clearNode(host);
      closeConfirmDialogNode(host);
    }
    if (notify && (hadBatch || hadPlan) && !settingsUi.installBusy) {
      setNotice(
        hadBatch ? '已取消批量升级计划（未执行任何命令）。' : '已取消安装计划（未执行任何命令）。',
        false,
      );
    }
  };

  const closeCopyPromptDialog = () => {
    const host = find('[data-ap-copy-prompt-dialog]');
    if (!host) return;
    clearNode(host);
    closeConfirmDialogNode(host);
  };

  const updateCopyPromptNotice = (msg, isError) => {
    const host = find('[data-ap-copy-prompt-dialog]');
    const node = host && typeof host.querySelector === 'function'
      ? host.querySelector('[data-ap-copy-prompt-notice]')
      : null;
    if (node) {
      node.textContent = msg;
      node.dataset.kind = isError ? 'error' : 'info';
    }
    setNotice(msg, isError);
  };

  const copyPromptToClipboard = () => {
    const host = find('[data-ap-copy-prompt-dialog]');
    const area = host && typeof host.querySelector === 'function'
      ? host.querySelector('[data-ap-copy-prompt-text]')
      : null;
    const text = area ? String(area.value || area.textContent || '') : '';
    if (!text) {
      updateCopyPromptNotice('没有可复制的提示词内容。', true);
      return;
    }
    const finishOk = () => updateCopyPromptNotice('已复制提示词到剪贴板，可以粘贴给你自己的 agent。', false);
    const selectArea = () => {
      try {
        if (area && typeof area.focus === 'function') area.focus();
        if (area && typeof area.select === 'function') area.select();
      } catch (_) {
        /* ignore */
      }
    };
    const legacyCopy = () => {
      selectArea();
      try {
        if (typeof doc.execCommand === 'function') return Boolean(doc.execCommand('copy'));
      } catch (_) {
        /* ignore */
      }
      return false;
    };
    const fail = () => {
      selectArea();
      updateCopyPromptNotice('复制失败：请手动选中上方文本区内容并按 Ctrl+C（⌘+C）复制。', true);
    };
    let pending = null;
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        pending = navigator.clipboard.writeText(text);
      }
    } catch (_) {
      pending = null;
    }
    if (pending && typeof pending.then === 'function') {
      pending.then(finishOk).catch(() => {
        if (legacyCopy()) finishOk();
        else fail();
      });
      return;
    }
    if (legacyCopy()) finishOk();
    else fail();
  };

  const openCopyPromptDialog = () => {
    const host = find('[data-ap-copy-prompt-dialog]');
    if (!host) return;
    settingsUi.promptDialogEl = host;
    const prompt = settingsUi.state && settingsUi.state.copyPrompt;
    const text = prompt && typeof prompt.text === 'string' ? prompt.text : '';
    if (!text) {
      setNotice('尚未取到提示词（状态未加载或后端未返回 copyPrompt）；请先点「重新探测」后再试。', true);
      return;
    }
    clearNode(host);
    host.appendChild(makeNode(doc, 'h2', 'agent-panel-title agent-panel-confirm-title', '复制提示词'));
    host.appendChild(makeNode(
      doc,
      'p',
      'agent-panel-meta',
      '把下面的提示词复制给你自己的 agent（如 Claude Code / Codex），让它帮你配置或使用 toxlib；也可以自己按需配置（在设置页各子项逐项修改）。',
    ));
    const area = makeNode(doc, 'textarea', 'agent-panel-input agent-panel-textarea agent-panel-prompt-text');
    area.dataset.apCopyPromptText = '';
    area.rows = 12;
    area.readOnly = true;
    area.setAttribute('aria-label', 'toxlib 配置提示词（可选中复制）');
    area.value = text;
    area.textContent = text;
    host.appendChild(area);
    const noticeEl = makeNode(doc, 'div', 'agent-panel-meta agent-panel-prompt-notice');
    noticeEl.dataset.apCopyPromptNotice = '';
    noticeEl.setAttribute('role', 'status');
    noticeEl.setAttribute('aria-live', 'polite');
    host.appendChild(noticeEl);
    const row = makeNode(doc, 'div', 'agent-panel-row agent-panel-confirm-actions');
    const copyBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '复制提示词');
    copyBtn.type = 'button';
    copyBtn.dataset.apCopyPromptCopy = '';
    row.appendChild(copyBtn);
    const closeBtn = makeNode(doc, 'button', 'agent-panel-btn', '关闭');
    closeBtn.type = 'button';
    closeBtn.dataset.apCopyPromptClose = '';
    row.appendChild(closeBtn);
    host.appendChild(row);
    openConfirmDialogNode(host);
  };

  const fillSelect = (select, options, value) => {
    if (!select) return;
    clearNode(select);
    const list = Array.isArray(options) ? options.slice() : [];
    const current = String(value == null ? '' : value);
    list.forEach((opt) => {
      const node = doc.createElement('option');
      node.value = String(opt.value);
      node.textContent = String(opt.label);
      select.appendChild(node);
    });
    select.value = current;
  };

  const switchSettingsTab = (name) => {
    let active;
    let provider = PROVIDERS.includes(settingsUi.activeProvider) ? settingsUi.activeProvider : 'claude';
    if (PROVIDERS.includes(name)) {
      /* b-1516：兼容宿主 tour settingsSubTab 选择器（data-ap-settings-tab="<provider>"）：
       * 切到「提供商」顶层页并选中该 provider。 */
      active = 'providers';
      provider = name;
      settingsUi.providerPicked = true;
    } else {
      active = TABS.includes(name) ? name : 'general';
    }
    if (settingsUi.activeTab !== active) closeCopyPromptDialog();
    if (settingsUi.activeTab !== active && (settingsUi.plan || settingsUi.batch || settingsUi.confirmError || settingsUi.expiredPlan)) {
      cancelConfirmState(true);
    }
    settingsUi.activeTab = active;
    settingsUi.activeProvider = provider;
    all('[data-ap-settings-tab]').forEach((btn) => {
      if (btn.dataset.apProviderTab !== undefined) return;
      const on = btn.dataset.apSettingsTab === active;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    all('[data-ap-provider-tab]').forEach((btn) => {
      const on = btn.dataset.apProviderTab === settingsUi.activeProvider;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    all('[data-ap-settings-pane]').forEach((pane) => {
      pane.hidden = pane.dataset.apSettingsPane !== active;
    });
    all('[data-ap-provider-pane]').forEach((pane) => {
      pane.hidden = pane.dataset.apProviderPane !== settingsUi.activeProvider;
    });
  };

  /* ---------------- 模型草稿 / 目录 ---------------- */

  const ensureDraft = (provider, cfg) => {
    const draft = {
      visibleModels: Array.isArray(cfg.visibleModels) ? cfg.visibleModels.filter(Boolean).slice() : [],
      aliases: { ...(cfg.modelAliases && typeof cfg.modelAliases === 'object' ? cfg.modelAliases : (cfg.aliases || {})) },
      defaultModel: String(cfg.defaultModel || ''),
      customModels: Array.isArray(cfg.models)
        ? cfg.models.map((item) => (typeof item === 'string' ? { id: item } : { ...item }))
        : [],
      effortByModel: { ...(cfg.effortByModel && typeof cfg.effortByModel === 'object' ? cfg.effortByModel : {}) },
      preferredReasoningByModel: {
        ...(cfg.preferredReasoningByModel && typeof cfg.preferredReasoningByModel === 'object'
          ? cfg.preferredReasoningByModel : {}),
      },
      search: '',
      providerFilter: '',
    };
    settingsUi.modelDraft[provider] = draft;
    return draft;
  };

  const draftFor = (provider) => {
    const cfg = providerSettingsOf(currentSettings(), provider);
    return settingsUi.modelDraft[provider] || ensureDraft(provider, cfg);
  };

  const catalogFor = (provider) => {
    const cfg = providerSettingsOf(currentSettings(), provider);
    const draft = draftFor(provider);
    const byId = new Map();
    const add = (raw) => {
      if (!raw) return;
      const obj = typeof raw === 'object' ? raw : { id: raw };
      const id = String(typeof raw === 'string' ? raw : (obj.id || obj.value || obj.model || obj.encodedId || '')).trim();
      if (!id) return;
      const efforts = normalizeEffortList(obj.supportedEffortLevels || obj.efforts || obj.supportedReasoningEfforts);
      const prev = byId.get(id) || {
        id, label: id, efforts: [], hidden: false, description: '', providerLabel: '', available: true, isDefault: false,
      };
      byId.set(id, {
        id,
        label: String(obj.label || obj.displayName || obj.name || prev.label || id),
        efforts: efforts.length ? efforts : prev.efforts,
        hidden: Boolean(obj.hidden) || prev.hidden,
        description: String(obj.description || prev.description || ''),
        providerLabel: String(obj.providerLabel || obj.provider || prev.providerLabel || ''),
        available: obj.isAvailable === false || obj.available === false ? false : prev.available,
        isDefault: Boolean(obj.isDefault) || prev.isDefault,
      });
    };
    (Array.isArray(cfg.discoveredModels) ? cfg.discoveredModels : []).forEach(add);
    draft.customModels.forEach(add);
    return Array.from(byId.values());
  };

  const modelLabelOf = (provider, id) => {
    const draft = draftFor(provider);
    const catalog = catalogFor(provider);
    const item = catalog.find((entry) => entry.id === id);
    const alias = draft.aliases[id];
    if (alias) return `${alias}（${id}）`;
    if (item && item.label && item.label !== id) return `${item.label}（${id}）`;
    return id;
  };

  const modelTitleOf = (provider, id) => {
    const draft = draftFor(provider);
    const catalog = catalogFor(provider);
    const item = catalog.find((entry) => entry.id === id);
    const alias = draft.aliases[id];
    if (alias) return alias;
    if (item && item.label) return item.label;
    return id;
  };

  const formatClock = (ms) => {
    const n = Number(ms) || 0;
    if (!(n > 0)) return '—';
    try {
      return new Date(n).toLocaleTimeString();
    } catch (_) {
      return '—';
    }
  };

  const discoveryFor = (provider) => {
    if (!settingsUi.discovery[provider]) settingsUi.discovery[provider] = newDiscoveryState();
    return settingsUi.discovery[provider];
  };

  const syncLegacyAliases = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const aliasesEl = pane.querySelector('[data-ap-field="aliases"]');
    if (aliasesEl) aliasesEl.value = formatAliases(draft.aliases);
  };

  const persistModelSettings = async (provider, okMessage) => {
    const draft = draftFor(provider);
    const built = buildModelSettingsPatch(provider, {
      modelsText: formatModelsText(draft.customModels),
      visibleModels: draft.visibleModels,
      modelAliases: draft.aliases,
      defaultModel: draft.defaultModel,
    });
    if (built.error) {
      setNotice(`保存 ${PROVIDER_LABELS[provider]} 模型设置失败：${built.error}`, true);
      return false;
    }
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ providers: { [provider]: built.patch } }),
      });
      if (signal.aborted) return false;
      const data = (body && body.data) || {};
      if (data.settings) {
        setStateSettings(data.settings);
      } else {
        const settings = deepCopy(currentSettings());
        settings.providers = settings.providers || {};
        settings.providers[provider] = { ...(settings.providers[provider] || {}), ...built.patch };
        setStateSettings(settings);
      }
      renderModelPicker(provider);
      renderInstallRows();
      setNotice(okMessage || `已保存 ${PROVIDER_LABELS[provider]} 模型设置。`, false);
      return true;
    } catch (error) {
      if (signal.aborted) return false;
      const cfg = providerSettingsOf(currentSettings(), provider);
      const keepSearch = draft.search;
      const keepFilter = draft.providerFilter;
      const fresh = ensureDraft(provider, cfg);
      fresh.search = keepSearch;
      fresh.providerFilter = keepFilter;
      renderModelPicker(provider);
      setNotice(`保存 ${PROVIDER_LABELS[provider]} 模型设置失败：${formatError(error)}`, true);
      return false;
    }
  };

  const moveVisibleModel = (provider, id, targetIndex) => {
    const draft = draftFor(provider);
    const index = draft.visibleModels.indexOf(id);
    if (index < 0) return false;
    const length = draft.visibleModels.length;
    const clamped = Math.max(0, Math.min(length - 1, targetIndex));
    if (clamped === index) return false;
    const arr = draft.visibleModels.slice();
    arr.splice(index, 1);
    arr.splice(clamped, 0, id);
    draft.visibleModels = arr;
    return true;
  };

  const renderDiscoveryStatus = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const statusEl = pane.querySelector('[data-ap-model-discovery-status]');
    if (!statusEl) return;
    clearNode(statusEl);
    const st = discoveryFor(provider);
    const cfg = providerSettingsOf(currentSettings(), provider);
    const discovered = Array.isArray(cfg.discoveredModels) ? cfg.discoveredModels.filter(Boolean) : [];
    const stale = st.status === 'ready' && st.discoveredAt > 0 && (Date.now() - st.discoveredAt) > 300000;
    if (st.status === 'loading') {
      statusEl.dataset.state = 'loading';
      statusEl.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '正在发现模型…（启动一次 CLI 初始化，可能数秒）'));
      return;
    }
    if (st.status === 'failed') {
      statusEl.dataset.state = 'failed';
      const info = st.error || {};
      const errBox = makeNode(doc, 'div', 'agent-panel-error agent-panel-model-discovery-error');
      errBox.setAttribute('role', 'alert');
      errBox.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-error-title',
        `模型发现失败${info.code ? `（${info.code}）` : ''}`,
      ));
      const message = String(info.message || st.errorText || '未知错误');
      errBox.appendChild(makeNode(doc, 'div', '', message));
      if (info.hint) errBox.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `提示：${info.hint}`));
      errBox.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '可点击「发现模型」重试；若使用自定义 CLI 路径，请确认该程序兼容 Claude Code 初始化协议。'));
      statusEl.appendChild(errBox);
      return;
    }
    if (st.status === 'ready') {
      statusEl.dataset.state = 'ready';
      const source = st.source ? ` · 来源：${st.source}` : '';
      const cached = st.cached ? ' · 缓存' : '';
      const time = st.discoveredAt ? ` · 时间：${formatClock(st.discoveredAt)}` : '';
      const text = st.count > 0
        ? `已发现 ${st.count} 个模型${time}${source}${cached}${stale ? ' · 目录可能已过期，点击「刷新」重新发现。' : ''}`
        : `发现完成，但未返回任何模型${time}${source}${cached}。`;
      statusEl.appendChild(makeNode(doc, 'div', 'agent-panel-meta', text));
      return;
    }
    if (discovered.length > 0) {
      statusEl.dataset.state = 'stale';
      statusEl.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-meta',
        `已有 ${discovered.length} 个模型（上次发现，本会话尚未刷新；目录可能已过期，点击「刷新模型」重新发现）。`,
      ));
      return;
    }
    statusEl.dataset.state = 'idle';
    statusEl.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '尚未发现模型：点击「发现模型」获取可用模型目录。'));
  };

  const renderDiscoverButtons = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const st = discoveryFor(provider);
    const loading = st.status === 'loading';
    const cfg = providerSettingsOf(currentSettings(), provider);
    const hasCatalog = (Array.isArray(cfg.discoveredModels) && cfg.discoveredModels.length > 0) || st.count > 0;
    allIn(pane, '[data-ap-action="discover-models"]').forEach((btn) => {
      const inBrowse = Boolean(btn.dataset.apDiscoverInBrowse);
      btn.disabled = loading;
      btn.textContent = loading ? '发现中…' : (inBrowse ? (hasCatalog ? '刷新' : '发现') : (hasCatalog ? '刷新模型' : '发现模型'));
    });
  };

  const renderModelWarning = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const cfg = providerSettingsOf(currentSettings(), provider);
    const draft = draftFor(provider);
    const warnEl = pane.querySelector('[data-ap-model-warning]');
    if (!warnEl) return;
    const show = cfg.enabled !== false && draft.visibleModels.length === 0;
    warnEl.textContent = show
      ? `尚未启用任何 ${PROVIDER_MODEL_NAMES[provider] || provider} 模型。请在下方「可见模型」中至少启用一个模型。`
      : '';
    warnEl.hidden = !show;
  };

  const renderSelectedModels = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const catalog = catalogFor(provider);
    const catalogMap = new Map(catalog.map((item) => [item.id, item]));
    const effectiveDefault = modelDefaultIdFor(draft.visibleModels, catalog, draft.defaultModel);
    const titleEl = pane.querySelector('[data-ap-selected-title]');
    if (titleEl) titleEl.textContent = `已选模型（${draft.visibleModels.length}）`;
    const box = pane.querySelector('[data-ap-visible-models]');
    if (box) {
      clearNode(box);
      if (!draft.visibleModels.length) {
        box.appendChild(makeNode(
          doc,
          'div',
          'agent-panel-model-empty',
          '尚未启用任何模型。请从下方「浏览模型」勾选，或至少启用一个模型。',
        ));
      }
      draft.visibleModels.forEach((id, index) => {
        const item = catalogMap.get(id) || null;
        const unavailable = modelUnavailableFor(catalog, id);
        const row = makeNode(doc, 'div', 'agent-panel-model-row');
        row.dataset.modelId = id;
        const handle = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-model-drag', '⋮⋮');
        handle.type = 'button';
        handle.dataset.apModelDrag = '';
        handle.dataset.modelId = id;
        handle.setAttribute('draggable', 'true');
        handle.draggable = true;
        handle.setAttribute('aria-label', `拖动排序 ${id}（聚焦后按 ↑ / ↓ 键）`);
        handle.setAttribute('title', '拖动排序；聚焦后按 ↑ / ↓ 键');
        row.appendChild(handle);
        const main = makeNode(doc, 'div', 'agent-panel-model-row-main');
        const title = makeNode(doc, 'div', 'agent-panel-model-title');
        title.appendChild(makeNode(doc, 'span', 'agent-panel-model-name', modelTitleOf(provider, id)));
        if (item && item.providerLabel) {
          title.appendChild(makeNode(doc, 'span', 'agent-panel-badge', item.providerLabel));
        }
        if (effectiveDefault === id) {
          title.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-badge-default', '默认'));
        }
        if (unavailable) {
          title.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-badge-unavailable', '不可用'));
        }
        main.appendChild(title);
        main.appendChild(makeNode(doc, 'div', 'agent-panel-meta agent-panel-model-id', id));
        if (unavailable) {
          main.appendChild(makeNode(
            doc,
            'div',
            'agent-panel-meta',
            `当前目录未报告该模型（${PROVIDER_MODEL_NAMES[provider] || provider} 可能已不可用）。`,
          ));
        }
        const aliasField = makeNode(doc, 'label', 'agent-panel-model-alias-field');
        aliasField.appendChild(makeNode(doc, 'span', 'agent-panel-meta', '别名（可选）'));
        const aliasInput = makeNode(doc, 'input', 'agent-panel-input agent-panel-input-small');
        aliasInput.type = 'text';
        aliasInput.dataset.apModelAlias = '';
        aliasInput.dataset.modelId = id;
        aliasInput.value = String(draft.aliases[id] || '');
        aliasInput.placeholder = (item && item.label) ? String(item.label) : id;
        aliasInput.setAttribute('aria-label', `${id} 别名（可选）`);
        aliasInput.autocomplete = 'off';
        aliasField.appendChild(aliasInput);
        main.appendChild(aliasField);
        row.appendChild(main);
        const removeBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-model-remove', '×');
        removeBtn.type = 'button';
        removeBtn.dataset.apModelRemove = '';
        removeBtn.dataset.modelId = id;
        removeBtn.setAttribute('aria-label', `移除 ${id}`);
        removeBtn.setAttribute('title', '移除');
        row.appendChild(removeBtn);
        box.appendChild(row);
      });
    }
    const defaultSel = pane.querySelector('[data-ap-field="defaultModel"]');
    if (defaultSel) {
      const ids = [];
      draft.visibleModels.forEach((id) => { if (!ids.includes(id)) ids.push(id); });
      catalog.forEach((item) => { if (!ids.includes(item.id)) ids.push(item.id); });
      if (draft.defaultModel && !ids.includes(draft.defaultModel)) ids.push(draft.defaultModel);
      const autoLabel = effectiveDefault && !draft.defaultModel
        ? `（自动：首个可用已选模型 → ${modelLabelOf(provider, effectiveDefault)}）`
        : '（自动：首个可用已选模型）';
      fillSelect(
        defaultSel,
        [{ value: '', label: autoLabel }].concat(ids.map((id) => ({ value: id, label: modelLabelOf(provider, id) }))),
        draft.defaultModel,
      );
    }
    const aliasesEl = pane.querySelector('[data-ap-field="aliases"]');
    if (aliasesEl) aliasesEl.value = formatAliases(draft.aliases);
  };

  const renderModelCatalog = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const catalog = catalogFor(provider);
    const st = discoveryFor(provider);
    const visibleCatalog = catalog.filter((item) => !item.hidden);
    const details = pane.querySelector('[data-ap-model-catalog-details]');
    if (details && draft.visibleModels.length === 0) details.open = true;
    const summary = pane.querySelector('[data-ap-model-catalog-summary]');
    if (summary) summary.textContent = `浏览模型（${visibleCatalog.length}）`;
    const providerSel = pane.querySelector('[data-ap-model-provider-filter]');
    if (providerSel) {
      const labels = [];
      visibleCatalog.forEach((item) => {
        if (item.providerLabel && !labels.includes(item.providerLabel)) labels.push(item.providerLabel);
      });
      fillSelect(
        providerSel,
        [{ value: '', label: '全部 provider' }].concat(labels.map((value) => ({ value, label: value }))),
        draft.providerFilter || '',
      );
    }
    const metaEl = pane.querySelector('[data-ap-model-catalog-meta]');
    if (metaEl) {
      const parts = [];
      parts.push(`可见 ${draft.visibleModels.length} / 已发现 ${visibleCatalog.length}`);
      const providerCount = new Set(visibleCatalog.map((item) => item.providerLabel).filter(Boolean)).size;
      if (providerCount) parts.push(`${providerCount} 个 provider`);
      if (st.status === 'loading') parts.push('正在发现…');
      if (st.status === 'failed') parts.push('模型发现失败（见上方错误）');
      const stale = (st.status === 'ready' && st.discoveredAt > 0 && (Date.now() - st.discoveredAt) > 300000)
        || (st.status === 'idle' && visibleCatalog.length > 0);
      if (stale) parts.push('目录可能已过期，点击「刷新」重新发现');
      metaEl.textContent = parts.join(' · ');
    }
    const box = pane.querySelector('[data-ap-model-catalog-list]');
    if (!box) return;
    clearNode(box);
    if (st.status === 'loading' && !catalog.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-model-empty', '正在加载模型目录…'));
      return;
    }
    if (!catalog.length) {
      if (st.status === 'failed') {
        box.appendChild(makeNode(doc, 'div', 'agent-panel-model-empty', '模型发现失败，无法显示模型目录；请查看上方错误后重试。'));
      } else if (st.status === 'ready') {
        box.appendChild(makeNode(
          doc,
          'div',
          'agent-panel-model-empty',
          'CLI 已响应但未返回任何模型。可稍后重试「发现模型」，或在下方「自定义模型」中手动填写模型 id。',
        ));
      } else {
        box.appendChild(makeNode(
          doc,
          'div',
          'agent-panel-model-empty',
          '暂无模型目录：点击「发现模型」获取，或在「自定义模型」中填写模型 id。',
        ));
      }
      return;
    }
    const query = String(draft.search || '').trim().toLowerCase();
    const providerFilter = String(draft.providerFilter || '').trim();
    const rows = visibleCatalog.filter((item) => {
      if (providerFilter && item.providerLabel !== providerFilter) return false;
      if (!query) return true;
      return `${item.id} ${item.label} ${item.description} ${item.providerLabel}`.toLowerCase().includes(query);
    });
    if (!rows.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-model-empty', '没有匹配的模型。可调整搜索词或 provider 筛选。'));
      return;
    }
    rows.forEach((item) => {
      const row = makeNode(doc, 'label', 'agent-panel-check agent-panel-model-row agent-panel-catalog-row');
      const cb = makeNode(doc, 'input', '');
      cb.type = 'checkbox';
      cb.dataset.apCatalogToggle = '';
      cb.dataset.modelId = item.id;
      cb.checked = draft.visibleModels.includes(item.id);
      row.appendChild(cb);
      const main = makeNode(doc, 'div', 'agent-panel-catalog-main');
      const title = makeNode(doc, 'div', 'agent-panel-catalog-title');
      title.appendChild(makeNode(doc, 'span', 'agent-panel-model-name', item.label || item.id));
      if (item.providerLabel) title.appendChild(makeNode(doc, 'span', 'agent-panel-badge', item.providerLabel));
      if (item.available === false) {
        title.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-badge-unavailable', '不可用'));
      }
      main.appendChild(title);
      main.appendChild(makeNode(doc, 'div', 'agent-panel-meta agent-panel-model-id', item.id));
      if (item.description) main.appendChild(makeNode(doc, 'div', 'agent-panel-meta', item.description));
      const extras = [];
      if (item.efforts.length) extras.push(`推理强度：${item.efforts.join(' / ')}`);
      if (item.isDefault) extras.push('服务端默认');
      if (extras.length) main.appendChild(makeNode(doc, 'div', 'agent-panel-meta', extras.join(' · ')));
      row.appendChild(main);
      box.appendChild(row);
    });
  };

  const renderEfforts = (provider) => {
    if (provider === 'hermes') return;
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const box = pane.querySelector('[data-ap-efforts]');
    const labelEl = pane.querySelector('[data-ap-efforts-label]');
    if (labelEl) {
      const titleEl = labelEl.querySelector ? labelEl.querySelector('.agent-panel-field-title') : null;
      const text = provider === 'dsh'
        ? '每模型首选推理强度（preferredReasoningByModel）'
        : '每模型推理强度（effortByModel）';
      if (titleEl) titleEl.textContent = text;
      else labelEl.textContent = text;
    }
    if (!box) return;
    clearNode(box);
    const ids = [];
    draft.visibleModels.forEach((id) => { if (!ids.includes(id)) ids.push(id); });
    catalogFor(provider).forEach((item) => { if (!ids.includes(item.id)) ids.push(item.id); });
    const map = provider === 'dsh' ? draft.preferredReasoningByModel : draft.effortByModel;
    Object.keys(map || {}).forEach((id) => { if (id && !ids.includes(id)) ids.push(id); });
    if (!ids.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '（先发现模型或启用模型）'));
      return;
    }
    const options = EFFORT_OPTIONS[provider] || [];
    ids.forEach((id) => {
      const field = makeNode(doc, 'label', 'agent-panel-field', `${id} 推理强度`);
      const sel = makeNode(doc, 'select', 'agent-panel-input');
      if (provider === 'dsh') {
        sel.dataset.apPreferredReasoning = id;
        sel.dataset.modelId = id;
      } else {
        sel.dataset.apEffort = id;
        sel.dataset.modelId = id;
      }
      fillSelect(
        sel,
        [{ value: '', label: '（默认）' }].concat(options.map((value) => ({ value, label: value }))),
        String((map || {})[id] || ''),
      );
      field.appendChild(sel);
      box.appendChild(field);
    });
  };

  const renderModelPicker = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const catalog = catalogFor(provider);
    const visibleCatalog = catalog.filter((item) => !item.hidden);
    const effectiveDefault = modelDefaultIdFor(draft.visibleModels, visibleCatalog, draft.defaultModel);
    const summaryEl = pane.querySelector('[data-ap-model-summary]');
    if (summaryEl) {
      summaryEl.textContent = `可见 ${draft.visibleModels.length} / 已发现 ${visibleCatalog.length}${effectiveDefault ? ` · 默认模型：${modelLabelOf(provider, effectiveDefault)}` : ''}`;
    }
    renderDiscoveryStatus(provider);
    renderDiscoverButtons(provider);
    renderModelWarning(provider);
    renderSelectedModels(provider);
    renderModelCatalog(provider);
    renderEfforts(provider);
  };

  /* ---------------- CLI 卡片 / provider 填充 ---------------- */

  const renderOutputStyles = (provider, cfg) => {
    if (provider !== 'claude') return;
    const pane = find(`[data-ap-provider="claude"]`);
    if (!pane) return;
    const styles = [];
    (Array.isArray(cfg.discoveredOutputStyles) ? cfg.discoveredOutputStyles : []).forEach((name) => {
      const text = String(name || '').trim();
      if (text && !styles.includes(text)) styles.push(text);
    });
    const current = cfg.outputStyle ? String(cfg.outputStyle) : '';
    if (current && !styles.includes(current)) styles.push(current);
    const select = pane.querySelector('[data-ap-field="outputStyle"]');
    if (select) {
      fillSelect(
        select,
        [{ value: '', label: '（继承 Claude Code 默认）' }].concat(styles.map((name) => ({ value: name, label: name }))),
        current,
      );
    }
    const stylesEl = pane.querySelector('[data-ap-output-styles]');
    if (stylesEl) {
      stylesEl.textContent = styles.length ? styles.join(', ') : '（尚未发现；点击「发现模型」获取）';
    }
  };

  const renderCliCard = (provider, cfg) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const env = currentEnv();
    const clis = Array.isArray(env.clis) ? env.clis : [];
    const item = clis.find((entry) => entry && entry.id === provider) || null;
    const dot = pane.querySelector('[data-ap-cli-dot]');
    if (dot) dot.dataset.state = !settingsUi.state ? 'checking' : (item && item.found ? 'found' : 'missing');
    const versionEl = pane.querySelector('[data-ap-cli-version]');
    if (versionEl) versionEl.textContent = item && item.found ? (item.version ? `v${item.version}` : 'v?') : '';
    const pathEl = pane.querySelector('[data-ap-cli-path]');
    if (pathEl) pathEl.textContent = item && item.found ? String(item.path || '') : '未检测到';
    const badge = pane.querySelector('[data-ap-cli-source-badge]');
    const source = item && item.found ? String(item.source || '') : '';
    const custom = source === 'configured';
    if (badge) {
      if (!settingsUi.state) {
        badge.textContent = '检测中';
        badge.dataset.mode = 'checking';
      } else if (item && item.found) {
        badge.textContent = sourceLabelText(source) || '自动检测';
        badge.dataset.mode = custom ? 'custom' : 'auto';
      } else {
        badge.textContent = '未检测到';
        badge.dataset.mode = 'missing';
      }
    }
    const statusEl = pane.querySelector('[data-ap-cli-status]');
    if (statusEl) {
      if (!settingsUi.state) statusEl.textContent = '检测中…';
      else if (item && item.found) {
        const parts = [`已检测 · ${custom ? '自定义路径' : '自动检测（' + (sourceLabelText(source) || 'auto') + '）'}`];
        if (provider === 'dsh') {
          parts.push(item.pinned_ok
            ? 'pin 0.3.0-rc.4 ✓'
            : `版本不符固定 pin 0.3.0-rc.4（当前 ${item.version || '未知'}）`);
        }
        statusEl.textContent = parts.join(' · ');
      } else {
        statusEl.textContent = '未检测到 CLI（可填写自定义路径，或到「安装与依赖」安装）';
      }
    }
    const errorEl = pane.querySelector('[data-ap-cli-error]');
    if (errorEl) {
      errorEl.textContent = '';
      errorEl.hidden = true;
    }
    const warnEl = pane.querySelector('[data-ap-cli-candidate-warning]');
    if (warnEl) {
      const customText = String(cfg.cliPath || '').trim();
      const candidates = Array.isArray(item && item.candidates) ? item.candidates : [];
      const autoCandidates = candidates.filter((cand) => cand && cand.path && String(cand.source || '') !== 'configured');
      let text = '';
      if (customText && autoCandidates.length) {
        const listed = autoCandidates.map((cand) => {
          const ver = cand.version ? ` v${cand.version}` : '';
          return `${sourceLabelText(cand.source) || cand.source}${ver}（${cand.path}）`;
        }).join('；');
        const currentVer = item && item.found && item.version ? ` v${item.version}` : '';
        text = `当前使用自定义 CLI 路径${currentVer}（${sourceLabelText(source) || source || '自定义'}）。自动检测到其他候选：${listed}。如非有意使用该包装器 / 自定义 CLI，请点击「清空并恢复自动检测」。`;
      } else if (customText && !item?.found) {
        text = '已保存的自定义 CLI 路径当前不可用（探测未命中）；请修正路径，或点击「清空并恢复自动检测」。';
      }
      warnEl.textContent = text;
      warnEl.hidden = !text;
    }
    if (provider === 'dsh') {
      const desktopEl = pane.querySelector('[data-ap-cli-desktop]');
      if (desktopEl) {
        const desktop = item && item.desktop && typeof item.desktop === 'object' ? item.desktop : null;
        desktopEl.textContent = desktop && desktop.found
          ? `Desktop（只读共存，不作为运行形态）：${desktop.path || ''}${desktop.version ? ` v${desktop.version}` : ''}`
          : 'Desktop（只读共存）：未检测到（Desktop / DSH NEXT 不作为运行形态）';
      }
    }
  };

  const clearCliPath = async (provider) => {
    if (!PROVIDERS.includes(provider)) return;
    const pane = find(`[data-ap-provider="${provider}"]`);
    const input = pane ? pane.querySelector('[data-ap-field="cliPath"]') : null;
    if (input) input.value = '';
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ providers: { [provider]: { cliPath: '' } } }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      if (data.settings) {
        setStateSettings(data.settings);
      } else {
        const settings = deepCopy(currentSettings());
        settings.providers = settings.providers || {};
        settings.providers[provider] = { ...(settings.providers[provider] || {}), cliPath: '' };
        setStateSettings(settings);
      }
      const errEl = pane ? pane.querySelector('[data-ap-cli-error]') : null;
      if (errEl) {
        errEl.textContent = '';
        errEl.hidden = true;
      }
      setNotice(`已清空 ${PROVIDER_LABELS[provider]} 自定义 CLI 路径并恢复自动检测，正在重新探测…`, false);
      loadSettingsState(true);
    } catch (error) {
      if (signal.aborted) return;
      setNotice(`清空 CLI 路径失败：${formatError(error)}`, true);
    }
  };

  const updatePresetPreview = (provider) => {
    if (provider !== 'dsh') return;
    const pane = find('[data-ap-provider="dsh"]');
    if (!pane) return;
    const textarea = pane.querySelector('[data-ap-field="presetPlugins"]');
    const preview = pane.querySelector('[data-ap-preset-preview]');
    if (!textarea || !preview) return;
    const parsed = parsePresetPluginsYaml(textarea.value);
    if (parsed.errors.length) {
      preview.textContent = `YAML 校验失败：${parsed.errors.join('；')}`;
      preview.dataset.kind = 'error';
    } else if (parsed.plugins.length) {
      const rows = parsed.plugins.map((row) => `${row.id} → ${row.name}`).join('；');
      preview.textContent = `预览：注入 dsh chat preset 的额外插件行 ${parsed.plugins.length} 个：${rows}`;
      preview.dataset.kind = 'info';
    } else {
      preview.textContent = '预览：未配置额外 preset 插件行';
      preview.dataset.kind = 'info';
    }
  };

  const populateProvider = (provider, state) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const settings = (state && state.settings) || {};
    const cfg = providerSettingsOf(settings, provider);
    const setField = (name, value) => {
      const node = pane.querySelector(`[data-ap-field="${name}"]`);
      if (node) node.value = value == null ? '' : String(value);
    };
    const setChecked = (name, value) => {
      const node = pane.querySelector(`[data-ap-field="${name}"]`);
      if (node) node.checked = Boolean(value);
    };
    setChecked('enabled', cfg.enabled !== false);
    setField('cliPath', cfg.cliPath || '');
    setField('installationMethod', 'native-windows');
    setField('permissionMode', cfg.permissionMode || defaultPermissionFor(provider));
    setField('env', formatEnvText(cfg.env));
    const draft = ensureDraft(provider, cfg);
    setField('models', formatModelsText(draft.customModels));
    setField('aliases', formatAliases(draft.aliases));
    if (provider === 'claude') {
      setChecked('promptSuggestions', Boolean(cfg.promptSuggestions));
      setChecked('loadUserSettings', cfg.loadUserSettings !== false);
      setChecked('enableChrome', Boolean(cfg.enableChrome));
      renderOutputStyles(provider, cfg);
    }
    if (provider === 'codex') {
      setField('safeMode', cfg.safeMode || 'workspace-write');
      setChecked('enableUltraEffort', Boolean(cfg.enableUltraEffort));
      setField('responseStyle', cfg.responseStyle || 'pragmatic');
      setField('responseVerbosity', cfg.responseVerbosity || 'default');
      setField('reasoningSummary', cfg.reasoningSummary || 'detailed');
    }
    if (provider === 'dsh') {
      setChecked('codeMode', Boolean(cfg.codeMode));
      setField('presetPlugins', String(cfg.presetPlugins || ''));
      updatePresetPreview('dsh');
    }
    renderCliCard(provider, cfg);
    renderModelPicker(provider);
  };

  /* ---------------- env 片段管理 ---------------- */

  const renderSnippetsList = () => {
    const box = find('[data-ap-snippets-list]');
    if (!box) return;
    clearNode(box);
    if (!settingsUi.snippets.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '尚无 env 片段；可「保存当前 env 为片段」或「新建片段」。'));
      return;
    }
    settingsUi.snippets.forEach((snippet) => {
      const row = makeNode(doc, 'div', 'agent-panel-snippet-row');
      const head = makeNode(doc, 'div', 'agent-panel-row agent-panel-row-between');
      const title = makeNode(
        doc,
        'span',
        'agent-panel-snippet-title',
        `${snippet.name}（${SCOPE_LABELS[snippet.scope] || snippet.scope || 'shared'}）`,
      );
      head.appendChild(title);
      const actions = makeNode(doc, 'span', 'agent-panel-row');
      const insertBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '插入');
      insertBtn.type = 'button';
      insertBtn.dataset.apSnippetInsert = String(snippet.id || '');
      const editBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '编辑');
      editBtn.type = 'button';
      editBtn.dataset.apSnippetEdit = String(snippet.id || '');
      const delBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small agent-panel-btn-danger', '删除');
      delBtn.type = 'button';
      delBtn.dataset.apSnippetDelete = String(snippet.id || '');
      actions.appendChild(insertBtn);
      actions.appendChild(editBtn);
      actions.appendChild(delBtn);
      head.appendChild(actions);
      row.appendChild(head);
      if (snippet.description) row.appendChild(makeNode(doc, 'div', 'agent-panel-meta', snippet.description));
      if (snippet.envVars) {
        row.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', snippet.envVars));
      }
      box.appendChild(row);
    });
  };

  const openSnippetEditor = (snippet, scopeDefault, envVarsDefault) => {
    const editor = find('[data-ap-snippet-editor]');
    if (!editor) return;
    const editing = {
      id: snippet ? String(snippet.id || '') : '',
      scope: snippet ? String(snippet.scope || 'shared') : String(scopeDefault || 'shared'),
    };
    settingsUi.snippetEditing = editing;
    const nameEl = find('[data-ap-snippet-name]');
    const descEl = find('[data-ap-snippet-description]');
    const envEl = find('[data-ap-snippet-env]');
    if (nameEl) nameEl.value = snippet ? String(snippet.name || '') : '';
    if (descEl) descEl.value = snippet ? String(snippet.description || '') : '';
    if (envEl) envEl.value = snippet ? String(snippet.envVars || '') : String(envVarsDefault || '');
    const scopeEl = editor.querySelector('[data-ap-snippet-editor-scope]');
    if (scopeEl) scopeEl.textContent = SCOPE_LABELS[editing.scope] || editing.scope;
    editor.hidden = false;
    if (nameEl && typeof nameEl.focus === 'function') nameEl.focus();
  };

  const closeSnippetEditor = () => {
    settingsUi.snippetEditing = null;
    const editor = find('[data-ap-snippet-editor]');
    if (editor) editor.hidden = true;
  };

  const persistSnippets = async (nextSnippets, okMessage) => {
    const built = buildSnippetPatch(nextSnippets);
    if (built.error) {
      setNotice(`保存 env 片段失败：${built.error}`, true);
      return false;
    }
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify(built.patch),
      });
      if (signal.aborted) return false;
      const data = (body && body.data) || {};
      if (data.settings) {
        setStateSettings(data.settings);
        settingsUi.snippets = Array.isArray(data.settings.envSnippets)
          ? deepCopy(data.settings.envSnippets)
          : deepCopy(built.patch.envSnippets);
      } else {
        settingsUi.snippets = deepCopy(built.patch.envSnippets);
      }
      renderSnippetsList();
      setNotice(okMessage || '已保存 env 片段。', false);
      return true;
    } catch (error) {
      if (!signal.aborted) setNotice(`保存 env 片段失败：${formatError(error)}`, true);
      return false;
    }
  };

  const populateGeneral = (state) => {
    const settings = (state && state.settings) || {};
    const uiCfg = settings.ui || {};
    const inst = settings.install || {};
    const setValue = (selector, value) => {
      const node = find(selector);
      if (node) node.value = value == null ? '' : String(value);
    };
    setValue('[data-ap-general="defaultProvider"]', uiCfg.defaultProvider || 'claude');
    setValue('[data-ap-general="sourceMode"]', inst.sourceMode || 'auto');
    setValue('[data-ap-general="proxyUrl"]', inst.proxyUrl || '');
    setValue('[data-ap-general="systemPrompt"]', settings.systemPrompt || '');
    setValue('[data-ap-general="sharedEnvironmentVariables"]', settings.sharedEnvironmentVariables || '');
    const sessionCfg = settings.session || {};
    const maxBgRaw = Number(sessionCfg.maxBackgroundSessions);
    setValue(
      '[data-ap-general="maxBackgroundSessions"]',
      Number.isInteger(maxBgRaw) && maxBgRaw >= 0 && maxBgRaw <= 8 ? maxBgRaw : 4,
    );
    const adminEl = find('[data-ap-general="allowAdmin"]');
    if (adminEl) adminEl.checked = Boolean(inst.allowAdmin);
    settingsUi.snippets = Array.isArray(settings.envSnippets) ? deepCopy(settings.envSnippets) : [];
    renderSnippetsList();
    const statusEl = find('[data-ap-general-status]');
    if (statusEl) {
      const when = state && state.checkedAt ? new Date(state.checkedAt).toLocaleString() : '—';
      statusEl.textContent = state
        ? `平台 ${state.platform || '—'}/${state.arch || '—'} · 插件 v${state.pluginVersion || '—'} · 检查时间 ${when}`
        : '尚未读取';
    }
  };

  const populateFromState = (state) => {
    populateGeneral(state);
    const settings = (state && state.settings) || {};
    const defaultProvider = settings.ui && settings.ui.defaultProvider;
    if (!settingsUi.providerPicked && PROVIDERS.includes(defaultProvider)) {
      settingsUi.activeProvider = defaultProvider;
    } else if (!PROVIDERS.includes(settingsUi.activeProvider)) {
      settingsUi.activeProvider = 'claude';
    }
    PROVIDERS.forEach((provider) => populateProvider(provider, state));
    renderInstallRows();
    markClean();
    switchSettingsTab(settingsUi.activeTab || 'general');
  };

  /* ---------------- 来源展示 ---------------- */

  const renderSources = (target) => {
    const box = find(`[data-ap-sources="${target}"]`);
    if (!box) return;
    clearNode(box);
    const raw = settingsUi.sources[target];
    if (!raw) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '尚未加载来源候选（点击「加载 / 刷新」探测可达性）。'));
      return;
    }
    const desc = describeSources(target, raw);
    const formName = `ap-source-${target}`;
    const autoRow = makeNode(doc, 'label', 'agent-panel-check');
    const autoInput = makeNode(doc, 'input', '');
    autoInput.type = 'radio';
    autoInput.name = formName;
    autoInput.value = '';
    autoInput.dataset.apSourceRadio = target;
    autoInput.checked = desc.sourceId === '';
    autoRow.appendChild(autoInput);
    autoRow.appendChild(makeNode(
      doc,
      'span',
      'agent-panel-source-text',
      `自动（auto 排序，默认：${desc.candidates.map((c) => c.sourceId).join(' → ') || '—'}）`,
    ));
    box.appendChild(autoRow);
    desc.candidates.forEach((cand, index) => {
      const row = makeNode(doc, 'label', 'agent-panel-check agent-panel-source-row');
      const input = makeNode(doc, 'input', '');
      input.type = 'radio';
      input.name = formName;
      input.value = cand.sourceId;
      input.dataset.apSourceRadio = target;
      input.checked = desc.sourceId === cand.sourceId;
      row.appendChild(input);
      const latency = cand.latencyMs == null ? '' : `（${cand.latencyMs}ms）`;
      const probeError = cand.probeError ? ` · ${cand.probeError}` : '';
      const text = `${index + 1}. ${cand.label} [${cand.trustLabel}] · ${cand.reachableLabel}${latency}${probeError} · 校验：${cand.checksumLabel} · ${cand.baseUrl}`;
      row.appendChild(makeNode(doc, 'span', 'agent-panel-source-text', text));
      box.appendChild(row);
    });
    box.appendChild(makeNode(
      doc,
      'div',
      'agent-panel-meta',
      `来源模式：${desc.sourceMode} · 代理：${desc.proxyConfigured ? '已配置' : '未配置'} · 当前手选：${desc.sourceId || '自动'}`,
    ));
  };

  /* ---------------- 安装列表（CC Switch 风格） ---------------- */

  const renderInstallRow = (row) => {
    const rowEl = makeNode(doc, 'div', 'agent-panel-target-row');
    rowEl.dataset.apInstallRow = row.id;
    rowEl.dataset.apFound = row.found ? 'true' : 'false';
    rowEl.appendChild(makeNode(doc, 'span', 'agent-panel-target-icon', row.label.slice(0, 1).toUpperCase()));
    const main = makeNode(doc, 'div', 'agent-panel-target-main');
    const title = makeNode(doc, 'div', 'agent-panel-target-title');
    title.appendChild(makeNode(doc, 'strong', '', row.label));
    if (row.sourceLabel) title.appendChild(makeNode(doc, 'span', 'agent-panel-badge', row.sourceLabel));
    title.appendChild(makeNode(doc, 'span', 'agent-panel-target-version', row.versionText));
    if (row.updateHint) {
      title.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-badge-update', row.updateHint));
    }
    main.appendChild(title);
    if (row.path) main.appendChild(makeNode(doc, 'div', 'agent-panel-meta agent-panel-target-path', row.path));
    main.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `要求 / 说明：${row.requirement}`));
    row.notes.forEach((note) => main.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `• ${note}`)));
    if (row.desktopPath) {
      main.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-meta',
        `Desktop（只读共存）：${row.desktopPath}${row.desktopVersion ? ` v${row.desktopVersion}` : ''}`,
      ));
    }
    if (row.errorMessage) {
      main.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-error',
        `检查更新失败（${row.errorCode || 'E_UNKNOWN'}）：${row.errorMessage}`,
      ));
    }
    rowEl.appendChild(main);
    const actions = makeNode(doc, 'div', 'agent-panel-target-actions');
    if (row.primaryAction) {
      const btn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', row.primaryAction.label);
      btn.type = 'button';
      if (row.primaryAction.kind === 'external') {
        btn.dataset.apOpenExternal = row.primaryAction.target;
      } else {
        btn.dataset.apInstallPlan = row.id;
        btn.dataset.apPlanAction = row.primaryAction.action;
      }
      btn.disabled = settingsUi.installBusy;
      actions.appendChild(btn);
    }
    if (row.hasDisplaySwitch) {
      const label = makeNode(doc, 'label', 'agent-panel-check agent-panel-switch');
      const cb = makeNode(doc, 'input', '');
      cb.type = 'checkbox';
      cb.dataset.apProviderEnabled = row.id;
      cb.checked = row.providerEnabled !== false;
      cb.disabled = settingsUi.installBusy;
      label.appendChild(cb);
      label.appendChild(makeNode(doc, 'span', '', '显示'));
      actions.appendChild(label);
    }
    const more = doc.createElement('details');
    more.className = 'agent-panel-more';
    const summary = doc.createElement('summary');
    summary.className = 'agent-panel-meta';
    summary.textContent = '更多';
    more.appendChild(summary);
    const menu = makeNode(doc, 'div', 'agent-panel-more-menu');
    row.moreActions.forEach((action) => {
      const btn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', action.label);
      btn.type = 'button';
      if (action.kind === 'external') {
        btn.dataset.apOpenExternal = action.target;
      } else {
        btn.dataset.apInstallPlan = row.id;
        btn.dataset.apPlanAction = action.action;
      }
      btn.disabled = settingsUi.installBusy;
      menu.appendChild(btn);
    });
    more.appendChild(menu);
    actions.appendChild(more);
    rowEl.appendChild(actions);
    return rowEl;
  };

  const renderInstallRows = () => {
    const lastEl = find('[data-ap-updates-last]');
    const statusEl = find('[data-ap-updates-status]');
    const upgradeBtn = find('[data-ap-action="upgrade-all"]');
    const groupsBox = find('[data-ap-install-groups]');
    const updDesc = describeUpdates(settingsUi.updates);
    if (lastEl) {
      lastEl.textContent = settingsUi.updates
        ? `上次检查：${updDesc.checkedAtText}${updDesc.cached ? '（缓存）' : ''}`
        : '尚未检查更新';
    }
    if (statusEl) {
      if (settingsUi.updatesLoading) statusEl.textContent = '正在检查更新…';
      else if (settingsUi.updatesError) statusEl.textContent = `检查更新失败：${settingsUi.updatesError}`;
      else if (settingsUi.updates) statusEl.textContent = '检查更新完成（逐目标错误已隔离显示）。';
      else statusEl.textContent = '';
    }
    if (!groupsBox) return;
    clearNode(groupsBox);
    if (!settingsUi.state) {
      groupsBox.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '正在读取环境状态…'));
      if (upgradeBtn) {
        upgradeBtn.textContent = '全部升级 (0)';
        upgradeBtn.disabled = true;
      }
      return;
    }
    const groups = installRowGroups(currentEnv(), settingsUi.updates, currentSettings());
    if (upgradeBtn) {
      upgradeBtn.textContent = `全部升级 (${groups.upgradeTargets.length})`;
      upgradeBtn.dataset.upgradeCount = String(groups.upgradeTargets.length);
      upgradeBtn.disabled = settingsUi.installBusy
        || settingsUi.updatesLoading
        || groups.upgradeTargets.length === 0;
    }
    const renderGroup = (title, rows) => {
      const groupEl = makeNode(doc, 'div', 'agent-panel-install-group');
      groupEl.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', `${title} · ${rows.length}`));
      rows.forEach((row) => groupEl.appendChild(renderInstallRow(row)));
      groupsBox.appendChild(groupEl);
    };
    renderGroup('已安装', groups.installed);
    renderGroup('未检测到', groups.missing);
  };

  /* ---------------- 确认框（单个 / 批量合并） ---------------- */

  const appendValidityLine = (host, plans) => {
    const validity = formatPlanValidity(plans);
    const line = makeNode(doc, 'div', 'agent-panel-meta agent-panel-plan-validity', validity.text);
    line.dataset.apPlanValidity = '';
    line.dataset.state = validity.expired ? 'expired' : 'active';
    line.setAttribute('role', 'status');
    host.appendChild(line);
    return validity;
  };

  const appendRegenerateAction = (row) => {
    const regenBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '重新生成计划');
    regenBtn.type = 'button';
    regenBtn.dataset.apConfirmRegenerate = '';
    row.appendChild(regenBtn);
  };

  const renderConfirmSingle = (host, plan) => {
    const desc = describePlan(plan);
    const validity = formatPlanValidity(plan);
    host.appendChild(makeNode(doc, 'h2', 'agent-panel-title agent-panel-confirm-title', `确认安装计划：${desc.targetLabel}（${desc.actionLabel}）`));
    appendValidityLine(host, plan);
    if (settingsUi.confirmError) {
      const errBox = makeNode(doc, 'div', 'agent-panel-error agent-panel-confirm-error', settingsUi.confirmError);
      errBox.setAttribute('role', 'alert');
      host.appendChild(errBox);
    }
    if (desc.blocked) {
      host.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-error',
        `无法执行：${desc.blockedCode || ''} ${desc.blockedMessage || ''}`.trim(),
      ));
    }
    if (validity.expired) {
      const expBox = makeNode(doc, 'div', 'agent-panel-error agent-panel-plan-expired', `安装计划已过期（TTL ${validity.ttlSeconds}s），确认已禁用；请点击「重新生成计划」。`);
      expBox.setAttribute('role', 'alert');
      host.appendChild(expBox);
    }
    const info = makeNode(doc, 'div', 'agent-panel-card');
    appendKv(doc, info, '目标', `${desc.targetLabel}（${desc.target}）`);
    appendKv(doc, info, '动作 / 版本', `${desc.actionLabel} → ${desc.version || '—'}（${desc.packageSpec || '—'}）`);
    appendKv(doc, info, '平台', `${desc.platform || '—'} / ${desc.arch || '—'}`);
    appendKv(doc, info, '权限 / UAC', desc.permissionNote);
    appendKv(doc, info, '来源顺序', desc.sourceOrder.join(' → ') || '—');
    if (desc.registries.length) appendKv(doc, info, 'Registries', desc.registries.join(' , '));
    appendKv(doc, info, '校验方式', desc.checksumNote);
    if (desc.rollback.strategy || desc.rollback.commands.length) {
      appendKv(doc, info, '回滚策略', desc.rollback.strategy || '—');
      if (desc.rollback.commands.length) appendKv(doc, info, '回滚命令', desc.rollback.commands.join('\n'));
      if (desc.rollback.oldVersion) appendKv(doc, info, '旧版本', desc.rollback.oldVersion);
    }
    if (desc.macNote) info.appendChild(makeNode(doc, 'div', 'agent-panel-warn', desc.macNote));
    host.appendChild(info);

    if (desc.prechecks.length) {
      const sec = makeNode(doc, 'div', 'agent-panel-card');
      sec.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', '预检'));
      desc.prechecks.forEach((check) => {
        sec.appendChild(makeNode(
          doc,
          check.ok ? 'agent-panel-meta' : 'agent-panel-error',
          `${check.ok ? '✓' : '✗'} ${check.id}：${check.detail}`,
        ));
      });
      host.appendChild(sec);
    }

    const stepsSec = makeNode(doc, 'div', 'agent-panel-card');
    stepsSec.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', '将执行命令'));
    desc.steps.forEach((step, index) => {
      const row = makeNode(doc, 'div', 'agent-panel-step');
      row.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-step-title',
        `${index + 1}. ${step.title}${step.requiresAdmin ? '（需要管理员权限 / UAC）' : ''}`,
      ));
      row.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', step.cmd || '（内置步骤，无外部命令）'));
      row.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-meta',
        `类型 ${step.type} · shell ${step.shell}${step.timeoutS ? ` · 超时 ${step.timeoutS}s` : ''}`,
      ));
      stepsSec.appendChild(row);
    });
    host.appendChild(stepsSec);

    const targetSec = makeNode(doc, 'div', 'agent-panel-card');
    targetSec.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', '全局落点 / 权限 / 副作用'));
    desc.expectedPaths.forEach((path) => {
      targetSec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `• 落点：${path}`));
    });
    desc.sideEffects.forEach((warning) => {
      targetSec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `• 副作用：${warning}`));
    });
    host.appendChild(targetSec);

    if (desc.manual.url || desc.manual.commands.length || desc.manual.wingetAlternative || desc.manual.portableZip) {
      const manualSec = makeNode(doc, 'div', 'agent-panel-card');
      manualSec.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', '手动指引 / 备选'));
      if (desc.manual.url) manualSec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `链接：${desc.manual.url}`));
      if (desc.manual.commands.length) {
        manualSec.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', desc.manual.commands.join('\n')));
      }
      if (desc.manual.wingetAlternative) {
        manualSec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `winget：${desc.manual.wingetAlternative}`));
      }
      if (desc.manual.portableZip) {
        manualSec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `便携包：${desc.manual.portableZip}`));
      }
      host.appendChild(manualSec);
    }

    const row = makeNode(doc, 'div', 'agent-panel-row agent-panel-confirm-actions');
    const cancelBtn = makeNode(doc, 'button', 'agent-panel-btn', '取消');
    cancelBtn.type = 'button';
    cancelBtn.dataset.apInstallConfirmCancel = '';
    cancelBtn.setAttribute('autofocus', '');
    row.appendChild(cancelBtn);
    if (validity.expired) appendRegenerateAction(row);
    const confirmBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '确认并开始安装');
    confirmBtn.type = 'button';
    confirmBtn.dataset.apInstallConfirmConfirm = '';
    confirmBtn.disabled = desc.blocked || settingsUi.installBusy || validity.expired;
    row.appendChild(confirmBtn);
    host.appendChild(row);
    if (typeof cancelBtn.focus === 'function') cancelBtn.focus();
  };

  const renderConfirmBatch = (host, batch) => {
    const summary = describeBatch(batch.plans);
    const plans = batch.plans.map((entry) => (entry && entry.plan ? entry.plan : entry));
    const validity = formatPlanValidity(plans);
    host.appendChild(makeNode(
      doc,
      'h2',
      'agent-panel-title agent-panel-confirm-title',
      `确认批量升级计划（${summary.count} 个目标，按 node → npm → dsh → claude → codex 串行）`,
    ));
    appendValidityLine(host, plans);
    if (settingsUi.confirmError) {
      const errBox = makeNode(doc, 'div', 'agent-panel-error agent-panel-confirm-error', settingsUi.confirmError);
      errBox.setAttribute('role', 'alert');
      host.appendChild(errBox);
    }
    if (summary.blocked.length) {
      summary.blocked.forEach((item) => {
        host.appendChild(makeNode(
          doc,
          'div',
          'agent-panel-error',
          `无法执行 ${item.targetLabel}：${item.code || ''} ${item.message || ''}`.trim(),
        ));
      });
    }
    if (summary.expired.length) {
      const expBox = makeNode(
        doc,
        'div',
        'agent-panel-error agent-panel-plan-expired',
        `以下计划已过期（TTL ${validity.ttlSeconds}s），请点击「重新生成计划」：${summary.expired.map((item) => item.targetLabel).join('、')}`,
      );
      expBox.setAttribute('role', 'alert');
      host.appendChild(expBox);
    }
    summary.items.forEach((item) => {
      const desc = item.desc;
      const sec = makeNode(doc, 'div', 'agent-panel-card');
      sec.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', `${desc.targetLabel}（${desc.actionLabel}）`));
      appendKv(doc, sec, '动作 / 版本', `${desc.actionLabel} → ${desc.version || '—'}（${desc.packageSpec || '—'}）`);
      appendKv(doc, sec, '权限 / UAC', desc.permissionNote);
      appendKv(doc, sec, '来源顺序', desc.sourceOrder.join(' → ') || '—');
      if (desc.blocked) {
        sec.appendChild(makeNode(doc, 'div', 'agent-panel-error', `blocked：${desc.blockedCode || ''} ${desc.blockedMessage || ''}`.trim()));
      }
      if (item.expired) sec.appendChild(makeNode(doc, 'div', 'agent-panel-error', `计划已过期（TTL ${desc.ttlSeconds || validity.ttlSeconds}s）`));
      desc.steps.forEach((step, index) => {
        sec.appendChild(makeNode(doc, 'div', 'agent-panel-step-title', `${index + 1}. ${step.title}`));
        sec.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', step.cmd || '（内置步骤，无外部命令）'));
      });
      sec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `副作用：${desc.sideEffects.join('；')}`));
      host.appendChild(sec);
    });
    const row = makeNode(doc, 'div', 'agent-panel-row agent-panel-confirm-actions');
    const cancelBtn = makeNode(doc, 'button', 'agent-panel-btn', '取消');
    cancelBtn.type = 'button';
    cancelBtn.dataset.apInstallConfirmCancel = '';
    cancelBtn.setAttribute('autofocus', '');
    row.appendChild(cancelBtn);
    if (summary.expired.length || validity.expired) appendRegenerateAction(row);
    const confirmBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '确认并开始全部升级');
    confirmBtn.type = 'button';
    confirmBtn.dataset.apInstallConfirmConfirm = '';
    confirmBtn.disabled = !summary.canConfirm || settingsUi.installBusy || validity.expired;
    row.appendChild(confirmBtn);
    host.appendChild(row);
    if (typeof cancelBtn.focus === 'function') cancelBtn.focus();
  };

  const renderExpiredConfirm = (host) => {
    const expired = settingsUi.expiredPlan || {};
    const title = expired.batch ? '批量升级计划已过期' : '安装计划已过期';
    host.appendChild(makeNode(doc, 'h2', 'agent-panel-title agent-panel-confirm-title', title));
    const msg = settingsUi.confirmError || '安装计划已过期或已失效，旧计划已清理；请重新生成计划后再确认。';
    const errBox = makeNode(doc, 'div', 'agent-panel-error agent-panel-confirm-error agent-panel-plan-expired', msg);
    errBox.setAttribute('role', 'alert');
    host.appendChild(errBox);
    host.appendChild(makeNode(
      doc,
      'div',
      'agent-panel-meta',
      '旧计划已清理，不会重复提交过期令牌；点击「重新生成计划」会按原目标与动作重新执行只读预检并生成新的确认计划。',
    ));
    const row = makeNode(doc, 'div', 'agent-panel-row agent-panel-confirm-actions');
    const cancelBtn = makeNode(doc, 'button', 'agent-panel-btn', '取消');
    cancelBtn.type = 'button';
    cancelBtn.dataset.apInstallConfirmCancel = '';
    cancelBtn.setAttribute('autofocus', '');
    row.appendChild(cancelBtn);
    appendRegenerateAction(row);
    host.appendChild(row);
    if (typeof cancelBtn.focus === 'function') cancelBtn.focus();
  };

  const startPlanTimer = () => {
    stopPlanTimer();
    if (typeof setInterval !== 'function') return;
    settingsUi.planTimer = setInterval(() => {
      if (!settingsUi.plan && !settingsUi.batch) {
        stopPlanTimer();
        return;
      }
      if (settingsUi.installBusy) return;
      const now = Date.now();
      const plans = settingsUi.batch
        ? settingsUi.batch.plans.map((entry) => (entry && entry.plan ? entry.plan : entry))
        : (settingsUi.plan ? [settingsUi.plan] : []);
      if (!plans.length) {
        stopPlanTimer();
        return;
      }
      if (plans.some((plan) => isPlanExpired(plan, now))) {
        stopPlanTimer();
        renderConfirm();
        return;
      }
      const validityEl = settingsUi.confirmEl && typeof settingsUi.confirmEl.querySelector === 'function'
        ? settingsUi.confirmEl.querySelector('[data-ap-plan-validity]')
        : null;
      if (validityEl) {
        const validity = formatPlanValidity(plans, now);
        validityEl.textContent = validity.text;
        validityEl.dataset.state = 'active';
      }
    }, 1000);
  };

  const renderConfirm = () => {
    const host = find('[data-ap-install-confirm]');
    if (!host) return;
    settingsUi.confirmEl = host;
    clearNode(host);
    if (settingsUi.batch && settingsUi.installBusy) {
      /* 批量升级执行中：弹窗已关闭，进度回到设置页 progress card；保留 batch 给循环使用 */
      stopPlanTimer();
      closeConfirmDialogNode(host);
      return;
    }
    if (settingsUi.batch) {
      openConfirmDialogNode(host);
      renderConfirmBatch(host, settingsUi.batch);
      const plans = settingsUi.batch.plans.map((entry) => (entry && entry.plan ? entry.plan : entry));
      if (plans.some((plan) => isPlanExpired(plan))) stopPlanTimer();
      else startPlanTimer();
      return;
    }
    const plan = settingsUi.plan;
    if (plan) {
      openConfirmDialogNode(host);
      renderConfirmSingle(host, plan);
      if (isPlanExpired(plan)) stopPlanTimer();
      else startPlanTimer();
      return;
    }
    if (settingsUi.expiredPlan) {
      openConfirmDialogNode(host);
      renderExpiredConfirm(host);
      stopPlanTimer();
      return;
    }
    stopPlanTimer();
    closeConfirmDialogNode(host);
  };

  /* ---------------- 进度 ---------------- */

  const renderJob = () => {
    const box = find('[data-ap-install-progress]');
    if (!box) return;
    clearNode(box);
    const job = settingsUi.job;
    if (!job) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    const desc = describeJob(job);
    const head = makeNode(doc, 'div', 'agent-panel-row agent-panel-row-between');
    head.appendChild(makeNode(doc, 'h4', 'agent-panel-title', `安装任务：${desc.targetLabel || desc.target} · ${desc.phaseLabel}`));
    if (!desc.terminal) {
      const cancelBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-danger', '取消任务');
      cancelBtn.type = 'button';
      cancelBtn.dataset.apInstallCancel = '';
      head.appendChild(cancelBtn);
    }
    box.appendChild(head);
    box.appendChild(makeNode(
      doc,
      'div',
      'agent-panel-meta',
      `任务 ${desc.id} · 目标 ${desc.target} · 版本 ${desc.resolvedVersion || '—'} · 阶段 ${desc.phase}`,
    ));
    if (desc.bytesTotal > 0) {
      const bar = makeNode(doc, 'div', 'agent-panel-progress');
      const fill = makeNode(doc, 'div', 'agent-panel-progress-bar');
      fill.style.width = `${desc.percent == null ? 0 : desc.percent}%`;
      bar.appendChild(fill);
      box.appendChild(bar);
      box.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-meta',
        `进度：${desc.bytesDone}/${desc.bytesTotal} 字节（${desc.percent == null ? '—' : desc.percent}%）`,
      ));
    }
    if (desc.steps.length) {
      const list = makeNode(doc, 'div', 'agent-panel-steps');
      desc.steps.forEach((step) => {
        const row = makeNode(doc, 'div', 'agent-panel-step-row', `${step.statusLabel} · ${step.title}`);
        row.dataset.apStepStatus = step.status;
        list.appendChild(row);
      });
      box.appendChild(list);
    }
    if (desc.logsTail.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-section-title', '日志尾部'));
      box.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', desc.logsTail.map((l) => `[${l.level}] ${l.text}`).join('\n')));
    }
    if (desc.phase === 'done') {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-warn', `安装完成（版本 ${desc.resolvedVersion || '—'}）。点击「重新探测」刷新依赖状态。`));
    } else if (desc.phase === 'cancelled') {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '任务已取消；失败 / 取消不会残留下载临时文件。'));
    } else if (desc.phase === 'failed' || desc.errorCode) {
      const guid = errorGuidance(desc.errorCode, { plan: settingsUi.guidancePlan });
      const errBox = makeNode(doc, 'div', 'agent-panel-error');
      errBox.setAttribute('role', 'alert');
      errBox.appendChild(makeNode(doc, 'div', 'agent-panel-error-title', `${guid.title}${desc.errorCode ? `（${desc.errorCode}）` : ''}`));
      if (desc.errorMessage) errBox.appendChild(makeNode(doc, 'div', '', desc.errorMessage));
      if (desc.rollbackHint) errBox.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', `回滚提示：\n${desc.rollbackHint}`));
      guid.lines.forEach((line) => errBox.appendChild(makeNode(doc, 'div', 'agent-panel-meta', line)));
      if (guid.manualCommands.length) errBox.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', guid.manualCommands.join('\n')));
      box.appendChild(errBox);
    }
  };

  /* ---------------- 模型发现 / 检查更新 / 外部打开 ---------------- */

  const applyDiscovery = (provider, data) => {
    const settings = deepCopy(currentSettings());
    settings.providers = settings.providers || {};
    const cfg = settings.providers[provider] || (settings.providers[provider] = {});
    if (Array.isArray(data.models)) cfg.discoveredModels = data.models;
    if (provider === 'claude' && Array.isArray(data.outputStyles)) {
      cfg.discoveredOutputStyles = data.outputStyles;
    }
    setStateSettings(settings);
  };

  const discoverModels = async (provider) => {
    if (!PROVIDERS.includes(provider)) return;
    const st = discoveryFor(provider);
    if (st.status === 'loading') return;
    settingsUi.discovery[provider] = {
      ...newDiscoveryState(),
      status: 'loading',
    };
    renderModelPicker(provider);
    try {
      const body = await call(`${BASE}/models?provider=${encodeURIComponent(provider)}&refresh=1`);
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      applyDiscovery(provider, data);
      const models = Array.isArray(data.models) ? data.models : [];
      settingsUi.discovery[provider] = {
        status: 'ready',
        error: null,
        errorText: '',
        discoveredAt: Number(data.discoveredAt) || Date.now(),
        cached: Boolean(data.cached),
        count: models.length,
        source: String(data.discoverySource || ''),
      };
      if (provider === 'claude') renderOutputStyles(provider, providerSettingsOf(currentSettings(), provider));
      renderModelPicker(provider);
      setNotice(
        models.length
          ? `已发现 ${PROVIDER_LABELS[provider]} 模型：${models.length} 个（可在「浏览模型」勾选启用）。`
          : `${PROVIDER_LABELS[provider]} 发现完成，但未返回任何模型；请检查 CLI 配置或查看设置页错误提示。`,
        models.length === 0,
      );
    } catch (error) {
      if (signal.aborted) return;
      const info = errorInfo(error);
      settingsUi.discovery[provider] = {
        status: 'failed',
        error: info,
        errorText: formatError(error),
        discoveredAt: 0,
        cached: false,
        count: 0,
        source: '',
      };
      renderModelPicker(provider);
      setNotice(`模型发现失败：${formatError(error)}`, true);
    }
  };

  const checkUpdates = async (refresh) => {
    if (settingsUi.updatesLoading) return;
    settingsUi.updatesLoading = true;
    settingsUi.updatesError = '';
    renderInstallRows();
    try {
      const body = await call(`${BASE}/updates${refresh ? '?refresh=1' : ''}`);
      if (signal.aborted) return;
      const data = (body && body.data) || null;
      if (data) settingsUi.updates = data;
      settingsUi.updatesError = '';
      if (refresh) setNotice('已检查更新。', false);
    } catch (error) {
      if (signal.aborted) return;
      settingsUi.updatesError = formatError(error);
      setNotice(`检查更新失败：${settingsUi.updatesError}`, true);
    } finally {
      if (!signal.aborted) {
        settingsUi.updatesLoading = false;
        renderInstallRows();
      }
    }
  };

  const openExternal = async (target) => {
    try {
      const body = await call(`${BASE}/open-external`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ target }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      setNotice(
        data.opened
          ? `已打开 ${target === 'ccSwitch' ? 'CC Switch 官网下载页' : (target === 'hermes' ? 'Hermes 官网下载页（Hermes-Setup.exe）' : target)}（系统浏览器）。`
          : '无法打开系统浏览器，请检查系统默认浏览器设置。',
        !data.opened,
      );
    } catch (error) {
      if (signal.aborted) return;
      setNotice(`打开外部链接失败：${formatError(error)}`, true);
    }
  };

  const toggleProviderEnabled = async (provider, enabled) => {
    if (!PROVIDERS.includes(provider)) return;
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ providers: { [provider]: { enabled: Boolean(enabled) } } }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      if (data.settings) {
        setStateSettings(data.settings);
      } else {
        const settings = deepCopy(currentSettings());
        settings.providers = settings.providers || {};
        settings.providers[provider] = { ...(settings.providers[provider] || {}), enabled: Boolean(enabled) };
        setStateSettings(settings);
      }
      populateProvider(provider, settingsUi.state || {});
      renderInstallRows();
      setNotice(`${PROVIDER_LABELS[provider]} 显示开关已${enabled ? '开启' : '关闭'}（providers.${provider}.enabled）。`, false);
    } catch (error) {
      if (signal.aborted) return;
      renderInstallRows();
      setNotice(`更新 ${PROVIDER_LABELS[provider]} 显示开关失败：${formatError(error)}`, true);
    }
  };

  /* ---------------- 任务监听（单任务 + 批量等待） ---------------- */

  const resolveJobWaiters = (jobId, job) => {
    const key = String(jobId || '');
    const list = settingsUi.jobWaiters[key];
    if (!list || !list.length) return;
    delete settingsUi.jobWaiters[key];
    list.forEach((fn) => {
      try {
        fn(job || null);
      } catch (_) {
        /* ignore */
      }
    });
  };

  const waitForJob = (jobId) => {
    if (settingsUi.jobId === jobId && settingsUi.job && isTerminalPhase(settingsUi.job.phase)) {
      return Promise.resolve(settingsUi.job);
    }
    return new Promise((resolve) => {
      const key = String(jobId || '');
      const list = settingsUi.jobWaiters[key] || [];
      list.push(resolve);
      settingsUi.jobWaiters[key] = list;
    });
  };

  const startInstallWatch = (jobId) => {
    closeInstallWatch();
    const finishWatch = (job) => {
      if (job && settingsUi.jobId === jobId) settingsUi.job = job;
      renderJob();
      closeInstallWatch();
      settingsUi.installBusy = false;
      renderInstallRows();
      resolveJobWaiters(jobId, job || settingsUi.job);
      if (job && job.phase === 'done' && !settingsUi.batch) loadSettingsState(true);
    };
    const applyEvent = (type, payload) => {
      if (signal.aborted || settingsUi.jobId !== jobId) return;
      if (type === 'snapshot' || type === 'done' || type === 'error') {
        if (payload && typeof payload === 'object') settingsUi.job = payload;
      } else if (type === 'progress') {
        settingsUi.job = { ...(settingsUi.job || {}), ...(payload || {}) };
      } else if (type === 'log') {
        const prev = settingsUi.job || {};
        const logs = Array.isArray(prev.logs) ? prev.logs.slice() : [];
        logs.push(payload || {});
        settingsUi.job = { ...prev, logs };
      }
      renderJob();
      const phase = settingsUi.job && settingsUi.job.phase;
      if (isTerminalPhase(phase)) finishWatch(settingsUi.job);
    };
    if (typeof EventSource !== 'undefined') {
      try {
        const source = new EventSource(`${BASE}/install/events?jobId=${encodeURIComponent(jobId)}`);
        settingsUi.installSse = source;
        ['snapshot', 'progress', 'log', 'done', 'error'].forEach((type) => {
          source.addEventListener(type, (message) => {
            if (settingsUi.installSse !== source) return;
            let parsed;
            try {
              parsed = JSON.parse(message.data);
            } catch (_) {
              return;
            }
            applyEvent(String((parsed && parsed.event) || type), parsed && parsed.data);
          });
        });
        source.onerror = () => {
          if (settingsUi.installSse !== source) return;
          if (source.readyState === 2) {
            try {
              source.close();
            } catch (_) {
              /* ignore */
            }
            settingsUi.installSse = null;
          }
        };
      } catch (_) {
        settingsUi.installSse = null;
      }
    }
    let polling = false;
    settingsUi.installPollTimer = setInterval(async () => {
      if (signal.aborted || settingsUi.jobId !== jobId) {
        closeInstallWatch();
        return;
      }
      if (polling) return;
      polling = true;
      try {
        const body = await call(`${BASE}/install/job?jobId=${encodeURIComponent(jobId)}`);
        if (signal.aborted || settingsUi.jobId !== jobId) return;
        const job = (body && body.data && body.data.job) || null;
        if (job) {
          settingsUi.job = job;
          renderJob();
          if (isTerminalPhase(job.phase)) finishWatch(job);
        }
      } catch (_) {
        /* 轮询失败不打断 SSE；下个周期再试 */
      } finally {
        polling = false;
      }
    }, 1500);
  };

  /* ---------------- 单个安装计划 ---------------- */

  const requestPlan = async (target, actionArg) => {
    if (settingsUi.installBusy) return;
    const actionSel = find(`[data-ap-install-action="${target}"]`);
    const action = actionArg || (actionSel ? actionSel.value : 'install');
    const radio = find(`[data-ap-source-radio="${target}"]:checked`);
    let sourceId = radio ? String(radio.value || '') : '';
    if (!radio) {
      const inst = (currentSettings().install) || {};
      sourceId = String((inst.sourceId && inst.sourceId[target]) || '');
    }
    setNotice(`正在生成安装计划（只读预检）：${targetLabel(target)}…`, false);
    try {
      const body = await call(`${BASE}/install/plan`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ target, action, sourceId }),
      });
      if (signal.aborted) return;
      settingsUi.batch = null;
      settingsUi.plan = (body && body.data) || null;
      settingsUi.guidancePlan = settingsUi.plan ? describePlan(settingsUi.plan) : null;
      settingsUi.confirmError = '';
      settingsUi.expiredPlan = null;
      settingsUi.lastPlanRequest = { batch: false, target, action };
      renderConfirm();
      setNotice('安装计划已生成：请核对命令、落点、副作用与回滚后再确认（默认焦点在取消）。', false);
    } catch (error) {
      if (signal.aborted) return;
      const guid = errorGuidance(errorInfo(error).code, { plan: settingsUi.guidancePlan });
      setNotice(`生成安装计划失败：${formatError(error)}${guid.lines.length ? `；${guid.title}：${guid.lines.join(' ')}` : ''}`, true);
    }
  };

  const confirmInstall = async () => {
    const plan = settingsUi.plan;
    if (!plan || settingsUi.installBusy) return;
    const planId = String(plan.planId || '');
    const confirmToken = String(plan.confirmToken || '');
    if (!planId || !confirmToken) {
      const msg = '安装计划缺少 planId / confirmToken，请重新生成计划。';
      settingsUi.confirmError = msg;
      setNotice(msg, true);
      renderConfirm();
      return;
    }
    if (isPlanExpired(plan)) {
      const validity = formatPlanValidity(plan);
      const msg = `安装计划已过期（TTL ${validity.ttlSeconds}s），请点击「重新生成计划」。`;
      settingsUi.confirmError = msg;
      settingsUi.lastPlanRequest = settingsUi.lastPlanRequest || {
        batch: false,
        target: String(plan.target || ''),
        action: String(plan.action || 'install'),
      };
      setNotice(msg, true);
      renderConfirm();
      return;
    }
    settingsUi.confirmError = '';
    setNotice('正在启动安装任务…', false);
    try {
      const body = await call(`${BASE}/install/start`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ planId, confirmToken }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      settingsUi.jobId = String(data.jobId || '');
      settingsUi.job = data.job || null;
      settingsUi.plan = null;
      settingsUi.confirmError = '';
      settingsUi.expiredPlan = null;
      settingsUi.installBusy = true;
      renderConfirm();
      renderJob();
      renderInstallRows();
      if (settingsUi.jobId) startInstallWatch(settingsUi.jobId);
      setNotice(`安装任务已启动：${settingsUi.jobId}`, false);
    } catch (error) {
      if (signal.aborted) return;
      settingsUi.installBusy = false;
      const info = errorInfo(error);
      if (info.code === 'E_PLAN_EXPIRED') {
        enterExpiredState(false, `启动安装失败：安装计划已过期或已失效（${info.code}），旧计划已清理，请重新生成计划。`, {
          target: String(plan.target || ''),
          action: String(plan.action || 'install'),
        });
        return;
      }
      const guid = errorGuidance(info.code, { plan: settingsUi.guidancePlan });
      const errText = `启动安装失败：${formatError(error)}${guid.lines.length ? `；${guid.title}：${guid.lines.join(' ')}` : ''}`;
      settingsUi.confirmError = errText;
      setNotice(errText, true);
      renderConfirm();
    }
  };

  const enterExpiredState = (isBatch, message, fallbackRequest) => {
    const base = settingsUi.lastPlanRequest || fallbackRequest || {};
    settingsUi.plan = null;
    settingsUi.batch = null;
    settingsUi.installBusy = false;
    settingsUi.confirmError = message;
    settingsUi.expiredPlan = {
      batch: Boolean(isBatch),
      target: String(base.target || (isBatch ? '' : (settingsUi.lastPlanRequest || {}).target || '')),
      action: String(base.action || 'install'),
    };
    if (isBatch) settingsUi.lastPlanRequest = { ...(base || {}), batch: true };
    setNotice(message, true);
    renderConfirm();
    renderInstallRows();
  };

  const regeneratePlan = () => {
    const req = settingsUi.expiredPlan || settingsUi.lastPlanRequest || {};
    settingsUi.expiredPlan = null;
    settingsUi.confirmError = '';
    if (req.batch) {
      startBatchUpgrade();
      return;
    }
    if (req.target) {
      requestPlan(String(req.target), String(req.action || 'install'));
      return;
    }
    setNotice('缺少上次计划的目标信息，请在「安装与依赖」中重新点击安装 / 更新。', true);
    renderConfirm();
  };

  const cancelInstall = async () => {
    const jobId = settingsUi.jobId;
    if (!jobId) return;
    try {
      const body = await call(`${BASE}/install/cancel`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ jobId }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      if (data.job) settingsUi.job = data.job;
      renderJob();
      setNotice(data.cancelled ? '已请求取消安装任务。' : '安装任务已结束，无需取消。', false);
    } catch (error) {
      if (signal.aborted) return;
      setNotice(`取消安装任务失败：${formatError(error)}`, true);
    }
  };

  /* ---------------- 批量升级（一次合并确认 → 串行 plan→confirm→start） ---------------- */

  const startBatchUpgrade = async () => {
    if (settingsUi.installBusy || settingsUi.updatesLoading) return;
    const groups = installRowGroups(currentEnv(), settingsUi.updates, currentSettings());
    const targets = batchPlanTargets(groups.upgradeTargets);
    if (!targets.length) {
      setNotice('没有可升级的目标（需先「检查更新」确认有新版本）。', false);
      return;
    }
    setNotice(`正在生成批量升级计划（${targets.length} 个目标：${targets.map((id) => targetLabel(id)).join(' → ')}）…`, false);
    const plans = [];
    for (let i = 0; i < targets.length; i += 1) {
      const target = targets[i];
      try {
        const body = await call(`${BASE}/install/plan`, {
          method: 'POST',
          headers: JSON_HEADERS,
          body: JSON.stringify({ target, action: 'update' }),
        });
        if (signal.aborted) return;
        const plan = (body && body.data) || null;
        if (!plan) {
          setNotice(`生成 ${targetLabel(target)} 升级计划失败：空响应`, true);
          return;
        }
        plans.push({ target, plan });
      } catch (error) {
        if (signal.aborted) return;
        setNotice(`生成 ${targetLabel(target)} 升级计划失败：${formatError(error)}`, true);
        return;
      }
    }
    settingsUi.plan = null;
    settingsUi.guidancePlan = null;
    settingsUi.confirmError = '';
    settingsUi.expiredPlan = null;
    settingsUi.lastPlanRequest = { batch: true, target: '', action: 'update' };
    settingsUi.batch = { plans };
    renderConfirm();
    setNotice('批量升级计划已生成：请在合并确认框核对各目标计划后一次性确认（默认焦点在取消）。', false);
  };

  const confirmBatchUpgrade = async () => {
    const batch = settingsUi.batch;
    if (!batch || settingsUi.installBusy) return;
    const plans = batch.plans.slice();
    const total = plans.length;
    let completed = 0;
    settingsUi.confirmError = '';
    settingsUi.installBusy = true;
    renderConfirm();
    renderInstallRows();
    const stopBatch = async (reason, stoppedTarget, index) => {
      const remaining = plans.slice(index + 1).map((item) => item.target);
      settingsUi.batch = null;
      settingsUi.installBusy = false;
      renderConfirm();
      renderInstallRows();
      setNotice(describeBatchOutcome({
        total,
        completed,
        stoppedTarget,
        remaining,
        reason,
      }), true);
      await loadSettingsState(true);
    };
    for (let i = 0; i < plans.length; i += 1) {
      const entry = plans[i];
      const target = entry.target;
      const plan = entry.plan;
      if (plan && plan.blocked) {
        await stopBatch(`计划 blocked：${plan.blockedCode || ''} ${plan.blockedMessage || ''}`.trim(), target, i);
        return;
      }
      if (isPlanExpired(plan)) {
        const validity = formatPlanValidity(plan);
        settingsUi.installBusy = false;
        await stopBatch(`计划已过期（TTL ${validity.ttlSeconds}s），请重新生成计划`, target, i);
        settingsUi.expiredPlan = { batch: true };
        renderConfirm();
        return;
      }
      let data;
      try {
        const body = await call(`${BASE}/install/start`, {
          method: 'POST',
          headers: JSON_HEADERS,
          body: JSON.stringify({ planId: plan.planId, confirmToken: plan.confirmToken }),
        });
        if (signal.aborted) return;
        data = (body && body.data) || {};
      } catch (error) {
        if (signal.aborted) return;
        const info = errorInfo(error);
        if (info.code === 'E_PLAN_EXPIRED') {
          const remaining = plans.slice(i + 1).map((item) => item.target);
          settingsUi.batch = null;
          settingsUi.installBusy = false;
          renderInstallRows();
          setNotice(describeBatchOutcome({
            total,
            completed,
            stoppedTarget: target,
            remaining,
            reason: `安装计划已过期（${info.code}），旧计划已清理`,
          }), true);
          enterExpiredState(true, `启动 ${targetLabel(target)} 失败：安装计划已过期或已失效（${info.code}），旧计划已清理，请重新生成计划。`);
          return;
        }
        const guid = errorGuidance(info.code, { plan });
        const extra = guid.lines.length ? `；${guid.title}：${guid.lines.join(' ')}` : '';
        await stopBatch(`启动 ${targetLabel(target)} 失败：${formatError(error)}${extra}`, target, i);
        return;
      }
      const jobId = String(data.jobId || '');
      settingsUi.jobId = jobId;
      settingsUi.job = data.job || null;
      renderJob();
      if (!jobId) {
        await stopBatch(`启动 ${targetLabel(target)} 失败：缺少 jobId`, target, i);
        return;
      }
      startInstallWatch(jobId);
      const finalJob = await waitForJob(jobId);
      settingsUi.job = finalJob || settingsUi.job;
      renderJob();
      if (!finalJob || finalJob.phase !== 'done') {
        const code = finalJob ? (finalJob.errorCode || finalJob.phase) : 'E_UNKNOWN';
        const msg = finalJob && finalJob.errorMessage ? `：${finalJob.errorMessage}` : '';
        await stopBatch(`目标 ${targetLabel(target)} 执行失败（${code}）${msg}`, target, i);
        return;
      }
      completed += 1;
      if (i < plans.length - 1) {
        setNotice(`批量升级进行中：已完成 ${completed}/${total}（${targetLabel(target)}），继续下一个目标…`, false);
      }
    }
    settingsUi.batch = null;
    settingsUi.installBusy = false;
    renderConfirm();
    renderInstallRows();
    setNotice(describeBatchOutcome({ total, completed, remaining: [] }), false);
    await loadSettingsState(true);
    await checkUpdates(true);
  };

  /* ---------------- 状态读取 ---------------- */

  const loadSettingsState = async (fresh) => {
    const seq = ++settingsUi.loadSeq;
    try {
      const body = await call(`${BASE}/state${fresh ? '?fresh=1' : ''}`);
      if (signal.aborted || seq !== settingsUi.loadSeq) return;
      settingsUi.state = (body && body.data) || null;
      settingsUi.stateError = '';
      populateFromState(settingsUi.state || {});
      if (!settingsUi.updatesAutoChecked) {
        settingsUi.updatesAutoChecked = true;
        checkUpdates(false);
      }
    } catch (error) {
      if (signal.aborted || seq !== settingsUi.loadSeq) return;
      settingsUi.stateError = formatError(error);
      /* b-1516：状态读取失败用紧凑提示条 + 「重试」按钮（不占顶部大块视觉，也不进宿主底部报错）。 */
      setNotice(`状态读取失败：${settingsUi.stateError}`, true, { retry: true });
    }
  };

  /* ---------------- 保存：通用 / provider ---------------- */

  const saveGeneral = async () => {
    const raw = {
      defaultProvider: (find('[data-ap-general="defaultProvider"]') || {}).value || 'claude',
      sourceMode: (find('[data-ap-general="sourceMode"]') || {}).value || 'auto',
      proxyUrl: (find('[data-ap-general="proxyUrl"]') || {}).value || '',
      allowAdmin: Boolean((find('[data-ap-general="allowAdmin"]') || {}).checked),
      systemPrompt: (find('[data-ap-general="systemPrompt"]') || {}).value || '',
      sharedEnvironmentVariables: (find('[data-ap-general="sharedEnvironmentVariables"]') || {}).value || '',
      maxBackgroundSessions: (find('[data-ap-general="maxBackgroundSessions"]') || {}).value,
    };
    const built = buildGeneralSettingsPatch(raw);
    if (built.error) {
      setNotice(`保存通用设置失败：${built.error}`, true);
      return;
    }
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify(built.patch),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      if (data.settings) {
        setStateSettings(data.settings);
        populateGeneral(settingsUi.state || {});
        renderInstallRows();
      }
      markClean();
      setNotice('已保存通用设置。', false);
    } catch (error) {
      if (signal.aborted) return;
      setNotice(`保存通用设置失败：${formatError(error)}`, true);
    }
  };

  const readProviderForm = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return null;
    const val = (name, fallback) => {
      const node = pane.querySelector(`[data-ap-field="${name}"]`);
      return node ? node.value : (fallback == null ? '' : fallback);
    };
    const checked = (name) => {
      const node = pane.querySelector(`[data-ap-field="${name}"]`);
      return Boolean(node && node.checked);
    };
    const draft = draftFor(provider);
    const raw = {
      enabled: checked('enabled'),
      installationMethod: val('installationMethod', 'native-windows'),
      cliPath: val('cliPath'),
      modelsText: val('models'),
      visibleModels: draft.visibleModels.slice(),
      modelAliases: { ...draft.aliases },
      defaultModel: draft.defaultModel || val('defaultModel'),
      permissionMode: val('permissionMode', defaultPermissionFor(provider)),
      envText: val('env'),
    };
    if (provider === 'dsh') {
      raw.codeMode = checked('codeMode');
      raw.presetPlugins = val('presetPlugins');
      raw.preferredReasoningByModel = { ...draft.preferredReasoningByModel };
    } else if (provider !== 'hermes') {
      raw.effortByModel = { ...draft.effortByModel };
    }
    if (provider === 'claude') {
      raw.promptSuggestions = checked('promptSuggestions');
      raw.outputStyle = val('outputStyle');
      raw.loadUserSettings = checked('loadUserSettings');
      raw.enableChrome = checked('enableChrome');
    }
    if (provider === 'codex') {
      raw.safeMode = val('safeMode', 'workspace-write');
      raw.enableUltraEffort = checked('enableUltraEffort');
      raw.responseStyle = val('responseStyle', 'pragmatic');
      raw.responseVerbosity = val('responseVerbosity', 'default');
      raw.reasoningSummary = val('reasoningSummary', 'detailed');
    }
    return raw;
  };

  const saveProvider = async (provider) => {
    const raw = readProviderForm(provider);
    if (!raw) return;
    const pane = find(`[data-ap-provider="${provider}"]`);
    const errEl = pane ? pane.querySelector('[data-ap-cli-error]') : null;
    const cliError = validateCliPathText(raw.cliPath);
    if (cliError) {
      if (errEl) {
        errEl.textContent = cliError;
        errEl.hidden = false;
      }
      setNotice(`保存 ${PROVIDER_LABELS[provider]} 设置失败：${cliError}`, true);
      return;
    }
    if (errEl) {
      errEl.textContent = '';
      errEl.hidden = true;
    }
    const built = buildProviderSettingsPatch(provider, raw);
    if (built.error) {
      setNotice(`保存 ${PROVIDER_LABELS[provider]} 设置失败：${built.error}`, true);
      return;
    }
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ providers: { [provider]: built.patch } }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      if (data.settings) setStateSettings(data.settings);
      populateProvider(provider, settingsUi.state || {});
      renderInstallRows();
      markClean();
      setNotice(`已保存 ${PROVIDER_LABELS[provider]} 设置。`, false);
    } catch (error) {
      if (signal.aborted) return;
      setNotice(`保存 ${PROVIDER_LABELS[provider]} 设置失败：${formatError(error)}`, true);
    }
  };

  /* ---------------- 来源 ---------------- */

  const loadSources = async (target, refresh) => {
    const box = find(`[data-ap-sources="${target}"]`);
    if (box) {
      clearNode(box);
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '正在探测来源可达性（可能数秒）…'));
    }
    try {
      const body = await call(`${BASE}/sources?target=${encodeURIComponent(target)}${refresh ? '&refresh=1' : ''}`);
      if (signal.aborted) return;
      settingsUi.sources[target] = (body && body.data) || null;
      renderSources(target);
      setNotice(`已加载 ${target} 来源候选。`, false);
    } catch (error) {
      if (signal.aborted) return;
      if (box) {
        clearNode(box);
        box.appendChild(makeNode(doc, 'div', 'agent-panel-error', `来源探测失败：${formatError(error)}`));
      }
      setNotice(`来源探测失败：${formatError(error)}`, true);
    }
  };

  const saveSource = async (target) => {
    const radio = find(`[data-ap-source-radio="${target}"]:checked`);
    const value = radio ? String(radio.value || '') : '';
    try {
      const body = await call(`${BASE}/settings`, {
        method: 'POST',
        headers: JSON_HEADERS,
        body: JSON.stringify({ install: { sourceId: { [target]: value } } }),
      });
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      if (data.settings) setStateSettings(data.settings);
      if (settingsUi.sources[target]) {
        settingsUi.sources[target] = { ...settingsUi.sources[target], sourceId: value };
      }
      renderSources(target);
      setNotice(`已保存 ${target} 来源选择：${value || '自动'}。`, false);
    } catch (error) {
      if (signal.aborted) return;
      setNotice(`保存来源选择失败：${formatError(error)}`, true);
    }
  };

  /* ---------------- 片段点击 ---------------- */

  const handleSnippetClick = (target) => {
    if (target.closest('[data-ap-snippet-new]')) {
      openSnippetEditor(null, 'shared', '');
      return true;
    }
    if (target.closest('[data-ap-snippet-save-current]')) {
      const scopeSel = find('[data-ap-snippet-scope]');
      const scope = scopeSel ? String(scopeSel.value || 'shared') : 'shared';
      let source = '';
      if (scope === 'shared') {
        const field = find('[data-ap-general="sharedEnvironmentVariables"]');
        source = field ? String(field.value || '') : '';
      } else {
        const pane = find(`[data-ap-provider="${scope}"]`);
        const field = pane ? pane.querySelector('[data-ap-field="env"]') : null;
        source = field ? String(field.value || '') : '';
      }
      openSnippetEditor(null, scope, source);
      return true;
    }
    if (target.closest('[data-ap-snippet-save]')) {
      const editing = settingsUi.snippetEditing;
      if (!editing) return true;
      const nameEl = find('[data-ap-snippet-name]');
      const descEl = find('[data-ap-snippet-description]');
      const envEl = find('[data-ap-snippet-env]');
      const row = {
        id: editing.id || makeSnippetId(),
        name: String(nameEl ? nameEl.value : '').trim(),
        description: String(descEl ? descEl.value : '').trim(),
        envVars: String(envEl ? envEl.value : ''),
        scope: editing.scope || 'shared',
      };
      if (!row.name) {
        setNotice('保存 env 片段失败：片段名称不能为空', true);
        return true;
      }
      const check = buildSnippetPatch([row]);
      if (check.error) {
        setNotice(`保存 env 片段失败：${check.error}`, true);
        return true;
      }
      const next = settingsUi.snippets.slice();
      const index = editing.id ? next.findIndex((item) => String(item.id) === editing.id) : -1;
      if (index >= 0) next[index] = row;
      else next.push(row);
      persistSnippets(next, '已保存 env 片段。').then((ok) => {
        if (ok) closeSnippetEditor();
      });
      return true;
    }
    if (target.closest('[data-ap-snippet-cancel]')) {
      closeSnippetEditor();
      return true;
    }
    const editBtn = target.closest('[data-ap-snippet-edit]');
    if (editBtn) {
      const id = String(editBtn.dataset.apSnippetEdit || '');
      const snippet = settingsUi.snippets.find((item) => String(item.id) === id);
      if (snippet) openSnippetEditor(snippet);
      return true;
    }
    const delBtn = target.closest('[data-ap-snippet-delete]');
    if (delBtn) {
      const id = String(delBtn.dataset.apSnippetDelete || '');
      const next = settingsUi.snippets.filter((item) => String(item.id) !== id);
      persistSnippets(next, '已删除 env 片段。');
      return true;
    }
    const insertBtn = target.closest('[data-ap-snippet-insert]');
    if (insertBtn) {
      const id = String(insertBtn.dataset.apSnippetInsert || '');
      const snippet = settingsUi.snippets.find((item) => String(item.id) === id);
      if (!snippet) return true;
      const scope = String(snippet.scope || 'shared');
      let field = null;
      if (scope === 'shared') {
        field = find('[data-ap-general="sharedEnvironmentVariables"]');
      } else {
        const pane = find(`[data-ap-provider="${scope}"]`);
        field = pane ? pane.querySelector('[data-ap-field="env"]') : null;
      }
      if (!field) {
        setNotice(`插入片段失败：未找到 ${scope} 环境变量输入框`, true);
        return true;
      }
      const merged = mergeEnvText(field.value, snippet.envVars, scope);
      if (merged.error) {
        setNotice(`插入片段失败：${merged.error}`, true);
        return true;
      }
      field.value = merged.text;
      markDirty();
      setNotice(`已插入 env 片段「${snippet.name}」到 ${SCOPE_LABELS[scope] || scope}。`, false);
      return true;
    }
    return false;
  };

  /* ---------------- 模型点击 ---------------- */

  const commitModelAlias = (provider, id, rawValue) => {
    if (!id) return;
    const draft = draftFor(provider);
    const value = String(rawValue == null ? '' : rawValue).trim();
    const prev = String(draft.aliases[id] || '').trim();
    if (value === prev) {
      syncLegacyAliases(provider);
      return;
    }
    if (value) draft.aliases[id] = value;
    else delete draft.aliases[id];
    syncLegacyAliases(provider);
    persistModelSettings(provider, value ? `已保存 ${id} 的别名。` : `已清除 ${id} 的别名。`);
  };

  const handleModelClick = (target) => {
    const pane = target.closest('[data-ap-provider]');
    const provider = pane ? String(pane.dataset.apProvider || '') : '';
    const removeBtn = target.closest('[data-ap-model-remove]');
    if (removeBtn && provider && !removeBtn.disabled) {
      const draft = draftFor(provider);
      const id = String(removeBtn.dataset.modelId || '');
      draft.visibleModels = draft.visibleModels.filter((item) => item !== id);
      if (draft.defaultModel === id) draft.defaultModel = '';
      renderModelPicker(provider);
      persistModelSettings(provider, `已移除模型 ${id}。`);
      return true;
    }
    const clearBtn = target.closest('[data-ap-model-clear-all]');
    if (clearBtn && provider) {
      const draft = draftFor(provider);
      draft.visibleModels = [];
      draft.defaultModel = '';
      renderModelPicker(provider);
      persistModelSettings(provider, '已清除全部已选模型。');
      return true;
    }
    const moveBtn = target.closest('[data-ap-model-move]');
    if (moveBtn && provider && !moveBtn.disabled) {
      const draft = draftFor(provider);
      const id = String(moveBtn.dataset.modelId || '');
      const index = draft.visibleModels.indexOf(id);
      const offset = moveBtn.dataset.apModelMove === 'down' ? 1 : -1;
      if (index >= 0 && moveVisibleModel(provider, id, index + offset)) {
        renderModelPicker(provider);
        persistModelSettings(provider, `已调整 ${id} 的显示顺序。`);
      }
      return true;
    }
    return false;
  };

  /* ---------------- 事件绑定（el 内委托；AbortController 统一清理） ---------------- */

  const opts = { signal };
  const promptDialogEl = find('[data-ap-copy-prompt-dialog]');
  if (promptDialogEl) {
    settingsUi.promptDialogEl = promptDialogEl;
    if (typeof promptDialogEl.addEventListener === 'function') {
      promptDialogEl.addEventListener('close', () => {
        if (promptDialogEl && typeof promptDialogEl.removeAttribute === 'function') {
          promptDialogEl.removeAttribute('open');
        }
      }, opts);
      promptDialogEl.addEventListener('click', (event) => {
        if (event && event.target === promptDialogEl) closeCopyPromptDialog();
      }, opts);
    }
  }
  const confirmEl = find('[data-ap-install-confirm]');
  if (confirmEl) {
    settingsUi.confirmEl = confirmEl;
    if (typeof confirmEl.addEventListener === 'function') {
      confirmEl.addEventListener('close', () => {
        if (signal.aborted) return;
        if (settingsUi.installBusy) return;
        stopPlanTimer();
        if (!settingsUi.plan && !settingsUi.batch && !settingsUi.expiredPlan) return;
        const hadBatch = Boolean(settingsUi.batch || (settingsUi.expiredPlan && settingsUi.expiredPlan.batch));
        settingsUi.plan = null;
        settingsUi.batch = null;
        settingsUi.expiredPlan = null;
        settingsUi.confirmError = '';
        clearNode(confirmEl);
        setNotice(
          hadBatch ? '已取消批量升级计划（未执行任何命令）。' : '已取消安装计划（未执行任何命令）。',
          false,
        );
      }, opts);
    }
  }
  el.addEventListener('click', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const providerTabBtn = target.closest('[data-ap-provider-tab]');
    if (providerTabBtn) {
      switchSettingsTab(String(providerTabBtn.dataset.apProviderTab || 'claude'));
      return;
    }
    const tabBtn = target.closest('[data-ap-settings-tab]');
    if (tabBtn) {
      switchSettingsTab(String(tabBtn.dataset.apSettingsTab || 'general'));
      return;
    }
    if (target.closest('[data-ap-notice-retry]')) {
      setNotice('正在重试读取状态…', false);
      loadSettingsState(true);
      return;
    }
    if (handleModelClick(target)) return;
    if (handleSnippetClick(target)) return;
    const externalBtn = target.closest('[data-ap-open-external]');
    if (externalBtn && !externalBtn.disabled) {
      openExternal(String(externalBtn.dataset.apOpenExternal || ''));
      return;
    }
    const saveBtn = target.closest('[data-ap-save]');
    if (saveBtn && !saveBtn.disabled) {
      const who = String(saveBtn.dataset.apSave || '');
      if (who === 'general') saveGeneral();
      else saveProvider(who);
      return;
    }
    if (target.closest('[data-ap-copy-prompt-copy]')) {
      copyPromptToClipboard();
      return;
    }
    if (target.closest('[data-ap-copy-prompt-close]')) {
      closeCopyPromptDialog();
      return;
    }
    const actionBtn = target.closest('[data-ap-action]');
    if (actionBtn && !actionBtn.disabled) {
      const action = String(actionBtn.dataset.apAction || '');
      if (action === 'copy-prompt') {
        openCopyPromptDialog();
      } else if (action === 'reprobe') {
        setNotice('正在重新探测环境…', false);
        loadSettingsState(true);
      } else if (action === 'load-sources') {
        loadSources(String(actionBtn.dataset.target || ''), true);
      } else if (action === 'save-source') {
        saveSource(String(actionBtn.dataset.target || ''));
      } else if (action === 'check-updates') {
        checkUpdates(true);
      } else if (action === 'upgrade-all') {
        startBatchUpgrade();
      } else if (action === 'discover-models') {
        const pane = typeof actionBtn.closest === 'function' ? actionBtn.closest('[data-ap-provider]') : null;
        discoverModels(String(actionBtn.dataset.provider || (pane && pane.dataset.apProvider) || ''));
      } else if (action === 'clear-cli-path') {
        clearCliPath(String(actionBtn.dataset.provider || ''));
      } else if (action === 'tour-guide') {
        requestHostTour(AGENT_SETTINGS_TOUR_ID);
      }
      return;
    }
    const planBtn = target.closest('[data-ap-install-plan]');
    if (planBtn && !planBtn.disabled) {
      requestPlan(
        String(planBtn.dataset.apInstallPlan || ''),
        String(planBtn.dataset.apPlanAction || ''),
      );
      return;
    }
    if (target.closest('[data-ap-install-confirm-cancel]')) {
      cancelConfirmState(true);
      return;
    }
    if (target.closest('[data-ap-confirm-regenerate]')) {
      regeneratePlan();
      return;
    }
    if (target.closest('[data-ap-install-confirm-confirm]')) {
      if (settingsUi.batch) confirmBatchUpgrade();
      else confirmInstall();
      return;
    }
    if (target.closest('[data-ap-install-cancel]')) {
      cancelInstall();
    }
  }, opts);

  el.addEventListener('dragstart', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const handle = target.closest('[data-ap-model-drag]');
    if (!handle) return;
    const pane = handle.closest('[data-ap-provider]');
    if (!pane) return;
    settingsUi.dragModel = {
      provider: String(pane.dataset.apProvider || ''),
      id: String(handle.dataset.modelId || ''),
    };
    if (event.dataTransfer && typeof event.dataTransfer.setData === 'function') {
      try {
        event.dataTransfer.setData('text/plain', settingsUi.dragModel.id);
        event.dataTransfer.effectAllowed = 'move';
      } catch (_) {
        /* ignore */
      }
    }
  }, opts);

  el.addEventListener('dragover', (event) => {
    if (!settingsUi.dragModel) return;
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    if (target.closest('.agent-panel-model-row') && typeof event.preventDefault === 'function') {
      event.preventDefault();
    }
  }, opts);

  el.addEventListener('drop', (event) => {
    const drag = settingsUi.dragModel;
    settingsUi.dragModel = null;
    if (!drag || !drag.id) return;
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const row = target.closest('.agent-panel-model-row');
    if (!row || typeof event.preventDefault !== 'function') return;
    event.preventDefault();
    const dragId = String(row.dataset.modelId || '');
    if (!dragId || dragId === drag.id) return;
    const draft = draftFor(drag.provider);
    const targetIndex = draft.visibleModels.indexOf(dragId);
    if (targetIndex < 0) return;
    if (moveVisibleModel(drag.provider, drag.id, targetIndex)) {
      renderModelPicker(drag.provider);
      persistModelSettings(drag.provider, `已调整 ${drag.id} 的显示顺序。`);
    }
  }, opts);

  el.addEventListener('dragend', () => {
    settingsUi.dragModel = null;
  }, opts);

  el.addEventListener('keydown', (event) => {
    const target = event.target;
    if (!target || typeof target.matches !== 'function') return;
    if (target.matches('[data-ap-model-drag]')) {
      const key = String(event.key || '');
      if (key !== 'ArrowUp' && key !== 'ArrowDown') return;
      if (typeof event.preventDefault === 'function') event.preventDefault();
      const pane = target.closest('[data-ap-provider]');
      if (!pane) return;
      const provider = String(pane.dataset.apProvider || '');
      const id = String(target.dataset.modelId || '');
      const draft = draftFor(provider);
      const index = draft.visibleModels.indexOf(id);
      if (index < 0) return;
      const offset = key === 'ArrowDown' ? 1 : -1;
      if (moveVisibleModel(provider, id, index + offset)) {
        renderModelPicker(provider);
        persistModelSettings(provider, `已调整 ${id} 的显示顺序。`);
      }
      return;
    }
    if (target.matches('[data-ap-model-alias]')) {
      const pane = target.closest('[data-ap-provider]');
      if (!pane) return;
      const provider = String(pane.dataset.apProvider || '');
      const id = String(target.dataset.modelId || '');
      if (event.key === 'Enter') {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        commitModelAlias(provider, id, target.value);
        if (typeof target.blur === 'function') target.blur();
      } else if (event.key === 'Escape') {
        if (typeof event.preventDefault === 'function') event.preventDefault();
        const draft = draftFor(provider);
        target.value = String(draft.aliases[id] || '');
        if (typeof target.blur === 'function') target.blur();
      }
    }
  }, opts);

  el.addEventListener('input', (event) => {
    const target = event.target;
    if (!target || typeof target.matches !== 'function') return;
    if (target.matches('[data-ap-model-search]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const draft = draftFor(pane.dataset.apProvider);
        draft.search = String(target.value || '');
        renderModelCatalog(pane.dataset.apProvider);
      }
      return;
    }
    if (target.matches('[data-ap-model-alias]')) {
      /* 别名按 Claudian 语义在 blur / Enter 提交并即时保存，输入过程中不持久化。 */
      return;
    }
    if (target.matches('[data-ap-field="cliPath"]')) {
      markDirty();
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const errEl = pane.querySelector('[data-ap-cli-error]');
        if (errEl) {
          const msg = validateCliPathText(target.value);
          errEl.textContent = msg;
          errEl.hidden = !msg;
        }
      }
      return;
    }
    markDirty();
    if (target.matches('[data-ap-field="models"]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        const parsed = parseModelsText(target.value);
        draft.customModels = parsed.models;
        renderModelCatalog(provider);
        renderSelectedModels(provider);
        renderEfforts(provider);
        renderModelWarning(provider);
        renderDiscoverButtons(provider);
        const summaryEl = pane.querySelector('[data-ap-model-summary]');
        if (summaryEl) {
          const visibleCatalog = catalogFor(provider).filter((item) => !item.hidden);
          const effectiveDefault = modelDefaultIdFor(draft.visibleModels, visibleCatalog, draft.defaultModel);
          summaryEl.textContent = `可见 ${draft.visibleModels.length} / 已发现 ${visibleCatalog.length}${effectiveDefault ? ` · 默认模型：${modelLabelOf(provider, effectiveDefault)}` : ''}`;
        }
      }
      return;
    }
    if (target.matches('[data-ap-field="aliases"]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        const parsed = parseAliasesText(target.value);
        draft.aliases = parsed.aliases;
        allIn(pane, '[data-ap-model-alias]').forEach((input) => {
          const id = String(input.dataset.modelId || '');
          input.value = String(draft.aliases[id] || '');
        });
      }
      return;
    }
    if (target.matches('[data-ap-field="presetPlugins"]')) {
      updatePresetPreview('dsh');
    }
  }, opts);

  el.addEventListener('change', (event) => {
    const target = event.target;
    if (!target || typeof target.matches !== 'function') return;
    if (target.matches('[data-ap-provider-enabled]')) {
      toggleProviderEnabled(String(target.dataset.apProviderEnabled || ''), Boolean(target.checked));
      return;
    }
    if (target.matches('[data-ap-catalog-toggle]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        const id = String(target.dataset.modelId || '');
        if (target.checked) {
          if (id && !draft.visibleModels.includes(id)) draft.visibleModels.push(id);
        } else {
          draft.visibleModels = draft.visibleModels.filter((item) => item !== id);
          if (draft.defaultModel === id) draft.defaultModel = '';
        }
        renderModelPicker(provider);
        persistModelSettings(provider, target.checked ? `已启用模型 ${id}。` : `已停用模型 ${id}。`);
      }
      return;
    }
    if (target.matches('[data-ap-model-provider-filter]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        draft.providerFilter = String(target.value || '');
        renderModelCatalog(provider);
      }
      return;
    }
    if (target.matches('[data-ap-field="defaultModel"]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        draft.defaultModel = String(target.value || '');
        renderModelPicker(provider);
        persistModelSettings(provider, '已保存默认模型设置。');
      }
      return;
    }
    if (target.matches('[data-ap-model-alias]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const id = String(target.dataset.modelId || '');
        commitModelAlias(provider, id, target.value);
      }
      return;
    }
    if (target.matches('[data-ap-effort]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        const id = String(target.dataset.modelId || target.dataset.apEffort || '');
        if (id) {
          if (target.value) draft.effortByModel[id] = target.value;
          else delete draft.effortByModel[id];
        }
        markDirty();
      }
      return;
    }
    if (target.matches('[data-ap-preferred-reasoning]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const draft = draftFor('dsh');
        const id = String(target.dataset.modelId || target.dataset.apPreferredReasoning || '');
        if (id) {
          if (target.value) draft.preferredReasoningByModel[id] = target.value;
          else delete draft.preferredReasoningByModel[id];
        }
        markDirty();
      }
      return;
    }
    if (target.matches('input, select, textarea')) markDirty();
  }, opts);

  switchSettingsTab(settingsUi.activeTab || 'general');
  renderSources('node');
  renderSources('npm');
  renderConfirm();
  renderJob();
  renderInstallRows();
  renderSnippetsList();
  loadSettingsState(false);

  return () => releaseSettingsUi();
}

/* 供离线测试读取内部状态（不参与宿主契约） */
export const __settingsUi = settingsUi;
export { PLUGIN_ID };
