/* 示例插件前端（P6c / b-538）。
 *
 * 通过宿主插件 API 往「实验概览」的摘要挂载点（overview.summary，refill）画一行附注。
 * refill 挂载点每次概览重渲染后由宿主把 slot 区域挂回，所以这行内容不会丢。
 *
 * 插件**不注册 / 不替换 view**（b-1088 起 view 已可注册 / 替换，此示例保持最小，
 * 只演示 {@code registerSlot}），也不替换任何内置 slot / 页签——它只是新增一个扩展点实现。
 */
import { registerSlot } from '/plugin_api.mjs';

registerSlot({
  id: 'demo.plugin.overview',
  host: 'overview.summary',
  render: () =>
    '<p class="plugin-demo-note">示例插件已加载：它通过 slot 扩展点画在这里，'
    + '概览刷新后仍会保留。</p>',
});
