/* agent-panel 前端公共常量与纯函数（1.6.0 / b-1244 + b-1278 Claudian 设置对齐）。
 *
 * 本模块不依赖 DOM 与宿主 /plugin_api.mjs，可直接在 node 中导入做离线逻辑测试。
 * 所有面向 DOM 的动态文本都必须经 escapeHtml 转义，或用 textContent 写入。
 */

export const PLUGIN_ID = 'agent-panel';
export const TAB_ID = 'agent-panel';
export const SETTINGS_PANEL_ID = 'agent-panel.settings';
export const SETTINGS_PANEL_TITLE = 'Agent 面板设置';
export const BASE = '/api/plugins/agent-panel';
/* b-1320：Agent 引导 tour id（数据真源在 adapters/ui/web/tour_data.mjs）与宿主事件名。
 * 插件不直接 import 宿主 tour 引擎，只经 document 自定义事件请求宿主打开。 */
export const AGENT_CHAT_TOUR_ID = 'agent-panel-chat';
export const AGENT_SETTINGS_TOUR_ID = 'agent-panel-settings';
export const HOST_EVENT_OPEN_TOUR = 'toxlib:open-tour';
export const HOST_EVENT_OPEN_SETTINGS_PANEL = 'toxlib:open-settings-panel';

export function requestHostTour(tourId) {
  if (typeof document === 'undefined' || typeof document.dispatchEvent !== 'function') return false;
  const detail = { tour: String(tourId || '') };
  let event = null;
  try {
    event = typeof CustomEvent === 'function'
      ? new CustomEvent(HOST_EVENT_OPEN_TOUR, { detail })
      : { type: HOST_EVENT_OPEN_TOUR, detail };
    document.dispatchEvent(event);
    return true;
  } catch (err) {
    return false;
  }
}

export function requestHostSettingsPanel(panelId) {
  if (typeof document === 'undefined' || typeof document.dispatchEvent !== 'function') return false;
  const detail = { panel: String(panelId || '') };
  let event = null;
  try {
    event = typeof CustomEvent === 'function'
      ? new CustomEvent(HOST_EVENT_OPEN_SETTINGS_PANEL, { detail })
      : { type: HOST_EVENT_OPEN_SETTINGS_PANEL, detail };
    document.dispatchEvent(event);
    return true;
  } catch (err) {
    return false;
  }
}

export const PROVIDERS = ['claude', 'codex', 'dsh', 'hermes'];
export const PROVIDER_LABELS = {
  claude: 'Claude',
  codex: 'Codex',
  dsh: 'dsh（DeepSeek Harness）',
  hermes: 'Hermes',
};
/* Claudian 警告文案中的 provider 应用名 */
export const PROVIDER_MODEL_NAMES = {
  claude: 'Claude Code',
  codex: 'Codex',
  dsh: 'DeepSeek Harness',
  hermes: 'Hermes Agent',
};

/* 与 docs/agent-panel-1.6.0-api.md / agent_config.py 保持一致（b-1318：dashboard 风格
 * short/icon/desc 仅用于会话权限菜单展示；value 仍是各 provider 合法枚举）。 */
export const PERMISSION_MODES = {
  claude: [
    { value: 'auto', label: 'auto（自动；CLI --enable-auto-mode）', short: '自动', icon: '⚡', desc: 'Claude 自动判断并在需要时询问' },
    { value: 'manual', label: 'manual（默认权限 / 逐次询问）', short: '手动', icon: '✋', desc: 'Claude 每次编辑 / 执行前询问' },
    { value: 'acceptEdits', label: 'acceptEdits（自动接受文件编辑）', short: '自动编辑', icon: '✎', desc: '自动接受文件编辑' },
    { value: 'yolo', label: 'yolo（bypassPermissions，跳过全部审批，危险）', short: '跳过审批（危险）', icon: '⚠', desc: '跳过全部审批（bypassPermissions，危险）' },
  ],
  codex: [
    { value: 'auto-review', label: 'auto-review（自动审查审批）', short: '自动审查', icon: '⚡', desc: '自动审查审批' },
    { value: 'normal', label: 'normal（常规审批）', short: '常规', icon: '✋', desc: '常规审批（workspace-write / read-only）' },
    { value: 'yolo', label: 'yolo（跳过审批，危险）', short: '跳过审批（危险）', icon: '⚠', desc: '跳过审批（never + danger-full-access，危险）' },
  ],
  dsh: [
    { value: 'normal', label: 'normal（workspace-write）', short: '常规', icon: '✋', desc: 'workspace-write' },
    { value: 'yolo', label: 'yolo（danger-full-access，危险）', short: '跳过审批（危险）', icon: '⚠', desc: 'danger-full-access（危险）' },
    { value: 'read-only', label: 'read-only（只读）', short: '只读', icon: '⊘', desc: '只读' },
  ],
  /* Hermes：ACP 三模式（default/accept_edits/dont_ask）+ yolo（仅子进程环境 HERMES_YOLO_MODE=1） */
  hermes: [
    { value: 'default', label: 'default（默认：逐次审批）', short: '默认', icon: '✋', desc: '编辑与危险命令逐次审批（ACP mode default / ask）' },
    { value: 'accept_edits', label: 'accept_edits（自动接受工作区编辑）', short: '自动编辑', icon: '✎', desc: '自动允许工作区与临时目录编辑，敏感路径仍询问' },
    { value: 'dont_ask', label: "dont_ask（本会话不再询问编辑）", short: '不询问', icon: '⚡', desc: '本会话自动允许文件编辑（敏感路径除外）' },
    { value: 'yolo', label: 'yolo（HERMES_YOLO_MODE=1，跳过全部审批，危险）', short: '跳过审批（危险）', icon: '⚠', desc: '子进程环境 HERMES_YOLO_MODE=1，跳过全部审批（危险）' },
  ],
};

/* b-1309 全局 Agent 默认权限全部放开：三者默认 yolo（Claude bypassPermissions /
 * Codex never+danger-full-access / dsh danger-full-access）；旧 settings 由后端一次性迁移。 */
export const DEFAULT_PERMISSION = {
  claude: 'yolo',
  codex: 'yolo',
  dsh: 'yolo',
  hermes: 'yolo',
};

/* 仅 Native Windows（WSL 暂不支持，b-1278 口径） */
export const INSTALLATION_METHODS = [
  { value: 'native-windows', label: 'Native Windows（暂不支持 WSL）' },
];

/* 按 Claudian：Codex safeMode 仅 workspace-write | read-only */
export const CODEX_SAFE_MODES = [
  { value: 'workspace-write', label: 'workspace-write（工作区可写）' },
  { value: 'read-only', label: 'read-only（只读）' },
];

export const CODEX_RESPONSE_STYLES = ['pragmatic', 'friendly', 'none'];
export const CODEX_RESPONSE_VERBOSITIES = ['default', 'low', 'medium', 'high'];
export const CODEX_REASONING_SUMMARIES = ['auto', 'concise', 'detailed', 'none'];

/* 旧枚举（仅设置页兼容读取；新 schema 为布尔） */
export const DSH_CODE_MODES = [
  { value: 'native', label: 'native' },
  { value: 'both', label: 'both' },
];

export const EFFORT_OPTIONS = {
  claude: ['low', 'medium', 'high', 'xhigh', 'max'],
  codex: ['minimal', 'low', 'medium', 'high', 'xhigh'],
  dsh: ['low', 'medium', 'high', 'max'],
  /* Hermes ACP 无推理强度切口：不暴露 effort 选项（隐藏 / 不发送） */
  hermes: [],
};

/* b-1318：dashboard EFFORT_NAMES 风格标签（空值 = 默认）。 */
export const EFFORT_NAMES = {
  minimal: '极简',
  low: '低',
  medium: '中',
  high: '高',
  xhigh: '极高',
  max: '最大',
  ultra: '极限',
};

export function effortLabel(value) {
  return EFFORT_NAMES[String(value == null ? '' : value)] || '默认';
}

export const ENV_PREFIXES = {
  claude: ['ANTHROPIC_', 'CLAUDE_'],
  codex: ['OPENAI_', 'CODEX_'],
  dsh: ['DSH_', 'DEEPSEEK_'],
  hermes: ['HERMES_'],
};

export const ENV_SNIPPET_SCOPES = ['shared', 'claude', 'codex', 'dsh', 'hermes'];

/* 与 agent_config.SENSITIVE_ENV_HINTS 保持一致：敏感键名（大小写不敏感）拒绝保存 */
export const SENSITIVE_ENV_HINTS = ['KEY', 'TOKEN', 'SECRET', 'PASSWORD', 'PASSWD', 'CREDENTIAL', 'AUTH', 'BASE_URL'];

export function isSensitiveEnvKey(key) {
  const upper = String(key == null ? '' : key).toUpperCase();
  return SENSITIVE_ENV_HINTS.some((hint) => upper.includes(hint));
}

const RESERVED_PRESET_PLUGINS = ['@deepseek-ai/dsh-base', '@deepseek-ai/dsh-web-app', 'dsh-base', 'dsh-web-app'];

export const DSH_PIN_FALLBACK = '0.3.0-rc.4';
export const DSH_NODE_ENGINE_FALLBACK = '^24.22.3 || >=26.13.1';
export const DSH_PACKAGE = '@deepseek-ai/dsh';

export const INSTALL_TARGETS = [
  { id: 'node', label: 'Node.js', detail: '目标 24.22.3（dsh 引擎要求）' },
  { id: 'npm', label: 'npm（独立包）', detail: '解压到插件状态目录 tools/，不改系统 npm' },
  { id: 'dsh', label: 'dsh', detail: `@deepseek-ai/dsh@${DSH_PIN_FALLBACK}（固定版本）` },
  { id: 'claude', label: 'Claude Code', detail: '@anthropic-ai/claude-code npm 最新' },
  { id: 'codex', label: 'Codex', detail: '@openai/codex npm 最新' },
  { id: 'hermes', label: 'Hermes', detail: '无 npm 包：未安装时官网下载入口；已安装时可生成 hermes update --yes 升级计划（更新检查未联网）' },
];

