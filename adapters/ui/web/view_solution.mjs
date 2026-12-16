/* 溶液配制视图（b-522）：树「试剂」分组下的常驻入口。 */
import { registerView, statusCode } from './view_registry.mjs';

registerView({
  id: 'solution',
  sectionId: 'view-solution',
  titleCode: 'shell.view.solution',
  glossary: [
    'solution.conc', 'solution.volume', 'solution.solute', 'solution.mw',
    'solution.density', 'solution.purity', 'solution.state',
    'shell.reagents.kind.stock', 'solution.steps', 'solution.result.fill_to',
    'solution.result.factor', 'solution.result.cumulative', 'solution.solvent',
    'solution.diluent',
  ],
  tool: {
    order: 0,
    labelCode: 'shell.tool.solution',
    needsProject: true,
  },
  actions: [{ action: 'solution' }],
  onShow(tab, host) {
    host.solutionView.open();
  },
  statusText: statusCode('shell.view.solution'),
  tree: {
    kind: 'solution_entry',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
