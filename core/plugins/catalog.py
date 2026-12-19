"""插件可声明的注册表分类表（b-532 / P6a，**单一数据源**）。

用户 2026-12-05 拍板：「先要区分开哪些是底层 UI 和基础部件；把内置做成插件只是
为了让接口统一，没有第二套实现，而内置不需要做进插件目录」。本表就是那条判据的
落地：插件 manifest 的 ``provides[].registry`` 只允许指向 ``extension_point``，
``base_component`` 一律拒绝；2026-12-16 起 ``view`` / ``declareSlotHost`` 从
``host_ui`` 放宽改列 ``extension_point``（全壳注册表化；运行时注册 API 与内置壳
注册表化已在 b-1088 落地）。

三类（``host_ui`` 常量保留兼容，当前 0 条）：

- ``extension_point``：插件可声明、可 ``replace`` 的扩展位。加一项 =
  写一个描述符 / 实现并调用对应 ``register_*(..., replace=True)``；
- ``base_component``：基础部件。替换它们等于换掉软件的落盘语义 / 启动语义，
  不是「加能力」，不给插件；
- ``host_ui``：底层 UI（历史分类）。DOM 骨架与挂载点属于宿主，当前已无条目使用。

每行都带一句**代码事实**依据（谁在用、替换它会改变什么），不是按名字猜。
前端注册表（view / command / slot / context_menu 与壳层菜单 / 活动栏 / 布局 /
树 / action）的运行时实现已落地（壳层注册表在 b-1088）；本表登记分类与契约，
manifest 校验器据此放行插件声明。

``conflict`` / ``owner`` / ``since_host_api`` 是兼容字段（带默认值，老构造方式
不破）：``conflict`` 取 ``exclusive``（同 key 单一实现，二选一）或 ``additive``
（不同 id 并存，同 id 才冲突）；``owner`` 取 ``host`` / ``plugin`` / ``any``；
``since_host_api`` 是该项按当前分类进入契约的宿主接口版本。
"""

from __future__ import annotations

from dataclasses import dataclass

EXTENSION_POINT = "extension_point"
BASE_COMPONENT = "base_component"
HOST_UI = "host_ui"

KINDS = (EXTENSION_POINT, BASE_COMPONENT, HOST_UI)

CONFLICT_EXCLUSIVE = "exclusive"
CONFLICT_ADDITIVE = "additive"
CONFLICTS = (CONFLICT_EXCLUSIVE, CONFLICT_ADDITIVE)

OWNER_HOST = "host"
OWNER_PLUGIN = "plugin"
OWNER_ANY = "any"
OWNERS = (OWNER_HOST, OWNER_PLUGIN, OWNER_ANY)


@dataclass(frozen=True)
class RegistryInfo:
    """一条注册表条目。``surface``：``backend`` / ``frontend`` / ``host``。"""

    name: str
    kind: str
    surface: str
    evidence: str
    conflict: str = CONFLICT_EXCLUSIVE
    owner: str = OWNER_ANY
    since_host_api: str = "1.0.0"


