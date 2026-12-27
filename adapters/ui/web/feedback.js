/* 使用体验反馈（b-647）：帮助菜单里的对话框。
 *
 * 三件事：①从剪贴板粘贴截图（ClipboardEvent.clipboardData.items 取 image/* Blob，
 * 不要求用户去找文件）；②写一段改进点，保存到本机 ``~/.toxlocal/feedback/<UTC 时间戳>/``
 * （state_home，与 ui-state.json / recent.json 同级，不进版本库）；③导出 zip 交给
 * 浏览器下载，让用户发给 AI。
 *
 * 两件**做不到**的事在界面上直说：
 * - 浏览器不能把 zip 写进系统剪贴板（ClipboardItem 只到 text/plain、text/html、image/png），
 *   所以只能下载 + 「在文件夹中显示」，再由用户拖进聊天窗口；
 * - 「导出 zip」的落点由浏览器下载设置决定；想自己选位置就用「另存为」。
 *
 * 对话框正文在这里动态建，不写进 index.html——这样静态控件契约（id / label / hint）
 * 不必套在每个动态控件上；文案仍全部来自 labels.json。
 */

import { state, api, postOptions, term, notify, downloadFile, handleError, openImagePreviewDataUrl, msg } from './app.js';

//: 与 photos.py 的 MAX_PHOTO_BYTES 对齐；超过就不收。
const MAX_BYTES = 20 * 1024 * 1024;
//: 服务端只认这四种（PHOTO_SUFFIXES 的子集）；剪贴板截图几乎总是 image/png。
const IMAGE_MIME = new Set(['image/png', 'image/jpeg', 'image/webp', 'image/bmp']);

const $ = (id) => document.getElementById(id);
const text = (code, fallback) => term(code, fallback);

let shots = []; // [{type, data, dataUrl}]
let lastId = ''; // 最近一次保存的反馈 id；导出 / 显示目录用它
let dirty = false; // 当前输入自上次保存后是否改过；导出前据此决定要不要重新落盘
let cachedVersion = '';
let seed = {}; // 外壳传来的项目 / 实验 / 视图上下文
let wired = false;
let history = []; // 本机已保存的反馈摘要（GET /api/feedback/list，时间倒序）
let selected = new Set(); // 多选导出勾中的反馈 id
let showUnresolvedOnly = false; // 历史列表「只看未解决」开关（b-712）
//: 草稿只存本机浏览器：文字在 localStorage，截图在 IndexedDB；
//: 不进版本库、不进服务端（b-794 / b-828）。
const DRAFT_KEY = 'toxlib.feedback.draft.v1';
//: 草稿截图单张上限（b-828 用户拍板 5 MB）；提交仍用上面的 MAX_BYTES，两者不混。
const DRAFT_MAX_BYTES = 5 * 1024 * 1024;
const DRAFT_DB = 'toxlib.feedback.draft';
const DRAFT_STORE = 'shots';
const DRAFT_RECORD = 'draft';
const DEFAULT_DRAFT_TTL_MIN = 5;
let draftTtlMin = DEFAULT_DRAFT_TTL_MIN;
let draftTimer = 0;
let draftPresentAtOpen = false; // 打开对话框时是否已有草稿；丢弃时据此决定要不要清掉本次新写的草稿
let draftShotWarningShown = false;
let draftSaveFailed = false; // 文字草稿上次写入是否失败；失败时状态行有一条可见提示

function setStatus(message, isError) {
  const el = $('feedback-status');
  if (!el) return;
  el.textContent = message || '';
  el.style.color = isError ? 'var(--danger)' : 'var(--muted)';
}

/* ---------------- 草稿自动保存（b-794 / b-828） ----------------
 * 文字写 localStorage，截图写 IndexedDB；两者用同一个 savedAt 配对，读时按 TTL
 * 过期即一起丢弃；TTL 取自设置项 ``general.feedback_draft_ttl_min``（默认 5 分钟）。
 * 草稿内容不写日志，也不进版本库 / 服务端。 */
async function loadDraftTtl() {
  try {
    const body = await api('/api/settings');
    const general = (body.data && body.data.settings && body.data.settings.general) || {};
    const value = Number(general.feedback_draft_ttl_min);
    if (Number.isFinite(value) && value > 0) draftTtlMin = value;
  } catch (_) {
    draftTtlMin = DEFAULT_DRAFT_TTL_MIN;
  }
}

