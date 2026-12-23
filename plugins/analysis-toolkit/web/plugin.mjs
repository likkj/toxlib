/* 内置分析插件前端（b-596 / b-615 / b-757）。
 *
 * 两个挂载点：
 *   1. analysis.content —— 「可用分析后端」清单（b-596 原样保留）；
 *   2. analysis.actions —— 一个「导出」按钮（b-757 把原来的七个动作合并），
 *      点开是两段弹窗：选格式与位置 → 导出成功（在 Prism 里打开 / 打开储存位置）。
 *
 * 动作只是按钮：数据从宿主的 /api/record 取，交给插件后端经 /api/plugin-action
 * 处理。宿主只提供通用挂载点与分发通道，不认识 Prism 或任何具体格式。
 * 不 import 宿主内部模块，也不碰 document / 全局 fetch。
 */
import { registerSlot, subscribeUiEvents } from '/plugin_api.mjs';
import {
  ACTION_IDS,
  EXPORT_DIRECTORY,
  EXPORT_FORMATS,
  blockReason,
  exportPayload,
  loadRows,
  resultMessage,
  svgBlockReason,
} from './prism_export.mjs';
import {
  PRISM_BUILD_ACTION,
  PRISM_BUTTON_LABEL,
  PRISM_FILE_FILETYPE,
  buildRequestPayload,
  errorNotice,
  errorText,
  resultNotice,
  suggestedPrismName,
  supportForContext,
} from './prism_build.mjs';

//: 最近一次导出结果：`file` 是项目内相对路径（可交给 /api/reveal 定位）。
let lastExport = null;
//: 宿主「另存为」对话框返回的一次性令牌；导出时交给后端，路径由宿主查回。
let saveToken = null;

//: 另存为对话框的文件类型（按当前格式给一组）。
const SAVE_FILETYPES = Object.freeze({
  xlsx: { label: 'Excel 工作簿', pattern: '*.xlsx' },
  prism: { label: 'Prism 数据表', pattern: '*.prism' },
  svg: { label: 'SVG 图', pattern: '*.svg' },
});

const postJson = (payload) => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(payload),
});

function methodLine(item) {
  const key = item && item.key ? String(item.key) : '';
  const version = item && item.version ? String(item.version) : '';
  const description = item && item.description ? String(item.description) : '';
  return `<li><code>${key}</code>${version ? ` v${version}` : ''}`
    + `${description ? ` — ${description}` : ''}</li>`;
}

function actionsHtml() {
  return '<button type="button" class="secondary" data-export-open>导出</button>'
    + '<dialog class="dialog" data-export-dialog aria-label="导出分析数据">'
    + '<h2>导出分析数据</h2>'
    + '<div class="field">'
    + '<p class="muted">格式</p>'
    + EXPORT_FORMATS.map((option) => (
      `<label class="analysis-export-option">`
      + `<input type="radio" name="analysis-export-format" data-export-format="${option.id}"`
      + ` value="${option.id}"${option.id === 'xlsx' ? ' checked' : ''}>`
      + `${option.label}</label>`
    )).join('')
    + '<p class="hint" data-export-svg-hint></p>'
    + '</div>'
    + '<div class="field">'
    + '<label for="analysis-export-dir">储存位置（项目内相对路径）</label>'
    + `<input id="analysis-export-dir" data-export-dir value="${EXPORT_DIRECTORY}">`
    + '<button type="button" class="secondary" data-export-choose>选择位置…</button>'
    + '<p class="hint" data-export-save-path></p>'
    + '</div>'
    + '<p class="field-error" role="alert" data-export-error></p>'
    + '<div class="row">'
    + '<button type="button" data-export-confirm>导出</button>'
    + '</div>'
    + '</dialog>'
    + '<dialog class="dialog" data-export-done aria-label="导出完成">'
    + '<h2>导出完成</h2>'
    + '<p class="muted" data-export-done-text></p>'
    + '<div class="row">'
    + '<button type="button" data-export-open-prism hidden>在 Prism 里打开</button>'
    + '<button type="button" class="secondary" data-export-reveal>打开储存位置</button>'
    + '</div>'
    + '</dialog>';
}

function setError(el, text) {
  const node = el.querySelector('[data-export-error]');
  if (!node) return;
  node.textContent = text || '';
}

function setSvgHint(el, text) {
  const node = el.querySelector('[data-export-svg-hint]');
  if (!node) return;
  node.textContent = text || '';
}

