# WadeToolbox · 日常工作小工具箱

一堆**装了就能用**的 Windows 小工具，不需要会编程，不需要注册账号，不联网也不上传任何数据。
每个工具独立开发、独立发布、独立使用，放在同一个代码库里只是为了少开几个仓库。

- 仓库：<https://github.com/zdhzhongtao/WadeToolbox>
- 网页版：<https://zdhzhongtao.github.io/WadeToolbox/>

> 目标不是做「开发者工具」，而是做**办公室里每个人都会遇到的麻烦事**：
> 算钱、对表、整理文件、批量改名、导出报表、开会记东西。
> 你在嘉士伯做的那些重复劳动，能自动化的就做成一个工具丢进来。

---

## 工具清单

| 工具 | 一句话说明 | 形态 | 状态 |
| --- | --- | --- | --- |
| [上班鼓励器 WorkEncourager](src/WorkEnc/README.md) | 桌面悬浮窗，实时算出今天已经赚了多少钱，顺带记工时报表 | WPF 桌面程序 | ✅ v2.2.2 |
| [表格比对器 TableDiff](src/TableDiff/README.md) | 比两个 xlsx / csv 的差异：按键 / 按位置 / 按整行，导出 CSV 或高亮 xlsx | WPF 桌面程序 | 🚧 v0.1.1 |
| [表格拆合器 SheetSplitter](src/SheetSplitter/README.md) | 按列值拆分、多文件合并、多 sheet 合并、按行数拆分，源文件只读 | WPF 桌面程序 | 🚧 v0.1.1 |
| [财务小算盘 MoneyCalc](src/MoneyCalc/README.md) | 人民币大写、工作日计算、含税换算、日期推算、汇率换算 | WPF 桌面程序 | 🚧 v0.1.1 |
| [Markdown 阅读器 MdViewer](src/MdViewer/README.md) | 双击 .md / .epub 直接打开，20 套主题 + 公式图表 + Callouts + 标注书签 + 全文检索 + 朗读 + 多标签 + 阅读/分屏/Vditor 即时编辑 + 导出 PDF/HTML/长图，自带安装脚本 | WPF 桌面程序 | ✅ v0.6.0 |
| [网页工具箱 WadeToolbox Web](web/README.md) | 打开网页就能用的开发者小工具集（34 个：JSON / 格式互转 / 转代码 / SQL / Markdown / JWT 验签 / AES / 国密 / 正则 / Cron / 子网 / 图片 / 二维码…），支持工具接力、深链、片段库、PWA 离线，纯前端本地计算 | 静态网页（GitHub Pages） | ✅ v0.2.0 |

> 新增工具请同时在 `WadeToolbox.slnx` 里加一行、在这张表里加一行。

---

## 目录结构

```
WadeToolbox/
├── README.md                      本文件：库总览与工具清单
├── WadeToolbox.slnx               全库解决方案（VS 双击打开：01.MdViewer～05.WorkEnc 编号置顶，共 16 个 csproj + SolutionItems 置底）
├── .gitignore                     库级忽略规则（构建产物 / 本地配置 / 数据文件）
├── .github/workflows/
│   ├── ci-workenc.yml             上班鼓励器：编译 + 191 个单元测试 + 发布 exe
│   ├── ci-tablediff.yml           表格比对器：编译 + 85 个单元测试 + 发布 exe
│   ├── ci-sheetsplitter.yml       表格拆合器：编译 + 47 个单元测试 + 发布 exe
│   ├── ci-moneycalc.yml           财务小算盘：编译 + 93 个单元测试 + 发布 exe
│   ├── ci-mdviewer.yml            Markdown 阅读器：编译 + 307 个 Core 测试 + 3 个 WPF 资源测试 + 10 个页面脚本测试 + 发布 exe
│   └── web-pages.yml              网页工具箱：类型检查 + 契约自检 + 构建 + 发布到 GitHub Pages
├── docs/
│   ├── 库结构说明.md               目录职责、.slnx 视图约定、版本与命名规则
│   └── 共享约定.md                 界面风格、数据目录、写入安全、代码与隐私约定
├── src/
│   ├── _template/                 新工具起点模板，复制一份就能开工（不编入 .slnx）
│   ├── WorkEnc/                   上班鼓励器（完整独立项目，含自己的 docs）
│   │   ├── WorkEncourager.csproj  WPF 主程序
│   │   ├── WorkEnc.Core/          纯逻辑类库（无 UI 依赖，可测）
│   │   ├── WorkEnc.Tests/         xUnit 单元测试
│   │   └── docs/                  使用说明 + 开发记录
│   ├── TableDiff/                 表格比对器（同上三项目结构）
│   ├── SheetSplitter/             表格拆合器（同上三项目结构）
│   ├── MoneyCalc/                 财务小算盘（同上三项目结构）
│   └── MdViewer/                  Markdown 阅读器（另含 MdViewer.UiTests 与 PageTests）
└── web/                           网页工具箱（独立前端工程：Vite + 原生 TS，不走 dotnet 构建）
    ├── src/core/                  外壳：路由、注册表、工作台、接力、Worker、UI 组件、图标、MD5
    ├── src/tools/<id>/            每个工具一个文件夹（34 个工具）
    └── README.md                  工具清单 / 加工具 / 单文件离线版 / 部署到 Pages
```