function readDraft() {
  let raw = null;
  try {
    raw = window.localStorage.getItem(DRAFT_KEY);
  } catch (_) {
    return null;
  }
  if (!raw) return null;
  try {
    const draft = JSON.parse(raw);
    if (!draft || typeof draft.text !== 'string' || !draft.text.trim()) return null;
    const savedAt = Number(draft.savedAt) || 0;
    if (!savedAt || Date.now() - savedAt > draftTtlMin * 60 * 1000) {
      window.localStorage.removeItem(DRAFT_KEY);
      return null;
    }
    return draft;
  } catch (_) {
    window.localStorage.removeItem(DRAFT_KEY);
    return null;
  }
}

/* IndexedDB：草稿截图单独存一条记录（键 DRAFT_RECORD，值 {savedAt, shots}）。
 * shots 的顺序 = 用户粘贴 / 移除后的顺序；savedAt 必须与文字草稿一致，
 * 不一致（文字已重存而截图没跟上，或反过来）就按过期处理并清掉。 */
function openDraftDb() {
  return new Promise((resolve, reject) => {
    let request;
    try {
      if (!window.indexedDB) throw new Error('indexedDB unavailable');
      request = window.indexedDB.open(DRAFT_DB, 1);
    } catch (err) {
      reject(err);
      return;
    }
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(DRAFT_STORE)) db.createObjectStore(DRAFT_STORE);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error('indexedDB open failed'));
    request.onblocked = () => reject(new Error('indexedDB blocked'));
  });
}

function draftTxDone(tx) {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error || new Error('indexedDB transaction failed'));
    tx.onabort = () => reject(tx.error || new Error('indexedDB transaction aborted'));
  });
}

function draftRequestDone(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error || new Error('indexedDB request failed'));
  });
}

/** 把当前内存截图写进 IndexedDB；超 5 MB 的不进草稿。失败只提示一次，不打断流程。 */
async function saveDraftShots(savedAt) {
  const snapshot = shots
    .filter((shot) => !shot.oversize)
    .map((shot) => ({ type: shot.type, data: shot.data, dataUrl: shot.dataUrl }));
  try {
    const db = await openDraftDb();
    try {
      const tx = db.transaction(DRAFT_STORE, 'readwrite');
      tx.objectStore(DRAFT_STORE).put({ savedAt, shots: snapshot }, DRAFT_RECORD);
      await draftTxDone(tx);
    } finally {
      db.close();
    }
  } catch (_) {
    /* QuotaExceededError / 隐私模式 / IndexedDB 不可用：文字草稿与提交照常，
       只给一句提示，且每个对话框周期只提示一次。 */
    if (!draftShotWarningShown) {
      draftShotWarningShown = true;
      setStatus(
        `${text('feedback.draft.shot_failed', '草稿存图失败')}：${labelsHelp(
          'feedback.draft.shot_failed', '截图没能随草稿保存',
        )}`,
        true,
      );
    }
  }
}

/** 删除草稿截图记录；与文字草稿同生共死。清不掉也不报错。 */
async function discardDraftShots() {
  try {
    const db = await openDraftDb();
    try {
      const tx = db.transaction(DRAFT_STORE, 'readwrite');
      tx.objectStore(DRAFT_STORE).delete(DRAFT_RECORD);
      await draftTxDone(tx);
    } finally {
      db.close();
    }
  } catch (_) {
    /* IndexedDB 不可用 / 配额问题：不影响文字草稿与提交。 */
  }
}

/** 读回草稿截图；savedAt 与文字草稿不一致就按过期处理并清掉。 */
async function loadDraftShots(savedAt) {
  let stale = false;
  let items = [];
  try {
    const db = await openDraftDb();
    try {
      const store = db.transaction(DRAFT_STORE, 'readonly').objectStore(DRAFT_STORE);
      const record = await draftRequestDone(store.get(DRAFT_RECORD));
      if (record && Array.isArray(record.shots)) {
        if (Number(record.savedAt) === Number(savedAt)) {
          items = record.shots.filter(
            (shot) => shot && shot.type && shot.data && shot.dataUrl,
          );
        } else {
          stale = true;
        }
      }
    } finally {
      db.close();
    }
  } catch (_) {
    return [];
  }
  if (stale) discardDraftShots();
  return items;
}