/* 安装页额外一行：CC Switch 本体（仅只读检测 + 官网入口，不做 npm 升级） */
export const CC_SWITCH_ROW = {
  id: 'ccSwitch',
  label: 'CC Switch',
  detail: '本机是否安装检测（只读）+ 官网下载入口；插件不读写其数据库/配置',
};
export const INSTALL_ROW_TARGETS = INSTALL_TARGETS.concat([CC_SWITCH_ROW]);
export const UPGRADE_ORDER = ['node', 'npm', 'dsh', 'claude', 'codex', 'hermes'];

export const SOURCE_TRUST_LABELS = { official: '官方', mirror: '镜像' };
export const CHECKSUM_LABELS = {
  shasums_sha256: 'SHASUMS256.txt + 内置 pin 交叉校验',
  npm_integrity: 'registry dist.integrity（SRI）校验',
};

/* ---------------- 转义 / 错误 ---------------- */

export function escapeHtml(value) {
  return String(value == null ? '' : value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

export function errorInfo(error) {
  const body = error && error.body && typeof error.body === 'object' ? error.body : null;
  const err = body && body.error && typeof body.error === 'object' ? body.error : null;
  if (err) {
    return {
      code: String(err.code || ''),
      message: String(err.message || ''),
      hint: String(err.hint || ''),
      action: String(err.action || ''),
    };
  }
  return {
    code: String((error && error.code) || ''),
    message: String((error && error.message) || error || '未知错误'),
    hint: '',
    action: '',
  };
}

export function formatError(error) {
  const info = errorInfo(error);
  const parts = [];
  parts.push(info.code ? `[${info.code}] ${info.message}` : info.message);
  if (info.hint) parts.push(`提示：${info.hint}`);
  if (info.action) parts.push(`建议：${info.action}`);
  return parts.join('；');
}

/* ---------------- 通用文本解析 ---------------- */

function parseEnvLine(text, index, { prefixes = null, provider = '' } = {}) {
  const line = String(text == null ? '' : text).trim();
  if (!line || line.startsWith('#')) return { skip: true };
  const eq = line.indexOf('=');
  if (eq <= 0) return { error: `第 ${index + 1} 行格式应为 KEY=VALUE` };
  const key = line.slice(0, eq).trim();
  const value = line.slice(eq + 1);
  if (!/^[A-Z][A-Z0-9_]{0,63}$/.test(key)) {
    return { error: `第 ${index + 1} 行变量名非法：${key}` };
  }
  if (prefixes && !prefixes.some((prefix) => key.startsWith(prefix))) {
    return { error: `${key} 前缀不允许（${provider} 只收 ${prefixes.join(' / ')}）` };
  }
  if (isSensitiveEnvKey(key)) {
    return { error: `${key} 是敏感环境变量名（不允许含 ${SENSITIVE_ENV_HINTS.join(' / ')}），插件不再接收凭据类变量` };
  }
  if (/[\x00\r\n]/.test(value)) {
    return { error: `${key} 的值不能包含换行` };
  }
  return { key, value };
}

export function parseEnvText(text, provider) {
  const prefixes = ENV_PREFIXES[provider] || [];
  const env = {};
  const errors = [];
  String(text == null ? '' : text).split(/\r?\n/).forEach((raw, index) => {
    const parsed = parseEnvLine(raw, index, { prefixes, provider });
    if (parsed.skip) return;
    if (parsed.error) {
      errors.push(parsed.error);
      return;
    }
    env[parsed.key] = parsed.value;
  });
  return { env, errors };
}

/* 共享环境 / shared 片段：不限制 provider 前缀，仍拒绝敏感键与非法键名 */
export function parseSharedEnvText(text) {
  const env = {};
  const errors = [];
  String(text == null ? '' : text).split(/\r?\n/).forEach((raw, index) => {
    const parsed = parseEnvLine(raw, index, {});
    if (parsed.skip) return;
    if (parsed.error) {
      errors.push(parsed.error);
      return;
    }
    env[parsed.key] = parsed.value;
  });
  return { env, errors };
}

export function formatEnvText(env) {
  if (!env || typeof env !== 'object') return '';
  return Object.keys(env)
    .map((key) => `${key}=${env[key]}`)
    .join('\n');
}

/* 把 addition 的 KEY=VALUE 合并进 existing 文本（同名键覆盖；用于 env 片段「插入」） */
export function mergeEnvText(existingText, additionText, scope) {
  const scopeName = scope === 'shared' || !scope ? 'shared' : String(scope);
  const parsedAdd = scopeName === 'shared'
    ? parseSharedEnvText(additionText)
    : parseEnvText(additionText, scopeName);
  if (parsedAdd.errors.length) return { error: parsedAdd.errors.join('；') };
  const merged = {};
  const order = [];
  const push = (key, value) => {
    if (!(key in merged)) order.push(key);
    merged[key] = value;
  };
  String(existingText == null ? '' : existingText).split(/\r?\n/).forEach((raw, index) => {
    const parsed = parseEnvLine(raw, index, {});
    if (parsed.skip) return;
    if (parsed.error) return;
    push(parsed.key, parsed.value);
  });
  Object.keys(parsedAdd.env).forEach((key) => push(key, parsedAdd.env[key]));
  return { text: order.map((key) => `${key}=${merged[key]}`).join('\n'), env: merged };
}

export function parseModelsText(text) {
  const models = [];
  const errors = [];
  const seen = new Set();
  String(text == null ? '' : text).split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trim();
    if (!line) return;
    const parts = line.split('|');
    const id = String(parts[0] || '').trim();
    const label = parts.slice(1).join('|').trim();
    if (!id) {
      errors.push(`第 ${index + 1} 行模型 id 为空`);
      return;
    }
    if (seen.has(id)) return;
    seen.add(id);
    models.push(label ? { id, label } : { id });
  });
  return { models, errors };
}

export function formatModelsText(models) {
  if (!Array.isArray(models)) return '';
  return models
    .map((item) => {
      if (!item) return '';
      if (typeof item === 'string') return item;
      const id = String(item.id || item.value || '');
      const label = String(item.label || item.displayName || '');
      return label && label !== id ? `${id} | ${label}` : id;
    })
    .filter(Boolean)
    .join('\n');
}

export function parseAliasesText(text) {
  const aliases = {};
  const errors = [];
  String(text == null ? '' : text).split(/\r?\n/).forEach((raw, index) => {
    const line = raw.trim();
    if (!line) return;
    const eq = line.indexOf('=');
    if (eq <= 0) {
      errors.push(`第 ${index + 1} 行别名格式应为 模型id=别名`);
      return;
    }
    const key = line.slice(0, eq).trim();
    const value = line.slice(eq + 1).trim();
    if (!key) {
      errors.push(`第 ${index + 1} 行模型 id 为空`);
      return;
    }
    aliases[key] = value;
  });
  return { aliases, errors };
}

export function formatAliases(aliases) {
  if (!aliases || typeof aliases !== 'object') return '';
  return Object.keys(aliases)
    .map((key) => `${key}=${aliases[key]}`)
    .join('\n');
}

/* 旧 dsh 预设插件文本（每行一个 id）→ 列表 */
export function parsePresetPluginsText(text) {
  const out = [];
  const seen = new Set();
  String(text == null ? '' : text).split(/\r?\n/).forEach((raw) => {
    const line = raw.trim();
    if (!line || seen.has(line)) return;
    seen.add(line);
    out.push(line);
  });
  return out;
}

/* dsh presetPlugins（Claudian 语义）：YAML 插件行列表，每行对象需 id 与 name。
 * 本解析/校验/归一化与后端 agent_config.parse_preset_plugins_yaml 为同一规范子集（逐条镜像）：
 * - 空白 / # 注释 / 单个文档头 --- 与尾 ... / BOM 容忍；空文档、null/~ 归一化为 []；
 * - 块列表对象行 `- id: foo\n  name: bar`、单行或跨行顶层 flow 数组 [...]（含 JSON 数组）、
 *   旧版简写 `- 插件id`（归一化为 {id: 插件id, name: 插件id}）；
 * - 映射键必须是非空字符串（null/布尔/数字样式的裸键需加引号）；字符串支持单/双引号转义；
 * - !!js <表达式> 标量归一化为 {__jsExpr: "<表达式>"}（不执行，原样进入 dsh patch）；
 * - 不支持制表符缩进、多行标量 | >、锚点/别名及其它 ! 标签、多文档；
 * - 数值仅接受安全整数（±2^53-1）和有限浮点；键长 ≤128 且无控制字符，嵌套深度 ≤16；
 *   最多 64 行、文本 ≤4096 字符。
 */
const PRESET_OWN_ROW_IDS = [
  'claudian-compatibility', 'persona', 'agent-instructions', 'time-context',
  'tool-fs', 'tool-fs-search', 'skill-filesystem', 'tool-skill', 'tool-pwsh',
  'tool-bash', 'tool-jobs', 'tool-subagent-control', 'tool-subagent',
  'tool-subagent-fork', 'tool-ask-user', 'tool-web', 'compaction',
  'compaction-basic', 'command-compact', 'compaction-tool-result-pruner',
];
const PRESET_RESERVED_NAMES = ['@deepseek-ai/dsh-base', '@deepseek-ai/dsh-web-app', 'dsh-base', 'dsh-web-app'];
const PRESET_ROW_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._/@-]{0,127}$/;
const PRESET_LEGACY_RE = /^[a-z0-9][a-z0-9._/@-]{0,127}$/;
const PRESET_ROW_LIMIT = 64;
const PRESET_TEXT_LIMIT = 4096;
const PRESET_VALUE_DEPTH = 16;
const PRESET_YAML_KEY_LIMIT = 128;
const PRESET_YAML_FLOW_DEPTH = 64;
const PRESET_YAML_INT_RE = /^[-+]?[0-9]+$/;
const PRESET_YAML_FLOAT_RE = /^[-+]?(?:[0-9]+\.[0-9]*|\.[0-9]+|[0-9]+)(?:[eE][-+]?[0-9]+)?$/;
const PRESET_YAML_ESCAPES = { '"': '"', '\\': '\\', '/': '/', n: '\n', t: '\t', r: '\r', b: '\b', f: '\f', 0: '\0' };

