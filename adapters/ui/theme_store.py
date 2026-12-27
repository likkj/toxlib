"""风格包（theme）发现 / 选择 / 校验 / zip 安装卸载（b-1493）。

- 内置只读：``<repo>/themes/<id>/``（冻结态 ``<_MEIPASS>/themes``）；
- 用户可写：``<state_home>/themes/<id>/``；两处与 ``plugins/`` 平行、分属两个文件夹；
- 选择持久化在 ``ui-state.json`` 的 ``theme`` / ``appearance`` 两键（与
  ``server.UI_STATE_DEFAULTS`` / ``web/shell.js DEFAULT_UI_STATE`` 同名成对），
  不走 ``settings.py`` / ``toxlib settings set``；
- 预置主题（b-1522）：随包 ``themes/<id>.zip`` 由 :func:`ensure_presets_seeded` 幂等
  seed 到用户目录，状态记 ``<state_home>/theme-presets.json``（seeded/deleted），
  source 三态 builtin / preset / user；卸载预置写 tombstone 不复活；
- 预置主题随包刷新（b-1536）：``seeded`` 每条记录源 zip 指纹 ``sha256`` 与解包目录内容
  指纹 ``content_sha256``；zip 指纹变化且目录内容仍等于上次 seed 指纹时原子重解包覆盖
  （旧 assets 随整目录替换清除）；用户改过的副本（内容指纹不符）标记 ``customized`` 并保留，
  用户自装同 id 目录也保留；未变化不重写；
- 缺包 / 无效包回退内置 ``classic`` 并在返回里记录 ``manifest_error``，不崩不白屏；
- zip 安装复用 ``adapters/plugins/manager.install_zip`` 的安全口径（文件数 / 总大小 /
  单文件 / 符号链接 / 加密 / 重复 / 绝对路径 / ``..``），并额外拒绝非主题白名单文件。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import tempfile
import threading
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from adapters.resource_paths import resource_path
from adapters.storage.dir_manifest.paths import PathEscape, resolve_inside
from core.themes.manifest import (
    MANIFEST_FILENAME,
    THEME_ENTRY_RE,
    THEME_ID_RE,
    THEME_PACKAGE_SUFFIXES,
    THEME_STATIC_TYPES,
    ThemeManifest,
    ThemeManifestError,
    is_safe_theme_rel,
    is_valid_theme_entry,
    manifest_to_dict,
    validate_manifest,
    validate_theme_package,
)

DEFAULT_THEME = "lap"
FALLBACK_THEME = "classic"
APPEARANCES = ("system", "light", "dark")
DEFAULT_APPEARANCE = "system"
THEME_URL_PREFIX = "/themes/"

#: 预置主题状态文件（b-1522）：与 ui-state.json 同级，放 state_home 根；
#: reset-ui-state 只删 ui-state.json，所以已删预置不会复活。
PRESET_STATE_FILENAME = "theme-presets.json"
_PRESET_LOCK = threading.Lock()

#: 与 adapters/plugins/manager.py 同口径的 zip 限制。
MAX_FILES = 2000
MAX_TOTAL_BYTES = 50 * 1024 * 1024
MAX_FILE_BYTES = 10 * 1024 * 1024


class ThemeError(Exception):
    """风格包操作的稳定错误基类。"""

    code = "E_THEME_INVALID"


class ThemeNotFound(ThemeError):
    code = "E_THEME_NOT_FOUND"


class ThemeInvalid(ThemeError):
    code = "E_THEME_INVALID"


class ThemeExists(ThemeError):
    code = "E_THEME_EXISTS"


class ThemeUninstallDenied(ThemeError):
    code = "E_THEME_DENIED"


# --------------------------------------------------------------------------- #
# 位置
# --------------------------------------------------------------------------- #
def user_themes_root() -> Path:
    """用户主题目录：``<state_home>/themes``（懒 import，避免与 server 循环）。"""
    from adapters.ui import settings as settings_store

    return settings_store.state_home() / "themes"


def bundled_themes_root() -> Path:
    """内置主题目录：开发态 ``<repo>/themes``；冻结态 ``<_MEIPASS>/themes``。"""
    return resource_path("themes")


def preset_state_path() -> Path:
    """预置主题状态文件：``<state_home>/theme-presets.json``。"""
    from adapters.ui import settings as settings_store

    return settings_store.state_home() / PRESET_STATE_FILENAME


def _load_preset_state() -> dict[str, Any]:
    """读 seeded/deleted 状态；缺失或坏文件视为空状态。"""
    empty: dict[str, Any] = {"seeded": {}, "deleted": []}
    try:
        raw = json.loads(preset_state_path().read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return empty
    if not isinstance(raw, dict):
        return empty
    seeded_raw = raw.get("seeded")
    seeded = (
        {key: value for key, value in seeded_raw.items() if isinstance(key, str) and isinstance(value, dict)}
        if isinstance(seeded_raw, dict)
        else {}
    )
    deleted: list[str] = []
    deleted_raw = raw.get("deleted")
    if isinstance(deleted_raw, list):
        for item in deleted_raw:
            if isinstance(item, str) and item and item not in deleted:
                deleted.append(item)
    return {"seeded": seeded, "deleted": deleted}


def _save_preset_state(state: dict[str, Any]) -> None:
    path = preset_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "seeded": state.get("seeded") if isinstance(state.get("seeded"), dict) else {},
        "deleted": list(state.get("deleted") or []),
    }
    temp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    try:
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        if temp.exists():
            try:
                temp.unlink()
            except OSError:
                pass


def preset_zips() -> list[Path]:
    """随包预置主题 zip：``themes/`` 根部的 ``*.zip``（真实 id/version 以 zip 内 theme.json 为准）。"""
    root = bundled_themes_root()
    if not root.is_dir():
        return []
    try:
        return sorted(
            path
            for path in root.iterdir()
            if path.is_file() and path.suffix.lower() == ".zip" and not path.name.startswith(".")
        )
    except OSError:
        return []


def _builtin_theme_ids() -> set[str]:
    root = bundled_themes_root()
    if not root.is_dir():
        return set()
    try:
        return {path.name for path in root.iterdir() if path.is_dir() and not path.name.startswith(".")}
    except OSError:
        return set()


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _tree_sha256(directory: Path) -> str:
    """主题目录内容指纹（相对 POSIX 路径 + 各文件 sha256）；读失败返回空串。"""
    if not directory.is_dir():
        return ""
    digest = hashlib.sha256()
    try:
        files = [
            path
            for path in directory.rglob("*")
            if path.is_file()
            and not any(part.startswith(".") for part in path.relative_to(directory).parts)
        ]
        files.sort(key=lambda p: p.relative_to(directory).as_posix())
        for path in files:
            rel = path.relative_to(directory).as_posix()
            digest.update(rel.encode("utf-8") + b"\0")
            digest.update(_file_sha256(path).encode("ascii") + b"\n")
    except OSError:
        return ""
    return digest.hexdigest()


def _replace_theme_dir(zip_path: Path, theme_id: str, target: Path) -> None:
    """原子替换已 seed 的预置目录：先完整解包校验到临时目录，再换入，失败回滚旧副本。"""
    root = target.parent
    root.mkdir(parents=True, exist_ok=True)
    temp: Optional[Path] = None
    backup: Optional[Path] = None
    try:
        _extracted_id, _manifest, temp = _extract_and_validate(zip_path, root, dir_name=theme_id)
        backup = root / f".backup-{theme_id}-{os.getpid()}-{secrets.token_hex(4)}"
        os.replace(target, backup)
        try:
            os.replace(temp, target)
            temp = None
        except BaseException:
            try:
                os.replace(backup, target)
                backup = None
            except OSError:
                pass
            raise
        record = _record_for(target, "preset")
        if not record.get("valid"):
            try:
                shutil.rmtree(target, ignore_errors=True)
                os.replace(backup, target)
                backup = None
            except OSError:
                pass
            raise ThemeInvalid(
                f"刷新预置主题 {theme_id!r} 后复读失败：{record.get('manifest_error') or '校验失败'}"
            )
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)
        if backup is not None:
            shutil.rmtree(backup, ignore_errors=True)


def _seeded_entry(version: str, zip_sha: str, target: Path) -> dict[str, Any]:
    return {
        "version": version,
        "sha256": zip_sha,
        "content_sha256": _tree_sha256(target),
    }


def _read_zip_identity(zip_path: Path) -> tuple[str, str]:
    """只读 zip 内 theme.json 取 ``(id, version)``；不落盘。"""
    with zipfile.ZipFile(zip_path) as zf:
        try:
            raw = json.loads(zf.read(MANIFEST_FILENAME).decode("utf-8"))
        except KeyError:
            raise ThemeInvalid(f"zip 缺少 {MANIFEST_FILENAME}") from None
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ThemeInvalid(f"{MANIFEST_FILENAME} 不是合法 UTF-8 JSON：{exc}") from None
    try:
        manifest = validate_manifest(raw)
    except ThemeManifestError as exc:
        raise ThemeInvalid(str(exc)) from None
    return manifest.theme_id, manifest.version


def ensure_presets_seeded() -> dict[str, Any]:
    """把随包预置 zip（``themes/<id>.zip``）幂等 seed / 刷新到用户主题目录（b-1522/b-1536）。

    跳过内置（lap/classic）、已删 tombstone（deleted）、未变化的已 seeded 副本与
    用户改过的副本（``customized`` 或内容指纹不同于上次 seed 指纹）；zip 指纹变化且
    副本仍是上次 seed 内容时原子重解包覆盖（``refreshed``）。旧版无指纹登记项视为
    未改动的旧预置副本，首次升级时迁移刷新。复用 :func:`install_zip` 全部安全校验；
    任何失败只记录不抛异常（不阻断启动）。状态写 ``<state_home>/theme-presets.json``
    （不放 ui-state.json，reset-ui-state 不会让已删预置复活）。
    """
    result: dict[str, Any] = {"seeded": [], "refreshed": [], "skipped": [], "failed": []}
    zips = preset_zips()
    if not zips:
        return result
    builtin_ids = _builtin_theme_ids()
    with _PRESET_LOCK:
        state = _load_preset_state()
        seeded: dict[str, Any] = state["seeded"]
        deleted = set(state["deleted"])
        for zip_path in zips:
            try:
                theme_id, version = _read_zip_identity(zip_path)
                zip_sha = _file_sha256(zip_path)
            except (ThemeError, zipfile.BadZipFile, OSError, ValueError) as exc:
                result["failed"].append({"zip": zip_path.name, "error": str(exc)})
                continue
            if theme_id in builtin_ids or theme_id in deleted:
                result["skipped"].append(theme_id)
                continue
            target = user_themes_root() / theme_id
            entry = seeded.get(theme_id)
            if isinstance(entry, dict) and target.is_dir():
                if entry.get("customized") is True:
                    result["skipped"].append(theme_id)
                    continue
                recorded_zip = entry.get("sha256") if isinstance(entry.get("sha256"), str) else ""
                recorded_content = (
                    entry.get("content_sha256") if isinstance(entry.get("content_sha256"), str) else ""
                )
                current_content = _tree_sha256(target)
                if not current_content:
                    result["skipped"].append(theme_id)
                    continue
                if recorded_content and current_content != recorded_content:
                    # 用户改过的预置副本：标记保留，后续 zip 更新也不再覆盖。
                    entry["customized"] = True
                    _save_preset_state(state)
                    result["skipped"].append(theme_id)
                    continue
                if recorded_zip == zip_sha:
                    if recorded_content != current_content:
                        entry["content_sha256"] = current_content
                        _save_preset_state(state)
                    result["skipped"].append(theme_id)
                    continue
                # 旧预置副本（zip 已更新，或 b-1536 前无指纹的 legacy 登记项）：刷新。
                try:
                    _replace_theme_dir(zip_path, theme_id, target)
                except (ThemeError, OSError, zipfile.BadZipFile) as exc:
                    result["failed"].append({"zip": zip_path.name, "error": str(exc)})
                    continue
                seeded[theme_id] = _seeded_entry(version, zip_sha, target)
                _save_preset_state(state)
                result["refreshed"].append(theme_id)
                continue
            if target.exists():
                # 用户自装同 id 目录：不覆盖，只登记 seeded 避免反复尝试；标记 customized
                # 以免后续 zip 更新时被当作预置旧副本覆盖。
                if theme_id not in seeded:
                    seeded[theme_id] = {
                        "version": version,
                        "customized": True,
                        "content_sha256": _tree_sha256(target),
                    }
                    _save_preset_state(state)
                    result["seeded"].append(theme_id)
                else:
                    result["skipped"].append(theme_id)
                continue
            try:
                install_zip(zip_path)
            except (ThemeError, OSError, zipfile.BadZipFile) as exc:
                result["failed"].append({"zip": zip_path.name, "error": str(exc)})
                continue
            seeded[theme_id] = _seeded_entry(version, zip_sha, target)
            _save_preset_state(state)
            result["seeded"].append(theme_id)
    return result


# --------------------------------------------------------------------------- #
# 发现与校验
# --------------------------------------------------------------------------- #
def _iter_theme_dirs() -> list[tuple[str, str, Path]]:
    """枚举主题目录：先内置后用户；同 id 用户覆盖内置（后写入覆盖前）。

    来源三态（b-1522）：builtin / preset / user —— 用户目录下 id 在
    ``theme-presets.json`` 的 ``seeded`` 中即为 ``preset``。
    """
    found: dict[str, tuple[str, str, Path]] = {}
    seeded_ids = set(_load_preset_state()["seeded"])
    for source, root in (
        ("builtin", bundled_themes_root()),
        ("user", user_themes_root()),
    ):
        if not root.is_dir():
            continue
        try:
            entries = sorted(root.iterdir(), key=lambda p: p.name)
        except OSError:
            continue
        for directory in entries:
            if not directory.is_dir():
                continue
            name = directory.name
            if name.startswith("."):
                continue
            effective = "preset" if source == "user" and name in seeded_ids else source
            found[name] = (name, effective, directory)
    return [found[key] for key in sorted(found)]


def _record_for(directory: Path, source: str) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": directory.name,
        "name": directory.name,
        "version": "",
        "source": source,
        "path": str(directory),
        "valid": False,
        "manifest_error": "",
        "description": "",
        "author": "",
        "entry": "",
        "url": "",
    }
    try:
        manifest = validate_theme_package(directory, dir_name=directory.name)
    except ThemeManifestError as exc:
        record["manifest_error"] = str(exc)
        return record
    except Exception as exc:  # noqa: BLE001 - 损坏包不能让列表/服务崩
        record["manifest_error"] = f"无法读取主题包：{type(exc).__name__}: {exc}"
        return record
    record.update(
        {
            "id": manifest.theme_id,
            "name": manifest.name,
            "version": manifest.version,
            "valid": True,
            "description": manifest.description,
            "author": manifest.author,
            "entry": manifest.entry,
            "url": theme_entry_url(manifest.theme_id, manifest.entry),
            "hostThemeApiVersion": manifest.host_theme_api_version,
        }
    )
    return record


def theme_records() -> list[dict[str, Any]]:
    """所有主题（含校验失败的记录：``valid: false`` + ``manifest_error``）。"""
    return [_record_for(directory, source) for _name, source, directory in _iter_theme_dirs()]


def _records_by_id() -> dict[str, dict[str, Any]]:
    return {record["id"]: record for record in theme_records()}


# --------------------------------------------------------------------------- #
# 当前生效主题
# --------------------------------------------------------------------------- #
def _ui_state() -> dict[str, Any]:
    from adapters.ui import server as ui_server

    state, _warnings = ui_server.ui_state()
    return state if isinstance(state, dict) else {}


def _write_ui_state(patch: dict[str, Any]) -> None:
    from adapters.ui import server as ui_server

    ui_server.ui_state_write(patch)


def theme_state() -> dict[str, Any]:
    """解析当前选中主题 + 外观；缺包 / 无效包回退 ``classic`` 并记录原因。"""
    state = _ui_state()
    raw_theme = state.get("theme")
    requested = raw_theme if isinstance(raw_theme, str) and raw_theme.strip() else DEFAULT_THEME
    raw_appearance = state.get("appearance")
    appearance = (
        raw_appearance if raw_appearance in APPEARANCES else DEFAULT_APPEARANCE
    )
    records = _records_by_id()
    manifest_error = ""
    effective = requested
    chosen = records.get(requested)
    if chosen is None:
        manifest_error = f"未找到主题 {requested!r}"
    elif not chosen.get("valid"):
        manifest_error = str(chosen.get("manifest_error") or "主题包无效")
    if manifest_error:
        effective = FALLBACK_THEME
        fallback = records.get(effective)
        if fallback is None or not fallback.get("valid"):
            effective = next(
                (rid for rid, rec in records.items() if rec.get("valid")), ""
            )
    effective_record = records.get(effective) or {}
    return {
        "theme": effective,
        "requested": requested,
        "appearance": appearance,
        "manifest_error": manifest_error,
        "entry": str(effective_record.get("entry") or ""),
        "url": str(effective_record.get("url") or ""),
    }


def theme_api() -> dict[str, Any]:
    """``GET /api/themes``：全部主题 + 当前生效 / 期望 / 外观 / 回退原因。"""
    current = theme_state()
    return {
        "themes": theme_records(),
        "current": current["theme"],
        "requested": current["requested"],
        "appearance": current["appearance"],
        "entry": current["entry"],
        "url": current["url"],
        "default": DEFAULT_THEME,
        "fallback": FALLBACK_THEME,
        "appearances": list(APPEARANCES),
        "manifest_error": current["manifest_error"],
    }


def apply_selection(payload: dict[str, Any]) -> dict[str, Any]:
    """``POST /api/themes/use`` / CLI ``theme use``：校验后原子写入 ui-state。"""
    if not isinstance(payload, dict):
        raise ThemeInvalid("payload 必须是 JSON 对象")
    patch: dict[str, Any] = {}
    if "theme" in payload and payload["theme"] is not None:
        theme_id = str(payload["theme"]).strip()
        record = _records_by_id().get(theme_id)
        if record is None:
            raise ThemeNotFound(f"未找到主题 {theme_id!r}")
        if not record.get("valid"):
            raise ThemeInvalid(
                f"主题 {theme_id!r} 无效：{record.get('manifest_error') or '校验失败'}"
            )
        patch["theme"] = theme_id
    if "appearance" in payload and payload["appearance"] is not None:
        appearance = str(payload["appearance"]).strip().lower()
        if appearance not in APPEARANCES:
            raise ThemeInvalid(
                f"外观只能是 {' / '.join(APPEARANCES)}，实际 {payload['appearance']!r}"
            )
        patch["appearance"] = appearance
    if not patch:
        raise ThemeInvalid("缺少 theme 或 appearance")
    _write_ui_state(patch)
    return theme_api()


# --------------------------------------------------------------------------- #
# 静态资源
# --------------------------------------------------------------------------- #
def theme_static_roots() -> list[Path]:
    """主题目录根（用户目录在前，同 id 用户覆盖内置）。"""
    return [user_themes_root(), bundled_themes_root()]


def fallback_entry() -> str:
    """回退主题 ``classic`` 经整包校验的 ``manifest.entry``；不可用时返回空串。

    首屏注入读不到合法 entry 时用它回退（b-1497 R2：不再静默回落写死的 theme.css）。
    """
    record = _records_by_id().get(FALLBACK_THEME) or {}
    if not record.get("valid"):
        return ""
    entry = str(record.get("entry") or "")
    return entry if is_valid_theme_entry(entry) else ""


def theme_entry_url(theme_id: str, entry: str) -> str:
    """主题入口在静态路由下的 URL：``/themes/<id>/<manifest.entry>``。"""
    return f"{THEME_URL_PREFIX}{theme_id}/{entry}"


def _valid_static_theme(theme_id: str) -> Optional[tuple[Path, ThemeManifest]]:
    """静态服务前的整包校验：与 ``theme_records`` / ``theme_state`` 同一 ``valid`` 判定。

    命中第一个存在的目录就按该目录的结果决定（用户目录覆盖内置）；manifest 合法但
    CSS / SVG / 包内容任一不合法即判无效，不端出任何文件。
    """
    for root in theme_static_roots():
        theme_dir = root / theme_id
        if not theme_dir.is_dir():
            continue
        try:
            manifest = validate_theme_package(theme_dir, dir_name=theme_id)
        except ThemeManifestError:
            return None
        except Exception:  # noqa: BLE001 - 损坏包不端出文件
            return None
        return theme_dir, manifest
    return None


def resolve_theme_static(rest: str) -> Optional[Path]:
    """把 ``/themes/<id>/<rel>`` 的 ``rest`` 解析成主题包内真实文件。

    多根 + 显式白名单（THEME_STATIC_TYPES：.css/.svg/.png/.jpg/.jpeg/.webp/.gif/.avif/
    .woff2/.woff/.ttf，不端出 .js/.mjs/.html/.py/.json/.md）+ 穿越防护；整包校验失败（manifest、CSS、SVG、
    包内容任一不合法）的主题返回 ``None``（路由 404）。
    """
    theme_id, sep, rel = rest.partition("/")
    if not sep or len(theme_id) > 64 or not THEME_ID_RE.fullmatch(theme_id):
        return None
    # b-1497 R2：与 manifest 校验同一 ASCII 安全字符集真源（无空格 / 中文 / 反斜杠 / 盘符 / ..）。
    if not is_safe_theme_rel(rel):
        return None
    if PurePosixPath(rel).suffix.lower() not in THEME_STATIC_TYPES:
        return None
    resolved = _valid_static_theme(theme_id)
    if resolved is None:
        return None
    theme_dir, _manifest = resolved
    try:
        target = resolve_inside(theme_dir, rel)
    except PathEscape:
        return None
    if target.is_file() and not target.is_symlink():
        return target
    return None


def static_content_type(path: Path) -> str:
    return (
        THEME_STATIC_TYPES.get(path.suffix.lower())
        or "application/octet-stream"
    )


# --------------------------------------------------------------------------- #
# zip 校验 / 安装 / 卸载
# --------------------------------------------------------------------------- #
def _normalize_entry(name: str) -> str:
    if not isinstance(name, str) or not name or "\x00" in name:
        raise ThemeInvalid(f"非法 zip 条目名：{name!r}")
    raw = name.replace("\\", "/")
    while raw.startswith("./"):
        raw = raw[2:]
    if raw.startswith("/") or re.match(r"^[A-Za-z]:", raw):
        raise ThemeInvalid(f"zip 条目是绝对路径：{name!r}")
    if ":" in raw:
        raise ThemeInvalid(f"zip 条目名含非法字符 ':'：{name!r}")
    pure = PurePosixPath(raw)
    if pure.is_absolute():
        raise ThemeInvalid(f"zip 条目是绝对路径：{name!r}")
    parts = [part for part in pure.parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ThemeInvalid(f"zip 条目会逃出主题目录：{name!r}")
    if any(part.startswith(".") for part in parts):
        raise ThemeInvalid(f"zip 条目含隐藏段：{name!r}")
    if any(len(part) > 255 for part in parts) or len("/".join(parts)) > 1024:
        raise ThemeInvalid(f"zip 条目名过长：{name[:80]!r}…")
    return "/".join(parts)


def _is_symlink(info: zipfile.ZipInfo) -> bool:
    mode = (info.external_attr >> 16) & 0o170000
    return mode == 0o120000


def _check_entries(
    zf: zipfile.ZipFile,
    *,
    max_files: int = MAX_FILES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
    max_file_bytes: int = MAX_FILE_BYTES,
) -> list[tuple[zipfile.ZipInfo, str]]:
    entries: list[tuple[zipfile.ZipInfo, str]] = []
    total = 0
    for info in zf.infolist():
        if _is_symlink(info):
            raise ThemeInvalid(f"zip 含符号链接条目：{info.filename!r}")
        if info.flag_bits & 0x1:
            raise ThemeInvalid(f"zip 含加密条目：{info.filename!r}")
        if info.is_dir():
            continue
        rel = _normalize_entry(info.filename)
        if info.file_size > max_file_bytes:
            raise ThemeInvalid(
                f"单文件超过上限（{info.file_size} > {max_file_bytes} 字节）：{rel}"
            )
        total += info.file_size
        if total > max_total_bytes:
            raise ThemeInvalid(f"解压总量超过上限（{max_total_bytes} 字节）")
        if rel != MANIFEST_FILENAME:
            suffix = PurePosixPath(rel).suffix.lower()
            if suffix not in THEME_PACKAGE_SUFFIXES:
                raise ThemeInvalid(f"主题包不允许该文件类型：{rel}")
        entries.append((info, rel))
    if not entries:
        raise ThemeInvalid("zip 是空的")
    if len(entries) > max_files:
        raise ThemeInvalid(f"条目数超过上限（{max_files}）")
    names = [rel for _, rel in entries]
    if len(set(names)) != len(names):
        raise ThemeInvalid("zip 含重复条目名")
    if names.count(MANIFEST_FILENAME) != 1:
        raise ThemeInvalid(f"zip 根目录必须恰好有一个 {MANIFEST_FILENAME}")
    return entries


def _extract_and_validate(zip_path: Path, target_parent: Path, *, dir_name: Optional[str]) -> tuple[str, ThemeManifest, Path]:
    """解包到 ``target_parent`` 下的临时目录并整体校验；返回 (theme_id, manifest, temp_dir)。"""
    temp = target_parent / f".install-{os.getpid()}-{secrets.token_hex(4)}"
    temp.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            entries = _check_entries(zf)
            manifest_info = next(info for info, rel in entries if rel == MANIFEST_FILENAME)
            try:
                raw = json.loads(zf.read(manifest_info).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ThemeInvalid(f"{MANIFEST_FILENAME} 不是合法 UTF-8 JSON：{exc}") from None
            try:
                manifest = validate_manifest(raw)
            except ThemeManifestError as exc:
                raise ThemeInvalid(str(exc)) from None
            theme_id = manifest.theme_id
            if dir_name is not None and theme_id != dir_name:
                raise ThemeInvalid(f"manifest id {theme_id!r} 与目录名 {dir_name!r} 不一致")
            for info, rel in entries:
                data = zf.read(info)
                if len(data) > MAX_FILE_BYTES:
                    raise ThemeInvalid(f"单文件超过上限：{rel}")
                destination = resolve_inside(temp, rel)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(data)
        try:
            validated = validate_theme_package(temp, dir_name=theme_id)
        except ThemeManifestError as exc:
            raise ThemeInvalid(str(exc)) from None
        return theme_id, validated, temp
    except zipfile.BadZipFile as exc:
        shutil.rmtree(temp, ignore_errors=True)
        raise ThemeInvalid(f"不是合法 zip：{exc}") from None
    except BaseException:
        shutil.rmtree(temp, ignore_errors=True)
        raise


def install_zip(zip_path: Path | str) -> dict[str, Any]:
    """把主题 zip 装进用户主题目录；同 id 已存在（含内置）时拒绝覆盖。"""
    path = Path(zip_path)
    if not path.is_file():
        raise ThemeInvalid(f"zip 文件不存在：{path}")
    root = user_themes_root()
    root.mkdir(parents=True, exist_ok=True)
    temp: Optional[Path] = None
    try:
        temp = root / f".install-{os.getpid()}-{secrets.token_hex(4)}"
        # 先在根目录下解包校验（避免校验前就知道 theme_id 后被路径抢占）
        theme_id, manifest, extracted = _extract_and_validate(path, root, dir_name=None)
        temp = extracted
        if theme_id in _records_by_id():
            raise ThemeExists(f"主题 {theme_id!r} 已存在（内置或用户目录）；拒绝覆盖")
        target = root / theme_id
        if target.exists():
            raise ThemeExists(f"主题目录已存在：{target.name}；拒绝覆盖")
        os.replace(temp, target)
        temp = None
        record = _record_for(target, "user")
        if not record.get("valid"):
            shutil.rmtree(target, ignore_errors=True)
            raise ThemeInvalid(
                f"落盘后复读主题失败：{record.get('manifest_error') or '校验失败'}"
            )
        return record
    finally:
        if temp is not None:
            shutil.rmtree(temp, ignore_errors=True)


def plan_install_zip(zip_path: Path | str) -> dict[str, Any]:
    """``theme install --dry-run``：完整校验 zip 与主题包并报告将安装位置，不写盘。"""
    path = Path(zip_path)
    if not path.is_file():
        raise ThemeInvalid(f"zip 文件不存在：{path}")
    temp_root = Path(tempfile.mkdtemp(prefix="toxlib-theme-dryrun-"))
    try:
        theme_id, manifest, _extracted = _extract_and_validate(path, temp_root, dir_name=None)
        target = user_themes_root() / theme_id
        if theme_id in _records_by_id():
            raise ThemeExists(f"主题 {theme_id!r} 已存在（内置或用户目录）；拒绝覆盖")
        if target.exists():
            raise ThemeExists(f"主题目录已存在：{target.name}；拒绝覆盖")
        return {
            "dry_run": True,
            "installed": False,
            "id": theme_id,
            "name": manifest.name,
            "version": manifest.version,
            "entry": manifest.entry,
            "target": str(target),
        }
    finally:
        shutil.rmtree(temp_root, ignore_errors=True)


def install_zip_bytes(data: bytes) -> dict[str, Any]:
    """HTTP 上传 zip 安装：落临时文件后复用 :func:`install_zip`。"""
    if not data:
        raise ThemeInvalid("上传内容为空")
    if len(data) > 64 * 1024 * 1024:
        raise ThemeInvalid(f"上传包超过上限（{len(data)} > 67108864 字节）")
    handle, path = tempfile.mkstemp(prefix="toxlib-theme-", suffix=".zip")
    os.close(handle)
    try:
        Path(path).write_bytes(data)
        return install_zip(path)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass


def uninstall_theme(theme_id: str) -> dict[str, Any]:
    """卸载用户 / 预置主题；内置主题拒绝。若卸载的是当前选中主题，回退默认。

    预置主题（source=preset）先写 deleted tombstone 再删目录（b-1522），确保重启后
    :func:`ensure_presets_seeded` 不会把它复活；从安装目录重新导入 zip 可恢复。
    """
    theme_id = str(theme_id or "").strip()
    reason = "内置主题随软件分发，不能卸载"
    record = _records_by_id().get(theme_id)
    if record is None:
        raise ThemeNotFound(f"未找到主题 {theme_id!r}")
    source = record.get("source")
    if source not in ("user", "preset"):
        raise ThemeUninstallDenied(reason)
    directory = Path(record["path"]).resolve()
    root = user_themes_root().resolve()
    try:
        directory.relative_to(root)
    except ValueError:
        raise ThemeUninstallDenied(reason) from None
    if source == "preset":
        with _PRESET_LOCK:
            state = _load_preset_state()
            state["seeded"].pop(theme_id, None)
            if theme_id not in state["deleted"]:
                state["deleted"].append(theme_id)
            _save_preset_state(state)
    shutil.rmtree(directory)
    state = _ui_state()
    reset = False
    if state.get("theme") == theme_id:
        _write_ui_state({"theme": DEFAULT_THEME})
        reset = True
    return {"id": theme_id, "uninstalled": True, "theme_reset": reset}


def validate_path(path: Path | str) -> dict[str, Any]:
    """``toxlib theme validate <path>``：校验主题目录或 zip（不安装）。"""
    target = Path(path)
    if target.is_dir():
        try:
            manifest = validate_theme_package(target, dir_name=target.name)
        except ThemeManifestError as exc:
            return {"path": str(target), "valid": False, "theme_id": target.name, "errors": [str(exc)]}
        except Exception as exc:  # noqa: BLE001
            return {"path": str(target), "valid": False, "theme_id": target.name, "errors": [str(exc)]}
        return {
            "path": str(target),
            "valid": True,
            "theme_id": manifest.theme_id,
            "errors": [],
            "manifest": manifest_to_dict(manifest),
        }
    if target.is_file() and zipfile.is_zipfile(target):
        temp_root = Path(tempfile.mkdtemp(prefix="toxlib-theme-validate-"))
        try:
            theme_id, manifest, temp = _extract_and_validate(target, temp_root, dir_name=None)
            return {
                "path": str(target),
                "valid": True,
                "theme_id": theme_id,
                "errors": [],
                "manifest": manifest_to_dict(manifest),
            }
        except ThemeError as exc:
            return {"path": str(target), "valid": False, "theme_id": "", "errors": [str(exc)]}
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)
    return {
        "path": str(target),
        "valid": False,
        "theme_id": "",
        "errors": [f"路径不存在或不是主题目录 / zip：{target}"],
    }


__all__ = [
    "DEFAULT_THEME",
    "FALLBACK_THEME",
    "APPEARANCES",
    "DEFAULT_APPEARANCE",
    "THEME_URL_PREFIX",
    "PRESET_STATE_FILENAME",
    "preset_state_path",
    "preset_zips",
    "ensure_presets_seeded",
    "THEME_ENTRY_RE",
    "is_valid_theme_entry",
    "ThemeError",
    "ThemeNotFound",
    "ThemeInvalid",
    "ThemeExists",
    "ThemeUninstallDenied",
    "user_themes_root",
    "bundled_themes_root",
    "theme_records",
    "theme_state",
    "theme_api",
    "apply_selection",
    "theme_static_roots",
    "fallback_entry",
    "theme_entry_url",
    "resolve_theme_static",
    "static_content_type",
    "install_zip",
    "plan_install_zip",
    "install_zip_bytes",
    "uninstall_theme",
    "validate_path",
]
