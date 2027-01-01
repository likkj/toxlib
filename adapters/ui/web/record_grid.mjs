/* 记录录入网格（b-617）：三种 Prism 式列定义 ↔ toxlib 七字段长表的纯函数。
 *
 * 约束：本模块**不碰 document**（node --test 直接 import）。DOM 渲染、确认框、
 * 行弹层都在 records.js；这里只做模型变换、键盘落点、粘贴解析。
 *
 * 三种列定义与 core/presentation/adapters/stats_inputs/toxfig_tables.py 的
 * project_analysis_table 口径一致：
 *   list（列表）  ：列 = 组（group），行 = 重复；第一列 = 纯重复序号（1/2/3…），
 *                   不再映射 sample（b-623：用户模型里没有样本名）
 *   xy（XY）      ：行标题 = X（落 group，必须可数值化才能做 XY 分析）；
 *                   列 = 数据集（series），子列 = 重复
 *   grouped（分组）：行标题 = 第一个因素（group）；列 = 第二个因素（series，
 *                   如时间点），子列 = 重复
 * 三种形状每次只产出「一个格子 = 一行长表」。``sample`` 字段仍留在长表契约里，
 * 但网格不展示、不编辑；旧记录里已有的 sample 值经 ``gridFromRows`` 原样带进
 * 模型的隐藏字段，保存时再原样写回，不在界面上出现、也不静默清掉。
 *
 * 单位（b-618）：契约里 unit 是**每条长表行**的字段，所以网格里单位按
 * **单元格**保存（row.units[col][sub]），不是整表一个。工具栏的单位框是
 * 「批量设置所有行」的便利入口；行弹层编辑该行单位（多单位时按单元格编辑）。
 * grid.unit 只是工具栏输入框的当前文本，不参与写入。
 */
import { term, msg } from './app.js';

export const GRID_SHAPE_IDS = ['list', 'xy', 'grouped'];

export const GRID_SHAPES = [
  { id: 'list', get label() { return term('record.shape.list'); } },
  { id: 'xy', label: 'XY' },
  { id: 'grouped', get label() { return term('record.shape.grouped'); } },
];

/** toxlib 长表的七列（与 core/design/experiment_record.py:48 一致）。 */
export const GRID_LONG_COLUMNS = [
  'group',
  'series',
  'value',
  'unit',
  'replicate',
  'sample',
  'note',
];

const NUMERIC_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;
const DATE_RE = /^\d{4}[-/]\d{1,2}[-/]\d{1,2}$/;
const TIME_RE = /^\d{1,2}:\d{2}(?::\d{2})?$/;
const CURRENCY_RE = /[¥￥$€£₩₽]/g;
const CURRENCY_TEST_RE = /[¥￥$€£₩₽]/;

function text(value) {
  return value === null || value === undefined ? '' : String(value).trim();
}

function cloneGrid(grid) {
  const source = grid || {};
  return {
    shape: source.shape,
    unit: text(source.unit),
    series: text(source.series),
    reps: source.reps,
    columns: (source.columns || []).map((column) => ({
      name: text(typeof column === 'string' ? column : column && column.name),
    })),
    rows: (source.rows || []).map((row) => ({
      title: text(row.title),
      sample: text(row.sample),
      note: text(row.note),
      /* units 缺省 = 该行没有逐格单位；normalizeGrid 会按整表单单位补齐。 */
      units: Array.isArray(row.units)
        ? row.units.map((subs) => (subs || []).map((value) => text(value)))
        : undefined,
      cells: (row.cells || []).map((subs) => (subs || []).map((value) => text(value))),
    })),
  };
}

export function repsOf(grid) {
  const shape = grid && grid.shape;
  if (shape === 'list') return 1;
  const reps = Number(grid && grid.reps);
  return Number.isFinite(reps) && reps > 0 ? Math.floor(reps) : 1;
}

/** 把任意输入网格补齐成固定尺寸（列数决定每个行的 cells 宽度）。 */
export function normalizeGrid(grid) {
  const source = cloneGrid(grid || {});
  const shape = GRID_SHAPE_IDS.includes(source.shape) ? source.shape : 'list';
  const reps = shape === 'list'
    ? 1
    : Number.isFinite(Number(source.reps)) && Number(source.reps) > 0
      ? Math.floor(Number(source.reps))
      : 1;
  const columns = source.columns.length ? source.columns : [{ name: '' }];
  const rows = source.rows.map((row) => {
    const cells = columns.map((_, columnIndex) => {
      const subs = row.cells[columnIndex] || [];
      return Array.from({ length: reps }, (_, sub) => text(subs[sub]));
    });
    /* 有逐格单位就照原样补齐；没有则整行沿用 grid.unit（旧调用 / 批量设置）。 */
    const units = Array.isArray(row.units)
      ? columns.map((_, columnIndex) => {
        const subs = row.units[columnIndex] || [];
        return Array.from({ length: reps }, (_, sub) => text(subs[sub]));
      })
      : columns.map(() => Array.from({ length: reps }, () => source.unit));
    return { title: row.title, sample: row.sample, note: row.note, units, cells };
  });
  return {
    shape,
    unit: source.unit,
    series: source.series,
    reps,
    columns,
    rows,
  };
}

function blankRow(grid) {
  return {
    title: '',
    sample: '',
    note: '',
    units: grid.columns.map(() => Array.from({ length: repsOf(grid) }, () => text(grid.unit))),
    cells: grid.columns.map(() => Array.from({ length: repsOf(grid) }, () => '')),
  };
}

/** 新记录的空网格：给几个能直接敲的默认列 / 行，不用固定行数限制容量。 */
/* b-908：默认组列名是显示文本，由调用方（records.js）注入；未注入时用中性英文兜底，
 * 不在纯函数模块里硬编码中文。 */
let DEFAULT_GROUP_COLUMN_NAMES = null;
export function setDefaultGroupColumnNames(names) {
  if (Array.isArray(names) && names.length) DEFAULT_GROUP_COLUMN_NAMES = names.slice();
}
function groupColumnName(index, fallback) {
  return (DEFAULT_GROUP_COLUMN_NAMES && DEFAULT_GROUP_COLUMN_NAMES[index]) || fallback;
}

export function emptyGrid(shape) {
  const id = GRID_SHAPE_IDS.includes(shape) ? shape : 'list';
  if (id === 'list') {
    return normalizeGrid({
      shape: id,
      unit: '',
      series: 'A',
      reps: 1,
      columns: [{ name: groupColumnName(0, 'Group 1') }, { name: groupColumnName(1, 'Group 2') }],
      rows: [{}, {}, {}],
    });
  }
  if (id === 'xy') {
    return normalizeGrid({
      shape: id,
      unit: '',
      series: '',
      reps: 3,
      columns: [{ name: 'A' }, { name: 'B' }],
      rows: [{ title: '0' }, { title: '1' }, { title: '2' }],
    });
  }
  return normalizeGrid({
    shape: id,
    unit: '',
    series: '',
    reps: 3,
    columns: [{ name: '0h' }, { name: '24h' }],
    rows: [{ title: term('record_grid.l156_0') }, { title: term('record_grid.l156_1') }],
  });
}

export function cellAt(row, columnIndex, sub) {
  return text(row && row.cells && row.cells[columnIndex] && row.cells[columnIndex][sub]);
}