/** 文字草稿写入失败时的可见提示文案（b-858）。 */
function draftSaveFailedMessage() {
  return `${text('feedback.draft.save_failed', '草稿未保存')}：${labelsHelp(
    'feedback.draft.save_failed', '这段文字没能自动存为草稿',
  )}`;
}

function writeDraft() {
  const area = $('feedback-text');
  const value = area && area.value ? area.value : '';
  const savedAt = Date.now();
  let stored = false;
  try {
    if (!value.trim()) {
      window.localStorage.removeItem(DRAFT_KEY);
      discardDraftShots();
      return;
    }
    window.localStorage.setItem(
      DRAFT_KEY,
      JSON.stringify({ text: value, savedAt, context: seed || {} }),
    );
    stored = true;
  } catch (_) {
    /* localStorage 不可用（隐私模式 / 配额满）时不能静默：在对话框里给一句可见提示，
       不打断反馈流程（b-858）。用户继续输入或下次写入成功时这条提示会被清掉。 */
    draftSaveFailed = true;
    setStatus(draftSaveFailedMessage(), true);
  }
  if (stored && draftSaveFailed) {
    // 上次失败、这次写成功：只清掉「正好是那条失败提示」的状态行，不误清其它消息。
    draftSaveFailed = false;
    const status = $('feedback-status');
    if (status && status.textContent === draftSaveFailedMessage()) setStatus('');
  }
  if (stored) saveDraftShots(savedAt);
}

function cancelDraftTimer() {
  if (draftTimer) {
    window.clearTimeout(draftTimer);
    draftTimer = 0;
  }
}

function clearDraft() {
  // b-1172：取消挂起的防抖写盘，避免保存 / 清除后 800ms 计时器把旧内容写回草稿。
  cancelDraftTimer();
  try {
    window.localStorage.removeItem(DRAFT_KEY);
  } catch (_) {
    /* 同上：清不掉也不报错。 */
  }
  discardDraftShots();
  hideDraftHint();
}

function scheduleDraftSave() {
  if (draftTimer) window.clearTimeout(draftTimer);
  draftTimer = window.setTimeout(() => {
    draftTimer = 0;
    writeDraft();
  }, 800);
}

function showDraftHint(shotCount) {
  const row = $('feedback-draft-row');
  if (!row) return;
  let message = text('feedback.draft.restored', '已恢复上次未提交的草稿');
  if (shotCount > 0) {
    message += `（含 ${shotCount} 张${text('feedback.shot', '截图')}）`;
  }
  $('feedback-draft-hint').textContent = message;
  $('feedback-draft-clear').textContent = text('feedback.draft.clear', '清除草稿');
  row.hidden = false;
}

function hideDraftHint() {
  const row = $('feedback-draft-row');
  if (row) row.hidden = true;
}

async function restoreDraft() {
  const area = $('feedback-text');
  if (!area || area.value.trim() || dirty) return; // 用户已开始输入就不覆盖
  const draft = readDraft();
  if (!draft) {
    discardDraftShots(); // 文字草稿不存在 / 已过期：截图也一起清掉
    return;
  }
  area.value = draft.text;
  dirty = true;
  const restored = await loadDraftShots(draft.savedAt);
  if (restored.length) {
    shots = restored.concat(shots); // 顺序 = 粘贴顺序；若用户已贴新图，草稿图在前
    renderShots();
  }
  showDraftHint(restored.length);
}

function renderShots() {
  const host = $('feedback-shots');
  if (!host) return;
  host.innerHTML = '';
  shots.forEach((shot, index) => {
    const figure = document.createElement('figure');
    figure.className = 'feedback-shot';
    const img = document.createElement('img');
    img.src = shot.dataUrl;
    img.alt = `${text('feedback.shot', '截图')} ${index + 1}`;
    /* 点缩略图放大（b-858）：反馈截图是内存 dataUrl，走 dataUrl 版预览入口，
       不经 /api/photo 的 path 参数（无路径穿越面）。 */
    img.style.cursor = 'zoom-in';
    img.addEventListener('click', () => {
      openImagePreviewDataUrl(shot.dataUrl, `${text('feedback.shot', '截图')} ${index + 1}`);
    });
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'secondary mini-btn feedback-shot-remove';
    remove.textContent = '×';
    remove.setAttribute('aria-label', `移除 ${text('feedback.shot', '截图')} ${index + 1}`);
    remove.addEventListener('click', () => {
      shots.splice(index, 1);
      dirty = true;
      renderShots();
      scheduleDraftSave();
    });
    figure.append(img, remove);
    host.appendChild(figure);
  });
}