const presetTrim = (value) => String(value == null ? '' : value).replace(/^[ \t]+|[ \t]+$/g, '');
// 与后端 Python 切片（len/code point）一致：按 Unicode 码点截断，避免切开代理对。
const presetHead = (text, count) => Array.from(String(text)).slice(0, count).join('');
const presetQuote = (value) => JSON.stringify(String(value));
const presetHasOwn = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);
const presetSetOwn = (obj, key, value) => {
  Object.defineProperty(obj, key, { value, enumerable: true, writable: true, configurable: true });
};

function presetIsJsExpr(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const keys = Object.keys(value);
  return keys.length === 1 && keys[0] === '__jsExpr' && typeof value.__jsExpr === 'string';
}

function presetStripComment(line) {
  let out = '';
  let quote = null;
  for (let i = 0; i < line.length; i += 1) {
    const ch = line[i];
    if (quote) {
      out += ch;
      if (quote === '"' && ch === '\\' && i + 1 < line.length) {
        out += line[i + 1];
        i += 1;
        continue;
      }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      out += ch;
      continue;
    }
    if (ch === '#' && (i === 0 || line[i - 1] === ' ' || line[i - 1] === '\t')) break;
    out += ch;
  }
  return out.replace(/[ \t]+$/, '');
}

function presetIsSeqItem(text) {
  return text === '-' || text.startsWith('- ');
}

function presetFindEntryColon(content) {
  let depth = 0;
  let quote = null;
  for (let index = 0; index < content.length; index += 1) {
    const ch = content[index];
    if (quote) {
      if (quote === '"' && ch === '\\') {
        index += 1;
        continue;
      }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '"' || ch === "'") {
      quote = ch;
      continue;
    }
    if (ch === '{' || ch === '[') {
      depth += 1;
      continue;
    }
    if (ch === '}' || ch === ']') {
      depth -= 1;
      continue;
    }
    if (ch === ':' && depth === 0) {
      if (index + 1 === content.length || content[index + 1] === ' ' || content[index + 1] === '\t') return index;
    }
  }
  return -1;
}

function presetParseUEscape(text, index, lineNo) {
  const digits = text.slice(index + 2, index + 6);
  if (digits.length !== 4 || !/^[0-9a-fA-F]{4}$/.test(digits)) {
    throw new Error(`第 ${lineNo} 行 \\u 转义非法`);
  }
  const code = Number.parseInt(digits, 16);
  let next = index + 6;
  if (code >= 0xD800 && code <= 0xDBFF && text.slice(next, next + 2) === '\\u') {
    const lowDigits = text.slice(next + 2, next + 6);
    if (/^[0-9a-fA-F]{4}$/.test(lowDigits)) {
      const low = Number.parseInt(lowDigits, 16);
      if (low >= 0xDC00 && low <= 0xDFFF) {
        return [String.fromCharCode(code, low), next + 6];
      }
    }
  }
  return [String.fromCharCode(code), next];
}

function presetParseQuoted(text, start, lineNo) {
  const quote = text[start];
  let index = start + 1;
  if (quote === "'") {
    let out = '';
    while (index < text.length) {
      const ch = text[index];
      if (ch === "'") {
        if (index + 1 < text.length && text[index + 1] === "'") {
          out += "'";
          index += 2;
          continue;
        }
        return [out, index + 1];
      }
      out += ch;
      index += 1;
    }
    throw new Error(`第 ${lineNo} 行引号未闭合`);
  }
  let out = '';
  while (index < text.length) {
    const ch = text[index];
    if (ch === '"') return [out, index + 1];
    if (ch === '\\') {
      if (index + 1 >= text.length) throw new Error(`第 ${lineNo} 行双引号转义不完整`);
      const esc = text[index + 1];
      if (esc === 'u') {
        const [decoded, next] = presetParseUEscape(text, index, lineNo);
        out += decoded;
        index = next;
        continue;
      }
      out += presetHasOwn(PRESET_YAML_ESCAPES, esc) ? PRESET_YAML_ESCAPES[esc] : esc;
      index += 2;
      continue;
    }
    out += ch;
    index += 1;
  }
  throw new Error(`第 ${lineNo} 行引号未闭合`);
}

function presetParsePlainScalar(token, lineNo) {
  const value = presetTrim(token);
  const lowered = value.toLowerCase();
  if (lowered === '' || lowered === 'null' || lowered === '~') return null;
  if (lowered === 'true') return true;
  if (lowered === 'false') return false;
  if (PRESET_YAML_INT_RE.test(value)) {
    const number = Number(value);
    if (!Number.isSafeInteger(number)) throw new Error(`第 ${lineNo} 行数字超出安全整数范围：${value}`);
    return Object.is(number, -0) ? 0 : number;
  }
  if (PRESET_YAML_FLOAT_RE.test(value)) {
    const number = Number(value);
    if (!Number.isFinite(number)) throw new Error(`第 ${lineNo} 行数字不是有限值：${value}`);
    return number;
  }
  return value;
}

function presetParseKey(raw, lineNo) {
  const token = presetTrim(raw);
  if (token === '') throw new Error(`第 ${lineNo} 行 key 必须是非空字符串`);
  if (token[0] === '"' || token[0] === "'") {
    const [value, index] = presetParseQuoted(token, 0, lineNo);
    if (presetTrim(token.slice(index)) !== '') {
      throw new Error(`第 ${lineNo} 行引号后有多余内容：${presetTrim(token.slice(index))}`);
    }
    if (value === '') throw new Error(`第 ${lineNo} 行 key 必须是非空字符串`);
    return value;
  }
  if ('!&*|>'.includes(token[0])) throw new Error(`第 ${lineNo} 行不支持 key 写法：${token}`);
  const lowered = token.toLowerCase();
  if (['null', '~', 'true', 'false'].includes(lowered)
    || PRESET_YAML_INT_RE.test(token) || PRESET_YAML_FLOAT_RE.test(token)) {
    throw new Error(`第 ${lineNo} 行 key 必须是非空字符串：${token}`);
  }
  return token;
}

function presetStartsJsTag(text) {
  return text.startsWith('!!js') && (text.length === 4 || text[4] === ' ' || text[4] === '\t');
}

function presetParseJsTag(rest, lineNo) {
  const body = presetTrim(rest);
  if (body === '') throw new Error(`第 ${lineNo} 行 !!js 缺少表达式`);
  if (body.startsWith('|') || body.startsWith('>')) throw new Error(`第 ${lineNo} 行不支持多行标量`);
  if (body.startsWith('&') || body.startsWith('*') || body.startsWith('!')) {
    throw new Error(`第 ${lineNo} 行不支持锚点/标签`);
  }
  let expr;
  if (body[0] === '"' || body[0] === "'") {
    const [value, index] = presetParseQuoted(body, 0, lineNo);
    if (presetTrim(body.slice(index)) !== '') {
      throw new Error(`第 ${lineNo} 行引号标量后有多余内容：${presetTrim(body.slice(index))}`);
    }
    expr = value;
  } else if (body.startsWith('[') || body.startsWith('{')) {
    throw new Error(`第 ${lineNo} 行 !!js 只支持字符串标量`);
  } else {
    expr = body;
  }
  if (presetTrim(expr) === '') throw new Error(`第 ${lineNo} 行 !!js 表达式不能为空`);
  return { __jsExpr: expr };
}

function presetFlowSkip(text, index) {
  let pos = index;
  while (pos < text.length && (text[pos] === ' ' || text[pos] === '\t' || text[pos] === '\n')) pos += 1;
  return pos;
}

function presetFlowJsTag(text, index, lineNo) {
  let pos = presetFlowSkip(text, index);
  if (pos >= text.length || ',]}'.includes(text[pos])) {
    throw new Error(`第 ${lineNo} 行 !!js 缺少表达式`);
  }
  let expr;
  if (text[pos] === '"' || text[pos] === "'") {
    const [value, next] = presetParseQuoted(text, pos, lineNo);
    expr = value;
    pos = next;
  } else {
    const start = pos;
    while (pos < text.length && !',]}'.includes(text[pos])) pos += 1;
    expr = presetTrim(text.slice(start, pos));
    if (expr.startsWith('|') || expr.startsWith('>')) throw new Error(`第 ${lineNo} 行不支持多行标量`);
    if (expr.startsWith('&') || expr.startsWith('*')) throw new Error(`第 ${lineNo} 行不支持锚点/别名`);
    if (expr.startsWith('!')) throw new Error(`第 ${lineNo} 行不支持标签：${presetHead(expr, 8)}`);
    if (expr.startsWith('[') || expr.startsWith('{')) throw new Error(`第 ${lineNo} 行 !!js 只支持字符串标量`);
  }
  if (presetTrim(expr) === '') throw new Error(`第 ${lineNo} 行 !!js 表达式不能为空`);
  return [expr, pos];
}

function presetFlowValue(text, index, lineNo, depth) {
  if (depth > PRESET_YAML_FLOW_DEPTH) throw new Error(`嵌套层级超过上限（${PRESET_YAML_FLOW_DEPTH}）`);
  let pos = presetFlowSkip(text, index);
  if (pos >= text.length) throw new Error(`第 ${lineNo} 行流集合缺值`);
  const ch = text[pos];
  if (ch === '[') return presetFlowSeq(text, pos + 1, lineNo, depth + 1);
  if (ch === '{') return presetFlowMap(text, pos + 1, lineNo, depth + 1);
  if (ch === ',' || ch === ']' || ch === '}') throw new Error(`第 ${lineNo} 行流集合缺值`);
  if (ch === '"' || ch === "'") return presetParseQuoted(text, pos, lineNo);
  if (text.startsWith('!!js', pos)) {
    const end = pos + 4;
    if (end === text.length || text[end] === ' ' || text[end] === '\t' || text[end] === '\n') {
      const [expr, next] = presetFlowJsTag(text, end, lineNo);
      return [{ __jsExpr: expr }, next];
    }
  }
  const start = pos;
  while (pos < text.length && !',]}'.includes(text[pos])) pos += 1;
  const token = presetTrim(text.slice(start, pos));
  if (token === '') throw new Error(`第 ${lineNo} 行流集合缺值`);
  if (token.startsWith('|') || token.startsWith('>')) throw new Error(`第 ${lineNo} 行不支持多行标量`);
  if (token.startsWith('&') || token.startsWith('*')) throw new Error(`第 ${lineNo} 行不支持锚点/别名`);
  if (token.startsWith('!')) throw new Error(`第 ${lineNo} 行不支持标签：${presetHead(token, 8)}`);
  if (token.startsWith('[') || token.startsWith('{')) throw new Error(`第 ${lineNo} 行流集合缺值`);
  return [presetParsePlainScalar(token, lineNo), pos];
}