/* ── 按实验设计组带出列（b-623）──────────────────────────────────────
 * 「所属实验」选定后，列 = 该实验 design.groups。列标题口径：
 * 组编号 + 组标签并列（``BC 空白对照组``）；缺一个就用另一个；两者相同只写一次。
 * 设计组形状见 core/design/objects.py:585 DesignGroup（id / label / n / role…）。
 */

export function designGroupColumnName(group) {
  const id = text(group && group.id);
  const label = text(group && group.label);
  if (!id) return label;
  if (!label || label === id) return id;
  return `${id} ${label}`;
}

/** 按设计组建空网格（列表形状，列 = 组、行 = 重复）。没有设计组时退回手工空网格。 */
export function gridFromGroups(groups, options = {}) {
  const names = (groups || []).map(designGroupColumnName).filter(Boolean);
  const requested = Math.floor(Number(options.rows));
  const rows = Number.isFinite(requested) && requested > 0 ? requested : 3;
  const unit = text(options.unit);
  const series = text(options.series);
  if (!names.length) {
    const empty = emptyGrid('list');
    empty.unit = unit;
    empty.series = series;
    return empty;
  }
  return normalizeGrid({
    shape: 'list',
    unit,
    series,
    reps: 1,
    columns: names.map((name) => ({ name })),
    rows: Array.from({ length: rows }, () => ({})),
  });
}

/** 网格里有没有录入过内容（数值 / 备注 / 隐藏 sample）。换实验前据此提示。 */
export function gridHasData(grid) {
  const model = normalizeGrid(grid);
  return model.rows.some((row) => (
    text(row.title) !== ''
    || text(row.sample) !== ''
    || text(row.note) !== ''
    || row.cells.some((subs) => subs.some((value) => text(value) !== ''))
  ));
}

/**
 * 保存成功后清空录入内容：单元格、行标题 / 备注 / 隐藏 sample 清空；
 * **列、行数、单位、指标保留**（同一实验连续录多条时不用重建）。
 */
export function clearGridData(grid) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  model.rows = model.rows.map((row) => ({
    title: '',
    sample: '',
    note: '',
    units: (row.units || model.columns.map(() => []))
      .map((subs) => Array.from({ length: reps }, (_, sub) => text(subs[sub]))),
    cells: model.columns.map(() => Array.from({ length: reps }, () => '')),
  }));
  return model;
}

/** 行是否整行空白（全空且无备注）。空行不产出长表行，避免空记录变出一堆 null。 */
export function rowIsBlank(row, reps) {
  if (text(row && row.note)) return false;
  const cells = (row && row.cells) || [];
  for (const subs of cells) {
    for (let sub = 0; sub < reps; sub += 1) {
      if (text(subs && subs[sub])) return false;
    }
  }
  return true;
}

/* ── 数值容错（从 Excel 复制的是「显示值」）─────────────────────────────
 * "5%" → 0.05（Excel 百分比格式的**底层值**就是 0.05，Prism/SPSS 也读 0.05；
 * 若记成 5，剂量反应 / 存活率会差 100 倍）；"50%" → 0.5；
 * "¥1,234.56" → 1234.56；"1,23"（逗号小数）→ 1.23；
 * "1.234,56"（欧洲）→ 1234.56；"2026-12-06" / "12:30" / "#DIV/0!" → 原样返回。
 *
 * 百分号分两类（classifyPercent）：
 *   numeric —— 纯数字 + 末尾 %（"5%"、"5 %"、"(5%)"）→ 除以 100；
 *   text    —— 含其它字符（"5%存活"、"5% v/v"）→ **不转换**，保留原文；
 *              validateGrid 报 grid_percent_text 让用户确认，绝不瞎转。
 * 一列里文本形态占比不低于纯数字形态时，整列再报 grid_percent_text_column。
 */
const PERCENT_TOKEN_RE = /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/;

/** 百分号形态：null=不含 %，numeric=纯数字百分比，text=人为文本百分比。 */
export function classifyPercent(raw) {
  if (raw === null || raw === undefined) return null;
  const original = String(raw).trim();
  if (!original.includes('%')) return null;
  let work = original.replace(CURRENCY_RE, '').trim();
  if (/^\(.*\)$/.test(work)) work = work.slice(1, -1).trim();
  if (!work.endsWith('%')) return 'text';
  if ((work.match(/%/g) || []).length !== 1) return 'text';
  const core = normalizeSeparators(work.slice(0, -1).replace(/\s+/g, ''));
  return PERCENT_TOKEN_RE.test(core) ? 'numeric' : 'text';
}
export function coerceCellValue(raw) {
  if (raw === null || raw === undefined) return null;
  const original = String(raw).trim();
  if (original === '') return null;
  const percent = classifyPercent(original);
  if (percent === 'text') return original;
  let work = original.replace(CURRENCY_RE, '').replace(/[   ]/g, ' ').trim();
  let negative = false;
  if (/^\(.*\)$/.test(work)) {
    negative = true;
    work = work.slice(1, -1).trim();
  }
  if (percent === 'numeric') {
    work = work.replace(/%$/, '').replace(/\s+/g, '');
    work = normalizeSeparators(work);
    if (!NUMERIC_RE.test(work)) return original;
    const value = Number(work);
    if (!Number.isFinite(value)) return original;
    const result = value / 100;
    return negative ? -result : result;
  }
  work = work.replace(/%/g, '').trim();
  /* 空格作千分位（1 234,56）。 */
  work = work.replace(/(?<=\d)\s+(?=\d)/g, '');
  work = normalizeSeparators(work);
  if (!NUMERIC_RE.test(work)) return original;
  const value = Number(work);
  if (!Number.isFinite(value)) return original;
  return negative ? -value : value;
}

function normalizeSeparators(value) {
  if (!value.includes(',')) return value;
  const hasDot = value.includes('.');
  if (hasDot) {
    const lastComma = value.lastIndexOf(',');
    const lastDot = value.lastIndexOf('.');
    if (lastComma > lastDot) {
      /* 1.234,56：点是千分位、逗号是小数点 */
      return value.replace(/\./g, '').replace(/,/g, '.');
    }
    return value.replace(/,/g, '');
  }
  const parts = value.split(',');
  if (/^[+-]?\d{1,3}(,\d{3})+$/.test(value)) return value.replace(/,/g, '');
  if (parts.length === 2) return value.replace(',', '.');
  return value.replace(/,/g, '');
}

/** 这个格子的文本像不像数据（用于判断粘贴首行是不是列标题）。 */
export function looksLikeData(raw) {
  const value = text(raw);
  if (value === '') return false;
  if (typeof coerceCellValue(value) === 'number') return true;
  if (DATE_RE.test(value) || TIME_RE.test(value)) return true;
  if (CURRENCY_TEST_RE.test(value)) return true;
  /* 任何百分号形态（纯数字或人为文本）都当数据，别误判成列标题。 */
  if (classifyPercent(value) !== null) return true;
  return false;
}

function makeLongRow(fields) {
  const row = {};
  GRID_LONG_COLUMNS.forEach((column) => {
    row[column] = fields[column] === undefined ? '' : fields[column];
  });
  return row;
}

/**
 * 网格 → 长表。空行跳过；参与的行里空白格子产 `value: null`（缺失），
 * 0 产 `value: 0`。list 模式下同一网格行的备注复制到该行每一列的长表行；
 * list 的第一列是**重复序号**（replicate = 行序 + 1），不再映射 sample。
 * 旧记录里隐藏的 sample 值原样透传（界面不展示，但 revise 不丢数据）。
 */
