/* 空视图（b-522）：关闭最后一个标签时的兜底，无渲染回调。 */
import { registerView } from './view_registry.mjs';

registerView({
  id: 'empty',
  sectionId: 'view-empty',
  titleCode: 'shell.view.empty',
  persistEditor: false,
}, { builtin: true });