function presetFlowSeq(text, index, lineNo, depth) {
  const items = [];
  let pos = presetFlowSkip(text, index);
  if (pos < text.length && text[pos] === ']') return [items, pos + 1];
  while (true) {
    const [value, next] = presetFlowValue(text, pos, lineNo, depth);
    items.push(value);
    pos = presetFlowSkip(text, next);
    if (pos >= text.length) throw new Error(`第 ${lineNo} 行流集合未闭合`);
    if (text[pos] === ',') {
      pos = presetFlowSkip(text, pos + 1);
      if (pos < text.length && text[pos] === ']') return [items, pos + 1];
      continue;
    }
    if (text[pos] === ']') return [items, pos + 1];
    throw new Error(`第 ${lineNo} 行流集合条目后有非法字符：${text[pos]}`);
  }
}

function presetFlowKey(text, index, lineNo) {
  if (index >= text.length) throw new Error(`第 ${lineNo} 行流映射缺 key`);
  if (text[index] === '"' || text[index] === "'") {
    const [value, next] = presetParseQuoted(text, index, lineNo);
    if (value === '') throw new Error(`第 ${lineNo} 行流映射缺 key`);
    return [value, next];
  }
  const start = index;
  let pos = index;
  while (pos < text.length && !':,}]'.includes(text[pos])) pos += 1;
  const token = presetTrim(text.slice(start, pos));
  if (token === '') throw new Error(`第 ${lineNo} 行流映射缺 key`);
  return [presetParseKey(token, lineNo), pos];
}

function presetFlowMap(text, index, lineNo, depth) {
  const result = {};
  let pos = presetFlowSkip(text, index);
  if (pos < text.length && text[pos] === '}') return [result, pos + 1];
  while (true) {
    pos = presetFlowSkip(text, pos);
    const [key, keyNext] = presetFlowKey(text, pos, lineNo);
    pos = presetFlowSkip(text, keyNext);
    if (pos >= text.length || text[pos] !== ':') {
      throw new Error(`第 ${lineNo} 行流映射条目不是 key: value 形式`);
    }
    pos = presetFlowSkip(text, pos + 1);
    if (pos >= text.length || text[pos] === ',' || text[pos] === '}') {
      throw new Error(`第 ${lineNo} 行流映射缺值`);
    }
    const [value, next] = presetFlowValue(text, pos, lineNo, depth);
    presetSetOwn(result, key, value);
    pos = presetFlowSkip(text, next);
    if (pos >= text.length) throw new Error(`第 ${lineNo} 行流集合未闭合`);
    if (text[pos] === ',') {
      pos = presetFlowSkip(text, pos + 1);
      if (pos < text.length && text[pos] === '}') return [result, pos + 1];
      continue;
    }
    if (text[pos] === '}') return [result, pos + 1];
    throw new Error(`第 ${lineNo} 行流映射条目后有非法字符：${text[pos]}`);
  }
}

function presetFlowDocument(text, lineNo, depth = 0) {
  const [value, index] = presetFlowValue(text, presetFlowSkip(text, 0), lineNo, depth);
  const rest = presetFlowSkip(text, index);
  if (rest !== text.length) {
    throw new Error(`第 ${lineNo} 行流集合后有多余内容：${presetTrim(text.slice(rest))}`);
  }
  return value;
}

function presetParseValueToken(raw, lineNo, depth) {
  const value = presetTrim(raw);
  if (value === '') return null;
  if (value.startsWith('|') || value.startsWith('>')) throw new Error(`第 ${lineNo} 行不支持多行标量`);
  if (value.startsWith('!!js')) {
    if (presetStartsJsTag(value)) return presetParseJsTag(value.slice(4), lineNo);
    throw new Error(`第 ${lineNo} 行不支持标签：${presetHead(value, 8)}`);
  }
  if (value.startsWith('&') || value.startsWith('*')) throw new Error(`第 ${lineNo} 行不支持锚点/别名`);
  if (value.startsWith('!')) throw new Error(`第 ${lineNo} 行不支持标签：${presetHead(value, 8)}`);
  if (value.startsWith('[') || value.startsWith('{')) return presetFlowDocument(value, lineNo, depth);
  if (value[0] === '"' || value[0] === "'") {
    const [parsed, index] = presetParseQuoted(value, 0, lineNo);
    if (presetTrim(value.slice(index)) !== '') {
      throw new Error(`第 ${lineNo} 行引号标量后有多余内容：${presetTrim(value.slice(index))}`);
    }
    return parsed;
  }
  return presetParsePlainScalar(value, lineNo);
}

function presetPrepareLines(text) {
  const normalized = String(text).replace(/\r\n?/g, '\n');
  const entries = [];
  normalized.split('\n').forEach((raw, idx) => {
    const lineNo = idx + 1;
    const stripped = presetStripComment(raw);
    const content = presetTrim(stripped);
    if (!content) return;
    const leadingMatch = stripped.match(/^[ \t]*/);
    const leading = leadingMatch ? leadingMatch[0] : '';
    if (leading.includes('\t')) throw new Error(`第 ${lineNo} 行缩进不能使用制表符`);
    entries.push({ lineNo, indent: leading.length, content });
  });
  if (entries.length && entries[0].indent === 0 && entries[0].content === '---') entries.shift();
  if (entries.length && entries[entries.length - 1].indent === 0 && entries[entries.length - 1].content === '...') entries.pop();
  entries.forEach((line) => {
    if (line.indent === 0 && (line.content === '---' || line.content === '...')) {
      throw new Error(`第 ${line.lineNo} 行不支持多文档分隔符`);
    }
  });
  return entries;
}

function presetParseYamlDocument(input) {
  const text = String(input);
  const source = text.startsWith('\ufeff') ? text.slice(1) : text;
  const lines = presetPrepareLines(source);
  if (!lines.length) return null;
  let pos = 0;
  const first = lines[0];
  if (first.content.startsWith('[') || first.content.startsWith('{')) {
    return presetFlowDocument(lines.map((line) => line.content).join(' '), first.lineNo, 0);
  }
  if (lines.length === 1 && !presetIsSeqItem(first.content) && presetFindEntryColon(first.content) < 0) {
    return presetParseValueToken(first.content, first.lineNo, 0);
  }
  function parseBlock(indent, depth) {
    if (depth > PRESET_YAML_FLOW_DEPTH) throw new Error(`嵌套层级超过上限（${PRESET_YAML_FLOW_DEPTH}）`);
    const line = lines[pos];
    if (presetIsSeqItem(line.content)) return parseSequence(indent, depth);
    return parseMapping(indent, null, depth);
  }
  function parseSequence(indent, depth) {
    const items = [];
    while (pos < lines.length) {
      const { lineNo, indent: lineIndent, content } = lines[pos];
      if (lineIndent !== indent || !presetIsSeqItem(content)) break;
      pos += 1;
      const rest = presetTrim(content.slice(1));
      if (rest === '') {
        if (pos < lines.length && lines[pos].indent > indent) {
          items.push(parseBlock(lines[pos].indent, depth + 1));
        } else {
          items.push(null);
        }
        continue;
      }
      if (presetStartsJsTag(rest)) {
        items.push(presetParseValueToken(rest, lineNo, depth + 1));
        continue;
      }
      if (presetFindEntryColon(rest) >= 0) {
        items.push(parseMapping(indent + 2, { lineNo, content: rest }, depth + 1));
      } else {
        items.push(presetParseValueToken(rest, lineNo, depth + 1));
      }
    }
    return items;
  }
  function parseMapping(indent, firstPending, depth) {
    const result = {};
    let pending = firstPending;
    while (true) {
      let lineNo;
      let content;
      if (pending) {
        ({ lineNo, content } = pending);
        pending = null;
      } else {
        if (pos >= lines.length) break;
        lineNo = lines[pos].lineNo;
        const lineIndent = lines[pos].indent;
        content = lines[pos].content;
        if (lineIndent < indent) break;
        if (lineIndent > indent) throw new Error(`第 ${lineNo} 行缩进或结构不合法`);
        if (presetIsSeqItem(content)) throw new Error(`第 ${lineNo} 行不能混用序列与映射`);
        pos += 1;
      }
      const colon = presetFindEntryColon(content);
      if (colon < 0) throw new Error(`第 ${lineNo} 行不是 key: value 形式：${content}`);
      const keyRaw = presetTrim(content.slice(0, colon));
      if (!keyRaw) throw new Error(`第 ${lineNo} 行缺 key`);
      const key = presetParseKey(keyRaw, lineNo);
      const rawValue = presetTrim(content.slice(colon + 1));
      let value;
      if (rawValue === '') {
        if (pos < lines.length && lines[pos].indent > indent) {
          value = parseBlock(lines[pos].indent, depth + 1);
        } else {
          value = null;
        }
      } else {
        value = presetParseValueToken(rawValue, lineNo, depth + 1);
      }
      presetSetOwn(result, key, value);
    }
    return result;
  }
  const value = parseBlock(first.indent, 0);
  if (pos !== lines.length) throw new Error(`第 ${lines[pos].lineNo} 行缩进或结构不合法`);
  return value;
}

function presetValidateValue(value, path, depth) {
  if (depth > PRESET_VALUE_DEPTH) throw new Error(`${path} 嵌套层级超过上限（${PRESET_VALUE_DEPTH}）`);
  if (value === null || typeof value === 'boolean' || typeof value === 'string') return value;
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error(`${path} 不允许 NaN / Infinity`);
    return Object.is(value, -0) ? 0 : value;
  }
  if (Array.isArray(value)) {
    return value.map((item, i) => presetValidateValue(item, `${path}[${i}]`, depth + 1));
  }
  if (value && typeof value === 'object') {
    const out = {};
    Object.keys(value).forEach((key) => {
      if (typeof key !== 'string' || !key) throw new Error(`${path} 的键必须是非空字符串`);
      if (Array.from(key).length > PRESET_YAML_KEY_LIMIT || /[\x00-\x1f\x7f]/.test(key)) {
        throw new Error(`${path} 含非法键：${presetQuote(key)}`);
      }
      presetSetOwn(out, key, presetValidateValue(value[key], `${path}.${key}`, depth + 1));
    });
    return out;
  }
  throw new Error(`${path} 含不支持的 YAML 值类型`);
}

