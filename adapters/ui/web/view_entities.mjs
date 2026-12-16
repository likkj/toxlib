/* 化合物实体库视图（b-522） */
import { registerView } from './view_registry.mjs';
import { openPubchemGuide } from './view_reference.mjs';

let guideEntryMounted = false;

/** 导入引导入口（b-708）：列表按钮与空态链接都打开应用内弹窗。 */
function mountGuideEntry() {
  if (guideEntryMounted) return;
  guideEntryMounted = true;
  ['entities-guide', 'entities-guide-empty'].forEach((id) => {
    document.getElementById(id)?.addEventListener('click', openPubchemGuide);
  });
}

registerView({
  id: 'entities',
  sectionId: 'view-entities',
  titleCode: 'shell.view.entities',
  glossary: ['shell.entity.cas', 'shell.entity.inchikey'],
  tool: { order: 6, labelCode: 'shell.tool.entities', needsProject: true },
  restorable: true,
  onShow(tab, host) {
    mountGuideEntry();
    host.app.loadEntities();
  },
  /* b-1051：左树顶层「化合物库」入口领养 entities_entry 节点。 */
  tree: {
    kind: 'entities_entry',
    activate(node, host) {
      host.activateSelf({ forceNew: host.forceNew });
    },
  },
}, { builtin: true });
