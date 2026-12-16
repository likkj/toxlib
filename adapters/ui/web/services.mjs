/* 前端服务注册表 + 内置 JS provider（b-1092 · 插件化批次 3）。
 *
 * 正式服务扩展点的前端镜像：插件与内置模块经同一 getService(key) 读取能力，
 * 不再各自硬编码 HTTP endpoint / 字段路径。
 *
 * 注册语义（明确等效规则，与后端 registry_sources 同思路，前端显式覆盖）：
 *   - 新 key → 生效；
 *   - 同来源重复 + replace=false → 抛错（来源后缀带插件 id）；
 *   - 同来源重复 + replace=true → 覆盖；
 *   - 跨来源重复（如插件提供同 key 内置服务）+ replace=true → 覆盖；
 *   - 跨来源重复 + replace=false → 抛错（需显式 replace: true）；
 *   - 返回句柄 { key, source, builtin, dispose(), unregister() }：dispose 还原被
 *     覆盖的实现 / 移除新键（只作作者清理与测试隔离，不承诺插件热卸载）。
 *
 * 首批内置服务与契约（api_version '1.0'）：
 *   - design.read     ：getDesign(expId, { path }) → 设计快照（含 detail 兼容字段）
 *   - reagent.library ：list / get / snapshot / snapshotFromItem / diff
 *   - compound.library：list / get
 *   - record.query    ：list / get
 * 后端对应契约见 core/design/services.py（snake_case 方法名，语义镜像）。
 *
 * 传输层由 configureServiceTransport({ api, withQuery, state }) 注入（app.js 末尾调用）；
 * 测试可注入假传输验证形状。内置 provider 只调用既有 HTTP 端点，不改服务端传输。
 */
import { currentFrontendSource, sourceSuffix, sourceSuffixFor } from './frontend_source.mjs';

export const SERVICE_API_VERSION = '1.0';

export const SERVICE_KEYS = Object.freeze({
  DESIGN_READ: 'design.read',
  REAGENT_LIBRARY: 'reagent.library',
  COMPOUND_LIBRARY: 'compound.library',
  RECORD_QUERY: 'record.query',
});

/** 已知服务键 → 必需方法（前端 camelCase 契约）。 */
export const CONTRACT_METHODS = Object.freeze({
  'design.read': ['getDesign'],
  'reagent.library': ['list', 'get', 'snapshot', 'snapshotFromItem', 'diff'],
  'compound.library': ['list', 'get'],
  'record.query': ['list', 'get'],
});

const KEY_RE = /^[a-z][a-z0-9_.-]*$/;
const VERSION_RE = /^[0-9]+(?:\.[0-9]+)*$/;

const services = new Map(); // key -> { key, service, source }
const transport = { api: null, withQuery: null, state: null };

function parseVersion(value, label) {
  const text = String(value == null ? '' : value).trim();
  if (!VERSION_RE.test(text)) {
    throw new Error(`${label} 必须是点分隔数字版本（如 1.0 / 1.2.3）：${value}`);
  }
  const parts = text.split('.').map((part) => Number(part));
  while (parts.length < 3) parts.push(0);
  return parts;
}

function compareVersion(actual, required) {
  const limit = Math.max(actual.length, required.length);
  for (let index = 0; index < limit; index += 1) {
    const left = actual[index] || 0;
    const right = required[index] || 0;
    if (left !== right) return left < right ? -1 : 1;
  }
  return 0;
}

function validateService(service) {
  if (!service || typeof service !== 'object') {
    throw new Error('服务对象必须是对象（含 key / api_version / 方法）');
  }
  const key = service.key;
  if (typeof key !== 'string' || !KEY_RE.test(key)) {
    throw new Error(`服务 key 必须是非空小写标识（字母开头，a-z / 0-9 / _ / . / -）：${key}`);
  }
  const apiVersion = service.api_version;
  if (typeof apiVersion !== 'string' || !VERSION_RE.test(apiVersion.trim())) {
    throw new Error(`服务 ${key} 必须有 api_version（点分隔数字版本，如 1.0）：${apiVersion}`);
  }
  const required = CONTRACT_METHODS[key];
  if (required) {
    const missing = required.filter((name) => typeof service[name] !== 'function');
    if (missing.length) {
      throw new Error(`服务 ${key} 不符合契约，缺少方法：${missing.join(', ')}`);
    }
  }
  return key;
}

/** 注入前端传输（app.js 末尾 / 测试）。不会覆盖已注入以外的缺失字段。 */
export function configureServiceTransport(parts = {}) {
  if (typeof parts.api === 'function') transport.api = parts.api;
  if (typeof parts.withQuery === 'function') transport.withQuery = parts.withQuery;
  if (parts.state && typeof parts.state === 'object') transport.state = parts.state;
}

function requireTransport() {
  if (
    typeof transport.api !== 'function'
    || typeof transport.withQuery !== 'function'
    || !transport.state
  ) {
    throw new Error('服务传输尚未配置：需先调用 configureServiceTransport({ api, withQuery, state })');
  }
  return transport;
}

