"""插件目录、已安装清单、zip 导入与后端加载器（b-532 / P6a）。

目录语义（用户 2026-12-05 拍板：装卸 = 重启生效，不做热卸载）：

- 用户插件目录：``<state_home>/plugins/<plugin_id>/``（可写）；
- 包内插件目录：``<repo>/plugins/<plugin_id>/``（只读；本轮允许为空）；
- 已安装清单：``<state_home>/plugins/installed.json``，是启停的唯一真源；
- 加载只发生在**进程启动时**（``load_plugins`` 一次），所以「安装后未重启不生效」
  是自然结果；``GET /api/plugins`` 直接读磁盘，安装后立刻能看到。

zip 导入只用标准库 ``zipfile``，复用 ``paths.resolve_inside``（拒绝空 / 绝对 /
``..`` / 反斜杠）与 ``atomic.write_json_atomic``。**整目录原子性**靠「解到同目录
临时目录 → ``os.replace``」；单文件原子写不提供整目录原子性，代码里不假装有。
"""

from __future__ import annotations

import contextlib
import functools
import hashlib
import importlib.util
import io
import json
import os
import re
import secrets
import shutil
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from adapters.resource_paths import bundle_root, resource_path
from adapters.storage.dir_manifest.atomic import write_json_atomic
from adapters.storage.dir_manifest.paths import resolve_inside
from core.design import registry_sources
from core.plugins.manifest import (
    MANIFEST_FILENAME,
    ManifestError,
    PluginManifest,
    load_manifest,
    validate_manifest,
)

#: 解压炸弹上限。默认值只防「明显恶意」的包；正常插件远小于此。
MAX_FILES = 2000
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_FILE_BYTES = 10 * 1024 * 1024

STATE_FILENAME = "installed.json"


# --------------------------------------------------------------------------- #
# 异常
# --------------------------------------------------------------------------- #
class PluginError(Exception):
    """插件操作的稳定错误基类。"""


class PluginInstallError(PluginError):
    """zip 包不合法 / 解压被拒。"""


class PluginExists(PluginError):
    """同 plugin_id 已安装（本阶段显式拒绝，不静默覆盖）。"""


class PluginNotFound(PluginError):
    """清单里没有该 plugin_id。"""


class PluginUninstallDenied(PluginError):
    """包内（builtin）插件随软件分发，只能停用、不能删目录。"""


# --------------------------------------------------------------------------- #
# 位置
# --------------------------------------------------------------------------- #
def repo_root() -> Path:
    """随包静态数据根（开发态仓库根；冻结态 ``_MEIPASS``）。"""
    return bundle_root()


def user_plugins_root() -> Path:
    """用户插件目录：``<state_home>/plugins``（懒 import，避免与 adapters.ui 循环）。"""
    from adapters.ui import settings as settings_store

    return settings_store.state_home() / "plugins"


def bundled_plugins_root() -> Path:
    """包内插件目录：开发态 ``<repo>/plugins``；冻结态 ``<_MEIPASS>/plugins``。"""
    return resource_path("plugins")


def _state_path() -> Path:
    return user_plugins_root() / STATE_FILENAME


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )


# --------------------------------------------------------------------------- #
# 已安装清单
# --------------------------------------------------------------------------- #
def _read_state() -> dict[str, Any]:
    try:
        raw = json.loads(_state_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, OSError, json.JSONDecodeError):
        raw = {}
    if not isinstance(raw, dict) or not isinstance(raw.get("plugins"), dict):
        return {"version": 1, "plugins": {}}
    return raw


def _write_state(state: dict[str, Any]) -> None:
    try:
        write_json_atomic(_state_path(), state)
    except OSError:
        # 清单写不进去不该让进程起不来；失败原因由调用方尽量记录在内存。
        pass


