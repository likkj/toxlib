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

import { viewForTreeKind } from './views_all.mjs';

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
  design: '≡',
  acute_design: '☠',
  chronic_design: '⏳',
  reagent_plan: '⚗',
  plates: '▦',
  rna: '⌁',
  qpcr: '≋',
  rna_entry: '⌁',
  qpcr_entry: '≋',
  lc50_entry: '∑',
  qpcr_analysis: '≋',
};

/* 描述符没给步骤时的降级：只显示「设计」一步（例如 /api/experiment-types 不可用）。 */
const DEFAULT_STEPS = [{ kind: 'design', label_code: 'shell.tree.design', host: HOST_TOP }];

/* 树节点图标按实验目的（b-387）；旧 type 键保留作兼容。 */
const TYPE_ICON = {
  acute_toxicity: '☠',
  antioxidant_capacity: '◐',
  qpcr: '≋',
  other: '▣',
  chronic_toxicity: '⏳',
  bca: '◐',
  mda: '◐',
  sod: '◐',
  gpx: '◐',
  cat: '◐',
};

function term(labels, code, fallback) {
  const entry = labels && labels[code];
  return (entry && entry.zh) || fallback;
}

function reagentLabel(value) {
  if (value && typeof value === 'object') return value.name || value.id || JSON.stringify(value);
  return String(value);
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
function stepNode(exp, step, labels, extra) {
  return Object.assign(
    {
      id: `exp:${exp.exp_id}:${step.kind}`,
      kind: step.kind,
      expId: exp.exp_id,
      label: term(labels, step.label_code, step.kind),
      icon: STEP_ICONS[step.kind] || '·',
      opens: opensFor(step.kind),
    },
    extra || {},
  );
}

/** 挂到宿主节点下的子项；kind 以 _entry 结尾时去掉后缀就是记录层录入面板键。
 *  宿主名只参与节点 id，不参与视图分派。 */
function hostedNode(exp, step, labels, hostKind) {
  return stepNode(exp, step, labels, {
    id: `exp:${exp.exp_id}:${hostKind}:${step.kind}`,
    recordKind: step.kind.endsWith('_entry')
      ? step.kind.slice(0, -'_entry'.length)
      : undefined,
  });
}

/* 板节点：只有声明了 ``plates`` 树步骤的目的才会走到这里（b-863）。 */
function plateNode(exp, plate) {
  return {
    id: `exp:${exp.exp_id}:plate:${plate.id}`,
    kind: 'plate',
    expId: exp.exp_id,
    plateId: plate.id,
    label: plate.name || plate.id,
    icon: '▦',
    tooltip: [plate.id, app.msg('tree.l117_0', { groups: plate.groups }), app.msg('tree.l117_1', { wells: plate.wells })].join(' · '),
  };
}

/** 实验节点的顶层步骤（host=top）。host 等于某个顶层步骤 kind 的条目挂到该步骤下
 *  （b-769：设计子树；只支持一层）。b-863：``plates`` 步骤的 children 来自
 *  ``platesByExp``，不再是每个实验无条件插入的固定节点。 */
function treeStepNodes(exp, experimentTypes, labels, plateList) {
  const steps = stepsOf(exp, experimentTypes);
  return steps
    .filter((step) => stepHost(step) === HOST_TOP)
    .map((step) => {
      const node = stepNode(exp, step, labels);
      if (step.kind === 'plates') {
        node.children = (plateList || []).map((plate) => plateNode(exp, plate));
      }
      const children = steps
        .filter((child) => stepHost(child) === step.kind)
        .map((child) => hostedNode(exp, child, labels, step.kind));
      if (children.length) node.children = children;
      return node;
    });
}

/** 挂在固定宿主（实验记录 / 分析）下的子项；服务端下发什么就渲染什么。 */
function hostedChildrenOf(exp, experimentTypes, labels, hostKind) {
  return stepsOf(exp, experimentTypes)
    .filter((step) => stepHost(step) === hostKind)
    .map((step) => hostedNode(exp, step, labels, hostKind));
}

/** 实验记录节点的子项（录入类，b-639）。 */
function recordsChildNodes(exp, experimentTypes, labels) {
  return hostedChildrenOf(exp, experimentTypes, labels, HOST_RECORDS);
}

/** 分析节点的子项（b-643）。 */
function analysisChildNodes(exp, experimentTypes, labels) {
  return hostedChildrenOf(exp, experimentTypes, labels, HOST_ANALYSIS);
}

/**
 * 构建树模型（纯函数）。
 * @param {object} input {project, experiments, platesByExp, experimentTypes, labels}
 * @returns {Array} 根节点数组
 */
export function buildTree({ project, experiments, platesByExp, experimentTypes, labels }) {
  const exps = experiments || [];
  const expNodes = exps.map((exp) => {
    const plateList = (platesByExp && platesByExp[exp.exp_id]) || [];
    /* b-639：实验记录的子项（RNA 测量录入 / qPCR结果录入）来自该目的的
       tree_steps；非 qPCR 目的没有这些步骤，记录节点就是普通入口。
       b-643：qPCR 分析归分析节点，不再放这里。 */
    const recordsChildren = recordsChildNodes(exp, experimentTypes, labels);
    const analysisChildren = analysisChildNodes(exp, experimentTypes, labels);
    /* b-863：板入口也由 tree_steps 声明——只有声明了 ``plates`` 步骤的目的才有
       板节点与「N 块板」tooltip；没有板目的不留「0 块板」的孤儿 tooltip。 */
    const stepNodes = treeStepNodes(exp, experimentTypes, labels, plateList);
    const node = {
      id: `exp:${exp.exp_id}`,
      kind: 'experiment',
      expId: exp.exp_id,
      file: exp.file,
      label: exp.title || exp.exp_id,
      icon: TYPE_ICON[exp.type] || '▣',
      /* 顺序（b-639）：设计 / 计算试剂 → 板 → 实验记录（带子项）→ 分析；
         b-863：板的位置由注册表 tree_steps 的顺序决定。 */
      children: [
        ...stepNodes,
        /* 实验记录（b-583）：对所有实验目的都可用，固定挂在每个实验节点下。
           b-639 起它的录入子项按目的显隐（来自 tree_steps）。 */
        {
          id: `exp:${exp.exp_id}:records`,
          kind: 'records_entry',
          expId: exp.exp_id,
          label: term(labels, 'shell.tree.records', 'records'),
          icon: '✎',
          opens: opensFor('records_entry'),
          children: recordsChildren.length ? recordsChildren : undefined,
        },
        /* 分析入口（b-596）：与记录一样对所有实验目的都可用，固定挂在实验节点下。
           b-643：qPCR 分析作为它的子项（分析消费实验记录里的数据）。 */
        {
          id: `exp:${exp.exp_id}:analysis`,
          kind: 'analysis_entry',
          expId: exp.exp_id,
          label: term(labels, 'shell.tree.analysis', 'analysis'),
          icon: '∑',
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
  const assetValues = (project && project.assets) || [];
  /* 溶液配制入口（b-404）：与项目试剂列表并列，常驻可点。 */
  const solutionEntry = {
    id: 'reagents:solution',
    kind: 'solution_entry',
    label: term(labels, 'shell.tree.solution', '溶液配制'),
    icon: '⚗',
    opens: opensFor('solution_entry'),
  };
  /* 环境暴露基准入口（b-425）：与溶液配制并列，常驻可点。 */
  const exposureEntry = {
    id: 'reagents:exposure',
    kind: 'exposure_entry',
    label: term(labels, 'shell.tree.exposure', '环境暴露基准'),
    icon: '◎',
    opens: opensFor('exposure_entry'),
  };
  /* 空组保留分组并给占位行（b-390）：分组因此可展开，点击占位行打开列表视图。 */
  const reagentChildren = [solutionEntry, exposureEntry].concat(
    reagentValues.length
      ? reagentValues.map((value, index) => ({
          id: `reagent:${index}`,
          kind: 'reagent',
          label: reagentLabel(value),
          icon: '·',
          opens: opensFor('reagent'),
        }))
      : [
          {
            id: 'reagents:empty',
            kind: 'empty',
            emptyFor: 'reagents',
            label: term(labels, 'shell.tree.reagents_empty', '暂无试剂'),
            icon: '·',
          },
        ],
  );
  const assetChildren = assetValues.length
    ? assetValues.map((value, index) => ({
        id: `asset:${index}`,
        kind: 'asset',
        label: reagentLabel(value),
        icon: '·',
        opens: opensFor('asset'),
      }))
    : [
        {
          id: 'assets:empty',
          kind: 'empty',
          emptyFor: 'assets',
          label: term(labels, 'shell.tree.assets_empty', '暂无素材'),
          icon: '·',
        },
      ];

  return [
    {
      id: 'project',
      kind: 'project',
      label: (project && project.study_id) || '',
      icon: '▾',
      tooltip: `${term(labels, 'shell.tree.project', '项目根')}：${(project && project.root) || ''}`,
      children: [
        {
          id: 'info',
          kind: 'info',
          label: term(labels, 'shell.tree.project_info', '项目信息'),
          icon: 'ⓘ',
          opens: opensFor('info'),
        },
        {
          id: 'group:experiments',
          kind: 'experiments',
          label: term(labels, 'shell.tree.experiments', '实验'),
          icon: '🧫',
          children: expNodes,
        },
        {
          id: 'group:reagents',
          kind: 'reagents',
          label: term(labels, 'shell.tree.reagents', '试剂'),
          icon: '⚗',
          children: reagentChildren,
        },
        {
          id: 'group:assets',
          kind: 'assets',
          label: term(labels, 'shell.tree.assets', '素材'),
          icon: '▤',
          children: assetChildren,
        },
        {
          /* b-799：项目回收站。删除的实验先到这里，可恢复。 */
          id: 'trash',
          kind: 'trash',
          label: term(labels, 'shell.tree.trash', '回收站'),
          icon: '🗑',
          opens: opensFor('trash'),
        },
      ],
    },
  ];
}

/** 按筛选词裁剪树；命中自身或任一后代即保留。 */
export function filterTree(nodes, query) {
  const needle = (query || '').trim().toLowerCase();
  if (!needle) return nodes;
  const walk = (node) => {
    const children = (node.children || []).map(walk).filter(Boolean);
    const hit = String(node.label || '').toLowerCase().includes(needle);
    if (!hit && children.length === 0) return null;
    return { ...node, children };
  };
  return nodes.map(walk).filter(Boolean);
}

/**
 * 渲染树。回调：
 * onActivate(node)、onToggle(node)、onContext(node, event)
 * expanded 为 Set<nodeId>。
 */
export function renderTree(container, nodes, options) {
  const { expanded, selectedId, onActivate, onToggle, onContext } = options;
  container.innerHTML = '';

  const renderLevel = (list, parent) => {
    list.forEach((node) => {
      const hasChildren = Boolean(node.children && node.children.length);
      const isOpen = expanded.has(node.id);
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
      row.setAttribute('role', 'treeitem');
      row.dataset.nodeId = node.id;
      row.dataset.kind = node.kind;
      if (hasChildren) row.setAttribute('aria-expanded', isOpen ? 'true' : 'false');
      if (node.id === selectedId) row.setAttribute('aria-selected', 'true');
      if (node.tooltip) row.title = node.tooltip;

      const twisty = document.createElement('span');
      twisty.className = 'tree-twisty';
      twisty.textContent = hasChildren ? (isOpen ? '▾' : '▸') : ' ';
      if (hasChildren) {
        twisty.addEventListener('click', (event) => {
          event.stopPropagation();
          onToggle(node);
        });
      }

      const icon = document.createElement('span');
      icon.className = 'tree-icon';
      icon.textContent = node.icon || '·';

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

/** 默认展开：项目根、实验分组、以及指定实验。 */
export function defaultExpanded(expId) {
  const set = new Set(['project', 'group:experiments']);
  if (expId) set.add(`exp:${expId}`);
  return set;
}