/**
 * 注册服务提供者；返回 { key, source, builtin, dispose(), unregister() }。
 */
export function registerService(service, options = {}) {
  const key = validateService(service);
  const replace = Boolean(options && options.replace);
  const explicitSource = options && typeof options.source === 'string' && options.source
    ? options.source
    : '';
  const source = options && options.builtin
    ? 'builtin'
    : (explicitSource || currentFrontendSource() || 'builtin');
  const suffix = explicitSource ? sourceSuffixFor(source) : sourceSuffix();
  const existing = services.get(key) || null;
  if (existing) {
    const sameSource = existing.source === source;
    if (!replace) {
      if (sameSource) {
        throw new Error(`服务 ${key} 已注册，不能重复注册${suffix}`);
      }
      throw new Error(
        `服务 ${key} 已由来源 ${existing.source} 注册；跨来源覆盖需显式 replace: true${suffix}`,
      );
    }
  }
  const entry = { key, service, source };
  services.set(key, entry);
  let active = true;
  const dispose = () => {
    if (!active) return false;
    active = false;
    if (services.get(key) === entry) {
      if (existing) services.set(key, existing);
      else services.delete(key);
    }
    return true;
  };
  dispose.dispose = dispose;
  dispose.unregister = dispose;
  return {
    key,
    source,
    builtin: source === 'builtin',
    dispose,
    unregister: dispose,
  };
}

/** 按 key 取当前生效服务；未注册 / 版本不足抛带 code 的 Error。 */
export function getService(key, options = {}) {
  const name = String(key == null ? '' : key);
  const entry = services.get(name);
  if (!entry) {
    const error = new Error(
      `未注册的服务 ${name}；已注册：${registeredServices().join(', ') || '（无）'}`,
    );
    error.code = 'E_SERVICE_UNAVAILABLE';
    error.key = name;
    throw error;
  }
  if (options && options.versionMin != null) {
    const required = parseVersion(options.versionMin, 'versionMin');
    const actual = parseVersion(entry.service.api_version, 'api_version');
    if (compareVersion(actual, required) < 0) {
      const error = new Error(
        `服务 ${name} 版本 ${entry.service.api_version} 低于要求的 ${options.versionMin}`,
      );
      error.code = 'E_SERVICE_VERSION_MISMATCH';
      error.key = name;
      throw error;
    }
  }
  return entry.service;
}

export function hasService(key) {
  return services.has(String(key == null ? '' : key));
}

export function registeredServices() {
  return [...services.keys()].sort();
}

export function serviceInfo(key) {
  const name = String(key == null ? '' : key);
  const entry = services.get(name);
  if (!entry) return null;
  return {
    key: name,
    api_version: String(entry.service.api_version),
    source: entry.source,
    builtin: entry.source === 'builtin',
  };
}

export function listServices() {
  return registeredServices().map((key) => serviceInfo(key));
}

/* ---------------- 纯函数：引用快照 / 差异（与后端同口径） ---------------- */
const REF_DIFF_FIELDS = ['target_conc', 'target_unit', 'solvent', 'batch'];

function refValueText(value) {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'object') {
    return value.name === null || value.name === undefined ? '—' : String(value.name);
  }
  return String(value);
}

/* ---------------- 内置 provider ---------------- */
class BuiltinDesignReadService {
  constructor() {
    this.key = SERVICE_KEYS.DESIGN_READ;
    this.api_version = SERVICE_API_VERSION;
  }

  /**
   * 读实验设计快照。返回值保留 /api/experiment 的 detail 字段（goal / units / title /
   * plates / treatnum ...）以兼容旧消费方，并附加规范字段：
   * { api_version, exp_id, purpose, assays, groups, replicates, design }。
   */
  async getDesign(expId, options = {}) {
    const host = requireTransport();
    const exp = String(expId || (host.state && host.state.exp) || '').trim();
    if (!exp) throw new Error('design.read.getDesign 需要 expId');
    const path = (options && options.path) || (host.state && host.state.project) || '';
    const body = await host.api(host.withQuery('/api/experiment', { path, exp }));
    const detail = (body && body.data) || {};
    const design = detail.design && typeof detail.design === 'object' ? detail.design : null;
    const groups = design && Array.isArray(design.groups) ? design.groups : [];
    const replicates = design && design.replicates && typeof design.replicates === 'object'
      ? design.replicates
      : { biological: null, technical: null };
    return {
      ...detail,
      api_version: this.api_version,
      exp_id: detail.exp_id || exp,
      purpose: detail.purpose || detail.type || null,
      assays: Array.isArray(detail.assays) ? detail.assays : [],
      groups,
      replicates,
      design,
    };
  }
}

class BuiltinReagentLibraryService {
  constructor() {
    this.key = SERVICE_KEYS.REAGENT_LIBRARY;
    this.api_version = SERVICE_API_VERSION;
  }

