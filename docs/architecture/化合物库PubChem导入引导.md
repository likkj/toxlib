# 化合物库 PubChem 导入引导

> 用途：把 PubChem 化合物页导出成本机能导入的文件，再从「化合物库 → 导入化合物」入库。
> 截图来自 Mac（Safari）；Windows 的差别只在「保存」那一步。

## 1. 打开要导入的化合物页

地址形如 `https://pubchem.ncbi.nlm.nih.gov/compound/679`（下面是 DMSO，CID 679）：

![PubChem 化合物页](images/pubchem-dmso-page.png)

## 2. 导出成可导入的格式

### macOS（Safari）

1. 按 `Cmd + S`（或菜单「文件 → 存储为…」）。
2. 「存储为」的文件名保持 `名称 | 分子式 | CID 编号` 的样子（Safari 会自动带；转存工具改成哈希也能导入，CID 会从归档内容里取）。
3. 「格式」选 **网页归档**。
4. 点「保存」，得到一个 `.webarchive` 单文件——不需要旁边的资源目录。

![Safari 存储面板](images/pubchem-save-dialog.png)

### Windows

用浏览器的「保存网页」存成 HTML，两种命名法都能识别：

- Edge 插件导出版：`<名> ｜ <分子式> ｜ CID <cid> - PubChem (<日期 时间>)-edge插件导出的.html`
- 浏览器下划线保存版：`<名> _ <分子式> _ CID <cid> - PubChem.html`
- 旁边的 `_files/` 资源目录不需要，只交主 `.html`。

不支持的文件（其它格式、不是 PubChem 页面导出）会在导入时报「不是支持的 PubChem 导出」。

## 3. 导入

1. 左侧活动栏点「化合物库」（⚗）。
2. 点「导入化合物」。
3. 在「页面路径」填文件路径，或点「浏览…」选文件。
4. 点「导入」。同一化合物重复导入会合并到同一条（按 InChIKey / CID 判重），不会长出重复条目。

> 先在「设置 → 存储位置」选好共享库位置；没有共享库时导入会被拒。
> 导入的化合物写进共享库，才能在多个项目间复用。

## 4. 导入之后

- 列表按名称 / CAS / InChIKey 搜索。
- 中文名不来自 PubChem，导入后自己补。
