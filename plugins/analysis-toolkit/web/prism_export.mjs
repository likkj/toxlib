/* analysis-toolkit 前端的纯函数（b-615 / b-757）。
 *
 * 不 import 宿主模块，也不碰 document：可被 node 直接 import 做断言。
 * Prism 相关的动作名与文案只在这个插件目录里。
 */

export const ACTION_IDS = Object.freeze({
  export: 'analysis-toolkit.export',
  open: 'analysis-toolkit.open-in-prism',
});

/** 导出格式清单（b-757：只留 xlsx / prism / svg）。 */
export const EXPORT_FORMATS = Object.freeze([
  { id: 'xlsx', label: '原始数据 · xlsx' },
  { id: 'prism', label: '原始数据 · prism' },
  { id: 'svg', label: '图 · SVG' },
]);

/** 默认导出目录（项目内相对路径，可改；后端再按项目根做安全解析）。 */
export const EXPORT_DIRECTORY = 'assets/exports';

/**
 * 一次导出的数据范围：有分析时**只取该分析自己的 record_ids**。
 *
 * 宿主在 ctx 里同时发布当前勾选（recordIds）与该分析的记录（analysisRecordIds）；
 * 导出若混用两者，就会出现「xlsx 是勾选 B 的投影表、SVG 是分析 A 的图」。
 * 没有分析时才回落到当前勾选。
 */
export function exportRecordIds(context) {
  const source = context || {};
  const analysisIds = Array.isArray(source.analysisRecordIds)
    ? source.analysisRecordIds
    : [];
  if (source.analysisId && analysisIds.length) return analysisIds.slice();
  return Array.isArray(source.recordIds) ? source.recordIds.slice() : [];
}

/**
 * 取一次导出的数据行：逐条问宿主 ``/api/record``，**记录 id 来自
 * :func:`exportRecordIds`**——有分析时是该分析自己的记录，不是当前勾选。
 *
 * ``api`` 是宿主注入的请求函数（浏览器里是 ``ctx.api``）；传进来便于 node
 * 直接断言「实际请求了哪批 record_id」，锁住取数来源（b-766 乙1）。
 */
export async function loadRows(api, context) {
  const rows = [];
  for (const recordId of exportRecordIds(context)) {
    const url = `/api/record?path=${encodeURIComponent(context.project)}`
      + `&record_id=${encodeURIComponent(recordId)}`;
    const body = await api(url);
    const data = (body && body.data) || {};
    if (Array.isArray(data.rows)) rows.push(...data.rows);
  }
  return rows;
}

/** 一次导出请求体：宿主只按 action id 分发，不解析其中的工具含义。 */
export function exportPayload(context, rows, options) {
  const source = context || {};
  const opts = options || {};
  return {
    path: source.project || source.path || '',
    exp: source.exp || null,
    record_ids: exportRecordIds(source),
    shape: source.shape || 'wide',
    series: source.series || '',
    rows: (rows || []).slice(),
    format: opts.format || 'xlsx',
    directory: opts.directory || EXPORT_DIRECTORY,
    analysis_id: source.analysisId || null,
  };
}

/** 按钮可用性：没有项目、也没有可导出的记录时不发请求。 */
export function blockReason(context) {
  const source = context || null;
  if (!source || !source.project) return '先在树里打开一个项目';
  if (!exportRecordIds(source).length) return '先在下方勾选实验记录';
  return '';
}

/** SVG 可用性文案：读图结果经这里判断；``null`` 表示可用，字符串是不可用原因。 */
export function svgBlockReason(state) {
  const source = state || {};
  if (!source.analysisId) return '当前还没有分析结果：先在分析页运行一次带图的分析';
  if (source.error) return `读取当前分析的图失败：${source.error}`;
  if (!source.hasFigures) return '这次分析没有图：勾选「生成图」重跑后再导出 SVG';
  return null;
}

/** 导出成功的一句话；文件路径来自后端返回值（另存到项目外时只有绝对路径）。 */
export function resultMessage(data) {
  const source = data || {};
  const count = Number(source.count || 1);
  const where = source.file || source.absolute_path || source.name || '文件';
  if (count > 1) return `已导出 ${count} 张图：${where}`;
  return `已写入 ${where}`;
}
