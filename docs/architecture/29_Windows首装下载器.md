# 29 · Windows 首装下载器

> **2026-12-21 · v1.22｜b-1218：发布号 1.5.2 同步。** 本批将 b-1213 的 Tcl/Tk 环境变量继承
> 冲突修复与依赖 / 环境兜底、b-1216 的 skill 自动同步与 Windows CLI 环境注册随 `1.5.2` 发布；
> 四处版本真源同步 `1.5.2`（`core/version.py` / `pyproject.toml` / Mac `kInstallerVersion` /
> Windows `INSTALLER_VERSION`）；安装器由后续发布批重建并核验 PE FileVersion/ProductVersion
> 与 `--version` 输出。1.5.2 升级矩阵：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 / 1.4.4 / 1.5.0 / 1.5.1
> 可在软件内更新到 1.5.2；1.3.0 沿用 1.4.3 起 legacy swap 兼容口径（旧 helper 一次软件内升级
> 或运行 1.5.2 安装器）；1.2.x 及更早未验证，请用 1.5.2 安装器。

> **2026-12-20 · v1.20｜b-1213：Tcl/Tk 环境变量继承冲突修复与同类依赖/环境硬失败兜底。**
> 1.5.1 安装器（PyInstaller 内嵌 Tcl 8.6.13）拉起 `toxlib.exe` 时未传清洗后 env，
> `TCL_LIBRARY` / `TK_LIBRARY` 等被 `toxlib.exe → ToxlibLauncher → adapters.ui` 整链继承，
> 与 `.python`（PBS 3.12.16，Tcl 8.6.15）冲突导致文件选择器报版本冲突。本批在
> `installer.launch_installed_app`、`ToxlibLauncher._child_environment`、
> `_spawn_restart`、`updater._launch_process` / helper spawn 统一剥离 Tcl/Tk + `_PYI_*`
> （launcher 与重启/更新链另清 `PYTHONHOME`/`PYTHONPATH`）；tkdialog 增加进程内清理重试；
> 薄壳子进程非 0 可见化；step_python 自检含 tkinter 且 auto 复用失败回退 PBS；
> webview.start 异常降级浏览器。版本号仍 1.5.1（升 1.5.2 留到发布批），未发布。
>
> **2026-12-20 · v1.19｜b-1210：发布号 1.5.1 同步。** 本批将 b-1205 首装下载器三项修复（选项页
> 可滚动布局 / 旧版本检测 / 安装完成后运行）与 b-1199 冻结态 `dependency_probe` 缺 `glob` 修复
> 随 `1.5.1` 发布；同版含 b-1203 标签页头部（GUI 壳，见 docs 13/16/17）与 b-1201 README 重写、
> b-1208 离屏 Tk 测试夹具稳定化。四处版本真源同步 `1.5.1`（`core/version.py` / `pyproject.toml`
> / Mac `kInstallerVersion` / Windows `INSTALLER_VERSION`）；安装器由后续发布批（b-1211）重建并
> 核验 PE FileVersion/ProductVersion=1.5.1 与 `--version` 输出。1.5.1 升级矩阵：1.4.0 / 1.4.1 /
> 1.4.2 / 1.4.3 / 1.4.4 / 1.5.0 可在软件内更新到 1.5.1；1.3.0 沿用 1.4.3 起 legacy swap 兼容
> 口径（旧 helper 一次软件内升级或运行 1.5.1 安装器）；1.2.x 及更早未验证，请用 1.5.1 安装器。
>
> **2026-12-20 · v1.18｜b-1208：稳定 b-1205 的 7 条离屏 Tk 测试夹具（仅测试改动，产品行为与版本不变，发布号仍 1.5.0，未发布）。**
> 现象：同一 pytest 进程内反复创建/销毁 Tk 根会间歇抛 `_tkinter.TclError: invalid command
> name "tcl_findLibrary"` / `Can't find a usable init.tcl`（约三成运行报红）。修复：
> `tests/tools/test_win_installer_b1205.py` 的 7 条离屏 Tk 用例（含参数化自适应几何 2 例）
> 在父进程中不创建 Tk，改为用 `subprocess` 逐条启动独立 Python/pytest 子进程执行测试体
> （`TOXLIB_B1205_TK_CHILD=1` 防递归，断言子进程 `1 passed`），一条用例一个新进程、一个
> Tk 根；原有断言与覆盖不变。`installer.py`、既有契约与版本四处真源未改。
>
> **2026-12-20 · v1.17｜b-1205：首装下载器三项修复——选项页可滚动布局 / 旧版本检测 / 安装完成后运行（发布号仍 1.5.0，未发布）。**
> ① 选项页：顶部标题固定、底部操作区（开始安装 / 退出）先 `pack(side="bottom")` 固定，
> 中间内容放进 `Canvas + ttk.Scrollbar`（鼠标滚轮可滚，`proj_canvas` 自身滚轮优先），
> 初始几何按屏幕逻辑尺寸自适应（`w=min(900,max(700,sw-40))`、`h=min(900,max(560,sh-100))`，
> `minsize` 相应收缩）；不改 progress 页 / `run_steps`，不加 DPI awareness。
> ② 旧版本检测（两条途径，均只读、后台线程）：桌面快捷方式 `discover_existing_install_via_shortcut()`
> （`installer.json` 的 `shortcut` 优先，否则桌面 `toxlib.lnk`；PowerShell
> `WScript.Shell` 显式 UTF-8 输出读 `TargetPath`，推导 A1 / 旧 legacy 根）与指定目录扫描
> `inspect_install_dir(path)`（纯文件级：`toxlib.exe` / `toxlib\toxlib.exe` + 源码标记，
> 读 `core/version.py` 版本，不存在/非 toxlib/权限错安全返回 None）；安装参数框常驻提示
> 「如果之前已经下载过软件，请指定当时的安装目录来更新」，命中且用户未改目录时预填并
> 提示复用依赖仅更新；非 toxlib 非空目录提示按全新安装；同根旧 `installer.json` 预填
> `data_dir`（用户未手改时）；`start()` 非空确认在命中 toxlib 时改为含版本/更新/保留数据
> 目录的文案。不调用 `detect_existing_environment`（探活子进程仍只在点开始后跑）。
> ③ 安装完成后运行：新增 `launch_installed_app(root, log=None)`（`DETACHED_PROCESS |
> CREATE_NEW_PROCESS_GROUP` + DEVNULL、不 wait，失败返回原因不抛不改退出码）；GUI 新增
> 默认勾选「安装完成后运行 toxlib」，`done` 与 `partial`（核心已装、仅非核心失败）在非
> 测试缝时启动并在日志/弹窗说明，`error` 不启动；`--yes` 新增 `--launch`（默认关，
> 核心完成成功/仅非核心失败时启动，硬失败不启动；测试缝不启动）；`run_cli(ctx, log)`
> 两参数调用保持兼容。新增 `tests/tools/test_win_installer_b1205.py`（离线 + 离屏 Tk）。
>
> **2026-12-20 · v1.16｜b-1199：修复 1.5.0 首装下载器「依赖探测模块不可用（dependency_probe.py 缺失）」（发布号仍 1.5.0，未发布）。**
> 根因：`adapters/dependency_probe.py` 由安装器运行时经 `importlib` 从 `_MEIPASS` 动态加载，
> PyInstaller 静态分析看不到其 `import glob`，1.5.0 归档 PYZ / base_library 均无 `glob`；
> 冻结态 `exec_module` 抛 `ModuleNotFoundError: No module named 'glob'` 被 `_dependency_probe`
> 捕获吞成 `None`，扫描报 `module_missing` 并显示红字提示。修复：`build-installer.py`
> 解析 `dependency_probe.py` 全部 import（含函数内；排除 `__future__` 与内置模块）生成
> `--hidden-import`（含 `glob`），安装器 PyInstaller 命令抽成纯函数
> `_installer_pyinstaller_command`；新增 `tests/tools/test_win_installer_b1199.py`。
> 未改探测判定口径 / CLI / 版本号 / 发布资产。
>
> **2026-12-20 · v1.15｜b-1192：验收层修复 + 卡住/阻塞修复 + 依赖扫描选择对齐（发布号仍 1.5.0，未发布）。**
> ① 验收层：`_probe_r_packages` 不再把 Rscript 超时/启动异常/非零退出吞成「5 个包全缺 + detail 空」，
> 改为抛出明确 `InstallerError`（区分探针失败与包缺失）；探针以可加载性为真值并显式绑定私有库
> `lib.loc`（`find.package` 路径必须位于私有库、清掉用户 `R_LIBS*`）；`_install_drc_to_library`
> 探针报 missing 时删除对应包目录与 `00LOCK*` 锁目录强制重装，安装 `rc==0` 后仍须可加载才算成功；
> `_write_r_shim` 改按系统 ANSI 代码页（`mbcs`，必要时 8.3 短路径）写 `.cmd`，修复中文库路径
> 被 cmd.exe 误读导致 `R_LIBS` 破坏（真实 Rscript 验证通过）。② 健壮性/卡住：R 包安装按 CRAN
> 镜像捕获超时/非零退出并切换备用镜像、超时保留已输出内容、超时/取消杀本次启动的 PID 进程树
> （Windows `taskkill /T /F`）、安装期间心跳日志；下载增加连续无字节增长停滞超时 + `fetch_manifest`
> 支持取消；zip 解包改 staging + 失败回滚，tar 解包失败清理半解包目录，`mklink` 显式 30s 超时/可取消
> 并降级复制；skill 非核心失败改用 `InstallerNonFatalError` 与核心失败区分；GUI 错误/完成弹窗带
> `parent` 与明确「请点关闭」文案、`drain` 包 try/except/finally 保证重调度、运行中关窗确认并取消
> 等待 worker 退出清理、依赖扫描不再阻塞主线程（`app.after` 轮询/120s 超时提示）、探活超时与
> 不可用原因分开记录日志。③ 依赖扫描选择对齐：`adapters/dependency_probe.py` 抽出共享纯函数
> `resolve_selection` / `dedupe_candidates` / `normalize_choice` / `choice_to_preference` 与
> provider/kind 注册接口；下载器三态（`auto` / `reuse:<exe>` / `download`）、读 `settings.json`
> 预填、按来源分组去重（同一 R 的 `bin/x64` 与 `bin` 去重）、显示当前/生效说明、扫描为空/模块
> 缺失明确提示并默认下载官方；显式下载偏好写 `installer.json` 的
> `dependencies.mode = {python, r}`（`settings.json` schema 仍只存路径或 `null`，运行时消费不变）；
> 设置页服务端返回去重候选、共享分组与 `resolved`，前端用同口径去重/分组/生效方式并展示空候选
> 提示。④ 测试：新增 `tests/tools/test_win_installer_b1192.py` /
> `test_win_installer_b1192_e2e.py`（隔离 `--yes` 端到端 + 真实 Rscript 中文 shim），更新既有
> 测试、`tests/ui/test_dependencies_settings.py` 与 `dependencies_settings_check.mjs`；doc 13/16/17
> 与 25 §8 同步，`docs/插件制作指南.md` §9.2.3 补 `plugin_state_lock` 建目录/`state.lock` 说明。
> 发布准备仍暂缓。
>
> **2026-12-19 · v1.14｜b-1187：发布号仍 1.5.0（插件化增量，未另定新号）。** 新增内置插件
> `live-follow` / `ui-inspector`（含 Windows 窗口截图脚本 `window_capture.ps1`，纯 PowerShell +
> .NET，无新依赖；截图显式 `toxlib ui screenshot --out ...`，不写安装目录）；Windows 首装下载器 /
> 更新流程逻辑未改；四处版本真源维持 1.5.0；发布准备继续暂缓。
>
> **2026-12-19 · v1.13｜b-1185：发布号 1.5.0 同步。** 本批为 y 级功能更新（只读实时跟随 + 任务
> 进度），Windows 首装下载器与更新流程逻辑未改（任务状态只落项目内 `.toxlocal/task-status/`，
> 不改安装 / 更新语义）；四处真源同步 1.5.0；发布准备（staging / 安装器重建 / 双跑核验）按用户
> 2026-12-19 新指示暂缓，由后续发布批执行。1.5.0 升级矩阵：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 / 1.4.4
> 可在软件内更新到 1.5.0；1.3.0 沿用 1.4.3 起 legacy swap 兼容口径（旧 helper 一次软件内升级或
> 运行 1.5.0 安装器）；1.2.x 及更早未验证，请用 1.5.0 安装器。
>
> **2026-12-19 · v1.12｜b-1181：发布号 1.4.4 同步。** 本批只改文档校正与小 CLI 出口
> （`plate export svg` / `analysis export` / `feedback`），Windows 首装下载器与更新流程逻辑
> 未改；四处真源同步 1.4.4，安装器随版本号重建并核验 PE FileVersion/ProductVersion=1.4.4 与
> `--version` 输出。1.4.4 升级矩阵：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 可在软件内更新到 1.4.4；
> 1.3.0 沿用 1.4.3 起 legacy swap 兼容口径（旧 helper 一次软件内升级或运行 1.4.4 安装器）；
> 1.2.x 及更早未验证，请用 1.4.4 安装器。
>
> **2026-12-19 · v1.11｜b-1177：发布号 1.4.3 同步 + 1.3.0 兼容。** 本批修更新器与关于页状态
> 缺陷（陈旧 `last_apply_error` 不再盖住新版本、启动只清悬挂 staged 记录、安装时间取较新源、
> Mac uv 备用 tarball pin 0.14.0 + 官方 sha256 + USTC/官方双源），Windows 首装下载器逻辑
> 未改；新增 1.3.0 旧 swap helper 兼容说明（见 §12），本文件随 1.4.3 进入安装包与公开快照
> 白名单；四处真源同步 1.4.3，安装器重建并核验 PE FileVersion/ProductVersion=1.4.3 与
> `--version` 输出。
>
> **2026-12-19 · v1.10｜b-1172：发布号 1.4.2 同步。** 本批只改分析对话框 / 反馈对话框与
> 版本号（相同四处真源同步 1.4.2），Windows 首装下载器逻辑未改；安装器随版本号重建并核验
> PE FileVersion/ProductVersion=1.4.2 与 `--version` 输出。
>
> **2026-12-19 · v1.9｜b-1168：PBS 版本化多源 + 代理输入 + 手动下载/本地包。** 根因：1.4.0
> 把固定资产名 `+20261211` 拼在会滚动的 `LatestRelease/` 下，上游 tag 滚到 20261215 后 NJU/USTC
> 均 404。1.4.1 改为 pin 版本化 tag `20261215`（资产名 `+20261215`、大小 22404750、官方
> `PBS_SHA256=51ce1061…`），多源 NJU → USTC → 官方 GitHub Releases（资产名 `+` 编码 `%2B`），
> `TOXLIB_PBS_URL` 覆盖仍首位优先；移除 Windows 侧 `LatestRelease/`。新增 `--proxy` 与 GUI
> 高级区「网络代理（可选）」（仅 http/https、凭据脱敏、localhost/127.0.0.1/::1 直连，贯穿
> urllib 下载并注入 uv venv / uv pip / Rscript 子进程 env）；下载前日志列出全部候选 URL 与
> 缓存完整路径，GUI 高级区只读展示候选 URL 并支持复制 / 浏览器打开 /「选择本地 Python 运行时
> 包…」；CLI 新增 `--python-archive PATH`（或 `TOXLIB_PBS_FILE`），本地包与缓存一律先校验
> 大小 + sha256 再使用；失败文案逐 URL 列出失败原因并附手动下载 / 缓存路径 / 改用本机
> Python 3.12 指引（保留「下载失败（所有镜像均不可用）」子串）。Mac Swift 同款修复见 §变更
> 日志与 23 文档。版本号 1.4.0 → 1.4.1（四处真源同步）。
>
> **2026-12-18 · v1.8｜b-1120 方案 A 就地更新 + A1 薄壳摊平 + 旧装自动迁移。** 安装器
> `step_shell` 把薄壳摊平到安装根（`<root>\toxlib.exe` + `<root>\_internal\` + 根级
> `installdir.txt`，与 `uninstaller.exe` 同级）并清旧 `toxlib\` 子目录。更新器方案 A：
> 更新暂存/备份/回滚目录全在安装根 `.toxlib-update/{staging,backup,rollback}`，只覆写/
> 删除源码集（不重建 venv、不搬运运行时/薄壳、不整根 rename、不保留旧版整目录），失败按
> 备份+清单回滚，`rollback/` 留上一版 zip；仅依赖声明变化时增量 `uv pip install`。Windows
> 外部 helper 等旧 PID 退出后改用**新版本暂存代码**执行同一事务；旧 b-930 布局
> `<root>\toxlib\toxlib.exe` 在应用前自动迁移到根级（快捷方式同步，失败恢复）。卸载器清单
> 最小兼容根级 `toxlib.exe`/`_internal` 与旧目标（完整补全留后续）。版本号未改。
>
> **2026-12-16 · v1.7｜b-1084 attempt-3：GUI 控件回调路径可测化。** 抽出纯决策函数
> `resolve_gui_skill_source_for_data_root` 与 `resolve_gui_start_selection`：数据根控件变更
> （`data_var.trace_add("write", refresh_data_root_hints)`）实时显示跟随后的 skill 共享源与
> legacy 提示，「开始安装」回调统一经该函数解析数据根/共享源（未显式自定义跟随当前数据根，
> 显式自定义保留）、依赖复用/下载选择、扫描根与 `legacy_data_notice` 提示。补充定向逻辑测试
> 覆盖控件级数据根变更、开始安装选择解析与 legacy 提示（不真实弹窗，未宣称 GUI 端到端实跑）。
>
> **2026-12-16 · v1.6｜b-1086 attempt-2：修复 b-1091 审核项。** PEP 514 注册表探测改按真实
> 布局 `Software\Python\<Company>\<Tag>\InstallPath` 子键读取（默认值 = 安装目录、
> `ExecutablePath` 在子键 values 内；缺失时回落 `<InstallPath>\python.exe`）并继续兼容
> 旧平铺布局；Windows GUI「开始安装」先等待/渲染进行中的依赖扫描，再按选择或候选解析
> 复用/下载（新增 `resolve_gui_dependency_choice`），消除扫描未完成时空选择被强制走
> `download` 的竞态。
>
> **2026-12-16 · v1.5｜b-1084 attempt-2：旧 ~/.toxlocal 兼容与显式路径优先修复。**
> 安装器把默认 `paths.data_root=~/.toxlib` 写入 settings 后，新 `state` 尚无内容且旧
> `~/.toxlocal` 存在时运行时仍兼容读取旧数据（原样保留、不删除不迁移），安装日志输出
> `legacy_data_notice` 提示；数据根沿用旧 `~/.toxlocal` 时按旧根布局解析（状态在根目录）。
> 显式 `state_home`/`cache_home` 仍最高优先，`r_portable` 候选首位为
> `<state_home>/r_portable`。补旧数据 + 安装器写默认 `data_root`、显式 `state_home` +
> 默认 `data_root` 等兼容回归测试。
>
> **2026-12-16 · v1.4｜b-1086：依赖探测复用与 skill 项目扫描对齐 Mac。** 新增纯标准库
> `adapters/dependency_probe.py`（PATH / PEP 514 与 PythonCore 注册表 / 标准目录 /
> conda·pyenv·uv·mise·asdf，R-core 注册表 / 标准目录 / conda；Python 仅 3.12.x、R >=4.2
> 适用）并随安装器内嵌；首装选项页自动扫描并默认复用适用候选（复用 Python 用所选解释器建
> 隔离 `<安装根>/.venv` 不下载 PBS；复用 R 用 `<数据根>/r_portable/library` + R_LIBS shim
> 不改系统 R），用户可改选下载官方依赖或换候选；选择写入 `installer.json` 与运行时
> `settings.json`（合并，不覆盖其它键）；GUI/CLI 新增扫描根、项目勾选建链（junction 失败
> 回退 copytree）、其它 agent 技能目录只读列出，`--scan-projects --json` 与 Mac 对齐。
>
> **2026-12-16 · v1.3｜b-1082：helper 生产路径修正。** finalize 优先用安装根
> `.venv\Scripts\python.exe`、退回裸 `.python\python.exe`；`state_home` / 日志 / 状态
> 路径改为纯标准库解析（读 settings.json + `data_root` 契约），不再导入 `adapters.ui`
> 触发 matplotlib；失败 traceback 落活跃 `update.log`；helper 临时目录与锁文件清理、
> 单实例锁、日志轮转/截断、CLI 自更新改走外部 helper、启动 helper 派发后移到端口检查
> 之后。**2026-12-16 · v1.2｜b-1084：统一数据根 `~/.toxlib`。** 默认 `--data-dir` 从
> `~/.toxlocal` 改为 `~/.toxlib`（其下 `state`/`cache`/`r_portable`/`skill-source`）；
> 选项页新增「数据目录」（可浏览 / 恢复默认），`--skill-source-dir` 默认跟随数据根；
> 安装成功后把 `paths.data_root` 合并写入 `%APPDATA%\toxlib\settings.json`（不覆盖
> 其它键，显式 `state_home`/`cache_home` 仍优先），修正安装器数据目录与运行时状态目录
> 脱节；旧 `~/.toxlocal` 兼容读取不删除；设置页显示生效数据根并可修改后 copy 迁移
> （依赖目录不搬移）。**2026-12-16 · v1.1｜b-1081：Windows 软件内更新切换硬化。** 新增 §12.3：外部 PowerShell
> helper（等旧 PID 退出 → 交换安装根/暂存目录 → 失败回滚并保留 staged → 拉起新版本）；
> 持久 JSONL 更新日志 `<state_home>/update.log`；普通启动发现 staged 也安全消费（失败有
> `last_apply_error` 防重试循环）；版本显示以安装根 `core/version.py` 为唯一真源，
> `installer.json` / `update-state.json` 只在切换成功后写入。Posix/Mac 仍走
> `apply_staged` 直接切换。
> **2026-12-13 · v1.0｜新建（b-919，分发施工批②）。** Windows 侧的一次性首装下载器
> `dist/toxlib-installer.exe`：把「查版 → 下载 → 校验 → 解包 → Python/venv/依赖 →
> R+drc → 薄壳 → CLI → skill → 写 installer.json」一次做完。形态是 **tkinter 图形
> 界面 + `--yes` 非交互**，两者共用同一套步骤实现。本篇记与软件本体薄壳的分工、默认
> 源与清单协议、六步安装与落位、给批③的 uv 契约、R+drc 口径、zip 路径安全、退出码、
> 构建与真机端到端验证。**软件本体薄壳不在本篇**（见 28）。

## 1. 先分清两件东西

| | 软件本体（批①，已落地） | 首装下载器（本篇，批②） |
|---|---|---|
| 产物 | `dist/toxlib/`（onedir 目录，b-930 前是 `dist/toxlib.exe`） | `dist/toxlib-installer.exe` |
| 干什么 | **只启动**已装好的环境 | **一次性**把整套环境装出来 |
| 下载 / 装依赖 | 不下载、不装依赖 | 下载安装包、Python、R、drc、pip 依赖 |
| 何时用 | 每次双击启动 | 第一次安装；装完就可以只留软件本体 |

Mac 侧对称：`Toxlib.app` ↔ `toxlib.exe`；`ToxlibInstaller.app` ↔ `toxlib-installer.exe`。

## 2. 形态与入口

- **tkinter 图形界面**（标准库，不用控制台交互、不用 pywebview）：**单窗口两状态**
  （b-936）——先显示**选项页**（安装目录 + 「浏览…」/「恢复默认」、数据目录（数据根，
  默认 `~/.toxlib`）+ 「浏览…」/「恢复默认」、安装 skill、
  桌面快捷方式，发布源收在「高级」里），点「开始安装」后才切到**进度页**（进度条 +
  日志文本区 + 「安装过程中请勿关闭此窗口」+ 取消按钮）；每一步的开始 / 结束都写进日志。
  进度页在 6 步进度条之外**另显示当前下载已收字节与总字节**（`total` 未知时只显示已收
  字节；b-1074，经线程安全队列送 Tk 主线程，不阻塞界面）；`--yes` 模式按约 1s 节流写
  字节进度日志。取消按钮**立即中断**当前下载 / 解压 / 长命令并清理 `.part` 临时文件
  （不再等当前步骤结束），见 §11。
  **点开始之前不下载、不建目录、也不打开日志文件**；直接关窗 = 什么都没发生。
  旧版的自动开装行为已废弃。
- **向导暴露字段**：安装目录、数据目录（数据根，默认 `~/.toxlib`）、安装 skill（默认勾选）、
  创建桌面快捷方式（默认不勾）、安装完成后运行 toxlib（默认勾选，b-1205）、高级里的发布源
  （默认值 `DEFAULT_SOURCE`，打开时不自动联网检查）。选项页顶部标题固定、底部「开始安装 /
  退出」固定，中间内容可滚动（Canvas + Scrollbar，鼠标滚轮可用），初始窗口尺寸按屏幕逻辑
  尺寸自适应（b-1205，见 §17.1）；安装参数框内有旧版本检测常驻提示与检测结果状态（§17.2）。
  `--data-dir` 语义与界面一致，默认 `~/.toxlib`；`--skill-source-dir` 未显式
  指定时取 `<数据根>/skill-source/toxlib`；安装成功把 `paths.data_root` 合并写入 OS 配置
  路径的 `settings.json`（旧 `~/.toxlocal` 仅兼容读取）。其余内部 / 进阶的
  `--skill-source-dir` / `--project` / `--create-claude` / `--log-file` / `--launcher`
  是内部 / 进阶参数，**只在命令行可用**。命令行显式传的 `--install-root` 会预填到向导
  （显式值 > 默认值）。
- **`--yes` 非交互**：跑**完全相同**的 `run_steps`，日志打到 stdout，不弹窗。这是自动化
  验收与脚本化的入口。`--yes --launch`（b-1205，默认关）：核心安装完成后启动 `toxlib.exe`，
  硬失败不启动，启动失败只记日志、退出码不变（§17.3）。
- **安装逻辑不在 GUI 事件里**：`run_steps` / `step_*` 是唯一实现；GUI 只起工作线程、
  贴日志、更新进度条。与 Mac 的 `InstallerGUI` 把二进制当子进程跑是同一原则。

**控制台子系统：`--windowed`（b-929 改，取代 b-923 的 `--console` + 隐藏）**：exe 用
PyInstaller `--windowed` 构建，是 **GUI 子系统**——Windows **根本不给它分配控制台**，
所以双击在任何机器、任何默认终端下都**不会出现黑框**（b-927 实测：本机由
WindowsTerminal.exe 承载控制台，`ShowWindow(SW_HIDE)` 只会把终端最小化、任务栏仍留条目，
藏不住；改成不分配是唯一与环境无关的解）。代价是 `sys.stdout` / `sys.stderr` 可能是 `None`：

- 启动最早期 `_ensure_stdio()` 用 ctypes `AttachConsole(ATTACH_PARENT_PROCESS)` 接管父
  控制台并重开 `CONOUT$`；**从终端 / 自动化跑时**接管成功，`--help` / `--yes` 的 stdout
  照常可重定向。**双击时**父进程没有控制台、接管失败，静默降级为黑洞流（不抛异常、不弹
  traceback，也**不 `AllocConsole`**，不会凭空冒出黑框）。
- `--yes` 的进度输出**同时写入 `--log-file`**（默认 `<安装根>\install.log`），不依赖 stdout
  重定向——windowed 下 stdout 可能是空的。
- 无控制台时 `--help` **显示在 tkinter 窗口里**（不得静默无反应），退出码仍为 0。

**薄壳与快捷方式参数（b-930）**：

- `--launcher PATH`：开发用，指定预构建的 onedir 薄壳**目录**（含 `toxlib.exe` +
  `_internal`），也可给目录里的 `toxlib.exe`。内置（`_MEIPASS/toxlib/`）、环境变量
  `TOXLIB_LAUNCHER_EXE`、开发态 `dist/toxlib/` 依次回退。
- `--shortcuts {none,desktop}`：默认 `none`（不建）。`desktop` 在桌面创建
  `toxlib.lnk`，指向 `<root>\toxlib.exe`（b-1120 A1；旧布局为 `<root>\toxlib\toxlib.exe`，
  更新/安装迁移时改写目标），起始位置显式设为桌面目录（根外）。
  创建失败只打印提示，**不让安装失败**。

图形模式的 tkinter 界面与 `--yes` 共用同一个 `run_steps`；GUI 日志区里的每一行也同时进
`--log-file`。**日志文件在点「开始安装」之后才打开**（默认 `<所选安装根>\install.log`，
显式 `--log-file` 则用该路径）；`--yes` 仍在 `run_steps` 之前打开日志，行为不变。

## 3. 默认下载源与清单协议

- 默认源是 **GitHub Releases** 常量：`https://github.com/likkj/toxlib/releases/latest/download`；
  `--source` 可覆盖。