  async list(options = {}) {
    const host = requireTransport();
    const path = (options && options.path) || (host.state && host.state.project) || '';
    const q = options && options.q != null ? options.q : '';
    const body = await host.api(host.withQuery('/api/reagents', { path, q }));
    return Array.isArray(body && body.data) ? body.data : [];
  }

  async get(id, options = {}) {
    const target = String(id == null ? '' : id);
    if (!target) return null;
    const rows = await this.list(options);
    return rows.find((row) => row && String(row.id) === target) || null;
  }

  snapshotFromItem(item) {
    if (!item) return null;
    const solvent = item.solvent;
    let solventSnapshot;
    if (solvent && typeof solvent === 'object') {
      solventSnapshot = { name: solvent.name === undefined ? null : solvent.name };
      if (solvent.concentration !== undefined) {
        solventSnapshot.concentration = solvent.concentration;
      }
      if (solvent.unit !== undefined) solventSnapshot.unit = solvent.unit;
    } else {
      solventSnapshot = solvent === undefined ? null : solvent;
    }
    return {
      id: item.id,
      name: item.name || item.id,
      target_conc: item.target_conc === undefined ? null : item.target_conc,
      target_unit: item.target_unit === undefined ? null : item.target_unit,
      solvent: solventSnapshot,
      batch: item.batch === undefined ? null : item.batch,
    };
  }

  async snapshot(idOrItem, options = {}) {
    if (typeof idOrItem === 'string') {
      const row = await this.get(idOrItem, options);
      return this.snapshotFromItem(row);
    }
    return this.snapshotFromItem(idOrItem);
  }

  diff(snapshot, current) {
    if (!snapshot || !current) return [];
    const rows = [];
    REF_DIFF_FIELDS.forEach((field) => {
      const before = refValueText(snapshot[field]);
      const after = refValueText(current[field]);
      if (before !== after) rows.push({ field, before, after });
    });
    return rows;
  }
}

class BuiltinCompoundLibraryService {
  constructor() {
    this.key = SERVICE_KEYS.COMPOUND_LIBRARY;
    this.api_version = SERVICE_API_VERSION;
  }

  async list(options = {}) {
    const host = requireTransport();
    const path = (options && options.path) || (host.state && host.state.project) || '';
    const q = options && options.q != null ? options.q : '';
    const params = { path, q };
    if (options && options.includeArchived) params.include_archived = '1';
    const body = await host.api(host.withQuery('/api/entities', params));
    return Array.isArray(body && body.data) ? body.data : [];
  }

  async get(id, options = {}) {
    const target = String(id == null ? '' : id);
    if (!target) return null;
    const rows = await this.list(options);
    return rows.find((row) => row && String(row.id) === target) || null;
  }
}

class BuiltinRecordQueryService {
  constructor() {
    this.key = SERVICE_KEYS.RECORD_QUERY;
    this.api_version = SERVICE_API_VERSION;
  }

  async list(options = {}) {
    const host = requireTransport();
    const path = (options && options.path) || (host.state && host.state.project) || '';
    const params = {
      path,
      exp: options && options.exp,
      kind: options && options.kind,
      since: options && options.since,
      until: options && options.until,
      q: options && options.q,
      history: options && options.history,
    };
    const body = await host.api(host.withQuery('/api/records', params));
    return Array.isArray(body && body.data) ? body.data : [];
  }

  async get(recordId, options = {}) {
    const host = requireTransport();
    const target = String(recordId == null ? '' : recordId).trim();
    if (!target) return null;
    const path = (options && options.path) || (host.state && host.state.project) || '';
    const params = { path, record_id: target };
    if (options && options.preview != null) params.preview = options.preview;
    const body = await host.api(host.withQuery('/api/record', params));
    return body && body.data ? body.data : null;
  }
}

function registerBuiltins() {
  const builtins = [
    new BuiltinDesignReadService(),
    new BuiltinReagentLibraryService(),
    new BuiltinCompoundLibraryService(),
    new BuiltinRecordQueryService(),
  ];
  builtins.forEach((service) => registerService(service, { builtin: true }));
}

registerBuiltins();

/** 给插件上下文（slot / 视图 ctx.services）的冻结外观。 */
export const serviceContext = Object.freeze({
  get: getService,
  register: registerService,
  has: hasService,
  list: registeredServices,
});

/**
 * b-1092 attempt-2：按插件 id 绑定的服务上下文——运行期（render / 回调 / 异步段）
 * 调用 `register` 时来源始终记为该插件，不依赖模块级当前来源。未知插件 id 回落
 * 到内置 `serviceContext`。
 */
export function serviceContextFor(pluginId) {
  const id = typeof pluginId === 'string' && pluginId && pluginId !== 'builtin' && pluginId !== 'host'
    ? pluginId
    : '';
  if (!id) return serviceContext;
  return Object.freeze({
    get: getService,
    register: (service, options = {}) => registerService(service, {
      ...(options && typeof options === 'object' ? options : {}),
      source: (options && typeof options.source === 'string' && options.source) || id,
    }),
    has: hasService,
    list: registeredServices,
  });
}