function clearSaveTarget(el) {
  saveToken = null;
  const directory = el.querySelector('[data-export-dir]');
  if (directory) {
    directory.disabled = false;
    directory.value = EXPORT_DIRECTORY;
  }
  const label = el.querySelector('[data-export-save-path]');
  if (label) label.textContent = '';
}

function suggestedSaveName(context, format) {
  const exp = String((context && context.exp) || 'analysis');
  const now = new Date();
  const pad = (value) => String(value).padStart(2, '0');
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}`
    + `-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `export-${exp}-${stamp}.${format}`;
}

/** 走宿主「另存为」对话框：只拿回一次性令牌，导出时由宿主按令牌查回真实路径。 */
async function chooseSaveLocation(el, ctx) {
  const context = typeof ctx.context === 'function' ? ctx.context() : null;
  const format = selectedFormat(el) || 'xlsx';
  const filetype = SAVE_FILETYPES[format] || SAVE_FILETYPES.xlsx;
  try {
    const body = await ctx.api('/api/dialog/save', postJson({
      suggested_name: suggestedSaveName(context, format),
      filetypes: [filetype],
    }));
    const data = (body && body.data) || {};
    if (data.cancelled || !data.token) return;
    saveToken = String(data.token);
    const directory = el.querySelector('[data-export-dir]');
    if (directory) directory.disabled = true;
    const label = el.querySelector('[data-export-save-path]');
    if (label) label.textContent = `另存到：${data.path}`;
  } catch (error) {
    setError(el, `选择位置失败：${String((error && error.message) || error)}`);
  }
}

/** 问宿主当前分析有没有图：分析页在 ctx 里发布了 analysisId。 */
async function figureState(ctx, context) {
  const analysisId = context && context.analysisId ? String(context.analysisId) : '';
  if (!analysisId || !context.project) return { analysisId, hasFigures: false };
  const url = '/api/analysis/read?path=' + encodeURIComponent(context.project)
    + '&analysis_id=' + encodeURIComponent(analysisId);
  try {
    const body = await ctx.api(url);
    const data = (body && body.data) || {};
    const figures = data.figures || {};
    return {
      analysisId,
      hasFigures: Object.keys(figures).length > 0 || Boolean(data.figure),
    };
  } catch (error) {
    return {
      analysisId,
      hasFigures: false,
      error: String((error && error.message) || error),
    };
  }
}

function selectedFormat(el) {
  const checked = el.querySelector('input[data-export-format]:checked');
  return checked ? String(checked.value) : '';
}

async function openExportDialog(el, ctx) {
  const dialog = el.querySelector('[data-export-dialog]');
  if (!dialog) return;
  const context = typeof ctx.context === 'function' ? ctx.context() : null;
  const reason = blockReason(context);
  setError(el, reason || '');
  const svgInput = el.querySelector('input[data-export-format="svg"]');
  if (svgInput) {
    svgInput.disabled = true;
    svgInput.checked = false;
  }
  const xlsxInput = el.querySelector('input[data-export-format="xlsx"]');
  if (xlsxInput) xlsxInput.checked = true;
  clearSaveTarget(el);
  setSvgHint(el, '正在读取当前分析的图…');
  if (!dialog.open) dialog.showModal();
  const state = await figureState(ctx, context);
  if (!dialog.open) return;  // 用户在读取期间关掉了弹窗
  const svgReason = svgBlockReason(state);
  if (svgInput) svgInput.disabled = Boolean(svgReason);
  setSvgHint(el, svgReason || '将把这次分析已有的图各导出一份 SVG');
}

