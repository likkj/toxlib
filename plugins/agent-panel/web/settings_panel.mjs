/* agent-panel 设置面板（1.6.0 / b-1244 + b-1278 Claudian 对齐 + CC Switch 风格安装页）。
 *
 * 注册在 设置 → 插件 →「Agent 面板设置」（id 'agent-panel.settings'），遵循
 * registerSettingsPanel 的 mounted(el, ctx) / cleanup(ctx) 生命周期。
 * 内部子页签：通用 / Claude / Codex / dsh / 安装与依赖（纯 DOM 切换，不重渲染，
 * 不丢用户未保存输入；修改时显示「有未保存修改」）。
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
  parseAliasesText,
  parseEnvText,
  parseModelsText,
  parsePresetPluginsYaml,
  providerSettingsOf,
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
  installRowGroups,
  isPlanExpired,
  isTerminalPhase,
  targetLabel,
} from './install.mjs';

export { SETTINGS_PANEL_ID, SETTINGS_PANEL_TITLE };

const JSON_HEADERS = { 'Content-Type': 'application/json' };
const TABS = ['general', 'claude', 'codex', 'dsh', 'install'];
const TAB_LABELS = {
  general: '通用',
  claude: 'Claude',
  codex: 'Codex',
  dsh: 'dsh',
  install: '安装与依赖',
};
const SCOPE_LABELS = {
  shared: '共享（所有 provider）',
  claude: 'Claude',
  codex: 'Codex',
  dsh: 'dsh',
};

const settingsUi = {
  state: null,
  stateError: '',
  notice: '',
  noticeError: false,
  activeTab: 'general',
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
  jobWaiters: {},
  updates: null,
  updatesError: '',
  updatesLoading: false,
  updatesAutoChecked: false,
  batch: null,
  installBusy: false,
  modelDraft: { claude: null, codex: null, dsh: null },
  discoveryStatus: { claude: '', codex: '', dsh: '' },
  snippets: [],
  snippetEditing: null,
};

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

export function releaseSettingsUi() {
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
  settingsUi.job = null;
  settingsUi.jobId = '';
  settingsUi.jobWaiters = {};
  settingsUi.updatesLoading = false;
  settingsUi.updatesAutoChecked = false;
  settingsUi.snippetEditing = null;
}

/* ---------------- 静态 HTML（仅常量 / 转义拼接） ---------------- */

