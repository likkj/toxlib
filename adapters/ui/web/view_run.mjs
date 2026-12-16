/* 单次运行详情视图（b-522）：共享 DOM，标签身份 = run id（由 openTab 的 key 选项携带）。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'run',
  sectionId: 'view-run',
  titleCode: 'shell.view.run',
  glossary: [
    'run', 'run.id', 'run.artifact', 'shell.overview.run_status',
    'shell.overview.run_summary', 'shell.overview.run_calc',
    'shell.overview.run_consistent', 'run.stale', 'run.tool_version',
    'run.command',
  ],
  onShow(tab, host) {
    host.renderRunDetail(tab);
  },
  statusText(ctx) {
    const tab = ctx.shell.tabs.find((item) => item.id === ctx.shell.activeTabId);
    return `${ctx.term('shell.view.runs', '运行记录')}：${tab ? tab.title : '—'}`;
  },
}, { builtin: true });
