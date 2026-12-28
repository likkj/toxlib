/* 项目对象树：模型构建 + DOM 渲染（b-379）。
 * 层级用已定对象层级（study → experiments → design / plates / runs），不另造概念。
 * 中文名一律取自 /api/labels（术语表是唯一来源），这里不硬编码文案。
 * b-542：实验节点下的步骤（设计 / 计算试剂 / ...）真源在核心实验目的描述符，
 * 经 /api/experiment-types 的 ``tree_steps`` 下发，这里只渲染。
 * b-639：其中 rna_entry / qpcr_entry 两个 kind 是「实验记录」节点的子项，
 * 服务端只对显式登记它们的目的（qPCR）下发；前端按 kind 归组，不判断实验目的。
 * b-643：qpcr_analysis 改挂「分析」节点下（分析消费实验记录的数据）。
 * b-769（方案 A）：树步骤条目带 ``host`` 字段指明挂在哪一层——
 * ``top`` 顶层 / ``design`` 设计下 / ``records`` 实验记录下 / ``analysis`` 分析下。
 * 这里按 host 路由，**不再硬编码 kind 集合**；某目的不声明某个 kind 就不出现，
 * 所以「按目的显隐」由服务端声明决定，前端不判断实验目的字面串。 */
import * as app from './app.js';
import { iconSvg, hasIcon } from './icons.mjs';

import { viewForTreeKind } from './views_all.mjs';
import { evaluateContext } from './views.mjs';
import { registeredTreeNodes } from './workbench_registry.mjs';

/* 树步骤的宿主（b-769）：与 core/design/experiment_types 的 STEP_HOST_* 同一取值。
 * 缺省 / 空串按 top 处理（兼容旧式无 host 的条目）。 */
const HOST_TOP = 'top';
const HOST_RECORDS = 'records';
const HOST_ANALYSIS = 'analysis';

/* 节点 → 打开哪个视图由视图注册表决定（b-522）；这里只声明节点 kind。 */
function opensFor(kind) {
  const view = viewForTreeKind(kind);
  return view ? view.id : undefined;
}

/* 树步骤图标按 kind（与实验目的无关；未知 kind 用点）。 */
const STEP_ICONS = {
  design: 'clipboard-list',
  acute_design: 'skull',
  chronic_design: 'hourglass',
  reagent_plan: 'flask-conical',
  plates: 'layout-grid',
  rna: 'dna',
  qpcr: 'chart-spline',
  rna_entry: 'dna',
  qpcr_entry: 'chart-spline',
  qpcr_analysis: 'chart-spline',
};

/* 描述符没给步骤时的降级：只显示「设计」一步（例如 /api/experiment-types 不可用）。 */
const DEFAULT_STEPS = [{ kind: 'design', label_code: 'shell.tree.design', host: HOST_TOP }];

/* 树节点图标按实验目的（b-387）；旧 type 键保留作兼容。 */
const TYPE_ICON = {
  acute_toxicity: 'skull',
  antioxidant_capacity: 'activity',
  qpcr: 'chart-spline',
  other: 'shapes',
  chronic_toxicity: 'hourglass',
  bca: 'activity',
  mda: 'activity',
  sod: 'activity',
  gpx: 'activity',
  cat: 'activity',
};

function term(labels, code, fallback) {
  const entry = labels && labels[code];
  return (entry && entry.zh) || fallback;
}

/* b-976：示例项目与 5 条示例实验的稳定教程锚点。本阶段只挂 data-tour，
 * 流程教程正文（第二批）另行追加；ID 与 sample_manifest.json 一一对应。 */
const SAMPLE_PROJECT_TOUR = 'tour-tree-sample-project';
const SAMPLE_EXPERIMENT_TOURS = {
  'SAMPLE-ACUTE-01': 'tour-tree-sample-acute',
  'SAMPLE-ANTIOX-01': 'tour-tree-sample-antiox',
  'SAMPLE-QPCR-01': 'tour-tree-sample-qpcr',
  'SAMPLE-OTHER-01': 'tour-tree-sample-other',
  'SAMPLE-CHRONIC-01': 'tour-tree-sample-chronic',
};

function reagentLabel(value) {
  if (value && typeof value === 'object') return value.name || value.id || JSON.stringify(value);
  return String(value);
}

/* b-1543：素材库三类（按扩展名派生；csv/tsv 归 Excel/表格类）。 */
export const ASSET_CATEGORIES = Object.freeze(['image', 'excel', 'other']);
const ASSET_IMAGE_EXTS = new Set(['.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.svg']);
const ASSET_EXCEL_EXTS = new Set(['.xls', '.xlsx', '.xlsm', '.csv', '.tsv']);
const ASSET_CATEGORY_FALLBACK = { image: '图片', excel: 'Excel', other: '其他' };

