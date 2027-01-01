# 设置（settings）

`settings` 是**本机设置**，与项目无关；文件路径可由 `TOXLIB_SETTINGS` 覆盖，默认在
状态根下。不需要 `--project`。

## 命令

```bash
# 单点覆盖，可重复；值能按 JSON 解析就按 JSON（数字 / 布尔），否则当字符串
toxlib settings set --set server.port=9000 --set server.open_browser=true --json

# 按节合并（内联 JSON 或文件）
toxlib settings set --value '{"paths":{"backup_keep":30},"migrate":true}' --json
toxlib settings set --payload settings.json --json
```

- `--set SECTION.KEY=VALUE` 与 `--value` / `--payload` 可以组合；`--set` 逐点后应用。
- 只写你**明确提交**的键；默认值不落盘。

## 可写节

| 节 | 常用键 | 约束 |
|:--|:--|:--|
| `general` | `reopen_last_project`(bool)、`default_project`(路径)、`design_undo_limit`(1–10) | |
| `paths` | `shared_library`、`state_home`、`cache_home`、`backup_keep`(1–200)、`migrate_on_change`(bool) | 路径会归一化 |
| `server` | `port`(1–65535)、`open_browser`(bool) | 改端口后下次启动生效 |
| `acute` | `not_applicable_rules`(判据编号数组) | |
| `keybindings` | `{命令: 快捷键}`；空串表示解绑 | |
| `registry_choices` | `{注册表: {key: source_id}}` | 多实现时选哪个 |

## 路径迁移

改 `paths.shared_library` / `state_home` / `cache_home` 时加 `"migrate": true`：

- 执行 **copy** 迁移，**旧目录保留**（不是 move）；
- 只迁**变了的**目录；
- `--dry-run` 时不迁移、不落盘（`migrate` 被忽略），只返回合并后的结果。

## 更新与重建应用

```bash
toxlib update --check-only --json   # 只查版，不动任何文件
toxlib update --json                # 有新版就更新（安装根内备份 → 就地覆写源码 → 仅依赖变化时增量装依赖）
toxlib update --source URL --json   # 指定发布源（默认读 ~/.toxlib/installer.json）
```

- `update` 与 GUI 设置 → 关于的「检查更新 / 立即更新」共用同一套实现
  （`updater.rebuild_app()` 负责重建薄壳 app）。
- **更新会自动刷新 skill**：更新提交后把 `<安装根>/tools/mac/skill/toxlib` 同步到共享源
  （默认 `~/.toxlib/skill-source/toxlib`，按 `installer.json` 的 `skill_source_dir` /
  `skill_source_explicit` / `data_dir` 解析），并把 `skill_version` / `skill_hash` 写回
  `installer.json`；新版本启动时（UI 与 CLI 入口）再做一次幂等校验，一致则 no-op。
  - 刷新前旧共享源备份到 `~/.toxlib/skill-source/.backup/toxlib-<时间戳>/`（不覆盖旧备份）；
  - 共享源是软链 / junction，或存在但缺 `SKILL.md`：只 warning 跳过，不覆盖；
  - 项目级 `.claude/skills/toxlib` 是 junction / 软链时跟随共享源无需处理；是复制回退副本时，
    仅当内容指纹等于刷新前的共享源指纹才覆盖，用户手改过的副本只 warning 跳过；
  - skill 同步失败只记 warning，不影响更新成功与回滚。
  - 手工补刷（不下载、不写 `installer.json`）：Windows `toxlib-installer.exe --skill-only`
    （可加 `--project` / `--create-claude`），Mac `toxlib-installer --skill-only install`
    （同样可加 `--project`）；源取本地已装技能的 `tools/mac/skill/toxlib`。
- **GUI 正在运行时 CLI 拒绝就地更新**（`E_UPDATE_APP_RUNNING`）：先退出 app，
  或在 app 里点「立即更新」。
- 更新完成后要重启 toxlib / `Toxlib.app` 才生效；不保留旧版整目录、不重建 venv，失败
  自动回滚并在 `<install-dir>/.toxlib-update/rollback/` 留上一版 zip。
  错误码与手动恢复见 `references/troubleshooting.md` 的「怎么更新 toxlib」。
- **没有 CLI 的「重建应用」**：只能在 GUI 点（实现是 `updater.rebuild_app()`）。

### GUI：设置 → 关于

