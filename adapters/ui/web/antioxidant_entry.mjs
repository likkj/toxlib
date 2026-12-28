/* 抗氧化酶活性面板的纯逻辑（b-1550）。
 *
 * 中立模块：只做参数 / 对照角色 / 指标识别 / 结果行提取，不碰 DOM、不发请求。
 * 实验记录页（records.js）的 antioxidant_enzyme 面板与测试都从这里取。
 */

export const ASSAY_ORDER = ['BCA', 'MDA', 'SOD', 'GPx', 'CAT'];

/** 参数默认值：按分析工作簿口径（面板每个参数都留可自定义输入框）。 */
export const PARAM_DEFAULTS = Object.freeze({
  BCA: Object.freeze({
    sample_volume_ul: 5,
    total_volume_ul: 20,
    dilution_factor: 1,
  }),
  MDA: Object.freeze({
    sample_volume_ul: 100,
    dilution_factor: 1,
  }),
  SOD: Object.freeze({
    sample_volume_ul: 20,
    total_volume_ml: 0.2,
    dilution_factor: 2,
  }),
  GPx: Object.freeze({
    sample_volume_ul: 3,
    total_volume_ml: 0.2,
    dilution_factor: 1,
    incubation_min: 25,
    epsilon_per_uM_cm: 0.0136,
    path_length_cm: 0.552,
  }),
  CAT: Object.freeze({
    sample_volume_ul: 5,
    reaction_min: 5,
    dilution_factor: 250,
  }),
});

/** 每个指标的参数输入框定义（key / labelCode / unit / step / min / required）。 */
export const PARAM_FIELDS = Object.freeze({
  BCA: Object.freeze([
    Object.freeze({ key: 'sample_volume_ul', labelCode: 'records.antiox.param.sample_volume_ul', unit: 'µl', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'total_volume_ul', labelCode: 'records.antiox.param.total_volume_ul', unit: 'µl', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'dilution_factor', labelCode: 'records.antiox.param.dilution_factor', unit: '', step: 0.1, min: 0.01, required: true }),
  ]),
  MDA: Object.freeze([
    Object.freeze({ key: 'sample_volume_ul', labelCode: 'records.antiox.param.sample_volume_ul', unit: 'µl', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'dilution_factor', labelCode: 'records.antiox.param.dilution_factor', unit: '', step: 0.1, min: 0.01, required: true }),
  ]),
  SOD: Object.freeze([
    Object.freeze({ key: 'sample_volume_ul', labelCode: 'records.antiox.param.sample_volume_ul', unit: 'µl', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'total_volume_ml', labelCode: 'records.antiox.param.total_volume_ml', unit: 'ml', step: 0.01, min: 0.001, required: true }),
    Object.freeze({ key: 'dilution_factor', labelCode: 'records.antiox.param.dilution_factor', unit: '', step: 0.1, min: 0.01, required: true }),
  ]),
  GPx: Object.freeze([
    Object.freeze({ key: 'sample_volume_ul', labelCode: 'records.antiox.param.sample_volume_ul', unit: 'µl', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'total_volume_ml', labelCode: 'records.antiox.param.total_volume_ml', unit: 'ml', step: 0.01, min: 0.001, required: true }),
    Object.freeze({ key: 'dilution_factor', labelCode: 'records.antiox.param.dilution_factor', unit: '', step: 0.1, min: 0.01, required: true }),
    Object.freeze({ key: 'incubation_min', labelCode: 'records.antiox.param.incubation_min', unit: 'min', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'epsilon_per_uM_cm', labelCode: 'records.antiox.param.epsilon_per_uM_cm', unit: '', step: 0.0001, min: 0.0001, required: true }),
    Object.freeze({ key: 'path_length_cm', labelCode: 'records.antiox.param.path_length_cm', unit: 'cm', step: 0.001, min: 0.001, required: true }),
  ]),
  CAT: Object.freeze([
    Object.freeze({ key: 'sample_volume_ul', labelCode: 'records.antiox.param.sample_volume_ul', unit: 'µl', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'reaction_min', labelCode: 'records.antiox.param.reaction_min', unit: 'min', step: 1, min: 0.1, required: true }),
    Object.freeze({ key: 'dilution_factor', labelCode: 'records.antiox.param.dilution_factor', unit: '', step: 1, min: 0.01, required: true }),
    Object.freeze({ key: 'k', labelCode: 'records.antiox.param.k', unit: '', step: 0.01, min: null, required: false }),
    Object.freeze({ key: 'b', labelCode: 'records.antiox.param.b', unit: '', step: 0.01, min: null, required: false }),
  ]),
});