async function confirmExport(el, ctx) {
  const context = typeof ctx.context === 'function' ? ctx.context() : null;
  const reason = blockReason(context);
  if (reason) {
    setError(el, reason);
    return;
  }
  const format = selectedFormat(el);
  const svgInput = el.querySelector('input[data-export-format="svg"]');
  if (format === 'svg' && svgInput && svgInput.disabled) {
    setError(el, svgBlockReason(await figureState(ctx, context)) || 'SVG 当前不可选');
    return;
  }
  const directoryInput = el.querySelector('[data-export-dir]');
  const directory = (directoryInput && directoryInput.value.trim()) || EXPORT_DIRECTORY;
  const confirm = el.querySelector('[data-export-confirm]');
  const dialog = el.querySelector('[data-export-dialog]');
  if (confirm) confirm.disabled = true;
  setError(el, '');
  try {
    const rows = await loadRows(ctx.api, context);
    if (!rows.length) throw new Error('选中的记录没有数据行');
    const request = {
      action: ACTION_IDS.export,
      payload: exportPayload(context, rows, { format, directory }),
    };
    if (saveToken) request.save_token = saveToken;
    const body = await ctx.api('/api/plugin-action', postJson(request));
    const data = (body && body.data) || {};
    lastExport = data;
    if (dialog) dialog.close();
    showDone(el, data);
  } catch (error) {
    setError(el, `导出失败：${String((error && error.message) || error)}`);
  } finally {
    if (confirm) confirm.disabled = false;
    clearSaveTarget(el);  // 令牌一次性：无论成败都作废，避免拿旧位置重试
  }
}

function doneText(data) {
  return resultMessage(data);
}

function showDone(el, data) {
  const dialog = el.querySelector('[data-export-done]');
  const text = el.querySelector('[data-export-done-text]');
  if (text) text.textContent = doneText(data);
  const openButton = el.querySelector('[data-export-open-prism]');
  if (openButton) openButton.hidden = String(data && data.format) !== 'prism';
  if (dialog && !dialog.open) dialog.showModal();
}

function fileTokens() {
  return (lastExport && lastExport.file_tokens) || {};
}

async function openInPrism(el, ctx) {
  const context = typeof ctx.context === 'function' ? ctx.context() : null;
  if (!lastExport || !context || !context.project) return;
  const text = el.querySelector('[data-export-done-text]');
  const tokens = fileTokens();
  const request = { action: ACTION_IDS.open, payload: { path: context.project } };
  if (lastExport.file) {
    request.payload.file = lastExport.file;
  } else if (tokens.file) {
    request.file_token = tokens.file;  // 另存到项目外：文件令牌由宿主按用途查回
  } else {
    if (text) text.textContent = '没有可打开的导出文件';
    return;
  }
  try {
    await ctx.api('/api/plugin-action', postJson(request));
    const where = lastExport.file || lastExport.absolute_path || '';
    if (text) text.textContent = `已在 Prism 里打开：${where}`;
  } catch (error) {
    if (text) text.textContent = `打开失败：${String((error && error.message) || error)}`;
  }
}

async function revealExport(el, ctx) {
  const context = typeof ctx.context === 'function' ? ctx.context() : null;
  const text = el.querySelector('[data-export-done-text]');
  if (!lastExport) {
    if (text) text.textContent = '没有可定位的导出文件';
    return;
  }
  const tokens = fileTokens();
  if (!lastExport.file && !tokens.reveal) {
    if (text) text.textContent = '没有可定位的导出文件';
    return;
  }
  if (!context || !context.project) {
    if (text) text.textContent = '先在树里打开一个项目';
    return;
  }
  try {
    const request = lastExport.file
      ? { path: context.project, target: lastExport.file }
      : { token: tokens.reveal };  // 项目外：位置只经令牌由宿主查回
    const body = await ctx.api('/api/reveal', postJson(request));
    const data = (body && body.data) || {};
    if (text) {
      text.textContent = `已在文件夹中定位：${data.path || lastExport.absolute_path || ''}`;
    }
  } catch (error) {
    if (text) text.textContent = `打开储存位置失败：${String((error && error.message) || error)}`;
  }
}

registerSlot({
  id: 'analysis.methods',
  host: 'analysis.content',
  render: () =>
    '<section class="analysis-plugin-note">'
    + '<h3>可用分析后端</h3>'
    + '<p class="muted">由插件声明；每项单独调用，宿主不替你选检验。</p>'
    + '<ul id="analysis-method-list"><li class="muted">读取中…</li></ul>'
    + '</section>',
  async mounted(el, ctx) {
    const list = el.querySelector('#analysis-method-list');
    if (!list) return;
    try {
      const body = await ctx.api('/api/analysis/methods');
      const data = (body && body.data) || {};
      const methods = data.methods || [];
      if (!data.available) {
        list.innerHTML = '<li class="muted">分析依赖不可用：'
          + `${String(data.message || '未安装可选组件')}</li>`;
        return;
      }
      list.innerHTML = methods.length
        ? methods.map(methodLine).join('')
        : '<li class="muted">没有已注册的分析后端</li>';
    } catch (error) {
      list.innerHTML = '<li class="muted">读取分析后端失败：'
        + `${String((error && error.message) || error)}</li>`;
    }
  },
});

