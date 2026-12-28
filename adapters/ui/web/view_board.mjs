/* 板编辑器视图（b-522）：多标签按 exp/plate 记身份，切回时恢复那块板。 */
import { term, msg } from './app.js';
import { registerView } from './view_registry.mjs';

registerView({
  id: 'board',
  sectionId: 'view-board',
  titleCode: 'shell.view.board',
  glossary: [
    'plate.id', 'well', 'plate.group', 'plate.segment', 'plate.segment_notes',
    'group.name', 'group.alias', 'group.attribute', 'group.direction',
    'group.order_within_group', 'group.type', 'replicate_index', 'bio_repeats',
    'group.tech_repeats', 'shell.design.groups', 'on_conflict',
  ],
  habits: [
    'habit.board.select',
    'habit.board.segment_edit',
    'habit.board.copy_paste',
    'habit.board.undo_redo',
    'habit.board.delete',
    'habit.board.focus',
    'habit.board.row_col',
    'habit.board.context',
  ],
  tool: {
    order: 3,
    labelCode: 'shell.tool.board',
    needsProject: true,
    needsExperiment: true,
  },
  actions: [{ action: 'focus-grid', after: 'focusGrid' }],
  onShow(tab, host) {
    host.updateBoardTitle();
    host.app.refreshBoard();
  },
  statusText(ctx) {
    const el = ctx.$('selection-count');
    const count = el ? el.textContent : term('view_board.l27_0');
    const assigned = (ctx.app.state.groups || []).reduce(
      (total, group) => total + (group.members || []).length,
      0,
    );
    return assigned ? msg('view_board.l32_0', { count: count, assigned: assigned }) : count;
  },
  restoreEditor({ last, board }, host) {
    if (last !== 'board') return false;
    const expId = board && board.exp;
    const plateId = board && board.plate;
    if (expId && plateId && host.app.state.exps.some((exp) => exp.exp_id === expId)) {
      return host.openBoard(expId, plateId).then(() => true);
    }
    if (host.app.state.exp && host.app.state.plate) {
      return host.openBoard(host.app.state.exp, host.app.state.plate).then(() => true);
    }
    return false;
  },
  needsRestore(tab, ctx) {
    return Boolean(
      tab.exp &&
        (tab.exp !== ctx.app.state.exp || (tab.plate || null) !== (ctx.app.state.plate || null)),
    );
  },
  restore(tab, host) {
    return host.app.activateExperiment(tab.exp, tab.plate || null);
  },
  tree: {
    kind: 'plate',
    kinds: ['unlinked_plate'],
    activate(node, host) {
      if (node.kind === 'unlinked_plate' && !node.expId) {
        return host.openUnlinkedPlate(node.plateId, { forceNew: host.forceNew });
      }
      return host.openBoard(node.expId, node.plateId, { forceNew: host.forceNew });
    },
  },
}, { builtin: true });
