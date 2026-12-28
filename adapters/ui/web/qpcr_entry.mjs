/* qPCR 录入的共享数据层（b-638）。
 *
 * 中立模块：只做「导入仪器文件 → /api/qpcr/compute → /api/records/add」与
 * 读回，不含模块级 view 单例、不碰 DOM。实验记录层（records.js）的 qPCR
 * 录入面板与 qPCR 分析视图（qpcr.js）都从这里取；记录层**不** import
 * qpcr.js，避免共享它的模块级 view.exp（test_tree_steps.py 的既有约束）。
 */

export const DEFAULT_REFERENCE_GENES = ['GAPDH', 'RPL13'];
/** 技术重复聚合口径的机器码；显示名走 options.json 的 ``qpcr.tech_agg``（b-908）。 */
export const TECH_AGG_OPTIONS = ['ct_then_dct'];

/** 录入面板状态（UI 视图，不落库）。 */
export function createEntryState() {
  return {
    experiment: '',
    plate: '',
    plates: [],
    groups: [],
    genePool: [],
    referenceGenes: new Set(DEFAULT_REFERENCE_GENES),
    calibrator: '',
    techAgg: 'ct_then_dct',
    importPath: '',
    results: null,
    boardWells: {},
    selectedWell: '',
    busy: false,
    /* 从已存记录读回时为 true；用户重新导入/计算后为 true（口径见 recomputed）。 */
    fromRecord: false,
    recomputed: false,
    loadedExp: '',
    loadedPlate: null,
  };
}

export function entrySpec(state) {
  return {
    reference_genes: [...state.referenceGenes],
    tech_repeat_agg: state.techAgg,
    calibrator: state.calibrator || null,
  };
}

/** 系统文件对话框选仪器结果文件；取消返回空串。 */
export async function chooseQpcrFile(app, project) {
  const body = await app.api(
    '/api/dialog/files',
    app.postOptions({
      purpose: 'qpcr',
      initial: project || undefined,
    }),
  );
  const paths = (body.data && body.data.paths) || [];
  return paths.length ? paths[0] : '';
}

/** 调服务端算 ΔCt / ΔΔCt / 相对表达量，返回 qpcr-results dict。 */
export async function computeQpcr(app, { project, exp, plate, file, state }) {
  const payload = {
    file,
    path: project,
    exp,
    spec: entrySpec(state),
  };
  if (plate) payload.plate = plate;
  const body = await app.api('/api/qpcr/compute', app.postOptions(payload));
  return body.data;
}

/** 已保存的 qPCR 记录（按实验过滤）。 */
export async function loadQpcrRecords(app, project, exp) {
  if (!project || !exp) return [];
  try {
    const body = await app.api(
      app.withQuery('/api/records', { path: project, exp, kind: 'qpcr' }),
    );
    return (body.data || []).filter((item) => item.kind === 'qpcr');
  } catch (err) {
    return [];
  }
}

/** 读回一条记录的 qpcr_results（服务端由长表还原）。 */
export async function fetchQpcrRecord(app, project, recordId) {
  const body = await app.api(
    app.withQuery('/api/record', {
      path: project,
      record_id: recordId,
      preview: 0,
    }),
  );
  return body.data || {};
}

/** /api/qpcr/state：实验 + 挂板列表（含板名）。 */
export async function loadQpcrExperimentStates(app, project) {
  const body = await app.api(app.withQuery('/api/qpcr/state', { path: project }));
  return (body.data && body.data.experiments) || [];
}

/** /api/board：设计侧孔位与组（校准组下拉、参考基因池）。 */
export async function loadQpcrDesign(app, { project, exp, plate }) {
  const body = await app.api(
    app.withQuery('/api/board', {
      path: project,
      exp,
      plate: plate || undefined,
    }),
  );
  const data = body.data || {};
  const wells = (data && data.wells) || [];
  return {
    design: data,
    boardWells: Object.fromEntries(wells.map((well) => [well.well, well])),
  };
}