#: 28 套注册表 + 1 个挂载点声明（``declareSlotHost``；它本身不是注册表，
#: 但插件若要「造新宿主」必须经过它，所以同表管理）。
REGISTRIES: dict[str, RegistryInfo] = {
    # ---- 扩展点：后端（13 套） --------------------------------------------
    "assay": RegistryInfo(
        "assay", EXTENSION_POINT, "backend",
        "core/design/assay_registry.py:register_assay；compute_count 每次 get_assay() 读它，"
        "加/换一项即改计数、试剂计划与 toxlib assay list。",
    ),
    "experiment_type": RegistryInfo(
        "experiment_type", EXTENSION_POINT, "backend",
        "core/design/experiment_types/__init__.py:register；purposes() / get_type() / "
        "/api/experiment-types 都读 REGISTRY，加目的即多一条实验路由。",
    ),
    "calculator": RegistryInfo(
        "calculator", EXTENSION_POINT, "backend",
        "core/calculators/registry.py:register_calculator；experiment_types.resolve_calculator "
        "是 calculator_ref 的唯一解析入口，换实现即换计算口径。",
    ),
    "exporter": RegistryInfo(
        "exporter", EXTENSION_POINT, "backend",
        "core/calculators/plate/adapters/registry.py:register_exporter；"
        "server._handle_export 按格式名查表出字节，加一种导出格式不需要改分发。",
    ),
    "koc_method": RegistryInfo(
        "koc_method", EXTENSION_POINT, "backend",
        "core/calculators/exposure.py:register_koc_method；estimate_koc 按 formula_id 取"
        "经验式，加一条 logKoc 公式即多一个可选方法。",
    ),
    "run_artifact": RegistryInfo(
        "run_artifact", EXTENSION_POINT, "backend",
        "core/design/run_outputs.py:register_run_artifact；发布 run 时按 kind 取文件名 / "
        "MIME / 编码，加一种产物不需要改 run_record 分支。",
    ),
    "record_channel": RegistryInfo(
        "record_channel", EXTENSION_POINT, "backend",
        "core/design/record_channels.py:register_record_channel；P2d 明确是为后续实验记录 / "
        "RNA 提取记录留的形状，写/读/列三件事由通道自己实现。",
    ),
    "doi_checker": RegistryInfo(
        "doi_checker", EXTENSION_POINT, "backend",
        "core/design/environment.py:register_doi_checker；get_doi_checker 是 DOI 存在性"
        "校验的唯一取用入口，可换成离线缓存源。",
    ),
    "external_tool": RegistryInfo(
        "external_tool", EXTENSION_POINT, "backend",
        "core/design/external_call.py:register_external_tool；宿主按 key 取插件的 "
        "build_request(subject, workdir) → ExternalCallRequest，再交给 "
        "adapters/external/runner.py 起进程；加一个外部工具不改分发。"
        "插件声明它 = 提供「外部脚本执行能力」，阶段 2c 的冲突检测据此。",
    ),
    "analysis": RegistryInfo(
        "analysis", EXTENSION_POINT, "backend",
        "core/design/analysis.py:register_analysis；宿主按 key 取分析后端的 "
        "analyze(request) → AnalysisResult。与 calculator 不同：同一份 rows 可选多种分析，"
        "/api/analysis/run、GET /api/analysis/methods 与 toxlib analysis run 都读它；"
        "加一种检验 / 模型不改分发。",
    ),
    "figure_renderer": RegistryInfo(
        "figure_renderer", EXTENSION_POINT, "backend",
        "core/design/figure_renderer.py:register_figure_renderer；默认渲染器（key=default）"
        "包装 adapters/analysis/figure.py 的 5 个 render_*，分析后端经 "
        "get_figure_renderer() 取当前生效实现；插件用同 key + replace 声明顶替（如 toxfig），"
        "不改调用方即可换绘图后端。",
    ),
    "service": RegistryInfo(
        "service", EXTENSION_POINT, "backend",
        "core/design/services.py:register_service / get_service；模块与插件间的正式服务"
        "扩展点（b-1092）。首批契约 design.read / reagent.library / compound.library / "
        "record.query，内置 provider 在 adapters/services/ 注册；manifest 用 "
        "provides[].registry='service'、key=<服务键> 声明，冲突按 registry_choices 裁决；"
        "前端镜像在 adapters/ui/web/services.mjs。",
        since_host_api="1.2.3",
    ),
    "http_route": RegistryInfo(
        "http_route", EXTENSION_POINT, "backend",
        "adapters/ui/plugin_http.py:register_plugin_route(method, path, handler, *, stream=False)；"
        "插件自有 HTTP/SSE 路由，自动挂到 /api/plugins/<plugin_id>/<path>，只绑回环；"
        "按 plugin_id 隔离（不同插件同 key 不冲突），同插件内同方法同路径重复注册报错。"
        "停用插件不加载入口、不注册路由（b-1187）。",
        conflict=CONFLICT_ADDITIVE,
        owner=OWNER_PLUGIN,
        since_host_api="1.5.0",
    ),
    # ---- 扩展点：前端（10 套，并存型 / id 唯一） ---------------------------
    "command": RegistryInfo(
        "command", EXTENSION_POINT, "frontend",
        "adapters/ui/web/command_registry.mjs:registerCommand；元数据来自 commands.json，"
        "dispatchKey 按 action 找 handler，插件可加新命令。",
        conflict=CONFLICT_ADDITIVE,
    ),
    "slot": RegistryInfo(
        "slot", EXTENSION_POINT, "frontend",
        "adapters/ui/web/slot_registry.mjs:registerSlot / registerRightPanelTab；"
        "宿主声明挂载点、插件往挂载点里画，加一个面板页签是扩展不是换宿主。",
        conflict=CONFLICT_ADDITIVE,
    ),
    "context_menu": RegistryInfo(
        "context_menu", EXTENSION_POINT, "frontend",
        "adapters/ui/web/context_menu_registry.mjs:registerContextMenuItem；"
        "shell.showContextMenu 按节点 kind 取注册项，插件可加右键菜单项。",
        conflict=CONFLICT_ADDITIVE,
    ),
    "view": RegistryInfo(
        "view", EXTENSION_POINT, "frontend",
        "adapters/ui/web/view_registry.mjs:registerView；index.html 现有 25 个内置视图的"
        "静态 section（内容 DOM），showView 按 sectionId 切换；插件视图 section 由宿主动态创建。"
        "2026-12-16 放宽：由 host_ui 改列 extension_point，b-1088 运行时 registerView 支持"
        "replace / 合并 contribution / 插件 render(ctx) 窄上下文。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    "menu": RegistryInfo(
        "menu", EXTENSION_POINT, "frontend",
        "adapters/ui/web/shell_builtin.mjs（6 个内置菜单）+ workbench_registry.mjs "
        "registerMenu；shell.js renderShellChrome 渲染。菜单容器注册位，插件默认只增，"
        "覆盖内置需运行时 registerMenu(..., {replace:true})（b-1088）。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    "menu_item": RegistryInfo(
        "menu_item", EXTENSION_POINT, "frontend",
        "adapters/ui/web/shell_builtin.mjs（内置 33 菜单项）+ workbench_registry.mjs "
        "registerMenuItem；shell.js 注册表渲染 + runAction / runCommand 分发；菜单项按 "
        "command 执行，command 须在插件 contributions.commands 或内置 commands.json 中声明（b-1088）。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    "activity_bar": RegistryInfo(
        "activity_bar", EXTENSION_POINT, "frontend",
        "adapters/ui/web/shell_builtin.mjs（5 个内置活动栏项）+ workbench_registry.mjs "
        "registerActivityBarItem；shell.js renderActivityBar 渲染，按 view 或 command 打开目标（b-1088）。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    "layout_control": RegistryInfo(
        "layout_control", EXTENSION_POINT, "frontend",
        "adapters/ui/web/shell_builtin.mjs（3 个内置布局按钮）+ workbench_registry.mjs "
        "registerLayoutControl；shell.js renderLayoutControls 渲染、syncLayoutButtons 同步按下态（b-1088）。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    "tree_node": RegistryInfo(
        "tree_node", EXTENSION_POINT, "frontend",
        "adapters/ui/web/tree.js:279-326,342-458 buildTree / buildForest 固定骨架；"
        "树节点 / 分组的静态贡献位（contributions.tree，parent 挂接）与动态 provider（registerTreeProvider）均在 b-1088 落地。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    "action": RegistryInfo(
        "action", EXTENSION_POINT, "frontend",
        "adapters/ui/web/shell.js:4939-5028 NON_VIEW_ACTIONS 动作表与 command_registry.mjs；"
        "插件自定义可执行动作 handler 注册位（registerActionHandler，b-1088 落地：修复自定义 action 无法执行）。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    # ---- 扩展点：挂载点声明（1 条，已放宽为扩展点） -----------------------
    "declareSlotHost": RegistryInfo(
        "declareSlotHost", EXTENSION_POINT, "host",
        "adapters/ui/web/slot_registry.mjs:declareSlotHost；挂载点的位置与 static/refill "
        "类别。2026-12-16 放宽为 extension_point：插件只能为自有视图 / 页签 / 容器声明"
        "挂载点（id 以 <plugin_id>. 开头、selector 落在自有 DOM 子树），宿主内置声明不受限；"
        "归属域校验在 slot_registry.mjs 执行（b-1088）。",
        conflict=CONFLICT_ADDITIVE,
        since_host_api="1.2.3",
    ),
    # ---- 基础部件（5 套） ------------------------------------------------
    "project_store": RegistryInfo(
        "project_store", BASE_COMPONENT, "backend",
        "core/design/ports.py:register_project_store；get_project_store 决定项目读写与锁，"
        "替换它等于换掉 dir_manifest 的落盘语义。",
        owner=OWNER_HOST,
    ),
    "project_initializer": RegistryInfo(
        "project_initializer", BASE_COMPONENT, "backend",
        "core/design/ports.py:register_project_initializer；init_project 建目录树并写 "
        "study.toxproj，替换它等于换掉新建项目的目录布局。",
        owner=OWNER_HOST,
    ),
    "compound_repository": RegistryInfo(
        "compound_repository", BASE_COMPONENT, "backend",
        "core/design/entity.py:register_compound_repository；实体库的分层查找 / 合并 / "
        "归档都走它，替换它等于换掉实体存储。",
        owner=OWNER_HOST,
    ),
    "reagent_repository": RegistryInfo(
        "reagent_repository", BASE_COMPONENT, "backend",
        "core/design/entity.py:register_reagent_repository；试剂库的分层查找与只写项目层"
        "都走它，替换它等于换掉试剂存储。",
        owner=OWNER_HOST,
    ),
    "baseline_repository": RegistryInfo(
        "baseline_repository", BASE_COMPONENT, "backend",
        "core/design/environment.py:register_baseline_repository；环境基准 append-only "
        "存储走它，替换它等于换掉基准落盘。",
        owner=OWNER_HOST,
    ),
}


def registry_kind(name: str) -> str | None:
    """``name`` 的分类；不在表里返回 ``None``。"""
    info = REGISTRIES.get(str(name))
    return info.kind if info else None


def is_extension_point(name: str) -> bool:
    return registry_kind(name) == EXTENSION_POINT


def registries_of_kind(kind: str) -> list[RegistryInfo]:
    if kind not in KINDS:
        raise ValueError(f"未知分类 {kind!r}；可选：{', '.join(KINDS)}")
    return [info for info in REGISTRIES.values() if info.kind == kind]


def describe_catalog() -> str:
    """人读的分类表（测试与排障用；每条一行 kind + 依据）。"""
    lines = ["| registry | kind | surface | 依据 |", "|---|---|---|---|"]
    for info in REGISTRIES.values():
        lines.append(f"| {info.name} | {info.kind} | {info.surface} | {info.evidence} |")
    return "\n".join(lines)


__all__ = [
    "EXTENSION_POINT",
    "BASE_COMPONENT",
    "HOST_UI",
    "KINDS",
    "CONFLICT_EXCLUSIVE",
    "CONFLICT_ADDITIVE",
    "CONFLICTS",
    "OWNER_HOST",
    "OWNER_PLUGIN",
    "OWNER_ANY",
    "OWNERS",
    "RegistryInfo",
    "REGISTRIES",
    "registry_kind",
    "is_extension_point",
    "registries_of_kind",
    "describe_catalog",
]