/** 对照角色（带 ? 表示可选）。BCA/MDA 的空白为可选扣减。 */
export const CONTROL_ROLES = Object.freeze({
  BCA: Object.freeze(['blank?']),
  MDA: Object.freeze(['blank?']),
  SOD: Object.freeze(['blank1', 'blank2', 'blank3?']),
  GPx: Object.freeze(['blank']),
  CAT: Object.freeze(['blank']),
});

/** 标准曲线规格（无标曲的指标为 null）。 */
export const STANDARD_SPEC = Object.freeze({
  BCA: Object.freeze({ points: Object.freeze([0, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5]), unit: 'mg/mL' }),
  MDA: Object.freeze({ points: Object.freeze([1, 2, 5, 10, 20, 50]), unit: 'µM' }),
  CAT: Object.freeze({ points: Object.freeze([0, 0.0025, 0.005, 0.01, 0.015]), unit: 'µmol' }),
  SOD: null,
  GPx: null,
});

/** 结果单位（与后端描述符一致；仅用于展示兜底）。 */
export const ASSAY_UNITS = Object.freeze({
  BCA: 'mg/mL',
  MDA: 'µmol/mg 蛋白',
  SOD: 'U/mg 蛋白',
  GPx: 'U/mg 蛋白',
  CAT: 'units/mg 蛋白',
});

export function canonicalAssay(value) {
  const text = String(value == null ? '' : value).trim();
  if (!text) return '';
  return ASSAY_ORDER.find((name) => name.toLowerCase() === text.toLowerCase()) || '';
}

export function roleKey(role) {
  return String(role || '').replace(/\?$/, '');
}

export function roleOptional(role) {
  return String(role || '').endsWith('?');
}

export function controlRolesForAssay(assay) {
  const canonical = canonicalAssay(assay);
  return (CONTROL_ROLES[canonical] || []).map((role) => ({
    role: roleKey(role),
    optional: roleOptional(role),
  }));
}

export function paramDefaultsForAssay(assay) {
  const canonical = canonicalAssay(assay);
  return { ...(PARAM_DEFAULTS[canonical] || {}) };
}

export function paramFieldsForAssay(assay) {
  const canonical = canonicalAssay(assay);
  return (PARAM_FIELDS[canonical] || []).map((field) => ({ ...field }));
}

/** 指标识别：板 assay → 块名/程序名/series 含指标名 → 波长映射。 */
export function detectAssay({ plateAssay, block, meta } = {}) {
  const fromPlate = canonicalAssay(plateAssay);
  if (fromPlate) return fromPlate;
  const info = meta || {};
  const texts = [];
  if (block) {
    texts.push(String(block.name || ''));
    (block.series || []).forEach((series) => texts.push(String(series || '')));
  }
  texts.push(String(info.program || ''));
  for (const text of texts) {
    const upper = text.toUpperCase();
    for (const key of ASSAY_ORDER) {
      if (upper.includes(key.toUpperCase())) return key;
    }
  }
  const byWavelength = { 562: 'BCA', 450: 'SOD', 520: 'CAT', 412: 'GPx', 532: 'MDA' };
  const candidates = [];
  (info.wavelengths || []).forEach((item) => candidates.push(String(item)));
  if (block) (block.series || []).forEach((series) => candidates.push(String(series || '')));
  for (const text of candidates) {
    const match = text.match(/(\d{3})/);
    if (match && byWavelength[Number(match[1])]) return byWavelength[Number(match[1])];
  }
  return '';
}

function cleanNumber(value) {
  if (value === null || value === undefined) return '';
  const text = String(value).trim();
  return text;
}