export function gridToRows(grid) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const unitOf = (row, columnIndex, sub) => text(
    row.units && row.units[columnIndex] && row.units[columnIndex][sub],
  );
  const out = [];
  model.rows.forEach((row, rowIndex) => {
    if (rowIsBlank(row, reps)) return;
    const note = text(row.note);
    if (model.shape === 'list') {
      model.columns.forEach((column, columnIndex) => {
        out.push(makeLongRow({
          group: text(column.name),
          series: model.series,
          value: coerceCellValue(cellAt(row, columnIndex, 0)),
          unit: unitOf(row, columnIndex, 0),
          replicate: String(rowIndex + 1),
          sample: text(row.sample),
          note,
        }));
      });
      return;
    }
    const group = text(row.title);
    const sample = text(row.sample);
    model.columns.forEach((column, columnIndex) => {
      for (let sub = 0; sub < reps; sub += 1) {
        out.push(makeLongRow({
          group,
          series: text(column.name),
          value: coerceCellValue(cellAt(row, columnIndex, sub)),
          unit: unitOf(row, columnIndex, sub),
          replicate: String(sub + 1),
          sample,
          note,
        }));
      }
    });
  });
  return out;
}

/* ── 均值 / SD（b-877）────────────────────────────────────────────────
 * 网格底部两行现算展示：列 = 组（list 形状），行 = 重复。不落盘、不改长表。
 * 排除集是**当前网格**里禁用格的稳定键（row:col:sub）的 Set——它只在一次渲染
 * 内使用；持久化用语义坐标，见下面的「数据禁用」一节。
 */

/** 统计格键：当前网格坐标 → 字符串。仅用于一次计算 / 渲染，**不得持久化**。 */
export function statsCellKey(rowIndex, columnIndex, sub = 0) {
  return `${rowIndex}:${columnIndex}:${sub}`;
}

/** 参与统计的数值格：跳过空格 / 非数值 / 排除集里的格。 */
export function collectStatsCells(grid, exclusions = new Set()) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const out = [];
  model.rows.forEach((row, rowIndex) => {
    model.columns.forEach((_, columnIndex) => {
      for (let sub = 0; sub < reps; sub += 1) {
        const key = statsCellKey(rowIndex, columnIndex, sub);
        if (exclusions.has(key)) continue;
        const raw = cellAt(row, columnIndex, sub);
        if (raw === '') continue;
        const value = coerceCellValue(raw);
        if (typeof value !== 'number' || !Number.isFinite(value)) continue;
        out.push({ key, row: rowIndex, column: columnIndex, sub, value });
      }
    });
  });
  return out;
}

/** 每列的算术平均与样本标准差（ddof=1，对齐 adapters/analysis/statistics.py:55-64）。 */
export function columnStats(grid, exclusions = new Set()) {
  const model = normalizeGrid(grid);
  const buckets = model.columns.map(() => []);
  collectStatsCells(model, exclusions).forEach((cell) => {
    buckets[cell.column].push(cell.value);
  });
  return buckets.map((values) => {
    const n = values.length;
    if (!n) return { n: 0, mean: null, sd: null };
    const mean = values.reduce((sum, value) => sum + value, 0) / n;
    if (n < 2) return { n, mean, sd: null };
    const variance = values.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (n - 1);
    return { n, mean, sd: Math.sqrt(variance) };
  });
}

/* ── 数据禁用（b-880）─────────────────────────────────────────────────
 * 持久化用的是**语义坐标** ``(group, series, replicate)``，不是 ``statsCellKey``
 * 的网格序号——序号会随 switchShape / deleteGridRow / deleteGridColumn 漂移
 * （b-879 审核 failed[0]）。下面的函数只在两者之间换算，不改 statsCellKey /
 * collectStatsCells / columnStats 的算法：
 *
 *   semanticCoordAt(grid, cell)      网格位置 → 语义坐标（落盘用）
 *   exclusionCell(grid, exclusion)   语义坐标 → 当前网格位置（形状切换 / 删行后重定位）
 *   exclusionLocatableCell(...)     与服务器剔除口径一致：只在唯一身份 + ordinal=1 时定位
 *   exclusionCellMap(grid, list)     当前网格每个禁用格的 statsCellKey → 禁用项
 *   statsExclusionKeys(grid, list)   换算成排除集，喂给 columnStats
 *   remapExclusionsAfterDelete(...)  删行 / 删列后重定位（被删格丢弃、其后前移）
 *   repinExclusions(prev, next, ...) 改名等位置不变的操作后按新网格重算坐标
 */

function exclusionText(value) {
  return value === null || value === undefined ? '' : String(value).trim();
}

function exclusionReplicate(value) {
  const number = Number(exclusionText(value));
  return Number.isFinite(number) && number > 0 ? Math.floor(number) : null;
}

/** 同名格序号（b-883）：1 起；老记录缺该字段按第 1 个同名项处理。 */
function exclusionOrdinal(value) {
  const number = Number(exclusionText(value));
  return Number.isInteger(number) && number > 0 ? number : 1;
}

function coordInModel(model, reps, rowIndex, columnIndex, sub) {
  const row = model.rows[rowIndex];
  const column = model.columns[columnIndex];
  if (!row || !column || !Number.isInteger(sub) || sub < 0 || sub >= reps) return null;
  if (model.shape === 'list') {
    return {
      group: text(column.name),
      series: text(model.series),
      replicate: String(rowIndex + 1),
    };
  }
  return {
    group: text(row.title),
    series: text(column.name),
    replicate: String(sub + 1),
  };
}

function sameCoord(coord, target) {
  return Boolean(coord)
    && coord.group === target.group
    && coord.series === target.series
    && coord.replicate === target.replicate;
}

function coordTarget(exclusion) {
  const group = exclusionText(exclusion && exclusion.group);
  const replicate = exclusionReplicate(exclusion && exclusion.replicate);
  if (!group || replicate === null) return null;
  return {
    group,
    series: exclusionText(exclusion && exclusion.series),
    replicate: String(replicate),
  };
}

/** 同一语义坐标（组/指标/重复）在当前网格里的所有位置，按长表落盘顺序（行优先）。 */
function candidatesInModel(model, reps, target) {
  const cells = [];
  model.rows.forEach((_row, rowIndex) => {
    model.columns.forEach((_column, columnIndex) => {
      for (let sub = 0; sub < reps; sub += 1) {
        if (sameCoord(coordInModel(model, reps, rowIndex, columnIndex, sub), target)) {
          cells.push({ row: rowIndex, col: columnIndex, sub });
        }
      }
    });
  });
  return cells;
}

/** 网格位置 → 语义坐标 ``{group, series, replicate}``（与长表落盘一致）。 */
export function semanticCoordAt(grid, cell) {
  const model = normalizeGrid(grid);
  return coordInModel(model, repsOf(model), Number(cell && cell.row), Number(cell && cell.col), Number(cell && cell.sub));
}

/** 该格在同一语义坐标里的序号（1 起）；定位不到返回 ``null``。 */
export function exclusionOrdinalAt(grid, cell, coord) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const target = coord || semanticCoordAt(model, cell);
  if (!target) return null;
  const index = candidatesInModel(model, reps, target)
    .findIndex((item) => item.row === cell.row && item.col === cell.col && item.sub === cell.sub);
  return index >= 0 ? index + 1 : null;
}

