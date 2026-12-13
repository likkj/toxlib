/* 前端命令注册表（b-524 / P5b）。
 *
 * 形状与后端九套注册表、P5a 的 view_registry 一致：显式 Map、
 * registerCommand / registeredCommands / getCommand / UnknownCommand，重复 id 抛错。
 * 元数据真源是 adapters/ui/commands.json（前端经 /api/commands + /api/command-meta
 * 读入，服务端直接读文件），本模块只做运行期索引与 scope 派生，不碰 DOM。
 *
 * 每条描述符：id / title / category / default / scope / description / action。
 * action 是「触发什么」——dispatchKey 按它取 handler（视图动作走 viewForAction，
 * 其余走 shell.js 的 NON_VIEW_ACTIONS），因此新增一条命令只需在 commands.json
 * 注册一个描述符，不再按命令 id 写 handler 分支。
 */

const commands = new Map();

import { sourceSuffix } from './frontend_source.mjs';

/** 作用域兜底：dispatch 从最内层上下文向外落，最外层固定是这个 scope。 */
export const BASE_SCOPE = 'global';

export class UnknownCommand extends Error {
  constructor(id) {
    super(`unknown command: ${id}`);
    this.name = 'UnknownCommand';
    this.command_id = id;
  }
}

function assertString(desc, field) {
  if (!desc[field] || typeof desc[field] !== 'string') {
    throw new Error(`command descriptor ${desc.id || '?'} 缺少字符串字段 ${field}`);
  }
}

function validate(desc, map, replace = false) {
  if (!desc || typeof desc !== 'object') throw new Error('command descriptor 必须是对象');
  assertString(desc, 'id');
  assertString(desc, 'action');
  assertString(desc, 'scope');
  if (map.has(desc.id) && !replace) {
    throw new Error(`duplicate command id: ${desc.id}${sourceSuffix()}`);
  }
}

/**
 * 注册一个命令描述符。重复 id 默认抛错（消息含 id）；``replace: true`` 时换成新实现
 * （形状与后端九套注册表一致，b-536）。插件覆盖内置命令走这个开关。
 */
export function registerCommand(desc, { replace = false } = {}) {
  validate(desc, commands, replace);
  commands.set(desc.id, desc);
  return desc;
}

/**
 * 用一批描述符替换整个注册表（/api/commands + /api/command-meta 合并后调用）。
 * 先整体校验再落表，避免半批失败留下不一致状态；返回安装后的描述符数组。
 */
export function installCommands(list) {
  const next = new Map();
  for (const desc of list || []) {
    validate(desc, next);
    next.set(desc.id, desc);
  }
  commands.clear();
  for (const [id, desc] of next) commands.set(id, desc);
  return registeredCommands();
}

export function getCommand(id) {
  const desc = commands.get(id);
  if (!desc) throw new UnknownCommand(id);
  return desc;
}

/** 按注册顺序返回全部描述符。 */
export function registeredCommands() {
  return [...commands.values()];
}

/** 按注册顺序返回出现过的 scope（去重）——冲突校验 / 设置页的唯一 scope 来源。 */
export function registeredScopes() {
  const scopes = [];
  for (const desc of commands.values()) {
    if (!scopes.includes(desc.scope)) scopes.push(desc.scope);
  }
  return scopes;
}

/** 同 scope 同 chord 的命令（effective chord 由调用方提供）。 */
export function commandForChord(scope, chord, chordFor) {
  if (!chord) return null;
  return (
    registeredCommands().find(
      (command) => command.scope === scope && chordFor(command.id) === chord,
    ) || null
  );
}

/**
 * 按键分派顺序：最内层上下文 → 外层兜底（dialog→global / board→global / global）。
 * scope 集合从注册表派生；未登记的上下文 scope 只要描述符里出现过也能排进来。
 */
export function dispatchScopes(activeScope = BASE_SCOPE) {
  const scopes = registeredScopes();
  if (!scopes.length) return [];
  const base = scopes.includes(BASE_SCOPE) ? BASE_SCOPE : scopes[scopes.length - 1];
  if (activeScope === base) return [base];
  return [activeScope, base].filter((scope) => scopes.includes(scope));
}