function addImage(file) {
  if (!IMAGE_MIME.has(file.type)) {
    setStatus(
      `${text('feedback.bad_type')}：${file.type || text('feedback.type_unknown')}`,
      true,
    );
    return;
  }
  if (file.size > MAX_BYTES) {
    setStatus(text('feedback.too_big'), true);
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    const result = String(reader.result || '');
    const comma = result.indexOf(',');
    if (comma < 0) return;
    const oversize = file.size > DRAFT_MAX_BYTES;
    shots.push({
      type: file.type,
      data: result.slice(comma + 1),
      dataUrl: result,
      oversize, // 仅内存：超过 5 MB 的图仍可提交，但不进草稿（b-828）
    });
    dirty = true;
    renderShots();
    if (oversize) {
      setStatus(
        `${text('feedback.draft.too_big', '草稿不存大图')}：${labelsHelp(
          'feedback.draft.too_big', '超过 5 MB 不随草稿保存',
        )}`,
        true,
      );
    }
    scheduleDraftSave();
  };
  reader.readAsDataURL(file);
}

/** 粘贴：只认 clipboardData.items 里的 image/* 文件；纯文本照常进 textarea。 */
function onPaste(event) {
  const items = (event.clipboardData && event.clipboardData.items) || [];
  let grabbed = false;
  for (const item of items) {
    if (item.kind !== 'file' || !String(item.type || '').startsWith('image/')) continue;
    const file = typeof item.getAsFile === 'function' ? item.getAsFile() : null;
    if (file) {
      addImage(file);
      grabbed = true;
    }
  }
  if (grabbed) event.preventDefault();
}

async function resolveVersion() {
  if (cachedVersion) return cachedVersion;
  try {
    const body = await api('/api/ui-version');
    cachedVersion = (body.data && body.data.version) || '';
  } catch (_) {
    cachedVersion = '';
  }
  return cachedVersion;
}

async function renderContext() {
  const host = $('feedback-context');
  if (!host) return;
  const version = await resolveVersion();
  const bits = [
    version ? `${text('feedback.context', '上下文')}：${version}` : '',
    seed.project_name || seed.project || '',
    seed.exp_name || seed.exp || '',
    seed.view || '',
    seed.error && seed.error.code ? `错误：${seed.error.code}` : '',
  ].filter(Boolean);
  host.textContent = bits.join(' · ');
}

async function save() {
  const area = $('feedback-text');
  const description = (area && area.value ? area.value : '').trim();
  if (!description) {
    setStatus(text('feedback.missing', '缺描述'), true);
    if (area) area.focus();
    return '';
  }
  const context = {
    project: seed.project || '',
    project_name: seed.project_name || '',
    exp: seed.exp || '',
    exp_name: seed.exp_name || '',
    view: seed.view || '',
    software_version: await resolveVersion(),
    submitted_at: new Date().toISOString(),
  };
  /* b-1516：从底部「报告问题」打开的反馈带上 error 上下文（服务端 context 不限键）。 */
  if (seed.error && typeof seed.error === 'object') context.error = seed.error;
  try {
    const body = await api(
      '/api/feedback/submit',
      postOptions({
        description,
        context,
        screenshots: shots.map((shot) => ({ type: shot.type, data: shot.data })),
      }),
    );
    lastId = body.data.id;
    dirty = false;
    clearDraft(); // 保存成功后草稿作废（b-794）
    $('feedback-reveal').disabled = false;
    const message = `${text('feedback.saved', '已保存')}：${body.data.id}（${body.data.screenshots} 张截图）`;
    setStatus(message);
    notify(message);
    await loadHistory(); // 新保存的一条立刻出现在历史里
    return lastId;
  } catch (err) {
    setStatus(err && err.message ? err.message : text('feedback.save_failed'), true);
    return '';
  }
}