# --------------------------------------------------------------------------- #
# 扫描：目录 + 清单 → API / 加载器共用的记录
# --------------------------------------------------------------------------- #
@functools.lru_cache(maxsize=1)
def _builtin_command_specs() -> tuple[dict[str, object], ...]:
    """宿主内置 commands.json 的命令规格（id/default/scope/title，b-1090）。

    整份传给 ``validate_manifest``：核对 contributions 的 command 引用、同 id 冲突
    以及插件命令默认快捷键与内置默认键（同 scope）的冲突。
    """
    try:
        rows = json.loads(
            resource_path("adapters", "ui", "commands.json").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    if not isinstance(rows, list):
        return ()
    specs: list[dict[str, object]] = []
    for item in rows:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        specs.append(
            {
                "id": str(item["id"]),
                "default": item.get("default"),
                "scope": str(item.get("scope") or "global"),
                "title": str(item.get("title") or item["id"]),
            }
        )
    return tuple(specs)


@functools.lru_cache(maxsize=1)
def _builtin_command_ids() -> frozenset[str]:
    """宿主内置 commands.json 的命令 id 集合（兼容旧调用）。"""
    return frozenset(str(item["id"]) for item in _builtin_command_specs())


def _dir_installed_at(directory: Path) -> str:
    """目录 mtime 的 ISO 时间；没有清单条目时给一个稳定值（不是每次 GET 都变）。"""
    try:
        moment = datetime.fromtimestamp(directory.stat().st_mtime, timezone.utc)
    except OSError:
        return _now_iso()
    return moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _iter_plugin_dirs() -> list[tuple[Path, str]]:
    """``(目录, source)``；同 id 时用户目录**去重**胜出（不决定不同插件的加载顺序）。"""
    result: list[tuple[Path, str]] = []
    for root, source in (
        (user_plugins_root(), "user"),
        (bundled_plugins_root(), "builtin"),
    ):
        if not root.is_dir():
            continue
        for child in sorted(root.iterdir(), key=lambda p: p.name):
            if child.is_dir() and not child.name.startswith("."):
                result.append((child, source))
    return result


def _plugin_fingerprint(directory: Path) -> Optional[str]:
    """插件目录身份 = 目录 inode + 所有非 ``__pycache__`` 文件的内容哈希。

    用途：区分「本进程已加载的磁盘副本」与「后来换过的副本」。inode 让「删目录后
    重装同样内容」也算变了（新目录），内容哈希让「原地覆盖文件」也算变了。
    """
    try:
        inode = directory.stat().st_ino
        digest = hashlib.sha256()
        for path in sorted(directory.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            digest.update(path.relative_to(directory).as_posix().encode("utf-8"))
            digest.update(b"\0")
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return f"{inode}:{digest.hexdigest()}"
    except OSError:
        return None


def plugin_records() -> list[dict[str, Any]]:
    """已装插件（磁盘现状 + 清单启停 + 上次加载失败原因）。不 import 任何插件。

    清单与磁盘不一致时**自愈**：目录已不存在的清单条目会被清掉（并回写），
    这样「手动删目录后同 id 重装」不会被 stale 条目挡成 ``PluginExists``。
    """
    state = _read_state()
    state_plugins = state.get("plugins") or {}
    records: list[dict[str, Any]] = []
    seen: set[str] = set()

    for directory, source in _iter_plugin_dirs():
        manifest: Optional[PluginManifest] = None
        error = ""
        try:
            manifest = load_manifest(
                directory, builtin_commands=_builtin_command_specs()
            )
        except ManifestError as exc:
            error = str(exc)
        plugin_id = manifest.plugin_id if manifest else directory.name
        if plugin_id in seen:
            continue  # 用户目录已覆盖同 id 的内置项
        seen.add(plugin_id)
        saved = state_plugins.get(plugin_id) or {}
        fingerprint = _plugin_fingerprint(directory)
        already_loaded = plugin_id in _LOADED_IDS
        # 本进程已成功加载过：磁盘副本没变就跳过；变了（原地覆盖 / 删目录后重装）
        # 只能等重启，旧实现继续生效——不能重新 import，否则同 key 会重复注册。
        pending_restart = already_loaded and (
            fingerprint != _LOADED_FINGERPRINTS.get(plugin_id) or bool(error)
        )
        record = {
            "plugin_id": plugin_id,
            "name": manifest.name if manifest else directory.name,
            "version": manifest.version if manifest else "",
            "host_api_version": manifest.host_api_version if manifest else "",
            "source": saved.get("source") or source,
            "enabled": bool(saved.get("enabled", True)),
            "installed_at": saved.get("installed_at") or _dir_installed_at(directory),
            "path": str(directory),
            "entry": dict(manifest.entry) if manifest else {},
            "provides": [
                {"registry": item.registry, "key": item.key, "replace": item.replace}
                for item in (manifest.provides if manifest else ())
            ],
            "contributions": (
                manifest.contributions.to_dict() if manifest else {}
            ),
            "loaded": already_loaded,
            "pending_restart": pending_restart,
            # manifest_error 只表示「这次 manifest 校验失败」；error 还包含上次 import
            # 的失败原因。加载器只看 manifest_error，last_error 不作为跳过条件。
            "manifest_error": error,
            "error": error or str(saved.get("last_error") or ""),
        }
        records.append(record)

    # 自愈：清单里有、磁盘上没有的条目直接清掉。目录都不在了，它只是上次安装的
    # 残留记录，不该挡住同 id 重装，也不该继续以「插件」身份出现在 API 里。
    # 注意：**不清 _LOADED_IDS**——旧实现还在本进程内存里；只把「当前副本」标成
    # 不存在（指纹 None），这样同 id 重新出现时会被判成 pending_restart。
    stale = [plugin_id for plugin_id in state_plugins if plugin_id not in seen]
    if stale:
        for plugin_id in stale:
            state_plugins.pop(plugin_id, None)
            if plugin_id in _LOADED_IDS:
                _LOADED_FINGERPRINTS[plugin_id] = None
        _write_state(state)

    # 加载顺序按 plugin_id 字典序（稳定、可复现）。**顺序不决定同 key 的胜负**：
    # 2c 起由 settings.json 的 registry_choices 裁决（core.design.registry_sources）。
    records.sort(key=lambda item: item["plugin_id"])
    return records


def plugins_by_id() -> dict[str, dict[str, Any]]:
    return {record["plugin_id"]: record for record in plugin_records()}


# --------------------------------------------------------------------------- #
# 启停（只改清单；重启生效）
# --------------------------------------------------------------------------- #
def set_enabled(plugin_id: str, enabled: bool) -> dict[str, Any]:
    """改 ``installed.json`` 的 ``enabled``；不 import、不卸载，重启后生效。"""
    state = _read_state()
    state_plugins = state.setdefault("plugins", {})
    saved = state_plugins.get(plugin_id)
    if saved is None:
        record = plugins_by_id().get(plugin_id)
        if record is None:
            raise PluginNotFound(f"未安装的插件 {plugin_id!r}")
        state = _read_state()  # plugins_by_id 可能自愈过清单，重新读
        state_plugins = state.setdefault("plugins", {})
        saved = {
            "plugin_id": plugin_id,
            "name": record["name"],
            "version": record["version"],
            "host_api_version": record["host_api_version"],
            "source": record["source"],
            "installed_at": record["installed_at"],
            "enabled": True,
            "last_error": record.get("error") or "",
        }
        state_plugins[plugin_id] = saved
    saved["enabled"] = bool(enabled)
    if enabled:
        # 启用是一次新的加载机会：清掉上次失败原因，下次 load_plugins 会重新尝试。
        saved["last_error"] = ""
    _write_state(state)
    return plugins_by_id()[plugin_id]


def is_enabled(plugin_id: str) -> bool:
    """清单里的启停态；没有条目（如包内插件首次出现）默认启用。

    只读 ``installed.json``，**不做目录哈希**——静态文件服务每个请求都会调用它，
    不能复用 :func:`plugin_records` 那种全量指纹（b-537 低影响项 ①）。
    """
    saved = (_read_state().get("plugins") or {}).get(plugin_id)
    if not isinstance(saved, dict):
        return True
    return bool(saved.get("enabled", True))


def uninstall_plugin(plugin_id: str) -> None:
    """删除用户插件目录并清掉清单条目；包内插件只能停用，抛 :class:`PluginUninstallDenied`。

    本进程已加载的实现**不卸载**（P6a 语义：没有热卸载）；删目录后 ``plugin_records``
    不再返回它，重启后自然消失。
    """
    record = plugins_by_id().get(plugin_id)
    if record is None:
        raise PluginNotFound(f"未安装的插件 {plugin_id!r}")
    root = user_plugins_root().resolve()
    directory = Path(record["path"]).resolve()
    try:
        directory.relative_to(root)
    except ValueError:
        raise PluginUninstallDenied(
            f"插件 {plugin_id!r} 随软件分发（builtin），只能停用、不能卸载"
        ) from None
    if record["source"] != "user":
        raise PluginUninstallDenied(
            f"插件 {plugin_id!r} 来源是 {record['source']}，只能停用、不能卸载"
        )
    shutil.rmtree(directory)
    state = _read_state()
    (state.get("plugins") or {}).pop(plugin_id, None)
    _write_state(state)


# --------------------------------------------------------------------------- #
# zip 导入
# --------------------------------------------------------------------------- #
def _normalize_entry(name: str) -> str:
    """zip 条目名 → POSIX 相对路径；逃逸形态一律拒绝。

    Windows 打的 zip 常用反斜杠，而 ``paths.resolve_inside`` 明确拒绝反斜杠，
    所以**先归一再交给它校验**。盘符（``C:``）在 POSIX 下不算绝对路径，
    必须显式挡掉。
    """
    if not isinstance(name, str) or not name or "\x00" in name:
        raise PluginInstallError(f"非法 zip 条目名：{name!r}")
    raw = name.replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise PluginInstallError(f"zip 条目是绝对路径：{name!r}")
    if ":" in raw:
        raise PluginInstallError(f"zip 条目名含非法字符 ':'：{name!r}")
    pure = PurePosixPath(raw)
    if pure.is_absolute():
        raise PluginInstallError(f"zip 条目是绝对路径：{name!r}")
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise PluginInstallError(f"zip 条目会逃出插件目录：{name!r}")
    # 超长名在 Windows 上是 OSError；提前按跨平台上限拒绝，免得走到写盘才炸。
    # 注意 ``..%2f`` 只是普通文件名（不会解码），不构成穿越，保持接受。
    if any(len(part) > 255 for part in parts) or len("/".join(parts)) > 1024:
        raise PluginInstallError(f"zip 条目名过长：{name[:80]!r}…")
    return "/".join(parts)


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == 0o120000


def _check_zip(
    zf: zipfile.ZipFile,
    *,
    max_files: int = MAX_FILES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    max_file_bytes: int = MAX_FILE_BYTES,
) -> list[tuple[zipfile.ZipInfo, str]]:
    """逐条校验条目名 / 符号链接 / 大小上限；返回 ``(info, 归一后相对名)``。"""
    entries: list[tuple[zipfile.ZipInfo, str]] = []
    total = 0
    for info in zf.infolist():
        if _is_symlink(info):
            raise PluginInstallError(f"zip 含符号链接条目：{info.filename!r}")
        if info.flag_bits & 0x1:
            raise PluginInstallError(f"zip 含加密条目：{info.filename!r}")
        if info.is_dir():
            continue
        rel = _normalize_entry(info.filename)
        if info.file_size > max_file_bytes:
            raise PluginInstallError(
                f"单文件超过上限（{info.file_size} > {max_file_bytes} 字节）：{rel}"
            )
        total += info.file_size
        if total > max_total_bytes:
            raise PluginInstallError(f"解压总量超过上限（{max_total_bytes} 字节）")
        entries.append((info, rel))
    if not entries:
        raise PluginInstallError("zip 是空的")
    if len(entries) > max_files:
        raise PluginInstallError(f"条目数超过上限（{max_files}）")
    names = [rel for _, rel in entries]
    if len(set(names)) != len(names):
        raise PluginInstallError("zip 含重复条目名")
    if names.count(MANIFEST_FILENAME) != 1:
        raise PluginInstallError(f"zip 根目录必须恰好有一个 {MANIFEST_FILENAME}")
    return entries


def install_zip(
    zip_path: Path | str,
    *,
    max_files: int = MAX_FILES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    max_file_bytes: int = MAX_FILE_BYTES,
) -> dict[str, Any]:
    """把插件 zip 装进用户插件目录；同 id 已存在时抛 :class:`PluginExists`。"""
    path = Path(zip_path)
    if not path.is_file():
        raise PluginInstallError(f"zip 文件不存在：{path}")
    root = user_plugins_root()
    root.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(path) as zf:
            entries = _check_zip(
                zf,
                max_files=max_files,
                max_total_bytes=max_total_bytes,
                max_file_bytes=max_file_bytes,
            )
            manifest_info = next(
                info for info, rel in entries if rel == MANIFEST_FILENAME
            )
            try:
                raw_manifest = json.loads(zf.read(manifest_info).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise PluginInstallError(
                    f"{MANIFEST_FILENAME} 不是合法 UTF-8 JSON：{exc}"
                ) from None
            try:
                manifest = validate_manifest(
                    raw_manifest, builtin_commands=_builtin_command_specs()
                )
            except ManifestError as exc:
                raise PluginInstallError(str(exc)) from None

            if manifest.plugin_id in plugins_by_id():
                raise PluginExists(
                    f"插件 {manifest.plugin_id!r} 已安装；本阶段拒绝覆盖"
                )

            target = root / manifest.plugin_id
            if target.exists():
                raise PluginExists(
                    f"插件目录已存在：{target.name}；本阶段拒绝覆盖"
                )

            temp = root / f".install-{os.getpid()}-{secrets.token_hex(4)}"
            temp.mkdir(parents=True)
            moved = False
            try:
                for info, rel in entries:
                    data = zf.read(info)
                    if len(data) > max_file_bytes:
                        raise PluginInstallError(f"单文件超过上限：{rel}")
                    destination = resolve_inside(temp, rel)
                    try:
                        destination.parent.mkdir(parents=True, exist_ok=True)
                        destination.write_bytes(data)
                    except OSError as exc:  # 超长名 / 非法字符等跨平台写盘失败
                        raise PluginInstallError(f"解压写盘失败（{rel}）：{exc}") from None
                try:
                    validate_manifest(
                        json.loads(
                            (temp / MANIFEST_FILENAME).read_text(encoding="utf-8")
                        ),
                        root=temp,
                        builtin_commands=_builtin_command_specs(),
                    )
                except (
                    ManifestError,
                    OSError,
                    UnicodeDecodeError,
                    json.JSONDecodeError,
                ) as exc:
                    raise PluginInstallError(str(exc)) from None
                os.replace(temp, target)
                moved = True
                # Windows 大小写 / 尾点碰撞时，落盘后的 plugin.json 才是事实；
                # 它的 plugin_id 必须与清单记录一致，否则拒绝并清掉。
                try:
                    on_disk = load_manifest(
                        target, builtin_commands=_builtin_command_specs()
                    )
                except ManifestError as exc:
                    raise PluginInstallError(f"落盘后复读 manifest 失败：{exc}") from None
                if on_disk.plugin_id != manifest.plugin_id:
                    raise PluginInstallError(
                        f"落盘后 plugin_id 变为 {on_disk.plugin_id!r}，"
                        f"与安装清单 {manifest.plugin_id!r} 不一致"
                    )
            except BaseException:
                shutil.rmtree(temp, ignore_errors=True)
                if moved:
                    shutil.rmtree(target, ignore_errors=True)
                raise
    except zipfile.BadZipFile as exc:
        raise PluginInstallError(f"不是合法 zip：{exc}") from None

    state = _read_state()
    state.setdefault("plugins", {})[manifest.plugin_id] = {
        "plugin_id": manifest.plugin_id,
        "name": manifest.name,
        "version": manifest.version,
        "host_api_version": manifest.host_api_version,
        "source": "user",
        "enabled": True,
        "installed_at": _now_iso(),
        "last_error": "",
    }
    _write_state(state)
    return plugins_by_id()[manifest.plugin_id]


# --------------------------------------------------------------------------- #
# 后端加载器（进程启动时一次）
# --------------------------------------------------------------------------- #
_LOADED_IDS: set[str] = set()
#: 本进程成功加载时那一个副本的指纹；目录消失后置 ``None``，再出现即 pending。
_LOADED_FINGERPRINTS: dict[str, Optional[str]] = {}


def _clear_plugin_pycache(plugin_dir: Path) -> None:
    """import 前清掉插件目录下的 ``__pycache__``。

    importlib 判断 ``.pyc`` 是否新鲜只看「源文件整数秒 mtime + 字节数」，同秒内改出
    相同大小的新版本会命中旧字节码。只清插件自己的缓存，不碰宿主 / 其它目录。
    """
    try:
        for cache in plugin_dir.rglob("__pycache__"):
            if cache.is_dir():
                shutil.rmtree(cache, ignore_errors=True)
    except OSError:
        pass


def _import_plugin(plugin_id: str, entry_file: Path, plugin_dir: Path) -> None:
    _clear_plugin_pycache(plugin_dir)
    module_name = "toxlib_plugin_" + re.sub(r"[^0-9A-Za-z_]", "_", plugin_id)
    spec = importlib.util.spec_from_file_location(module_name, entry_file)
    if spec is None or spec.loader is None:
        raise ImportError(f"无法为 {entry_file} 创建 import spec")
    directory = str(plugin_dir)
    if directory not in sys.path:
        sys.path.insert(0, directory)
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    try:
        # 插件在 import 期的 print 不许污染 CLI 的 --json 信封（11 §1）。
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(
            io.StringIO()
        ):
            spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise


def _set_error(
    state: dict[str, Any],
    plugin_id: str,
    message: str,
    *,
    source: str,
    name: str = "",
    version: str = "",
    host_api_version: str = "",
) -> None:
    saved = state.setdefault("plugins", {}).setdefault(
        plugin_id,
        {
            "plugin_id": plugin_id,
            "name": name,
            "version": version,
            "host_api_version": host_api_version,
            "enabled": True,
            "source": source,
        },
    )
    saved["last_error"] = message


#: CLI / 无头环境的**显式覆盖**：``{registry: {key: source_id}}`` 的 JSON。
#: 优先级高于 ``settings.json`` 的 ``registry_choices``（显式参数 > 设置 > 内置）。
REGISTRY_CHOICES_ENV = "TOXLIB_REGISTRY_CHOICES"


def _load_registry_choices() -> dict[str, dict[str, str]]:
    """settings.json 的 ``registry_choices``，可被环境变量整体覆盖/合并。"""
    from adapters.ui import settings as settings_store

    try:
        choices = settings_store.load_settings()["settings"].get("registry_choices")
    except Exception:  # 设置文件坏了不该让插件加载失败
        choices = None
    merged: dict[str, dict[str, str]] = {}
    if isinstance(choices, dict):
        for registry, keys in choices.items():
            if isinstance(registry, str) and isinstance(keys, dict):
                merged[registry] = {
                    str(key): str(source)
                    for key, source in keys.items()
                    if isinstance(key, str) and isinstance(source, str) and source
                }
    raw = os.environ.get(REGISTRY_CHOICES_ENV)
    if raw:
        try:
            override = json.loads(raw)
        except ValueError:
            override = None
        if isinstance(override, dict):
            for registry, keys in override.items():
                if isinstance(registry, str) and isinstance(keys, dict):
                    merged.setdefault(registry, {}).update(
                        {
                            str(key): str(source)
                            for key, source in keys.items()
                            if isinstance(key, str)
                            and isinstance(source, str)
                            and source
                        }
                    )
    return merged


def load_plugins() -> list[dict[str, Any]]:
    """加载所有启用插件；**一个插件失败不影响其它插件与进程**。

    「失败」只是一次加载的结果，不是插件的永久状态：

    - 进程内已成功加载的插件（``_LOADED_IDS``）跳过，避免重复 import 触发重复注册；
      若磁盘副本变了（原地覆盖 / 删目录后重装），``plugin_records`` 会标
      ``pending_restart``，本函数不重新 import、也不记失败——旧实现继续生效；
    - 其余启用插件**每次调用都重新尝试**（包括上次失败、刚修好文件的），成功即
      清掉 ``last_error``；manifest 修好后也会重新校验并加载；
    - 停用的插件跳过；目录已消失的清单条目由 ``plugin_records`` 自愈清掉。

    生产上在进程启动时调用（``adapters.ui.make_server`` 与 CLI ``main``）；测试可
    重复调用，用来验证「修好文件后下一次加载能恢复」。
    """
    records = plugin_records()  # 先自愈清单，再读最新状态，避免把 stale 条目写回去
    # b-1092：内置服务 provider 必须先于插件注册（插件可声明 / 顶替 design.read 等）。
    try:
        from adapters.services import ensure_builtin_services

        ensure_builtin_services()
    except Exception:  # 内置 provider 注册失败不阻断插件加载；服务不可用时会报错
        pass
    # 2c：把用户选择注入 core 的追踪模块，供各 register_* 裁决「这次注册是否生效」。
    registry_sources.set_choices(_load_registry_choices())
    state = _read_state()
    for record in records:
        plugin_id = record["plugin_id"]
        if not record["enabled"] or plugin_id in _LOADED_IDS:
            continue
        meta = {
            "source": record["source"],
            "name": record["name"],
            "version": record["version"],
            "host_api_version": record["host_api_version"],
        }
        if record.get("manifest_error"):
            _set_error(state, plugin_id, record["manifest_error"], **meta)
            continue
        backend = (record["entry"] or {}).get("backend")
        if not backend:
            _LOADED_IDS.add(plugin_id)
            _LOADED_FINGERPRINTS[plugin_id] = _plugin_fingerprint(Path(record["path"]))
            _set_error(state, plugin_id, "", **meta)
            continue
        try:
            with registry_sources.registration_source(
                source="plugin", plugin_id=plugin_id, version=record["version"]
            ):
                # b-1092 attempt-2：import 抛异常（含先 register_service 后 raise）时
                # 回滚该次已生效/登记的服务注册，失败插件不残留 provider / 候选。
                from core.design import services as service_registry

                with service_registry.registration_transaction():
                    _import_plugin(
                        plugin_id, Path(record["path"]) / backend, Path(record["path"])
                    )
        except BaseException as exc:  # 坏插件不能把进程带下去
            _set_error(state, plugin_id, f"{type(exc).__name__}: {exc}", **meta)
        else:
            _LOADED_IDS.add(plugin_id)
            _LOADED_FINGERPRINTS[plugin_id] = _plugin_fingerprint(Path(record["path"]))
            _set_error(state, plugin_id, "", **meta)
    if state.get("plugins"):
        _write_state(state)  # 没有任何插件时不落盘（不给用户造空清单）
    return plugin_records()


def loaded_plugin_ids() -> set[str]:
    return set(_LOADED_IDS)


def registration_snapshot() -> dict[str, Any]:
    """加载后给上层的「运行期注册自省 + 冲突汇总」（``GET /api/registrations``）。"""
    return registry_sources.snapshot()


__all__ = [
    "MAX_FILES",
    "MAX_TOTAL_BYTES",
    "MAX_FILE_BYTES",
    "STATE_FILENAME",
    "PluginError",
    "PluginInstallError",
    "PluginExists",
    "PluginNotFound",
    "PluginUninstallDenied",
    "repo_root",
    "user_plugins_root",
    "bundled_plugins_root",
    "plugin_records",
    "plugins_by_id",
    "set_enabled",
    "is_enabled",
    "uninstall_plugin",
    "install_zip",
    "load_plugins",
    "loaded_plugin_ids",
    "registration_snapshot",
]
