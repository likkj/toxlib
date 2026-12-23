/* agent-panel 安装 / 依赖 / 来源展示的纯函数（1.6.0 / b-1244）。
 *
 * 只做数据整形与文案生成（无 DOM / 无网络），供插件与离线测试共用。
 * 契约字段见 docs/agent-panel-1.6.0-api.md §1.2（InstallPlan / InstallJob）与 §3（来源）。
 */

import {
  CHECKSUM_LABELS,
  DSH_NODE_ENGINE_FALLBACK,
  DSH_PACKAGE,
  DSH_PIN_FALLBACK,
  INSTALL_ROW_TARGETS,
  INSTALL_TARGETS,
  SOURCE_TRUST_LABELS,
  UPGRADE_ORDER,
} from './shared.mjs';

export const ACTION_LABELS = { install: '安装', update: '更新', repair: '修复' };
export const PHASE_LABELS = {
  queued: '排队中',
  precheck: '预检中',
  downloading: '下载中',
  installing: '安装中',
  postverify: '复核中',
  done: '已完成',
  failed: '失败',
  cancelled: '已取消',
};
export const TERMINAL_PHASES = ['done', 'failed', 'cancelled'];
export const STEP_STATUS_LABELS = {
  pending: '等待',
  running: '进行中',
  done: '完成',
  failed: '失败',
  cancelled: '已取消',
};

const TARGET_LABELS = {};
INSTALL_ROW_TARGETS.forEach((item) => { TARGET_LABELS[item.id] = item.label; });

export function targetLabel(target) {
  return TARGET_LABELS[target] || String(target || '');
}

/** 秒级时间戳（< 1e12）归一化为毫秒；后端 installers.py 的 createdAt/expiresAt 为 Unix 秒。 */
export function normalizeTimestampMs(value) {
  const n = Number(value) || 0;
  if (!(n > 0)) return 0;
  return n < 1e12 ? Math.round(n * 1000) : n;
}

/** 计划 expiresAt 归一化为毫秒（兼容秒 / 毫秒两种后端形状）。 */
export function normalizeExpiresAtMs(plan) {
  if (plan && typeof plan === 'object') return normalizeTimestampMs(plan.expiresAt);
  return normalizeTimestampMs(plan);
}

/** 计划 TTL 秒数：优先后端可选 ttlSeconds，其次由 createdAt/expiresAt 推导，缺省 900。 */
export function planTtlSeconds(plan) {
  const p = plan && typeof plan === 'object' ? plan : {};
  const explicit = Number(p.ttlSeconds);
  if (Number.isFinite(explicit) && explicit > 0) return Math.round(explicit);
  const exp = normalizeExpiresAtMs(p);
  const created = normalizeTimestampMs(p.createdAt);
  if (exp > 0 && created > 0 && exp > created) return Math.max(1, Math.round((exp - created) / 1000));
  return 900;
}

/** 剩余毫秒（已过期或未提供有效期返回 0）。 */
export function planRemainingMs(plan, nowMs) {
  const exp = normalizeExpiresAtMs(plan);
  if (!(exp > 0)) return 0;
  const now = nowMs == null ? Date.now() : Number(nowMs);
  return Math.max(0, exp - now);
}

