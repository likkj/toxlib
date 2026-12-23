/* spss-engine 设置页纯函数（b-1413）。
 *
 * 不 import 宿主模块、不碰 document：可被 node 直接 import 做断言。
 * 下载途径只由 <a href> 静态展示，本模块不发任何 fetch / 预取 / 下载请求。
 */

export const WINDOWS_DOWNLOAD_URL = 'https://sourceforge.net/app/spss/';
export const MAC_DOWNLOAD_URL = 'https://pan.quark.cn/s/f71b38d7b364#/list/share/224235bd7cf04dd883348c16bfdce77c';
export const STATUS_PATH = '/api/plugins/spss-engine/status';
export const SETTINGS_PANEL_ID = 'spss-engine.settings';

export const STATUS_LABELS = Object.freeze({
  available: '可用',
  not_found: '未找到',
  not_executable: '不可执行',
  unknown: '检测失败',
});

export function escapeHtml(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (ch) => {
    if (ch === '&') return '&amp;';
    if (ch === '<') return '&lt;';
    if (ch === '>') return '&gt;';
    if (ch === '"') return '&quot;';
    return '&#39;';
  });
}

export function normalizeStatus(raw) {
  const data = raw && typeof raw === 'object' ? raw : {};
  const statusKey = typeof data.status === 'string' && Object.prototype.hasOwnProperty.call(STATUS_LABELS, data.status)
    ? data.status
    : 'unknown';
  return {
    status: statusKey,
    available: data.available === true && statusKey === 'available',
    path: String(data.path || ''),
    source: String(data.source || ''),
    message: String(data.message || ''),
    candidates: Array.isArray(data.candidates)
      ? data.candidates.map((item) => ({
        path: String((item && item.path) || ''),
        source: String((item && item.source) || ''),
      }))
      : [],
  };
}

export function statusFromEnvelope(body) {
  if (body && body.ok === false) {
    const error = body.error || {};
    const message = typeof error === 'object' && error.message ? error.message : '状态检测失败';
    return {
      status: 'unknown',
      available: false,
      path: '',
      source: '',
      message: String(message),
      candidates: [],
    };
  }
  return normalizeStatus(body && body.data);
}

export function statusFromError(error) {
  const message = (error && error.message) ? error.message : (error || '状态检测失败');
  return {
    status: 'unknown',
    available: false,
    path: '',
    source: '',
    message: String(message),
    candidates: [],
  };
}

export function renderStatusBody(state) {
  if (state && state.loading === true) {
    return '<div class="spss-engine-status spss-engine-status-loading">'
      + '<p class="spss-engine-status-line">'
      + '<span class="spss-engine-badge spss-engine-badge-unknown">检测中</span>'
      + '<span class="spss-engine-path">正在检测 SPSS 可用性…</span></p>'
      + '</div>';
  }
  const info = normalizeStatus(state);
  const label = STATUS_LABELS[info.status] || STATUS_LABELS.unknown;
  return `<div class="spss-engine-status spss-engine-status-${escapeHtml(info.status)}">`
    + '<p class="spss-engine-status-line">'
    + `<span class="spss-engine-badge spss-engine-badge-${escapeHtml(info.status)}">${escapeHtml(label)}</span>`
    + `<span class="spss-engine-path" data-spss-engine-path>${escapeHtml(info.path || '（未配置路径）')}</span>`
    + '</p>'
    + `<p class="spss-engine-message" data-spss-engine-status-message>${escapeHtml(info.message)}</p>`
    + (info.source
      ? `<p class="spss-engine-meta">来源：${escapeHtml(info.source)}</p>`
      : '')
    + '</div>';
}

export function renderDownloadLinks() {
  return '<ul class="spss-engine-links" data-spss-engine-links>'
    + '<li>Windows：<a href="' + escapeHtml(WINDOWS_DOWNLOAD_URL) + '" target="_blank" rel="noopener noreferrer">'
    + escapeHtml(WINDOWS_DOWNLOAD_URL) + '</a></li>'
    + '<li>Mac：<a href="' + escapeHtml(MAC_DOWNLOAD_URL) + '" target="_blank" rel="noopener noreferrer">'
    + escapeHtml(MAC_DOWNLOAD_URL) + '</a></li>'
    + '</ul>';
}

export function renderSpssSettings(state = { loading: true }) {
  return `<section class="spss-engine-settings" data-spss-engine-settings>
  <h3 class="spss-engine-title">SPSS 外部引擎</h3>
  <p class="spss-engine-desc">LC50 probit（spss_probit）调用本机 SPSS 的 production 模式；本页只检测 SPSS 是否可用，不上传数据，也不会自动下载或抓取下方链接。</p>
  <div class="spss-engine-card" data-spss-engine-status>${renderStatusBody(state)}</div>
  <div class="spss-engine-row">
    <button type="button" class="spss-engine-btn" data-spss-engine-refresh>重新检测</button>
  </div>
  <div class="spss-engine-card">
    <h4 class="spss-engine-subtitle">SPSS 下载途径（仅展示链接）</h4>
    ${renderDownloadLinks()}
    <p class="spss-engine-meta">安装后可设置环境变量 TOXLIB_SPSS_EXE（兼容 SPSS_EXE）指向 stats.exe；未设置时按默认安装路径查找。</p>
  </div>
</section>`;
}