async function exportZip() {
  // 导出的必须永远是「用户当前看到的输入」：重开对话框会清空 lastId，
  // 保存后继续编辑会置 dirty，两种情况都先落一次盘（b-650）。
  const id = lastId && !dirty ? lastId : await save();
  if (!id) return;
  try {
    await downloadFile(`/api/feedback/export?id=${encodeURIComponent(id)}`, `feedback-${id}.zip`);
    setStatus(`${text('feedback.exported', '已导出')}：feedback-${id}.zip`);
  } catch (err) {
    setStatus(err && err.message ? err.message : text('feedback.export_failed'), true);
  }
}

/** 历史反馈：拉到本地目录里的全部 feedback.json，时间倒序渲染 + 复选框。 */
async function loadHistory() {
  try {
    const body = await api('/api/feedback/list');
    history = (body.data && body.data.items) || [];
  } catch (_) {
    history = [];
  }
  const known = new Set(history.map((item) => item.id));
  for (const id of Array.from(selected)) {
    if (!known.has(id)) selected.delete(id); // 目录被手工删掉的不再留在勾选里
  }
  renderHistory();
}

function formatWhen(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? String(value || '') : date.toLocaleString();
}

function shorten(value, limit) {
  const raw = String(value || '');
  return raw.length > limit ? `${raw.slice(0, limit)}…` : raw;
}

function updateExportSelected() {
  const button = $('feedback-export-selected');
  const saveButton = $('feedback-export-selected-save');
  if (button) {
    button.disabled = selected.size === 0;
    button.textContent = selected.size
      ? `${text('feedback.export_selected', '导出所选')} (${selected.size})`
      : text('feedback.export_selected', '导出所选');
  }
  if (saveButton) saveButton.disabled = selected.size === 0;
}

function unresolvedCount() {
  return history.filter((item) => !item.resolved).length;
}

/** b-1172：当前历史里未解决的 id 列表（全选未解决只基于前端 history.resolved）。 */
function unresolvedIds() {
  return history.filter((item) => !item.resolved).map((item) => item.id);
}

function allUnresolvedSelected() {
  const ids = unresolvedIds();
  return ids.length > 0 && ids.every((id) => selected.has(id));
}

/** b-1172：全选 / 取消全选所有未解决反馈（保留已选中的已解决项）。 */
function toggleSelectUnresolved() {
  const ids = unresolvedIds();
  if (!ids.length) return;
  if (allUnresolvedSelected()) {
    ids.forEach((id) => selected.delete(id));
  } else {
    ids.forEach((id) => selected.add(id));
  }
  renderHistory();
}

function updateSelectUnresolvedButton() {
  const button = $('feedback-select-unresolved');
  if (!button) return;
  const count = unresolvedCount();
  button.disabled = count === 0;
  const label = allUnresolvedSelected()
    ? text('feedback.history.clear_unresolved', '取消全选')
    : text('feedback.history.select_unresolved', '全选未解决');
  button.textContent = count ? `${label} (${count})` : label;
}

/** 标为已解决 / 取消已解决（b-712）；按 id 精确匹配，状态由服务端落盘。 */
async function toggleResolved(item, button) {
  const next = !item.resolved;
  button.disabled = true;
  try {
    const body = await api(
      '/api/feedback/resolve',
      postOptions({ id: item.id, resolved: next }),
    );
    const data = (body && body.data) || {};
    if ((data.updated || []).includes(item.id)) {
      item.resolved = Boolean(data.resolved);
      item.resolved_at = data.resolved_at || null;
    } else {
      // 目录可能已被手工删掉：从列表与勾选里移除（与 loadHistory 的口径一致）。
      history = history.filter((entry) => entry.id !== item.id);
      selected.delete(item.id);
    }
    renderHistory();
  } catch (err) {
    button.disabled = false;
    setStatus(
      err && err.message ? err.message : text('feedback.resolve_failed', '标记失败'),
      true,
    );
  }
}