export function assetCategoryOf(path) {
  const clean = String(path || '').split(/[?#]/)[0].toLowerCase();
  const dot = clean.lastIndexOf('.');
  const ext = dot >= 0 ? clean.slice(dot) : '';
  if (ASSET_IMAGE_EXTS.has(ext)) return 'image';
  if (ASSET_EXCEL_EXTS.has(ext)) return 'excel';
  return 'other';
}

export function assetCategoryLabel(labels, category) {
  return term(labels, `shell.asset.category.${category}`, ASSET_CATEGORY_FALLBACK[category] || category);
}

function basenameOf(path) {
  const parts = String(path || '').replace(/\\/g, '/').split('/').filter(Boolean);
  return parts.length ? parts[parts.length - 1] : String(path || '');
}

function normalizeAssetItems(projectAssets, assetLibrary) {
  if (assetLibrary && Array.isArray(assetLibrary.assets)) {
    return assetLibrary.assets
      .filter((item) => item && item.path)
      .map((item) => ({
        ...item,
        name: item.name || basenameOf(item.path),
        alias: item.alias || '',
        category: item.category || assetCategoryOf(item.path),
        folder_id: item.folder_id || '',
      }));
  }
  return (projectAssets || []).map((value) => {
    const path = typeof value === 'string'
      ? value
      : String((value && (value.path || value.name)) || '');
    return {
      path,
      name: basenameOf(path),
      alias: '',
      category: assetCategoryOf(path),
      folder_id: '',
    };
  }).filter((item) => item.path);
}

/** b-1543：素材树 = 图片 / Excel / 其他三类 + 类别内用户归类文件夹 + 素材节点。
 *  空素材库仍保留旧的「暂无素材」占位行（兼容旧验收）。 */
function assetLibraryChildren(prefix, labels, projectAssets, assetLibrary, opensFor) {
  const items = normalizeAssetItems(projectAssets, assetLibrary);
  const rawFolders = (assetLibrary && Array.isArray(assetLibrary.folders)) ? assetLibrary.folders : [];
  const folders = rawFolders.filter((folder) => folder && folder.id && ASSET_CATEGORIES.includes(folder.category));
  if (!items.length && !folders.length) {
    return [
      {
        id: `${prefix}assets:empty`,
        kind: 'empty',
        emptyFor: 'assets',
        label: term(labels, 'shell.tree.assets_empty', '暂无素材'),
        icon: 'circle-small',
      },
    ];
  }
  const folderById = new Map(folders.map((folder) => [folder.id, folder]));
  items.forEach((item) => {
    const folder = folderById.get(item.folder_id);
    if (!folder || folder.category !== item.category) item.folder_id = '';
  });
  const assetNode = (item) => ({
    id: `${prefix}assets:asset:${item.path}`,
    kind: 'asset',
    assetPath: item.path,
    category: item.category,
    folderId: item.folder_id || '',
    label: item.alias || item.name || basenameOf(item.path),
    tooltip: item.path,
    icon: 'circle-small',
    opens: opensFor('asset'),
  });
  return ASSET_CATEGORIES.map((category) => {
    const catFolders = folders
      .filter((folder) => folder.category === category)
      .slice()
      .sort((a, b) => ((a.order || 0) - (b.order || 0)) || String(a.id).localeCompare(String(b.id)));
    const catItems = items.filter((item) => item.category === category);
    const children = [];
    catFolders.forEach((folder) => {
      const members = catItems.filter((item) => item.folder_id === folder.id);
      children.push({
        id: `${prefix}assets:folder:${folder.id}`,
        kind: 'asset_folder',
        folderId: folder.id,
        category,
        label: folder.name || folder.id,
        icon: 'folder',
        children: members.length ? members.map(assetNode) : undefined,
      });
    });
    catItems
      .filter((item) => !item.folder_id)
      .forEach((item) => children.push(assetNode(item)));
    return {
      id: `${prefix}assets:category:${category}`,
      kind: 'asset_category',
      category,
      label: assetCategoryLabel(labels, category),
      icon: 'folder',
      children: children.length ? children : undefined,
    };
  });
}

/** 该实验目的的有序树步骤；没有时回落单「设计」一步（b-542）。 */
function stepsOf(exp, experimentTypes) {
  const spec = experimentTypes && experimentTypes[exp.type];
  const steps = spec && Array.isArray(spec.tree_steps) ? spec.tree_steps : [];
  return steps.length ? steps : DEFAULT_STEPS;
}

/** 一个 step 的宿主；未声明 host 的老条目按顶层处理（b-769）。 */
function stepHost(step) {
  return (step && step.host) || HOST_TOP;
}

/** 一个 step 描述 → 树节点。 */
function stepNode(exp, step, labels, extra, prefix) {
  return Object.assign(
    {
      id: `${prefix || ''}exp:${exp.exp_id}:${step.kind}`,
      kind: step.kind,
      expId: exp.exp_id,
      label: term(labels, step.label_code, step.kind),
      icon: STEP_ICONS[step.kind] || 'circle-small',
      opens: opensFor(step.kind),
    },
    extra || {},
  );
}

/** 挂到宿主节点下的子项；kind 以 _entry 结尾时去掉后缀就是记录层录入面板键。
 *  宿主名只参与节点 id，不参与视图分派。 */
function hostedNode(exp, step, labels, hostKind, prefix) {
  return stepNode(exp, step, labels, {
    id: `${prefix || ''}exp:${exp.exp_id}:${hostKind}:${step.kind}`,
    recordKind: step.kind.endsWith('_entry')
      ? step.kind.slice(0, -'_entry'.length)
      : undefined,
  });
}

/* 板节点：只有声明了 ``plates`` 树步骤的目的才会走到这里（b-863）。 */
function plateNode(exp, plate, prefix) {
  return {
    id: `${prefix || ''}exp:${exp.exp_id}:plate:${plate.id}`,
    kind: 'plate',
    expId: exp.exp_id,
    plateId: plate.id,
    label: plate.name || plate.id,
    icon: 'layout-grid',
    tooltip: [plate.id, app.msg('tree.l117_0', { groups: plate.groups }), app.msg('tree.l117_1', { wells: plate.wells })].join(' · '),
  };
}

/* b-1569：项目级「未挂接板」分组节点——项目内未被任何实验 plate_ids 引用的板。
 * 未挂接板没有 expId，点击走板编辑器（以当前实验为上下文打开该板）。 */
function unlinkedPlateNode(plate, prefix) {
  return {
    id: `${prefix || ''}unlinked:plate:${plate.id}`,
    kind: 'unlinked_plate',
    plateId: plate.id,
    label: plate.name || plate.id,
    icon: 'layout-grid',
    tooltip: [plate.id, app.msg('tree.l117_0', { groups: plate.groups }), app.msg('tree.l117_1', { wells: plate.wells })].join(' · '),
  };
}

/** 实验节点的顶层步骤（host=top）。host 等于某个顶层步骤 kind 的条目挂到该步骤下
 *  （b-769：设计子树；只支持一层）。b-863：``plates`` 步骤的 children 来自
 *  ``platesByExp``，不再是每个实验无条件插入的固定节点。 */
function treeStepNodes(exp, experimentTypes, labels, plateList, prefix) {
  const steps = stepsOf(exp, experimentTypes);
  return steps
    .filter((step) => stepHost(step) === HOST_TOP)
    .map((step) => {
      const node = stepNode(exp, step, labels, undefined, prefix);
      if (step.kind === 'plates') {
        node.children = (plateList || []).map((plate) => plateNode(exp, plate, prefix));
      }
      const children = steps
        .filter((child) => stepHost(child) === step.kind)
        .map((child) => hostedNode(exp, child, labels, step.kind, prefix));
      if (children.length) node.children = children;
      return node;
    });
}

/** 挂在固定宿主（实验记录 / 分析）下的子项；服务端下发什么就渲染什么。 */
function hostedChildrenOf(exp, experimentTypes, labels, hostKind, prefix) {
  return stepsOf(exp, experimentTypes)
    .filter((step) => stepHost(step) === hostKind)
    .map((step) => hostedNode(exp, step, labels, hostKind, prefix));
}

/** b-1535：记录显示名优先级 title → summary → date → record_id。 */
export function recordNodeLabel(item) {
  const source = item || {};
  return String(source.title || source.summary || source.date || source.record_id || '');
}

/** b-1535：一条记录 → 树节点（点击打开该记录的独立标签页）。 */
function recordNode(exp, item, prefix) {
  const recordId = String(item.record_id || '');
  return {
    id: `${prefix}exp:${exp.exp_id}:records:record:${recordId}`,
    kind: 'record_entry',
    expId: exp.exp_id,
    recordId,
    label: recordNodeLabel(item),
    icon: 'pencil',
    opens: opensFor('record_entry'),
  };
}

/** b-1535：实验记录节点的子项 = 该实验全部记录（按归类文件夹分组，未归类平铺）。
 *  文件夹单层、按实验作用域；没有记录时返回空数组。
 *  b-1545：实验记录节点首位固定子节点「实验记录概览」（records_overview）打开概览，
 *  节点本身只展开 / 折叠；其余子项（归类文件夹 + 记录）顺序不变。 */
function recordTreeChildren(exp, labels, recordsByExp, recordGroups, prefix) {
  const records = ((recordsByExp && recordsByExp[exp.exp_id]) || []).slice();
  const groups = ((recordGroups && recordGroups.groups) || [])
    .filter((group) => group && group.experiment === exp.exp_id)
    .slice()
    .sort((a, b) => (a.order || 0) - (b.order || 0));
  const assignments = (recordGroups && recordGroups.assignments) || {};
  const knownGroupIds = new Set(groups.map((group) => group.id));
  const children = [];
  const grouped = new Set();
  groups.forEach((group) => {
    const members = records.filter((item) => assignments[item.record_id] === group.id);
    members.forEach((item) => grouped.add(item.record_id));
    children.push({
      id: `${prefix}exp:${exp.exp_id}:records:group:${group.id}`,
      kind: 'record_group',
      expId: exp.exp_id,
      groupId: group.id,
      label: group.name || group.id,
      icon: 'folder',
      children: members.length
        ? members.map((item) => recordNode(exp, item, prefix))
        : undefined,
    });
  });
  records.forEach((item) => {
    const assigned = assignments[item.record_id];
    if (assigned && knownGroupIds.has(assigned) && grouped.has(item.record_id)) return;
    children.push(recordNode(exp, item, prefix));
  });
  return children;
}

/** 分析节点的子项（b-643）。 */
function analysisChildNodes(exp, experimentTypes, labels, prefix) {
  return hostedChildrenOf(exp, experimentTypes, labels, HOST_ANALYSIS, prefix);
}

/**
 * 构建树模型（纯函数）。
 * @param {object} input {project, experiments, platesByExp, experimentTypes, labels, prefix}
 * @returns {Array} 根节点数组
 * prefix（b-976）：多项目森林里每个项目的节点命名空间，避免同名实验/板撞 id。
 */
function buildTreeBase({
  project,
  experiments,
  platesByExp,
  unlinkedPlates = [],
  experimentTypes,
  labels,
  prefix = '',
  recordsByExp = {},
  recordGroups = null,
  assetLibrary = null,
}) {
  const exps = experiments || [];
  const expNodes = exps.map((exp) => {
    const plateList = (platesByExp && platesByExp[exp.exp_id]) || [];
    /* b-1535：实验记录节点下平铺该实验全部记录 + 用户归类文件夹
       （树里的 RNA 测量录入 / qPCR结果录入 子入口已删除）。 */
    const recordsChildren = recordTreeChildren(
      exp, labels, recordsByExp, recordGroups, prefix,
    );
    const analysisChildren = analysisChildNodes(exp, experimentTypes, labels, prefix);
    /* b-863：板入口也由 tree_steps 声明——只有声明了 ``plates`` 步骤的目的才有
       板节点与「N 块板」tooltip；没有板目的不留「0 块板」的孤儿 tooltip。 */
    const stepNodes = treeStepNodes(exp, experimentTypes, labels, plateList, prefix);
    const node = {
      id: `${prefix}exp:${exp.exp_id}`,
      kind: 'experiment',
      expId: exp.exp_id,
      file: exp.file,
      label: exp.title || exp.exp_id,
      icon: TYPE_ICON[exp.type] || 'shapes',
      tour: SAMPLE_EXPERIMENT_TOURS[exp.exp_id],
      /* 顺序（b-639）：设计 / 计算试剂 → 板 → 实验记录（带子项）→ 分析；
         b-863：板的位置由注册表 tree_steps 的顺序决定。 */
      children: [
        /* b-1512：实验概览是实验子树首位固定子节点；实验父节点只展开 / 折叠。
           标签复用 shell.view.overview（zh 实验概览），不新增 label code。 */
        {
          id: `${prefix}exp:${exp.exp_id}:overview`,
          kind: 'overview_entry',
          expId: exp.exp_id,
          label: term(labels, 'shell.view.overview', '实验概览'),
          icon: 'info',
          opens: opensFor('overview_entry'),
        },
        ...stepNodes,
        /* 实验记录（b-583）：对所有实验目的都可用，固定挂在每个实验节点下。
           b-639 起它的录入子项按目的显隐（来自 tree_steps）。 */
        {
          id: `${prefix}exp:${exp.exp_id}:records`,
          kind: 'records_entry',
          expId: exp.exp_id,
          label: term(labels, 'shell.tree.records', 'records'),
          icon: 'pencil',
          opens: opensFor('records_entry'),
          /* b-1545：记录节点改作展开 / 折叠分组；首位子节点打开概览。 */
          children: [
            {
              id: `${prefix}exp:${exp.exp_id}:records:overview`,
              kind: 'records_overview',
              expId: exp.exp_id,
              label: term(labels, 'shell.tree.records_overview', '实验记录概览'),
              icon: 'info',
              opens: opensFor('records_overview'),
            },
            ...recordsChildren,
          ],
        },
        /* 分析入口（b-596）：与记录一样对所有实验目的都可用，固定挂在实验节点下。
           b-643：qPCR 分析作为它的子项（分析消费实验记录里的数据）。 */
        {
          id: `${prefix}exp:${exp.exp_id}:analysis`,
          kind: 'analysis_entry',
          expId: exp.exp_id,
          label: term(labels, 'shell.tree.analysis', 'analysis'),
          icon: 'sigma',
          opens: opensFor('analysis_entry'),
          children: analysisChildren.length ? analysisChildren : undefined,
        },
      ],
    };
    if (stepNodes.some((stepNodeItem) => stepNodeItem.kind === 'plates')) {
      node.tooltip = [app.msg('tree.l211_0', { length: plateList.length })].join(' · ');
    }
    return node;
  });

  const reagentValues = (project && project.reagents) || [];
  /* 溶液配制入口（b-404）：与项目试剂列表并列，常驻可点。 */
  const solutionEntry = {
    id: `${prefix}reagents:solution`,
    kind: 'solution_entry',
    label: term(labels, 'shell.tree.solution', '溶液配制'),
    icon: 'flask-conical',
    opens: opensFor('solution_entry'),
  };
  /* 环境暴露入口（b-1051）：已迁到项目同级顶层「环境暴露」分组，不再挂在试剂下。 */
  /* 空组保留分组并给占位行（b-390）：分组因此可展开，点击占位行打开列表视图。 */
  const reagentChildren = [solutionEntry].concat(
    reagentValues.length
      ? reagentValues.map((value, index) => ({
          id: `${prefix}reagent:${index}`,
          kind: 'reagent',
          label: reagentLabel(value),
          icon: 'circle-small',
          opens: opensFor('reagent'),
        }))
      : [
          {
            id: `${prefix}reagents:empty`,
            kind: 'empty',
            emptyFor: 'reagents',
            label: term(labels, 'shell.tree.reagents_empty', '暂无试剂'),
            icon: 'circle-small',
          },
        ],
  );
  const assetChildren = assetLibraryChildren(
    prefix, labels, project && project.assets, assetLibrary, opensFor,
  );
  /* b-1569：仅存在未挂接板时显示项目级「未挂接板」分组。 */
  const unlinkedPlateNodes = (unlinkedPlates || []).map((plate) => unlinkedPlateNode(plate, prefix));
  const unlinkedGroup = unlinkedPlateNodes.length
    ? [{
        id: `${prefix}group:unlinked_plates`,
        kind: 'unlinked_plates',
        label: term(labels, 'shell.tree.unlinked_plates', '未挂接板'),
        icon: 'layout-grid',
        children: unlinkedPlateNodes,
      }]
    : [];

  return [
    {
      id: `${prefix}project`,
      kind: 'project',
      label: (project && project.study_id) || '',
      icon: 'chevron-down',
      tour: project && project.sample ? SAMPLE_PROJECT_TOUR : undefined,
      tooltip: `${term(labels, 'shell.tree.project', '项目根')}：${(project && project.root) || ''}`,
      children: [
        {
          id: `${prefix}info`,
          kind: 'info',
          label: term(labels, 'shell.tree.project_info', '项目信息'),
          icon: 'info',
          opens: opensFor('info'),
        },
        {
          id: `${prefix}group:experiments`,
          kind: 'experiments',
          label: term(labels, 'shell.tree.experiments', '实验'),
          icon: 'test-tube-diagonal',
          children: expNodes,
        },
        ...unlinkedGroup,
        {
          id: `${prefix}group:reagents`,
          kind: 'reagents',
          label: term(labels, 'shell.tree.reagents', '试剂'),
          icon: 'flask-conical',
          children: reagentChildren,
        },
        {
          id: `${prefix}group:assets`,
          kind: 'assets',
          label: term(labels, 'shell.tree.assets', '素材'),
          icon: 'image',
          children: assetChildren,
        },
        {
          /* b-799：项目回收站。删除的实验先到这里，可恢复。 */
          id: `${prefix}trash`,
          kind: 'trash',
          label: term(labels, 'shell.tree.trash', '回收站'),
          icon: 'trash-2',
          opens: opensFor('trash'),
        },
      ],
    },
  ];
}

/** 项目节点 id / 子节点命名空间（b-976）：path 本身可含冒号，id 不解析，仅作键。 */
export function projectNodeId(path) {
  return `project:${path}`;
}

export function treePrefix(path) {
  return `project:${path}:`;
}

/**
 * 多项目森林（b-976）：根组 ``projects`` 下每个项目一个同级节点。
 * 只有活动项目展开子节点；非活动项目是一行（点击即切换）。
 */
function buildForestBase({
  projects,
  activePath,
  experiments,
  platesByExp,
  unlinkedPlates = [],
  experimentTypes,
  labels,
  recordsByExp = {},
  recordGroups = null,
  assetLibrary = null,
}) {
  let activeNode = null;
  const otherNodes = [];
  (projects || []).forEach((item) => {
    const path = String(item.path || '');
    if (activePath && path === activePath) {
      const [root] = buildTreeBase({
        project: {
          study_id: item.study_id || item.name || '',
          root: path,
          reagents: item.reagents || [],
          assets: item.assets || [],
          sample: Boolean(item.sample),
        },
        experiments,
        platesByExp,
        unlinkedPlates,
        experimentTypes,
        labels,
        prefix: treePrefix(path),
        recordsByExp,
        recordGroups,
        assetLibrary,
      });
      root.projectPath = path;
      root.active = true;
      root.sample = Boolean(item.sample);
      root.tooltip = item.tooltip || root.tooltip;
      activeNode = root;
      return;
    }
    const exists = item.exists !== false;
    otherNodes.push({
      id: projectNodeId(path),
      kind: 'project',
      projectPath: path,
      active: false,
      sample: Boolean(item.sample),
      label: item.name || path,
      icon: item.sample ? 'test-tube-diagonal' : 'folder',
      muted: !exists,
      disabled: !exists,
      disabledReason: !exists ? term(labels, 'shell.tree.project_missing', '项目目录不存在') : undefined,
      tour: item.sample ? SAMPLE_PROJECT_TOUR : undefined,
    });
  });
  const children = [];
  if (activeNode) children.push(activeNode);
  if (otherNodes.length) {
    /* b-1036：非活动项目收进默认折叠的「其他项目（N）」分组，避免左栏一长串。 */
    children.push({
      id: 'projects:others',
      kind: 'projects_other',
      label: `${term(labels, 'shell.tree.other_projects', '其他项目')}（${otherNodes.length}）`,
      icon: 'folder',
      children: otherNodes,
    });
  }
  /* b-1051：项目根同级顶层共享入口——化合物库叶节点 + 环境暴露分组（下挂 4 个单一职责视图）。 */
  const entitiesEntry = {
    id: 'shared:entities',
    kind: 'entities_entry',
    label: term(labels, 'shell.tree.entities', '化合物库'),
    icon: 'flask-conical',
    opens: opensFor('entities_entry'),
  };
  const exposureGroup = {
    id: 'shared:exposure',
    kind: 'exposure_group',
    label: term(labels, 'shell.tree.exposure_group', '环境暴露'),
    icon: 'circle-dot',
    children: [
      {
        id: 'shared:exposure:register',
        kind: 'exposure_register_entry',
        label: term(labels, 'shell.tree.exposure_register', '环境暴露登记'),
        icon: 'plus',
        opens: opensFor('exposure_register_entry'),
      },
      {
        id: 'shared:exposure:database',
        kind: 'exposure_entry',
        label: term(labels, 'shell.tree.exposure_database', '环境暴露数据库'),
        icon: 'folder',
        opens: opensFor('exposure_entry'),
      },
      {
        id: 'shared:exposure:convert',
        kind: 'exposure_convert_entry',
        label: term(labels, 'shell.tree.exposure_convert', '环境暴露换算'),
        icon: 'arrow-left-right',
        opens: opensFor('exposure_convert_entry'),
      },
      {
        id: 'shared:exposure:reference',
        kind: 'exposure_ref_entry',
        label: term(labels, 'shell.tree.exposure_ref', '环境暴露引用'),
        icon: 'book-open',
        opens: opensFor('exposure_ref_entry'),
      },
    ],
  };
  return [
    {
      id: 'projects',
      kind: 'projects',
      label: term(labels, 'shell.tree.projects', '项目'),
      icon: 'folder-open',
      children,
    },
    entitiesEntry,
    exposureGroup,
  ];
}

/* ---------------- 树贡献（b-1088：contributions.tree + 静态注册 / provider） ----------------
 * 内置骨架（项目 / 实验步骤 / 共享入口）仍由 buildTreeBase / buildForestBase 按数据现算；
 * 插件 / 运行时登记的 tree_node 描述符进入同一棵树：parent === 'root' 挂顶层，
 * 否则按节点 id（活动项目可省略 project:<path>: 前缀）挂到目标节点的 children 末尾。
 * 贡献节点按 order 升序（未给 order 按登记顺序）；同一 id 与已有节点冲突时跳过并 warn。
 * 嵌套贡献：某条的 parent 等于另一条贡献的 id 时挂到那条下面。
 * when token 在给出 context 时用 evaluateContext 过滤；未给 context 视为放行。 */
function contributedSortKey(item, index) {
  return [Number.isFinite(item && item.order) ? item.order : Infinity, index];
}

function contributedEntryLabel(item, labels) {
  const text = item.labelCode ? term(labels, item.labelCode, item.label || item.kind) : '';
  return text || item.label || item.kind;
}

function iconUrlFor(item) {
  if (!item.icon || typeof item.icon !== 'string') return '';
  const looksPath = item.icon.includes('/') || /\.[A-Za-z0-9]+$/.test(item.icon);
  if (!looksPath || !item.pluginId) return '';
  return `/plugins/${item.pluginId}/${item.icon}`;
}

function findTreeNode(nodes, parentId, prefixes) {
  for (const node of nodes || []) {
    if (!node) continue;
    if (node.id === parentId) return node;
    for (const prefix of prefixes) {
      if (prefix && node.id === `${prefix}${parentId}`) return node;
    }
    if (node.children && node.children.length) {
      const found = findTreeNode(node.children, parentId, prefixes);
      if (found) return found;
    }
  }
  return null;
}

/**
 * 把贡献节点挂到已有树模型上（返回同一根数组，纯函数式地克隆新节点对象）。
 * @param {Array} nodes 顶层节点数组（会被 append 顶层贡献）
 * @param {Array} contributions 贡献描述符数组（contributions.tree + provider 产出）
 * @param {Object} options {labels, context, prefixes}
 */
export function applyTreeContributions(nodes, contributions, options = {}) {
  const list = Array.isArray(contributions) ? contributions : [];
  if (!list.length) return nodes;
  const labels = options.labels || {};
  const context = options.context || null;
  const prefixes = Array.isArray(options.prefixes) ? options.prefixes.filter(Boolean) : [];
  const rejected = (item, why) => {
    if (typeof console !== 'undefined' && console.warn) {
      console.warn(`[tree] 树贡献 ${item && item.id ? item.id : '?'} 已跳过：${why}`);
    }
  };
  const seenIds = new Set();
  const collectIds = (items) => {
    (items || []).forEach((node) => {
      if (!node) return;
      if (node.id) seenIds.add(node.id);
      if (node.children) collectIds(node.children);
    });
  };
  collectIds(nodes);

  const accepted = [];
  const decided = [];
  list.forEach((item, index) => {
    if (!item || typeof item !== 'object') {
      rejected(item, '条目不是对象');
      return;
    }
    if (!item.id || typeof item.id !== 'string' || !item.kind || typeof item.kind !== 'string') {
      rejected(item, '缺少 id 或 kind');
      return;
    }
    if (seenIds.has(item.id) || decided.some((entry) => entry.item.id === item.id)) {
      rejected(item, `节点 id 重复：${item.id}`);
      return;
    }
    if (item.when && item.when !== 'always' && context) {
      const verdict = evaluateContext(item.when, context);
      if (!verdict.enabled) return;
    }
    const node = {
      id: item.id,
      kind: item.kind,
      label: contributedEntryLabel(item, labels),
      icon: item.icon || 'circle-small',
    };
    const iconUrl = iconUrlFor(item);
    if (iconUrl) {
      node.iconUrl = iconUrl;
      node.icon = '';
    }
    const opens = item.opens !== undefined && item.opens !== ''
      ? item.opens
      : opensFor(item.kind);
    if (opens !== undefined) node.opens = opens;
    if (item.command) node.command = item.command;
    if (item.when) node.when = item.when;
    node.contributed = true;
    node.pluginId = item.pluginId || '';
    accepted.push({ item, index, node });
  });

  const byId = new Map(accepted.map((entry) => [entry.item.id, entry]));
  const targets = new Map(); // target array | node -> entries
  const pushTarget = (key, entry) => {
    if (!targets.has(key)) targets.set(key, []);
    targets.get(key).push(entry);
  };
  accepted.forEach((entry) => {
    const { item } = entry;
    const parentRef = item.parent === 'root' || !item.parent
      ? 'root'
      : item.parent;
    if (parentRef === 'root') {
      pushTarget('__root__', entry);
      return;
    }
    if (byId.has(parentRef)) {
      pushTarget(byId.get(parentRef).node, entry);
      return;
    }
    const found = findTreeNode(nodes, parentRef, prefixes);
    if (!found) {
      rejected(item, `父节点 ${parentRef} 不存在`);
      return;
    }
    pushTarget(found, entry);
  });
  const sortEntries = (entries) => entries
    .slice()
    .sort((a, b) => {
      const ka = contributedSortKey(a.item, a.index);
      const kb = contributedSortKey(b.item, b.index);
      return ka[0] - kb[0] || ka[1] - kb[1];
    });
  /* 嵌套贡献先挂到父贡献节点，再把顶层贡献挂进根数组。 */
  accepted.forEach((entry) => {
    const children = targets.get(entry.node);
    if (children && children.length) {
      entry.node.children = sortEntries(children).map((child) => child.node);
    }
  });
  const rootEntries = targets.get('__root__') || [];
  rootEntries.forEach((entry) => {
    if (!(targets.get(entry.node) || []).length) {
      entry.node.children = undefined;
    }
  });
  sortEntries(rootEntries).forEach((entry) => nodes.push(entry.node));
  /* 挂到内置节点上的贡献也要补 children。 */
  accepted.forEach((entry) => {
    if (targets.has(entry.node)) return;
    /* 父节点目标不在 accepted 循环里时已由上面的 targets 处理。 */
  });
  /* 对内置父节点：targets 以真实节点对象为键，这里统一写入 children。 */
  targets.forEach((entries, key) => {
    if (key === '__root__' || accepted.some((entry) => entry.node === key)) return;
    const existing = Array.isArray(key.children) ? key.children : [];
    key.children = existing.concat(sortEntries(entries).map((entry) => entry.node));
  });
  return nodes;
}

function resolveContributionItems(options) {
  if (options && options.contributions !== undefined) return options.contributions;
  return registeredTreeNodes();
}

/** 构建树模型（纯函数；b-1088 起可带 contributions 或默认读 tree_node 注册表）。 */
export function buildTree(input, options = {}) {
  const base = buildTreeBase(input);
  const items = resolveContributionItems(options);
  const prefix = input && input.prefix ? input.prefix : '';
  return applyTreeContributions(base, items, {
    labels: (input && input.labels) || {},
    context: (options && options.context) || (input && input.context) || null,
    prefixes: prefix ? [prefix] : [],
  });
}

/** 多项目森林（b-976）：根组 ``projects`` 下每个项目一个同级节点。
 *  只有活动项目展开子节点；非活动项目是一行（点击即切换）。
 *  b-1088：可带 contributions（静态贡献 + provider 解析结果），默认读 tree_node 注册表。 */
export function buildForest(input, options = {}) {
  const forest = buildForestBase(input);
  const items = resolveContributionItems(options);
  const activePath = input && input.activePath ? String(input.activePath) : '';
  const prefixes = [];
  if (activePath) prefixes.push(treePrefix(activePath));
  return applyTreeContributions(forest, items, {
    labels: (input && input.labels) || {},
    context: (options && options.context) || (input && input.context) || null,
    prefixes,
  });
}

/** 按筛选词裁剪树；命中自身或任一后代即保留。 */
export function filterTree(nodes, query) {
  const needle = (query || '').trim().toLowerCase();
  if (!needle) return nodes;
  const walk = (node) => {
    const children = (node.children || []).map(walk).filter(Boolean);
    const hit = String(node.label || '').toLowerCase().includes(needle);
    if (!hit && children.length === 0) return null;
    /* b-1036：过滤时强制展开命中分支的祖先，折叠分组里的命中项也能看到。 */
    return { ...node, children, forceOpen: true };
  };
  return nodes.map(walk).filter(Boolean);
}

function nodeInView(node, view, context) {
  const owner = viewForTreeKind(node.kind);
  if (!owner || owner.id !== view) return false;
  if (node.kind === 'unlinked_plate') return node.plateId === context.plateId;
  if (node.expId != null && node.expId !== context.expId) return false;
  if (node.kind === 'plate' && node.plateId !== context.plateId) return false;
  return true;
}

/** 当前活动视图对应的树节点 id（b-1048）：按描述符 tree.kind/kinds 反向匹配，
 *  再按当前实验 / 板上下文过滤；多候选取主 kind 节点，其次选中节点，否则不标。 */
export function currentTreeNodeId(nodes, view, context = {}) {
  if (!nodes || !view) return null;
  const candidates = [];
  const walk = (list) => {
    for (const node of list || []) {
      if (!node) continue;
      if (nodeInView(node, view, context)) candidates.push(node);
      if (node.children && node.children.length) walk(node.children);
    }
  };
  walk(nodes);
  if (!candidates.length) return null;
  if (candidates.length === 1) return candidates[0].id;
  const owner = viewForTreeKind(candidates[0].kind);
  const mainKind = owner && owner.tree ? owner.tree.kind : null;
  const mains = candidates.filter((node) => node.kind === mainKind);
  if (mains.length === 1) return mains[0].id;
  if (context.selectedNodeId) {
    const selected = candidates.find((node) => node.id === context.selectedNodeId);
    if (selected) return selected.id;
  }
  return null;
}

/**
 * 渲染树。回调：
 * onActivate(node)、onToggle(node)、onContext(node, event)
 * expanded 为 Set<nodeId>。
 */
export function renderTree(container, nodes, options) {
  const { expanded, selectedId, currentId = null, onActivate, onToggle, onContext } = options;
  container.innerHTML = '';

  const renderLevel = (list, parent) => {
    list.forEach((node) => {
      const hasChildren = Boolean(node.children && node.children.length);
      const isOpen = expanded.has(node.id) || Boolean(node.forceOpen);
      const row = document.createElement('button');
      row.type = 'button';
      row.className = 'tree-row' + (node.id === selectedId ? ' selected' : '');
      /* b-397：不可用节点不再靠「外观正常却点不动」；muted 是视觉提示，
         aria-disabled 让读屏也知道，而不是只在前端拦截点击。 */
      if (node.disabled || node.muted) row.classList.add('muted');
      if (node.disabled) {
        row.setAttribute('aria-disabled', 'true');
        row.title = node.disabledReason || app.term('tree.l355_0');
      }
      /* b-1048：当前活动视图对应的节点独立标灰（不与 .selected / .muted 复用）。 */
      if (currentId && node.id === currentId) {
        row.classList.add('current');
        row.setAttribute('aria-current', 'page');
      }
      row.setAttribute('role', 'treeitem');
      row.dataset.nodeId = node.id;
      row.dataset.kind = node.kind;
      if (node.tour) row.dataset.tour = node.tour;
      if (node.projectPath) row.dataset.projectPath = node.projectPath;
      if (hasChildren) row.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      if (node.id === selectedId) row.setAttribute('aria-selected', 'true');
      if (node.tooltip) row.title = node.tooltip;

      const twisty = document.createElement('span');
      twisty.className = 'tree-twisty';
      if (hasChildren) {
        twisty.classList.add('tox-icon');
        twisty.setAttribute('aria-hidden', 'true');
        twisty.innerHTML = iconSvg(isOpen ? 'chevron-down' : 'chevron-right', { size: 14 });
      } else {
        twisty.textContent = ' ';
      }
      if (hasChildren) {
        twisty.addEventListener('click', (event) => {
          event.stopPropagation();
          onToggle(node);
        });
      }

      const icon = document.createElement('span');
      icon.className = 'tree-icon';
      if (node.iconUrl) {
        const img = document.createElement('img');
        img.className = 'tree-icon-img';
        img.src = node.iconUrl;
        img.alt = '';
        icon.appendChild(img);
      } else if (hasIcon(node.icon)) {
        icon.classList.add('tox-icon');
        icon.setAttribute('aria-hidden', 'true');
        icon.innerHTML = iconSvg(node.icon, { size: 16 });
      } else {
        icon.textContent = node.icon || '';
      }

      const label = document.createElement('span');
      label.className = 'tree-label';
      label.textContent = node.label;

      row.appendChild(twisty);
      row.appendChild(icon);
      row.appendChild(label);
      if (node.badge) {
        const badge = document.createElement('span');
        badge.className = 'tree-badge';
        badge.textContent = node.badge;
        row.appendChild(badge);
      }

      row.addEventListener('click', (event) => onActivate(node, event));
      row.addEventListener('auxclick', (event) => {
        if (event.button !== 1) return;
        event.preventDefault();
        onActivate(node, event);
      });
      row.addEventListener('contextmenu', (event) => {
        event.preventDefault();
        onContext(node, event);
      });
      row.addEventListener('keydown', (event) => {
        if (event.key === 'ArrowRight' && hasChildren && !isOpen) {
          event.preventDefault();
          onToggle(node);
        } else if (event.key === 'ArrowLeft' && hasChildren && isOpen) {
          event.preventDefault();
          onToggle(node);
        }
      });
      parent.appendChild(row);

      if (hasChildren && isOpen) {
        const group = document.createElement('div');
        group.className = 'tree-children';
        group.setAttribute('role', 'group');
        parent.appendChild(group);
        renderLevel(node.children, group);
      }
    });
  };

  renderLevel(nodes, container);
}

/** 默认展开：项目森林根、活动项目、实验分组、以及指定实验。
 *  prefix 由 buildForest 的项目命名空间给出（b-976）；不传时保持旧的单项目 id。 */
export function defaultExpanded(expId, prefix = '') {
  /* b-1051：顶层共享「环境暴露」分组默认展开（共享入口不在项目前缀下）。
     b-1569：项目级「未挂接板」分组默认展开（仅节点存在时渲染）。 */
  const set = new Set(['projects', `${prefix}project`, `${prefix}group:experiments`, `${prefix}group:unlinked_plates`, 'shared:exposure']);
  /* b-1543：素材三类默认展开，素材节点直接可见（归类文件夹仍在各自类别下）。 */
  ASSET_CATEGORIES.forEach((category) => set.add(`${prefix}assets:category:${category}`));
  if (expId) set.add(`${prefix}exp:${expId}`);
  return set;
}