registerSlot({
  id: 'analysis.actions',
  host: 'analysis.actions',
  render: () => actionsHtml(),
  mounted(el, ctx) {
    const on = (selector, handler) => {
      const node = el.querySelector(selector);
      if (node) node.addEventListener('click', handler);
    };
    on('[data-export-open]', () => { openExportDialog(el, ctx); });
    on('[data-export-choose]', () => { chooseSaveLocation(el, ctx); });
    el.querySelectorAll('input[data-export-format]').forEach((radio) => {
      radio.addEventListener('change', () => {
        // 换格式后后缀要对得上：已选的项目外位置作废，让用户重新选。
        if (saveToken) clearSaveTarget(el);
      });
    });
    on('[data-export-confirm]', () => { confirmExport(el, ctx); });
    on('[data-export-open-prism]', () => { openInPrism(el, ctx); });
    on('[data-export-reveal]', () => { revealExport(el, ctx); });
  },
});

/* ------------------------------------------------------------------ */
/* b-1376：分析结果页顶部「进入 Prism 修改图」按钮（slot analysis.result.actions）。 */
function resultActionsHtml() {
  return `<button type="button" class="secondary" data-prism-build>${PRISM_BUTTON_LABEL}</button>`
    + '<span class="hint analysis-prism-reason" data-prism-build-reason role="note"></span>'
    + '<span class="hint analysis-prism-notice" data-prism-build-notice role="status" aria-live="polite"></span>';
}

function postJsonRequest(payload) {
  return {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  };
}

registerSlot({
  id: 'analysis.result.actions',
  host: 'analysis.result.actions',
  render: () => resultActionsHtml(),
  mounted(el, ctx) {
    const button = el.querySelector('[data-prism-build]');
    const reasonEl = el.querySelector('[data-prism-build-reason]');
    const noticeEl = el.querySelector('[data-prism-build-notice]');
    let busy = false;

    const setNotice = (text) => {
      if (noticeEl) noticeEl.textContent = text || '';
    };

    const refresh = (keepNotice = false) => {
      if (!button) return;
      const context = typeof ctx.context === 'function' ? ctx.context() : null;
      const support = supportForContext(context);
      button.disabled = busy || !support.open;
      button.title = support.open
        ? '按当前分析方法与已有参数生成 .prism（数据表 + 分析节点），另存后按系统文件关联打开'
        : support.reason;
      if (support.open) {
        delete button.dataset.reason;
      } else {
        button.dataset.reason = support.reason;
      }
      if (reasonEl) reasonEl.textContent = support.open ? '' : support.reason;
      if (!keepNotice && !busy) setNotice('');
    };

    const build = async () => {
      if (busy) return;
      const context = typeof ctx.context === 'function' ? ctx.context() : null;
      const support = supportForContext(context);
      if (!support.open) {
        setNotice(support.reason);
        return;
      }
      let chosen;
      try {
        chosen = await ctx.api('/api/dialog/save', postJsonRequest({
          suggested_name: suggestedPrismName(context),
          filetypes: [PRISM_FILE_FILETYPE],
        }));
      } catch (error) {
        setNotice(`选择保存位置失败：${errorText(error)}`);
        return;
      }
      const picked = (chosen && chosen.data) || {};
      if (picked.cancelled || !picked.token) return;  // 用户取消：静默无报错
      const token = String(picked.token);
      busy = true;
      refresh(true);
      setNotice('正在生成…');
      try {
        const rows = await loadRows(ctx.api, context);
        if (!rows.length) throw new Error('该分析记录没有数据行');
        const body = await ctx.api('/api/plugin-action', postJsonRequest({
          action: PRISM_BUILD_ACTION,
          payload: buildRequestPayload(context, rows),
          save_token: token,  // 一次性令牌：路径由宿主按令牌查回并注入
        }));
        const data = (body && body.data) || {};
        setNotice(resultNotice(data));
      } catch (error) {
        setNotice(errorNotice(error));
      } finally {
        busy = false;
        refresh(true);
      }
    };

    if (button) button.addEventListener('click', () => { build(); });
    subscribeUiEvents((event) => {
      if (!event) return;
      if (event.kind === 'analysis.result' || event.kind === 'view.changed') refresh();
    });
    refresh();
  },
});