function renderHistory() {
  const host = $('feedback-history');
  if (!host) return;
  host.innerHTML = '';
  const filterButton = $('feedback-history-filter');
  if (filterButton) {
    filterButton.textContent = showUnresolvedOnly
      ? text('feedback.history.show_all', '显示全部')
      : `${text('feedback.history.unresolved_only', '只看未解决')} (${unresolvedCount()})`;
  }
  updateSelectUnresolvedButton();
  const items = showUnresolvedOnly ? history.filter((item) => !item.resolved) : history;
  if (!history.length) {
    const empty = document.createElement('p');
    empty.className = 'hint';
    empty.textContent = text('feedback.history.empty', '暂无反馈');
    host.appendChild(empty);
  } else if (!items.length) {
    const empty = document.createElement('p');
    empty.className = 'hint';
    empty.textContent = text('feedback.history.none_unresolved', '没有未解决');
    host.appendChild(empty);
  } else {
    for (const item of items) {
      const row = document.createElement('div');
      row.className = 'feedback-history-row';
      row.style.display = 'flex';
      row.style.gap = '0.5rem';
      row.style.alignItems = 'flex-start';
      row.style.minWidth = '0';
      const box = document.createElement('input');
      box.type = 'checkbox';
      box.setAttribute('aria-label', item.id);
      box.checked = selected.has(item.id);
      box.addEventListener('change', () => {
        if (box.checked) selected.add(item.id);
        else selected.delete(item.id);
        updateExportSelected();
      });
      const info = document.createElement('span');
      info.className = 'feedback-history-info';
      info.style.flex = '1';
      info.style.minWidth = '0';
      info.style.overflowWrap = 'anywhere';
      info.style.wordBreak = 'break-word';
      const description = shorten(item.description, 60) || term('feedback.l570_0');
      /* b-706：id 原样给 UTC 串（不做本地化），方便对到 issue / 已解决状态。 */
      info.textContent = `${formatWhen(item.created_at)} · ${item.id} · ${description} · ${item.screenshot_count} ${text('feedback.shot', '截图')}`;
      if (item.resolved) {
        info.style.textDecoration = 'line-through';
        info.style.opacity = '0.6';
      }
      const status = document.createElement('span');
      status.className = 'feedback-history-status';
      status.textContent = item.resolved
        ? text('feedback.resolved', '已解决')
        : text('feedback.unresolved', '未解决');
      status.style.color = item.resolved ? 'var(--muted)' : 'inherit';
      const toggle = document.createElement('button');
      toggle.type = 'button';
      toggle.className = 'secondary mini-btn';
      toggle.textContent = item.resolved
        ? text('feedback.mark_unresolved', '取消已解决')
        : text('feedback.mark_resolved', '标为已解决');
      toggle.addEventListener('click', () => toggleResolved(item, toggle));
      row.append(box, info, status, toggle);
      host.appendChild(row);
    }
  }
  updateExportSelected();
}

/** 多选导出：一个 zip，内部每条反馈一个以 id 命名的子目录。 */
async function exportSelected() {
  const ids = history.map((item) => item.id).filter((id) => selected.has(id));
  if (!ids.length) {
    setStatus(text('feedback.selected_none', '未选择'), true);
    return;
  }
  const filename = `feedback-selected-${ids.length}.zip`;
  try {
    await downloadFile(
      `/api/feedback/export?ids=${encodeURIComponent(ids.join(','))}`,
      filename,
    );
    setStatus(`${text('feedback.exported', '已导出')}：${filename}`);
  } catch (err) {
    setStatus(err && err.message ? err.message : text('feedback.export_failed'), true);
  }
}

/** 「另存为」：弹宿主对话框选位置，路径只由后端从对话框返回值取得。 */
async function saveZip(payload) {
  try {
    const body = await api('/api/feedback/export-save', postOptions(payload));
    const data = (body && body.data) || {};
    if (data.cancelled) {
      setStatus(msg('feedback.l622_0'));
      return;
    }
    setStatus(`${text('feedback.saved_as')}：${data.path || ''}`);
  } catch (err) {
    setStatus(err && err.message ? err.message : text('feedback.export_failed'), true);
  }
}

async function exportZipSaveAs() {
  const id = lastId && !dirty ? lastId : await save();
  if (!id) return;
  await saveZip({ id });
}

async function exportSelectedSaveAs() {
  const ids = history.map((item) => item.id).filter((id) => selected.has(id));
  if (!ids.length) {
    setStatus(text('feedback.selected_none', '未选择'), true);
    return;
  }
  await saveZip({ ids });
}

async function reveal() {
  const id = lastId && !dirty ? lastId : await save();
  if (!id) return;
  try {
    const body = await api('/api/feedback/reveal', postOptions({ id }));
    setStatus(`${text('feedback.revealed')}：${body.data.path}`);
  } catch (err) {
    setStatus(err && err.message ? err.message : text('feedback.reveal_failed'), true);
  }
}