### 为什么这样分

- **`src/` 下每个工具一个文件夹，互不引用**。想删哪个工具，直接删文件夹，不影响别的。
- **每个工具自带 `.csproj` 和自己的测试项目**。构建、发版、CI 都是工具级的事，库级只负责把它们串起来。
- **`docs/` 放「跨越所有工具」的规矩**，工具自己的说明书放在工具文件夹里的 `docs/`，不要混。
- **数据不放在仓库里**。工具的运行数据统一写到 `%APPDATA%\<工具名>\`，仓库只放源码。

---

## 怎么开始

### 用现成的工具
去对应工具的 `README.md` 看安装方式。上班鼓励器 `v2.2.2`；表格与财务三个工具是 `v0.1.1`（初版 + 一轮自检修复）；Markdown 阅读器源码已到 `v0.6.0`（20 套主题 + 三槽字体 + 公式图表 + Callouts + 全文检索 + 标注书签 + 朗读 + 文件树 + 多标签 + 阅读/分屏/Vditor 即时编辑 + 导出 PDF/HTML/长图）。阅读器出两种包：`local` 约 11.4 MB（依赖本机 .NET 10 桌面运行时）、`portable` 约 62.9 MB（自带运行时，任何人都能双击跑）。
Release 按工具分开挂，tag 带工具前缀（如 `workenc-v2.2.2`、`mdviewer-v0.5.8` / `mdviewer-v0.6.0`）：阅读器的两个包（`local` / `portable`）和第三方许可 `THIRD-PARTY-NOTICES.md` 会随对应 Release 发布，「检查更新」只在对应前缀里找最新一条；其余工具要安装包，去 Actions 下对应 workflow 的产物，或在本机运行 `dotnet publish` / `src/MdViewer/publish.ps1` 自己出（产物落到 `dist/`，不入库）。
每个工具都能用 `--demo` 或 `--maketestdata` 自查一遍（见各自 README 的「自检」）。

### 用网页版（不用装任何东西）
`web/` 是一个纯前端站点，34 个开发者小工具全在浏览器本地跑，不联网、不上传。加进浏览器书签，`Ctrl/⌘ + K` 搜工具即可。
本地跑：`cd web && npm install && npm run dev`。发布见 [web/README.md](web/README.md)——仓库 **Settings → Pages → Source** 选 GitHub Actions，之后推 `main` 自动上线。

### 编译与测试
```bash
# 编译整个 .NET 桌面工具解决方案（共 16 个项目）
dotnet build WadeToolbox.slnx -c Release

# 一次跑完全部 6 个 .NET 测试项目（共 726 条）
dotnet test WadeToolbox.slnx -c Release

# 只跑某个工具的测试
dotnet test src/WorkEnc/WorkEnc.Tests/WorkEnc.Tests.csproj

# MdViewer 页面脚本测试（Node + JSDOM，10 条）
npm test --prefix src/MdViewer/PageTests

# 网页工具箱类型检查 + 契约自检
npm run typecheck --prefix web && npm run check --prefix web
```

---

## 设计原则（写新工具时照着做）

1. **零配置可用** — 装上就能用，默认值要合理，设置项是给想改的人准备的。
2. **不联网** — 除了「检查更新」这种用户主动点的动作，不发起任何网络请求。
3. **数据本地化** — 全部存 `%APPDATA%`，不上传、不需要账号、不需要数据库。
4. **写得糙不如写得稳** — 写文件用「临时文件 + 原子替换 + .bak」，崩溃不丢数据。
5. **单文件可分发** — 最终产物是一个 exe，发给同事不用装运行时（或明确告知要装 .NET）。
6. **随时能退** — 关窗口不等于退出、误点不丢数据；有个能真正退出的明确入口。

---

## 技术栈

统一 .NET 10 + WPF（Windows 桌面），能复用就复用：
- 界面：WPF + 手写 XAML（不用第三方控件库，减少体积和许可问题）
- 托盘：WinForms `NotifyIcon`
- 测试：xUnit
- 发布：`dotnet publish` 单文件

> 不是所有工具都必须是 WPF。批处理类、CLI 类工具可以直接用控制台项目，只要能双击运行或做成快捷方式即可。

## License

MIT
