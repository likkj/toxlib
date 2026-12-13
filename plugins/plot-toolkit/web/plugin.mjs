/* 内置绘图插件前端（b-882 / b-885）。
 *
 * 只在分析视图的页内挂载点（analysis.content）加一行说明：绘图由后端出 SVG。
 * 已注册箱线图与折线图；宿主的分析对话框接线在 adapters/ui/web/analysis.js 的
 * 「绘图」分组。插件这里不 import 宿主内部模块，也不碰 document。
 */
import { registerSlot } from '/plugin_api.mjs';

registerSlot({
  id: 'plot-toolkit.methods',
  host: 'analysis.content',
  render: () =>
    '<section class="analysis-plugin-note">'
    + '<h3>绘图</h3>'
    + '<p class="muted">本插件已注册 <code>boxplot</code>（箱线图，可叠加原始点）与 '
    + '<code>line_chart</code>（折线图，可选 SD / SEM 误差线与原始点）。'
    + '图由后端生成 SVG，前端直接展示。</p>'
    + '</section>',
});
