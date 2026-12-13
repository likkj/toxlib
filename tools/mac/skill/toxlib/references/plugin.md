# 插件（plugin）

插件是宿主加载的 Python 代码，装进 `<状态根>/plugins/<plugin_id>/`，启停清单是
`<状态根>/plugins/installed.json`。插件能注册**通用操作**（`action`），宿主不认识
具体工具名。**启停和安装后要重启 GUI 才生效。**

## 命令

```bash
toxlib plugin list    --json
toxlib plugin install PKG.zip --json
toxlib plugin enable  PLUGIN_ID --json
toxlib plugin disable PLUGIN_ID --json
toxlib plugin action  ACTION_ID --value '{"x":1}' --json
```

| 命令 | 说明 |
|:--|:--|
| `install` | 插件 zip 根目录必须有 `plugin.json`；同 id 已存在**拒绝覆盖**。zip 有文件数/大小上限 |
| `list` | 已安装插件 + 加载状态（`loaded` / `pending_restart` / 错误） |
| `enable` / `disable` | 只写启停清单；已加载的实现继续跑到重启 |
| `action` | `ACTION_ID` 由插件注册；宿主只负责转发 payload |

- 安装/启停后 `list` 会给出 `pending_restart: true`：让用户从 GUI 主菜单「重启」，
  或重开应用。CLI 不会替你重启。
- `plugin action` 的 payload 用 `--value JSON` 或 `--payload FILE`；未注册 id 返回
  `E_NOT_FOUND`，`error.details.registered` 列出可用 id——先读它再重试。
- 插件 manifest 的 `host_api_version` 与宿主比 **MAJOR**；MAJOR 不同不会加载。

## 边界

- 插件目录在**状态根**（`TOXLIB_UI_HOME` > 设置里的 `paths.state_home` > `~/.toxlocal`），
  不在项目里；换项目不影响已装插件。
- 不要手改 `installed.json`；启停走 `enable` / `disable`。
- `plugin` 是本机级命令，不需要 `--project`。
