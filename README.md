# toxlib

毒理学实验设计与记录工作台：在同一套本地桌面应用里完成实验设计、96 孔板布局、记录录入、
预处理与统计分析（qPCR、急性毒性、氧化应激等检测）。

## 能做什么

- **实验设计与 96 孔板布局**：按组别前缀成组，支持行 / 列 / 蛇形等铺孔方向，板级逐位注释。
- **记录录入**：过程信息 + tidy 长表，修订只增不改，可按指标分 sheet 导出。
- **qPCR**：仪器导出解析 → 设计联表 → 计算 → 结果投影。
- **分析与计算**：BCA / SOD / GPx / CAT / MDA 五项抗氧化检测计算，急性 probit LC50 复核。
- **化合物与试剂库**：项目内 → 跨项目共享 → 内置库三级查找，支持 PubChem 导入。
- **两种入口**：图形界面（GUI）与命令行（CLI）。

## 安装

- **Windows**：下载 `toxlib-installer.exe`，按向导选择安装目录完成首装。
- **macOS**：下载 `ToxlibInstaller.app.zip`，解压后打开 `ToxlibInstaller.app` 完成首装。
- **系统要求**：Windows 11 x64；macOS arm64（Apple 芯片）。

## 从源码运行

```sh
python -m pip install -e .
python -m adapters.ui        # 启动图形界面
```

Windows 也可以双击 `start-ui.bat` 启动。

## 软件内更新

软件从 GitHub Releases 读取更新清单（`releases/latest/download/versions.json`），
启动后可按提示检查并安装新版本。

## 目录结构

| 目录 | 内容 |
|---|---|
| `core/` | 内核：设计、计算、存储与契约模型 |
| `adapters/` | 两个出口：GUI 与 CLI，以及平台适配 |
| `contracts/` | JSON Schema 契约 |
| `plugins/` | 内置插件 |
| `tools/mac/` | macOS 侧安装与启动资产 |
| `tools/win/` | Windows 侧薄壳与首装下载器 |
| `docs/` | 插件制作、PubChem 导入、网络代理与 Windows 首装下载器说明 |

## 插件与导入

- 插件制作见 `docs/插件制作指南.md`。
- 化合物库 PubChem 导入见 `docs/architecture/化合物库PubChem导入引导.md`。
- 网络代理与本地版本包见 `docs/architecture/网络代理与本地版本包说明.md`。
- Windows 首装下载器见 `docs/architecture/29_Windows首装下载器.md`。

## 许可证

本项目以 GNU General Public License v3.0（GPL-3.0）发布，全文见 `LICENSE`。