/** 语义坐标 + 同名格序号 → 当前网格位置 ``{row, col, sub}``；定位不到返回 ``null``。 */
export function exclusionCell(grid, exclusion) {
  const model = normalizeGrid(grid);
  const target = coordTarget(exclusion);
  if (!target) return null;
  const cells = candidatesInModel(model, repsOf(model), target);
  const index = exclusionOrdinal(exclusion && exclusion.ordinal) - 1;
  return index < cells.length ? cells[index] : null;
}

/**
 * 与**服务端剔除口径**一致的定位（b-885 follow-up）：只有该语义坐标在当前网格里
 * 恰好出现 1 次、且 ordinal 为 1 时才返回格，否则返回 ``null``。
 *
 * 为什么不用 ``exclusionCell``：服务端 ``_filter_disabled_rows`` 在重复身份
 * （列表形状两列同名组折叠成一列多行）时拒绝剔除——它按长表行序数的 ordinal
 * 与重开记录后网格重建顺序可能不同。若界面仍把 ordinal 指到的格画成禁用，
 * 就会出现「界面说禁用了、分析里却纳入」的反向不一致。这里让显示 / 统计 / 保存
 * 都走同一判定：定位不到就不标、不计、不存，并在网格下方给提示。
 */
export function exclusionLocatableCell(grid, exclusion) {
  const model = normalizeGrid(grid);
  const target = coordTarget(exclusion);
  if (!target) return null;
  if (exclusionOrdinal(exclusion && exclusion.ordinal) !== 1) return null;
  const cells = candidatesInModel(model, repsOf(model), target);
  return cells.length === 1 ? cells[0] : null;
}

/** 当前网格里每个**能唯一定位**的禁用格的 ``statsCellKey`` → 禁用项（含理由）。 */
export function exclusionCellMap(grid, exclusions) {
  const map = new Map();
  (exclusions || []).forEach((exclusion) => {
    const cell = exclusionLocatableCell(grid, exclusion);
    if (cell) map.set(statsCellKey(cell.row, cell.col, cell.sub), exclusion);
  });
  return map;
}

/** 把禁用标记换算成 ``columnStats`` 的排除集（``statsCellKey`` 的 Set）。 */
export function statsExclusionKeys(grid, exclusions) {
  return new Set(exclusionCellMap(grid, exclusions).keys());
}

/** 删行 / 删列后重定位禁用标记：被删格丢弃，其后的格位置前移。 */
export function remapExclusionsAfterDelete(prevGrid, nextGrid, exclusions, options = {}) {
  const removedRow = Number.isInteger(options.row) ? options.row : null;
  const removedColumn = Number.isInteger(options.column) ? options.column : null;
  const out = [];
  (exclusions || []).forEach((exclusion) => {
    const cell = exclusionCell(prevGrid, exclusion);
    if (!cell) return;
    if (removedRow !== null && cell.row === removedRow) return;
    if (removedColumn !== null && cell.col === removedColumn) return;
    const adjusted = {
      row: cell.row - (removedRow !== null && cell.row > removedRow ? 1 : 0),
      col: cell.col - (removedColumn !== null && cell.col > removedColumn ? 1 : 0),
      sub: cell.sub,
    };
    const coord = semanticCoordAt(nextGrid, adjusted);
    if (!coord) return;
    const ordinal = exclusionOrdinalAt(nextGrid, adjusted, coord);
    if (ordinal) out.push({ ...exclusion, ...coord, ordinal });
  });
  return out;
}

/** 同一位置的结构变化（改列名 / 改行标题 / 改指标名）后按新网格重算坐标。 */
export function repinExclusions(prevGrid, nextGrid, exclusions) {
  const out = [];
  (exclusions || []).forEach((exclusion) => {
    const cell = exclusionCell(prevGrid, exclusion);
    if (!cell) return;
    const coord = semanticCoordAt(nextGrid, cell);
    if (!coord) return;
    const ordinal = exclusionOrdinalAt(nextGrid, cell, coord);
    if (ordinal) out.push({ ...exclusion, ...coord, ordinal });
  });
  return out;
}

/** 网格校验：形状必填项 + 非数值格子。返回 [{code, ...vars}]，由 UI 转文案。 */
export function validateGrid(grid) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const issues = [];
  if (model.shape === 'list' && !model.series) {
    issues.push({ code: 'grid_series_required' });
  }
  model.columns.forEach((column, columnIndex) => {
    if (!text(column.name)) {
      issues.push({ code: 'grid_column_required', column: columnIndex + 1 });
    }
  });
  model.rows.forEach((row, rowIndex) => {
    if (rowIsBlank(row, reps)) return;
    if (model.shape !== 'list' && !text(row.title)) {
      issues.push({ code: 'grid_group_required', row: rowIndex + 1 });
    }
    model.columns.forEach((column, columnIndex) => {
      for (let sub = 0; sub < reps; sub += 1) {
        const raw = cellAt(row, columnIndex, sub);
        if (raw === '') continue;
        if (classifyPercent(raw) === 'text') {
          issues.push({
            code: 'grid_percent_text',
            row: rowIndex + 1,
            column: text(column.name) || String(columnIndex + 1),
            value: raw,
          });
          continue;
        }
        if (typeof coerceCellValue(raw) !== 'number') {
          issues.push({
            code: 'grid_cell_not_number',
            row: rowIndex + 1,
            column: text(column.name) || String(columnIndex + 1),
            value: raw,
          });
        }
      }
    });
  });
  /* 一列里文本百分号占比不低于纯数字百分号 → 整列提示，避免把人为文本
   * （例如「5%存活」）和 Excel 百分比混在同一列里被静默换算。 */
  percentColumnReport(model).forEach((column) => {
    if (column.text > 0 && column.text >= column.numeric) {
      issues.push({
        code: 'grid_percent_text_column',
        column: column.name || String(column.index + 1),
        text: column.text,
        numeric: column.numeric,
      });
    }
  });
  return issues;
}

/** 每列百分号形态统计：numeric / text 各多少个（按非空单元格计）。 */
export function percentColumnReport(grid) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  return model.columns.map((column, index) => {
    let numeric = 0;
    let textCount = 0;
    model.rows.forEach((row) => {
      for (let sub = 0; sub < reps; sub += 1) {
        const kind = classifyPercent(cellAt(row, index, sub));
        if (kind === 'numeric') numeric += 1;
        else if (kind === 'text') textCount += 1;
      }
    });
    return { index, name: text(column.name), numeric, text: textCount };
  });
}

function unique(values) {
  return [...new Set(values)];
}

function numericText(value) {
  return typeof coerceCellValue(value) === 'number';
}

function rawValue(value) {
  return value === null || value === undefined ? '' : String(value);
}

function replicateKey(row) {
  const value = coerceCellValue(row && row.replicate);
  return typeof value === 'number' ? value : Number.POSITIVE_INFINITY;
}

function sortByReplicate(rows) {
  return rows
    .map((row, index) => ({ row, index }))
    .sort((a, b) => (replicateKey(a.row) - replicateKey(b.row)) || (a.index - b.index))
    .map((entry) => entry.row);
}

function firstText(rows, field) {
  for (const row of rows) {
    const value = text(row && row[field]);
    if (value) return value;
  }
  return '';
}

