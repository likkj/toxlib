/* 项目信息视图（b-522） */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'project',
  sectionId: 'view-project',
  titleCode: 'shell.view.project',
  glossary: [
    'shell.project.study_id', 'shell.project.title', 'shell.project.purpose',
    'shell.project.compound', 'shell.project.subject',
  ],
  restorable: true,
  onShow(tab, host) {
    host.renderProject();
  },
  statusText(ctx) {
    const id = ctx.shell.projectData ? ctx.shell.projectData.study_id : '';
    return `${ctx.term('shell.project.study_id', '研究编号')}：${id || '—'}`;
  },
  tree: {
    kind: 'info',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