function buildBody() {
  if (wired) return;
  const body = $('feedback-body');
  body.insertAdjacentHTML(
    'beforeend',
    `
    <div class="field">
      <label for="feedback-text"></label>
      <textarea id="feedback-text" rows="4"></textarea>
      <p class="hint" id="feedback-text-hint"></p>
    </div>
    <div class="row" id="feedback-draft-row" hidden>
      <span class="hint" id="feedback-draft-hint"></span>
    </div>
    <div class="field">
      <label for="feedback-shot-zone"></label>
      <div id="feedback-shot-zone" class="feedback-shot-zone" tabindex="0" role="button"></div>
      <p class="hint" id="feedback-shot-hint"></p>
    </div>
    <div id="feedback-shots" class="feedback-shots"></div>
    <p id="feedback-context" class="feedback-context"></p>
    <div class="field">
      <label id="feedback-history-label"></label>
      <button type="button" id="feedback-history-filter" class="secondary mini-btn"></button>
      <button type="button" id="feedback-select-unresolved" class="secondary mini-btn"></button>
      <div id="feedback-history" class="feedback-history"></div>
      <p class="hint" id="feedback-history-hint"></p>
    </div>
    <p class="hint" id="feedback-limits"></p>
    <div class="row">
      <button type="button" id="feedback-save"></button>
      <button type="button" id="feedback-export"></button>
      <button type="button" id="feedback-export-save" class="secondary"></button>
      <button type="button" id="feedback-export-selected" class="secondary" disabled></button>
      <button type="button" id="feedback-export-selected-save" class="secondary" disabled></button>
      <button type="button" id="feedback-reveal" class="secondary" disabled></button>
      <button type="button" id="feedback-draft-clear" class="secondary mini-btn"></button>
    </div>
    `,
  );

  document.querySelector('#feedback-body label[for="feedback-text"]').textContent =
    text('feedback.desc', '反馈描述');
  $('feedback-text-hint').textContent = labelsHelp('feedback.desc', '写清问题与期望');
  document.querySelector('#feedback-body label[for="feedback-shot-zone"]').textContent =
    text('feedback.shot', '截图');
  $('feedback-shot-zone').textContent = labelsHelp('feedback.shot', '点这里后按 Ctrl+V 粘贴');
  $('feedback-shot-hint').textContent = labelsHelp('feedback.shot.hint', '可多张，单张 ≤ 20 MB');
  $('feedback-save').textContent = text('feedback.save', '保存');
  $('feedback-export').textContent = text('feedback.export', '导出 zip');
  $('feedback-export-save').textContent = text('feedback.save_as', '另存为');
  $('feedback-export-selected').textContent = text('feedback.export_selected', '导出所选');
  $('feedback-export-selected-save').textContent = text(
    'feedback.save_as_selected', '另存所选',
  );
  $('feedback-reveal').textContent = text('feedback.reveal', '在文件夹中显示');
  $('feedback-draft-clear').textContent = text('feedback.draft.clear', '清除草稿');
  $('feedback-history-label').textContent = text('feedback.history', '历史反馈');
  $('feedback-history-hint').textContent = labelsHelp(
    'feedback.history', '勾选后可一起打包',
  );
  $('feedback-history-filter').addEventListener('click', () => {
    showUnresolvedOnly = !showUnresolvedOnly;
    renderHistory();
  });
  $('feedback-select-unresolved').addEventListener('click', () => {
    toggleSelectUnresolved();
  });
  $('feedback-limits').textContent = [
    `${text('feedback.limit.place', '下载位置')}：${labelsHelp('feedback.limit.place', '位置由浏览器决定')}`,
    `${text('feedback.limit.clipboard', '剪贴板限制')}：${labelsHelp('feedback.limit.clipboard', 'zip 不能直接粘进聊天')}`,
    `${text('feedback.limit.draft', '草稿存图')}：${labelsHelp('feedback.limit.draft', '单张 ≤5 MB，超出不随草稿保存')}`,
  ].join('；');

  $('feedback-text').addEventListener('input', () => {
    setStatus('');
    dirty = true;
    scheduleDraftSave();
  });
  $('feedback-draft-clear').addEventListener('click', () => {
    // b-1172：始终可用的「清除草稿」——取消未触发写盘并清空输入 / 截图 /
    // localStorage + IndexedDB 草稿 / 状态 / lastId 与上一反馈的 reveal / 导出态；
    // 不动已保存的历史反馈。
    clearDraft();
    draftPresentAtOpen = false;
    const area = $('feedback-text');
    if (area) area.value = '';
    shots = [];
    renderShots();
    dirty = false;
    lastId = '';
    draftShotWarningShown = false;
    draftSaveFailed = false;
    setStatus('');
    const revealBtn = $('feedback-reveal');
    if (revealBtn) revealBtn.disabled = true;
  });
  $('feedback-shot-zone').addEventListener('click', () => $('feedback-shot-zone').focus());
  $('feedback-save').addEventListener('click', () => save());
  $('feedback-export').addEventListener('click', () => exportZip());
  $('feedback-export-save').addEventListener('click', () => exportZipSaveAs());
  $('feedback-export-selected').addEventListener('click', () => exportSelected());
  $('feedback-export-selected-save').addEventListener(
    'click', () => exportSelectedSaveAs(),
  );
  $('feedback-reveal').addEventListener('click', () => reveal());
  $('feedback-dialog').addEventListener('paste', onPaste);
  /* b-865：底部「关闭」已删，关闭只留右上角 X / Esc，统一走 requestDialogClose。
   * 真关前会调用弹窗的 dialogBeforeClose 钩子：
   * - discard=true（用户放弃 / 再次请求关闭）→ 不写草稿，撤掉未触发的防抖写盘；
   * - discard=false（X / Esc 常规关闭）→ 只有「有文字且尚未落成草稿」才交给通用
   *   「未保存修改」确认区；其余（无文字 / 文字已由草稿承载 / 只勾了历史条）直接关，
   *   有文字时补写一次草稿刷新 savedAt。 */
  $('feedback-dialog').dialogBeforeClose = (info) => {
    if (info.discard) {
      cancelDraftTimer();
      if (!draftPresentAtOpen) clearDraft();
      return;
    }
    const area = $('feedback-text');
    const value = area && area.value ? area.value : '';
    if (dirty) {
      const draft = readDraft();
      if (value.trim() && !(draft && draft.text === value)) {
        return; // 未提交且未落草稿的文字：不拦截，交给通用确认区
      }
      if (value.trim()) writeDraft(); // 关闭路径补写一次，保证 savedAt 是最新的
    }
    info.preventDefault();
  };
  wired = true;
}