/** 长表 → 网格。shape 省略时按 series 数量与 group 是否数值推断。 */
export function gridFromRows(rows, shape) {
  const data = (rows || []).filter((row) => row && typeof row === 'object');
  const seriesNames = unique(data.map((row) => text(row.series)).filter(Boolean));
  const target = GRID_SHAPE_IDS.includes(shape)
    ? shape
    : inferShape(data, seriesNames);
  const units = unique(data.map((row) => text(row.unit)).filter(Boolean));
  /* 整表只有一个单位时回填工具栏；多单位时留空，由每行 units 各自保留。 */
  const unit = units.length === 1 ? units[0] : '';
  if (!data.length) {
    const empty = emptyGrid(target);
    empty.unit = unit;
    if (target === 'list') empty.series = seriesNames[0] || '';
    return empty;
  }
  if (target === 'list') {
    return listGridFromRows(data, unit, seriesNames[0] || '');
  }
  return matrixGridFromRows(data, target, unit);
}

export function inferShape(rows, seriesNames) {
  const data = (rows || []).filter((row) => row && typeof row === 'object');
  const names = seriesNames || unique(data.map((row) => text(row.series)).filter(Boolean));
  if (names.length > 1) {
    const groups = unique(data.map((row) => text(row.group)).filter(Boolean));
    return groups.length && groups.every(numericText) ? 'xy' : 'grouped';
  }
  return 'list';
}

function listGridFromRows(rows, unit, series) {
  const groups = unique(rows.map((row) => text(row.group)).filter(Boolean));
  const buckets = new Map(groups.map((group) => [group, []]));
  rows.forEach((row) => {
    const group = text(row.group);
    if (buckets.has(group)) buckets.get(group).push(row);
  });
  buckets.forEach((bucket, group) => buckets.set(group, sortByReplicate(bucket)));
  const height = Math.max(1, ...groups.map((group) => buckets.get(group).length));
  const gridRows = Array.from({ length: height }, (_, rowIndex) => {
    const cells = groups.map((group) => [rawValue((buckets.get(group)[rowIndex] || {}).value)]);
    const units = groups.map((group) => {
      const line = buckets.get(group)[rowIndex] || {};
      return [text(line.unit)];
    });
    const line = groups.map((group) => buckets.get(group)[rowIndex] || {});
    return {
      title: '',
      /* 旧记录的 sample 只进隐藏字段：不显示、不编辑，revise 时原样写回。 */
      sample: firstText(line, 'sample'),
      note: firstText(line, 'note'),
      units,
      cells,
    };
  });
  return normalizeGrid({
    shape: 'list',
    unit,
    series: series || '',
    reps: 1,
    columns: groups.map((name) => ({ name })),
    rows: gridRows,
  });
}

function matrixGridFromRows(rows, shape, unit) {
  const groups = unique(rows.map((row) => text(row.group)).filter(Boolean));
  const columns = unique(rows.map((row) => text(row.series)).filter(Boolean));
  const buckets = new Map();
  rows.forEach((row) => {
    const key = `${text(row.group)}\u0000${text(row.series)}`;
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(row);
  });
  buckets.forEach((bucket, key) => buckets.set(key, sortByReplicate(bucket)));
  let reps = 1;
  buckets.forEach((bucket) => {
    reps = Math.max(reps, bucket.length);
  });
  const gridRows = groups.map((group) => {
    const groupRows = columns
      .map((column) => buckets.get(`${group}\u0000${column}`) || [])
      .reduce((all, bucket) => all.concat(bucket), []);
    return {
      title: group,
      sample: firstText(groupRows, 'sample'),
      note: firstText(groupRows, 'note'),
      cells: columns.map((column) => {
        const bucket = buckets.get(`${group}\u0000${column}`) || [];
        return Array.from({ length: reps }, (_, sub) => rawValue((bucket[sub] || {}).value));
      }),
      units: columns.map((column) => {
        const bucket = buckets.get(`${group}\u0000${column}`) || [];
        return Array.from({ length: reps }, (_, sub) => text((bucket[sub] || {}).unit));
      }),
    };
  });
  return normalizeGrid({
    shape, unit, series: '', reps,
    columns: columns.map((name) => ({ name })),
    rows: gridRows,
  });
}

/** 切换列定义：长表往返一次；list 容不下多个 series 时返回 error。 */
export function switchShape(grid, shape) {
  if (!GRID_SHAPE_IDS.includes(shape)) return { error: 'unknown_shape' };
  /* b-990：列表的 series 是切到 XY / 分组后「列」的来源。series 为空时切过去，
   * matrixGridFromRows 的 columns 会是空数组 → 0 列 → 整表（未保存）数据被清空。
   * 规则只看 series、不看有没有数据：拒绝切换并让调用方提示先填指标；
   * 空表同样拦，避免同一操作随数据有无而时灵时不灵。
   * b-1002：只拦「来源是 list」——矩阵网格（xy / grouped）的 series 恒为 ''
   * （列名才是 series，见 matrixGridFromRows），从既有记录读回时同样如此；
   * 对它们套用这条规则会把 xy↔grouped 切换整条掐死，而矩阵切矩阵不经过
   * series 派生列，没有清空风险。 */
  const sourceShape = GRID_SHAPE_IDS.includes(grid && grid.shape) ? grid.shape : 'list';
  if (sourceShape === 'list' && shape !== 'list' && !text(grid && grid.series)) {
    return { error: 'empty_series' };
  }
  const rows = gridToRows(grid);
  if (shape === 'list') {
    const series = unique(rows.map((row) => text(row.series)).filter(Boolean));
    if (series.length > 1) return { error: 'multi_series' };
  }
  const next = gridFromRows(rows, shape);
  if (!rows.length) {
    /* 没有数据行时 gridFromRows 走 emptyGrid；把工具栏单位带过去并落到每格。 */
    next.unit = text(grid && grid.unit);
    next.rows.forEach((row) => {
      row.units = row.units.map((subs) => subs.map(() => next.unit));
    });
  }
  if (!next.series) next.series = text(grid && grid.series);
  return { grid: next };
}

/* ── 编辑操作（全部返回新对象，不改入参）────────────────────────────── */

export function setCellValue(grid, cell, raw) {
  const model = normalizeGrid(grid);
  const { row, col, sub } = cell;
  if (!model.rows[row] || !model.columns[col]) return model;
  model.rows[row].cells[col][sub] = text(raw);
  return model;
}

export function setRowField(grid, rowIndex, field, value) {
  const model = normalizeGrid(grid);
  const row = model.rows[rowIndex];
  if (!row) return model;
  /* sample 不在界面上编辑（b-623），只允许 title / note。 */
  if (field === 'title' || field === 'note') row[field] = text(value);
  return model;
}

/* ── 单位（逐格保存）─────────────────────────────────────────────────
 * unit 在契约里是每条长表行的字段；网格里每个格子对应一条长表行，所以
 * 单位存在 row.units[col][sub]。下面三个 setter 只改单位，不动数值。 */

function fillRowUnits(row, unit) {
  row.units = row.units.map((subs) => subs.map(() => text(unit)));
}

/** 批量设置：工具栏单位框用。所有行的所有格子都改成同一个单位。 */
export function setAllUnits(grid, unit) {
  const model = normalizeGrid(grid);
  const value = text(unit);
  model.unit = value;
  model.rows.forEach((row) => fillRowUnits(row, value));
  return model;
}

/** 行弹层：一行统一改单位（所有格子，包括空格子）。 */
export function setRowUnit(grid, rowIndex, unit) {
  const model = normalizeGrid(grid);
  const row = model.rows[rowIndex];
  if (!row) return model;
  fillRowUnits(row, unit);
  return model;
}

/** 行弹层多单位时：只改某一格的单位。 */
export function setCellUnit(grid, rowIndex, columnIndex, sub, unit) {
  const model = normalizeGrid(grid);
  const row = model.rows[rowIndex];
  if (!row || !row.units[columnIndex] || row.units[columnIndex][sub] === undefined) return model;
  row.units[columnIndex][sub] = text(unit);
  return model;
}

