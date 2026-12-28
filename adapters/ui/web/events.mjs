/* 进程内事件总线 — 前端镜像（b-1092 · 插件化批次 3）。
 *
 * 事件只作「变化已发生」的通知：没有回放、晚订阅者会错过历史事件、payload 不携带
 * 整份状态。消费方收到通知后仍必须经服务接口（services.mjs / plugin_api 的
 * getService）查询当前状态，禁止把事件当作唯一读路径。
 *
 * 信封固定字段：{ topic, version, source, payload }。
 *   - topic：稳定命名空间 `<领域>.<事件>`（design.changed / reagents.changed /
 *     compounds.changed / records.changed / analysis.completed / project.opened）；
 *   - version：事件契约版本（当前 '1.0'）；
 *   - source：来源（内置 'builtin' 或插件 id，缺省取当前前端注册来源）；
 *   - payload：纯数据对象（浅拷贝）。
 *
 * 失败隔离：任一订阅者抛异常只 console.warn 并记入 recentErrors()，不阻断其它
 * 订阅者、不把异常抛回发布者。
 */
import { currentFrontendSource } from './frontend_source.mjs';

export const EVENT_VERSION = '1.0';

export const EVENT_TOPICS = Object.freeze([
  'design.changed',
  'reagents.changed',
  'compounds.changed',
  'records.changed',
  'assets.changed',
  'analysis.completed',
  'project.opened',
]);

const WILDCARD = '*';
const MAX_ERRORS = 50;
const handlers = new Map(); // topic -> Map(id -> { handler, source })
const errors = [];
let nextId = 1;

function topicKey(topic) {
  if (typeof topic !== 'string' || !topic.trim()) {
    throw new Error('事件主题必须是非空字符串');
  }
  return topic.trim();
}

function pushError(entry) {
  errors.push(entry);
  while (errors.length > MAX_ERRORS) errors.shift();
}

/**
 * 订阅事件；返回 dispose 函数（幂等）。`options.source` 仅作自省标注。
 */
export function subscribe(topic, handler, options = {}) {
  const key = topicKey(topic);
  if (typeof handler !== 'function') {
    throw new Error(`事件 ${key} 的订阅者必须是函数`);
  }
  const id = nextId;
  nextId += 1;
  if (!handlers.has(key)) handlers.set(key, new Map());
  handlers.get(key).set(id, {
    handler,
    source: typeof (options && options.source) === 'string' ? options.source : '',
  });
  let active = true;
  const dispose = () => {
    if (!active) return false;
    active = false;
    const bucket = handlers.get(key);
    if (bucket) {
      bucket.delete(id);
      if (bucket.size === 0) handlers.delete(key);
    }
    return true;
  };
  dispose.dispose = dispose;
  return dispose;
}

/** 与 subscribe 同义的别名（plugin_api 导出 on）。 */
export const on = subscribe;

/**
 * 发布事件，返回成功调用的订阅者数量。
 * 订阅者异常被隔离；payload 必须是对象（缺省 {}）。
 */
export function emit(topic, payload = {}, options = {}) {
  const name = topicKey(topic);
  if (payload === null || payload === undefined) payload = {};
  if (typeof payload !== 'object' || Array.isArray(payload)) {
    throw new TypeError('事件 payload 必须是对象');
  }
  const source = typeof (options && options.source) === 'string' && options.source
    ? options.source
    : (currentFrontendSource() || 'builtin');
  const envelope = {
    topic: name,
    version: EVENT_VERSION,
    source,
    payload: { ...payload },
  };
  const listeners = [];
  const exact = handlers.get(name);
  if (exact) exact.forEach((item) => listeners.push(item));
  if (name !== WILDCARD) {
    const wildcard = handlers.get(WILDCARD);
    if (wildcard) wildcard.forEach((item) => listeners.push(item));
  }
  let delivered = 0;
  listeners.forEach((item) => {
    try {
      item.handler({ ...envelope, payload: { ...envelope.payload } });
      delivered += 1;
    } catch (error) {
      const message = error && error.message ? error.message : String(error);
      pushError({
        topic: name,
        event_source: source,
        subscriber_source: item.source,
        error: message,
      });
      if (typeof console !== 'undefined' && typeof console.warn === 'function') {
        console.warn(`[events] ${name} 订阅者异常（已隔离）：${message}`);
      }
    }
  });
  return delivered;
}

export function subscriberCount(topic) {
  if (topic === undefined || topic === null) {
    let total = 0;
    handlers.forEach((bucket) => {
      total += bucket.size;
    });
    return total;
  }
  const bucket = handlers.get(String(topic));
  return bucket ? bucket.size : 0;
}

export function recentErrors() {
  return errors.slice();
}

export function resetEvents() {
  handlers.clear();
  errors.length = 0;
  nextId = 1;
}

/** 给插件上下文（slot / 视图 ctx.events）的冻结外观。 */
export const eventContext = Object.freeze({
  emit,
  subscribe,
  on,
  recentErrors,
});

/**
 * b-1092 attempt-2：按插件 id 绑定的事件上下文——`emit` 缺省 source 记为该插件、
 * `subscribe` 缺省登记该插件来源，render / 回调 / await 之后调用同样成立。
 * 未知插件 id 回落到内置 `eventContext`。
 */
export function eventContextFor(pluginId) {
  const id = typeof pluginId === 'string' && pluginId && pluginId !== 'builtin' && pluginId !== 'host'
    ? pluginId
    : '';
  if (!id) return eventContext;
  const boundSubscribe = (topic, handler, options = {}) => subscribe(topic, handler, {
    ...(options && typeof options === 'object' ? options : {}),
    source: (options && typeof options.source === 'string' && options.source) || id,
  });
  return Object.freeze({
    emit: (topic, payload = {}, options = {}) => emit(topic, payload, {
      ...(options && typeof options === 'object' ? options : {}),
      source: (options && typeof options.source === 'string' && options.source) || id,
    }),
    subscribe: boundSubscribe,
    on: boundSubscribe,
    recentErrors,
  });
}
