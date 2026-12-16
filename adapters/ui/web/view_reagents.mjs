/* 试剂列表视图（b-522）：树里「试剂」分组下的叶子节点都在这里打开。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'reagents',
  sectionId: 'view-reagents',
  titleCode: 'shell.view.reagents',
  glossary: [
    'shell.reagents.kind', 'shell.reagents.kind.stock',
    'shell.reagents.kind.working', 'shell.reagents.source',
    'shell.reagents.batch', 'shell.reagents.prepared_on',
    'shell.reagents.expires_on', 'shell.reagents.conc',
    'shell.reagents.solvent', 'shell.reagents.volume',
  ],
  tool: {
    order: 7,
    labelCode: 'shell.tool.reagents',
    needsProject: true,
  },
  onShow(tab, host) {
    host.renderReagentList();
  },
  statusText(ctx) {
    const count = ((ctx.shell.projectData && ctx.shell.projectData.reagents) || []).length;
    return `${ctx.term('shell.view.reagents', '试剂列表')}：${count} 项`;
  },
  tree: {
    kind: 'reagent',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