function nonBlankUnits(row, reps) {
  const names = [];
  row.cells.forEach((subs, columnIndex) => {
    for (let sub = 0; sub < reps; sub += 1) {
      if (text(subs[sub]) === '') continue;
      const unit = text(row.units[columnIndex] && row.units[columnIndex][sub]);
      if (unit) names.push(unit);
    }
  });
  return unique(names);
}

/** 整表用到的非空单位（只统计有数值的格子）。 */
export function gridUnits(grid) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const names = [];
  model.rows.forEach((row) => {
    if (rowIsBlank(row, reps)) return;
    names.push(...nonBlankUnits(row, reps));
  });
  return unique(names);
}

export function gridUnitSummary(grid) {
  const units = gridUnits(grid);
  return { units, count: units.length, mixed: units.length > 1 };
}

/** 行弹层用：本行每个格子的值与单位，以及非空单位的去重列表。 */
export function rowUnitSummary(grid, rowIndex) {
  const model = normalizeGrid(grid);
  const row = model.rows[rowIndex];
  if (!row) return null;
  const reps = repsOf(model);
  const cells = [];
  row.cells.forEach((subs, columnIndex) => {
    for (let sub = 0; sub < reps; sub += 1) {
      cells.push({
        col: columnIndex,
        cellSub: sub,
        column: text(model.columns[columnIndex] && model.columns[columnIndex].name),
        sub: sub + 1,
        value: text(subs[sub]),
        unit: text(row.units[columnIndex] && row.units[columnIndex][sub]),
      });
    }
  });
  const units = nonBlankUnits(row, reps);
  return { units, unit: units.length === 1 ? units[0] : '', mixed: units.length > 1, cells };
}

export function addGridRow(grid) {
  const model = normalizeGrid(grid);
  model.rows.push(blankRow(model));
  return model;
}

export function addGridColumn(grid, name) {
  const model = normalizeGrid(grid);
  model.columns.push({ name: text(name) });
  model.rows.forEach((row) => {
    row.cells.push(Array.from({ length: repsOf(model) }, () => ''));
    row.units.push(Array.from({ length: repsOf(model) }, () => text(model.unit)));
  });
  return model;
}

export function deleteGridRow(grid, rowIndex) {
  const model = normalizeGrid(grid);
  model.rows.splice(rowIndex, 1);
  return model;
}

export function deleteGridColumn(grid, columnIndex) {
  const model = normalizeGrid(grid);
  model.columns.splice(columnIndex, 1);
  model.rows.forEach((row) => {
    row.cells.splice(columnIndex, 1);
    row.units.splice(columnIndex, 1);
  });
  return model;
}

/* ── 选区与键盘落点（照 Prism，TOXLIB-DEFINED 的条目见 docs/21）──────── */

export function clampCell(grid, cell) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const lastRow = Math.max(0, model.rows.length - 1);
  const maxFlat = Math.max(0, model.columns.length * reps - 1);
  const row = Math.min(Math.max(Number(cell && cell.row) || 0, 0), lastRow);
  const rawFlat = (Number(cell && cell.col) || 0) * reps + (Number(cell && cell.sub) || 0);
  const flat = Math.min(Math.max(rawFlat, 0), maxFlat);
  return { row, col: Math.floor(flat / reps), sub: flat % reps };
}

export function selectionOf(grid, anchor, focus) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const a = clampCell(model, anchor);
  const f = clampCell(model, focus);
  const aFlat = a.col * reps + a.sub;
  const fFlat = f.col * reps + f.sub;
  return {
    r0: Math.min(a.row, f.row),
    r1: Math.max(a.row, f.row),
    k0: Math.min(aFlat, fFlat),
    k1: Math.max(aFlat, fFlat),
  };
}

export function selectRow(grid, rowIndex) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const size = Math.max(1, model.columns.length * reps);
  return {
    anchor: { row: rowIndex, col: 0, sub: 0 },
    focus: { row: rowIndex, col: Math.floor((size - 1) / reps), sub: (size - 1) % reps },
  };
}

export function selectColumn(grid, columnIndex) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const lastRow = Math.max(0, model.rows.length - 1);
  return {
    anchor: { row: 0, col: columnIndex, sub: 0 },
    focus: { row: lastRow, col: columnIndex, sub: reps - 1 },
  };
}

export function selectAll(grid) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const lastRow = Math.max(0, model.rows.length - 1);
  const size = Math.max(1, model.columns.length * reps);
  return {
    anchor: { row: 0, col: 0, sub: 0 },
    focus: { row: lastRow, col: Math.floor((size - 1) / reps), sub: (size - 1) % reps },
  };
}

export function selectionCells(grid, selection) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const cells = [];
  for (let row = selection.r0; row <= selection.r1; row += 1) {
    for (let flat = selection.k0; flat <= selection.k1; flat += 1) {
      cells.push({ row, col: Math.floor(flat / reps), sub: flat % reps });
    }
  }
  return cells;
}

export function clearSelection(grid, selection) {
  let model = normalizeGrid(grid);
  selectionCells(model, selection).forEach((cell) => {
    if (model.rows[cell.row] && model.rows[cell.row].cells[cell.col]) {
      model.rows[cell.row].cells[cell.col][cell.sub] = '';
    }
  });
  return model;
}

/**
 * 键盘落点。key ∈ Tab / Enter / Arrow* / Delete；mods ∈ {shiftKey, ctrlKey}。
 * 返回 {cell, addRow?, clear?}：
 *   Enter 在末行末格 → addRow=true（toxlib 自定：自动加一行）
 *   Delete → clear=true（清当前选区值，不删行）
 */
export function navigate(grid, cell, key, mods = {}) {
  const model = normalizeGrid(grid);
  const reps = repsOf(model);
  const size = Math.max(1, model.columns.length * reps);
  const lastRow = Math.max(0, model.rows.length - 1);
  const current = clampCell(model, cell);
  const flat = current.col * reps + current.sub;
  const shift = Boolean(mods.shiftKey);
  const ctrl = Boolean(mods.ctrlKey);
  const at = (row, targetFlat) => {
    const clampedRow = Math.min(Math.max(row, 0), lastRow);
    const clampedFlat = Math.min(Math.max(targetFlat, 0), size - 1);
    return { row: clampedRow, col: Math.floor(clampedFlat / reps), sub: clampedFlat % reps };
  };

  if (key === 'Tab') {
    if (shift) {
      if (flat > 0) return { cell: at(current.row, flat - 1) };
      if (current.row > 0) return { cell: at(current.row - 1, size - 1) };
      return { cell: current };
    }
    if (flat < size - 1) return { cell: at(current.row, flat + 1) };
    if (current.row < lastRow) return { cell: at(current.row + 1, 0) };
    return { cell: current };
  }
  if (key === 'Enter') {
    if (ctrl) return { cell: at(current.row + 1, flat) };
    if (shift) {
      /* Shift-Enter 反向：先回上一子列，没有就上一行末子列（第一个数据集）。 */
      if (current.sub > 0) return { cell: at(current.row, current.col * reps + current.sub - 1) };
      if (current.row > 0) return { cell: at(current.row - 1, reps - 1) };
      return { cell: current };
    }
    /* Enter 只在**当前数据集**里找下一子列；没有就下一行首子列。 */
    if (current.sub < reps - 1) {
      return { cell: at(current.row, current.col * reps + current.sub + 1) };
    }
    if (current.row < lastRow) return { cell: at(current.row + 1, 0) };
    return {
      cell: { row: lastRow + 1, col: 0, sub: 0 },
      addRow: true,
    };
  }
  if (key === 'ArrowRight') return { cell: at(current.row, flat + 1) };
  if (key === 'ArrowLeft') return { cell: at(current.row, flat - 1) };
  if (key === 'ArrowDown') return { cell: at(current.row + 1, flat) };
  if (key === 'ArrowUp') return { cell: at(current.row - 1, flat) };
  if (key === 'Delete' || key === 'Backspace') return { cell: current, clear: true };
  return { cell: current };
}