/** 从面板状态组装 compute / commit 载荷参数部分。 */
export function buildComputePayload(state) {
  const source = state || {};
  const assay = canonicalAssay(source.assay) || String(source.assay || '');
  const rawParams = (source.params && source.params[assay]) || source.params || {};
  const params = {};
  (PARAM_FIELDS[assay] || []).forEach((field) => {
    const value = rawParams[field.key];
    const text = cleanNumber(value);
    if (text !== '' && Number.isFinite(Number(text))) params[field.key] = Number(text);
  });
  const controlGroups = {};
  const rawControlGroups = source.controlGroups || {};
  (CONTROL_ROLES[assay] || []).forEach((entry) => {
    const key = roleKey(entry);
    const value = rawControlGroups[key];
    if (value) controlGroups[key] = value;
  });
  const standardConcentrations = {};
  Object.keys(source.standardConcentrations || {}).forEach((group) => {
    const text = cleanNumber(source.standardConcentrations[group]);
    if (text !== '' && Number.isFinite(Number(text))) standardConcentrations[group] = Number(text);
  });
  // b-1554：吸光度只从原始数据文件读取，不再产出 controls（手填 OD）。
  const payload = {
    assay,
    params,
    control_groups: controlGroups,
    standard_concentrations: standardConcentrations,
  };
  if (source.block) payload.block = String(source.block);
  if (source.proteinRecordId) payload.protein_record_id = String(source.proteinRecordId);
  return payload;
}

/** 从长表行里提取某指标的结果行（series 大小写不敏感匹配）。 */
export function extractAssayResults(rows, assay) {
  const canonical = canonicalAssay(assay);
  const target = (canonical || String(assay || '')).toUpperCase();
  const out = [];
  (Array.isArray(rows) ? rows : []).forEach((row) => {
    if (!row) return;
    if (String(row.series || '').trim().toUpperCase() !== target) return;
    const value = row.value === null || row.value === undefined || row.value === ''
      ? null
      : Number(row.value);
    out.push({
      group: String(row.group || ''),
      value: Number.isFinite(value) ? value : null,
      unit: String(row.unit || ''),
      note: String(row.note || ''),
    });
  });
  return out;
}

/** 警告列表归一成字符串数组（兼容对象形态）。 */
export function formatWarnings(warnings) {
  if (!warnings) return [];
  const list = Array.isArray(warnings) ? warnings : [warnings];
  return list
    .map((item) => {
      if (item === null || item === undefined) return '';
      if (typeof item === 'string') return item;
      if (typeof item === 'object') {
        return String(item.message || item.msg || item.text || JSON.stringify(item));
      }
      return String(item);
    })
    .filter((text) => Boolean(text));
}

/** SC 组从 parse 结果里按组名汇总（用于标准曲线输入框）。 */
export function collectStandardGroups(parsed, blockName) {
  const blocks = (parsed && parsed.blocks) || [];
  const block = blockName
    ? blocks.find((item) => item.name === blockName)
    : (blocks.find((item) => !item.empty) || blocks[0]);
  const groups = [];
  const seen = new Set();
  ((block && block.matched) || []).forEach((item) => {
    if (item.group_type !== 'SC') return;
    const label = String(item.group || '');
    if (!label || seen.has(label)) return;
    seen.add(label);
    groups.push({ group: label, dilution: item.dilution });
  });
  return groups;
}

/* ── b-1554：多导入项纯函数（每条记录可有多份导入，每项独立计算） ── */

/** 新建一个导入项状态（defaults 可覆盖）。 */
export function createImportItem(overrides) {
  const source = overrides || {};
  const params = {};
  Object.keys(source.params || {}).forEach((key) => {
    params[key] = source.params[key];
  });
  const standardConcentrations = {};
  Object.keys(source.standardConcentrations || {}).forEach((key) => {
    standardConcentrations[key] = source.standardConcentrations[key];
  });
  const controlGroups = {};
  Object.keys(source.controlGroups || {}).forEach((key) => {
    controlGroups[key] = source.controlGroups[key];
  });
  return {
    key: source.key || '',
    name: source.name || '',
    file: source.file || '',
    plate: source.plate || '',
    assay: source.assay || '',
    block: source.block || '',
    parsed: source.parsed || null,
    blocks: Array.isArray(source.blocks) ? source.blocks.slice() : [],
    params,
    standardConcentrations,
    controlGroups,
    proteinRecordId: source.proteinRecordId || '',
    boardGroups: Array.isArray(source.boardGroups) ? source.boardGroups.slice() : [],
    boardGroupsPlate: source.boardGroupsPlate || '',
    computed: source.computed || null,
    savedResults: source.savedResults || null,
    wells: source.wells || null,
    wellActivities: source.wellActivities || null,
    wellInfo: source.wellInfo || null,
    qc: source.qc || null,
    formula: source.formula || '',
    status: source.status || '',
    error: source.error || '',
    busy: Boolean(source.busy),
    collapsed: source.collapsed !== undefined ? Boolean(source.collapsed) : false,
    selectedWell: source.selectedWell || '',
    selectedWells: Array.isArray(source.selectedWells) ? source.selectedWells.slice() : [],
    designSvg: source.designSvg !== undefined ? source.designSvg : null,
    statusSvg: source.statusSvg !== undefined ? source.statusSvg : null,
    statusLegend: Array.isArray(source.statusLegend) ? source.statusLegend.slice() : [],
    boardsLoading: false,
    boardLoadedFor: source.boardLoadedFor || '',
  };
}

