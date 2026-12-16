/* 素材列表视图（b-522） */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'assets',
  sectionId: 'view-assets',
  titleCode: 'shell.view.assets',
  glossary: ['shell.project.assets', 'shell.list.file'],
  onShow(tab, host) {
    host.renderAssetList();
  },
  statusText(ctx) {
    const count = ((ctx.shell.projectData && ctx.shell.projectData.assets) || []).length;
    return `${ctx.term('shell.view.assets', '素材列表')}：${count} 个`;
  },
  tree: {
    kind: 'asset',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