function validatePresetPluginRows(rows) {
  if (rows === null || rows === undefined) return { plugins: [], errors: [] };
  if (!Array.isArray(rows)) return { plugins: [], errors: ['presetPlugins 必须是 YAML 插件行列表'] };
  if (rows.length > PRESET_ROW_LIMIT) {
    return { plugins: [], errors: [`presetPlugins 最多 ${PRESET_ROW_LIMIT} 行`] };
  }
  try {
    const normalized = rows.map((item, index) => presetValidateValue(item, `第 ${index + 1} 个插件行`, 0));
    const plugins = [];
    const seen = new Set();
    normalized.forEach((item, index) => {
      const label = `第 ${index + 1} 个插件行`;
      if (typeof item === 'string') {
        const pluginId = presetTrim(item);
        if (!pluginId) throw new Error(`${label} 插件 id 为空`);
        if (!PRESET_LEGACY_RE.test(pluginId)) {
          throw new Error(`${label} 不是合法的 preset 插件 id：${presetQuote(pluginId)}`);
        }
        if (PRESET_RESERVED_NAMES.includes(pluginId)) throw new Error(`${label} 不允许使用内置包：${pluginId}`);
        if (PRESET_OWN_ROW_IDS.includes(pluginId)) throw new Error(`${label} id 与内置 preset 插件行冲突：${pluginId}`);
        if (seen.has(pluginId)) throw new Error(`${label} id 重复：${pluginId}`);
        seen.add(pluginId);
        plugins.push({ id: pluginId, name: pluginId });
        return;
      }
      if (!item || typeof item !== 'object' || Array.isArray(item)) {
        throw new Error(`${label} 必须是对象（含 id 与 name）`);
      }
      const rawId = presetHasOwn(item, 'id') ? item.id : undefined;
      const rawName = presetHasOwn(item, 'name') ? item.name : undefined;
      if (typeof rawId !== 'string' || !presetTrim(rawId)) throw new Error(`${label} 需要非空字符串 id`);
      if (rawId !== presetTrim(rawId) || !PRESET_ROW_ID_RE.test(rawId)) {
        throw new Error(`${label} 的 id 非法：${presetQuote(rawId)}`);
      }
      if (typeof rawName !== 'string' || !presetTrim(rawName)) {
        throw new Error(`${label} 需要非空字符串 name（插件模块名）`);
      }
      if (rawName !== presetTrim(rawName) || Array.from(rawName).length > 512 || /[\x00-\x1f\x7f]/.test(rawName)) {
        throw new Error(`${label} 的 name 非法：${presetQuote(rawName)}`);
      }
      if (PRESET_OWN_ROW_IDS.includes(rawId)) throw new Error(`${label} id 与内置 preset 插件行冲突：${rawId}`);
      if (PRESET_RESERVED_NAMES.includes(rawName)) throw new Error(`${label} 不允许使用内置包：${rawName}`);
      if (seen.has(rawId)) throw new Error(`${label} id 重复：${rawId}`);
      if (presetHasOwn(item, 'disabled') && typeof item.disabled !== 'boolean' && !presetIsJsExpr(item.disabled)) {
        throw new Error(`${label} 的 disabled 必须是布尔值或 !!js 表达式`);
      }
      seen.add(rawId);
      plugins.push(item);
    });
    return { plugins, errors: [] };
  } catch (error) {
    return { plugins: [], errors: [error && error.message ? error.message : String(error)] };
  }
}

export function parsePresetPluginsYaml(text) {
  const source = String(text == null ? '' : text);
  if (Array.from(source).length > PRESET_TEXT_LIMIT) {
    return { plugins: [], errors: [`presetPlugins 文本超过 ${PRESET_TEXT_LIMIT} 字符上限`] };
  }
  let parsed;
  try {
    parsed = presetParseYamlDocument(source);
  } catch (error) {
    return { plugins: [], errors: [`YAML 解析失败：${error && error.message ? error.message : String(error)}`] };
  }
  return validatePresetPluginRows(parsed);
}

function presetYamlIsPlain(text) {
  if (!/^[A-Za-z0-9_][A-Za-z0-9._/-]*$/.test(text)) return false;
  const lowered = text.toLowerCase();
  if (lowered === 'true' || lowered === 'false' || lowered === 'null' || lowered === '~') return false;
  if (PRESET_YAML_INT_RE.test(text) || PRESET_YAML_FLOAT_RE.test(text)) return false;
  return true;
}

function presetYamlScalarText(value) {
  if (value === null || value === undefined) return 'null';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return 'null';
    const text = String(value);
    // 超出安全整数的整数值数字（如 1e20 / 9007199254740992）String() 不带小数点，
    // 会被两端解析器按整数判定为「超出安全整数范围」；改写为浮点形式（.0）保证往返。
    if (PRESET_YAML_INT_RE.test(text) && !Number.isSafeInteger(value)) return `${text}.0`;
    return text;
  }
  const text = String(value);
  if (presetYamlIsPlain(text)) return text;
  if (/[\x00-\x1f\x7f]/.test(text)) return presetYamlDoubleQuoted(text);
  return `'${text.replace(/'/g, "''")}'`;
}

function presetYamlKeyText(key) {
  const text = String(key);
  if (/^[A-Za-z_][A-Za-z0-9_-]*$/.test(text)) {
    const lowered = text.toLowerCase();
    if (lowered !== 'true' && lowered !== 'false' && lowered !== 'null' && lowered !== '~') return text;
  }
  if (/[\x00-\x1f\x7f]/.test(text)) return presetYamlDoubleQuoted(text);
  return `'${text.replace(/'/g, "''")}'`;
}

function presetYamlDoubleQuoted(text) {
  let out = '"';
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    const code = text.charCodeAt(i);
    if (ch === '\\') out += '\\\\';
    else if (ch === '"') out += '\\"';
    else if (ch === '\n') out += '\\n';
    else if (ch === '\r') out += '\\r';
    else if (ch === '\t') out += '\\t';
    else if (ch === '\b') out += '\\b';
    else if (ch === '\f') out += '\\f';
    else if (code < 0x20 || code === 0x7f) out += `\\u${code.toString(16).padStart(4, '0')}`;
    else out += ch;
  }
  return `${out}"`;
}

function presetYamlScalarToken(value) {
  if (presetIsJsExpr(value)) return `!!js ${presetYamlDoubleQuoted(value.__jsExpr)}`;
  return presetYamlScalarText(value);
}

function presetYamlInline(value) {
  if (presetIsJsExpr(value)) return `!!js ${presetYamlDoubleQuoted(value.__jsExpr)}`;
  if (Array.isArray(value)) return `[${value.map((item) => presetYamlInline(item)).join(', ')}]`;
  if (value && typeof value === 'object') {
    const keys = Object.keys(value);
    return `{${keys.map((key) => `${presetYamlKeyText(key)}: ${presetYamlInline(value[key])}`).join(', ')}}`;
  }
  return presetYamlScalarText(value);
}

function presetYamlBlock(value, indent) {
  const pad = ' '.repeat(indent);
  if (presetIsJsExpr(value)) return [`${pad}${presetYamlScalarToken(value)}`];
  if (Array.isArray(value)) {
    if (!value.length) return [`${pad}[]`];
    const out = [];
    value.forEach((item) => {
      if (item && typeof item === 'object' && !Array.isArray(item) && !presetIsJsExpr(item)) {
        const nested = presetYamlBlock(item, indent + 2);
        out.push(`${pad}- ${nested[0].trim()}`);
        out.push(...nested.slice(1));
      } else {
        out.push(`${pad}- ${presetYamlInline(item)}`);
      }
    });
    return out;
  }
  if (value && typeof value === 'object') {
    const keys = Object.keys(value);
    if (!keys.length) return [`${pad}{}`];
    const out = [];
    keys.forEach((key) => {
      const item = value[key];
      if (presetIsJsExpr(item)) {
        out.push(`${pad}${presetYamlKeyText(key)}: ${presetYamlScalarToken(item)}`);
      } else if (item && typeof item === 'object' && !Array.isArray(item)) {
        const nested = presetYamlBlock(item, indent + 2);
        const firstTrimmed = nested[0].trim();
        if (nested.length === 1 && (firstTrimmed.startsWith('{') || firstTrimmed.startsWith('['))) {
          out.push(`${pad}${presetYamlKeyText(key)}: ${firstTrimmed}`);
        } else {
          out.push(`${pad}${presetYamlKeyText(key)}:`);
          out.push(...nested);
        }
      } else if (Array.isArray(item)) {
        if (!item.length) {
          out.push(`${pad}${presetYamlKeyText(key)}: []`);
        } else {
          out.push(`${pad}${presetYamlKeyText(key)}:`);
          out.push(...presetYamlBlock(item, indent + 2));
        }
      } else {
        out.push(`${pad}${presetYamlKeyText(key)}: ${presetYamlScalarText(item)}`);
      }
    });
    return out;
  }
  return [`${pad}${presetYamlScalarText(value)}`];
}

export function formatPresetPluginsYaml(plugins) {
  if (!Array.isArray(plugins)) return '';
  const rows = plugins.filter((item) => (typeof item === 'string' && presetTrim(item)) || (item && typeof item === 'object'));
  if (!rows.length) return '';
  if (rows.every((item) => typeof item === 'string')) return rows.map((item) => `- ${presetTrim(item)}`).join('\n');
  return rows.map((item) => {
    if (typeof item === 'string') return `- ${presetTrim(item)}`;
    const lines = presetYamlBlock(item, 2);
    if (!lines.length) return '';
    return [`- ${lines[0].trim()}`, ...lines.slice(1)].join('\n');
  }).filter(Boolean).join('\n');
}

/* ---------------- 模型 / 推理强度 / 权限 ---------------- */

export function providerSettingsOf(settings, provider) {
  const providers = (settings && settings.providers) || {};
  return providers[provider] || {};
}

