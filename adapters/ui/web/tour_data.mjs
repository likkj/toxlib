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

/* b-1272：新手指引 id 用常量引用（不是宿主 DOM id，不扩 host_builtin_dom_ids 基线）。
 * b-1320：Agent 引导 id 同样引用常量（避免宿主 DOM id 扫描器误当成静态 DOM id）。 */
const ONBOARDING_ID = 'onboarding';
const AGENT_CHAT_TOUR_ID = 'agent-panel-chat';
const AGENT_SETTINGS_TOUR_ID = 'agent-panel-settings';

export const TOURS = {
  /* ---------------- b-1272：新手指引（宿主内建，独立分组） ----------------
   * 覆盖工作台全部界面区域与「新手第一步：初始化项目」。view 仍写 welcome
   * 供数据校验，但 keepView=true：不切欢迎页、保持用户当前项目与视图。
   * 默认收起的右栏 / 底部面板用 reveal 交由宿主步骤钩子临时展开，切步或关闭时
   * 恢复原布局。步骤较多（12 步）——测试对「新手指引」分组单独放宽到 12 步。 */
  [ONBOARDING_ID]: {
    id: ONBOARDING_ID,
    group: '新手指引',
    view: 'welcome',
    keepView: true,
    title: '新手指引',
    description: '按界面区域认识工作台，并以初始化项目开始第一个项目。',
    steps: [
      {
        title: '认识工作台',
        body: [
          'toxlib 是本地实验设计工作台：顶部是标题栏与六个菜单（文件 / 编辑 / 视图 / 实验 / 参考 / 帮助）。',
          '中间「搜索」或 Ctrl+F 打开命令面板；右上三个布局按钮分别切换资源管理器、底部面板与右侧栏。',
          '第一次使用请先看后面的「新手第一步：初始化项目」；指引不会切换或关闭你当前的项目与视图。',
        ],
        targets: ['tour-titlebar', 'tour-menubar', 'tour-palette-open', 'tour-layout-controls'],
        missingCallout: '顶栏暂时不可见；请先放大窗口或回到 toxlib 主界面。',
      },
      {
        title: '最左活动栏',
        body: [
          '活动栏从上到下：资源管理器（▤，Ctrl+Shift+E 显隐左侧项目树）、搜索（⌕，展开资源管理器并聚焦树筛选框）、化合物库（⚗，打开化合物库视图）、右侧栏（▥，切换右侧栏）、设置（⚙，打开设置视图）。',
          '插件也可以在活动栏追加条目；悬停图标可看提示与快捷键。',
        ],
        targets: ['tour-activity-bar'],
        missingCallout: '活动栏暂时不可见；可从视图菜单切换各区域。',
      },
      {
        title: '资源管理器',
        body: [
          '左侧资源管理器显示项目树：项目根、实验、设计、板、记录、分析等节点；顶部可按名称筛选，点节点在中间或新标签打开。',
          '未打开项目时显示空态，可点「打开文件夹…」；没有实验时可点「新建实验…」。',
        ],
        targets: ['tour-explorer', 'tour-explorer-empty'],
        missingCallout: '资源管理器已收起；按 Ctrl+Shift+E 或点活动栏资源管理器图标展开。',
      },
      {
        title: '中央标签页与工作区',
        body: [
          '顶部是已打开标签页；下面的标签页头部有返回 / 前进、当前路径与模式占位，以及「其他选项」菜单（刷新、复制路径、关闭其他 / 右侧等）。',
          '主工作区按标签页切换视图：欢迎页、板编辑器、实验概览、项目信息、实验设计、记录、分析、qPCR、试剂 / 素材、参考、化合物库、环境暴露、设置等（内置 24 个可导航视图，部分由插件启用）。',
        ],
        targets: ['tour-editor-tabs', 'tour-tab-header', 'tour-editor-views'],
        missingCallout: '当前没有打开的标签页；可从文件菜单新建 / 打开项目或按 Ctrl+T 新开欢迎标签。',
      },
      {
        title: '右侧栏',
        body: [
          '右侧栏默认收起，打开后只有「本页信息」（名词索引 / 本页习惯 / 可用分析后端）与插件注册的「Agent」两个页签；运行记录已移到底部面板，通知在状态栏最右下角。',
          '打开方式：活动栏右侧栏图标、右上布局按钮，或「视图 → 右侧栏」；点右栏页签右侧的收起图标可收起。',
        ],
        targets: ['tour-right-panel-tabs', 'tour-right-panel'],
        missingCallout: '右侧栏没有展开；点活动栏 ▥ 或布局按钮即可打开。',
        reveal: 'right-panel',
      },
      {
        /* b-1440：文字选中演示步骤——宿主 prepareStep 按 selectTextDemo 程序化选中
         * 当前视图正文文字并回填名词索引搜索框；rightTab 把右栏切到 terms 展示过滤结果。 */
        title: '选中文字：名词索引搜索与引用到 Agent',
        body: [
          '在主区正文里用左键拖选文字（或双击选词），松手后出现浮动工具条；也可以右键选中文字打开选区菜单。',
          '浮动工具条 / 右键菜单有两个消费动作：「在名词索引中搜索」把选中文字填入右栏「本页信息 → 名词索引」搜索框并过滤术语（本步已选中正文文字并回填示例）。',
          '「引用到Agent」把选中文字连同当前界面上下文引用到右栏 Agent 页签，是另一条消费路径。',
        ],
        targets: ['tour-editor-views'],
        reveal: 'right-panel',
        rightTab: 'terms',
        selectTextDemo: true,
        missingCallout: '当前视图没有可选中的正文文字；打开任意项目视图后重看本步即可看到选区演示。',
      },
      {
        title: '底部面板',
        body: [
          '底部面板默认收起，分「问题」「输出」「运行记录」三页：接口错误与警告列在问题页，计算与操作结果写在输出页，运行记录按当前选中的实验过滤并随切实验刷新。',
          '按 Ctrl+`、点右上布局按钮或「视图 → 底部面板」展开 / 收起；出现错误时也会自动展开。',
        ],
        targets: ['tour-bottom-panel'],
        missingCallout: '底部面板没有展开；按 Ctrl+` 或「视图 → 底部面板」打开。',
        reveal: 'bottom-panel',
      },
      {
        title: '状态栏',
        body: [
          '底部状态栏保持极简：当前项目、面包屑、选区计数、最近操作提示，以及最右下角的通知铃铛（点开按实验分组的通知中心，可滚动、可全部清除）。',
          '只读标识与问题数只在只读 / 有问题时出现；计算器版本、界面版本与保存时间不再常驻状态栏（版本信息见「设置 → 关于」）。',
        ],
        targets: ['tour-status-bar'],
        missingCallout: '状态栏暂时不可见；请先放大窗口高度。',
      },
      {
        title: '新手第一步：初始化项目',
        body: [
          '有项目时从「文件 → 新建项目…」新建另一个项目；也可在命令面板搜索并执行 new-project，或在板编辑器空态点「初始化为项目」。',
          '「新建项目」对话框里：①「项目根」填一个要新建项目的目录（可点「浏览…」选目录；空目录或新建目录，不要选已有 study.toxproj 的目录）；②「项目编号（可选）」留空则按目录名生成；③点「初始化为项目」。',
          '提交后服务端创建 study.toxproj、experiments/、library/、assets/、runs/、.toxlocal/ 并自动打开项目。',
          '受试物与化合物先给占位值（W_PROJECT_PLACEHOLDER），建好后到「项目信息」补全。',
          '如果目录里已有 study.toxproj，会报 E_PROJECT_EXISTS——已有项目请改用「打开文件夹…」或欢迎页最近项目。',
        ],
        targets: ['tour-menu-file'],
        missingCallout: '文件菜单暂时不可见？请确认在 toxlib 主界面；从文件 → 新建项目… 也可打开。',
        /* b-1297：第 8 步按当前激活视图选变体，仍是 1 个逻辑步骤（总步数 11 / 进度点 11 不变）。
         * workspace：有项目主工作台，聚光文件菜单；welcome：欢迎页，聚光「打开文件夹…」与「新建项目…」。 */
        variants: {
          workspace: {
            title: '新手第一步：初始化项目',
            body: [
              '有项目时从「文件 → 新建项目…」新建另一个项目；也可在命令面板搜索并执行 new-project，或在板编辑器空态点「初始化为项目」。',
              '「新建项目」对话框里：①「项目根」填一个要新建项目的目录（可点「浏览…」选目录；空目录或新建目录，不要选已有 study.toxproj 的目录）；②「项目编号（可选）」留空则按目录名生成；③点「初始化为项目」。',
              '提交后服务端创建 study.toxproj、experiments/、library/、assets/、runs/、.toxlocal/ 并自动打开项目。',
          '受试物与化合物先给占位值（W_PROJECT_PLACEHOLDER），建好后到「项目信息」补全。',
              '如果目录里已有 study.toxproj，会报 E_PROJECT_EXISTS——已有项目请改用「打开文件夹…」或欢迎页最近项目。',
            ],
            targets: ['tour-menu-file'],
            missingCallout: '文件菜单暂时不可见？请确认在 toxlib 主界面；从文件 → 新建项目… 也可打开。',
          },
          welcome: {
            title: '新手第一步：初始化项目',
            body: [
              '欢迎页有两种入口：已有项目点「打开文件夹…」选含 study.toxproj 的目录（最近项目列表也能一键打开）；要从头新建点「新建项目…」。',
              '「新建项目」对话框里：①「项目根」填一个要新建项目的目录（可点「浏览…」选目录；空目录或新建目录，不要选已有 study.toxproj 的目录）；②「项目编号（可选）」留空则按目录名生成；③点「初始化为项目」。',
              '提交后服务端创建 study.toxproj、experiments/、library/、assets/、runs/、.toxlocal/ 并自动打开项目。',
          '受试物与化合物先给占位值（W_PROJECT_PLACEHOLDER），建好后到「项目信息」补全。',
              '如果目录里已有 study.toxproj，会报 E_PROJECT_EXISTS——已有项目请改用「打开文件夹…」或最近项目。',
            ],
            targets: ['tour-welcome-open', 'tour-welcome-new'],
            missingCallout: '欢迎页入口当前不可见？可切到欢迎标签（Ctrl+T），或从文件 → 新建项目… 打开。',
          },
        },
      },
      {
        title: '补全项目信息',
        body: [
          '项目打开后，在左侧项目树展开项目根，点「项目信息」：填写研究编号、标题、目的、受试物、化合物关联、伦理、地点、周期、背景与立足点，点「保存项目信息」写回 study.toxproj。',
          '这里也会提示受试物 / 化合物先给的是占位值，建好后回来补齐。',
        ],
        targets: ['tour-explorer', 'tour-project-form'],
        missingCallout: '在左侧资源管理器展开项目根并点「项目信息」，即可编辑并保存项目字段。',
      },
      {
        title: '下一步：新建实验',
        body: [
          '在项目里点板编辑器工具栏「新建实验」或「实验 → 新建实验…」（Ctrl+N）：填实验编号、实验目的、检测指标与可选标题；「从示例开始」可整条复制板 / 记录 / 分析。',
          '创建后可在实验下拉切换；后续流程可按目录里的「实验流程」教程走一遍。',
        ],
        targets: ['tour-menu-experiment', 'tour-board-new-experiment'],
        missingCallout: '「实验 → 新建实验…」始终可用（需先打开项目）；创建后可从左侧项目树进入实验。',
      },
      {
        title: '命令面板与帮助入口',
        body: [
          '顶栏「搜索」或 Ctrl+F 打开命令面板（焦点在资源管理器时 Ctrl+F 用于筛选项目树，在输入框 / 对话框内不劫持）：可搜功能、实验与板、运行记录，以及全部教程。',
          '帮助菜单有「新手指引…」（随时重看本指引）与「新手教程…」（全部教程目录）；设置 → 关于可「重新查看教程」；右栏「本页信息」→「本页教程」看当前视图教程。',
        ],
        targets: ['tour-palette-open', 'tour-menu-help'],
        missingCallout: '顶栏搜索按钮或帮助菜单不可见时，可用 Ctrl+F 与 Ctrl+? 打开命令面板 / 教程目录。',
      },
    ],
  },

  /* ---------------- b-1320：Agent 引导（右栏 Agent 页签 + Agent 面板设置） ----------------
   * 锚点全部写在 plugins/agent-panel/web/{tab.mjs,settings_panel.mjs} 的 data-tour 上；
   * 右栏引导 keepView 并用 rightTab 切到 Agent 页签（reveal 展开右栏），弹层步骤
   * agentPopover 由宿主临时点击芯片打开；设置页引导 keepView 并用 settingsPanel /
   * settingsSubTab 切到设置 → 插件 → Agent 面板设置与对应子页签。目标缺失 / 隐藏时
   * 引擎跳过该锚点，全部找不到时卡片居中 + missingCallout，不阻断聊天操作。 */
  [AGENT_CHAT_TOUR_ID]: {
    id: AGENT_CHAT_TOUR_ID,
    group: 'Agent 引导',
    view: 'welcome',
    keepView: true,
    title: '右栏 Agent',
    description: '认识右栏 Agent：会话、模型与权限、输入发送、上下文用量和设置入口。',
    steps: [
      {
        title: '右栏 Agent 与新手引导入口',
        body: [
          '这里是右栏「Agent」页签：Claude / Codex / dsh / Hermes 的本地会话面板，消息、工具卡、审批与问答都在中间消息区滚动显示。',
          '右上「?」是永久的新手引导入口，随时可点它重播本教程；「⚙」打开 Agent 设置页。',
        ],
        targets: ['tour-agent-root', 'tour-agent-header', 'tour-agent-guide', 'tour-agent-events'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '右栏 Agent 页签尚未打开或插件未启用；打开活动栏「右侧栏」并切到 Agent 页签后再看本步。',
      },
      {
        title: '会话标签：新建与切换',
        body: [
          '输入框上方的标签条切换已打开的会话标签（输入框上方只剩标签行）；点「＋」新建空白会话标签（发送首条消息才启动），点「✎」新建对话，关闭标签只解绑不停止后台会话。',
          '标签交互：右键弹出菜单（重命名标签… / 显示编号 #N / 左移 / 关闭标签；首标签左移置灰，仅 1 个标签时关闭置灰）。',
          '双击标签标题内联改名，拖拽排序，中键关闭该标签；「显示编号」开启后在标题前显示 #1、#2…。',
          '点「☰」展开历史会话抽屉，可搜索、筛选并恢复旧会话；「↻」刷新当前状态。',
        ],
        targets: ['tour-agent-tabs', 'tour-agent-new-session', 'tour-agent-history', 'tour-agent-sessions'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '当前未渲染会话标签栏；确认 Agent 页签处于激活状态。',
      },
      {
        title: '提供商与模型菜单',
        body: [
          '点右下模型芯片打开菜单：提供商下拉在 Claude / Codex / dsh / Hermes 之间切换；模型列表首项是「跟随 CLI 默认」，其余是设置里已启用的可见模型。',
          '选择会实时应用到当前会话；无活跃会话时用于下一个新建标签。芯片上按方向键可打开菜单并用方向键 / Home / End 导航，Enter 选择，Esc 关闭并归还焦点。',
        ],
        targets: ['tour-agent-model-chip', 'tour-agent-model-popover', 'tour-agent-provider', 'tour-agent-model-list'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        agentPopover: 'model',
        missingCallout: '模型菜单暂不可见；点底部模型芯片（✳ 默认模型）即可打开。',
      },
      {
        title: '权限模式与 Shift+Tab',
        body: [
          '点权限芯片打开权限模式菜单：按 provider 列出合法权限模式（自动 / 手动 / 自动编辑 / 跳过审批（危险） 等），行内显示图标、说明与当前 ✓。',
          '在输入框里按 Shift+Tab 快速循环切换权限模式；当前模式显示在底部芯片上。',
        ],
        targets: ['tour-agent-mode-chip', 'tour-agent-mode-popover', 'tour-agent-permission-list'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        agentPopover: 'mode',
        missingCallout: '权限菜单暂不可见；点底部权限芯片或聚焦输入框按 Shift+Tab 即可切换。',
      },
      {
        title: '思考强度滑块',
        body: [
          '权限弹层下半是思考强度滑块：更快 ↔ 更深 调节当前模型的思考强度，松手实时应用到运行中的会话。',
          '当前模型不支持时显示「该模型不支持」并隐藏滑块；默认档位跟随 CLI 默认。',
        ],
        targets: ['tour-agent-effort-box', 'tour-agent-effort-range', 'tour-agent-mode-chip'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        agentPopover: 'mode',
        missingCallout: '该模型可能不支持思考强度；切到支持的模型后打开权限弹层可见滑块。',
      },
      {
        title: '输入框、底部工具行与发送快捷键',
        body: [
          '输入区是单个带边框容器：顶部附件 chips 行（横向滚动，无附件时整行隐藏；图片显示缩略图 + 文件名 + W×H + 移除 X，非图片显示名称 + 大小 + 移除 X）、中间 textarea、下方工具行。',
          '输入框下方工具行从左到右：＋附件（pdf/txt/md/csv/xlsx/png/jpg/jpeg，单文件 ≤10MB、单条消息 ≤5 个）、上下文用量圆环、权限模式芯片、模型芯片。',
          '最右空闲显示发送箭头，运行中只显示停止方块。',
          '在输入框 Ctrl+V 粘贴 png/jpg 图片会优先作为附件上传（忽略同时携带的文本，一次多张各成一 chip；纯文本保持默认粘贴），上传期间有中文提示并禁用发送。',
          '左键点击图片附件（输入框 chips 或消息气泡）打开预览弹窗（适应窗口 / 1:1、下载、Esc 或点遮罩关闭）。',
          '键盘：Enter 换行，Ctrl/⌘+Enter 发送，Ctrl/⌘+Shift+Enter 引导当前轮，Shift+Tab 切权限模式，Esc 中断 / 停止；输入为空时发送按钮禁用，新建或切换标签后会自动聚焦输入框。',
        ],
        targets: ['tour-agent-input'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '输入框当前不可见；确认右栏 Agent 页签已渲染。',
      },
      {
        title: '引导 / 排队 / 中断',
        body: [
          '运行中按 Ctrl/⌘+Enter 普通发送走排队（queue）；按 Ctrl/⌘+Shift+Enter 引导（steer）插话当前轮；入队消息标「排队中」，当前轮结束后按 FIFO 自动继续。',
          '按 Esc 中断当前轮（启动中则取消启动）：只中断当前轮，保留会话与历史，可继续发送。',
        ],
        targets: ['tour-agent-input', 'tour-agent-mode-chip'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '输入框当前不可见；确认右栏 Agent 页签已渲染。',
      },
      {
        title: '上下文用量圆环与弹窗',
        body: [
          '输入框下方工具行的 16×16 圆环显示上下文占用；点圆环或百分比打开「上下文用量」弹窗。',
          '弹窗显示模型、已用 / 上限 tokens、百分比（精确 / 估算）、进度条与分类明细；数据缺失显示 —，不伪造 0%；可刷新（摘要）/ 刷新（完整）。',
        ],
        targets: ['tour-agent-context-trigger', 'tour-agent-context-dialog'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '上下文用量按钮暂不可见；确认 Agent 页签状态栏已渲染。',
      },
      {
        title: '界面上下文 linkedContext',
        body: [
          '「界面上下文」芯片位于 footer 最底部（输入框与底部工具行下方），实时显示当前标签页派生出的 linkedContext（设计 / 板 / 分析 / 记录等按视图白名单派生）。',
          '每条消息按当前所在标签页实时带入界面上下文；点 × 可本会话暂停附带（可恢复）。',
          '在主区选中文字后点浮动工具条或右键菜单「引用到Agent」可冻结当前完整上下文并标「已引用」，切页或点取消引用回落实时。界面无法派生时芯片隐藏。',
        ],
        targets: ['tour-agent-linked-context', 'tour-agent-input'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '当前没有可关联的界面上下文（如欢迎页 / 未打开项目），芯片已隐藏。',
      },
      {
        title: '未配置提示横幅',
        body: [
          '顶部横幅仅在未配置（未检测到 CLI / 已停用）或模型未启用等警告时显示，不再显示项目根与 Node/npm/claude 版本行；点设置页「重新探测环境」可刷新状态。',
        ],
        targets: ['tour-agent-banner', 'tour-agent-events'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '横幅当前不可见；确认 Agent 页签已渲染。',
      },
      {
        title: '设置入口与重播',
        body: [
          '点右上「⚙」可直接打开「设置 → 插件 → 第三方插件 → Agent 面板（Agent 面板设置）」；也可从设置左栏进入。',
          '设置页内同样有「新手引导」按钮，可重播设置页引导；右上「?」可再次打开本教程。',
        ],
        targets: ['tour-agent-settings-entry', 'tour-agent-guide'],
        rightTab: 'agent-panel',
        reveal: 'right-panel',
        missingCallout: '设置入口按钮暂不可见；可从 设置 → 插件 → Agent 面板 进入。',
      },
    ],
  },

  [AGENT_SETTINGS_TOUR_ID]: {
    id: AGENT_SETTINGS_TOUR_ID,
    group: 'Agent 引导',
    view: 'settings',
    keepView: true,
    title: 'Agent 设置页',
    description: '配置 Agent 设置页：CLI、模型、权限、env 与安装。',
    steps: [
      {
        title: 'Agent 面板设置与子页签',
        body: [
          '这里是「设置 → 插件 → 第三方插件 → Agent 面板」的 Agent 面板设置：顶层页签有 通用 / 提供商 / 安装与依赖；「提供商」页内可切换 Claude / Codex / dsh / Hermes。',
          '右上「新手引导」可随时重播本页引导；右栏 Agent 页签的「?」可重播右栏引导。',
        ],
        targets: ['tour-agent-settings-root', 'tour-agent-settings-tabs', 'tour-agent-settings-guide'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'general',
        missingCallout: 'Agent 面板设置未加载；请确认 agent-panel 插件已启用并从设置左栏进入「Agent 面板」。',
      },
      {
        title: '通用：provider 与系统提示',
        body: [
          '通用页设置默认 provider（打开右栏 Agent 时预选）、下载来源模式、代理 URL、允许管理员安装。',
          '下方还有全局系统提示 systemPrompt（对 Claude / Codex / dsh / Hermes 均生效）。',
          '改完点「保存通用设置」；各子页签只保存本页字段。',
        ],
        targets: ['tour-agent-settings-general', 'tour-agent-settings-default-provider', 'tour-agent-settings-system-prompt', 'tour-agent-settings-save-general'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'general',
        missingCallout: '通用子页签内容尚未渲染；等待设置加载或切到「通用」。',
      },
      {
        title: '共享环境变量与环境片段',
        body: [
          '共享环境变量每行 KEY=VALUE，对所有 provider 生效。',
          '系统提示 systemPrompt 与 env 均拒绝敏感键（KEY / TOKEN / SECRET / AUTH 等）。',
          '环境片段可保存复用，并按片段范围插入到共享变量或对应 provider 的环境变量文本框。',
        ],
        targets: ['tour-agent-settings-shared-env', 'tour-agent-settings-snippets'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'general',
        missingCallout: '共享环境变量区尚未渲染；切到「通用」子页签查看。',
      },
      {
        title: 'Claude 子页签：CLI 路径',
        body: [
          '点 Claude 子页签：CLI 卡片显示检测状态 / 版本与来源；「CLI 路径」留空 = 自动检测（PATH、常见安装目录与 Windows 注册表），手填须为绝对路径。',
          '「清空并恢复自动检测」会清除自定义路径；保存时校验非法字符。',
        ],
        targets: ['tour-agent-settings-tab-claude', 'tour-agent-claude-cli', 'tour-agent-claude-clear-cli-path'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'claude',
        missingCallout: 'Claude 子页签尚未渲染；点 Claude 页签后再看本步。',
      },
      {
        title: '模型管理：可见模型与发现',
        body: [
          '可见模型区：点「发现模型」拉取 CLI 模型；可搜索 / 按 provider 筛选、拖动 ⋮⋮ 或按 ↑↓ 排序、设别名、× 移除或「全部清除」。',
          '模型选择、排序、别名、移除与全部清除会立即保存；不可用模型会标注并禁用。',
        ],
        targets: ['tour-agent-settings-tab-claude', 'tour-agent-claude-models', 'tour-agent-claude-discover', 'tour-agent-claude-clear-models'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'claude',
        missingCallout: '模型管理区尚未渲染；等待设置加载或切到 Claude 子页签。',
      },
      {
        title: '默认模型与 effortByModel',
        body: [
          '默认模型（defaultModel）留空时自动使用首个可用已选模型，显式选择优先。',
          '「每模型推理强度」按模型配置 effortByModel 档位；右栏 Effort 滑块就用这里的档位列表，不支持时显示「该模型不支持」。',
        ],
        targets: ['tour-agent-claude-default-model', 'tour-agent-claude-efforts'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'claude',
        missingCallout: '默认模型 / 推理强度区尚未渲染；切到 Claude 子页签查看。',
      },
      {
        title: '权限模式 / 专属项',
        body: [
          '默认权限模式（permissionMode）是新会话启动时的权限起点；「启用该 provider」开关控制它是否出现在右栏 Agent。',
          'Claude 专属还有 promptSuggestions、输出风格 outputStyle、加载用户设置与 Chrome 集成开关。',
        ],
        targets: ['tour-agent-claude-enabled', 'tour-agent-claude-permission'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'claude',
        missingCallout: '权限模式区尚未渲染；切到 Claude 子页签查看。',
      },
      {
        title: '环境变量与保存 / 重探 / 重置',
        body: [
          'provider 环境变量每行 KEY=VALUE，只允许对应前缀（Claude 为 ANTHROPIC_ / CLAUDE_）且拒绝敏感键名。',
          '本插件不自管 API key / 凭据。',
          '改完点「保存 Claude 设置」；「重新探测」刷新 CLI 状态；要重置可改回字段或「全部清除」模型列表。',
        ],
        targets: ['tour-agent-claude-env', 'tour-agent-claude-save', 'tour-agent-settings-reprobe'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'claude',
        missingCallout: '环境变量 / 保存区尚未渲染；切到 Claude 子页签查看。',
      },
      {
        title: 'Codex / dsh 专属项',
        body: [
          'Codex 子页签含沙箱模式 safeMode、允许 ultra 推理强度 enableUltraEffort、回复风格 / 详细程度 / 推理摘要。',
          'dsh 子页签含代码模式与预设插件 presetPlugins（YAML 插件行列表）；权限模式同样按 provider 合法枚举展示。',
        ],
        targets: ['tour-agent-settings-tab-codex', 'tour-agent-settings-tab-dsh'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'claude',
        missingCallout: 'Codex / dsh 子页签按钮尚未渲染；等待设置面板加载。',
      },
      {
        title: '安装与依赖子页签',
        body: [
          '安装与依赖页只读检测 Node / npm / 四个 CLI（Claude / Codex / dsh / Hermes）与 CC Switch。',
          '「检查更新」「全部升级」先生成只读计划，核对确认框后再执行。',
          '下载来源可手选并保留其余源做失败回退；本插件不自动安装，取消或过期不会执行任何命令。',
        ],
        targets: ['tour-agent-install-pane', 'tour-agent-settings-tab-install', 'tour-agent-install-check-updates', 'tour-agent-install-upgrade-all'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'install',
        missingCallout: '安装与依赖子页签尚未渲染；点「安装与依赖」页签后再看本步。',
      },
      {
        title: '复制提示词：交给你的 Agent 或自己配置',
        body: [
          '在安装与依赖页点「复制提示词」打开弹窗：里面是一段给用户自己的 agent 的配置提示词。',
          '提示词含 skill 位置（共享源与随包目录的 SKILL.md）、CLI 入口（toxlib.exe / shim，以及 toxlib --help、toxlib agent --help）。',
          '提示词还要求涉及安装、升级、改配置前先向我确认；toxlib 不自管凭据。',
          '可复制提示词让你的 agent 配置，也可自己逐项配置：在弹窗里点「复制提示词」后粘贴给你自己的 agent；Esc、点遮罩或「关闭」可关闭弹窗。',
        ],
        targets: ['tour-agent-install-copy-prompt', 'tour-agent-install-pane', 'tour-agent-settings-tab-install'],
        settingsPanel: 'agent-panel.settings',
        settingsSubTab: 'install',
        missingCallout: '「复制提示词」按钮尚未渲染；点「安装与依赖」页签后再看本步。',
      },
    ],
  },

  /* ---------------- 第二批：基础操作短导览（b-998） ----------------
   * 按 b-964 的高频交互清单编排；每条 2–5 步，锚点复用标签页教程已有的
   * data-tour，不重复往 DOM 上挂同名锚点。 */

  'base-project': {
    id: 'base-project',
    group: '基础操作',
    view: 'welcome',
    title: '打开与新建项目',
    description: '打开已有项目或从研究编号新建空项目，熟悉欢迎页的最近项目入口。',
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
    description: '在已有项目里新建实验，选择实验目的与检测指标，创建后可切换实验。',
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
    description: '为选中的实验新建板，并在 96 孔网格里点选或拖选孔位赋予组别。',
    steps: [
      {
        title: '先选实验',
        body: ['板属于某个实验；先在「实验」下拉里选定要画板的实验。'],
        targets: ['tour-board-exp'],
        missingCallout: '先打开项目并新建至少一个实验。',
      },
      {
        title: '新建板',
        body: ['点「新建板」填板编号与名称；同一实验下可建多块板。已在项目里的未挂接板也会列在左侧树的「未挂接板」分组，可右键挂接到 qPCR / 抗氧化能力实验。'],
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
    description: '在设计组表格里按组填写剂量与重复，分清组内动物数与生物学重复。',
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
    description: '为实验新建记录、填写四部分记录页与结果数据表、导入并计算抗氧化酶活性、保存修订。',
    steps: [
      {
        title: '新建记录（四部分记录页）',
        body: [
          '在实验的「实验记录」概览标签点「新建记录」，默认在当前标签页打开新建记录标签页（不新增标签）；按住 Ctrl / ⌘ 左键或中键点击才新开一个记录标签。',
          '记录页分四部分：页头是标题 / 摘要 / 实验日期 / 实验 / 记录类型 / 观察时点 / 操作人；正文依次为 1 实验目的、2 材料与方法、3 实验结果、4 结果分析。',
        ],
        targets: ['tour-records-create'],
        missingCallout: '先选中一个实验并展开「实验记录」节点，点首位子节点「实验记录概览」；记录概览与「新建记录」按钮由页面动态渲染。',
      },
      {
        title: '记录页页头与四部分',
        body: [
          '页头「标题」「摘要」决定记录显示名（优先 title，其次 summary / 日期 / record_id）；「实验日期」是文本输入框：单日写 2026/1/1 或 2026.1.1，区间写 2026.1.1-2026.2.2，非法日期会报错并阻止保存。',
          '「记录类型」在这里选：常规 / RNA / qPCR / LC50 / 抗氧化酶活性（树里已不再有「RNA 测量录入」「qPCR结果录入」子入口）；实验目的只有一个富文本输入，保存时按正文纯文本派生 purpose。四个正文区各带格式工具栏（H、B 粗体、I 斜体、U 下划线、S 删除线、列表、引用、代码、表格、链接、图片、分隔线、对齐、Ω、上标、下标）。',
        ],
        targets: ['tour-records-title', 'tour-records-summary', 'tour-records-date', 'tour-records-kind', 'tour-records-objective', 'tour-records-toolbar'],
        missingCallout: '先点「新建记录」或概览里的一行打开记录标签页，页头输入框与四部分才会渲染。',
      },
      {
        title: '记录表（数据表）',
        body: [
          '常规记录（记录类型=常规）在「3 实验结果」里显示结构化数据表网格：列按所属实验的设计组带出，可切「列表 / XY / 分组」三种列定义，双击列标题可改名。',
          '单击选格直接打字或双击编辑；Tab / Enter 移动（末行 Enter 自动加行），Ctrl+V 粘贴 Excel 区域，点行号打开行详情；旧长表文本收在同区「高级」折叠里。',
        ],
        targets: ['tour-records-grid'],
        missingCallout: '先点「新建记录」打开记录页，数据表网格在记录页「3 实验结果」里；教程遮罩会挡住按钮，可先关掉教程或另开一次。',
      },
      {
        title: '导入并计算抗氧化酶活性',
        body: [
          '在记录页页头把「记录类型」选为抗氧化酶活性，在「3 实验结果」的抗氧化酶活性面板管理有序导入卡片：点「新建导入」添加一项，每项选仪器文件（「浏览」选本机文件或从「从素材库选择」挑示例单指标文件）、实验板与指标，可改名（名称唯一）、上移下移、收起展开或删除。',
          '每项解析预览核对孔位，确认空白对照（只从板上组选择）与每个计算参数（默认按分析工作簿口径，均可自定义），点「计算活性」后该项保持展开并显示设计板 + 结果板（每孔酶活性数值）、孔详情（Ctrl 单击或 Shift 拖动多选看均值/标准差）与分组结果表；保存后重开记录默认全部收起，展开只读回显；结果行作为多指标酶活性进入分析数据表。',
        ],
        targets: ['tour-records-antiox'],
        missingCallout: '先点「新建记录」打开记录页，把记录类型选为抗氧化酶活性后，面板在「3 实验结果」里；教程遮罩会挡住按钮，可先关掉教程或另开一次。',
      },
      {
        title: '保存与修订',
        body: [
          '新建记录点「保存记录」写入项目，保存后当前标签切到新 record_id；记录不就地覆盖：打开旧记录直接可编辑，点「保存修订」走只增不改，产生新版本并切到新 record_id，旧版本仍保留可读。',
          '记录页底部还有「导出 xlsx」与「关闭标签」；归类文件夹随修订继承。',
        ],
        targets: ['tour-records-table'],
        missingCallout: '先至少保存一条记录并在概览列表里看到它。',
      },
    ],
  },

  'record-tabs': {
    id: 'record-tabs',
    group: '基础操作',
    view: 'records',
    title: '实验记录标签页',
    description: '认识实验记录概览标签与记录专属标签：替换、Ctrl+左键新开、切回、关闭与修订。',
    steps: [
      {
        title: '概览标签与记录专属标签',
        body: [
          '展开左侧项目树里的「实验记录」节点，点它的首位子节点「实验记录概览」，打开的是无 key 的「实验记录」概览标签：这里按记录类型、日期与搜索筛选本实验的全部记录。',
          '点概览里的一行或树里的一条记录，打开这条记录的专属标签页（key 为 record:<record_id>）；每条记录一个标签，标题显示记录显示名（优先标题，其次摘要 / 日期 / record_id）。',
        ],
        targets: ['tour-records-overview', 'tour-records-table'],
        missingCallout: '先在左侧项目树选中一个实验，展开「实验记录」节点并点它的首位子节点「实验记录概览」打开概览。',
      },
      {
        title: '默认替换当前标签，Ctrl+左键新开',
        body: [
          '普通左键点击概览行、树里的记录节点或「新建记录」：同名标签已打开就切过去，没打开就替换当前活动标签，不新增标签。',
          '按住 Ctrl / ⌘ 左键点击（或中键点击）才强制新开标签；新建记录默认 key 为 record:new，Ctrl 新开时为 record:new:<序号>，可同时保留多个草稿标签。',
        ],
        targets: ['tour-records-create', 'tour-editor-tabs'],
        missingCallout: '先打开「实验记录」概览；标签栏位于主区上方。',
      },
      {
        title: '已开记录切回与草稿保留',
        body: [
          '再次普通点击已打开的记录（概览行或树记录节点），直接切到已有的那个标签，不会重复开标签。',
          '切走再切回记录标签时，未保存的输入（页头字段、四部分富文本、网格 / RNA / qPCR / LC50 / 抗氧化酶活性结构化状态）按标签 key 留在内存草稿里，切回即恢复。',
        ],
        targets: ['tour-records-table', 'tour-records-overview', 'tour-editor-tabs'],
        missingCallout: '先打开「实验记录」概览并至少有一条记录可点。',
      },
      {
        title: '关闭记录标签',
        body: [
          '记录页底部的「关闭标签」（records-form-cancel）关闭当前记录标签，不保存；关闭前表单立即收起，可能切到相邻标签。',
          '误关后可从标签头部「其他选项 → 重新打开关闭的标签页」按原 view + key 重建标签；未保存的内存草稿不随历史恢复。',
        ],
        targets: ['tour-editor-tabs', 'tour-tab-header'],
        missingCallout: '标签栏与标签页头部在项目工作台顶部始终可见。',
      },
      {
        title: '保存修订：产生新版本并切到新 record_id',
        body: [
          '打开旧记录直接可编辑（预填当前版本）；保存走「保存修订」只增不改：旧版本逐字节保留，概览列表默认只显示当前版本。',
          '保存成功后当前标签 key 从旧 id 或 record:new 切到新 record_id，标题同步更新，页面刷新为新版本记录页；旧 id 仍可按记录读取。',
        ],
        targets: ['tour-records-overview', 'tour-records-table'],
        missingCallout: '先在概览里看到至少一条当前版本记录（保存 / 修订后会出现）。',
      },
    ],
  },

  'base-table': {
    id: 'base-table',
    group: '基础操作',
    view: 'analysis',
    title: '创建表格',
    description: '在分析页添加数据表、勾选记录运行分析，并回看历史分析结果。',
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
    description: '使用溶液配制计算器选择计算模式、填写参数计算并保存结果。',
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
    description: '从树或菜单删除实验，在回收站恢复误删实验或彻底删除释放空间。',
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
    description: '从帮助菜单进入反馈问题，写清现象与复现步骤并可附上截图发送。',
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
    description: '了解板编辑器里的四个导出位置，并把板数据导出为 CSV 等文件。',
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
    description: '自动打开示例项目并切到急性示例实验，按示例填设计组并继续急性设计录入。',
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
        body: ['示例项目打开后自动选中「急性毒性 LC50 预试」：树里按目的展开设计与急性设计；LC50 录入在「实验记录」新建记录的记录类型里选。'],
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
          '树里打开「急性设计」（设计节点下）填浓度与判据，再到「实验记录」新建记录，把记录类型选为 LC50 录入受试数与死亡数。',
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
    description: '自动打开示例项目并切到抗氧化示例实验，设置处理数与重复并计算试剂。',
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
          '结果区按检测项目列出用量；保存为运行记录后去板页画板，再到记录页把记录类型选为抗氧化酶活性，导入吸光度文件并计算酶活性结果。',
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
    description: '自动打开示例项目并切到 qPCR 示例实验，查看工具栏、板图核对、分组与 QC。',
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
        body: ['示例项目打开后自动选中「qPCR 基因表达（Vtg）」：树里展开设计、试剂计划、板，分析节点下挂 qPCR 分析。'],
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
          'RNA 与 qPCR 结果的录入：在「实验记录」新建记录，把记录类型选为 RNA / qPCR（树里不再有这两个子入口）。',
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
    description: '自动打开示例项目并切到其他目的示例实验，先看概览再运行并记录设计。',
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
          '设计组仍在「实验设计」页改；观察数据在「实验记录」新建记录，用四部分记录页与结果区数据表网格录入。',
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
    description: '自动打开示例项目并切到慢性示例实验，按示例填设计组后继续录入观察数据。',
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
          '树里打开「慢性设计」（设计节点下）补齐时间点，再到「实验记录」新建记录，用四部分记录页录入观察数据。',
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
    description: '欢迎页提供打开已有项目、新建项目、常用工具卡片与最近项目列表入口。',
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
        body: [
          '打开过的项目列在这里，点一下即可回到上次的工作。',
          '左键点按入口覆盖当前标签；Ctrl+左键或长按左树节点拖到主编辑区在新标签打开；Ctrl+T 新开标签（浏览器模式可能被浏览器占用，可在设置改键）。',
        ],
        targets: ['tour-welcome-recent'],
      },
    ],
  },

  board: {
    id: 'board',
    group: '标签页教程',
    view: 'board',
    title: '板编辑器',
    description: '板编辑器里先选实验与板，再按孔选孔赋组，或使用工具栏导出板数据。',
    steps: [
      {
        title: '先选实验',
        body: ['板属于某个实验；先在「实验」下拉里选定要画的实验。'],
        targets: ['tour-board-exp'],
        missingCallout: '先打开项目并新建至少一个实验。',
      },
      {
        title: '再选板',
        body: ['在「板」下拉里选一块板；还没有板就点旁边的「新建板」。选中的板未挂接到当前实验时，可点旁边的「挂接到当前实验」；已挂接时可点「从当前实验移出」。'],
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
    description: '实验概览页展示设计摘要、实验单元与运行状态，可直接发起一次运行。',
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
    description: '项目信息页查看并编辑研究编号、标题、受试物等字段，保存后写回文件。',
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
    description: '实验设计页用表格维护设计组，可添加设计组、设置重复并保存设计。',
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
    description: '急性设计页维护浓度列表并运行判据检查，确认设计是否符合急性毒性要求。',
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
    description: 'qPCR 分析页展示工具栏、状态板图、分组聚合与 QC 口径，核对孔位与结果。',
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
      {
        title: '从素材库导入示例 Excel',
        body: [
          '在实验记录页新建记录并选「记录类型 = qPCR」，在「从素材库选择」里挑示例「qPCR导出原始数据.xls」（也支持规范化 .csv）。',
          '选中后自动把项目内相对路径填进路径框并走现有导入/计算；.xlsx 暂不解析。保存记录时 refs.raw 指向素材库文件，不复制。',
        ],
        targets: ['tour-records-qpcr-library'],
        missingCallout: '在实验记录页新建记录并选择记录类型 qPCR 后，才能看到「从素材库选择」。',
      },
    ],
  },

  rna: {
    id: 'rna',
    group: '标签页教程',
    view: 'rna',
    title: 'RNA 结果录入',
    description: 'RNA 结果录入页先选定实验，再逐条录入 RNA 测量结果并查看已录列表。',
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
    description: '运行详情页展示一次历史运行的时间、状态、摘要与当时的计划参数。',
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
    description: '试剂计划页设置处理数与重复，计算试剂用量，并把结果保存为运行记录。',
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
    description: '试剂列表页可新增试剂、从溶液导入试剂，并在试剂表里查看与维护。',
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
    description: '素材库三类、归类文件夹、别名、拖拽归类与拖文件上传弹窗说明。',
    steps: [
      {
        title: '项目素材与三类',
        body: [
          '素材库按扩展名派生三类：图片 / Excel / 其他（csv / tsv 归 Excel）。左侧素材树按类别展开，每类下可有用户建的归类文件夹与素材节点。',
          '素材可显示别名；归类只影响素材库视图，不改盘上文件名。',
        ],
        targets: ['tour-assets-title'],
      },
      {
        title: '素材表与归类操作',
        body: [
          '素材表按类别分组展示名称（别名）、类别、归类与文件路径；可在树里把素材拖进归类或拖回类别节点，拖动归类文件夹调整顺序（前插/后插），也支持右键归入/移出/重命名/删除归类。',
          '右键素材可重命名、移出归类或「移出素材库」；移出只从素材库隐藏，不删磁盘文件，不影响已引用它的记录。',
        ],
        targets: ['tour-assets-table'],
      },
      {
        title: '拖文件进窗口上传',
        body: [
          '把 csv / tsv / excel / 图片从系统拖进软件窗口会弹窗：列出被拖文件、按扩展名显示类别，可选目标项目与目标归类，确认后逐个上传登记到所选项目素材库。',
          '记录表单的照片拖放区仍优先走原有照片上传，不会重复弹素材库窗口。',
        ],
        targets: ['tour-assets-drop'],
        missingCallout: '把文件拖进窗口时才会弹出上传选择窗口。',
      },
    ],
  },

  trash: {
    id: 'trash',
    group: '标签页教程',
    view: 'trash',
    title: '回收站',
    description: '回收站页列出已删除实验，可恢复误删实验或彻底删除不再需要的实验。',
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
    description: '参考文档页支持搜索文档、浏览目录树并阅读文档正文内容。',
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
    description: '化合物库页支持导入化合物、搜索化合物并查看化合物详情与归档。',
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
    description: '溶液配制页提供三种计算模式，填写参数计算后查看结果并保存。',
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
    title: '环境暴露数据库',
    description: '环境暴露数据库页按点位与采样时间筛选基准，点一行查看详情。',
    steps: [
      {
        title: '筛选',
        body: ['点位按子串匹配，采样时间支持 YYYY-MM 与 YYYY-MM-DD；默认留空不限，点「清空筛选」恢复全部。'],
        targets: ['tour-exposure-filter'],
        missingCallout: '先打开「环境暴露数据库」页（左树环境暴露分组下）。',
      },
      {
        title: '基准列表',
        body: ['列表展示命中的全部基准：化合物、介质、浓度、点位、采样时间与 DOI 状态。'],
        targets: ['tour-exposure-list'],
        missingCallout: '先打开「环境暴露数据库」页并在有基准的项目中查看。',
      },
      {
        title: '详情',
        body: ['点一行查看该基准详情：名称、介质、浓度单位、basis、点位、采样时间、DOI 状态与说明。'],
        targets: ['tour-exposure-db-detail'],
        missingCallout: '先打开「环境暴露数据库」页并点列表中的一行。',
      },
    ],
  },

  'exposure-register': {
    id: 'exposure-register',
    group: '标签页教程',
    view: 'exposure-register',
    title: '环境暴露登记',
    description: '环境暴露登记页填写化合物、介质、浓度与点位，把基准写入共享库。',
    steps: [
      {
        title: '登记字段',
        body: ['填化合物编号 / 名称、实测介质、浓度与单位、点位、采样时间与文献 DOI；共享库未配置时页面顶部会提示去设置。'],
        targets: ['tour-exposure-register-form'],
        missingCallout: '先打开「环境暴露登记」页（左树环境暴露分组下）。',
      },
      {
        title: '提交登记',
        body: ['点「登记基准」写入共享库；同一项目共用这份基准库。'],
        targets: ['tour-exposure-add'],
        missingCallout: '先打开「环境暴露登记」页并等待表单加载。',
      },
      {
        title: '登记结果',
        body: ['成功后会显示基准编号、写入层与 DOI 校验警告，并可点「去数据库」查看。'],
        targets: ['tour-exposure-register-result'],
        missingCallout: '先打开「环境暴露登记」页；登记结果区随页就绪。',
      },
    ],
  },

  'exposure-convert': {
    id: 'exposure-convert',
    group: '标签页教程',
    view: 'exposure-convert',
    title: '环境暴露换算',
    description: '环境暴露换算页选基准并填写参数，换算后查看统一口径与建议倍数。',
    steps: [
      {
        title: '选择基准',
        body: ['从基准下拉选一条环境基准；默认沿用数据库当前选中的基准，或取首条。'],
        targets: ['tour-exposure-convert-baseline'],
        missingCallout: '先打开「环境暴露换算」页（左树环境暴露分组下）。',
      },
      {
        title: '填参数换算',
        body: ['沉积物 / 土壤要填有机碳分数 f_oc 与 Koc（或选 logKoc 经验式 + logKow）；水体基准可直接换算。'],
        targets: ['tour-exposure-convert'],
        missingCallout: '先打开「环境暴露换算」页并等待基准列表加载。',
      },
      {
        title: '换算结果',
        body: ['结果给出统一口径浓度与四档建议倍数；经验式会标出处与适用域，超范围会提示。'],
        targets: ['tour-exposure-detail'],
        missingCallout: '先选一条基准并点「换算」，结果区才有内容。',
      },
    ],
  },

  'exposure-reference': {
    id: 'exposure-reference',
    group: '标签页教程',
    view: 'exposure-reference',
    title: '环境暴露引用',
    description: '环境暴露引用页把选中的基准引用到实验或项目，并记录引用时快照。',
    steps: [
      {
        title: '选基准',
        body: ['从基准下拉选一条环境基准；默认沿用数据库当前选中的基准。'],
        targets: ['tour-exposure-ref-baseline'],
        missingCallout: '先打开「环境暴露引用」页（左树环境暴露分组下）。',
      },
      {
        title: '选实验并引用',
        body: ['实验下拉列出本项目实验；点「引用到实验」存实验级快照，点「引用到项目」存项目级快照。'],
        targets: ['tour-exposure-ref-actions'],
        missingCallout: '先打开「环境暴露引用」页并等待基准与实验下拉加载。',
      },
      {
        title: '引用结果',
        body: ['结果显示引用对象与基准浓度快照；重复引用会被服务端拒绝。'],
        targets: ['tour-exposure-ref-result'],
        missingCallout: '先打开「环境暴露引用」页并等待结果区就绪。',
      },
    ],
  },

  settings: {
    id: 'settings',
    group: '标签页教程',
    view: 'settings',
    title: '设置',
    description: '设置页包含多个页签，当前页内容可修改并保存，影响界面与本机行为。',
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
    description: '实验记录页用概览标签加每条记录专属标签页，支持筛选、树归类与四部分记录页。',
    steps: [
      {
        title: '记录概览与标签页',
        body: [
          '展开左侧项目树里的「实验记录」节点，点首位子节点「实验记录概览」打开「实验记录」概览标签（无 key）：按记录类型、日期与搜索筛选本实验的全部记录；点一行或树里的一条记录，打开该记录的专属标签页（record:<record_id>）。',
          '普通左键点击会切到已打开的标签，未打开就替换当前活动标签；只有 Ctrl / ⌘ 左键或中键点击才新开标签。',
        ],
        targets: ['tour-records-overview', 'tour-records-filter'],
        missingCallout: '先选中一个实验并展开树里的「实验记录」节点，再点首位子节点「实验记录概览」；记录概览与筛选由页面动态渲染。',
      },
      {
        title: '树里的记录与归类文件夹',
        body: [
          '展开「实验记录」节点：首位子节点「实验记录概览」打开概览；其下平铺该实验的全部记录（显示名优先 title → summary → date → record_id）；右击「实验记录」节点可「新建归类」，右击记录可归入 / 移出归类，右击归类文件夹可重命名 / 删除（删除归类后记录回未分类，不删记录）。',
          '原树里的「RNA 测量录入」「qPCR结果录入」子入口已删除，改在记录页页头的「记录类型」里选 RNA / qPCR / LC50 / 抗氧化酶活性。',
        ],
        targets: ['tour-explorer'],
        missingCallout: '先在左侧资源管理器展开项目与实验节点；归类文件夹与记录节点随项目记录动态渲染。',
      },
      {
        title: '标题、摘要、实验日期与记录类型',
        body: [
          '打开一条记录进入独立标签页（新建默认替换当前标签）：页头「标题」「摘要」决定显示名（优先 title，其次 summary / 日期 / record_id）。',
          '「实验日期」是文本输入框：单日可写 2026/1/1 或 2026.1.1，区间写 2026.1.1-2026.2.2（减号只作起止连接符）；非法日期或结束早于开始会报错并阻止保存，新建不默认今天。「记录类型」在页头选：常规（结构化网格）/ RNA / qPCR / LC50 / 抗氧化酶活性。',
        ],
        targets: ['tour-records-title', 'tour-records-summary', 'tour-records-date', 'tour-records-kind'],
        missingCallout: '先点「新建记录」或概览里的一行打开记录标签页，页头输入框才会渲染。',
      },
      {
        title: '四部分记录页与富文本工具栏',
        body: [
          '记录页正文分四部分：1 实验目的 / 2 材料与方法 / 3 实验结果 / 4 结果分析，各自是富文本正文主体并带格式工具栏（H 标题、B 粗体、I 斜体、U 下划线、S 删除线、文字颜色、背景高亮、有序 / 无序列表、引用、代码、表格、链接、图片、分隔线、对齐、Ω、上标、下标）。',
          '「1 实验目的」只有一个富文本输入，保存时按正文纯文本派生 purpose；「2 材料与方法」另带方法、仪器与关联引用（板 / 试剂 / 化合物 / 记录）。',
        ],
        targets: ['tour-records-objective', 'tour-records-toolbar', 'tour-records-materials'],
        missingCallout: '先点「新建记录」或概览里的一行打开记录标签页，四部分与富文本工具栏才会渲染。',
      },
      {
        title: '记录表（数据表）',
        body: [
          '照片字段归「3 实验结果」：可点按钮添加或拖拽照片，照片复制进项目只存引用；「4 结果分析」放分析正文与备注。',
          '结构化录入仍在「3 实验结果」：常规记录是数据表网格（列按设计组带出，可切「列表 / XY / 分组」三种列定义，双击列标题改名，Ctrl+V 粘贴 Excel 区域，点行号看行详情）；记录类型为 RNA / qPCR / LC50 / 抗氧化酶活性 时显示对应批量表格 / 录入面板 / 两块宽表 / 抗氧化酶活性多导入计算面板。旧长表文本收在同区「高级」折叠里；结构化数据落盘为七列长表，供分析页勾选记录消费。',
        ],
        targets: ['tour-records-grid', 'tour-records-photo', 'tour-records-results'],
        missingCallout: '先点「新建记录」打开记录标签页，数据表网格与照片字段在「3 实验结果」里；教程遮罩会挡住按钮，可先关掉教程或另开一次。',
      },
    ],
  },

  analysis: {
    id: 'analysis',
    group: '标签页教程',
    view: 'analysis',
    title: '分析',
    description: '分析页可选择分析方法、添加数据表并勾选记录，查看历史分析。',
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
    description: '分析结果页以结果标签页组织图表与统计内容，可回看并导出结果。',
    steps: [
      {
        title: '结果标签页',
        body: ['每次分析会新开一个结果标签页，标题标明方法与批次。'],
        targets: ['tour-analysis-result-title'],
        missingCallout: '先从分析页跑一次分析，或打开一条历史分析。',
      },
      {
        title: '结果内容',
        body: ['统计表与图在这里显示；插件「导出」把数据与图交给你（xlsx / Prism 数据表 / SVG），要改图可用顶部「进入 Prism 修改图」。'],
        targets: ['tour-analysis-result-body'],
        missingCallout: '这个结果标签页还没有内容。',
      },
      {
        title: '结果工具栏',
        body: ['结果页顶部一排 6 个按钮：图格式 / 坐标轴 / 两两比较 / CLD / 改图型 / 新建图；当前分析用不上时会置灰，并在下方提示原因。'],
        targets: ['tour-analysis-result-toolbar'],
        missingCallout: '先在分析页跑一次分析，或打开一条历史分析。',
      },
      {
        title: '自动建图与应用',
        body: ['勾选要自动生成的图（最多 4 种，按当前分析方法可用性置灰），点「应用」按当前数据重绘结果图。'],
        targets: ['tour-analysis-result-auto'],
        missingCallout: '先跑出一次带图的分析结果。',
      },
      {
        title: '进入 Prism 修改图',
        body: ['插件按钮「进入 Prism 修改图」按当前方法与参数生成 .prism（数据表 + 分析节点），另存后在 Prism 里打开继续改；方法不支持时按钮置灰并给出原因。'],
        targets: ['tour-analysis-result-plugin'],
        missingCallout: '先打开一条分析结果；这个按钮由分析插件渲染。',
      },
    ],
  },
};

/* 目录顺序（与视图导航顺序一致）。empty 页不单独成条。
 * b-998：基础操作与实验流程在前，标签页教程在后；目录按 group 分组渲染。
 * b-1272：新手指引（onboarding）独立成组，排在目录最前。 */
export const TOUR_ORDER = [
  'onboarding',
  AGENT_CHAT_TOUR_ID,
  AGENT_SETTINGS_TOUR_ID,
  'base-project',
  'base-experiment',
  'base-plate',
  'base-design',
  'base-record',
  'record-tabs',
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
  'exposure-register',
  'exposure-convert',
  'exposure-reference',
  'settings',
  'records',
  'analysis',
  'analysis-result',
];
