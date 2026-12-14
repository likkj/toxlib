/* 新手教程数据（b-967 第一批：每个标签页一条；b-998 第二批：基础操作 + 按目的流程）。
 *
 * 纯数据，不碰 DOM：node --test 可直接 import 做校验（tests/ui/tour_data.test.mjs），
 * tour.mjs 只负责把这里的数据渲染成聚光灯导览。
 *
 * 第二批同样只往 TOURS 追加、把 id 加进 TOUR_ORDER；目录按 group 分组渲染，
 * 不用改引擎。基础操作与标签页教程共用同一批 data-tour 锚点（一个控件只能挂
 * 一个 data-tour），所以锚点唯一性按「源文件里恰好定义一次」校验，而不是按
 * 「只被一条教程引用」。
 *
 * 步骤模型（照《新手教程分步引导_待讨论》§5.2）：
 *   { title, body: [段落…], targets: ['data-tour 名'…], missingCallout? }
 * targets 里的每个名字在页面上对应一个 data-tour 锚点；找不到任何锚点时
 * 卡片居中并显示 missingCallout（动态区 / 未打开项目时的兜底）。
 *
 * 文案只写当前真实可用的能力（b-964 校正）：项目信息可编辑、剂量列默认显示、
 * qPCR 内置三图、分析结果可回读、分析插件动作已并入「导出」。
 * 不承诺：材料与方法段落（D-09）、设计模板库、急性/抗氧化界面结果面板。
 */