/** 取 labels.json 里条目自己的 help 文案；没有就退回给定兜底。 */
function labelsHelp(code, fallback) {
  const entry = state.labels[code];
  return (entry && entry.help) || fallback;
}

/** 每次打开清空「当前输入」（截图 / lastId / 文本），但保留历史列表与勾选（b-687）。 */
function resetFeedbackState() {
  draftPresentAtOpen = Boolean(readDraft()); // b-865：本次打开时是否已有草稿
  shots = [];
  lastId = '';
  dirty = false;
  draftShotWarningShown = false;
  draftSaveFailed = false;
  hideDraftHint();
  const area = $('feedback-text');
  if (area) area.value = '';
  renderShots();
  setStatus('');
  const revealBtn = $('feedback-reveal');
  if (revealBtn) revealBtn.disabled = true;
}

export async function openFeedbackDialog(context, options) {
  seed = context || {};
  const opts = options && typeof options === 'object' ? options : {};
  try {
    buildBody();
    resetFeedbackState();
    /* b-1516：从底部「报告问题」打开时预填描述；dirty=true 让 restoreDraft 不覆盖预填。 */
    const prefill = typeof opts.prefill === 'string' ? opts.prefill : '';
    if (prefill) {
      const area = $('feedback-text');
      if (area) area.value = prefill;
      dirty = true;
    }
    renderContext();
    loadHistory();
    const dialog = $('feedback-dialog');
    if (dialog && !dialog.open) dialog.showModal();
    /* 先显示再读 TTL 并恢复草稿：设置读取失败也不阻塞对话框（b-794）。 */
    await loadDraftTtl();
    if (!prefill) restoreDraft();
  } catch (err) {
    /* b-795：本函数是 async，调用方（runAction）不 await——错误必须在这里转成
       界面提示，否则会变成静默的未处理 rejection。 */
    handleError(err);
  }
}