/** 剩余时间格式化为 mm:ss。 */
export function formatDurationShort(ms) {
  const total = Math.max(0, Math.ceil((Number(ms) || 0) / 1000));
  const mins = Math.floor(total / 60);
  const secs = total % 60;
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

/**
 * 计划（或批量计划列表）有效期文案：{expired, remainingMs, expiresAt, ttlSeconds, text, label}。
 * 文案只在秒/毫秒归一化后计算，供确认弹窗倒计时与过期态共用。
 */
export function formatPlanValidity(plans, nowMs) {
  const list = (Array.isArray(plans) ? plans : [plans])
    .map((entry) => (entry && typeof entry === 'object' && entry.plan ? entry.plan : entry))
    .filter(Boolean);
  const now = nowMs == null ? Date.now() : Number(nowMs);
  if (!list.length) {
    return { expired: false, remainingMs: 0, expiresAt: 0, ttlSeconds: 0, expiredAt: now, text: '', label: '' };
  }
  const exps = list.map((plan) => normalizeExpiresAtMs(plan)).filter((n) => n > 0);
  const expiresAt = exps.length ? Math.min(...exps) : 0;
  const ttlSeconds = Math.max(...list.map((plan) => planTtlSeconds(plan)), 0);
  const expired = list.some((plan) => isPlanExpired(plan, now));
  const remainingMs = expired || !expiresAt ? 0 : Math.max(0, expiresAt - now);
  if (!expiresAt) {
    return {
      expired,
      remainingMs: 0,
      expiresAt: 0,
      ttlSeconds,
      expiredAt: now,
      text: '安装计划未提供有效期。',
      label: '无有效期',
    };
  }
  const until = new Date(expiresAt).toLocaleTimeString();
  const text = expired
    ? `安装计划已过期（TTL ${ttlSeconds}s）：原有效期至 ${until}，请重新生成计划。`
    : `计划有效期至 ${until}（剩余 ${formatDurationShort(remainingMs)}；TTL ${ttlSeconds}s），过期后需重新生成。`;
  return {
    expired,
    remainingMs,
    expiresAt,
    ttlSeconds,
    expiredAt: expiresAt,
    text,
    label: expired ? `已过期（TTL ${ttlSeconds}s）` : `剩余 ${formatDurationShort(remainingMs)}`,
  };
}

export function isTerminalPhase(phase) {
  return TERMINAL_PHASES.includes(String(phase || ''));
}

function cmdText(cmd) {
  if (Array.isArray(cmd)) return cmd.map((part) => String(part)).join(' ');
  return String(cmd == null ? '' : cmd);
}

const CHECKSUM_NOTE = 'Node 安装包：同源 SHASUMS256.txt 与内置 pin 交叉比对（SHASUMS 不可达回退 pin，不一致拒绝该来源）；npm 包：registry 元数据 dist.integrity 校验（已知版本与内置 pin 核对）。';

/** InstallPlan → 确认对话框所需的全部展示字段。 */
export function describePlan(plan) {
  const p = plan && typeof plan === 'object' ? plan : {};
  const platform = String(p.platform || '');
  const target = String(p.target || '');
  const action = String(p.action || 'install');
  const warnings = Array.isArray(p.warnings) ? p.warnings.map(String) : [];
  const steps = (Array.isArray(p.steps) ? p.steps : []).map((step) => {
    const s = step && typeof step === 'object' ? step : {};
    return {
      id: String(s.id || ''),
      type: String(s.type || ''),
      title: String(s.title || s.id || '步骤'),
      cmd: cmdText(s.cmd),
      shell: String(s.shell || 'direct'),
      requiresAdmin: Boolean(s.requires_admin),
      timeoutS: Number(s.timeout_s) || 0,
    };
  });
  const prechecks = (Array.isArray(p.prechecks) ? p.prechecks : []).map((item) => {
    const c = item && typeof item === 'object' ? item : {};
    return { id: String(c.id || ''), ok: Boolean(c.ok), detail: String(c.detail || '') };
  });
  const rollbackRaw = p.rollback && typeof p.rollback === 'object' ? p.rollback : {};
  const rollback = {
    strategy: String(rollbackRaw.strategy || ''),
    commands: (Array.isArray(rollbackRaw.commands) ? rollbackRaw.commands : []).map((item) => cmdText(item)),
    oldVersion: rollbackRaw.oldVersion == null ? null : String(rollbackRaw.oldVersion),
  };
  const manualRaw = p.manual && typeof p.manual === 'object' ? p.manual : {};
  const portableZip = manualRaw.portableZip && typeof manualRaw.portableZip === 'object' ? manualRaw.portableZip : null;
  const manual = {
    url: String(manualRaw.url || ''),
    commands: (Array.isArray(manualRaw.commands) ? manualRaw.commands : []).map((item) => cmdText(item)),
    wingetAlternative: String(manualRaw.wingetAlternative || ''),
    portableZip: portableZip ? JSON.stringify(portableZip) : '',
  };
  const requiresAdmin = Boolean(p.requires_admin) || steps.some((step) => step.requiresAdmin);
  const macConservative = platform === 'darwin'
    && warnings.some((text) => text.includes('保守模式') || text.includes('nvm default'));
  const macNote = macConservative
    ? 'macOS 采用 nvm 保守模式：只执行 nvm install，不会切换 default 版本、不改全局 PATH；需要默认生效请在终端手动执行 nvm alias default（本插件不代改）。'
    : '';
  const sourceOrder = (Array.isArray(p.source_order) ? p.source_order : []).map(String);
  const registries = (Array.isArray(p.registries) ? p.registries : []).map(String);
  const expectedPaths = (Array.isArray(p.expected_paths) ? p.expected_paths : []).map(String);
  return {
    planId: String(p.planId || ''),
    confirmToken: String(p.confirmToken || ''),
    target,
    targetLabel: targetLabel(target),
    action,
    actionLabel: ACTION_LABELS[action] || action,
    version: String(p.resolvedVersion || ''),
    packageSpec: String(p.packageSpec || ''),
    platform,
    arch: String(p.arch || ''),
    prechecks,
    steps,
    sourceOrder,
    registries,
    expectedPaths,
    rollback,
    warnings,
    requiresAdmin,
    permissionNote: requiresAdmin
      ? '需要管理员权限：Windows 将触发 UAC 提权（msiexec / 全局安装）；未获授权会失败并提示手动指引。'
      : '无需管理员权限（用户级目录 / 插件状态目录内操作）。',
    sideEffects: [
      ...(requiresAdmin ? ['可能修改系统级安装目录 / PATH（需 UAC）'] : []),
      '全局落点见上方「目标路径」；不会卸载或改写 Desktop / DSH NEXT（只读共存）。',
      ...warnings,
    ],
    macConservative,
    macNote,
    blocked: Boolean(p.blocked),
    blockedCode: String(p.blockedCode || ''),
    blockedMessage: String(p.blockedMessage || ''),
    manual,
    checksumNote: CHECKSUM_NOTE,
    expiresAt: normalizeExpiresAtMs(p),
    createdAt: normalizeTimestampMs(p.createdAt),
    ttlSeconds: planTtlSeconds(p),
  };
}

/** InstallJob → 进度区展示字段（含日志尾，最多 15 条）。 */
export function describeJob(job) {
  const j = job && typeof job === 'object' ? job : {};
  const phase = String(j.phase || 'queued');
  const steps = (Array.isArray(j.steps) ? j.steps : []).map((step) => {
    const s = step && typeof step === 'object' ? step : {};
    const status = String(s.status || 'pending');
    return {
      id: String(s.id || ''),
      title: String(s.title || s.id || ''),
      status,
      statusLabel: STEP_STATUS_LABELS[status] || status,
    };
  });
  const bytesDone = Number(j.bytesDone) || 0;
  const bytesTotal = Number(j.bytesTotal) || 0;
  const logs = (Array.isArray(j.logs) ? j.logs : []).map((entry) => {
    const l = entry && typeof entry === 'object' ? entry : { text: String(entry) };
    return {
      ts: Number(l.ts) || 0,
      level: String(l.level || 'info'),
      text: String(l.text || ''),
    };
  });
  return {
    id: String(j.id || ''),
    planId: String(j.planId || ''),
    target: String(j.target || ''),
    targetLabel: targetLabel(j.target),
    action: String(j.action || ''),
    phase,
    phaseLabel: PHASE_LABELS[phase] || phase,
    stepIndex: Number(j.stepIndex) || 0,
    steps,
    bytesDone,
    bytesTotal,
    percent: bytesTotal > 0 ? Math.max(0, Math.min(100, Math.round((bytesDone / bytesTotal) * 100))) : null,
    logs,
    logsTail: logs.slice(-15),
    exitCode: j.exitCode == null ? null : j.exitCode,
    errorCode: j.errorCode == null ? '' : String(j.errorCode),
    errorMessage: j.errorMessage == null ? '' : String(j.errorMessage),
    rollbackHint: j.rollbackHint == null ? '' : String(j.rollbackHint),
    resolvedVersion: String(j.resolvedVersion || ''),
    terminal: isTerminalPhase(phase),
  };
}

/** 错误码 → 用户可执行的手动指引。 */
export function errorGuidance(code, context) {
  const c = String(code || '');
  const plan = context && context.plan ? context.plan : null;
  const planManual = (plan && plan.manual && plan.manual.commands) || [];
  const planSteps = (plan && plan.steps ? plan.steps : []).map((step) => step.cmd).filter(Boolean);
  const fallbackCommands = planManual.length ? planManual : planSteps;
  const base = { title: '', lines: [], manualCommands: fallbackCommands };
  if (c === 'E_ELEVATION_REQUIRED') {
    return {
      title: '需要管理员权限（Windows UAC）',
      lines: [
        '安装被拒绝：需要提升权限（UAC）或提权被取消。',
        '请关闭本页后以管理员身份重新启动 toxlib，再重新生成安装计划并确认；',
        '或打开管理员 PowerShell / 终端，手动执行下列命令：',
      ],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_NODE_NOT_FOUND' || c === 'E_NODE_VERSION_UNSUPPORTED') {
    return {
      title: 'Node.js 不满足要求',
      lines: [
        `dsh ${DSH_PIN_FALLBACK} 需要 Node ${DSH_NODE_ENGINE_FALLBACK}（目标版本 24.22.3）。`,
        '请先在「安装与依赖」安装 / 更新 Node，再重新生成安装计划。',
      ],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_NPM_NOT_FOUND') {
    return {
      title: '未找到 npm',
      lines: ['请先安装 / 修复 Node（自带 npm），或安装独立 npm 包后再重试。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_NVM_NOT_FOUND') {
    return {
      title: '未找到 nvm（macOS 保守模式）',
      lines: [
        'macOS 保守模式需要 nvm。请先安装 nvm，再重新生成安装计划。',
        '手动步骤：nvm install 24.22.3（不切换 default；如需默认请在终端手动 nvm alias default）。',
      ],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_CONFIRM_INVALID' || c === 'E_PLAN_EXPIRED') {
    return {
      title: '安装计划已失效或确认令牌不匹配',
      lines: ['请关闭此提示并重新点击「生成安装计划」，在新的确认对话框中重新确认。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_INSTALL_BUSY') {
    return {
      title: '已有安装任务在运行',
      lines: ['请等待当前任务完成，或先点击「取消任务」后再试。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_CHECKSUM_MISMATCH' || c === 'E_CHECKSUM_REQUIRED' || c === 'E_CHECKSUM_UNKNOWN') {
    return {
      title: '下载校验失败',
      lines: [
        '安装包校验与内置 pin / registry integrity 不一致，已拒绝该来源并删除残留文件。',
        '请切换下载来源（手选官方或其它镜像）后重新生成计划。',
      ],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_DOWNLOAD_FAILED') {
    return {
      title: '下载失败',
      lines: ['所有来源均下载失败。请检查网络 / 代理（在「通用」填写 proxyUrl），或手选其它来源后重试。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_UNSUPPORTED_PLATFORM') {
    return {
      title: '当前平台不受支持',
      lines: ['仅支持 Windows（win32）与 macOS（darwin）。请按手动指引安装。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_COMMAND_TIMEOUT') {
    return {
      title: '安装命令超时',
      lines: ['命令超时后被终止。请检查网络 / 权限后重试，或按手动指引操作。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_VERIFY_FAILED') {
    return {
      title: '安装后复核失败',
      lines: ['安装完成但版本复核不通过。请点击「重新探测」查看当前版本，必要时修复或按手动指引操作。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_INSTALL_FAILED') {
    return {
      title: '安装失败',
      lines: ['命令执行失败。可查看日志尾部与回滚命令，或按手动指引操作。'],
      manualCommands: fallbackCommands,
    };
  }
  if (c === 'E_CANCELLED') {
    return {
      title: '安装已取消',
      lines: ['任务已被取消，失败 / 取消不会残留下载临时文件。'],
      manualCommands: fallbackCommands,
    };
  }
  return {
    ...base,
    title: c ? `安装失败（${c}）` : '安装失败',
    lines: ['请查看日志尾部与回滚命令；必要时按手动指引操作。'],
  };
}

/** 依赖状态行：Node/npm/三 CLI 与版本要求。 */
export function describeRequirements(env) {
  const e = env && typeof env === 'object' ? env : {};
  const node = e.node && typeof e.node === 'object' ? e.node : {};
  const npm = e.npm && typeof e.npm === 'object' ? e.npm : {};
  const clis = Array.isArray(e.clis) ? e.clis : [];
  const cliOf = (id) => clis.find((item) => item && item.id === id) || {};
  const engine = String(node.engine_required || DSH_NODE_ENGINE_FALLBACK);
  const dshPin = String(e.dshPinnedVersion || DSH_PIN_FALLBACK);
  const rows = [
    {
      id: 'node',
      label: 'Node.js',
      found: Boolean(node.found),
      version: String(node.version || ''),
      path: String(node.path || ''),
      requirement: `dsh 需要 Node ${engine}（目标 24.22.3）；当前${node.satisfies_dsh ? '满足' : '不满足'}`,
      ok: Boolean(node.found && node.satisfies_dsh),
    },
    {
      id: 'npm',
      label: 'npm',
      found: Boolean(npm.found),
      version: String(npm.version || ''),
      path: String(npm.path || ''),
      requirement: 'Claude / Codex 使用 npm 最新；dsh 固定 npm 包 @deepseek-ai/dsh@' + dshPin,
      ok: Boolean(npm.found),
    },
  ];
  const cliRows = [
    ['claude', 'Claude Code', '@anthropic-ai/claude-code（npm 最新）', false],
    ['codex', 'Codex', '@openai/codex（npm 最新）', false],
    ['dsh', 'dsh', `${DSH_PACKAGE}@${dshPin}（固定版本，且需 Node ${engine}）`, true],
    ['hermes', 'Hermes', '无 npm 包：未安装时官网下载入口；已安装时 hermes update --yes 升级（更新检查未联网）', false],
  ];
  cliRows.forEach(([id, label, requirement, pinned]) => {
    const item = cliOf(id);
    const found = Boolean(item.found);
    rows.push({
      id,
      label,
      found,
      version: String(item.version || ''),
      path: String(item.path || ''),
      requirement,
      ok: pinned ? Boolean(found && item.pinned_ok) : found,
      pinned: pinned ? Boolean(item.pinned_ok) : undefined,
    });
  });
  return rows;
}

/** GET sources 响应 → 来源候选展示行（顺序即后端 auto / 手选排序）。 */
export function describeSources(target, data) {
  const d = data && typeof data === 'object' ? data : {};
  const candidates = (Array.isArray(d.candidates) ? d.candidates : []).map((item, index) => {
    const c = item && typeof item === 'object' ? item : {};
    const trust = String(c.trust || (c.is_official ? 'official' : 'mirror'));
    const checksum = String(c.checksum || '');
    return {
      sourceId: String(c.sourceId || ''),
      label: String(c.label || c.sourceId || ''),
      official: Boolean(c.is_official),
      trust,
      trustLabel: SOURCE_TRUST_LABELS[trust] || trust,
      baseUrl: String(c.base_url || ''),
      reachable: c.reachable === true ? true : (c.reachable === false ? false : null),
      reachableLabel: c.reachable === true ? '可达' : (c.reachable === false ? '不可达' : '未探测'),
      latencyMs: c.latency_ms == null ? null : Number(c.latency_ms),
      probeError: String(c.probe_error || ''),
      checksum,
      checksumLabel: CHECKSUM_LABELS[checksum] || checksum || '未知校验方式',
      order: Number.isFinite(Number(c.order)) ? Number(c.order) : index,
    };
  });
  return {
    target: String(d.target || target || ''),
    sourceMode: String(d.sourceMode || 'auto'),
    sourceId: String(d.sourceId || ''),
    proxyConfigured: Boolean(d.proxyConfigured),
    checkedAt: Number(d.checkedAt) || 0,
    candidates,
  };
}


/* ---------------- CC Switch 风格安装列表 / 检查更新 / 批量升级（b-1278） ---------------- */

export const SOURCE_LABELS = {
  configured: '自定义路径',
  path: 'PATH',
  install_dir: '安装目录',
  registry: '注册表',
  app_paths: 'App Paths',
  applications: 'Applications',
  npm: 'npm',
  npm_wrapper: 'npm 入口',
  local_bin: '~/.local/bin',
  local_claude: '~/.claude/local',
  vscode_extension: 'VSCode 扩展',
  system: '系统',
  cli: 'CLI',
  app: '应用',
  native: '系统',
  hermes_home: 'Hermes 安装目录',
};

/** 来源 token → 展示标签；not_found / 空返回空串（不把原始 token 当徽标显示）。 */
export function sourceLabelText(source) {
  const key = String(source == null ? '' : source).trim();
  if (!key || key === 'not_found') return '';
  return SOURCE_LABELS[key] || key;
}

const ROW_BY_ID = {};
INSTALL_ROW_TARGETS.forEach((item) => { ROW_BY_ID[item.id] = item; });

const PROVIDER_ROW_IDS = ['claude', 'codex', 'dsh', 'hermes'];

function _cliOf(env, id) {
  const clis = Array.isArray(env && env.clis) ? env.clis : [];
  return clis.find((item) => item && item.id === id) || {};
}

function _sourceLabel(target, env) {
  const e = env && typeof env === 'object' ? env : {};
  if (target === 'node') {
    const node = e.node || {};
    return sourceLabelText(node.install_kind || node.package_manager || (node.found ? 'system' : ''));
  }
  if (target === 'npm') {
    const npm = e.npm || {};
    return sourceLabelText(npm.source || (npm.found ? 'system' : ''));
  }
  if (target === 'ccSwitch') {
    const cc = e.ccSwitch || {};
    if (!cc.found) return '';
    return sourceLabelText(cc.source || 'app');
  }
  const cli = _cliOf(e, target);
  return sourceLabelText(cli.source || (cli.found ? 'cli' : ''));
}

function _versionText(found, version, missingLabel) {
  if (!found) return missingLabel;
  const text = String(version || '').trim();
  return text ? `v${text}` : '版本未知';
}

/** GET updates 响应 → 顶部展示字段（上次检查时间 / 缓存标记 / 逐目标结果）。 */
export function describeUpdates(data) {
  const d = data && typeof data === 'object' ? data : {};
  const checkedAt = Number(d.checkedAt) || 0;
  return {
    checkedAt,
    checkedAtText: checkedAt ? new Date(checkedAt).toLocaleString() : '尚未检查更新',
    cached: Boolean(d.cached),
    targets: d.targets && typeof d.targets === 'object' ? d.targets : {},
  };
}

/**
 * 组合 state.env + GET updates + settings，生成 CC Switch 风格分组行模型。
 * 6 个安装目标（node/npm/dsh/claude/codex/hermes）+ CC Switch 本体检测行；
 * 已安装 / 未检测到 分组；显示开关对 claude/codex/dsh/hermes 复用 providers.<p>.enabled
 * （b-1386 接入第四 provider hermes 后 hasDisplaySwitch=true）。
 * Hermes：未检测到 → 安装=官网入口（external，目标 id 'hermes'）；已安装 → 显示版本 + 升级
 * （plan update，执行 hermes update --yes）；更新可用性未联网检查（unknown），不声称可升级、
 * 不计入「全部升级」自动目标。
 */
export function installRowGroups(env, updates, settings) {
  const e = env && typeof env === 'object' ? env : {};
  const updDesc = describeUpdates(updates);
  const providers = (settings && settings.providers) || {};
  const node = e.node && typeof e.node === 'object' ? e.node : {};
  const npm = e.npm && typeof e.npm === 'object' ? e.npm : {};
  const cc = e.ccSwitch && typeof e.ccSwitch === 'object' ? e.ccSwitch : {};
  const rows = INSTALL_ROW_TARGETS.map((meta) => {
    const id = meta.id;
    const upd = updDesc.targets[id] || {};
    let found = false;
    let version = '';
    let path = '';
    let pinnedOk = null;
    let satisfiesDsh = null;
    let desktop = null;
    if (id === 'node') {
      found = Boolean(node.found);
      version = String(node.version || '');
      path = String(node.path || '');
      satisfiesDsh = Boolean(node.satisfies_dsh);
    } else if (id === 'npm') {
      found = Boolean(npm.found);
      version = String(npm.version || '');
      path = String(npm.path || npm.cli_js || '');
    } else if (id === 'ccSwitch') {
      found = Boolean(cc.found || upd.found);
      version = String(cc.version || upd.installedVersion || '');
      path = String(cc.path || upd.path || '');
    } else {
      const cli = _cliOf(e, id);
      found = Boolean(cli.found);
      version = String(cli.version || '');
      path = String(cli.path || '');
      if (id === 'hermes') {
        if (!found && upd.found) found = true;
        if (!version) version = String(upd.installedVersion || '');
        if (!path) path = String(upd.path || '');
      }
      if (id === 'dsh') {
        pinnedOk = Boolean(cli.pinned_ok);
        desktop = cli.desktop && typeof cli.desktop === 'object' ? cli.desktop : null;
      }
    }
    let latestVersion = upd.latestVersion == null ? '' : String(upd.latestVersion);
    if (!latestVersion) {
      if (id === 'node') latestVersion = String(e.nodeTargetVersion || '');
      else if (id === 'npm') latestVersion = String(e.npmStandaloneVersion || '');
      else if (id === 'dsh') latestVersion = String(e.dshPinnedVersion || DSH_PIN_FALLBACK);
    }
    const updateAvailable = Boolean(upd.updateAvailable);
    let needsUpgrade = false;
    if (id === 'node') needsUpgrade = found && (updateAvailable || satisfiesDsh === false);
    else if (id === 'npm') needsUpgrade = found && updateAvailable;
    else if (id === 'dsh') needsUpgrade = found && (updateAvailable || pinnedOk === false);
    else if (id === 'claude' || id === 'codex') needsUpgrade = found && updateAvailable;
    const isProvider = PROVIDER_ROW_IDS.includes(id);
    const providerEnabled = isProvider ? (providers[id] || {}).enabled !== false : null;
    let primaryAction = null;
    if (id === 'hermes') {
      primaryAction = found
        ? { kind: 'plan', action: 'update', label: '升级' }
        : { kind: 'external', target: 'hermes', action: 'open-external', label: '安装（打开官网）' };
    } else if (!found) {
      primaryAction = id === 'ccSwitch'
        ? { kind: 'external', target: 'ccSwitch', action: 'open-external', label: '安装（打开官网）' }
        : { kind: 'plan', action: 'install', label: '安装' };
    } else if (needsUpgrade) {
      primaryAction = { kind: 'plan', action: 'update', label: '升级' };
    }
    let moreActions;
    if (id === 'ccSwitch') {
      moreActions = [{ kind: 'external', target: 'ccSwitch', action: 'open-external', label: '打开官网（下载）' }];
    } else if (id === 'hermes') {
      moreActions = found
        ? [
          { kind: 'plan', action: 'update', label: '更新（hermes update --yes）' },
          { kind: 'external', target: 'hermes', action: 'open-external', label: '打开官网（下载）' },
        ]
        : [{ kind: 'external', target: 'hermes', action: 'open-external', label: '打开官网（下载）' }];
    } else {
      moreActions = [
        { kind: 'plan', action: 'repair', label: '修复重装' },
        { kind: 'plan', action: 'update', label: '更新' },
        { kind: 'plan', action: 'install', label: '重新安装' },
      ];
    }
    const notes = [];
    if (id === 'node' && found && satisfiesDsh === false) {
      notes.push(`不满足 dsh 引擎要求（需要 ${DSH_NODE_ENGINE_FALLBACK}）`);
    }
    if (id === 'dsh' && found && pinnedOk === false) {
      notes.push(`版本不符合固定 pin ${DSH_PIN_FALLBACK}`);
    }
    if (id === 'hermes') {
      notes.push('更新可用性未联网检查（未知）；已安装时可点「升级」生成 hermes update --yes 计划');
      if (!found) notes.push('插件不自动静默安装（Hermes-Setup.exe 静默参数未核），请通过官网入口下载');
    }
    if (isProvider && providerEnabled === false) notes.push('已在设置中停用（显示开关关闭）');
    const error = upd.error && typeof upd.error === 'object' ? upd.error : null;
    return {
      id,
      label: meta.label,
      detail: meta.detail,
      found,
      version,
      versionText: _versionText(found, version, id === 'ccSwitch' || id === 'hermes' ? '未检测到' : '未安装'),
      path,
      sourceLabel: _sourceLabel(id, e),
      latestVersion,
      updateAvailable,
      needsUpgrade,
      updateHint: found && updateAvailable && latestVersion ? `有新版本 ${latestVersion}` : '',
      pinnedOk,
      satisfiesDsh,
      desktopPath: desktop && desktop.found ? String(desktop.path || '') : '',
      desktopVersion: desktop && desktop.found ? String(desktop.version || '') : '',
      requirement: meta.detail,
      notes,
      errorCode: error ? String(error.code || '') : '',
      errorMessage: error ? String(error.message || '') : '',
      isProvider,
      providerEnabled,
      hasDisplaySwitch: isProvider,
      isExternal: id === 'ccSwitch' || id === 'hermes',
      primaryAction,
      moreActions,
    };
  });
  const installed = rows.filter((row) => row.found);
  const missing = rows.filter((row) => !row.found);
  const upgradeTargets = UPGRADE_ORDER.filter((id) => {
    const row = rows.find((item) => item.id === id);
    return Boolean(row && row.found && row.needsUpgrade);
  });
  return { installed, missing, all: rows, upgradeTargets };
}

/** 批量升级串行顺序：始终按依赖顺序 node → npm → dsh → claude → codex。 */
export function batchPlanTargets(targets) {
  const wanted = new Set(Array.isArray(targets) ? targets.map(String) : []);
  return UPGRADE_ORDER.filter((id) => wanted.has(id));
}

/** 计划是否已过期（TTL 900s；expiresAt 兼容秒 / 毫秒时间戳，nowMs 为毫秒）。 */
export function isPlanExpired(plan, nowMs) {
  const expiresAt = normalizeExpiresAtMs(plan);
  const now = nowMs == null ? Date.now() : Number(nowMs);
  return Boolean(expiresAt > 0 && now >= expiresAt);
}

/** 合并确认框：列出每个目标的计划摘要、blocked 原因与过期项（任一 blocked 或过期禁确认）。 */
export function describeBatch(plans, nowMs) {
  const now = nowMs == null ? Date.now() : Number(nowMs);
  const items = (Array.isArray(plans) ? plans : []).map((entry) => {
    const plan = entry && entry.plan ? entry.plan : entry;
    const target = String((entry && entry.target) || (plan && plan.target) || '');
    const desc = describePlan(plan);
    return {
      target: target || desc.target,
      targetLabel: desc.targetLabel || targetLabel(target || desc.target),
      desc,
      expired: isPlanExpired(plan, now),
    };
  });
  const blocked = items
    .filter((item) => item.desc.blocked)
    .map((item) => ({
      target: item.target,
      targetLabel: item.targetLabel,
      code: item.desc.blockedCode || '',
      message: item.desc.blockedMessage || '计划被阻塞',
    }));
  const expired = items
    .filter((item) => item.expired)
    .map((item) => ({ target: item.target, targetLabel: item.targetLabel }));
  return {
    items,
    count: items.length,
    blocked,
    expired,
    canConfirm: items.length > 0 && blocked.length === 0 && expired.length === 0,
  };
}

/** 批量执行进度/中断说明文本（纯函数，离线可测）。 */
export function describeBatchOutcome({ total, completed, stoppedTarget, remaining, reason }) {
  const done = Number(completed) || 0;
  const all = Number(total) || 0;
  const left = Array.isArray(remaining) ? remaining.map(String) : [];
  const parts = [];
  if (stoppedTarget) {
    parts.push(`批量升级在 ${targetLabel(stoppedTarget)} 处停止：${reason || '失败'}`);
    parts.push(`已完成 ${done}/${all}`);
    if (left.length) parts.push(`未执行：${left.map((id) => targetLabel(id)).join('、')}`);
  } else {
    parts.push(`批量升级完成：${done}/${all}`);
  }
  return parts.join('；');
}
