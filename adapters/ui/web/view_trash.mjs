/* 回收站视图（b-799）：项目回收站，可恢复；「删除所选」送系统回收站。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'trash',
  sectionId: 'view-trash',
  titleCode: 'shell.view.trash',
  glossary: ['shell.view.trash', 'shell.trash.item', 'shell.trash.status', 'shell.trash.system'],
  tool: { order: 9, labelCode: 'shell.tool.trash', needsProject: true },
  onShow(tab, host) {
    host.renderTrashList();
  },
  statusText(ctx) {
    return ctx.term('shell.view.trash', '回收站');
  },
  tree: {
    kind: 'trash',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
