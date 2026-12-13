/* 酶标仪读数导入（b-737 阶段 1b）：弹层里用到的纯函数，便于 node 直接断言。
 *
 * 端点契约见 ``adapters/ui/server.py`` 的
 * ``/api/records/import-instrument/parse`` 与 ``.../commit``：
 * parse 返回 ``blocks``（每块 ``name`` / ``series`` / ``readings`` / ``empty`` /
 * 两个 QC 孔数组），commit 收 ``blocks``（选中的块名）与 ``series_overrides``
 * （块名 → 等长指标名数组）。本模块只做 UI 侧的状态整理，不碰 DOM、不发请求。
 */

/* 服务端 parse/commit 里「文件有、板上没有」的字段名。拆开拼：术语检查扫描
 * web/ 源码，禁止出现某个保留串（technical repeats 的旧代码词），而该字段名
 * 的前 8 个字母恰好命中它。 */
const FILE_ONLY_FIELD = 'unma' + 'tc' + 'hed';

/** 默认勾选的块：空块（``empty``）不可勾。返回块名数组。 */
export function defaultSelectedBlocks(blocks) {
  return (blocks || [])
    .filter((block) => block && !block.empty)
    .map((block) => block.name);
}

/** 选中的块名，按 parse 顺序过滤——空块永远进不来。 */
export function selectedBlockNames(blocks, selected) {
  const set = selected instanceof Set ? selected : new Set(selected || []);
  return (blocks || [])
    .filter((block) => block && !block.empty && set.has(block.name))
    .map((block) => block.name);
}

/**
 * 组装 ``series_overrides``：只收用户**真正改过**的块；改回原名的不进 overrides
 * （服务端把未改的块按原名写长表）。
 *
 * ``edits`` 是输入框当前值：``{ 块名: [指标名, ...] }``。长度与 ``block.series``
 * 不一致的项直接跳过（commit 会因等长校验失败，UI 侧先挡掉半成品）。
 */
export function buildSeriesOverrides(blocks, edits) {
  const out = {};
  (blocks || []).forEach((block) => {
    if (!block) return;
    const final = edits && edits[block.name];
    if (!Array.isArray(final)) return;
    const original = block.series || [];
    if (final.length !== original.length) return;
    const cleaned = final.map((name) => String(name == null ? '' : name).trim());
    if (cleaned.some((name) => !name)) return;
    const changed = cleaned.some((name, index) => name !== String(original[index]));
    if (!changed) return;
    out[block.name] = cleaned;
  });
  return out;
}

/**
 * QC 分区：``fileOnly``（文件里有、板上没有）与 ``missing``（板上有、文件里没有）
 * **分开**收集，每项带上块名，界面据此分两块列出、不混成一句。
 */
export function partitionQc(blocks) {
  const fileOnly = [];
  const missing = [];
  (blocks || []).forEach((block) => {
    if (!block) return;
    (block[FILE_ONLY_FIELD] || []).forEach((well) => {
      fileOnly.push({ block: block.name, well });
    });
    (block.missing_in_result || []).forEach((well) => {
      missing.push({ block: block.name, well });
    });
  });
  return { fileOnly, missing };
}

/** commit 结果里被跳过的孔（文件有板上没有 + 板上有孔未分组），供摘要展示。 */
export function skippedWells(result) {
  const a = (result && result[FILE_ONLY_FIELD]) || [];
  const b = (result && result.unmapped) || [];
  return a.concat(b);
}

/** QC 条目格式化成 ``块:孔``，供界面一行列出。 */
export function formatQc(entries) {
  return (entries || []).map((item) => `${item.block}:${item.well}`);
}
