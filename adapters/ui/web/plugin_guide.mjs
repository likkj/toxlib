/* 对外规范《插件制作指南》的下载入口（b-610）。
 *
 * 「参考」菜单、参考视图目录、设置 → 插件 三处共用同一个服务端端点，
 * 不复制文件、不做 markdown 渲染：拿到的是服务端磁盘上的 UTF-8 原文 .md。
 */
export const PLUGIN_GUIDE_URL = '/api/reference/guide';
export const PLUGIN_GUIDE_FILENAME = '插件制作指南.md';

/** 触发一次真实文件下载（服务端已设 Content-Disposition）。 */
export function downloadPluginGuide() {
  const link = document.createElement('a');
  link.href = PLUGIN_GUIDE_URL;
  link.download = PLUGIN_GUIDE_FILENAME;
  link.rel = 'noopener';
  document.body.appendChild(link);
  link.click();
  link.remove();
}