| 按钮 | 做什么 |
|:--|:--|
| 「检查更新」 | 只查版，显示当前 / 最新版本 |
| 「立即更新」 | 下载并安装；完成后重启 |
| 「重建应用」 | **只重建 `~/Applications/Toxlib.app`**，不动源码与 venv；换新图标 / 新 plist 后必须点一次，重启后生效 |
| 「选择图片…」/「恢复默认」 | 设置应用图标：选 PNG → 1:1 裁剪对话框（拖拽平移 / 滚轮或滑块缩放 1–4 倍 / 预览）→ 确认写 `<state_home>/app-icon.png` 与 `app-icon.ico`；「恢复默认」删除两文件（`POST /api/app/icon`，`reset:true`） |
| 「创建桌面快捷方式」/「更新快捷方式」（仅 Windows，无自定义图标时隐藏） | 桌面 `toxlib.lnk` 不存在时创建（`POST /api/app/icon/shortcut {create:true}`）；已有则上传图标时自动改 `IconLocation`；重置会清空指向我们的 IconLocation 并 `SHChangeNotify`；没有实际存在的 `app-icon.ico` 时拒绝更新 |

- 「重建应用」走 `POST /api/app/rebuild` → `updater.rebuild_app()`；**没有 CLI 等价子命令**。
- 自定义应用图标没有 CLI 等价子命令：`GET /api/app/icon` 查状态，`POST /api/app/icon` 上传
  （`png_base64` + Windows 必需的 `ico_pngs` 六尺寸）或 `{reset:true}` 恢复默认；Mac 保存后
  仍要点「重建应用」，此时 `server.app_rebuild` 会把 `<state_home>/app-icon.png` 作为
  `build-app.sh --icon` 传入；`state_home` 复制迁移白名单含 `app-icon.png` / `app-icon.ico`。
- 重建需要本机 `swiftc`（Xcode Command Line Tools）；缺了报 `E_APP_REBUILD`，
  先 `xcode-select --install`。失败保留旧 `.app`（临时 bundle → 原子换入，不会留半成品）。

## 本机反馈（feedback）

`feedback` 是本机级命令（不需要 `--project`），状态目录与 `settings` 同源
（`TOXLIB_UI_HOME` > `paths.state_home` > 数据根 `state/`）；反馈落在
`<state_home>/feedback/<stamp>/`。后端复用界面同一份反馈逻辑，不起 HTTP 服务。

```bash
toxlib feedback submit --description "字段难找" --screenshot shot.png --view analysis --json
toxlib feedback list --json
toxlib feedback resolve FEEDBACK-ID --json
toxlib feedback resolve FEEDBACK-ID --unresolve --json
toxlib feedback export --ids FEEDBACK-ID --out feedback.zip --json
toxlib feedback export --all --out all-feedback.zip --json
```

- `submit`：`--description` 必填（空 → `E_FEEDBACK_EMPTY`）；`--screenshot` 可重复
  （PNG / JPEG / WebP / BMP，≤ 20 MB，否则 `E_FEEDBACK_IMAGE`；文件不存在 → `E_IO` 退 2）；
  `--context` 给 JSON 对象（内联或文件），`--view` 是写入 `context.view` 的快捷写法。
- `list`：时间倒序，每条含 `id / created_at / description / screenshot_count / view /
  resolved / resolved_at`。`--limit N` 只回最近 N 条（并带 `total` 总数）；`--summary` 把
  `description` 折叠为单行短摘要（≤80 字 + `…`）；两者都不传时保持全量全文。
- `resolve`：按 id 精确标记已解决（幂等，不存在进 `missing`）；`--unresolve` 取消标记。
- `export`：`--ids`（可重复或逗号分隔）或 `--all`（互斥）；`--out` 必填（zip 路径，已存在需
  `--force`）；单条 zip 平铺 `feedback.json` + `screenshot-*`，多条每条一个 `<id>/` 子目录；
  `--dry-run` 只回 `would_write`。

## 常见坑

- `design_undo_limit=99` → `E_USAGE`（1–10）；`backup_keep=500` → `E_USAGE`（1–200）。
- `--set server.port=9000` 的 `9000` 按 JSON 解析成数字；写 `"9000"` 也能被校验转成数字。
- 设置写入是**本机全局**的，不是项目级；换项目不会带过去。
- 需要先看合并结果时用 `--dry-run`（`written:false`）；直接执行同样先校验，失败不写盘。