export function modelAliasesOf(cfg) {
  if (cfg && cfg.modelAliases && typeof cfg.modelAliases === 'object') return cfg.modelAliases;
  if (cfg && cfg.aliases && typeof cfg.aliases === 'object') return cfg.aliases;
  return {};
}

function modelEfforts(entry) {
  if (!entry || typeof entry !== 'object') return [];
  const raw = entry.supportedEffortLevels || entry.efforts || entry.supportedReasoningEfforts || [];
  if (!Array.isArray(raw)) return [];
  const out = [];
  raw.forEach((item) => {
    const value = typeof item === 'string'
      ? item
      : (item && (item.id || item.value || item.effort || item.reasoningEffort || item.name)) || '';
    const text = String(value || '').trim();
    if (text && !out.includes(text)) out.push(text);
  });
  return out;
}

/**
 * 合并模型目录：discoveredModels（发现）→ sessionModels（会话）→ models（自定义旧列表），
 * 同 id 后加入者提供的 label 覆盖前者；hidden 条目在选项中隐藏但仍记录可用性。
 */
export function modelCatalogFor(provider, settings, sessionModels) {
  const cfg = providerSettingsOf(settings, provider);
  const byId = new Map();
  const add = (raw) => {
    if (!raw) return;
    const id = String(typeof raw === 'string' ? raw : (raw.id || raw.value || raw.model || raw.encodedId || '')).trim();
    if (!id) return;
    const obj = typeof raw === 'object' ? raw : {};
    const labelRaw = obj.label || obj.displayName || obj.name || '';
    const efforts = modelEfforts(obj);
    const prev = byId.get(id) || {
      id,
      label: id,
      efforts: [],
      hidden: false,
      description: '',
      available: true,
      providerLabel: '',
      isDefault: false,
    };
    byId.set(id, {
      id,
      label: labelRaw ? String(labelRaw) : prev.label,
      efforts: efforts.length ? efforts : prev.efforts,
      hidden: Boolean(obj.hidden) || prev.hidden,
      description: String(obj.description || prev.description || ''),
      available: obj.isAvailable === false || obj.available === false ? false : prev.available,
      providerLabel: String(obj.providerLabel || obj.provider || prev.providerLabel || ''),
      isDefault: Boolean(obj.isDefault) || prev.isDefault,
    });
  };
  (Array.isArray(cfg.discoveredModels) ? cfg.discoveredModels : []).forEach(add);
  (Array.isArray(sessionModels) ? sessionModels : []).forEach(add);
  (Array.isArray(cfg.models) ? cfg.models : []).forEach(add);
  return Array.from(byId.values());
}

/**
 * Claudian 语义：visibleModels 是有序的「已启用模型」列表；空 / 未选择 = 未启用任何模型
 * （不显示全部），由调用方显示橙色警告。只返回已启用模型，顺序遵循 visibleModels。
 */
export function modelOptionsFor(provider, settings, sessionModels) {
  const cfg = providerSettingsOf(settings, provider);
  const catalog = modelCatalogFor(provider, settings, sessionModels);
  const byId = new Map(catalog.map((item) => [item.id, item]));
  const visible = [];
  (Array.isArray(cfg.visibleModels) ? cfg.visibleModels : []).forEach((raw) => {
    const id = String(raw == null ? '' : raw).trim();
    if (id && !visible.includes(id)) visible.push(id);
  });
  if (!visible.length) return [];
  const aliases = modelAliasesOf(cfg);
  return visible.map((id) => {
    const item = byId.get(id) || { id, label: id, efforts: [], available: false };
    const alias = aliases[id];
    let label;
    if (alias) label = `${alias}（${id}）`;
    else if (item.label && item.label !== id) label = `${item.label}（${id}）`;
    else label = id;
    return {
      id,
      label,
      efforts: item.efforts || [],
      available: catalog.length ? Boolean(byId.get(id)) && item.available !== false : true,
    };
  });
}

export function hasEnabledModels(provider, settings, sessionModels) {
  return modelOptionsFor(provider, settings, sessionModels).length > 0;
}

/**
 * 默认模型 id：显式 defaultModel 优先；未设置时按 Claudian 语义取 visibleModels 中
 * 第一个「已知且 isAvailable !== false」的模型（目录为空时退回首个已选模型）。
 */
export function modelDefaultIdFor(visibleModels, catalog, explicitDefault) {
  const explicit = String(explicitDefault == null ? '' : explicitDefault).trim();
  if (explicit) return explicit;
  const list = (Array.isArray(visibleModels) ? visibleModels : [])
    .map((raw) => String(raw == null ? '' : raw).trim())
    .filter(Boolean);
  if (!list.length) return '';
  const items = Array.isArray(catalog) ? catalog : [];
  if (!items.length) return list[0];
  const known = new Map(items.map((item) => [String(item && item.id != null ? item.id : ''), item]));
  const hit = list.find((id) => {
    const item = known.get(id);
    if (!item) return false;
    return item.available !== false && item.isAvailable !== false;
  });
  return hit || '';
}

/** 已选模型是否不可用：目录存在但未报告该 id，或目录项标记 isAvailable/available 为 false。 */
export function modelUnavailableFor(catalog, id) {
  const items = Array.isArray(catalog) ? catalog : [];
  if (!items.length) return false;
  const key = String(id == null ? '' : id);
  const item = items.find((entry) => String(entry && entry.id != null ? entry.id : '') === key);
  if (!item) return true;
  return item.available === false || item.isAvailable === false;
}

/** provider 启用但没有可用模型时返回警告文案（Claudian 同款语义，中文化），否则空串。 */
export function modelEnablementWarning(provider, settings, sessionModels) {
  const cfg = providerSettingsOf(settings, provider);
  if (cfg.enabled === false) return '';
  if (hasEnabledModels(provider, settings, sessionModels)) return '';
  const name = PROVIDER_MODEL_NAMES[provider] || provider;
  return `尚未启用任何 ${name} 模型。请在下方「可见模型」中至少启用一个模型。`;
}

/** 某模型可选推理强度：会话/发现/设置里的模型条目优先，否则退回 provider 常用列表。 */
export function effectiveEfforts(provider, modelId, settings, sessionModels) {
  if (provider === 'hermes') return [];
  const cfg = providerSettingsOf(settings, provider);
  const pools = [];
  (Array.isArray(sessionModels) ? sessionModels : []).forEach((item) => pools.push(item));
  (Array.isArray(cfg.discoveredModels) ? cfg.discoveredModels : []).forEach((item) => pools.push(item));
  (Array.isArray(cfg.models) ? cfg.models : []).forEach((item) => pools.push(item));
  for (const entry of pools) {
    const id = String(typeof entry === 'string' ? entry : (entry && (entry.id || entry.value || entry.model)) || '');
    if (id && id === String(modelId || '')) {
      const list = modelEfforts(entry);
      if (list.length) {
        if (provider === 'codex' && !cfg.enableUltraEffort) {
          return list.filter((value) => value !== 'ultra');
        }
        return list;
      }
    }
  }
  const base = (EFFORT_OPTIONS[provider] || []).slice();
  if (provider === 'codex' && cfg.enableUltraEffort && !base.includes('ultra')) base.push('ultra');
  return base;
}

export function permissionModesFor(provider) {
  return PERMISSION_MODES[provider] || [];
}

export function defaultPermissionFor(provider) {
  return DEFAULT_PERMISSION[provider] || '';
}

/** b-1318：查模型原始条目（session 模型 → discovered → configured），用于能力判定。 */
export function modelEntryFor(provider, modelId, settings, sessionModels) {
  const cfg = providerSettingsOf(settings, provider);
  const pools = [sessionModels, cfg.discoveredModels, cfg.models];
  for (const pool of pools) {
    if (!Array.isArray(pool)) continue;
    for (const entry of pool) {
      const id = String(
        typeof entry === 'string'
          ? entry
          : (entry && (entry.id || entry.value || entry.model)) || '',
      ).trim();
      if (id && id === String(modelId || '').trim()) return entry;
    }
  }
  return null;
}

/** 当前模型是否支持 Effort 档位（模型条目显式 supportsEffort=false → 不支持）。 */
export function modelSupportsEffort(provider, modelId, settings, sessionModels) {
  const entry = modelEntryFor(provider, modelId, settings, sessionModels);
  if (entry && typeof entry === 'object' && entry.supportsEffort === false) return false;
  return effectiveEfforts(provider, modelId, settings, sessionModels).length > 0;
}

/** dashboard 滑块定位：选中值对应下标；空/未命中回落 min(2, len-1)。 */
export function effortSliderIndex(levels, effort) {
  const list = Array.isArray(levels) ? levels : [];
  if (!list.length) return -1;
  const idx = list.indexOf(String(effort == null ? '' : effort));
  return idx >= 0 ? idx : Math.min(2, list.length - 1);
}

/** b-1318：运行中会话更新请求体（空 model/effort → null=回默认）。 */
export function buildSessionUpdatePayload(patch) {
  const input = patch && typeof patch === 'object' ? patch : {};
  const payload = {};
  if (Object.prototype.hasOwnProperty.call(input, 'model')) {
    payload.model = String(input.model == null ? '' : input.model).trim() || null;
  }
  if (Object.prototype.hasOwnProperty.call(input, 'effort')) {
    payload.effort = String(input.effort == null ? '' : input.effort).trim() || null;
  }
  if (Object.prototype.hasOwnProperty.call(input, 'permissionMode')) {
    const mode = String(input.permissionMode == null ? '' : input.permissionMode).trim();
    if (mode) payload.permissionMode = mode;
  }
  return payload;
}

/* ---------------- 会话请求体构造 ---------------- */