/* ── 粘贴（只吃 text/plain，制表符分列；插入点 = 左上角）────────────── */

export function parseClipboard(raw) {
  let value = String(raw === null || raw === undefined ? '' : raw).replace(/\r\n?/g, '\n');
  /* Excel 的 text/plain 常带尾随换行：只裁尾，保留中间空行。 */
  value = value.replace(/\n+$/, '');
  if (!value) return [];
  return value.split('\n').map((line) => line.split('\t'));
}

export function looksLikeHeader(block, grid) {
  const first = (block && block[0]) || [];
  if (first.length < 2) return false;
  const cells = first.map(text);
  if (cells.some((cell) => cell === '')) return false;
  if (cells.some(looksLikeData)) return false;
  const model = grid ? normalizeGrid(grid) : { columns: [] };
  const current = model.columns.map((column) => text(column.name));
  return cells.join('\t') !== current.join('\t');
}

/**
 * 把粘贴块从 start 作为左上角写进网格。
 * options.headerRow=true 时，块的第一行作为列标题（只写各列的第一个子列）。
 * 列不够会自动加列，行不够会自动加行；空串 = 空格子（缺失）。
 */
export function applyPaste(grid, block, start, options = {}) {
  const model = normalizeGrid(grid);
  const lines = (block || []).map((line) => (line || []).map((cell) => text(cell)));
  if (!lines.length) return model;
  const reps = repsOf(model);
  const startRow = Math.max(0, Number(start && start.row) || 0);
  const startCol = Math.max(0, Number(start && start.col) || 0);
  const startSub = Math.min(Math.max(Number(start && start.sub) || 0, 0), reps - 1);
  const flat0 = startCol * reps + startSub;
  const width = Math.max(...lines.map((line) => line.length));
  const header = Boolean(options.headerRow);
  const dataLines = header ? lines.slice(1) : lines;
  while (model.columns.length * reps < flat0 + width) {
    model.columns.push({ name: '' });
    model.rows.forEach((row) => {
      row.cells.push(Array.from({ length: reps }, () => ''));
      row.units.push(Array.from({ length: reps }, () => text(model.unit)));
    });
  }
  while (model.rows.length < startRow + dataLines.length) {
    model.rows.push(blankRow(model));
  }
  dataLines.forEach((line, lineIndex) => {
    const row = model.rows[startRow + lineIndex];
    line.forEach((raw, cellIndex) => {
      const flat = flat0 + cellIndex;
      const col = Math.floor(flat / reps);
      const sub = flat % reps;
      if (row && row.cells[col]) row.cells[col][sub] = raw;
    });
  });
  if (header) {
    lines[0].forEach((name, cellIndex) => {
      const flat = flat0 + cellIndex;
      if (flat % reps !== 0) return;
      const col = Math.floor(flat / reps);
      if (model.columns[col]) model.columns[col].name = text(name);
    });
  }
  return model;
}

/* ── 删列 / 删行的确认计数 ─────────────────────────────────────────── */

export function countColumnValues(grid, columnIndex) {
  const model = normalizeGrid(grid);
  return model.rows.reduce((total, row) => {
    const subs = row.cells[columnIndex] || [];
    return total + subs.filter((value) => text(value) !== '').length;
  }, 0);
}

export function countRowValues(grid, rowIndex) {
  const model = normalizeGrid(grid);
  const row = model.rows[rowIndex];
  if (!row) return 0;
  return row.cells.reduce(
    (total, subs) => total + subs.filter((value) => text(value) !== '').length,
    0,
  );
}

/* ── RNA 批量表格（b-631）─────────────────────────────────────────────
 * 一条记录 = 一批（一次拍照一条）：照片 / 日期 / 来源是记录级元信息；
 * 每行 = 组（下拉自 design.groups）+ 仪器名 + 孔位 + 全部指标。
 * 长表只有七列，所以一行的指标拆成多条长表行（series=指标名，replicate=行号），
 * 仪器名 / 孔位 / 来源写进 note。blank 对照**不入库**：blank 行直接跳过。
 *
 * 指标与 core/calculators/qpcr/rna_rows.py 的 RNA_METRICS 保持同序同名。
 */

export const RNA_METRICS = [
  { series: 'A230', label: '230', unit: 'Abs' },
  { series: 'A260', label: '260', unit: 'Abs' },
  { series: 'A280', label: '280', unit: 'Abs' },
  { series: 'A260/280', label: '260/280', get unit() { return term('record.rna.unit_dimensionless'); } },
  { series: 'A260/230', label: '260/230', get unit() { return term('record.rna.unit_dimensionless'); } },
  { get series() { return term('record.rna.series_concentration'); }, get label() { return term('record.rna.label_concentration'); }, unit: 'ng/µL' },
];

const rnaMetricSeries = () => RNA_METRICS.map((item) => item.series);
const RNA_NOTE_SEP = '；';
const RNA_NOTE_EQ = '=';

export function parseRnaNote(note) {
  const out = {};
  String(note || '')
    .split(RNA_NOTE_SEP)
    .forEach((part) => {
      if (!part.includes(RNA_NOTE_EQ)) return;
      const index = part.indexOf(RNA_NOTE_EQ);
      const key = part.slice(0, index).trim();
      if (key) out[key] = part.slice(index + 1).trim();
    });
  return out;
}

function rnaNote(source, row) {
  return [
    [term('record_grid.l1248_0'), text(row.instrument)],
    [term('record_grid.l1249_0'), text(row.well)],
    [term('record_grid.l1250_0'), text(source)],
  ]
    .filter(([, value]) => value !== '')
    .map(([key, value]) => `${key}${RNA_NOTE_EQ}${value}`)
    .join(RNA_NOTE_SEP);
}

export function emptyRnaRow() {
  return {
    group: '',
    instrument: '',
    well: '',
    blank: false,
    values: rnaMetricSeries().reduce((all, series) => {
      all[series] = '';
      return all;
    }, {}),
  };
}

/** 新批表格：组选项来自设计组，默认给一行。 */
export function emptyRnaGrid(groups) {
  return {
    source: term('record_grid.l1273_0'),
    groups: (groups || []).map((group) => designGroupColumnName(group)).filter(Boolean),
    rows: [emptyRnaRow()],
  };
}

function normalizeRnaGrid(grid) {
  const source = grid || {};
  const groups = Array.isArray(source.groups)
    ? source.groups.map((name) => text(name)).filter(Boolean)
    : [];
  const rows = (source.rows || []).map((row) => {
    const values = {};
    rnaMetricSeries().forEach((series) => {
      values[series] = text((row && row.values && row.values[series]) || '');
    });
    return {
      group: text(row && row.group),
      instrument: text(row && row.instrument),
      well: text(row && row.well),
      blank: Boolean(row && row.blank),
      values,
    };
  });
  return {
    source: text(source.source) || term('record_grid.l1298_0'),
    groups,
    rows: rows.length ? rows : [emptyRnaRow()],
  };
}