- 1.0.0 起默认源已指向公开 GitHub release URL（`.../releases/latest/download`），**协议不改**；
  老自架源只作已装 0.12.0 用户的迁移桥，之后冻结。
- 清单与资产 URL 形状与 `adapters/updater.py` 完全一致：
  `join_url(source, "versions.json")`、`join_url(source, asset["name"])`。
- 清单字段同 updater：`version` 必填非空、`assets` 必填非空且至少一条带 `name`；
  资产按 `platform=windows, arch=x64` 选（`select_asset(assets, platform="windows", arch="x64")`）。
- 复用的函数**从 updater 复制**（首装时目标机还没有源码可 import）：`config_path`
  （updater.py:124-126）、`normalize_source`（:162-166）、`join_url`（:169-173）、
  `select_asset`（:193-207）、`_parse_manifest`（:226-256）、`fetch_manifest`（:266-283）、
  `_sha256_file`（:286-291）、`download_asset` / `_download_asset`（:303-396）。
  **不复制** updater 的 POSIX 专属部分（`run_update` / `_find_uv` / `_python_for_venv` /
  `_rebuild_venv` / 只认 tarfile 的解包）——那是批③要改的共享代码。

### 3.1 完整性 pin 与下载重试（b-1074）

- **第三方大包 pin**：PBS tar.gz 在 `installer.py` 常量 `PBS_SHA256` 写死上游
  python-build-standalone 官方 release（b-1168 起 tag `20261215`，`PYTHON_PBS_TAG` /
  `PYTHON_TARBALL_NAME` 资产名 `+20261215`、`PYTHON_TARBALL_SIZE=22404750`；
  `PBS_SHA256=51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da`）
  `SHA256SUMS` 的 sha256；下载 URL 由 `pbs_download_urls()` 生成：
  `TOXLIB_PBS_URL`（若设，首位）→ NJU 版本目录 → USTC 版本目录 → 官方 GitHub Releases
  `/<tag>/<urlencoded 资产名>`（`+` 编码 `%2B`），**不拼 `LatestRelease/`**（上游 tag 滚动会
  让别名目录里的旧资产 404）；
  R 安装器 `R-4.6.2-win.exe` 的 CRAN 官方校验文件只提供 MD5（`md5sum.R-4.6.2.txt`），
  常量 `R_INSTALLER_MD5` pin 该官方 MD5（`R_INSTALLER_SHA256` 待 CRAN 提供 sha256 后再补）。
  下载完成后校验不匹配删除临时文件并抛中文错误。
- **缓存只复用校验通过的**：`download_first` 不再「存在非空即复用」——有 pin 时校验
  通过才复用；校验失败删除后重下；无校验值时不复用。`download_asset` 缓存 sha256 不符
  也删除重下。
- **重试与超时**：统一错误分类——可重试：HTTP 408/429/5xx、超时、连接重置/失败、短读
  （`IncompleteRead`）、临时 DNS；不可重试：其余 4xx、TLS 证书错误、路径/解压安全错误。
  可重试按 0.5→1→2→4s 指数退避（单次等待封顶 30s，尊重 `Retry-After`），最多 4 次
  无进展失败。单一 120s 超时拆成 **connect 20s + read 120s**（`_SplitTimeoutHTTP(S)Connection`）。
  `download_first` 有备用镜像时每个镜像每轮只试一次，失败**立即切下一个镜像**，整轮全失败
  才退避重试。
- **文件占用重试**：解压写入、`copytree`/`copy2`/`rmtree`/`os.replace`/删旧文件等遇到
  `PermissionError`/`EACCES`/`EPERM`/`EBUSY`（WinError 5/32）做有界退避重试（0.1s 起
  倍增到 1.6s 上限，总上限约 60s）；永久失败仍抛原有中文错误。