export function buildStartPayload({
  provider, cwd, model, effort, permissionMode, settings, linkedContext, resumeSessionId,
  resumeFromSessionId, reuseFromSessionId,
}) {
  if (!PROVIDERS.includes(provider)) throw new Error(`未知 provider：${provider}`);
  const cfg = providerSettingsOf(settings, provider);
  // b-1309：cwd 可选；缺省不传，由后端解析软件安装根（仅旧会话恢复等显式场景传 cwd）
  const payload = { provider };
  const cwdText = String(cwd || '').trim();
  if (cwdText) payload.cwd = cwdText;
  const chosenModel = String(model != null && model !== '' ? model : (cfg.defaultModel || '')).trim();
  const effortMap = provider === 'dsh'
    ? (cfg.preferredReasoningByModel && typeof cfg.preferredReasoningByModel === 'object' && cfg.preferredReasoningByModel)
      || (cfg.effortByModel && typeof cfg.effortByModel === 'object' && cfg.effortByModel)
      || {}
    : (cfg.effortByModel && typeof cfg.effortByModel === 'object' && cfg.effortByModel)
      || (cfg.preferredReasoningByModel && typeof cfg.preferredReasoningByModel === 'object' && cfg.preferredReasoningByModel)
      || {};
  const mappedEffort = chosenModel ? (effortMap[chosenModel] || '') : '';
  const chosenEffort = String(effort != null && effort !== '' ? effort : (mappedEffort || '')).trim();
  const chosenPermission = String(
    permissionMode != null && permissionMode !== ''
      ? permissionMode
      : (cfg.permissionMode || defaultPermissionFor(provider)),
  ).trim();
  if (chosenModel) payload.model = chosenModel;
  if (chosenEffort && provider !== 'hermes') payload.effort = chosenEffort;
  if (chosenPermission) payload.permissionMode = chosenPermission;
  if (resumeSessionId) payload.resumeSessionId = String(resumeSessionId);
  if (resumeFromSessionId) payload.resumeFromSessionId = String(resumeFromSessionId);
  if (reuseFromSessionId) payload.reuseFromSessionId = String(reuseFromSessionId);
  if (linkedContext && typeof linkedContext === 'object') payload.linkedContext = linkedContext;
  return payload;
}

export function buildMessagePayload(sessionId, text, mode, linkedContext, attachments) {
  const payload = {
    sessionId: String(sessionId || ''),
    text: String(text == null ? '' : text),
    mode: mode === 'steer' ? 'steer' : 'queue',
  };
  if (linkedContext && typeof linkedContext === 'object') payload.linkedContext = linkedContext;
  const ids = Array.isArray(attachments)
    ? attachments
      .map((item) => String(item && typeof item === 'object' ? (item.id || '') : (item || '')))
      .filter(Boolean)
    : [];
  if (ids.length) payload.attachments = ids;
  return payload;
}

/* b-1383：附件是否图片（后端 kind=image / image/* MIME / png|jpg|jpeg 扩展名任一命中）。
 * 仅图片附件可左键预览；非图片附件左键无动作。 */