function providerPaneHtml(provider) {
  const label = escapeHtml(PROVIDER_LABELS[provider]);
  const permOptions = (PERMISSION_MODES[provider] || [])
    .map((item) => `<option value="${escapeHtml(item.value)}">${escapeHtml(item.label)}</option>`)
    .join('');
  let extras = '';
  if (provider === 'claude') {
    extras = `
      <h5 class="agent-panel-subtitle">Claude 专属</h5>
      <label class="agent-panel-check"><input type="checkbox" data-ap-field="promptSuggestions"> promptSuggestions（启用提示建议；--settings promptSuggestionEnabled）</label>
      <label class="agent-panel-field">outputStyle
        <select class="agent-panel-input" data-ap-field="outputStyle"></select>
      </label>
      <div class="agent-panel-meta">discoveredOutputStyles：<span data-ap-output-styles></span></div>
      <label class="agent-panel-check"><input type="checkbox" data-ap-field="loadUserSettings" checked> loadUserSettings（开启 → --setting-sources user,project,local；关闭 → project,local）</label>
      <label class="agent-panel-check"><input type="checkbox" data-ap-field="enableChrome"> enableChrome（实验性：CLI --chrome）</label>`;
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
      <h5 class="agent-panel-subtitle">Codex 专属</h5>
      <label class="agent-panel-field">safeMode（沙箱；按 Claudian 仅 workspace-write / read-only）
        <select class="agent-panel-input" data-ap-field="safeMode">${safeOptions}</select>
      </label>
      <label class="agent-panel-check"><input type="checkbox" data-ap-field="enableUltraEffort"> enableUltraEffort（允许 ultra 推理强度）</label>
      <label class="agent-panel-field">responseStyle
        <select class="agent-panel-input" data-ap-field="responseStyle">${styleOptions}</select>
      </label>
      <label class="agent-panel-field">responseVerbosity
        <select class="agent-panel-input" data-ap-field="responseVerbosity">${verbosityOptions}</select>
      </label>
      <label class="agent-panel-field">reasoningSummary
        <select class="agent-panel-input" data-ap-field="reasoningSummary">${summaryOptions}</select>
      </label>`;
  }
  if (provider === 'dsh') {
    extras = `
      <h5 class="agent-panel-subtitle">dsh 专属</h5>
      <label class="agent-panel-check"><input type="checkbox" data-ap-field="codeMode"> codeMode（布尔：true → both / false → native）</label>
      <label class="agent-panel-field">presetPlugins（YAML 插件行列表：每行需 id 与 name；旧版 - 插件id 简写仍兼容；不能覆盖内置行/内置包）
        <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="presetPlugins" rows="4" placeholder="- id: tool-todo&#10;  name: '@deepseek-ai/dsh-tool-todo'&#10;  config:&#10;    allowParallelInProgress: true"></textarea>
      </label>
      <div class="agent-panel-meta" data-ap-preset-preview></div>`;
  }
  return `<div class="agent-panel-settings-pane" data-ap-settings-pane="${escapeHtml(provider)}" data-ap-provider="${escapeHtml(provider)}" role="tabpanel" hidden>
    <section class="agent-panel-card agent-panel-cli-card">
      <details class="agent-panel-cli-details" data-ap-cli-details>
        <summary class="agent-panel-cli-summary">
          <span class="agent-panel-cli-dot" data-ap-cli-dot data-state="checking" aria-hidden="true"></span>
          <span class="agent-panel-cli-name">${label}</span>
          <span class="agent-panel-cli-version" data-ap-cli-version></span>
          <span class="agent-panel-badge" data-ap-cli-source-badge data-mode="auto">auto</span>
          <span class="agent-panel-meta" data-ap-cli-status>检测中…</span>
        </summary>
        <div class="agent-panel-cli-body">
          <div class="agent-panel-meta">路径：<span data-ap-cli-path>尚未探测</span></div>
          <label class="agent-panel-field">CLI 路径（留空 = 自动检测）
            <input class="agent-panel-input" type="text" data-ap-field="cliPath" autocomplete="off" placeholder="留空 = 自动检测；或填自定义可执行文件绝对路径">
          </label>
          <div class="agent-panel-meta">Optional CLI path for this computer. Leave empty to detect automatically.（保存时校验绝对路径与非法字符）</div>
          <div class="agent-panel-error" data-ap-cli-error role="alert" hidden></div>
          ${provider === 'dsh' ? '<div class="agent-panel-meta" data-ap-cli-desktop></div>' : ''}
        </div>
      </details>
      <div class="agent-panel-row agent-panel-row-between">
        <label class="agent-panel-check"><input type="checkbox" data-ap-field="enabled" checked> 启用该 provider</label>
        <label class="agent-panel-field agent-panel-field-inline">Installation method
          <select class="agent-panel-input" data-ap-field="installationMethod">
            <option value="native-windows">Native Windows（暂不支持 WSL）</option>
          </select>
        </label>
      </div>
    </section>
    <div class="agent-panel-warn" data-ap-model-warning hidden></div>
    <section class="agent-panel-card">
      <div class="agent-panel-row agent-panel-row-between">
        <h4 class="agent-panel-title">模型（发现 / 启用 / 排序 / 别名 / 默认）</h4>
        <button type="button" class="agent-panel-btn" data-ap-action="discover-models" data-provider="${escapeHtml(provider)}">发现模型</button>
      </div>
      <div class="agent-panel-meta" data-ap-model-discovery-status></div>
      <div class="agent-panel-meta" data-ap-model-summary></div>
      <div class="agent-panel-row agent-panel-row-between">
        <span class="agent-panel-meta">已启用模型（顺序即右侧页签选择器顺序；上下按钮可键盘排序）</span>
        <button type="button" class="agent-panel-btn" data-ap-model-clear-all>清除全部</button>
      </div>
      <div class="agent-panel-model-list" data-ap-visible-models></div>
      <details class="agent-panel-model-catalog">
        <summary data-ap-model-catalog-summary>浏览可用模型</summary>
        <input class="agent-panel-input" type="search" data-ap-model-search placeholder="搜索模型…" autocomplete="off">
        <div class="agent-panel-model-list" data-ap-model-catalog-list></div>
      </details>
      <details class="agent-panel-model-legacy">
        <summary>自定义模型与别名（兼容旧配置）</summary>
        <label class="agent-panel-field">模型列表（每行一个：模型id 或 模型id | 显示名）
          <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="models" rows="3" placeholder="每行一个模型 id"></textarea>
        </label>
        <label class="agent-panel-field">模型别名（每行：模型id=别名）
          <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="aliases" rows="2" placeholder="模型id=别名"></textarea>
        </label>
      </details>
      <label class="agent-panel-field">默认模型（显示「默认」徽标）
        <select class="agent-panel-input" data-ap-field="defaultModel"></select>
      </label>
      <div class="agent-panel-field" data-ap-efforts-label>每模型推理强度
        <div class="agent-panel-efforts" data-ap-efforts></div>
      </div>
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">权限模式 / 专属项</h4>
      <label class="agent-panel-field">默认权限模式
        <select class="agent-panel-input" data-ap-field="permissionMode">${permOptions}</select>
      </label>
      ${extras}
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">环境变量</h4>
      <div class="agent-panel-meta">每行 KEY=VALUE；${escapeHtml(provider)} 只允许前缀：${escapeHtml((ENV_PREFIXES[provider] || []).join(' / '))}；键名含 ${escapeHtml(SENSITIVE_ENV_HINTS.join(' / '))} 等敏感字样一律拒绝。本插件不自管 API key / 凭据，凭据由外部凭据工具或原生 CLI 配置。</div>
      <textarea class="agent-panel-input agent-panel-textarea" data-ap-field="env" rows="3" placeholder="${escapeHtml((ENV_PREFIXES[provider] || [''])[0])}EXAMPLE=..."></textarea>
    </section>
    <div class="agent-panel-row">
      <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-save="${escapeHtml(provider)}">保存 ${label} 设置</button>
      <button type="button" class="agent-panel-btn" data-ap-action="reprobe">重新探测</button>
    </div>
  </div>`;
}

export function renderSettingsPanel() {
  const activeTab = TABS.includes(settingsUi.activeTab) ? settingsUi.activeTab : 'general';
  const tabButtons = TABS.map((tab) => {
    const on = tab === activeTab;
    return `<button type="button" role="tab" class="agent-panel-tab${on ? ' active' : ''}" data-ap-settings-tab="${tab}" aria-selected="${on ? 'true' : 'false'}">${escapeHtml(TAB_LABELS[tab])}</button>`;
  }).join('');
  const generalOptions = PROVIDERS
    .map((provider) => `<option value="${escapeHtml(provider)}">${escapeHtml(PROVIDER_LABELS[provider])}</option>`)
    .join('');
  const scopeOptions = ENV_SNIPPET_SCOPES
    .map((scope) => `<option value="${escapeHtml(scope)}">${escapeHtml(SCOPE_LABELS[scope] || scope)}</option>`)
    .join('');
  return `<div class="agent-panel-settings" data-ap-settings-root>
  <div class="agent-panel-tabs" role="tablist" aria-label="Agent 面板设置子页签">${tabButtons}</div>
  <div class="agent-panel-settings-bar">
    <span class="agent-panel-meta" data-ap-dirty></span>
    <button type="button" class="agent-panel-btn" data-ap-action="reprobe">重新探测环境</button>
  </div>
  <div class="agent-panel-notice" data-ap-settings-notice role="status" aria-live="polite"></div>

  <div class="agent-panel-settings-pane" data-ap-settings-pane="general" role="tabpanel"${activeTab === 'general' ? '' : ' hidden'}>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">通用</h4>
      <label class="agent-panel-field">默认 provider（打开 Agent 页签时预选）
        <select class="agent-panel-input" data-ap-general="defaultProvider">${generalOptions}</select>
      </label>
      <label class="agent-panel-field">下载来源模式
        <select class="agent-panel-input" data-ap-general="sourceMode">
          <option value="auto">auto（自动排序 + 失败回退；默认）</option>
          <option value="official">official（官方优先）</option>
          <option value="mirror">mirror（镜像优先）</option>
          <option value="custom">custom（按手选 / 顺序）</option>
        </select>
      </label>
      <label class="agent-panel-field">代理 URL（proxyUrl；显式代理，不读系统代理）
        <input class="agent-panel-input" type="text" data-ap-general="proxyUrl" autocomplete="off" placeholder="例：方案://主机:端口（留空 = 直连；仅 http / https）">
      </label>
      <label class="agent-panel-check"><input type="checkbox" data-ap-general="allowAdmin"> 允许需要管理员权限的安装（allowAdmin；仍会弹出 UAC / 确认框）</label>
      <label class="agent-panel-field">全局 systemPrompt（对 Claude / Codex / dsh 三个 provider 均生效；追加为 CLI 系统提示，不污染用户消息正文）
        <textarea class="agent-panel-input agent-panel-textarea" data-ap-general="systemPrompt" rows="3" placeholder="可留空"></textarea>
      </label>
      <div class="agent-panel-row">
        <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-save="general">保存通用设置</button>
      </div>
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">共享环境变量与环境片段（env 片段）</h4>
      <div class="agent-panel-meta">共享变量每行 KEY=VALUE，对所有 provider 生效；敏感键（含 ${escapeHtml(SENSITIVE_ENV_HINTS.join(' / '))}）一律拒绝。片段可插入到共享变量或对应 provider 的环境变量文本框。</div>
      <label class="agent-panel-field">共享环境变量（sharedEnvironmentVariables）
        <textarea class="agent-panel-input agent-panel-textarea" data-ap-general="sharedEnvironmentVariables" rows="3" placeholder="KEY=VALUE"></textarea>
      </label>
      <div class="agent-panel-row">
        <label class="agent-panel-field agent-panel-field-inline">片段范围
          <select class="agent-panel-input" data-ap-snippet-scope>${scopeOptions}</select>
        </label>
        <button type="button" class="agent-panel-btn" data-ap-snippet-save-current>保存当前 env 为片段</button>
        <button type="button" class="agent-panel-btn" data-ap-snippet-new>新建片段</button>
      </div>
      <div class="agent-panel-snippets" data-ap-snippets-list></div>
      <div class="agent-panel-snippet-editor" data-ap-snippet-editor hidden>
        <label class="agent-panel-field">片段名称
          <input class="agent-panel-input" type="text" data-ap-snippet-name autocomplete="off" placeholder="例如：Bedrock 运行时">
        </label>
        <label class="agent-panel-field">说明（可选）
          <input class="agent-panel-input" type="text" data-ap-snippet-description autocomplete="off" placeholder="说明">
        </label>
        <label class="agent-panel-field">环境变量（KEY=VALUE）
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

  ${providerPaneHtml('claude')}
  ${providerPaneHtml('codex')}
  ${providerPaneHtml('dsh')}

  <div class="agent-panel-settings-pane" data-ap-settings-pane="install" role="tabpanel"${activeTab === 'install' ? '' : ' hidden'}>
    <section class="agent-panel-card">
      <div class="agent-panel-row agent-panel-row-between agent-panel-updates-bar">
        <div class="agent-panel-meta" data-ap-updates-last>尚未检查更新</div>
        <div class="agent-panel-row">
          <button type="button" class="agent-panel-btn" data-ap-action="check-updates">检查更新</button>
          <button type="button" class="agent-panel-btn agent-panel-btn-primary" data-ap-action="upgrade-all" disabled>全部升级 (0)</button>
          <button type="button" class="agent-panel-btn" data-ap-action="reprobe">重新探测</button>
        </div>
      </div>
      <div class="agent-panel-meta" data-ap-updates-status></div>
      <div data-ap-install-groups></div>
      <div class="agent-panel-meta">dsh 强制 npm @deepseek-ai/dsh@0.3.0-rc.4 且 Node ^24.22.3 || >=26.13.1；Claude / Codex 使用 npm 最新。本插件不自动安装：所有安装/升级都先生成只读计划、核对确认框后再开始；「显示」开关复用 providers.&lt;p&gt;.enabled（Node/npm/CC Switch 无开关）；CC Switch 仅只读检测/官网下载入口。</div>
    </section>
    <section class="agent-panel-card">
      <h4 class="agent-panel-title">下载来源（Node 5 源 / npm 4 registry）</h4>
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
      <div class="agent-panel-meta">默认 auto 排序（官方优先，失败自动回退到其余源）；可手选一个来源，仍保留其余源做回退。Node 安装包校验同源 SHASUMS256.txt 并与内置 pin 交叉比对；npm 包校验 registry dist.integrity。</div>
    </section>
    <div class="agent-panel-confirm" data-ap-install-confirm role="dialog" aria-modal="true" aria-label="安装计划确认" hidden></div>
    <section class="agent-panel-card agent-panel-progress-card" data-ap-install-progress hidden></section>
  </div>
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

  const setNotice = (text, isError) => {
    settingsUi.notice = String(text || '');
    settingsUi.noticeError = Boolean(isError);
    const node = find('[data-ap-settings-notice]');
    if (node) {
      node.textContent = settingsUi.notice;
      node.dataset.kind = settingsUi.noticeError ? 'error' : 'info';
    }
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
    const active = TABS.includes(name) ? name : 'general';
    settingsUi.activeTab = active;
    all('[data-ap-settings-tab]').forEach((btn) => {
      const on = btn.dataset.apSettingsTab === active;
      btn.classList.toggle('active', on);
      btn.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    all('[data-ap-settings-pane]').forEach((pane) => {
      pane.hidden = pane.dataset.apSettingsPane !== active;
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

  const renderModelWarning = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const cfg = providerSettingsOf(currentSettings(), provider);
    const draft = draftFor(provider);
    const warnEl = pane.querySelector('[data-ap-model-warning]');
    if (!warnEl) return;
    const show = cfg.enabled !== false && draft.visibleModels.length === 0;
    warnEl.textContent = show
      ? `No ${PROVIDER_MODEL_NAMES[provider] || provider} models are enabled. Go to Models below and enable at least one model.`
      : '';
    warnEl.hidden = !show;
  };

  const renderSelectedModels = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const catalog = catalogFor(provider);
    const catalogMap = new Map(catalog.map((item) => [item.id, item]));
    const box = pane.querySelector('[data-ap-visible-models]');
    if (box) {
      clearNode(box);
      if (!draft.visibleModels.length) {
        box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '尚未启用任何模型（至少启用一个；否则右侧页签会显示未启用警告）。'));
      }
      draft.visibleModels.forEach((id, index) => {
        const row = makeNode(doc, 'div', 'agent-panel-model-row');
        row.dataset.modelId = id;
        const up = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '↑');
        up.type = 'button';
        up.dataset.apModelMove = 'up';
        up.dataset.modelId = id;
        up.setAttribute('aria-label', `上移 ${id}`);
        up.disabled = index === 0;
        const down = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '↓');
        down.type = 'button';
        down.dataset.apModelMove = 'down';
        down.dataset.modelId = id;
        down.setAttribute('aria-label', `下移 ${id}`);
        down.disabled = index === draft.visibleModels.length - 1;
        row.appendChild(up);
        row.appendChild(down);
        const nameWrap = makeNode(doc, 'span', 'agent-panel-model-name');
        nameWrap.appendChild(makeNode(doc, 'span', '', modelLabelOf(provider, id)));
        if (catalog.length && !catalogMap.has(id)) {
          nameWrap.appendChild(makeNode(doc, 'span', 'agent-panel-badge', '不可用'));
        }
        if (draft.defaultModel === id) {
          nameWrap.appendChild(makeNode(doc, 'span', 'agent-panel-badge agent-panel-badge-default', '默认'));
        }
        row.appendChild(nameWrap);
        const aliasInput = makeNode(doc, 'input', 'agent-panel-input agent-panel-input-small');
        aliasInput.type = 'text';
        aliasInput.dataset.apModelAlias = '';
        aliasInput.dataset.modelId = id;
        aliasInput.value = String(draft.aliases[id] || '');
        aliasInput.placeholder = '别名';
        aliasInput.setAttribute('aria-label', `${id} 别名`);
        aliasInput.autocomplete = 'off';
        row.appendChild(aliasInput);
        const removeBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-small', '停用');
        removeBtn.type = 'button';
        removeBtn.dataset.apModelRemove = '';
        removeBtn.dataset.modelId = id;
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
      fillSelect(
        defaultSel,
        [{ value: '', label: '（默认：首个可用模型）' }].concat(ids.map((id) => ({ value: id, label: modelLabelOf(provider, id) }))),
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
    const box = pane.querySelector('[data-ap-model-catalog-list]');
    const summary = pane.querySelector('[data-ap-model-catalog-summary]');
    if (summary) summary.textContent = `浏览可用模型（${catalog.length}）`;
    if (!box) return;
    clearNode(box);
    if (!catalog.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '暂无模型目录：点击「发现模型」，或在「自定义模型」中填写模型 id。'));
      return;
    }
    const query = String(draft.search || '').trim().toLowerCase();
    const rows = catalog.filter((item) => {
      if (item.hidden) return false;
      if (!query) return true;
      return `${item.id} ${item.label} ${item.description} ${item.providerLabel}`.toLowerCase().includes(query);
    });
    if (!rows.length) {
      box.appendChild(makeNode(doc, 'div', 'agent-panel-meta', '没有匹配的模型。'));
      return;
    }
    rows.forEach((item) => {
      const row = makeNode(doc, 'label', 'agent-panel-check agent-panel-model-row');
      const cb = makeNode(doc, 'input', '');
      cb.type = 'checkbox';
      cb.dataset.apCatalogToggle = '';
      cb.dataset.modelId = item.id;
      cb.checked = draft.visibleModels.includes(item.id);
      row.appendChild(cb);
      const textParts = [modelLabelOf(provider, item.id)];
      if (item.available === false) textParts.push('不可用');
      if (item.providerLabel) textParts.push(item.providerLabel);
      if (item.efforts.length) textParts.push(`推理强度：${item.efforts.join(' / ')}`);
      if (item.isDefault) textParts.push('服务端默认');
      row.appendChild(makeNode(doc, 'span', 'agent-panel-source-text', textParts.join(' · ')));
      if (item.description) {
        row.appendChild(makeNode(doc, 'span', 'agent-panel-meta', item.description));
      }
      box.appendChild(row);
    });
  };

  const renderEfforts = (provider) => {
    const pane = find(`[data-ap-provider="${provider}"]`);
    if (!pane) return;
    const draft = draftFor(provider);
    const box = pane.querySelector('[data-ap-efforts]');
    const labelEl = pane.querySelector('[data-ap-efforts-label]');
    if (labelEl) {
      labelEl.textContent = provider === 'dsh'
        ? 'preferredReasoningByModel（每模型首选推理强度）'
        : 'effortByModel（每模型推理强度）';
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
    const summaryEl = pane.querySelector('[data-ap-model-summary]');
    if (summaryEl) {
      summaryEl.textContent = `已启用 ${draft.visibleModels.length} 个 / 可用目录 ${catalog.length} 个（visibleModels 为空 = 未启用任何模型）`;
    }
    const statusEl = pane.querySelector('[data-ap-model-discovery-status]');
    if (statusEl) statusEl.textContent = settingsUi.discoveryStatus[provider] || '';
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
    const custom = Boolean(String(cfg.cliPath || '').trim());
    if (badge) {
      badge.textContent = custom ? 'custom' : 'auto';
      badge.dataset.mode = custom ? 'custom' : 'auto';
    }
    const statusEl = pane.querySelector('[data-ap-cli-status]');
    if (statusEl) {
      if (!settingsUi.state) statusEl.textContent = '检测中…';
      else if (item && item.found) {
        const parts = [`已检测 · ${custom ? 'custom（自定义路径）' : 'auto（自动检测）'}`];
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
    PROVIDERS.forEach((provider) => populateProvider(provider, state));
    renderInstallRows();
    markClean();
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

  const renderConfirmSingle = (host, plan) => {
    const desc = describePlan(plan);
    host.appendChild(makeNode(doc, 'h4', 'agent-panel-title', `确认安装计划：${desc.targetLabel}（${desc.actionLabel}）`));
    if (desc.blocked) {
      host.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-error',
        `无法执行：${desc.blockedCode || ''} ${desc.blockedMessage || ''}`.trim(),
      ));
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

    const row = makeNode(doc, 'div', 'agent-panel-row');
    const cancelBtn = makeNode(doc, 'button', 'agent-panel-btn', '取消');
    cancelBtn.type = 'button';
    cancelBtn.dataset.apInstallConfirmCancel = '';
    cancelBtn.setAttribute('autofocus', '');
    const confirmBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '确认并开始安装');
    confirmBtn.type = 'button';
    confirmBtn.dataset.apInstallConfirmConfirm = '';
    confirmBtn.disabled = desc.blocked || settingsUi.installBusy;
    row.appendChild(cancelBtn);
    row.appendChild(confirmBtn);
    host.appendChild(row);
    if (typeof cancelBtn.focus === 'function') cancelBtn.focus();
  };

  const renderConfirmBatch = (host, batch) => {
    const summary = describeBatch(batch.plans);
    host.appendChild(makeNode(
      doc,
      'h4',
      'agent-panel-title',
      `确认批量升级计划（${summary.count} 个目标，按 node → npm → dsh → claude → codex 串行）`,
    ));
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
      host.appendChild(makeNode(
        doc,
        'div',
        'agent-panel-error',
        `以下计划已过期（TTL 900s），请取消并重新检查更新后重试：${summary.expired.map((item) => item.targetLabel).join('、')}`,
      ));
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
      if (item.expired) sec.appendChild(makeNode(doc, 'div', 'agent-panel-error', '计划已过期（TTL 900s）'));
      desc.steps.forEach((step, index) => {
        sec.appendChild(makeNode(doc, 'div', 'agent-panel-step-title', `${index + 1}. ${step.title}`));
        sec.appendChild(makeNode(doc, 'pre', 'agent-panel-pre', step.cmd || '（内置步骤，无外部命令）'));
      });
      sec.appendChild(makeNode(doc, 'div', 'agent-panel-meta', `副作用：${desc.sideEffects.join('；')}`));
      host.appendChild(sec);
    });
    const row = makeNode(doc, 'div', 'agent-panel-row');
    const cancelBtn = makeNode(doc, 'button', 'agent-panel-btn', '取消');
    cancelBtn.type = 'button';
    cancelBtn.dataset.apInstallConfirmCancel = '';
    cancelBtn.setAttribute('autofocus', '');
    const confirmBtn = makeNode(doc, 'button', 'agent-panel-btn agent-panel-btn-primary', '确认并开始全部升级');
    confirmBtn.type = 'button';
    confirmBtn.dataset.apInstallConfirmConfirm = '';
    confirmBtn.disabled = !summary.canConfirm || settingsUi.installBusy;
    row.appendChild(cancelBtn);
    row.appendChild(confirmBtn);
    host.appendChild(row);
    if (typeof cancelBtn.focus === 'function') cancelBtn.focus();
  };

  const renderConfirm = () => {
    const host = find('[data-ap-install-confirm]');
    if (!host) return;
    clearNode(host);
    if (settingsUi.batch) {
      host.hidden = false;
      renderConfirmBatch(host, settingsUi.batch);
      return;
    }
    const plan = settingsUi.plan;
    if (!plan) {
      host.hidden = true;
      return;
    }
    host.hidden = false;
    renderConfirmSingle(host, plan);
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
    settingsUi.discoveryStatus[provider] = '正在发现模型（会启动一次 CLI 初始化，可能数秒）…';
    renderModelPicker(provider);
    try {
      const body = await call(`${BASE}/models?provider=${encodeURIComponent(provider)}&refresh=1`);
      if (signal.aborted) return;
      const data = (body && body.data) || {};
      applyDiscovery(provider, data);
      const models = Array.isArray(data.models) ? data.models : [];
      settingsUi.discoveryStatus[provider] = `已发现 ${models.length} 个模型${data.cached ? '（缓存）' : ''}。`;
      if (provider === 'claude') renderOutputStyles(provider, providerSettingsOf(currentSettings(), provider));
      renderModelPicker(provider);
      setNotice(`已发现 ${PROVIDER_LABELS[provider]} 模型：${models.length} 个（可在目录勾选启用）。`, false);
    } catch (error) {
      if (signal.aborted) return;
      settingsUi.discoveryStatus[provider] = `模型发现失败：${formatError(error)}`;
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
          ? `已打开 ${target === 'ccSwitch' ? 'CC Switch 官网下载页' : target}（系统浏览器）。`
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
      setNotice('安装计划缺少 planId / confirmToken，请重新生成计划。', true);
      return;
    }
    if (isPlanExpired(plan)) {
      setNotice('安装计划已过期（TTL 900s），请重新生成计划。', true);
      return;
    }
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
      const guid = errorGuidance(info.code, { plan: settingsUi.guidancePlan });
      setNotice(`启动安装失败：${formatError(error)}${guid.lines.length ? `；${guid.title}：${guid.lines.join(' ')}` : ''}`, true);
    }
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
        await stopBatch('计划已过期（TTL 900s），请重新检查更新后重试', target, i);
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
      setNotice(`状态读取失败：${settingsUi.stateError}`, true);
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
    } else {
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

  const handleModelClick = (target) => {
    const moveBtn = target.closest('[data-ap-model-move]');
    if (moveBtn && !moveBtn.disabled) {
      const pane = moveBtn.closest('[data-ap-provider]');
      if (!pane) return true;
      const provider = pane.dataset.apProvider;
      const draft = draftFor(provider);
      const id = String(moveBtn.dataset.modelId || '');
      const index = draft.visibleModels.indexOf(id);
      if (index >= 0) {
        const direction = moveBtn.dataset.apModelMove === 'down' ? 1 : -1;
        const next = index + direction;
        if (next >= 0 && next < draft.visibleModels.length) {
          const arr = draft.visibleModels.slice();
          const tmp = arr[index];
          arr[index] = arr[next];
          arr[next] = tmp;
          draft.visibleModels = arr;
          renderModelPicker(provider);
          markDirty();
        }
      }
      return true;
    }
    const removeBtn = target.closest('[data-ap-model-remove]');
    if (removeBtn) {
      const pane = removeBtn.closest('[data-ap-provider]');
      if (!pane) return true;
      const provider = pane.dataset.apProvider;
      const draft = draftFor(provider);
      const id = String(removeBtn.dataset.modelId || '');
      draft.visibleModels = draft.visibleModels.filter((item) => item !== id);
      renderModelPicker(provider);
      markDirty();
      return true;
    }
    const clearBtn = target.closest('[data-ap-model-clear-all]');
    if (clearBtn) {
      const pane = clearBtn.closest('[data-ap-provider]');
      if (!pane) return true;
      const provider = pane.dataset.apProvider;
      const draft = draftFor(provider);
      draft.visibleModels = [];
      renderModelPicker(provider);
      markDirty();
      return true;
    }
    return false;
  };

  /* ---------------- 事件绑定（el 内委托；AbortController 统一清理） ---------------- */

  const opts = { signal };
  el.addEventListener('click', (event) => {
    const target = event.target;
    if (!target || typeof target.closest !== 'function') return;
    const tabBtn = target.closest('[data-ap-settings-tab]');
    if (tabBtn) {
      switchSettingsTab(String(tabBtn.dataset.apSettingsTab || 'general'));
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
    const actionBtn = target.closest('[data-ap-action]');
    if (actionBtn && !actionBtn.disabled) {
      const action = String(actionBtn.dataset.apAction || '');
      if (action === 'reprobe') {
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
        discoverModels(String(actionBtn.dataset.apProvider || ''));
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
      if (settingsUi.batch) {
        settingsUi.batch = null;
        renderConfirm();
        setNotice('已取消批量升级计划（未执行任何命令）。', false);
        return;
      }
      settingsUi.plan = null;
      renderConfirm();
      setNotice('已取消安装计划（未执行任何命令）。', false);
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
    markDirty();
    if (target.matches('[data-ap-model-alias]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        const id = String(target.dataset.modelId || '');
        if (id) draft.aliases[id] = String(target.value || '');
        const aliasesEl = pane.querySelector('[data-ap-field="aliases"]');
        if (aliasesEl) aliasesEl.value = formatAliases(draft.aliases);
      }
      return;
    }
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
        const summaryEl = pane.querySelector('[data-ap-model-summary]');
        if (summaryEl) {
          summaryEl.textContent = `已启用 ${draft.visibleModels.length} 个 / 可用目录 ${catalogFor(provider).length} 个（visibleModels 为空 = 未启用任何模型）`;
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
        }
        renderModelPicker(provider);
        markDirty();
      }
      return;
    }
    if (target.matches('[data-ap-field="defaultModel"]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        draft.defaultModel = String(target.value || '');
        renderSelectedModels(provider);
        markDirty();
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
    if (target.matches('[data-ap-model-alias]')) {
      const pane = target.closest('[data-ap-provider]');
      if (pane) {
        const provider = pane.dataset.apProvider;
        const draft = draftFor(provider);
        const id = String(target.dataset.modelId || '');
        if (id) draft.aliases[id] = String(target.value || '');
        const aliasesEl = pane.querySelector('[data-ap-field="aliases"]');
        if (aliasesEl) aliasesEl.value = formatAliases(draft.aliases);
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
