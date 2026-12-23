/* spss-engine 插件前端入口（b-1413）。
 *
 * 只注册设置面板（registerSettingsPanel）：设置页左栏「核心插件」→
 * 「SPSS 引擎设置」（id 'spss-engine.settings'）。面板显示 SPSS 可用性检测结果
 * （可用 / 未找到 / 不可执行 + 可读提示），「重新检测」走插件自有路由
 * GET /api/plugins/spss-engine/status；下载途径只以 <a> 静态链接展示，不发起
 * 任何抓取 / 下载 / 预取请求。只用宿主 CSS 变量与 .spss-engine-* 类名。
 */
import { registerSettingsPanel } from '/plugin_api.mjs';
import {
  SETTINGS_PANEL_ID,
  STATUS_PATH,
  renderSpssSettings,
  renderStatusBody,
  statusFromEnvelope,
  statusFromError,
} from './spss_settings.mjs';

const CSS_HREF = '/plugins/spss-engine/web/style.css';

function ensureStyle() {
  if (typeof document === 'undefined' || !document.head || typeof document.querySelector !== 'function') return;
  if (document.querySelector('link[data-spss-engine-css]')) return;
  const link = document.createElement('link');
  link.rel = 'stylesheet';
  link.href = CSS_HREF;
  link.setAttribute('data-spss-engine-css', '1');
  document.head.appendChild(link);
}

ensureStyle();

function renderPanel() {
  return renderSpssSettings({ loading: true });
}

function bindPanel(el, ctx) {
  let disposed = false;
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const statusNode = () => el.querySelector('[data-spss-engine-status]');
  const paint = (state) => {
    const host = statusNode();
    if (!host) return;
    host.innerHTML = renderStatusBody(state);
  };
  const refresh = async () => {
    paint({ loading: true });
    try {
      const options = controller ? { signal: controller.signal } : undefined;
      const body = await ctx.api(STATUS_PATH, options);
      if (disposed) return;
      paint(statusFromEnvelope(body));
    } catch (error) {
      if (disposed) return;
      if (error && error.name === 'AbortError') return;
      paint(statusFromError(error));
    }
  };
  const button = el.querySelector('[data-spss-engine-refresh]');
  const onClick = () => { refresh(); };
  if (button) button.addEventListener('click', onClick);
  refresh();
  return () => {
    disposed = true;
    if (controller) controller.abort();
    if (button) button.removeEventListener('click', onClick);
  };
}

registerSettingsPanel({
  id: SETTINGS_PANEL_ID,
  title: 'SPSS 引擎设置',
  order: 30,
  render: renderPanel,
  mounted: bindPanel,
});