export function isImageAttachment(entry) {
  if (!entry || typeof entry !== 'object') return false;
  if (String(entry.kind || '').toLowerCase() === 'image') return true;
  if (/^image\//i.test(String(entry.mime || ''))) return true;
  return /\.(png|jpe?g)$/i.test(String(entry.name || ''));
}

/** b-1380：规范化附件元数据（仅保留 id/name/size/mime/ext/kind，不含字节/base64）。 */
export function normalizeAttachmentMeta(raw) {
  if (!Array.isArray(raw)) return [];
  const out = [];
  raw.forEach((entry) => {
    if (!entry || typeof entry !== 'object') return;
    const id = String(entry.id || '');
    const name = String(entry.name || id || '');
    if (!id && !name) return;
    const size = Number(entry.size);
    out.push({
      id,
      name,
      size: Number.isFinite(size) ? size : 0,
      mime: String(entry.mime || ''),
      ext: String(entry.ext || ''),
      kind: String(entry.kind || ''),
    });
  });
  return out;
}

/* 审批决策：canonical 值为 allow / allow_always / deny / cancel（三 provider 客户端均接受）。
 * 后端事件 decisionOptions 可为各 provider 原生值（accept / acceptForSession / allowed-once /
 * rejected / cancelled 等），frontend 归一化为 canonical 后按后端给出的可选项渲染按钮。 */
export const APPROVAL_DECISION_LABELS = {
  allow: '允许',
  allow_always: '永久允许（本会话）',
  deny: '拒绝',
  cancel: '取消',
};

export const APPROVAL_DECISION_ORDER = ['allow', 'allow_always', 'deny', 'cancel'];

const APPROVAL_DECISION_ALIASES = {
  allow: 'allow',
  allow_once: 'allow',
  'allow-once': 'allow',
  'allowed-once': 'allow',
  accept: 'allow',
  allow_always: 'allow_always',
  'allow-always': 'allow_always',
  allow_session: 'allow_always',
  'allow-session': 'allow_always',
  acceptforsession: 'allow_always',
  deny: 'deny',
  decline: 'deny',
  reject: 'deny',
  rejected: 'deny',
  cancel: 'cancel',
  cancelled: 'cancel',
  canceled: 'cancel',
};

/* 后端事件未携带 decisionOptions 时的 provider 支持集回退 */
export const PROVIDER_APPROVAL_DECISIONS = {
  claude: ['allow', 'allow_always', 'deny', 'cancel'],
  codex: ['allow', 'allow_always', 'deny', 'cancel'],
  dsh: ['allow', 'deny', 'cancel'],
  hermes: ['allow', 'allow_always', 'deny'],
};

export function normalizeApprovalDecision(value) {
  const raw = String(value == null ? '' : value).trim().toLowerCase();
  return APPROVAL_DECISION_ALIASES[raw] || '';
}

/**
 * 把后端事件携带的 decisionOptions（原生或 canonical）归一化为可渲染按钮列表：
 * 仅返回后端支持且可识别的决策，按 canonical 顺序排列；缺省时按 provider 支持集回退。
 */
export function approvalDecisionOptions(decisionOptions, provider) {
  const mapped = Array.isArray(decisionOptions)
    ? decisionOptions.map(normalizeApprovalDecision).filter(Boolean)
    : [];
  const fallback = PROVIDER_APPROVAL_DECISIONS[String(provider || '')] || APPROVAL_DECISION_ORDER;
  const allowed = new Set(mapped.length ? mapped : fallback);
  return APPROVAL_DECISION_ORDER
    .filter((decision) => allowed.has(decision))
    .map((decision) => ({ decision, label: APPROVAL_DECISION_LABELS[decision] }));
}

export function buildApprovalReply(sessionId, interactionId, decision, message, options = {}) {
  const opts = options && typeof options === 'object' ? options : {};
  const plan = Boolean(opts.plan);
  const normalized = normalizeApprovalDecision(decision);
  let chosen = APPROVAL_DECISION_ORDER.includes(normalized) ? normalized : 'deny';
  if (plan && chosen === 'allow_always') chosen = 'allow';
  const payload = {
    sessionId: String(sessionId || ''),
    interactionId: String(interactionId || ''),
    decision: chosen,
  };
  if ((chosen === 'deny' || chosen === 'cancel') && message) payload.message = String(message);
  const feedback = opts.feedback != null ? String(opts.feedback) : '';
  if (feedback) payload.feedback = feedback;
  return payload;
}

/* 计划审批决策集：仅 allow / deny / cancel（无 allow_always），按顺序过滤。 */
export const PLAN_DECISION_ORDER = ['allow', 'deny', 'cancel'];

export function planDecisionOptions(decisionOptions) {
  const mapped = Array.isArray(decisionOptions)
    ? decisionOptions.map(normalizeApprovalDecision).filter(Boolean)
    : [];
  const allowed = new Set((mapped.length ? mapped : PLAN_DECISION_ORDER)
    .filter((decision) => PLAN_DECISION_ORDER.includes(decision)));
  return PLAN_DECISION_ORDER
    .filter((decision) => allowed.has(decision))
    .map((decision) => ({ decision, label: APPROVAL_DECISION_LABELS[decision] }));
}

export function questionKey(question, index) {
  if (question && question.id) return String(question.id);
  if (question && question.question) return String(question.question);
  return `q${index}`;
}

/**
 * 把问答表单值整理为 answers 对象。
 * values: { [index]: { selected: string[], custom: string } }
 * 单选 → 字符串（自定义文本优先）；多选 → 默认字符串数组；
 * b-1401 E：Claude 对齐 dashboard 契约，多选按 ", " 连接为字符串（自定义追加在最后），
 * Codex/dsh 等仍保持数组形态。
 * Claude 原样写入 updatedInput.answers；Codex 接受 {qid: "A"|["A","B"]}；
 * dsh 按选项标签匹配 selected，其余作为 custom。
 */
export function buildQuestionAnswers(questions, values, provider = '') {
  const answers = {};
  const isClaude = String(provider || '') === 'claude';
  (Array.isArray(questions) ? questions : []).forEach((question, index) => {
    const raw = values && values[index] ? values[index] : {};
    const selectedRaw = raw.selected;
    const selected = Array.isArray(selectedRaw)
      ? selectedRaw.map((item) => String(item)).filter((item) => item !== '')
      : (selectedRaw ? [String(selectedRaw)] : []);
    const custom = String(raw.custom == null ? '' : raw.custom).trim();
    const key = questionKey(question, index);
    if (question && question.multiSelect) {
      if (isClaude) {
        const parts = custom ? [...selected, custom] : selected.slice();
        answers[key] = parts.join(', ');
      } else {
        answers[key] = custom ? [...selected, custom] : selected;
      }
    } else {
      answers[key] = custom || (selected[0] || '');
    }
  });
  return answers;
}

/* ---------------- 生命周期判定（纯函数，供离线测试） ---------------- */

/* b-1362：离开页签/窗口隐藏不再停止会话，只做前端 detach（关闭活动 SSE / 清 UI 定时器，后台保活）。 */
export function lifecycleAction({ panelActive, hasSession }) {
  if (!hasSession) return 'none';
  if (!panelActive) return 'detach';
  return 'none';
}

export function providerSwitchNeedsStop(prevProvider, nextProvider, hasSession) {
  return Boolean(hasSession) && String(prevProvider) !== String(nextProvider);
}

/* ---------------- 设置面板表单 → 后端补丁 ---------------- */

export function validateCliPathText(text) {
  const value = String(text == null ? '' : text).trim();
  if (!value) return '';
  if (/["'`<>|\x00\r\n]/.test(value)) return 'CLI 路径含非法字符';
  if (!/^(?:\/|\\\\|[A-Za-z]:[\\/]|~[\\/])/.test(value)) {
    return 'CLI 路径必须是绝对路径（留空 = 自动检测）';
  }
  return '';
}

function cleanStrMap(value, { limit = 200 } = {}) {
  const out = {};
  if (!value || typeof value !== 'object' || Array.isArray(value)) return out;
  Object.keys(value).slice(0, limit).forEach((key) => {
    const k = String(key).trim();
    const v = String(value[key] == null ? '' : value[key]).trim();
    if (k && v) out[k] = v;
  });
  return out;
}

function cleanVisibleModels(list) {
  const out = [];
  (Array.isArray(list) ? list : []).forEach((item) => {
    const id = String(item == null ? '' : item).trim();
    if (id && !out.includes(id)) out.push(id);
  });
  return out;
}

/** 模型管理即时保存补丁：仅包含 visibleModels / modelAliases / defaultModel / models（旧自定义列表）。 */
export function buildModelSettingsPatch(provider, raw) {
  if (!PROVIDERS.includes(provider)) return { error: `未知 provider：${provider}` };
  const input = raw && typeof raw === 'object' ? raw : {};
  const modelsParsed = parseModelsText(input.modelsText || '');
  if (modelsParsed.errors.length) return { error: modelsParsed.errors.join('；') };
  let aliases;
  if (input.modelAliases && typeof input.modelAliases === 'object') {
    aliases = cleanStrMap(input.modelAliases);
  } else {
    const aliasesParsed = parseAliasesText(input.aliasesText || '');
    if (aliasesParsed.errors.length) return { error: aliasesParsed.errors.join('；') };
    aliases = cleanStrMap(aliasesParsed.aliases);
  }
  return {
    patch: {
      models: modelsParsed.models,
      visibleModels: cleanVisibleModels(input.visibleModels),
      modelAliases: aliases,
      defaultModel: String(input.defaultModel == null ? '' : input.defaultModel).trim(),
    },
  };
}

export function buildProviderSettingsPatch(provider, raw) {
  if (!PROVIDERS.includes(provider)) return { error: `未知 provider：${provider}` };
  const input = raw && typeof raw === 'object' ? raw : {};
  const cliPath = String(input.cliPath == null ? '' : input.cliPath).trim();
  const cliError = validateCliPathText(cliPath);
  if (cliError) return { error: cliError };
  const installationMethod = String(input.installationMethod || 'native-windows');
  if (installationMethod !== 'native-windows') {
    return { error: 'Installation method 仅支持 Native Windows（暂不支持 WSL）' };
  }
  const modelsParsed = parseModelsText(input.modelsText || '');
  if (modelsParsed.errors.length) return { error: modelsParsed.errors.join('；') };
  let aliases;
  if (input.modelAliases && typeof input.modelAliases === 'object') {
    aliases = cleanStrMap(input.modelAliases);
  } else {
    const aliasesParsed = parseAliasesText(input.aliasesText || '');
    if (aliasesParsed.errors.length) return { error: aliasesParsed.errors.join('；') };
    aliases = cleanStrMap(aliasesParsed.aliases);
  }
  const envParsed = parseEnvText(input.envText || '', provider);
  if (envParsed.errors.length) return { error: envParsed.errors.join('；') };
  const patch = {
    enabled: Boolean(input.enabled),
    installationMethod,
    cliPath,
    models: modelsParsed.models,
    visibleModels: cleanVisibleModels(input.visibleModels),
    modelAliases: aliases,
    defaultModel: String(input.defaultModel == null ? '' : input.defaultModel).trim(),
    permissionMode: String(input.permissionMode || defaultPermissionFor(provider)),
    env: envParsed.env,
  };
  if (provider === 'dsh') {
    const effortMap = cleanStrMap(
      input.preferredReasoningByModel && typeof input.preferredReasoningByModel === 'object'
        ? input.preferredReasoningByModel
        : input.effortByModel,
    );
    patch.preferredReasoningByModel = effortMap;
    let codeMode;
    if (typeof input.codeMode === 'boolean') codeMode = input.codeMode;
    else if (input.codeMode === 'both') codeMode = true;
    else if (input.codeMode === 'native') codeMode = false;
    else codeMode = Boolean(input.codeMode);
    patch.codeMode = codeMode;
    let presetText;
    if (typeof input.presetPlugins === 'string') presetText = input.presetPlugins;
    else if (Array.isArray(input.presetPlugins)) presetText = formatPresetPluginsYaml(input.presetPlugins);
    else presetText = String(input.presetPluginsText == null ? '' : input.presetPluginsText);
    const presetParsed = parsePresetPluginsYaml(presetText);
    if (presetParsed.errors.length) return { error: presetParsed.errors.join('；') };
    patch.presetPlugins = presetText.trim();
  } else if (provider !== 'hermes') {
    /* Hermes 不暴露 effort 选项（不发送 effortByModel） */
    const effortMap = cleanStrMap(input.effortByModel);
    patch.effortByModel = effortMap;
  }
  if (provider === 'claude') {
    patch.promptSuggestions = Boolean(input.promptSuggestions);
    const styleRaw = input.outputStyle == null ? '' : String(input.outputStyle).trim();
    patch.outputStyle = styleRaw || null;
    patch.loadUserSettings = input.loadUserSettings !== false;
    patch.enableChrome = Boolean(input.enableChrome);
  }
  if (provider === 'codex') {
    const safeMode = String(input.safeMode || 'workspace-write');
    if (!CODEX_SAFE_MODES.some((item) => item.value === safeMode)) {
      return { error: `safeMode 只允许 ${CODEX_SAFE_MODES.map((item) => item.value).join(' / ')}` };
    }
    const responseStyle = String(input.responseStyle || 'pragmatic');
    if (!CODEX_RESPONSE_STYLES.includes(responseStyle)) {
      return { error: `responseStyle 只允许 ${CODEX_RESPONSE_STYLES.join(' / ')}` };
    }
    const responseVerbosity = String(input.responseVerbosity || 'default');
    if (!CODEX_RESPONSE_VERBOSITIES.includes(responseVerbosity)) {
      return { error: `responseVerbosity 只允许 ${CODEX_RESPONSE_VERBOSITIES.join(' / ')}` };
    }
    const reasoningSummary = String(input.reasoningSummary || 'detailed');
    if (!CODEX_REASONING_SUMMARIES.includes(reasoningSummary)) {
      return { error: `reasoningSummary 只允许 ${CODEX_REASONING_SUMMARIES.join(' / ')}` };
    }
    patch.safeMode = safeMode;
    patch.enableUltraEffort = Boolean(input.enableUltraEffort);
    patch.responseStyle = responseStyle;
    patch.responseVerbosity = responseVerbosity;
    patch.reasoningSummary = reasoningSummary;
  }
  return { patch };
}

export function buildGeneralSettingsPatch(raw) {
  const input = raw && typeof raw === 'object' ? raw : {};
  const defaultProvider = String(input.defaultProvider || 'claude');
  if (!PROVIDERS.includes(defaultProvider)) {
    return { error: `defaultProvider 只允许 ${PROVIDERS.join(' / ')}` };
  }
  const sourceMode = String(input.sourceMode || 'auto');
  if (!['auto', 'official', 'mirror', 'custom'].includes(sourceMode)) {
    return { error: 'sourceMode 只允许 auto / official / mirror / custom' };
  }
  const proxyUrl = String(input.proxyUrl == null ? '' : input.proxyUrl).trim();
  if (proxyUrl && !/^https?:\/\/[^\s/]+/i.test(proxyUrl)) {
    return { error: 'proxyUrl 只支持 http / https 代理地址' };
  }
  const patch = {
    ui: { defaultProvider },
    install: {
      sourceMode,
      proxyUrl,
      allowAdmin: Boolean(input.allowAdmin),
    },
  };
  if (input.systemPrompt !== undefined) {
    patch.systemPrompt = String(input.systemPrompt == null ? '' : input.systemPrompt);
  }
  if (input.sharedEnvironmentVariables !== undefined) {
    const sharedText = String(input.sharedEnvironmentVariables);

    const parsed = parseSharedEnvText(sharedText);
    if (parsed.errors.length) return { error: parsed.errors.join('；') };
    patch.sharedEnvironmentVariables = sharedText;
  }
  if (input.maxBackgroundSessions !== undefined && input.maxBackgroundSessions !== null
    && String(input.maxBackgroundSessions).trim() !== '') {
    const rawText = String(input.maxBackgroundSessions).trim();
    if (!/^\d+$/.test(rawText)) return { error: '后台保活上限必须是 0..8 的整数' };
    const maxBg = Number(rawText);
    if (!Number.isInteger(maxBg) || maxBg < 0 || maxBg > 8) {
      return { error: '后台保活上限必须是 0..8 的整数' };
    }
    patch.session = { maxBackgroundSessions: maxBg };
  }
  return { patch };
}

/* ---------------- env 片段校验（新增/编辑/删除/插入/保存当前 env） ---------------- */

export function buildSnippetPatch(snippets) {
  if (!Array.isArray(snippets)) return { error: 'envSnippets 必须是数组' };
  const out = [];
  for (let i = 0; i < snippets.length; i += 1) {
    const s = snippets[i] && typeof snippets[i] === 'object' ? snippets[i] : {};
    const name = String(s.name || '').trim();
    if (!name) return { error: `片段 ${i + 1} 缺少名称` };
    if (name.length > 128) return { error: '片段名称超过 128 字符' };
    const scope = ENV_SNIPPET_SCOPES.includes(s.scope) ? s.scope : 'shared';
    const envVars = String(s.envVars == null ? '' : s.envVars);
    const parsed = scope === 'shared' ? parseSharedEnvText(envVars) : parseEnvText(envVars, scope);
    if (parsed.errors.length) {
      return { error: `片段「${name}」环境变量非法：${parsed.errors.join('；')}` };
    }
    const row = {
      name,
      description: String(s.description == null ? '' : s.description).trim(),
      envVars,
      scope,
    };
    if (s.id) row.id = String(s.id);
    out.push(row);
  }
  return { patch: { envSnippets: out } };
}

export function makeSnippetId() {
  const stamp = Date.now().toString(36);
  const rand = Math.floor(Math.random() * 0xffffff).toString(36);
  return `snippet-${stamp}-${rand}`;
}
