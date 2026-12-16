/* 规范文档视图（b-522） */
import { registerView } from './view_registry.mjs';
import { downloadPluginGuide } from './plugin_guide.mjs';
import { downloadFile, notify, term, msg } from './app.js';

/**
 * 化合物库导入引导（b-695）：服务端原样返回 .md 与两张截图，前端只做入口。
 * 端点与 ``adapters/ui/server.py`` 的 ``_RAW_GET_ROUTES`` 同名。
 * b-708：正文改在应用内 ``<dialog>`` 里读，不再内联塞进参考正文；下载先 fetch 成 blob。
 */
const PUBGUIDE_URL = '/api/reference/pubchem-guide';
const PUBGUIDE_IMAGE_URL = '/api/reference/pubchem-guide-image';
const PUBGUIDE_FILENAME = '化合物库PubChem导入引导.md';
const PUBGUIDE_DIALOG_ID = 'pubchem-guide-dialog';
const PUBGUIDE_BODY_ID = 'pubchem-guide-body';

let guideDialogBound = false;

function miniButton(text, onClick) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'mini-btn';
  button.textContent = text;
  button.addEventListener('click', onClick);
  return button;
}

function guideBox(title, controls, options = {}) {
  const box = document.createElement('div');
  box.className = 'toc-doc';
  const { onOpen, guide } = options;
  const head = document.createElement(onOpen ? 'button' : 'div');
  head.className = 'toc-doc-title';
  head.textContent = title;
  if (onOpen) {
    head.type = 'button';
    head.addEventListener('click', onOpen);
  }
  if (guide) head.dataset.guide = guide;
  box.appendChild(head);
  controls.forEach((control) => box.appendChild(control));
  return box;
}

/** 触发一次真实文件下载（b-708）：先 fetch 成 blob，避免 webview 整窗导航到 text/markdown。 */
async function downloadPubchemGuide() {
  try {
    await downloadFile(PUBGUIDE_URL, PUBGUIDE_FILENAME);
  } catch (err) {
    notify(msg('view_reference.l50_0', { err: err.message || err }));
  }
}

/** 截图在参考正文区就地显示，不弹新窗口。 */
function showPubchemGuideImage(label, name) {
  const content = document.getElementById('reference-content');
  if (!content) return;
  content.innerHTML = '';
  const heading = document.createElement('h2');
  heading.textContent = label;
  const image = document.createElement('img');
  image.src = `${PUBGUIDE_IMAGE_URL}?name=${name}`;
  image.alt = label;
  image.style.maxWidth = '100%';
  content.appendChild(heading);
  content.appendChild(image);
}

/** 弹窗的关闭 / 下载 / 点遮罩关闭只绑定一次（Esc 由原生 <dialog> 处理）。 */
function ensureGuideDialog() {
  const dialog = document.getElementById(PUBGUIDE_DIALOG_ID);
  if (!dialog) return null;
  if (guideDialogBound) return dialog;
  guideDialogBound = true;
  /* b-715：标题与两个按钮走术语表；index.html 里的中文只是兜底。 */
  const title = term('shell.guide.title', '导入引导');
  const heading = dialog.querySelector('h2');
  if (heading) heading.textContent = title;
  dialog.setAttribute('aria-label', title);
  const download = document.getElementById('pubchem-guide-download');
  if (download) {
    download.textContent = term('shell.guide.download', '下载 .md');
    download.addEventListener('click', downloadPubchemGuide);
  }
  dialog.addEventListener('click', (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    const outside =
      event.clientX < rect.left ||
      event.clientX > rect.right ||
      event.clientY < rect.top ||
      event.clientY > rect.bottom;
    if (outside) dialog.close();
  });
  return dialog;
}

/**
 * 在应用内弹窗里读整篇引导（b-708）：服务端把仓库里的 .md 渲染成 HTML，
 * 前端只取回插入——正文仍以 ``docs/architecture/化合物库PubChem导入引导.md``
 * 为唯一真源，不在前端复制一份。图片端点由服务端按白名单映射好。
 */
export async function openPubchemGuide() {
  const dialog = ensureGuideDialog();
  const body = document.getElementById(PUBGUIDE_BODY_ID);
  if (!dialog || !body) return;
  if (!dialog.open) dialog.showModal();
  body.innerHTML = msg('view_reference.l108_0');
  try {
    const response = await fetch(`${PUBGUIDE_URL}?format=html`);
    const type = response.headers.get('content-type') || '';
    if (!response.ok || !type.includes('text/html')) {
      throw new Error(`HTTP ${response.status}`);
    }
    body.innerHTML = await response.text();
  } catch (err) {
    body.innerHTML = '';
    const message = document.createElement('p');
    message.className = 'empty-state';
    message.textContent = msg('view_reference.l120_0', { err: err.message || err });
    body.appendChild(message);
  }
}

/**
 * 「参考」栏的固定条目：插件制作指南（b-610）与化合物库导入引导（b-695）。
 * 单独挂在 ``#reference-guides``，不与 app.js 清除 / 重绘的 ``#reference-toc`` 抢 DOM。
 */
function renderGuideEntries() {
  const wrap = document.getElementById('reference-guides');
  if (!wrap || wrap.dataset.mounted === '1') return;
  wrap.dataset.mounted = '1';

  const pluginDownload = miniButton(msg('view_reference.l134_0'), downloadPluginGuide);
  wrap.appendChild(guideBox(term('view_reference.l135_0'), [pluginDownload]));

  wrap.appendChild(
    guideBox(
      msg('view_reference.l139_0'),
      [
        miniButton(term('shell.guide.open', '打开导入引导'), openPubchemGuide),
        miniButton(term('shell.guide.download', '下载 .md'), downloadPubchemGuide),
        miniButton(msg('view_reference.l143_0'), () =>
          showPubchemGuideImage(msg('view_reference.l144_0'), 'page'),
        ),
        miniButton(msg('view_reference.l146_0'), () =>
          showPubchemGuideImage(msg('view_reference.l147_0'), 'save'),
        ),
      ],
      { onOpen: openPubchemGuide, guide: 'pubchem' },
    ),
  );
}

registerView({
  id: 'reference',
  sectionId: 'view-reference',
  titleCode: 'shell.view.reference',
  tool: { order: 9, labelCode: 'shell.tool.reference' },
  actions: [{ action: 'reference' }],
  restorable: true,
  onShow(tab, host) {
    renderGuideEntries();
    host.app.loadReference();
  },
}, { builtin: true });