- **取消可中断**：下载分块循环、zip 解压循环检查 `ctx.cancel_event`，取消时立即中断并
  清理当前 `.part` / 半写文件（tar 解包在 Python 运行时目录上取消时清理半解包目录）；
  `uv venv`/`uv pip`/R 安装器/`Rscript install.packages`/`mklink`/tar 列表与解包改为
  `Popen` + 轮询取消（取消时 terminate/kill 子进程）。

### 3.2 代理、手动下载与本地包（b-1168）

- **代理输入**：CLI `--proxy URL` 与 GUI 高级区「网络代理（可选）」；留空跟随
  `HTTP_PROXY`/`HTTPS_PROXY`/系统代理。校验只接受 `http://` / `https://`（可含
  `user:pass@` 凭据），拒绝 socks/无主机/非法端口；日志与错误文案经 `_redact_proxy` /
  `_redact_text` 脱敏，不写盘、不持久化。`_open_url` 对外部地址加
  `urllib.request.ProxyHandler({"http": proxy, "https": proxy})`，对
  `localhost`/`127.0.0.1`/`::1` 强制直连；`uv venv`、`uv pip install` 与
  `Rscript install.packages` 子进程 env 注入 `HTTP_PROXY`/`HTTPS_PROXY`/`http_proxy`/
  `https_proxy`（保留 `NO_PROXY`）。
- **手动下载指引与本地包**：`_install_python_runtime` 下载前在日志列出全部候选 URL 与缓存
  完整路径 `<data_dir>\cache\<PYTHON_TARBALL_NAME>`；GUI 高级区只读展示候选 URL 并提供
  「复制网址」「浏览器打开首个网址」与「选择本地 Python 运行时包…」（`askopenfilename`）。
  CLI `--python-archive PATH`（或环境变量 `TOXLIB_PBS_FILE`）指定的本地包先校验大小
  `PYTHON_TARBALL_SIZE` 与 `PBS_SHA256`，通过后复制到缓存再解包、不触网；不匹配直接报中文
  错误（含期望/实际值），不删除用户文件。已校验缓存复用路径保持不变（`download_first` 同时
  校验大小与 sha256，失败删除重下）。
- **失败文案**：所有镜像失败时列出每个候选 URL 及各自失败原因（HTTP 状态/校验错误/网络
  异常，经代理脱敏），并附「手动下载后放到缓存路径 / `--python-archive`（或
  `TOXLIB_PBS_FILE`）/ 改用本机 Python 3.12（`--python` 或 GUI 依赖区）」指引；保留
  「下载失败（所有镜像均不可用）」子串。404/403 保持不可重试。

## 4. 六步安装

安装根 `<root>` = `--install-root`（默认 `%LOCALAPPDATA%\toxlib`；**不放 Program Files**，
更新器要就地写）。

| 步 | 做什么 | 落到哪 | 失败 |
|---|---|---|---|
| 1/6 安装包 | 读 `<source>/versions.json` → 选 windows/x64 → 下载 → 校验 size + sha256 → zip 路径预检 → 解包 | `<root>`（源码树） | 退 1 |
| 2/6 Python | 下载（或从 `--python-archive` / 缓存复用校验通过的）python-build-standalone **Windows x64** `install_only_stripped.tar.gz`（版本化多源 + 大小/sha256 校验）→ 解到 `<root>\.python` → `uv venv` → `uv pip install -e .[analysis] pywebview==6.2.1`（TUNA→aliyun）→ `import webview,numpy,matplotlib` 自检 | `<root>\.python`、`<root>\.venv` | 退 1 |
| 3/6 R+目标包 | CRAN 官方 `R-4.6.2-win.exe`（R_INSTALLER_MD5 校验）静默 `/VERYSILENT /CURRENTUSER /DIR="<root>\r_portable" /COMPONENTS="main,x64" /NORESTART`；b-1192：`_install_drc_to_library` 先以显式私有库探针判定缺失/不可加载包（删损坏目录与 `00LOCK*`），`install.packages(c(...missing), lib="<root>/r_portable/library", repos=…)`；按 CRAN 镜像捕获超时切备用镜像（杀进程树 + 心跳），`rc==0` 后仍须探针可加载才算成功 | `<root>\r_portable`，目标包进 R **自带 library**；复用外部 R 时进 `<数据根>\r_portable\library` + `R_LIBS` shim | 退 1 |
| 4/6 薄壳 | 把预构建的 onedir 产物**摊平**到安装根：`<root>\toxlib.exe` + `<root>\_internal\` + 根级 `<root>\installdir.txt`（b-1120 A1，与 `<root>\uninstaller.exe` 同级）；清旧布局 `<root>\toxlib\` 子目录，旧单文件残留由新产物原地覆盖（不先删） | `<root>\toxlib.exe`、`<root>\_internal\`、`<root>\installdir.txt` | 退 1 |
| 5/6 CLI | Windows 不需要 shell shim，直接用 `<root>\.venv\Scripts\toxlib.exe` | 同上 | 退 1 |
| 6/6 skill | 复制 `<root>\tools\mac\skill\toxlib` → 共享源 `%USERPROFILE%\.toxlib\skill-source\toxlib`；安装根 ensure Agent 主目录（b-1310）；项目级用 **junction（`mklink /J`，30s 超时可取消）或复制** | 共享源 + `<root>\CLAUDE.md`、`<root>\AGENTS.md`、`<root>\.claude\settings.json`、`<root>\.claude\skills\toxlib`、`<root>\.agents\skills\toxlib` + `<项目>\.claude\skills\toxlib` | 记失败，核心安装已完成并报 `InstallerNonFatalError`（整体退 1，文案区分非核心失败） |

**安装根 Agent 主目录（b-1310 / b-1390）**：步骤 6/6 在安装根幂等 ensure `CLAUDE.md` /
`AGENTS.md`（内容相同）、`.claude/settings.json`（`permissions` 全放开 + `env` 的
`TOXLIB_HOME` / `TOXLIB_INSTALL_DIR`，不写 `TOXLIB_PROJECT`）与四 provider skill 挂载
（`.claude/skills/toxlib` 给 Claude；`.agents/skills/toxlib` 给 Codex / dsh；Hermes 项目级同读
`.agents/skills` 但需 git 根 + `hermes skills trust`，故 Hermes home 已存在时另幂等挂用户级
`<HERMES_HOME>\skills\toxlib`，Windows 默认 `%LOCALAPPDATA%\hermes\skills\toxlib`）；
哈希清单 `.claude/toxlib-agent-home.manifest.json` 只更新缺失或内容等于上次自动生成哈希的
文件，用户手改冲突只 WARN 不覆盖；`--no-skill` 跳过。b-1390 模板新增 `toxlib agent` 能力与
版本守卫、skill 共享源与先读 `SKILL.md`、Hermes 第四 provider、需人确认动作清单、plan 明文
`confirmToken`（TTL 900s）与 `settings set` 改不了 agent-panel 配置的提醒，模板哈希随之变化
（旧安装根未手改模板会被刷新，手改保留）。更新器不删除/覆盖 `.claude/` 与
`CLAUDE.md`/`AGENTS.md`，`pack_dist.py` 与公开快照不携带这些生成文件。

### 4.1 复用已有安装（b-1074 补充）

开始安装前先做**轻量健康校验**（`detect_existing_environment`）：检查 `<root>\.python\python.exe`、
`<root>\.venv\Scripts\python.exe`（`-c "import webview, numpy, matplotlib"` 探活）、
`<root>\r_portable\bin\x64\Rscript.exe`（`--version` 与逐包探活 `drc/lme4/pbkrtest/lmerTest/emmeans`
的 `packageVersion`，并探 `estimability`，结果存 `r_packages` / `r_packages_ok`，保留旧的
`rscript_ok` / `drc_ok` 字段）、薄壳 `<root>\toxlib.exe`（兼容旧 `<root>\toxlib\toxlib.exe`）；
若 `~/.toxlib/installer.json` 指向该根也记录。

- 命中完整已有环境：日志明确标出「**检测到已有环境，复用依赖，仅更新 toxlib 包**」，
  步骤 2/3 标记「跳过」不空跑（不再下载 PBS / R 安装器 / 依赖）；仍执行步骤 1（清单
  最新 toxlib 包，按原 size+sha256 校验）、步骤 4/5/6（薄壳、CLI、skill 覆盖更新）并
  复制卸载器。
- 部分缺失/损坏：只补缺的部分——例如 R 可用但缺某个目标包（drc 或 lmerTest/emmeans 等）
  时跳过 R 安装器下载，只对缺失包跑 `install.packages`（幂等，已装包目录不重装）；
  **b-1192：跳过与否以探针可加载性为准（不再以 `is_dir()` 为准）**，探针报 missing 的
  包目录（含损坏目录与 `00LOCK*` 锁目录）先删除再强装，安装 `rc==0` 后仍须探针全部可加载；
  venv 探活失败时重建 `.venv`；PBS 运行时探活失败才重新下载解包。探活失败（超时/启动异常/
  非零退出）按原因写 `probe_errors` 并进日志，不再折算成包缺失。
- 不改版本硬点（`INSTALLER_VERSION` 保持 1.2.2，发布准备另批处理）。

**另外必须写 `%USERPROFILE%\.toxlib\installer.json`**（`source` / `install_dir` / `version` /
`installed_at`，另带 `data_dir`、`skill_source_dir`、`skill_links`，创建了桌面快捷方式时
带 `shortcut`）。不写的话，装好后软件内更新不知道装在哪、从哪更新；卸载器也据此找回
项目级 skill 链接与快捷方式。安装末尾把独立卸载器复制到 `<root>\uninstaller.exe`（见 §13）。

**薄壳指针坑**：批①的 `dist/toxlib/installdir.txt` 内容是**构建机路径**（如
`D:\<构建目录>\tox-workspace`）；安装器必须把它重写成真正的 `<root>`，否则装完的薄壳
会指回开发机。b-1120 A1 起指针写在安装根 `<root>\installdir.txt`（薄壳 `_pointer_dir()`
仍读 exe 同级；旧布局的 `<root>\toxlib\installdir.txt` 随子目录一起清掉）。

**存量迁移坑**：旧 b-930 子目录布局 `<root>\toxlib\toxlib.exe` 仍被启动器/更新器/卸载器
兼容识别；新版安装器直接清掉 `<root>\toxlib\` 并摊平到根级，旧 b-930 之前根级单文件
`<root>\toxlib.exe` 由新产物原地覆盖（不再先删，避免误删新布局）。存量用户不重装时，
更新器在应用前也会自动迁移旧子目录布局（见 §12.4）。

## 5. R 与目标 R 包的口径

- **R 用 CRAN 官方 Windows 安装器**（Inno Setup）。`/CURRENTUSER` = 免管理员（注册表写
  HKCU）；`/DIR` 指定 `<root>\r_portable`；Windows 的 R 可重定位。
- **目标包 `c("drc","lme4","pbkrtest","lmerTest","emmeans")` 装进 R 自带的 library**
  （`<root>\r_portable\library`），**不是**私有 library。理由：
  `adapters/analysis/r_engine.py` 探测 drc 时**不设 `R_LIBS`**（`_probe_drc` 直接跑
  `Rscript --vanilla probe_drc.R`），装私有 library 会「加载不到 drc」。Rscript 候选路径
  正是 `executable_dir()/r_portable/bin/x64/Rscript.exe`。
- **只装缺失包**（b-1140；b-1192 起以探针为真值）：`_install_drc_to_library` 以
  `_probe_r_packages(library=<私有库>)` 判缺失/不可加载（R 代码显式 `.libPaths(c(lib, ...))` +
  `find.package` 路径必须位于私有库，子进程环境清掉用户 `R_LIBS/R_LIBS_USER/R_LIBS_SITE`），
  对缺失包删除对应目录与 `00LOCK*` 后 `install.packages` 只传缺失包名；
  `rc==0` 后仍要再次探针全部可加载才算成功，否则按失败切下一个 CRAN 镜像（超时/非零退出
  同样切镜像，超时杀进程树并保留已输出内容，安装中每 30s 输出心跳日志）。探针本身超时/
  启动异常/非零退出抛 `InstallerError`（「R 包探针失败…」），不再伪装成「5 个包全缺」。
- `install.packages` 的 `dependencies` **只取 `c("Depends","Imports","LinkingTo")`，不要
  `TRUE`**——后者会多拉 Suggests（本仓 b-596 实测 +52 包 / +220.80MiB）。闭包规模：
  `drc 4.0-0` 闭包 73 包已含 `lme4 2.1-0` + `pbkrtest 0.5.5`，再加 `lmerTest 3.2-1` +
  `emmeans 2.0.5` + `estimability 2.0.0` 仅 +3 包约 4.6MB（b-1135 CRAN 元数据核实）；
  **不 pin 版本号**，记录实际装到的版本。
- **updater 自动补包**（b-1140）：更新成功后 `ensure_r_packages` 对既有
  `r_portable/library` 逐包探活；只缺什么补什么（全部已在则不起 `install.packages`），
  补装失败只写 `warnings` 与更新日志中的 `r_packages` 事件，**不拖垮更新、不触发回滚**；
  源码覆写/回滚仍不碰 `r_portable` 内容（只增不改）。
- Mac 的私有 library + sh shim + dylib 补丁 + codesign **一概不需要**；Mac 安装器同目标
  包清单（`kRTargetPackages`），但 Swift 改动本机无法实测，**标未核**。
- 参考项目标注（b-1136，参考日期 2026-12-18，仅运行时依赖 / 公式参考，不复制源码）：
  lme4（https://github.com/lme4/lme4，GPL (>=2)）、lmerTest
  （https://github.com/runehaubo/lmerTestR，GPL (>=2)）、pbkrtest
  （https://github.com/cran/pbkrtest，GPL (>=2)）、emmeans
  （https://github.com/rvlenth/emmeans，GPL-2 / GPL-3）；Mac 侧同表见
  `23_Mac安装与更新.md` 的 2c-R 参考标注小节。

## 6. 给批③的 uv 契约

**安装器把内嵌的 `uv.exe` 装到 `<root>\uv.exe`。** 批③的 updater Windows 分支要能找到它，
就用这个位置（或先查 `<root>\uv.exe`）。这是本批与批③的接口，不要在批③里另选路径。

- `uv.exe` 在构建时下载并缓存到 `dist/uv.exe`（PyInstaller `--add-data` 内嵌进安装器），
  **不打进仓**（`dist/` 已 gitignore）；b-1074 起下载时按 PyPI simple 索引的 `#sha256=`
  校验，不匹配拒绝解出。
- 安装器运行时从 `sys._MEIPASS\uv.exe` 拷到 `<root>\uv.exe`；开发态回退 `TOXLIB_UV_EXE`
  或 PATH 上的 `uv`。

## 7. 路径安全

第 1 步的 zip 是外部输入，**先预检再解包**。拒绝：

- 绝对路径（`/x`、`\x`）；
- 盘符路径（`C:`）；
- 反斜杠分隔的条目（统一要求 `/`）；
- 任何 `..` 段（含中间的 `sub/../../x`）。

解包时逐条再做一次「目标路径必须在 `<root>` 内」的包含检查，双保险。Python 的
python-build-standalone 包同样先用 `tar -tzf` 列表做同一套检查，再用 Windows 自带的
`System32\tar.exe`（bsdtar）解包并 `--strip-components 1`。

## 8. 退出码

沿用 Mac 安装器口径：**0 成功 / 1 失败 / 2 用法错误**。

- `--help` → 0；`--version` → 0；
- 未知参数 / 多余位置参数 → 2（argparse）；
- 任何安装步骤失败 → 1，打印中文 `[FAIL] …`，**不甩 traceback**；
- skill 步骤有冲突 → 配置已写，但整体退 1；b-1192 起抛出 `InstallerNonFatalError`，CLI 打印
  `[WARN] 核心安装已完成…非核心步骤失败：skill 链接…`，GUI 状态为「安装完成（非核心步骤有
  失败）」并以警告框提示，与核心安装失败（`[FAIL]` / 安装失败）区分。
- 安装完成后运行（b-1205）：GUI 完成（含仅非核心失败）自动启动 `toxlib.exe` 失败只在日志 /
  弹窗提示，**不改退出码**；`--yes --launch` 同样启动失败不改 0/1 退出码，硬失败不启动。

## 9. 构建

```powershell
python tools\win\installer\build-installer.py
```