export const TOURS = {
  /* ---------------- 第二批：基础操作短导览（b-998） ----------------
   * 按 b-964 的高频交互清单编排；每条 2–5 步，锚点复用标签页教程已有的
   * data-tour，不重复往 DOM 上挂同名锚点。 */

  'base-project': {
    id: 'base-project',
    group: '基础操作',
    view: 'welcome',
    title: '打开与新建项目',
    steps: [
      {
        title: '打开已有项目',
        body: ['「打开文件夹…」选含 study.toxproj 的目录；欢迎页的最近项目也能一键打开。'],
        targets: ['tour-welcome-open'],
      },
      {
        title: '新建项目',
        body: [
          '「新建项目…」从研究编号起建一个空项目。',
          '受试物等字段先给的是占位值，建好后到「项目信息」页补。',
        ],
        targets: ['tour-welcome-new'],
      },
    ],
  },

  'base-experiment': {
    id: 'base-experiment',
    group: '基础操作',
    view: 'board',
    title: '新建实验',
    steps: [
      {
        title: '先有项目',
        body: ['新建实验必须已经打开项目；没有项目时相关菜单项是禁用的。'],
        targets: ['tour-menu-file'],
      },
      {
        title: '新建实验',
        body: ['点板编辑器工具栏的「新建实验」，或走「实验 → 新建实验…」。'],
        targets: ['tour-board-new-experiment'],
        missingCallout: '先打开一个项目，再回到板编辑器。',
      },
      {
        title: '选目的与指标',
        body: ['实验目的决定树里的步骤与可用指标；创建完成后在实验下拉里可以切换。'],
        targets: ['tour-board-exp'],
        missingCallout: '先打开一个项目并至少建一个实验。',
      },
    ],
  },

  'base-plate': {
    id: 'base-plate',
    group: '基础操作',
    view: 'board',
    title: '新建板与画板',
    steps: [
      {
        title: '先选实验',
        body: ['板属于某个实验；先在「实验」下拉里选定要画板的实验。'],
        targets: ['tour-board-exp'],
        missingCallout: '先打开项目并新建至少一个实验。',
      },
      {
        title: '新建板',
        body: ['点「新建板」填板编号与名称；同一实验下可建多块板。'],
        targets: ['tour-board-new-plate'],
        missingCallout: '先选中一个实验。',
      },
      {
        title: '选孔赋组',
        body: ['在网格里点选或拖选孔，再在左侧填组别前缀与重复数，点「赋组到选中孔」。'],
        targets: ['tour-board-grid'],
        missingCallout: '先在左侧项目树里打开一块板。',
      },
    ],
  },

  'base-design': {
    id: 'base-design',
    group: '基础操作',
    view: 'design',
    title: '设计组',
    steps: [
      {
        title: '每组一行',
        body: [
          '设计组表格每组一行：组编号、标签、组内动物数、剂量等。剂量列默认显示，没填的组留空即可。',
        ],
        targets: ['tour-design-groups'],
        missingCallout: '先在左侧选中一个实验。',
      },
      {
        title: '两个「重复」不是一回事',
        body: ['组内动物数是这一组放几只；生物学重复数是整个实验做几次，两者各自独立。'],
        targets: ['tour-design-treatnum'],
        missingCallout: '先在左侧选中一个实验。',
      },
      {
        title: '添加与保存',
        body: ['点「添加设计组」加一行；改完点「保存设计」写回实验文件。'],
        targets: ['tour-design-add-group'],
        missingCallout: '先在左侧选中一个实验。',
      },
      {
        title: '保存设计',
        body: ['保存会把本页改动（含目的专属字段）一次写回。'],
        targets: ['tour-design-save'],
        missingCallout: '先在左侧选中一个实验。',
      },
    ],
  },

  'base-record': {
    id: 'base-record',
    group: '基础操作',
    view: 'records',
    title: '录入数据',
    steps: [
      {
        title: '新建记录',
        body: ['「新建记录」打开长表表单；列名是 group / series / value / unit / replicate / sample / note。'],
        targets: ['tour-records-create'],
        missingCallout: '先选中一个实验；记录列表由页面动态渲染。',
      },
      {
        title: '导入酶标仪数据',
        body: ['已有仪器导出文件时用「导入酶标仪」，解析确认后按块生成记录行。'],
        targets: ['tour-records-import'],
        missingCallout: '先选中一个实验。',
      },
      {
        title: '保存后不可改',
        body: ['记录保存后不直接覆盖；要改就打开原记录，走修订入口另存一版。'],
        targets: ['tour-records-table'],
        missingCallout: '先至少保存一条记录。',
      },
    ],
  },

  'base-table': {
    id: 'base-table',
    group: '基础操作',
    view: 'analysis',
    title: '创建表格',
    steps: [
      {
        title: '添加数据表',
        body: ['分析页「添加数据表」先建一张表；表可以先建，勾选记录后主区即时生成。'],
        targets: ['tour-analysis-add-table'],
        missingCallout: '先选中一个实验。',
      },
      {
        title: '勾记录跑分析',
        body: ['勾选记录后点「分析…」选方法跑一次统计；分析依赖已安装的分析插件。'],
        targets: ['tour-analysis-open'],
        missingCallout: '先选中一个实验并录入记录。',
      },
      {
        title: '历史分析',
        body: ['跑过的分析从磁盘列回，可再次打开查看或导出。'],
        targets: ['tour-analysis-history'],
        missingCallout: '先选中一个实验。',
      },
    ],
  },

  'base-solution': {
    id: 'base-solution',
    group: '基础操作',
    view: 'solution',
    title: '计算配液',
    steps: [
      {
        title: '选计算模式',
        body: ['配制母液、浓度换算、稀释共用同一套计算，按需切换。'],
        targets: ['tour-solution-mode'],
        missingCallout: '先打开「溶液配制」页（欢迎页工具卡或菜单均可）。',
      },
      {
        title: '填参数计算',
        body: ['固体称质量、液体量体积，摩尔浓度要填摩尔质量；填好点「计算」。'],
        targets: ['tour-solution-calc'],
        missingCallout: '先打开「溶液配制」页并切到「配制母液」。',
      },
      {
        title: '结果与保存',
        body: ['结果显示在下方，可保存为项目产物。'],
        targets: ['tour-solution-result'],
        missingCallout: '先在「溶液配制」页点「计算」。',
      },
    ],
  },

  'base-delete': {
    id: 'base-delete',
    group: '基础操作',
    view: 'trash',
    title: '删除实验与回收站',
    steps: [
      {
        title: '删除入口',
        body: ['「实验 → 删除实验…」先让你勾选要一起处理的板 / 记录 / 运行 / 分析，再移入项目回收站。'],
        targets: ['tour-menu-experiment'],
      },
      {
        title: '回收站里恢复',
        body: ['项目回收站不会自动清理；选中条目点「恢复」即可放回原处。'],
        targets: ['tour-trash-restore'],
      },
      {
        title: '彻底删除',
        body: ['「删除所选」把条目送进系统回收站，之后由操作系统负责。'],
        targets: ['tour-trash-table'],
        missingCallout: '回收站为空时这里是空的；删除的实验会出现在这里。',
      },
    ],
  },

  'base-feedback': {
    id: 'base-feedback',
    group: '基础操作',
    view: 'welcome',
    title: '反馈问题',
    steps: [
      {
        title: '从帮助菜单进入',
        body: ['「帮助 → 使用体验反馈…」打开反馈窗口；说明会自动带上版本与当前界面。'],
        targets: ['tour-menu-help'],
      },
      {
        title: '写清问题与截图',
        body: ['写清问题和期望，截图可直接按 Ctrl+V 粘贴；点「保存」先落在本机。'],
        targets: ['tour-menu-help'],
      },
      {
        title: '发给我们',
        body: [
          '点「导出 zip」，优先把 zip 发到 likkjde@outlook.com。',
          '也可以把 zip 微信发给实验室同事，由同事转交；邮箱是主途径。',
        ],
        targets: ['tour-menu-help'],
      },
    ],
  },

  'base-export': {
    id: 'base-export',
    group: '基础操作',
    view: 'board',
    title: '导出数据',
    steps: [
      {
        title: '四个导出位置',
        body: ['板、试剂计划、记录、分析各自带导出，都在对应页面的菜单或按钮上。'],
        targets: ['tour-menu-experiment'],
      },
      {
        title: '板导出',
        body: ['板编辑器里可导出 7 列 CSV、SVG 与标签映射。'],
        targets: ['tour-board-grid'],
        missingCallout: '先在左侧项目树里打开一块板。',
      },
    ],
  },

  /* ---------------- 第二批：按实验目的流程教程（b-998） ----------------
   * project: '@sample' —— 由 shell 解析成随包示例项目并在开始前打开；
   * sample 字段与 sample_manifest.json 的实验编号一致，related 指向要串联的教程 id。 */

  'flow-acute': {
    id: 'flow-acute',
    group: '实验流程',
    view: 'design',
    title: '急性毒性流程',
    project: '@sample',
    sample: 'SAMPLE-ACUTE-01',
    related: ['design', 'acute', 'records', 'analysis'],
    steps: [
      {
        title: '示例项目已备好',
        body: ['教程开头会自动打开随包示例项目；首次会复制一份到本机，不改动原始文件。'],
        targets: ['tour-tree-sample-project'],
        missingCallout: '示例项目没打开成功；可从左侧项目树选中它。',
      },
      {
        title: '选中急性示例实验',
        body: ['示例项目打开后自动选中「急性毒性 LC50 预试」：树里按目的展开设计、急性设计、LC50 录入。'],
        targets: ['tour-tree-sample-acute'],
        missingCallout: '示例项目尚未打开或树未展开。',
      },
      {
        title: '按示例填设计组',
        body: ['组编号、剂量与动物数逐组填；保存后急性设计页用到这份设计。'],
        targets: ['tour-design-groups'],
        missingCallout: '先在左侧树里选中示例急性实验。',
      },
      {
        title: '保存设计',
        body: ['「保存设计」把设计组与急性字段一次写回实验文件。'],
        targets: ['tour-design-save'],
        missingCallout: '先在左侧树里选中示例急性实验。',
      },
      {
        title: '继续做急性设计与录入',
        body: [
          '树里打开「急性设计」填浓度与判据，再到「实验记录 → LC50 录入」录结果。',
          '这两段的细节见「急性设计」与「实验记录」教程。',
        ],
        targets: ['tour-tree-sample-acute'],
        missingCallout: '示例项目尚未打开。',
      },
    ],
  },

  'flow-antiox': {
    id: 'flow-antiox',
    group: '实验流程',
    view: 'reagent',
    title: '抗氧化流程',
    project: '@sample',
    sample: 'SAMPLE-ANTIOX-01',
    related: ['design', 'reagent', 'board', 'records'],
    steps: [
      {
        title: '示例项目已备好',
        body: ['教程开头自动打开随包示例项目，只在本机复制。'],
        targets: ['tour-tree-sample-project'],
        missingCallout: '示例项目没打开成功；可从左侧项目树选中它。',
      },
      {
        title: '选中抗氧化示例实验',
        body: ['示例项目打开后自动选中「抗氧化能力（MDA / SOD）」：树里展开设计、试剂计划、板。'],
        targets: ['tour-tree-sample-antiox'],
        missingCallout: '示例项目尚未打开或树未展开。',
      },
      {
        title: '处理数与重复',
        body: ['处理数、生物学 / 技术重复数默认取自实验设计，也能在本页临时改。'],
        targets: ['tour-reagent-treat'],
        missingCallout: '先在左侧树里选中示例抗氧化实验。',
      },
      {
        title: '算试剂用量',
        body: ['点「计算」得到每种试剂的用量与损耗。'],
        targets: ['tour-reagent-plan'],
        missingCallout: '先选中示例抗氧化实验。',
      },
      {
        title: '结果与后续',
        body: [
          '结果区按检测项目列出用量；保存为运行记录后去板页画板、记录页录吸光度。',
          '细节见「试剂计划」「板编辑器」「实验记录」教程。',
        ],
        targets: ['tour-reagent-result'],
        missingCallout: '先点过「计算」。',
      },
    ],
  },

  'flow-qpcr': {
    id: 'flow-qpcr',
    group: '实验流程',
    view: 'qpcr',
    title: 'qPCR 流程',
    project: '@sample',
    sample: 'SAMPLE-QPCR-01',
    related: ['design', 'reagent', 'rna', 'qpcr', 'records'],
    steps: [
      {
        title: '示例项目已备好',
        body: ['教程开头自动打开随包示例项目，只在本机复制。'],
        targets: ['tour-tree-sample-project'],
        missingCallout: '示例项目没打开成功；可从左侧项目树选中它。',
      },
      {
        title: '选中 qPCR 示例实验',
        body: ['示例项目打开后自动选中「qPCR 基因表达（Vtg）」：树里展开设计、试剂计划、板、RNA 与 qPCR。'],
        targets: ['tour-tree-sample-qpcr'],
        missingCallout: '示例项目尚未打开或树未展开。',
      },
      {
        title: '工具栏与参考图',
        body: ['选记录、参考基因与校准组；还能生成内置的三张参考图。'],
        targets: ['tour-qpcr-toolbar'],
        missingCallout: '先选中示例 qPCR 实验并录入记录。',
      },
      {
        title: '板图核对',
        body: ['96 孔板按状态着色，点孔核对仪器侧与设计侧字段。'],
        targets: ['tour-qpcr-board'],
        missingCallout: '先选中示例 qPCR 实验并录入记录。',
      },
      {
        title: '分组与 QC',
        body: [
          '分组聚合给出 ΔCt / ΔΔCt 与相对表达量，QC 与口径提示判断哪些孔可用。',
          'RNA 与 qPCR 结果的录入见「RNA 结果录入」「实验记录」教程。',
        ],
        targets: ['tour-qpcr-qc'],
        missingCallout: '先选中示例 qPCR 实验并录入记录。',
      },
    ],
  },

  'flow-other': {
    id: 'flow-other',
    group: '实验流程',
    view: 'overview',
    title: '其他目的流程',
    project: '@sample',
    sample: 'SAMPLE-OTHER-01',
    related: ['design', 'records', 'analysis'],
    steps: [
      {
        title: '示例项目已备好',
        body: ['教程开头自动打开随包示例项目，只在本机复制。'],
        targets: ['tour-tree-sample-project'],
        missingCallout: '示例项目没打开成功；可从左侧项目树选中它。',
      },
      {
        title: '选中其他目的示例实验',
        body: ['示例项目打开后自动选中「其他目的（行为学观察）」：这类实验树里只有设计一步，记录照常可用。'],
        targets: ['tour-tree-sample-other'],
        missingCallout: '示例项目尚未打开或树未展开。',
      },
      {
        title: '先看概览',
        body: ['概览汇总当前实验的设计要点。'],
        targets: ['tour-overview-summary'],
        missingCallout: '先在左侧树里选中示例实验。',
      },
      {
        title: '跑一次运行',
        body: ['「运行」按当前设计重算一份计划并落成运行记录。'],
        targets: ['tour-overview-run'],
        missingCallout: '先在左侧树里选中示例实验。',
      },
      {
        title: '设计与记录',
        body: [
          '设计组仍在「实验设计」页改；观察数据在「实验记录」里按长表录入。',
          '需要统计时去分析页建表勾记录；细节见对应标签页教程。',
        ],
        targets: ['tour-overview-summary'],
        missingCallout: '先在左侧树里选中示例实验。',
      },
    ],
  },

  'flow-chronic': {
    id: 'flow-chronic',
    group: '实验流程',
    view: 'design',
    title: '慢性毒性流程',
    project: '@sample',
    sample: 'SAMPLE-CHRONIC-01',
    related: ['design', 'records', 'analysis'],
    steps: [
      {
        title: '示例项目已备好',
        body: ['教程开头自动打开随包示例项目，只在本机复制。'],
        targets: ['tour-tree-sample-project'],
        missingCallout: '示例项目没打开成功；可从左侧项目树选中它。',
      },
      {
        title: '选中慢性示例实验',
        body: ['示例项目打开后自动选中「慢性毒性 21 天」：树里展开设计、慢性设计。'],
        targets: ['tour-tree-sample-chronic'],
        missingCallout: '示例项目尚未打开或树未展开。',
      },
      {
        title: '按示例填设计组',
        body: ['组编号、剂量、组内动物数逐组填；21 天观察按慢性设计页的字段展开。'],
        targets: ['tour-design-groups'],
        missingCallout: '先在左侧树里选中示例慢性实验。',
      },
      {
        title: '保存设计',
        body: ['「保存设计」把本页改动与慢性字段一次写回。'],
        targets: ['tour-design-save'],
        missingCallout: '先在左侧树里选中示例慢性实验。',
      },
      {
        title: '继续录观察数据',
        body: [
          '树里打开「慢性设计」补齐时间点，再在「实验记录」按长表录入观察数据。',
          '细节见「实验设计」「实验记录」教程。',
        ],
        targets: ['tour-tree-sample-chronic'],
        missingCallout: '示例项目尚未打开。',
      },
    ],
  },

  welcome: {
    id: 'welcome',
    group: '标签页教程',
    view: 'welcome',
    title: '欢迎页',
    steps: [
      {
        title: '打开已有项目',
        body: ['「打开文件夹…」选择含 study.toxproj 的目录，直接载入整个项目。'],
        targets: ['tour-welcome-open'],
      },
      {
        title: '新建项目',
        body: ['「新建项目…」从研究编号开始建一个空项目，之后按需加实验。'],
        targets: ['tour-welcome-new'],
      },
      {
        title: '常用工具',
        body: ['溶液配制、试剂计划、板布局、化合物库、qPCR 等都从这里的工具卡进入。'],
        targets: ['tour-welcome-tools'],
      },
      {
        title: '最近项目',
        body: ['打开过的项目列在这里，点一下即可回到上次的工作。'],
        targets: ['tour-welcome-recent'],
      },
    ],
  },

  board: {
    id: 'board',
    group: '标签页教程',
    view: 'board',
    title: '板编辑器',
    steps: [
      {
        title: '先选实验',
        body: ['板属于某个实验；先在「实验」下拉里选定要画的实验。'],
        targets: ['tour-board-exp'],
        missingCallout: '先打开项目并新建至少一个实验。',
      },
      {
        title: '再选板',
        body: ['在「板」下拉里选一块板；还没有板就点旁边的「新建板」。'],
        targets: ['tour-board-plate'],
        missingCallout: '先选中实验。',
      },
      {
        title: '选孔',
        body: ['点孔选中；按住拖拽可框选一片。右侧网格就是真实 96 孔布局。'],
        targets: ['tour-board-grid'],
        missingCallout: '先在左侧项目树里打开一块板。',
      },
      {
        title: '赋组',
        body: ['填组别前缀、生物学 / 技术重复数，再「赋组到选中孔」，组就画到板上。'],
        targets: ['tour-board-assign'],
        missingCallout: '先在左侧项目树里打开一块板。',
      },
    ],
  },

  overview: {
    id: 'overview',
    group: '标签页教程',
    view: 'overview',
    title: '实验概览',
    steps: [
      {
        title: '设计摘要',
        body: ['这里汇总当前实验的设计要点，点树里的实验节点即可切到这里。'],
        targets: ['tour-overview-summary'],
        missingCallout: '先在左侧资源管理器里选中一个实验。',
      },
      {
        title: '运行',
        body: ['「运行」按当前实验设计重算一份计划并落成运行记录；它不带界面输入。'],
        targets: ['tour-overview-run'],
        missingCallout: '先在左侧资源管理器里选中一个实验。',
      },
    ],
  },

  project: {
    id: 'project',
    group: '标签页教程',
    view: 'project',
    title: '项目信息',
    steps: [
      {
        title: '项目字段',
        body: ['研究编号、标题、目的、受试物等字段可在这里直接编辑，不再是只读。'],
        targets: ['tour-project-form'],
        missingCallout: '先打开一个项目。',
      },
      {
        title: '保存写回',
        body: ['改完点「保存项目信息」，内容写回项目的 study.toxproj。'],
        targets: ['tour-project-save'],
        missingCallout: '先打开一个项目。',
      },
    ],
  },

  design: {
    id: 'design',
    group: '标签页教程',
    view: 'design',
    title: '实验设计',
    steps: [
      {
        title: '设计组表格',
        body: ['每组一行：组编号、标签、组内动物数、剂量等。剂量列默认显示，没填的组留空即可。'],
        targets: ['tour-design-groups'],
        missingCallout: '先在左侧选中一个实验。',
      },
      {
        title: '添加设计组',
        body: ['「添加设计组」新建一行；组标签可留空，记录表里会退回组编号。'],
        targets: ['tour-design-add-group'],
        missingCallout: '先在左侧选中一个实验。',
      },
      {
        title: '重复设置',
        body: ['处理数会同步增删设计组；生物学重复数与「组内动物数」各自独立。'],
        targets: ['tour-design-treatnum'],
        missingCallout: '先在左侧选中一个实验。',
      },
      {
        title: '保存设计',
        body: ['「保存设计」把本页改动写回实验文件；急性 / 慢性专属字段也随这一次保存。'],
        targets: ['tour-design-save'],
        missingCallout: '先在左侧选中一个实验。',
      },
    ],
  },

  acute: {
    id: 'acute',
    group: '标签页教程',
    view: 'acute',
    title: '急性设计',
    steps: [
      {
        title: '浓度列表',
        body: ['浓度由你填写，软件只做校验、不生成梯度；判据提示参考 TG 202，只提示不阻止保存。'],
        targets: ['tour-acute-groups'],
        missingCallout: '先选中一个急性毒性实验。',
      },
      {
        title: '判据检查',
        body: ['这里显示判据适用性与检查结果。急性结果面板目前没有，结果需另做统计。'],
        targets: ['tour-acute-findings'],
        missingCallout: '先选中一个急性毒性实验。',
      },
    ],
  },

  qpcr: {
    id: 'qpcr',
    group: '标签页教程',
    view: 'qpcr',
    title: 'qPCR 分析',
    steps: [
      {
        title: '工具栏',
        body: ['选记录、参考基因与校准组；工具栏里还能生成内置的三张参考图（落盘 figures/*.svg）。'],
        targets: ['tour-qpcr-toolbar'],
        missingCallout: '先选中一个 qPCR 实验并录入记录。',
      },
      {
        title: '状态板图',
        body: ['96 孔板按状态着色，点孔查看仪器侧与设计侧字段。'],
        targets: ['tour-qpcr-board'],
        missingCallout: '先选中一个 qPCR 实验并录入记录。',
      },
      {
        title: '分组聚合',
        body: ['按组给出 ΔCt / ΔΔCt 与相对表达量；数值以最终确认为准。'],
        targets: ['tour-qpcr-groups'],
        missingCallout: '先选中一个 qPCR 实验并录入记录。',
      },
      {
        title: 'QC 与口径',
        body: ['QC 与口径提示帮你判断哪些孔可用；录入仍在「实验记录」里做。'],
        targets: ['tour-qpcr-qc'],
        missingCallout: '先选中一个 qPCR 实验并录入记录。',
      },
    ],
  },

  rna: {
    id: 'rna',
    group: '标签页教程',
    view: 'rna',
    title: 'RNA 结果录入',
    steps: [
      {
        title: '选定实验',
        body: ['这里只列「基因表达定量」实验；先选一个。'],
        targets: ['tour-rna-exp'],
        missingCallout: '先新建一个基因表达定量实验。',
      },
      {
        title: '录入 RNA',
        body: ['填浓度、纯度等信息；照片会复制进项目 assets/rna/，不依赖外部路径。'],
        targets: ['tour-rna-form'],
        missingCallout: '先选定一个基因表达定量实验。',
      },
      {
        title: '已录列表',
        body: ['录过的条目列在下表，可继续补充或查看照片。'],
        targets: ['tour-rna-table'],
        missingCallout: '先选定一个基因表达定量实验。',
      },
    ],
  },

  run: {
    id: 'run',
    group: '标签页教程',
    view: 'run',
    title: '运行详情',
    steps: [
      {
        title: '一次历史运行',
        body: ['产物、命令与当时的计划都只读显示，不会随之后的设计改动而变。'],
        targets: ['tour-run-detail'],
        missingCallout: '先从右栏「运行记录」点开一次运行。',
      },
      {
        title: '当时的计划',
        body: ['若这次运行带计划，下方会展开当时的计划明细。'],
        targets: ['tour-run-plan'],
        missingCallout: '这次运行没有计划明细，或尚未打开运行详情。',
      },
    ],
  },

  reagent: {
    id: 'reagent',
    group: '标签页教程',
    view: 'reagent',
    title: '试剂计划',
    steps: [
      {
        title: '处理数与重复',
        body: ['处理数、生物学 / 技术重复数默认取自实验设计，也能在本页改成临时值试算。'],
        targets: ['tour-reagent-treat'],
      },
      {
        title: '计算',
        body: ['「计算」得到每种试剂的用量；输入改过会提示结果已过期，需重算。'],
        targets: ['tour-reagent-plan'],
      },
      {
        title: '计算结果',
        body: ['结果区按检测项目列出用量与损耗；导出与打印都只认这一次计算。'],
        targets: ['tour-reagent-result'],
      },
      {
        title: '保存为运行记录',
        body: ['「保存为运行记录」落的是屏幕上这份计划，与概览页的「运行」重算不同。'],
        targets: ['tour-reagent-save'],
      },
    ],
  },

  reagents: {
    id: 'reagents',
    group: '标签页教程',
    view: 'reagents',
    title: '试剂列表',
    steps: [
      {
        title: '新增试剂',
        body: ['「新增试剂」录入项目内的试剂；编号唯一，之后不可改名。'],
        targets: ['tour-reagents-add'],
      },
      {
        title: '从溶液导入',
        body: ['已在溶液配制里算好的配方，可一键导入成试剂。'],
        targets: ['tour-reagents-import'],
      },
      {
        title: '试剂表',
        body: ['点一行看详情；浓度、溶剂、体积、批号与有效期都在这张表里。'],
        targets: ['tour-reagents-table'],
      },
    ],
  },

  assets: {
    id: 'assets',
    group: '标签页教程',
    view: 'assets',
    title: '素材列表',
    steps: [
      {
        title: '项目素材',
        body: ['项目引用的原始文件列在这里，路径来自项目文件。'],
        targets: ['tour-assets-title'],
      },
      {
        title: '素材表',
        body: ['目前界面不提供新增素材；需要时可继续在项目文件里登记。'],
        targets: ['tour-assets-table'],
      },
    ],
  },

  trash: {
    id: 'trash',
    group: '标签页教程',
    view: 'trash',
    title: '回收站',
    steps: [
      {
        title: '恢复',
        body: ['项目回收站永不自动清理；选中条目点「恢复」即可放回。'],
        targets: ['tour-trash-restore'],
      },
      {
        title: '彻底删除',
        body: ['「删除所选」把条目送进系统回收站，之后由操作系统负责。'],
        targets: ['tour-trash-table'],
        missingCallout: '回收站为空时这里是空的；删除的实验会出现在这里。',
      },
    ],
  },

  reference: {
    id: 'reference',
    group: '标签页教程',
    view: 'reference',
    title: '参考文档',
    steps: [
      {
        title: '搜索文档',
        body: ['按关键词筛选实验设计规范条目。'],
        targets: ['tour-reference-search'],
      },
      {
        title: '目录',
        body: ['固定引导与规则条目都在目录里，点一条在右侧阅读。'],
        targets: ['tour-reference-guides'],
      },
      {
        title: '正文',
        body: ['参考文档只读，不写项目数据。'],
        targets: ['tour-reference-content'],
      },
    ],
  },

  entities: {
    id: 'entities',
    group: '标签页教程',
    view: 'entities',
    title: '化合物库',
    steps: [
      {
        title: '导入化合物',
        body: ['「导入化合物」把浏览器里导出的 PubChem 网页归档写入共享库；没配共享库会先提示去设置。'],
        targets: ['tour-entities-import'],
      },
      {
        title: '搜索',
        body: ['按名称 / CAS / InChIKey 筛选已导入的化合物。'],
        targets: ['tour-entity-search'],
      },
      {
        title: '详情',
        body: ['点一行在右侧看详情，可打开原始记录或归档。'],
        targets: ['tour-entity-detail'],
      },
    ],
  },

  solution: {
    id: 'solution',
    group: '标签页教程',
    view: 'solution',
    title: '溶液配制',
    steps: [
      {
        title: '三种模式',
        body: ['配制母液、浓度换算、稀释共用同一套计算，按需切换。'],
        targets: ['tour-solution-mode'],
        missingCallout: '先打开「溶液配制」页（欢迎页工具卡或菜单均可）。',
      },
      {
        title: '计算',
        body: ['填好参数点「计算」；固体称质量、液体量体积，摩尔浓度要填摩尔质量。'],
        targets: ['tour-solution-calc'],
        missingCallout: '先打开「溶液配制」页并切到「配制母液」。',
      },
      {
        title: '结果',
        body: ['计算结果显示在下方，可保存为项目产物。'],
        targets: ['tour-solution-result'],
        missingCallout: '先在「溶液配制」页点「计算」，结果区才有内容。',
      },
    ],
  },

  exposure: {
    id: 'exposure',
    group: '标签页教程',
    view: 'exposure',
    title: '环境暴露基准',
    steps: [
      {
        title: '登记基准',
        body: ['把实测环境浓度按介质登记成基准，可附点位、采样时间与文献 DOI。'],
        targets: ['tour-exposure-add'],
        missingCallout: '先打开「环境暴露基准」页（欢迎页工具卡或菜单均可）。',
      },
      {
        title: '换算',
        body: ['选一条基准，填有机碳分数、Koc / logKow 等参数后「换算」。'],
        targets: ['tour-exposure-convert'],
        missingCallout: '先打开「环境暴露基准」页，并在「环境基准」下拉里选一条。',
      },
      {
        title: '结果',
        body: ['换算给出统一口径下的基准与建议倍数；经验式会标出处与适用域，超范围会提示。'],
        targets: ['tour-exposure-detail'],
        missingCallout: '先选一条基准并点「换算」，结果区才有内容。',
      },
    ],
  },

  settings: {
    id: 'settings',
    group: '标签页教程',
    view: 'settings',
    title: '设置',
    steps: [
      {
        title: '页签',
        body: ['通用、快捷键、存储位置、运行、插件、关于六个页签。'],
        targets: ['tour-settings-tabs'],
      },
      {
        title: '当前页内容',
        body: ['每个页签的内容显示在这里；关于页里有「重新查看教程」入口。'],
        targets: ['tour-settings-body'],
      },
      {
        title: '保存',
        body: ['保存后立即生效；快捷键与存储位置重启后仍生效。'],
        targets: ['tour-settings-save'],
      },
    ],
  },

  records: {
    id: 'records',
    group: '标签页教程',
    view: 'records',
    title: '实验记录',
    steps: [
      {
        title: '新建记录',
        body: ['记录是一条长表，列名 group / series / value / unit / replicate / sample / note。'],
        targets: ['tour-records-create'],
        missingCallout: '先选中一个实验；记录列表由页面动态渲染。',
      },
      {
        title: '筛选',
        body: ['按记录类型、日期与关键词筛选；列表随当前实验过滤。'],
        targets: ['tour-records-filter'],
        missingCallout: '先选中一个实验。',
      },
      {
        title: '已存记录',
        body: ['保存后的记录不直接覆盖；需要修改时走修订入口重存一版。'],
        targets: ['tour-records-table'],
        missingCallout: '先选中一个实验并至少存一条记录。',
      },
    ],
  },

  analysis: {
    id: 'analysis',
    group: '标签页教程',
    view: 'analysis',
    title: '分析',
    steps: [
      {
        title: '分析…',
        body: ['「分析…」选方法并挑记录跑一次统计；分析依赖内置的分析插件。'],
        targets: ['tour-analysis-open'],
        missingCallout: '先选中一个实验并录入记录。',
      },
      {
        title: '添加数据表',
        body: ['可先建数据表再勾记录；长表必填列与记录一致。'],
        targets: ['tour-analysis-add-table'],
        missingCallout: '先选中一个实验。',
      },
      {
        title: '历史分析',
        body: ['跑过的分析可从磁盘列回并打开；插件动作（如「导出」）在同一行右侧。'],
        targets: ['tour-analysis-history'],
        missingCallout: '先选中一个实验。',
      },
    ],
  },

  'analysis-result': {
    id: 'analysis-result',
    group: '标签页教程',
    view: 'analysis-result',
    title: '分析结果',
    steps: [
      {
        title: '结果标签页',
        body: ['每次分析会新开一个结果标签页，标题标明方法与批次。'],
        targets: ['tour-analysis-result-title'],
        missingCallout: '先从分析页跑一次分析，或打开一条历史分析。',
      },
      {
        title: '结果内容',
        body: ['统计表与图在这里显示；插件「导出」把数据与图交给你，不代跑 Prism。'],
        targets: ['tour-analysis-result-body'],
        missingCallout: '这个结果标签页还没有内容。',
      },
    ],
  },
};

/* 目录顺序（与视图导航顺序一致）。empty 页不单独成条。
 * b-998：基础操作与实验流程在前，标签页教程在后；目录按 group 分组渲染。 */
export const TOUR_ORDER = [
  'base-project',
  'base-experiment',
  'base-plate',
  'base-design',
  'base-record',
  'base-table',
  'base-solution',
  'base-delete',
  'base-feedback',
  'base-export',
  'flow-acute',
  'flow-antiox',
  'flow-qpcr',
  'flow-other',
  'flow-chronic',
  'welcome',
  'board',
  'overview',
  'project',
  'design',
  'acute',
  'qpcr',
  'rna',
  'run',
  'reagent',
  'reagents',
  'assets',
  'trash',
  'reference',
  'entities',
  'solution',
  'exposure',
  'settings',
  'records',
  'analysis',
  'analysis-result',
];