/** 下一个默认导入名（导入1、导入2…，避开已有名称）。 */
export function nextImportName(items) {
  const names = new Set(
    (Array.isArray(items) ? items : [])
      .map((item) => String((item && item.name) || '').trim())
      .filter(Boolean),
  );
  for (let index = 1; ; index += 1) {
    const candidate = `导入${index}`;
    if (!names.has(candidate)) return candidate;
  }
}

/** 追加一个导入项（返回新数组）。 */
export function addImportItem(items) {
  const list = Array.isArray(items) ? items.slice() : [];
  list.push(createImportItem({ name: nextImportName(list) }));
  return list;
}

/** 上移 / 下移导入项（delta=-1/+1）；越界原样返回新数组。 */
export function moveImportItem(items, index, delta) {
  const list = Array.isArray(items) ? items.slice() : [];
  const target = index + delta;
  if (index < 0 || index >= list.length || target < 0 || target >= list.length) {
    return list;
  }
  const swapped = list[index];
  list[index] = list[target];
  list[target] = swapped;
  return list;
}

/** 删除导入项（返回新数组）。 */
export function removeImportItem(items, index) {
  const list = Array.isArray(items) ? items.slice() : [];
  if (index < 0 || index >= list.length) return list;
  list.splice(index, 1);
  return list;
}

/** 找重复导入名（没有重复返回空串）。 */
export function findDuplicateImportName(items) {
  const seen = new Set();
  for (const item of Array.isArray(items) ? items : []) {
    const name = String((item && item.name) || '').trim();
    if (!name) continue;
    if (seen.has(name)) return name;
    seen.add(name);
  }
  return '';
}

/** 校验导入名称唯一；有重复返回可读错误文案，否则空串。 */
export function validateImportNames(items) {
  const duplicated = findDuplicateImportName(items);
  return duplicated ? `导入名称重复：${duplicated}` : '';
}

/** 导入项摘要（标题栏展示用）：名称/指标/板/结果数/是否已计算。 */
export function summarizeImportItem(item, index) {
  const source = item || {};
  const results = (source.computed && source.computed.results)
    || source.savedResults
    || {};
  const computed = Boolean(
    source.computed || (source.savedResults && Object.keys(source.savedResults).length)
  );
  return {
    index,
    name: String(source.name || '').trim() || `导入${(index || 0) + 1}`,
    assay: String(source.assay || (source.computed && source.computed.assay) || ''),
    plate: String(source.plate || ''),
    resultCount: Object.keys(results || {}).length,
    computed,
  };
}

/** 导入项结果（computed.results 或已存 savedResults）。 */
export function importItemResults(item) {
  const source = item || {};
  if (source.computed && source.computed.results) return source.computed.results;
  return source.savedResults || {};
}

/** 导入项提交载荷（只发输入选择，服务端重算；不含任何客户端 OD/结果）。 */
export function buildImportPayload(item) {
  const source = item || {};
  const built = buildComputePayload(source);
  const payload = {
    name: String(source.name || '').trim(),
    file: String(source.file || ''),
    plate: String(source.plate || ''),
    assay: built.assay || '',
    params: built.params || {},
    control_groups: built.control_groups || {},
    standard_concentrations: built.standard_concentrations || {},
  };
  if (source.block) payload.block = String(source.block);
  if (source.proteinRecordId) payload.protein_record_id = String(source.proteinRecordId);
  return payload;
}

/** 从长表行 note 的「孔位=」取孔名（没有返回空串）。 */
export function parseWellFromNote(note) {
  const match = /孔位=([A-H](?:1[0-2]|[1-9]))/.exec(String(note || ''));
  return match ? match[1] : '';
}