- 用 **PyInstaller 6.21.0**，`--onefile --windowed --noupx --bootloader-ignore-signals`
  （GUI 子系统，无控制台；见 §2），构建 `tools/win/installer/installer.py`，并把 `uv.exe`、
  **`uninstaller.exe`** 与 **onedir 薄壳目录 `dist/toxlib/`** 作为 `--add-data` 内嵌。薄壳目录以
  `--add-data "<dist>\toxlib;toxlib"` 落到 `_MEIPASS\toxlib\`，运行时整份拷到
  `<root>\toxlib\`（b-930：目录不能当单文件内嵌；单文件安装器体积因此增加约 20.9MB）。
- **一并构建独立卸载器**（b-1074）：先构建 `tools/win/installer/uninstaller.py` 为
  `dist/uninstaller.exe`（同样 `--onefile --windowed --noupx`），再把
  `<dist>\uninstaller.exe` 以 `--add-data "<dist>\uninstaller.exe;."` 内嵌进安装器；
  安装器运行时复制到 `<root>\uninstaller.exe`。
- **uv wheel 校验**（b-1074）：`build-installer.py` 从 TUNA PyPI simple 索引解析 uv
  win_amd64 wheel 的 `#sha256=...`，下载后校验 sha256 不匹配拒绝解出（原来无校验）。
- installer 自身仍是 **onefile**：它只需要一次性解压运行，没有常驻 CWD 占用的场景；
  `--bootloader-ignore-signals` 继续保留。
- 版本资源从 `core/version.py` 的 `TOOL_VERSION_NUMBER` 生成；构建脚本会断言
  `installer.py` 的 `INSTALLER_VERSION` 与它一致，不一致即拒绝构建（照 Mac
  `build-installer.sh` 的做法，防版本漂移）。
- 图标：与薄壳共用 **`tools/win/ico_gen.py`**（禁止两份 ICO 逻辑）。薄壳的
  `build-launcher.py` 改成 import 它；抽出前后产物字节一致（sha256 相同）。
- 产物在 `dist/`（gitignore，不进仓）：`toxlib-installer.exe`、
  `toxlib-installer.ico`、`uninstaller.exe`、`uv.exe`（缓存）。

## 10. 本批验证记录（2026-12-13，本机）

| 项 | 结果 |
|---|---|
| 只依赖标准库 | `tools/win/installer/*.py` 无第三方 import（按验收 grep） |
| 构建 | `dist/toxlib-installer.exe` 本机实测 40,162,394 字节（onefile 每次构建有几百字节浮动）；`FileVersion` / `ProductVersion` = 0.10.0 |
| 退出码 | `--help` → 0；未知参数 → 2 |
| 恶意 zip | `..` / 盘符 / 绝对路径 / 中间 `..` 四类全部拒绝，未越界写盘 |
| 无 windows 资产 | 中文提示 + 退 1，`Traceback` 0 次 |
| ICO 重构 | 共享模块重生成 ICO 与批① `dist/Toxlib.ico` sha256 完全一致 |
| 端到端真装 | mock 源 + `--yes` 装到临时根：六步全过；源码树 / 解释器 / Rscript / 薄壳 / `installdir.txt` / `uv.exe` / `installer.json` / skill 共享源 / 项目级 junction 全部 OK；依赖自检 `deps_ok`、drc 4.0.0、CLI 0.10.0、薄壳 `--help` 退 0、`/api/health` 200（`E2E_INSTALL_OK`） |

b-930（薄壳改 onedir）补充验证（2026-12-13，本机，定点探针）：

| 项 | 结果 |
|---|---|
| 薄壳步骤 | 拷目录到 `<root>\toxlib\`；指针写到 exe 同级并指向 `<root>`；旧单文件 `toxlib.exe` 与根级 `installdir.txt` 被移除（`SHELL_STEP_OK`） |
| 装完能起 | 从 `<root>\toxlib\toxlib.exe` 启动，`LOCALAPPDATA` 指向无关目录时仍靠 exe 同级指针找到安装根（`SHELL_STEP_OK`） |
| 整根搬运 | `WINDOWS_ROOT_RUNTIME` = `toxlib` / `uv.exe` / `r_portable`，暂存目录里薄壳目录与 exe 都在；旧布局兼容复制单文件（`PRESERVE_OK`） |
| 快捷方式 | 临时桌面目录建 `toxlib.lnk`：target = `<root>\toxlib\toxlib.exe`，WorkingDirectory 在根外；默认 `none` 与创建失败都不让安装失败（`SHORTCUT_OK`） |

b-936（GUI 向导化：打开不再自动开装）补充验证（2026-12-13，本机，源码运行 + 假源，
**不启动 `dist/toxlib-installer.exe`**）：

| 项 | 结果 |
|---|---|
| 静态回归 | `grep -nE 'app\.after\([0-9]+, *start\)'` 无输出；自动开装已删 |
| 空闲态零动作 | 打开 GUI 10 秒：安装根未创建、日志无 `[1/6]`、无子进程、窗口标题 `toxlib 首装下载器 0.11.0`（`IDLE_PROBE_OK`） |
| 零下载 | 本地请求日志源作 `--source` 打开 15 秒：`requests.log` 为空、安装根未创建（`ZERO_DOWNLOAD_OK`） |
| 装到所选目录 | 测试缝模拟点开始（`TOXLIB_INSTALLER_TEST_START`）+ 模拟改目录（`TOXLIB_INSTALLER_TEST_ROOT`）：`ctx.root` / `installer.json.install_dir` 均为所选目录，默认根与命令行预填根都未创建（`CHOSEN_ROOT_OK`） |
| 取消 / 关窗 | 未点开始关窗 → 退 0、无目录、无请求、日志未打开；安装中点取消 → 当前步骤结束后抛「已取消（用户请求停止）」（`CANCEL_PROBE_OK`） |
| 自定义根后薄壳找根 | 用真实 `step_shell` 装到自定义根：`<root>\toxlib\toxlib.exe` 起得来、`/health` 200、子进程 cwd == 所选根；去掉 exe 同级 `installdir.txt` 后仍靠 `<exe 目录>\..`（= `<root>`）找到根（`SHELL_FIND_ROOT_OK`） |
| `--yes` 回归 | 假源 + 受限 PATH：`[1/6]` 跑完、`[2/6]` 因源码态无 uv 失败退 1、全程无主窗口（`YES_REGRESSION_OK`） |

探针与日志放在数据根的 `tmp/b919/`（b-930）与 `tmp/b936/`（b-936），
不进仓库。

## 11. 已知限制

- **只适配 Windows 11 x64**：不做其它系统 / 架构分支。
- **控制台窗口**（见 §2）：exe 用 `--windowed` 构建（GUI 子系统），Windows 不分配控制台，
  双击不会出现黑框；stdout 可能为 `None`，由启动期 `AttachConsole` 兜底 + `--log-file`
  （默认 `<安装根>\install.log`）承载进度输出，无控制台时 `--help` 显示在 tkinter 窗口里。
- **取消可中断（b-1074；b-1192 强化）**：点取消后立即中断当前下载（分块循环检查取消并删除
  `.part` 临时文件）、zip 解压（staging 解包，失败/取消清理 staging 并回滚已落位文件）、tar
  解包（终止 tar 子进程并清理半解包目录）与长命令（`uv venv` / `uv pip` / R 安装器 /
  `Rscript install.packages` / `mklink` 等用 `Popen` + 轮询取消，超时/取消时 Windows 以
  `taskkill /PID <pid> /T /F` 杀本次启动的整棵进程树并尽量回收已输出内容）；取消后步间
  不再继续。网络 connect 阶段受 20s 短超时约束、read 阶段受 120s 超时约束；b-1192 增加
  下载总停滞超时（默认 120s 无字节增长，`TOXLIB_DOWNLOAD_STALL_TIMEOUT` 可覆盖），停滞按
  超时重试/切镜像；`fetch_manifest` 同样响应取消。向导化后仍是同一语义（b-936）：未点
  「开始安装」就关窗则什么都不发生；取消按钮文案「立即中断当前下载 / 安装并清理临时文件」；
  运行中点窗口关闭会先确认并置取消位、等待后台 worker 退出清理后再销毁窗口。
- **R 复用 shim 编码（b-1192）**：复用了外部 R 时 `<数据根>\r_portable\bin\x64\Rscript.cmd`
  按系统 ANSI 代码页（`mbcs`）写入（非 ASCII 路径优先 8.3 短路径，失败再按系统代码页），
  不再用 UTF-8 写 `.cmd`（cmd.exe 按 GBK 等代码页读取会破坏中文库路径的 `R_LIBS`）；运行侧
  `r_engine` / `updater` 的 shim 路径与 `R_LIBS` 消费口径不变。已用真实 Rscript 验证中文路径
  下 `R_LIBS` 与 `.libPaths()`。
- **依赖选择持久化（b-1192）**：`settings.json` 的 `dependencies.python/r` 仍只接受可执行
  路径或 `null`（`null` = 自动；运行时 `r_engine` / `ToxlibLauncher` / `updater` 消费语义
  不变）；GUI 预填同时读 `installer.json` 的 `dependencies.mode = {"python": "auto"|
  "download"|"reuse", "r": ...}`，用于区分「用户显式下载官方」与「自动扫描无候选后下载」。
  `installer.json` 除原有 `dependencies.{python,r}` 详单外新增 `dependencies.mode`，旧读侧
  忽略未知键即可兼容。
- **R 安装器上游只发布 MD5**（b-1074）：CRAN 官方校验文件是 `md5sum.R-4.6.2.txt`，
  没有公开 sha256；当前 pin 官方 MD5 并在下载后校验。若后续 CRAN 发布 sha256，再补常量
  并同时校验。
- **R 安装器会写 HKCU 与用户级开始菜单项**：这是 `/CURRENTUSER` 的固有行为（免管理员
  的代价），安装器不另写注册表。
- **首装按 Mac 口径默认全装**：`.[analysis]`（约 354MB）+ R（约 365MB）+ 目标 R 包闭包
  （drc 树约 161MB；b-1140 新增 lmerTest/emmeans/estimability 仅 +3 包约 4.6MB 下载 /
  约 10–15MB 磁盘），磁盘占用较大；没有做「可选不装 R / 不装分析」的开关。
- **1.0.0 起默认源是 GitHub Releases**：公网首装可用；老自架 Tailscale 源只作已装 0.12.0
  用户的迁移桥，之后冻结。

## 12. Windows 软件内更新（批③，b-921）

首装之后，Windows 的「设置 → 关于 → 立即更新」与 `toxlib update` 和 Mac 共用
`adapters/updater.py`。差异全部落在**布局 / 内容判断**上，不按 `os.name` 二选一
（Mac 回归网 `tests/updater/` 就在 Windows 上跑 POSIX 布局）：

| 环节 | Windows 口径 |
|---|---|
| 选资产 | 清单 `platform=windows, arch=x64`；`host_platform()` 检测代替写死的 mac/arm64，`run_update` / `check_update` 可显式传 `platform` / `arch`（`select_asset` 默认值不变） |
| 解包 | 清单 `asset.platform == "windows"` 或 `zipfile.is_zipfile()` 内容嗅探走 `_validate_zip` / `_extract_zip`；tar 分支原样。zip 拒绝绝对路径 / 盘符 / UNC / 反斜杠 / `..`（与 §7 同口径，代码重写，不 import 安装器） |
| 依赖环境 | b-1120 方案 A：**不重建 venv、不复制 `.python`/`r_portable`/薄壳/`uv.exe`**；只用既有 `.venv`，仅当 `pyproject.toml` 依赖声明（CRLF 归一后）变化时增量 `uv pip install -e '.[analysis]' pywebview==6.2.1`（uv 仍按 `_find_uv` 顺序找：`TOXLIB_UV` → PATH → `<root>\uv.exe` → `.venv\Scripts\uv.exe` → 用户级） |
| venv 路径重写 | 方案 A 下 `.venv` 留在安装根不动，editable 安装路径本来就指向 `<root>`（无需再 `_relocate_venv`；旧函数保留供兼容测试） |
| 安装根解析 | 显式入参 → `TOXLIB_INSTALL_DIR` → `TOXLIB_HOME`（marker `adapters/ui/server.py`，与薄壳同为权威）→ `installer.json` → `sys.prefix` 自推 → `%LOCALAPPDATA%\toxlib`；都不成立报 `E_UPDATE_NOT_INSTALLED`，不再静默指向 `~\toxlib` |
| 根内运行时/薄壳 | zip 里只有源码；方案 A 运行时与薄壳**全程不动**（不搬移、不替换）。旧 b-930 薄壳布局 `<root>\toxlib\toxlib.exe` 在应用前自动迁移到根级 A1（移 `toxlib.exe`/`_internal`、写根级 `installdir.txt`、改桌面快捷方式，失败恢复）。成功后不保留旧版整目录，只在 `<root>/.toxlib-update/rollback/` 留上一版 zip |
| 「重建应用」 | `.app` + swiftc 是 Mac 专有；Windows 设置面板不渲染该按钮（Mac 侧照旧） |

失败语义不变：uv 缺失 / 依赖安装失败仍是中文文案 + `E_UPDATE_INSTALL`，CLI 映射退 2，
不甩 traceback。**b-1120 方案 A 起不再整根 rename**（原 §12.1 的锁语义只适用于旧实现；
新实现仅覆写源码文件、备份/回滚在 `<root>/.toxlib-update/`，运行时与薄壳不搬），详见 §12.4。

### 12.0 旧 1.3.0 swap helper 兼容（b-1177）

1.3.0 的 Windows helper 会在 finalize 前把旧安装根移到 `<install>-versions/<旧版>` 并把 staged
目录换进安装根（swap 协议）；1.4.x 的 `finalize_applied_update` 原先要求 staged 路径仍存在，
导致 1.3.0→1.4.x 软件内更新必报 `E_UPDATE_STAGED` 并回滚（旧用户会看到「更新失败：暂存更新目录
不存在」残留）。1.4.3 起：staged 路径不存在但安装根 `core/version.py` 已等于目标版本时走
`legacy_swap_accepted` 兼容分支——`_relocate_venv` 重写 `.venv` 路径 → `_commit_applied_version`
（写 `installer.json` 与 `update-state.json`，清 staged/last_apply_error）→ 回滚包 → 清理旧
兄弟目录（`<install>-staging` / `<install>-versions`）→ `ensure_r_packages` → 拉起新版；安装根
版本也不等于目标时仍抛 `E_UPDATE_STAGED`。1.4.x→1.4.x 的 in-place 路径（staged 存在）不变。
1.4.0 / 1.4.1 / 1.4.2 可在软件内更新到 1.4.3；1.3.0 用户可在 1.4.3 发布后由旧 helper 一次
软件内升级或运行 1.4.3 安装器；1.2.x 及更早未验证请用 1.4.3 安装器。1.4.2 更新说明中
「已装 1.4.0 及更早版本的机器也可通过软件内更新升级」的表述以本版口径为准。
**1.5.2 升级矩阵**：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 / 1.4.4 / 1.5.0 / 1.5.1 可在软件内更新到 1.5.2；1.3.0 沿用上述
legacy swap 兼容口径（旧 helper 一次软件内升级或运行 1.5.2 安装器）；1.2.x 及更早未验证，
请用 1.5.2 安装器安装或覆盖。发布资产（staging / 安装器重建 / 双跑 / Release）由后续发布批
执行。
**1.5.1 升级矩阵**：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 / 1.4.4 / 1.5.0 可在软件内更新到 1.5.1；1.3.0 沿用上述
legacy swap 兼容口径（旧 helper 一次软件内升级或运行 1.5.1 安装器）；1.2.x 及更早未验证，
请用 1.5.1 安装器安装或覆盖。发布资产（staging / 安装器重建 / 双跑 / Release）由后续发布批
（b-1211）执行。
**1.5.0 升级矩阵**：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 / 1.4.4 可在软件内更新到 1.5.0；1.3.0 沿用上述
legacy swap 兼容口径（旧 helper 一次软件内升级或运行 1.5.0 安装器）；1.2.x 及更早未验证，
请用 1.5.0 安装器安装或覆盖。发布准备（staging / 安装器重建 / 双跑）按用户 2026-12-19 要求暂缓。
**1.4.4 升级矩阵**：1.4.0 / 1.4.1 / 1.4.2 / 1.4.3 可在软件内更新到 1.4.4；1.3.0 沿用上述
legacy swap 兼容口径（旧 helper 一次软件内升级或运行 1.4.4 安装器）；1.2.x 及更早未验证，
请用 1.4.4 安装器安装或覆盖。

### 12.1 Windows 目录切换的锁语义（b-925，史测定稿；b-1120 方案 A 起仅作旧实现记录）

上面「失败会走既有回滚」的旧判断已被本节取代。b-924 在 Windows 11 实测定论：

| 事实 | 结论 |
|---|---|
| CWD 在目录 X 内 → `os.rename(X, Y)` | 必败 WinError 32；CWD 在 X 的任意子目录同样败（WinError 5） |
| CWD 不在 X 内，X 里有正在运行的 exe（ping.exe / 真 venv python.exe 都试过） | **成功**——Windows 只锁 CWD，不锁运行中的映像文件 |
| 另一个进程（如常驻的薄壳 `toxlib.exe`）CWD 在 X 内 | 本进程 rename 仍失败（WinError 32） |
| X 内有被打开的文件句柄 | rename 失败（WinError 5） |
| `shutil.move` 的目录分支 | 只在 `os.rename` 抛 OSError 时退化：先完整复制、再删源目录；删源撞锁即中途失败，**源目录已被部分删除** |

因此切换实现改为：

- **`apply_staged` 只用 `os.rename`**（不用 `os.replace`：Windows 上它连空目录都不能覆盖；
  跨卷 rename 报 WinError 17——本场景 install / `-staging` / `-versions` 是同级兄弟目录，
  同卷成立）。任何 `os.rename` 失败都如实失败，**不再有「复制后删除」的兜底**。
- **首次 rename 撞到 WinError 32/5 时，把本进程 CWD 移到 `tempfile.gettempdir()` 再重试
  一次**；CWD 必须出安装根（只退一层不够）。这一步用 `IS_WINDOWS` 守卫：POSIX 允许
  rename 被 CWD 占用的目录，Mac 上首次即成功、永不进入该分支。**CWD 在 `finally` 里恢复
  原值**——CLI `toxlib update` 在 apply 之后还要继续跑。
- **薄壳 `tools/win/launcher/ToxlibLauncher.py` 启动子进程前也把自己的 CWD 移出安装根**：
  它是常驻父进程（`child.wait()`），CWD 停在根内会一直挡着子进程的 rename。子进程仍以
  `cwd=<root>` 启动，找根顺序 / `TOXLIB_LAUNCHER` / 参数转发 / 退出码均不变。
- **b-1120 方案 A 起不再使用上述整根 rename / chdir 重试**：更新只就地覆写源码集（备份
  与回滚都在安装根内 `.toxlib-update/`），运行时 `.venv`/`.python`/`r_portable`/薄壳不动；
  `apply_staged` 不再有 rename 失败分支。旧版本体（升级前）仍走旧实现，首次升到方案 A
  需一次新版安装器或旧版自身更新把新版代码写进安装根。

错误文案的真实含义：

- `E_UPDATE_INSTALL` +「切换版本失败，**已回滚**：…」——只有 `moved=True` 且旧版已成功
  挪回安装根时才这么说。
- `E_UPDATE_INSTALL` +「切换版本失败，**旧版本未改动**：…」——还没把旧根挪出去
  （含 `_prune_versions` 就失败的情况），旧根原封不动。
- `E_UPDATE_ROLLBACK`——旧根已挪出、新根已就位后失败，且挪回也失败；消息里给出
  **旧版本实际所在的 `-versions/<旧版>` 路径**，可手动移回。

已知限制：安装根内有被打开的文件句柄（日志 / 数据库 / 其它进程占用）时 `os.rename`
仍会 WinError 5。此时**安全失败**——旧安装根原封不动、如实报错；关掉占用该目录文件的
程序（或重启后再试）即可。

### 12.2 存量安装的兼容口径（0.11.0 发版）

Windows 侧 **0.11.0 是首个分发版本**，此前没有对外发布的安装包，因此线上**没有真实的存量
安装**——本节只为发版后自测 / 早期内部装的机器留口径，后来人不要误以为存在大批存量用户。

- **b-1120 方案 A / A1**：旧版 b-930 子目录布局 `<root>\toxlib\toxlib.exe` 保留兼容
  （launcher `_find_root` 列根级优先、再旧子目录；卸载器清单含根级 `toxlib.exe` 与
  `_internal` 且兼容旧 `toxlib\` 与旧快捷方式目标）。新版安装器清旧子目录摊平到根级；
  存量不重装时，更新应用前 `migrate_legacy_launcher_layout` 自动迁移（移动
  `toxlib.exe`/`_internal` 到根、写根级 `installdir.txt`、改桌面快捷方式目标、清空旧
  子目录；失败按已移动项逆序恢复并抛 `E_UPDATE_MIGRATE`）。旧单文件 `<root>\toxlib.exe`
  布局已无实际存量（0.11.0 前无发布），A1 根级路径与其同名，由新产物直接覆盖。

### 12.3 外部 helper、持久更新日志与启动消费 staged（b-1081）

§12.1 的 chdir 重试仍保留在 `apply_staged` 内部（CLI / 测试 / POSIX 用），但 Windows
**软件内更新**不再让运行中的进程自己 rename 安装根——运行中的 Python 会持有
`.venv` / `.python` 下已加载的 DLL/文件句柄，单靠 chdir 不保证可改名，且旧流程只在
`restart_requested` 时切换、失败只 `print` 到无控制台的 stderr。

- **外部 helper（安装目录之外）**：`updater.spawn_windows_apply_helper` 在
  `%TEMP%\toxlib-update-helper-*` 写 `apply_update.ps1` / `finalize_update.py` /
  `config.json` / `result.json`，用系统 PowerShell（`CREATE_NO_WINDOW`）启动后立即返回。
  helper 工作目录在系统临时目录，流程：
  1. 等待旧 PID 退出（默认 120s，超时只记日志退出，不碰目录）；
  2. 若暂存目录已不存在且安装根版本已是 staged 版本 → `already_applied` 幂等退出；否则调用
     安装根 Python（优先 `.venv\Scripts\python.exe`，失败再退裸 `.python\python.exe`）
     执行 `finalize_update.py apply`，其 `sys.path` **指向新版本暂存目录**（b-1120 起最终
     应用逻辑来自新包自己的 `adapters/updater.py`）：
     校验暂存目录版本 → 迁移旧薄壳布局（如有）→ 按清单备份受影响旧文件到
     `<root>/.toxlib-update/backup/<stamp>/` → 原子覆写/删除源码集 → 仅依赖声明变化时
     增量 `uv pip install` → 写回 `installer.json` / `update-state.json`（状态写失败会恢复
     installer.json 原字节并回滚文件）→ 标 `resolved_feedback_ids` → 保存上一版 zip 到
     `rollback/` → 清理 staging/backup 与旧兄弟 `-staging`/`-versions` → 拉起新版本；
  3. **任何失败由新版本事务代码按备份 + 清单回滚**（旧源码恢复、新增文件删除、暂存保留
     可重试；回滚不完整才报 `E_UPDATE_ROLLBACK` 并保留备份目录）；随后 helper 调用
     `finalize_update.py failure` 登记 `last_apply_error` 并拉起旧版。
- **两条 Windows 路径**：`__main__._finish_restart`（「立即更新→重启」）与
  `__main__._handle_staged_on_startup`（普通启动发现 staged）都只负责起 helper 并让当前
  进程退出；不直接调 `apply_staged`。启动时的 helper 派发位于 `_resolve_server`（单实例 /
  端口检查）之后，并配合 `state_home/update-helper.lock` 单实例锁（含陈旧锁回收）与
  `already_applied` 幂等退出；`_handle_staged_on_startup` 遇 `E_UPDATE_HELPER_BUSY` 直接
  退出当前进程等待在途 helper 完成，不再重复派发。启动时若 `last_apply_error` 与当前
  staged 版本/路径一致，则不自动重试（防失败-重启循环），保留旧版启动，错误经
  `/api/update/state` 的 `last_apply_error` + `update_log` 暴露，关于页显示失败原因与日志路径；
  重新准备更新时清掉 `last_apply_error` 恢复可重试。Windows CLI `toxlib update`
  （`defer_apply=False`，当前进程位于安装根内）也改为落 staged 后起外部 helper，返回
  `pending_apply`，由 helper 在本进程退出后切换。POSIX/Mac 保持进程内 `apply_staged` +
  `_spawn_restart`，启动路径同样会消费 staged。
- **路径解析不依赖重型 UI（b-1082）**：`updater.state_home_dir()` 改为纯标准库读取
  `settings.json` 的 `paths`（`TOXLIB_UI_HOME` > 显式 `paths.state_home` >
  `paths.data_root/state` > 默认 `~/.toxlib/state`，旧 `~/.toxlocal` 兼容）并复用
  `adapters.data_root` 契约，不再 import `adapters.ui.settings`（会先执行
  `adapters/ui/__init__.py` → server → 分析依赖 → matplotlib）。helper finalize 在裸
  `.python` 下也能把状态/日志写到活跃 `paths.state_home`，并显式传入 `state_home` 锁定
  子进程路径。helper 临时目录（含 `result.json`）在成功 / 失败 / 超时 / 已应用 / 启动失败
  后清理，锁文件同步释放。
- **失败观测**：finalize apply 失败时，`finalize_update.py` 把 `finalize/failed`（含
  `error_type` 与完整 `traceback`）写入活跃 `update.log`，PowerShell 再从 `result.json`
  抄录详情写日志；回滚后 failure finalizer 把 `last_apply_error` 写入活跃
  `update-state.json`。失败回滚保留 staged 可重试。
- **持久更新日志**：`<state_home>/update.log`，每行一个 JSON（JSONL），字段：
  `time`（UTC ISO8601）/ `phase` / `event` / `version` / `pid`，可选 `message` /
  `error_type` / `winerror` / `traceback` / `details`。阶段覆盖 `prepare`、`helper`、
  `swap`、`finalize`、`rollback`、`apply`、`startup`、`restart`、`failure`；单条
  message/traceback 截断（默认 16k 字符），整文件超过 2 MiB 先轮转
  `update.log.1` / `.2` 再写；日志写失败不阻断更新。原 stderr 输出保留为辅助，不再作为
  唯一观测出口。
- **版本真源**：`server._update_current_version` 优先读安装根 `core/version.py`，读不到才
  退回 `installer.json` / 运行期版本；`_write_config_version` 只在切换 + venv 重写成功后
  调用（不再出现记录 1.1.1 而安装根 1.1.0 却显示 1.1.1）。已查证据（b-1081/b-1082 报告）：
  `~/.toxlib/installer.json` mtime 2026-12-15 13:30:36、`version=1.1.1`、
  `installed_at=2026-12-14T15:43:24Z`；安装根 `install.log` / `core/version.py` /
  `pyproject.toml` 为 1.1.0；仓库 commit `9ab637a`（2026-12-15 13:11）刚把版本号 bump 到
  1.1.1，且 23 号文档标注 1.1.1 未发布。`installer.py` 首装写配置会重写 `installed_at`，
  而更新器 `_write_config_version` 只改 `version` 保留 `installed_at`，故该记录形态与更新器
  写入**相符**，但具体写入者缺少直接日志/操作记录，**无法核实**，这里不作已证事实。
- **未覆盖 / 未实测**：已安装的旧版本（如 1.1.0）体内仍是旧更新代码，无法自行获得
  helper；需一次新版安装器升级后才进入本机制。需 PowerShell 与可写 `%TEMP%`；真实用户
  实例上未实测（只在临时假安装根做集成测试）。

### 12.4 方案 A：源码就地覆写（b-1120）

Windows 与 Mac/POSIX 共用同一事务实现（`adapters/updater.py::_apply_update_in_place`）；
Windows 只是额外多一步旧薄壳布局迁移。**不再整根 rename、不保留旧版整目录、不重建 venv、
不搬运运行时/薄壳**，所有更新目录都在安装根内部：

```
<install-dir>/.toxlib-update/
  staging/<新版本>/                # 解包（prepare 只碰这里）
  staging/<新版本>.manifest.json   # 文件集清单：path/sha256/size
  backup/<UTC时间戳>/              # 受影响旧文件（保留相对路径）+ manifest.json
  rollback/<上一版>.zip            # 上一版 zip 一份（手动回滚用）
  applied-manifest.json           # 上次成功应用的文件集清单