export function addRnaRow(grid) {
  const model = normalizeRnaGrid(grid);
  model.rows.push(emptyRnaRow());
  return model;
}

export function deleteRnaRow(grid, rowIndex) {
  const model = normalizeRnaGrid(grid);
  model.rows.splice(rowIndex, 1);
  if (!model.rows.length) model.rows.push(emptyRnaRow());
  return model;
}

export function setRnaField(grid, rowIndex, field, value) {
  const model = normalizeRnaGrid(grid);
  if (!model.rows[rowIndex]) return model;
  if (field === 'group' || field === 'instrument' || field === 'well') {
    model.rows[rowIndex][field] = text(value);
  } else if (field === 'blank') {
    model.rows[rowIndex].blank = Boolean(value);
  } else if (rnaMetricSeries().includes(field)) {
    model.rows[rowIndex].values[field] = text(value);
  }
  return model;
}

/** 长表 → 批表格：按 replicate 聚合，note 还原仪器名 / 孔位 / 来源。 */
export function rnaGridFromRows(rows, groups) {
  const model = emptyRnaGrid(groups);
  const seen = new Set();
  (rows || []).forEach((row) => {
    if (!row || typeof row !== 'object') return;
    const series = text(row.series);
    if (!rnaMetricSeries().includes(series)) return;
    const replicate = text(row.replicate) || '1';
    let index = Number(replicate);
    if (!Number.isFinite(index) || index < 1) index = 1;
    index -= 1;
    while (model.rows.length <= index) model.rows.push(emptyRnaRow());
    const target = model.rows[index];
    if (!seen.has(index)) {
      const note = parseRnaNote(row.note);
      target.group = text(row.group);
      target.instrument = note[term('record_grid.l1347_0')] || '';
      target.well = note[term('record_grid.l1348_0')] || '';
      /* b-1604 F18②：CLI 写入的 blank 行 note 带「空白=是」，读回标记为 blank 行。 */
      target.blank = note['空白'] === '是';
      model.source = note[term('record_grid.l1349_0')] || model.source;
      seen.add(index);
    }
    target.values[series] = text(row.value);
  });
  return model;
}

/** 批表格 → 长表。blank 行与全空行跳过；每行有值指标各产一条。 */
export function rnaGridToRows(grid) {
  const model = normalizeRnaGrid(grid);
  const out = [];
  model.rows.forEach((row, rowIndex) => {
    if (row.blank) return;
    const note = rnaNote(model.source, row);
    const group = text(row.group) || term('record_grid.l1364_0');
    let wrote = false;
    RNA_METRICS.forEach(({ series, unit }) => {
      const raw = text(row.values[series]);
      if (raw === '') return;
      const value = coerceCellValue(raw);
      out.push({
        group,
        series,
        value: typeof value === 'number' ? value : raw,
        unit,
        replicate: String(rowIndex + 1),
        sample: '',
        note,
      });
      wrote = true;
    });
    return wrote;
  });
  return out;
}

/** 批表格校验：组必填、组名必须在设计组里、指标必须是数字。 */
export function validateRnaGrid(grid) {
  const model = normalizeRnaGrid(grid);
  const issues = [];
  const known = new Set(model.groups.filter(Boolean));
  model.rows.forEach((row, rowIndex) => {
    if (row.blank) return;
    const hasValue = rnaMetricSeries().some((series) => text(row.values[series]) !== '');
    if (!hasValue && !text(row.instrument) && !text(row.well)) return;
    if (!text(row.group)) {
      issues.push({ code: 'rna_group_required', row: rowIndex + 1 });
    } else if (known.size && !known.has(text(row.group))) {
      issues.push({ code: 'rna_group_unknown', row: rowIndex + 1, group: row.group });
    }
    RNA_METRICS.forEach(({ series }) => {
      const raw = text(row.values[series]);
      if (raw === '') return;
      if (classifyPercent(raw) === 'text' || typeof coerceCellValue(raw) !== 'number') {
        issues.push({
          code: 'rna_cell_not_number',
          row: rowIndex + 1,
          column: series,
          value: raw,
        });
      }
    });
  });
  return issues;
}

/* b-844：删表时重写公式里的表号。
 *
 * 表号在表达式里只有两种写法：``表N.值``（取另一张表同格）与 ``表N.组.重复``
 * （绝对格）。这条正则与求值器 ``core/design/preprocess.py`` 的 ``_TABLE_REF_RE``
 * **同一条**——不是另造一套语法：``u`` 模式下的 ``\p{L}\p{N}`` 近似 Python 的
 * Unicode ``\w``，``(?<!…)`` 保证 ``表12`` 不会被当成 ``表1``+``2``，也不会把
 * 普通数字当表号。返回值 ``touchesRemoved`` 表示表达式引用了被删的表（该公式
 * 必须整条移除，不能指向一张错误的表）。
 */
const TABLE_REF_RE =
  /(?<![\p{L}\p{N}_])表\s*(\d+)\s*\.\s*(?:值|([^\s.()+\*\/^]+)\s*\.\s*(\d+))/gu;

export function retableExpression(expression, removedTable) {
  if (typeof expression !== 'string' || !expression) {
    return { expression, touchesRemoved: false };
  }
  let touchesRemoved = false;
  const text = expression.replace(TABLE_REF_RE, (match, digits, group, rep) => {
    const table = Number(digits);
    if (table === removedTable) {
      touchesRemoved = true;
      return match;
    }
    if (table > removedTable) {
      const shifted = table - 1;
      return group === undefined ? msg('record_grid.l1441_0', { shifted: shifted }) : msg('record_grid.l1441_1', { shifted: shifted, group: group, rep: rep });
    }
    return match;
  });
  return { expression: text, touchesRemoved };
}

/** 删掉第 ``removedTable`` 张表后重排公式：表号前移、引用了被删表的公式移除。 */
export function retableFormulas(formulas, removedTable) {
  const result = [];
  (formulas || []).forEach((item) => {
    if (!item) return;
    const own = Number(item.table) > 0 ? Number(item.table) : 1;
    if (own === removedTable) return;
    const { expression, touchesRemoved } = retableExpression(
      String(item.expression == null ? '' : item.expression),
      removedTable,
    );
    if (touchesRemoved) return;
    if (own > removedTable) {
      result.push({ ...item, expression, table: own - 1 });
    } else if (expression !== item.expression) {
      result.push({ ...item, expression });
    } else {
      result.push(item);
    }
  });
  return result;
}

export function rowDisplayFields(grid, rowIndex) {
  const model = normalizeGrid(grid);
  const row = model.rows[rowIndex];
  if (!row) return null;
  const summary = rowUnitSummary(model, rowIndex);
  const values = [];
  model.columns.forEach((column, columnIndex) => {
    for (let sub = 0; sub < repsOf(model); sub += 1) {
      const raw = cellAt(row, columnIndex, sub);
      if (raw === '') continue;
      values.push({
        column: text(column.name),
        sub: sub + 1,
        value: raw,
        unit: text(row.units[columnIndex] && row.units[columnIndex][sub]),
        col: columnIndex,
        cellSub: sub,
      });
    }
  });
  return {
    title: row.title,
    repeat: rowIndex + 1,
    note: row.note,
    unit: summary.unit,
    unitMixed: summary.mixed,
    units: summary.units,
    series: model.series,
    values,
  };
}
