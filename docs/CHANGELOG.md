# 更新记录

## 4.10.0
> 已发布（GitHub Releases）

### 更新弹窗摘要

- 更新与公告切至当前维护仓库
- 移除赞助入口并注明原作者官网
- 重构按钮悬浮与按压交互效果
- 修复启动按钮悬浮遮挡底色问题

### 新增

- 将启动器检查更新与公告拉取源切换至当前维护仓库（`cheney1211/whale_girl`），与原仓库及原官网更新源解耦，避免误拉上游覆盖安装包；插件市场仍保持兼容社区插件仓库（`Muzi0336/WG-plugins`）。
- 更新公告内容：保留微信 4.x 桥接与权限兼容性排查提醒，并新增独立修改版声明，明确提示当前软件为个人修改并独立维护的版本，并非原仓库官方发行版。

### 改进

- 重构 Flutter 启动器按钮与悬浮交互：将全局 `ThemeData.hoverColor` 调整为半透明柔和叠层，为顶栏「启动 / 停止」及操作按钮、通用 `LauncherButton`、`LauncherChip`、折叠侧栏快捷按钮和插件市场卡片按钮增加平滑的悬浮/焦点/按压过渡动画、细腻边框高亮与克制光晕反馈，并区分运行中「停止」态与未运行「启动」态，同时兼容明暗模式与自定义主题皮肤。
- 移除侧边栏「赞助」入口，保留「原作者官网/教程」入口并明确提示其指向原项目官网与使用教程。
- 同步调整 `scripts/announce.js`、`scripts/privacy-scan.js` 二进制源码托管白名单及 `.github/workflows/installer.yml` 历史 Release 查询仓库；将原仓库 `4.9.3` 及更早更新记录归档至 `docs/CHANGELOG-upstream.md`。

### 修复

- 修复顶栏「启动」按钮、`MarketAction` 主按钮及部分 `LauncherChip` 因继承不透明全局 `hoverColor` 导致鼠标悬浮时被灰黑色/灰白色实心方块完全覆盖的问题。

---

> 原仓库（`Banan1cee/whale_girl`）`4.9.3` 及更早版本的历史更新记录已归档至 [CHANGELOG-upstream.md](CHANGELOG-upstream.md)。