<install-dir>/toxlib.exe + _internal/ + installdir.txt  # Windows A1 薄壳：更新不动
```

- **准备**（`prepare_update`）：下载/校验后解包到 `staging/<版本>/`，校验 `core/version.py`
  与清单版本一致、生成文件集清单（`_verify_staged_manifest` 应用前再逐文件校验 sha256/size
  且文件集与清单一致）。不重建 `.venv`、不复制 `.python`/`r_portable`/`toxlib.exe`/
  `_internal`/`uv.exe`/`installdir.txt`。查找上一版 zip（数据根 `cache/` 或既有 `rollback/`）
  记入 `staged.previous_archive`。不再生成兄弟 `<install>-staging`。
- **备份**：受影响集合 = 新包文件集 ∪ 删除集（旧 `applied-manifest` 与源码根现存文件中
  新包没有的；首次迁移无 manifest 时按已知源码根与顶层文件扫描；`__pycache__`/`.pyc`/
  `.venv`/`.python`/`r_portable`/`_internal`/`toxlib*`/更新目录忽略）。每个曾存在的文件
  拷到 `backup/<stamp>/<相对路径>` 并写 `manifest.json`（`existed` / sha256 / size）。
- **覆写/删除**：每个新文件写同目录临时文件后 `os.replace` 原子落位；删除集逐个 unlink。
  覆写后校验安装根 `core/version.py` 等于目标版本，否则按失败回滚。运行时与薄壳一趟不碰。
- **增量依赖**：仅当 `pyproject.toml` 依赖声明变化（CRLF 归一比较；首次缺旧文件按已变）
  且 `\.venv` 目录存在时才 `uv pip install --python <.venv python> --index-url <TUNA|aliyun>
  -e .[analysis] pywebview==6.2.1`（cwd=安装根；`_install_dependencies`）。uv 缺失或两源
  失败 → `E_UPDATE_INSTALL` 触发文件回滚；`.venv` 可能已被 pip 部分更新（可重入，下次重试
  会按当前声明再次增量安装），日志记 `deps` 事件；venv 缺失则跳过。依赖未变一律跳过。
- **提交**：新 `applied-manifest.json` 原子写 → `installer.json` 版本 / `update-state.json`
  （`last_applied`、清 staged/预下载/失败记录、标 `resolved_feedback_ids`）；状态写失败恢复
  `installer.json` 原字节并回滚源码文件与旧 `applied-manifest.json`。
- **回滚**：按备份 manifest 把曾存在文件拷回、删除本次新增文件；备份目录保留（`rolled_back:
  true`）供排查；回滚不完整才报 `E_UPDATE_ROLLBACK` 并在文案/详情给备份路径。失败回滚后
  暂存目录保留，可直接重试。成功后才清理 `staging/`、`backup/` 与旧兄弟
  `<install>-staging` / `<install>-versions`（仅同父目录精确后缀，先删文件/目录再删空根）。
- **上一版 zip**：成功后把本次被替换版本的 zip 拷入 `rollback/`（文件名沿用原资产名，名称
  含上一版本号匹配 `_archive_matches_version`）；先清掉 `rollback/` 里更早的文件，始终只留
  一份。首个迁移版本或缓存无旧 zip → `rollback/` 留空并记 `apply/rollback_zip_missing`，
  更新照常成功（不生成回滚包）。
- **旧布局迁移（Windows）**：应用前调用 `migrate_legacy_launcher_layout`：把
  `<root>\toxlib\toxlib.exe`、`<root>\toxlib\_internal` 移到根级，重写根级
  `installdir.txt` = `<root>`，删旧指针与空旧目录，桌面 `toxlib.lnk` 目标改根级 exe；
  任一步失败逆序恢复并抛 `E_UPDATE_MIGRATE`（更新中止、旧布局保持）。
- **失败与边界**：`no-op`（无更新/无 staged/版本不符）行为与既有错误码/文案口径不变；
  `E_UPDATE_STAGED` / `E_UPDATE_VERSION_MISMATCH` 在校验期即拒、不碰安装根；`E_UPDATE_INSTALL`
  文案含「已回滚」；`E_UPDATE_ROLLBACK` 表示回滚不完整。Windows helper 失败路径与成功
  路径共用该事务；POSIX/Mac 同实现（进程内 `apply_staged`），`.app` 结构不动。
- **未核/边界**：真实 Windows 进程退避 + 真安装根的端到端只以夹具/PowerShell 集成测试
  模拟（含旧布局迁移、失败回滚、重试、`legacy` 清理）；未对用户真实实装目录或 8765 进程
  做迁移实测；断电/进程强杀造成的非原子半套源码需从 `backup/` 手工恢复（事务内失败已回滚）。

## 13. 独立卸载器 uninstaller.exe（b-1074 补充）

- **形态**：`tools/win/installer/uninstaller.py`（纯标准库 + tkinter），由
  `build-installer.py` 一并构建为 `dist/uninstaller.exe`（PyInstaller `--onefile
  --windowed`，子进程加 `CREATE_NO_WINDOW`）并内嵌进安装器；安装完成时复制到
  `<root>\uninstaller.exe`。**只放安装目录内**，不建开始菜单 / 桌面快捷方式。
- **确认页**：列出将删除的目标路径；复选框「同时删除用户数据（数据根，默认 `~/.toxlib`，
  旧 `~/.toxlocal` 兼容读取，含项目与示例）」**默认不勾选**。用户数据目录默认保留，勾选
  才进删除计划。
- **删除范围**：
  - `<root>` 下安装器创建的程序文件与产物（b-1120 A1 起含根级 `toxlib.exe` 与
    `_internal`，`toxlib` 目录仅旧布局兼容）：`.python` / `.venv` / `r_portable` /
    `_internal` / `toxlib`、源码树顶层目录（`adapters` / `core` / `plugins` / `contracts` /
    `tests` / `tools` / `docs`）与根级文件（`toxlib.exe` / `uv.exe` / `uninstaller.exe` /
    `install.log` / `installdir.txt` / `pyproject.toml` / `README.md`）；根内未知的用户文件
    不删（完整补全逐类勾选/进程结束/残留清理留后续批次）；
  - 项目级 skill **junction / symlink 链接**：仅移除链接自身，**不删共享 skill 源**；
    指向非共享源或「复制」出来的真实目录不进计划；
  - `~/.toxlib/installer.json` 与安装器创建的桌面 `toxlib.lnk`（优先按配置记录的
    `shortcut`；否则校验 .lnk 目标指向 `<root>\toxlib.exe`（A1）或旧
    `<root>\toxlib\toxlib.exe`）。
- **自删**：运行中的 `uninstaller.exe` 无法直接删除，退出时启动隐藏 PowerShell 等待本
  进程退出后删除 `uninstaller.exe`，若安装根已空则移除安装根。
- **安全与失败**：所有目标先做存在性与越界校验（`assert_within` / 拒绝驱动器根、用户
  主目录、Windows 系统目录、包含安装根的用户数据路径等受保护路径）；执行时逐项捕获
  失败，界面中文提示并提供「重试」按钮，不半删后静默崩溃。`--yes --root <root>
  [--remove-data]` 提供非交互入口（测试 / 脚本用）。

## 14. 依赖探测复用与 skill 项目扫描（b-1086）

- **探测层**：`adapters/dependency_probe.py`（纯标准库、不联网）返回结构化候选
  `{kind, path, executable, version, source, applicable, reason}`。适用性：Python 仅
  `3.12.x`、R `>=4.2`（语义版本）。单个候选解析失败/权限错误只标该条不可用，不中断扫描。
  Windows 来源：PATH、PEP 514 / PythonCore 注册表、标准安装目录、conda/miniforge、
  pyenv-win、uv/mise/asdf、toxlib 数据根；R：R-core/R64 注册表、`Program Files` /
  `LocalAppData\Programs\R`、conda、PATH。探测只读、不下载。
- **复用分支**：首装选项页打开时后台扫描，默认选中首个适用候选；`--yes` CLI 自动采用首个
  适用候选。Python 复用：只走 `uv venv --python <选中解释器> <root>\.venv` 建隔离环境并
  装依赖，跳过 PBS 下载；R 复用：drc 装进 `<数据根>\r_portable\library`，写
  `<数据根>\r_portable\bin\x64\Rscript.cmd`（设 `R_LIBS` 后 exec 真 Rscript），不改
  系统 R；已有安装根环境仍优先复用。用户可选「下载官方 Python 3.12 / R 4.6.2」或换候选；
  下载分支保留原 sha256 / MD5 校验与镜像。CLI 对应 `--python` / `--rscript` /
  `--download-python` / `--download-r`。
- **落盘**：`installer.json` 记录 `dependencies`（mode/executable/version/source、
  R 的 real/shim/library）与 `python` / `rscript` / `r_shim`、`scan_root`、
  `project_roots`；b-1192 起 `dependencies.mode = {"python": "auto"|"download"|"reuse",
  "r": ...}` 记录显式偏好，供下次 GUI 预填（区分显式下载官方与自动）。运行时
  `settings.json` 合并写入 `dependencies.python` / `dependencies.r`（路径或 `null`，
  不覆盖其它键；R 写 shim 路径；b-1192 不向 settings 写 preference/mode），`r_engine`
  优先读取 `settings.dependencies.r` 并把私有库塞进 `R_LIBS`；`ToxlibLauncher` 在
  `.venv` 缺失时回退到设置页选择 / 内置 `.python`。
- **skill 项目扫描（对齐 Mac）**：`PROJECT_MARKERS = .git / study.toxproj / .claude`，
  从扫描根（默认用户主目录，GUI 可改）广度优先最多 2 层，跳过隐藏目录与 `SCAN_SKIP_NAMES`；
  勾选项目后建 `<项目>/.claude/skills/toxlib` junction（失败回退 copytree 并提示）；探测
  `.agents/skills`、`.codex/skills`、`.gemini/skills`、`.cursor/skills`、
  `.opencode/skills`、`.continue/skills` 只读列出不建链。CLI：`--scan-root`、
  `--scan-projects [--json]`。

## 15. b-1192：验收层 / 健壮性 / 依赖扫描选择对齐

### 15.1 验收层（R 包验收失败 / 卡住根因修复）

- `_probe_r_packages(rscript, library=None, ...)`：探针超时/启动异常/非零退出一律抛
  `InstallerError("R 包探针失败…")`，保留原错误（含超时秒数与命令）与输出尾；只有探针
  成功执行后才按版本表判缺失。`detect_existing_environment` 捕获后写
  `probe_errors` 并记日志（区分探针超时/不可用与包缺失）；`step_r` 让它上抛为明确失败，
  不再伪装成「缺 5 个包 + 空 detail」。
- 探针隔离：`library` 给出时探针 R 代码执行 `.libPaths(c(lib, .libPaths()))`，并用
  `find.package(p)` 归一化路径前缀断言位于私有库；子进程 env 去掉
  `R_LIBS/R_LIBS_USER/R_LIBS_SITE`。
- 以探针可加载性为真值：`_install_drc_to_library` 不再 `is_dir()` 存在即跳过；missing
  包删除目标目录与 `library/00LOCK*` 后强装；安装 `rc==0` 后再次探针仍缺/不可加载则
  记失败并切换下一个 CRAN 镜像。`step_r` 跳过决策改与 `detect_existing_environment`
  的 `r_packages_ok` 同口径。
- `_write_r_shim`：Windows `.cmd` 先尝试 8.3 短路径消除非 ASCII，再按系统 ANSI 代码页
  （`mbcs`）写字节（不再 UTF-8）；真实 Rscript 验证中文路径 `R_LIBS`/`.libPaths()` 正确。
  非 Windows 仍写 UTF-8 sh shim。

### 15.2 卡住与其他阻塞

- 子进程：`_run_cancellable` 增加心跳回调；超时/取消终止本次启动的进程树（Windows
  `taskkill /PID <pid> /T /F`，POSIX 进程组），并尽量回收超时前已输出内容附在错误里。
  `_run_capture` / `_run` 透传 `heartbeat_interval` / `heartbeat_fn`。
- R 包安装：按 CRAN 镜像捕获 `InstallerError`（超时/启动失败）并尝试下一镜像；安装期间
  每 30s 心跳日志。
- 下载：`_download_chunked` 增加 `stall_timeout`（默认 `DOWNLOAD_STALL_TIMEOUT=120s`，
  `TOXLIB_DOWNLOAD_STALL_TIMEOUT` 覆盖；socket 读超时也压到不超过它），连续无字节增长抛
  可重试 `TimeoutError` 并切镜像；`fetch_manifest(..., cancel_event=...)` 响应取消。
- 解包/收尾：`extract_zip` 先解到同级 staging、完整成功后再逐文件落位（覆盖前备份，失败
  回滚并清理 staging/backup）；`extract_tar_gz` 失败清理半解包目录；`mklink /J` 显式 30s
  超时并可取消，超时/失败降级复制；`_create_desktop_shortcut` PowerShell 走可取消路径。
- skill 非核心失败：`run_steps` 写完 installer.json / settings.json / 卸载器后抛
  `InstallerNonFatalError`（文案明确核心已就位）；CLI `[WARN]`，GUI 单独警告状态。
- GUI：错误/完成弹窗带 `parent=app` 与「安装失败/完成，请点关闭退出」提示；`drain`
  try/except/finally 保证重调度；运行中关窗确认→置取消→等待 worker 退出（最多 30s）→
  销毁；依赖扫描不再在 start 里阻塞：未完成时登记 `pending_start` 并用 `app.after` 轮询，
  120s 超时提示；扫描为空/模块缺失明确提示并默认下载官方；探活超时与不可用原因写
  `probe_errors` 与日志。

### 15.3 依赖扫描与选择对齐（设置页 / 下载器共用契约）

- 共享契约（`adapters/dependency_probe.py`，纯标准库、不 import adapters.ui/core，安装器
  按文件路径加载）：`resolve_selection(kind, choice, candidates)`（三态 `auto` /
  `download` / `reuse:<路径>`，兼容 `reuse::<路径>`）、`dedupe_candidates`（同一 R 安装
  `bin/x64/Rscript.exe` 与 `bin/Rscript.exe` 去重）、`group_by_source`、`normalize_choice`、
  `choice_to_preference`，以及 `register_provider / get_provider / list_providers` provider
  描述注册（内置 `python` / `r`，本批不扩 R 包 / uv / 外部工具）。
- 下载器 GUI：三态单选（自动选择 / 按来源分组的适用候选 / 下载官方），不适用候选灰显并
  显示 reason；启动时只读读取 `settings.json`（尊重 `TOXLIB_SETTINGS`）与
  `installer.json` 预填当前选择；显示当前保存与「生效：复用…/下载官方依赖」；扫描为空或
  探测模块缺失时提示并默认下载官方；可重新扫描且不阻塞主线程。
- 设置页：`server.py` 返回去重后的候选、`groups`（共享分组）、`resolved`（共享选择解析）、
  `scan_error` / `module_missing`；`settings.js` 用同口径去重/分组/解析并展示生效方式与
  空候选提示；`settings.py` 校验仍只接受存在且适用的路径或 `null`（API/输出向后兼容）。
- 偏好持久化：`installer.json` 的 `dependencies.mode` 记录 `auto`/`download`/`reuse`；
  `settings.json` 仍写 `dependencies.python/r` 路径或 `null`，运行时消费不变。

## 16. b-1199：冻结态依赖探测加载修复

- **根因**：`adapters/dependency_probe.py` 不 `import` 进安装器，而是运行时从
  `_MEIPASS/dependency_probe.py` 经 `importlib.util.spec_from_file_location` 执行；PyInstaller
  静态分析看不到其中的 `import glob`，1.5.0 归档里 `dependency_probe.py` 本身在根目录但
  `glob` 未进 PYZ / base_library。`spec.loader.exec_module` 抛 `ModuleNotFoundError` 被
  `_dependency_probe()` 的 `except Exception: continue` 吞掉返回 `None`，`scan_dependencies()`
  返回 `module_missing: true` + 红字提示。
- **修复（打包侧）**：`build-installer.py` 新增 `_dependency_probe_hidden_imports`（AST 解析
  `dependency_probe.py` 全部 import，含函数内，排除 `__future__` 与 `sys.builtin_module_names`）
  与 `_dependency_probe_pyinstaller_args`，构建主安装器时追加对应 `--hidden-import`（本批为
  `glob` 及各 stdlib 依赖）；主安装器命令抽成 `_installer_pyinstaller_command` 纯函数供测试。
  `installer.py` 加载路径 / 判定口径 / `module_missing` 降级语义不变；源码运行仍从
  `adapters/dependency_probe.py` 加载。
- **回归**：`tests/tools/test_win_installer_b1199.py`（离线：hidden-import 覆盖
  dependency_probe 全部运行期 import、命令含 `--add-data dependency_probe.py;.` 与
  `--hidden-import glob`、`_MEIPASS` 假目录加载非 None）。

## 17. b-1205：选项页布局 / 旧版本检测 / 安装完成后运行

### 17.1 选项页布局（只动 `run_gui` 选项页与初始几何）

- **根因**：选项页无整页滚动；`bottom`（开始安装 / 退出）在内容控件之后才 pack，候选渲染后
  pack 空腔耗尽，`bottom` 被挤出不可见（`winfo_ismapped=0`）；叠加 DPI-unaware 下 125% 缩放
  把 900 逻辑高放大到约 1125 物理像素，1080p 屏上出屏。
- **改法**：顶部标题保持固定；`bottom`（父仍为 `options`）先 `pack(side="bottom", fill="x")`；
  中间内容挂 `options_scroll`（`Canvas + ttk.Scrollbar + options_inner Frame`），
  `box / dep_box / skill_box / advanced_button / advanced` 的父级改为 `options_inner`；
  inner `<Configure>` 更新 scrollregion、canvas `<Configure>` 同步 inner 宽度；鼠标滚轮随
  指针进入滚动区绑定、离开（`after_idle` 确认指针不在滚动区内）或切到进度页时解绑，
  事件目标属于 `proj_canvas` 时优先滚 `proj_canvas` 自身。初始几何自适应：
  `w = min(900, max(700, sw-40))`、`h = min(900, max(560, sh-100))`，
  `minsize(min(760,w), min(620,h))`；不加 `SetProcessDpiAwareness`。
- **不动**：progress 页、`run_steps` / `step_*`、依赖选择/统计/取消/关窗/日志逻辑、既有
  GUI 源码契约 token（`pending_start` / `poll_pending_start` / `ensure_dependency_scan_ready`
  早于 `resolve_gui_start_selection` / 「请点「关闭」退出」/「安装失败，请点「关闭」退出。」等）
  与 `test_start` / `test_quiet` 测试缝。

### 17.2 旧版本检测（两条途径，只读 + 后台线程）

- **途径 (a) 桌面快捷方式** `discover_existing_install_via_shortcut()`：候选 `.lnk` 优先
  `installer.json["shortcut"]`（须为 `toxlib.lnk` 且存在），否则桌面 `toxlib.lnk`；用
  PowerShell `WScript.Shell` 读 `TargetPath`（脚本头 `[Console]::OutputEncoding =
  [System.Text.Encoding]::UTF8;`，`_run_capture` 超时 20s、`CREATE_NO_WINDOW`，失败/超时/
  无桌面静默返回 None）；目标名须为 `toxlib.exe`，目标存在时按 A1 根（`<root>\toxlib.exe`）
  或旧 b-930 legacy 根（`<root>\toxlib\toxlib.exe`，`<root>` 有源码标记）推导根。
- **途径 (b) 指定目录扫描** `inspect_install_dir(path)`：纯文件级只读（不递归 walk、不运行
  目录内程序、不调用 `detect_existing_environment`）；`<root>\toxlib.exe` → `a1`；
  `<root>\toxlib\toxlib.exe` 且 `<root>` 有 `adapters\ui\server.py` + `core\version.py`
  → `legacy`；仅源码标记 → `source`；否则 None。版本读 `core/version.py` 的
  `TOOL_VERSION_NUMBER`（与 updater/launcher 同口径），读不到记「未知版本」；
  不存在/非目录/权限错安全返回 None。
- **不把 installer.json 当第三条自动发现来源**；仅当检测命中的根与 `installer.json` 的
  `install_dir` 相同时，把其 `data_dir` 作为 `config_data_dir` 附带，用于界面预填。
- **UI 联动**（`run_gui`）：安装参数框内常驻提示「如果之前已经下载过软件，请指定当时的
  安装目录来更新」；启动时后台线程查快捷方式，root 输入防抖约 400ms 后后台线程扫目录，
  事件经 `events` 队列回 Tk 主线程（同 `rescan_dependencies` 模式，不阻塞主线程）。命中
  toxlib 且用户未手改目录 → 预填 `root_var` 并显示「检测到已安装的 toxlib <版本>：<目录>；
  继续将复用已有 Python/R 依赖，仅更新程序文件」（legacy 另注将迁移到根级）；命中同根旧
  安装且用户未手改 `data_var` → 预填 `installer.json` 的 `data_dir`；用户已手改目录 → 只
  提示不覆盖；非 toxlib 非空目录 → 提示「该目录不是 toxlib 安装目录，将按全新安装处理」。
- **`start()` 确认**：目录非空且命中 toxlib 时，确认框标题为「更新已有安装」，文案含版本、
  「更新程序文件」「复用已有 Python/R 依赖」「保留数据目录，不删除其它用户文件」；非 toxlib
  非空目录保持原「目录非空」文案。真正复用依赖仍由 `run_steps` 的
  `detect_existing_environment` 完成，本批不改该语义。

### 17.3 安装完成后运行

- **`launch_installed_app(root, log=None) -> (ok, message)`**：`<root>\toxlib.exe` 存在时以
  `subprocess.Popen([exe], cwd=root, stdin/stdout/stderr=DEVNULL, close_fds=True,
  creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP)` 分离启动，短暂等待后 `poll()`
  判立即非零退出（0/None 视为已启动），不 `wait`；缺启动器 / `OSError` / 非零退出均返回
  `(False, 原因)` 不抛，日志只写提示，不改安装结果或退出码。
- **GUI**：安装参数框内新增默认勾选的「安装完成后运行 toxlib」；`done` 与 `partial`（核心已装、
  仅非核心步骤失败）在非测试缝（`TOXLIB_INSTALLER_TEST_START` / `TOXLIB_INSTALLER_TEST_AUTO_CLOSE`
  均未设）且未勾选取消时调用启动，日志写「已启动 toxlib：<exe>」或失败提示，结果弹窗附启动
  结果；`error` 绝不启动；测试缝不实际拉起 GUI。
- **`--yes --launch`**：`--launch` 默认关；`run_cli(ctx, log, *, launch=False)` 增加仅关键字
  参数 `launch`，缺省保持两参数调用兼容。`launch=True` 时成功（退出码 0）与仅非核心失败
  （`InstallerNonFatalError`，退出码 1）后启动；硬失败（`InstallerError` / 意外异常）不启动；
  测试缝下不启动；启动失败只记日志、退出码不变。`main` 将 `args.launch` 传入 `run_cli`。

### 17.4 验证与边界

- **单测**：`tests/tools/test_win_installer_b1205.py`（离线 16 条：`inspect_install_dir`
  布局/版本/未知版本/非 toxlib/不存在/权限错/legacy 防误判、快捷方式 UTF-8 PowerShell 与
  根推导/失败边界、`launch_installed_app` Popen 参数与失败路径、`--yes --launch` 成功/仅
  非核心失败/硬失败/不带 `--launch`/测试缝/启动失败不改退出码、GUI 源码契约、离屏 Tk 布局
  候选渲染/缩到 minsize/展开高级/滚动/滚轮优先与 1536x864 自适应几何、离屏检测预填目录与
  data_dir / 用户手改只提示 / 非 toxlib 非空提示 / start 更新确认文案）。
- **离屏 Tk 测试夹具（b-1208）**：7 条离屏 Tk 用例（布局 1 + 参数化自适应几何 2 + 检测/确认 4）
  各自在独立 Python/pytest 子进程执行（父进程 `subprocess.run([sys.executable, "-m", "pytest",
  <node>, ...], env={TOXLIB_B1205_TK_CHILD: "1"})`，断言返回码 0 且输出 `1 passed`），避免
  同进程多次 `Tk()` 初始化/销毁导致 Tcl 初始化间歇失败；测试体与断言未弱化。
- **回归**：既有安装器相关 pytest（含 `tests/tools/test_dependency_installer.py`、
  `test_win_installer_b1192.py`、`test_win_installer_b1192_e2e.py`、
  `test_win_installer_download_sources.py`、`test_win_installer_improvements.py`、
  `test_win_installer_fix.py`、`test_win_installer_b1199.py`、`test_dependency_probe.py`、
  `test_win_layout_a1.py`、`test_win_uninstaller.py`、`test_win_launcher_pointer.py`、
  `tests/ui/test_dependencies_settings.py`）全部通过。
- **隔离构建与截图**：以隔离源码副本 + `build-installer.py --dist <隔离临时目录>/b-1205/build-dist`
  重建 `toxlib-installer.exe`（版本仍 1.5.0），隔离环境启动并以 `capture_gui.py` 截窗核对
  顶部标题、常驻提示、默认勾选「安装完成后运行 toxlib」、右侧滚动条与底部「开始安装 / 退出」
  可见。本机 Tk 逻辑屏 2048x1152 / 窗口 900x900；1080p@125%（1536x864 逻辑）由离屏测试用
  geometry 模拟验证 `900x764`，未在真实 125% 缩放屏实测（标未核）。
- **边界**：不升版本（四处真源仍 1.5.0，留 1.5.1 发布批统一 bump）、不发布、不重建/替换已
  发布 1.5.0 资产、不碰公开仓/实装/HOME/端口；不新增依赖；不改依赖选择/统计/插件/薄壳/CLI/skill。

## 18. b-1213：Tcl/Tk 环境变量继承冲突修复与依赖/环境兜底

### 18.1 环境变量清洗口径

- **统一清洗集合**（Windows 环境键大小写不敏感，helper 按 `upper()` 过滤）：
  `TCL_LIBRARY`、`TK_LIBRARY`、`TCLPATH`、`TK_PATH`、`TCL_DATA`、`TK_DATA`、
  `_PYI_APPLICATION_HOME_DIR`、`_PYI_ARCHIVE_FILE`、`_PYI_PARENT_PROCESS_LEVEL`。
- **`installer.launch_installed_app`**：Popen 传 `env=_sanitize_child_env(os.environ)`
  （`os.environ` 副本，不改原进程）；`DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP`、
  DEVNULL、`close_fds=True`、0.3s poll、失败返回 `(False, 原因)`、不改退出码、测试缝守卫
  全部保持 b-1205 语义不变。
- **`ToxlibLauncher._child_environment(base=None)`**（纯函数）：除上列键外再剥
  `PYTHONHOME`、`PYTHONPATH`、`TOXLIB_INSTALLER_TEST_START`、
  `TOXLIB_INSTALLER_TEST_AUTO_CLOSE`；保留 `TOXLIB_NO_DIALOG`、`TOXLIB_HOME`、
  `TOXLIB_PYTHON` 等 `TOXLIB_*` 与 `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` 等 `SSL_*`；
  仍注入 `TOXLIB_LAUNCHER`；解释器查找顺序 `.venv → 设置页 python → .python` 不变。
- **重启 / 更新链**：`adapters/ui/__main__._spawn_restart` 与
  `adapters/updater.py` 的 `_launch_process`、`spawn_windows_apply_helper` spawn 均传
  清洗后 env（Tcl/Tk + `PYTHONHOME`/`PYTHONPATH` + `_PYI_*`），cwd / args / flags 不变。
- **薄壳子进程非 0 可见化**：`child.wait()` 非 0 时写 `launcher.log`（含退出码与命令行）
  并 MessageBox（含退出码与「关闭后从桌面快捷方式重新启动；仍失败请重跑安装器」），
  仍原样返回子进程退出码（经 `_exit_status`）；Popen OSError 仍走 `_fail(..., 1)`。

### 18.2 tkdialog 进程内重试（实测有效）

- **实测**（PBS 3.12.16 + 8.6.13 `_tcl_data`，`TCL_LIBRARY` 指向 8.6.13 数据）：同一进程
  首次 `Tk()` 抛 `version conflict for package "Tcl": have 8.6.15, need exactly 8.6.13`；
  清除进程 `os.environ` 的 Tcl/Tk 键后再次 `Tk()` 恢复为 `8.6.15`。探针与完整输出见
  b-1213 执行报告（临时探针文件位于数据根 `tmp/tox-workspace/b-1213/`）。
- **实现**：`adapters/platform/tkdialog.py` 的 `open_folder` / `open_files` /
  `save_file` 统一走 `_create_root(tkinter)`：首次 `Tk()` 失败且进程环境确有 Tcl/Tk 键时，
  清理 `TCL_LIBRARY` / `TK_LIBRARY` / `TCLPATH` / `TK_PATH` / `TCL_DATA` / `TK_DATA`
  后重试一次；仍失败按原 `DialogUnavailable` 文案抛出。`Tk()` 成功后的 filedialog 报错
  不触发重试；环境里无 Tcl/Tk 键时不无谓重试。未改动 `E_DIALOG_UNAVAILABLE` 文案。

### 18.3 安装器依赖自检与 webview 降级

- **step_python**：依赖自检 import 改为 `import webview, numpy, matplotlib, tkinter`
  （预检与最终自检同）；外部 Python 复用且 `plan.auto` 为真时，最终自检失败与 uv venv
  失败分支同构：清 `.venv`、下载/解包 pin 的 PBS 3.12.16、重建 `.venv`、装依赖、再自检
  一次；日志写「外部 Python 依赖自检失败（…），改用自动下载 Python」。显式 `reuse`
  （`auto` 非真）或显式 `download` 均不回退、原行为不变。
- **webview.start 异常降级**：`adapters/ui/__main__.py` 捕获 `webview.start()` 的
  非 `KeyboardInterrupt` 异常，打印失败原因与 URL 并 `webbrowser.open(url)`，正常返回 0；
  `finally` 中的 `server.shutdown()` / `server.server_close()` 逻辑不变。
  `--open-browser` 正常分支不变。

### 18.4 验证与边界

- 新增 `tests/tools/test_win_env_fallback_b1213.py`（18 条）：env 清洗、薄壳非 0/OSError、
  tkdialog 重试三入口与边界、重启/更新链 env、step_python auto 回退与显式模式不回退、
  webview 异常降级。
- 回归：`tests/tools` 全量、`tests/ui/test_dependencies_settings.py`、
  `tests/ui/test_boot_modes.py`、`tests/core/test_platform_tkdialog.py` 通过。
- 边界：不升版本（四处真源仍 1.5.1，1.5.2 留发布批）、不发布、不重建/替换 1.5.1 资产、
  不碰公开仓/线上桥/实装/HOME/端口；不新增依赖；仅本地 commit。

### 18.5 更新后清理字节码缓存与 CLI shim 刷新（b-1220）

- 原地更新（`_apply_update_in_place` 与 `finalize_applied_update` legacy_swap 分支）提交
  后清安装根源码根 `__pycache__`（跳过 `.venv` / `.python` / `r_portable` /
  `.toxlib-update`，返回 `pycache_cleared` 仅信息性），并刷新用户 CLI shim：Windows 维护
  自有 `%USERPROFILE%\.local\bin\toxlib.cmd`（带 `rem toxlib cli shim` 标记、指向
  `<安装根>\.venv\Scripts\toxlib.exe`）——缺失创建、内容不同原子刷新、非自有文件保留
  不覆盖，且幂等追加 `%USERPROFILE%\.local\bin` 到 HKCU Path（不覆盖已有值、失败只
  warning）；`.venv\Scripts\toxlib.exe` 不存在时跳过。
- `_copy_file_atomic` 由 `copystat` 改为 `copymode`：保留可执行位，不把发布 tar 的固定
  mtime（946684800）复制到安装根（防御纵深：旧 pyc 不再命中同字节数新文件）。
- 启动自愈 `repair_install_on_startup()`：无 `installer.json` / 开发态（运行根 ≠ 安装根）
  跳过；只清安装根 `__pycache__` + 刷新自有 CLI shim；失败不阻断。UI / CLI 入口在重型
  模块 import 之前调用（覆盖 Mac 1.5.x→1.6.0 旧进程执行首跳场景；Windows helper 跑新
  暂存代码则直接受益于原地更新路径）。
- 测试：`tests/updater/test_cli_shim_pycache_b1220.py`（固定 mtime tar 复现、`.venv` /
  `r_portable` 缓存保留、POSIX shim 五种状态、Windows cmd 刷新 + 假注册表 PATH 幂等、
  启动自愈生效与开发态跳过、legacy_swap 分支清 pycache）。不升版本（仍 1.5.2），
  安装器未改，未打包 / 发布。

## 变更日志

- **2026-12-21 · v1.22（b-1218）**：发布号 1.5.1 → 1.5.2 同步（`INSTALLER_VERSION` 与四处
  真源）；本批将 b-1213（Tcl/Tk 环境变量继承冲突修复与依赖 / 环境兜底）与 b-1216（skill
  自动同步、Windows CLI 环境注册与 `--skill-only`）随 1.5.2 发布；新增 1.5.2 升级矩阵；
  安装器随 1.5.2 重建并核验 PE FileVersion/ProductVersion 与 `--version` 输出由后续发布批
  执行。影响面：docs 29 头部 / 升级矩阵 / 本条目；安装器逻辑未在本批改动。
- **2026-12-20 · v1.21（b-1216）**：skill 与 Windows CLI 环境同步——新增 `--skill-only`
  （对齐 Mac 语义：只刷新本地 `<安装根>\tools\mac\skill\toxlib` 到共享源并按
  `--project` / `--create-claude` 建项目链接，不下载、不写 `installer.json`、不碰 venv；与
  `--no-skill` 互斥）；`step_cli` 在 `%USERPROFILE%\.local\bin` 创建 `toxlib.cmd`
  （`@"<安装根>\.venv\Scripts\toxlib.exe" %*`）并把该目录幂等追加到 HKCU Path（保留已
  有值、失败只 warning）；卸载器只移除带标记 / 指向本安装根的 `toxlib.cmd`；
  `write_installer_config` 增加 `skill_version` / `skill_hash`（取随包 manifest 与源目录
  指纹）；新增 `tools/sync_skill_manifest.py` 与 `skill-manifest.json`；更新器与启动同步
  详见 docs 23 v1.32。为什么：Windows 缺 CLI 到 PATH 的注册与手工补 skill 入口，且
  install 配置无 skill 指纹无法判过期。影响面：`tools/win/installer/{installer,uninstaller}.py`、
  新增测试、skill 文档；版本号仍 1.5.1（未发布）。

- **2026-12-20 · v1.20（b-1213）**：Tcl/Tk 环境继承冲突修复与兜底——
  `installer.launch_installed_app`、`ToxlibLauncher._child_environment`（纯函数）、
  `_spawn_restart`、`updater._launch_process` / helper spawn 统一剥离 Tcl/Tk 键与
  `_PYI_*`（launcher/重启链另清 `PYTHONHOME`/`PYTHONPATH`、launcher 清测试缝变量）；
  薄壳 `child.wait()` 非 0 写 `launcher.log` + MessageBox 并返回原退出码；tkdialog
  `Tk()` 失败后清 Tcl/Tk env 重试一次（PBS 3.12.16 实测有效）；step_python 自检加
  `tkinter`、auto 复用自检失败自动回退下载 PBS；`webview.start()` 非中断异常降级打印
  URL + 打开浏览器；新增 `tests/tools/test_win_env_fallback_b1213.py`；版本号仍 1.5.1。
- **2026-12-20 · v1.19（b-1210）**：发布号 1.5.0 → 1.5.1 同步（`INSTALLER_VERSION` 与四处
  真源）；本批含 b-1205 下载器三项修复（选项页固定顶底 + 中间滚动 + 自适应几何 / 旧版本检测
  两途径 + 常驻提示与预填 / 安装完成后运行 GUI 默认勾选与 `--yes --launch`）、b-1199 冻结态
  `dependency_probe` 缺 `glob` 修复（打包侧 AST 自动 `--hidden-import`）随 1.5.1 发布，
  b-1203 标签页头部与 b-1201 README 重写同版；新增 1.5.1 升级矩阵；安装器随 1.5.1 重建并
  核验 PE FileVersion/ProductVersion=1.5.1 与 `--version` 输出由后续发布批（b-1211）执行。
- **2026-12-20 · v1.18（b-1208）**：仅测试夹具稳定化——`tests/tools/test_win_installer_b1205.py`
  的 7 条离屏 Tk 用例改为每条在独立 Python/pytest 子进程运行（父进程不创建 Tk 根，
  `TOXLIB_B1205_TK_CHILD=1` 防递归），消除同进程反复 `Tk()`/`destroy` 导致的间歇
  `_tkinter.TclError: tcl_findLibrary / init.tcl`；断言与覆盖不变，`installer.py`、既有契约、
  版本号（四处真源仍 1.5.0）未改。
- **2026-12-20 · v1.17（b-1205）**：首装下载器三项修复——选项页改为固定 header + 先 pack
  底部操作区 + 中间 Canvas/Scrollbar 可滚动（滚轮 + `proj_canvas` 优先）并按屏幕逻辑尺寸
  自适应初始几何；新增旧版本检测两途径（桌面快捷方式 `discover_existing_install_via_shortcut`
  + 指定目录 `inspect_install_dir`，后台线程不阻塞，常驻提示 / 命中预填目录与版本提示 /
  同根 `data_dir` 预填 / 用户手改只提示 / non-toxlib 全新安装提示 / `start()` 更新确认文案）；
  新增安装完成后运行 `launch_installed_app`、GUI 默认勾选复选框（done/partial 启动、error
  不启动、测试缝不启动）与 `--yes --launch`（核心完成即启动、硬失败不启动、默认关）；
  新增 `tests/tools/test_win_installer_b1205.py` 与隔离构建截图核对；发布号仍 1.5.0。
- **2026-12-20 · v1.16（b-1199）**：修复首装下载器冻结态加载 `dependency_probe.py` 失败——
  打包侧按 `dependency_probe.py` 的 import 自动生成 PyInstaller `--hidden-import`（补 `glob`），
  命令组装抽成 `_installer_pyinstaller_command`；新增离线回归
  `tests/tools/test_win_installer_b1199.py`；发布号仍 1.5.0，未重打发布资产。
- **2026-12-20 · v1.15（b-1192）**：验收层（探针异常不吞 / 探针私有库隔离 / 损坏包目录与
  `00LOCK*` 强制重装 / 安装后须可加载 / 中文路径 ANSI shim）、健壮性（R 安装超时切镜像 +
  杀进程树 + 心跳、下载停滞超时与 manifest 取消、zip staging 回滚、tar 清理、mklink 超时
  取消、skill 非核心失败区分、GUI 弹窗/drain/关窗取消/非阻塞扫描）、依赖扫描选择对齐
  （dependency_probe 共享纯函数与 provider 接口、三态选择、预填、去重分组、偏好持久化、
  设置页共用）；新增/更新测试与隔离 `--yes` 端到端；发布号仍 1.5.0。
- **2026-12-21 · v1.23（b-1220）**：更新后清安装根 `__pycache__`（`_clear_install_pycache`）、
  `_copy_file_atomic` 改 `copymode`、新增 `_refresh_cli_shim`（Windows 自有 `toxlib.cmd`
  创建/刷新 + 幂等 HKCU Path，POSIX 软链）与启动自愈 `repair_install_on_startup()`（UI/CLI
  入口重型 import 前调用）；新增 `tests/updater/test_cli_shim_pycache_b1220.py`。为什么：
  发布 tar 固定 mtime 会让同字节数改动命中旧 pyc，且 `toxlib.cmd` 只在安装器维护。影响面：
  仅更新器与启动入口（不改 tools/、不升版本、不打包 / 发布）。
- **2026-12-19 · v1.14（b-1187）**：发布号维持 1.5.0；新增插件 `live-follow` / `ui-inspector`
  与 Windows 窗口截图实现（PowerShell System.Drawing + user32 PrintWindow/DWM，DPI-aware），安装
  器 / 下载器逻辑未改；发布准备仍暂缓。影响面：docs 29。



- 2026-12-19（b-1185）：发布号 1.4.4 → 1.5.0 同步（`INSTALLER_VERSION` 与四处真源），
  下载器逻辑未改；本批为只读实时跟随 + 任务进度（y 涨），补 1.5.0 升级矩阵；发布准备
  （staging / 安装器重建 / 双跑核验）按用户要求暂缓，由后续发布批执行。

- 2026-12-19（b-1181）：发布号 1.4.3 → 1.4.4 同步（`INSTALLER_VERSION` 与四处真源），
  下载器逻辑未改；补充 1.4.4 升级矩阵；随 1.4.4 重建 Windows 安装器并核验 PE
  FileVersion/ProductVersion=1.4.4 与 `--version` 输出。
- 2026-12-19（b-1177）：发布号 1.4.2 → 1.4.3 同步（`INSTALLER_VERSION` 与四处真源），
  下载器逻辑未改；新增 1.3.0 旧 swap helper 兼容说明（legacy_swap_accepted 分支），陈旧
  `last_apply_error` 过滤与启动悬挂状态清理口径更新；docs29 进打包/公开快照白名单；随 1.4.3
  重建 Windows 安装器并核验版本输出。
- 2026-12-19（b-1172）：发布号 1.4.1 → 1.4.2 同步（`INSTALLER_VERSION` 与四处真源），
  下载器逻辑未改；随 1.4.2 重建 Windows 安装器并核验版本输出。
- 2026-12-19（b-1168）：修复 1.4.0 首装 404 根因——PBS 改 pin 版本化 tag `20261215`
  与三源回退（NJU 版本目录 → USTC 版本目录 → 官方 GitHub Releases，`%2B` 编码，`TOXLIB_PBS_URL`
  首位优先），移除 Windows 侧 `LatestRelease/`；新增 `--proxy` / GUI「网络代理（可选）」、
  凭据脱敏、localhost 直连、uv/Rscript 子进程 env 注入；日志与 GUI 展示全部候选 URL 与缓存
  路径（复制 / 浏览器打开），新增 `--python-archive` / `TOXLIB_PBS_FILE` 本地包（大小 + sha256
  校验后使用）；失败文案逐 URL 列出原因与补救指引；版本号与四处真源同步 1.4.1。Mac Swift
  同款版本化 URL / aarch64 官方 sha256 / 1.4.1 同步。
- 2026-12-18（b-1120）：新增 §12.4 方案 A 源码就地覆写（更新目录收进安装根
  `.toxlib-update/{staging,backup,rollback}` + `applied-manifest.json`；备份/原子覆写/
  删除源码集/失败回滚/仅依赖声明变化增量 `uv pip install`/保留上一版 zip/清理旧兄弟
  目录/`E_UPDATE_MIGRATE`）；§12 helper 改为等旧 PID 后由新版本暂存代码执行事务；§12.2
  存量迁移改 A1 根级适配；§4 薄壳步骤行改摊平落位；§13 卸载器清单/快捷方式兼容根级
  `toxlib.exe` 与 `_internal`（旧 `toxlib\` 兼容保留）；同步 23 v1.22、28 v1.3。未改版本号，
  未注册 Windows 卸载项，未在真实实装根迁移。
- 2026-12-16（b-1084 attempt-3）：修复 b-1093 审核的 Windows GUI 控件回调 omission——抽出
  `resolve_gui_skill_source_for_data_root` / `resolve_gui_start_selection` 纯决策函数，GUI
  数据根变更 trace 与「开始安装」回调改走同一解析（数据根变更后 skill 源跟随、显式自定义
  保留、依赖选择解析、扫描根、legacy 提示），并补 `tests/ui/test_data_root.py` 逻辑测试；
  按 b-1093 复审同步更新 Mac 共享源显式标记契约测试（见 23 v1.20）。GUI 未真实启动端到端，
  仅逻辑级覆盖。版本号未改。
- 2026-12-16（b-1086 attempt-2）：修复 b-1091 审核项——`_registry_python_entries` 改按
  真实 PEP 514 布局读 `Software\Python\<Company>\<Tag>\InstallPath` 子键（默认值 =
  安装目录、`ExecutablePath` 在子键 values；缺失时 `<InstallPath>\python.exe`），旧平铺
  布局（tag 默认值 / tag 键 `InstallPath` / `ExecutablePath`）继续兼容，测试改用真实布局
  假 winreg 树并补旧布局回归；`probit_r.py` 正式 R 拟合调用补 `env=_r_env()` 透传私有库
  `R_LIBS`（全仓 R 外部调用点核查一致）；Windows GUI 依赖扫描与点击「开始安装」竞态修复
  （`resolve_gui_dependency_choice` + 等待扫描完成并渲染）；设置页依赖页补 node/DOM stub
  行为测试。Mac Swift 实机、真实下载/安装/外部 R·Python 端到端仍未核。版本号未改。
- 2026-12-16（b-1084 attempt-2）：修复 b-1089 审核项——安装器写默认 `paths.data_root`
  后旧 `~/.toxlocal` 仍兼容读取（新 `state` 缺省/空且旧根存在），`data_root` 指向旧根时
  按旧根布局解析（状态在根目录）、不再误解释为 `~/.toxlocal/state`；安装日志追加
  `legacy_data_notice` 兼容提示；显式 `state_home`/`cache_home` 下 `r_portable` 派生与
  `r_engine` 候选顺序优先 `<state_home>/r_portable`，不被安装器写入的默认数据根压过；
  补升级/重装与旧数据场景回归测试。Mac 共享源跟随与标记见 23 v1.18。
- 2026-12-16（b-1086）：新增 §14——依赖探测模块 `adapters/dependency_probe.py` 与首装器
  内嵌；Python 仅 3.12.x / R >=4.2 适用性判定；默认复用适用候选（隔离 `.venv` / 私有 R 库
  + `R_LIBS` shim），可改选下载官方依赖；选择合并写入 installer.json 与 settings.json；
  Windows GUI/CLI 补齐项目级 skill 扫描/勾选建链与其它 agent 技能目录只读列出（对齐 Mac）；
  设置页服务端新增 `/api/settings/dependencies` 与 `/api/settings/dependencies/scan`。
- 2026-12-16（b-1082）：§12.3 补 helper 生产路径修正——finalize 解释器改为优先
  `.venv\Scripts\python.exe` 再退裸 `.python\python.exe`，`state_home`/日志路径纯标准库
  解析（不 import `adapters.ui`）；失败 traceback 写活跃 `update.log` 与活跃
  `last_apply_error`；helper 临时目录与 `update-helper.lock` 清理、单实例锁/幂等、日志
  默认 2 MiB 上限轮转（保留 `.1`/`.2`）与单条 message/traceback 截断、启动 helper 派发
  后移到端口检查之后、Windows CLI `toxlib update` 也走外部 helper；修正 1.1.1/1.1.0
  记录调查为「无法核实」并写明已查路径。
- 2026-12-16（b-1084）：统一默认数据根为 `~/.toxlib`——`--data-dir`/`installer.json`
  默认值更新，选项页新增「数据目录」（浏览/恢复默认，校验绝对路径），`--skill-source-dir`
  默认跟随数据根；安装后把 `paths.data_root` 合并写入
  `%APPDATA%\toxlib\settings.json`（保留其它键与显式 `state_home`/`cache_home`）；
  新增共享路径契约 `adapters/data_root.py`，旧 `~/.toxlocal` 兼容读取不删除；卸载器默认
  数据根同步。设置页显示生效数据根/派生路径并支持 copy 迁移（依赖目录 `r_portable` /
  skill 共享源不搬移）。版本号未改。
- 2026-12-16（b-1081）：新增 §12.3——Windows 软件内更新改由安装目录外 PowerShell helper
  在旧进程退出后切换/回滚/拉起，持久更新日志 `<state_home>/update.log`（JSONL 含阶段/版本/
  错误类型/堆栈），普通启动也消费 staged（失败记录 `last_apply_error` 防循环并在状态/关于页
  可见），版本显示以安装根 `core/version.py` 真源为准且 `installer.json`/`update-state` 仅在
  成功后写入；POSIX/Mac 路径保持进程内 apply_staged。
- 2026-12-15（b-1077）：发布号 1.2.3 同步——1.2.3 收 b-1074 的下载器五项改进 + 两项补充
  （§3.1 / §4.1 / §13）与 b-1075 的 HTTPS 连接构造参数透传修复；`INSTALLER_VERSION` 与其余
  四处版本真源同步为 1.2.3。功能口径、已知限制口径不变（§4.1 / §11 所述「版本号仍 1.2.2」
  为 b-1074 当时记述，保留不改）。
- 2026-12-15（b-1074）：落地五项下载器改进 + 两项补充。①PBS pin 官方 sha256、R 安装器
  pin CRAN 官方 MD5（CRAN 未公开 sha256，待补）、缓存校验失败删除重下、uv wheel 按
  simple 索引 sha256 校验；②下载统一错误分类 / 0.5→1→2→4s 退避 / Retry-After /
  connect 20s + read 120s 超时、备用镜像快速切换；③文件占用有界退避重试；④取消可中断
  下载 / 解压 / 长命令并清理临时文件，文案与 §11 同步；⑤GUI 字节级下载进度与 `--yes`
  节流日志；⑥已有安装环境检测并复用依赖，仅更新 toxlib 包；⑦新增独立
  `uninstaller.py` / `uninstaller.exe`（只放安装根，默认保留用户数据目录，可勾选
  删除用户数据，项目级 junction 只删链接）。版本号仍 1.2.2。
- 2026-12-13（b-932）：发版 0.11.0 补 §12.2「存量安装的兼容口径」——明确 Windows 侧 0.11.0
  是首个分发版本、线上没有真实存量安装；旧单文件薄壳升级后软件内更新仍失败（onefile 引导器
  父进程持安装根 CWD），须重跑新版安装器换成 onedir 目录。本篇其余口径未改。
- 2026-12-13（b-929）：构建改 `--windowed`（GUI 子系统，不分配控制台）——b-927 实测
  `SW_HIDE` 在本机 Windows Terminal 下藏不住黑框，改成不分配才是与环境无关的解；随之补
  `_ensure_stdio()`（`AttachConsole` 接管父控制台，失败降级黑洞）、`--log-file`（默认
  `<安装根>\install.log`，进度输出不依赖 stdout）与无控制台时 `--help` 走 tkinter 窗口；
  删除 `_hide_console_window()`。六步安装逻辑、既有参数、退出码 0/1/2 均未改。
- 2026-12-13（b-930）：薄壳改 onedir。第 4 步由「拷单文件 + 根级指针」改为「拷整个
  `dist/toxlib/` 到 `<root>\toxlib\` + exe 同级指针」，并清理旧版根内 `toxlib.exe` 残留；
  安装器以 `--add-data "<dist>\toxlib;toxlib"` 内嵌目录；新增 `--shortcuts {none,desktop}`
  （默认 none，失败不让安装失败）；更新侧 `WINDOWS_ROOT_RUNTIME` 改搬 `toxlib` 目录，
  旧布局兼容复制单文件薄壳。
- 2026-12-13（b-925）：§12 追加 12.1「Windows 目录切换的锁语义」——b-924 实测取代上面
  「失败会走既有回滚」的旧判断：rename 只被 CWD 与打开的文件句柄挡住、不挡运行中的 exe；
  切换改用纯 `os.rename`（删除 copytree+rmtree 兜底）、Windows 撞锁时把 CWD 移出安装根
  重试一次并恢复，薄壳自身 CWD 也移出安装根；错误文案按「已回滚 / 旧版本未改动 /
  回滚失败+旧版路径」三分。
- 2026-12-13（b-923）：§2 / §11 补口径——图形模式启动后隐藏 `--console` 附带的控制台窗口
  （ctypes `ShowWindow(GetConsoleWindow(), SW_HIDE)`，失败降级为不藏），`--yes` 模式保留
  控制台供 stdout 重定向；取消仍为步间取消，本批未改功能。
- 2026-12-13（b-921）：补 §12「Windows 软件内更新」——平台参数与 host 检测、zip 分派与
  路径安全、venv 双布局与三编码重写、uv / Python 落位、TOXLIB_HOME 优先的安装根解析、
  根内运行时文件保留、Windows 下隐藏「重建应用」。
- 2026-12-13（b-919）：新建。记录 Windows 首装下载器 `dist/toxlib-installer.exe` 的
  tkinter / `--yes` 双入口与共用步骤、默认源与清单协议、六步安装与落位、uv 契约、
  R+drc 口径、zip 路径安全、退出码、构建（共享 ICO、内嵌 uv 与薄壳）与真机端到端验证。
