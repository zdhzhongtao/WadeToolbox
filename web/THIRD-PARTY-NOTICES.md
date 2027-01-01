# Third-Party Notices · KnowViz 知识可视化

本站点（`web/knowviz/`）的原创代码与文字以 **MIT License** 发布。以下列出运行时依赖、构建/测试期依赖，以及按需拉取的 PhET 嵌入内容。完整版本锁定见 `package-lock.json`。

## 运行时依赖（打入前端产物）

| 依赖 | 版本 | 许可 | 用途 |
| --- | --- | --- | --- |
| [react](https://react.dev) | 19.3.1 | MIT | UI 框架 |
| [react-dom](https://react.dev) | 19.3.1 | MIT | DOM 渲染 |
| [react-router-dom](https://reactrouter.com) | 7.18.8 | MIT | `HashRouter` 前端路由（含 react-router 7.18.8、scheduler 0.28.0，均为 MIT） |
| [mafs](https://mafs.dev) | 0.21.0 | MIT | 二次函数参数实验室的坐标系与函数图像（含 `@use-gesture/react`、`computer-modern`、`use-resize-observer`、`tiny-invariant` 等 MIT 依赖，以及 `@juggle/resize-observer` Apache-2.0） |
| [katex](https://katex.org) | 0.16.47 | MIT | 数学公式排版（含 KaTeX 字体文件，SIL Open Font License 1.1 / MIT） |
| [lucide-react](https://lucide.dev) | 1.94.0 | ISC | 界面图标 |

## 构建期与测试期依赖（不进入运行时 bundle）

| 依赖 | 版本 | 许可 | 用途 |
| --- | --- | --- | --- |
| [vite](https://vite.dev) | 7.3.8 | MIT | 开发服务器与生产构建 |
| [@vitejs/plugin-react](https://github.com/vitejs/vite-plugin-react) | 5.2.0 | MIT | React JSX 转换 |
| [typescript](https://www.typescriptlang.org) | 5.9.3 | Apache-2.0 | 类型检查 |
| [tailwindcss](https://tailwindcss.com) / [@tailwindcss/vite](https://tailwindcss.com) | 4.3.5 | MIT | 样式工具（其构建期原生工具 `lightningcss` 为 MPL-2.0，仅构建期使用） |
| [@mdx-js/rollup](https://mdxjs.com) | 3.1.1 | MIT | 将 `content.mdx` 编译为 React 组件 |
| [remark-math](https://github.com/remarkjs/remark-math) | 6.0.0 | MIT | 解析 MDX 中的 LaTeX 数学语法 |
| [rehype-katex](https://github.com/remarkjs/remark-math) | 7.0.1 | MIT | 将数学语法渲染为 KaTeX HTML |
| [vitest](https://vitest.dev) | 5.1.2 | MIT | 单元测试（`model.test.ts`） |
| [@playwright/test](https://playwright.dev) | 1.66.1 | Apache-2.0 | 端到端冒烟测试（含 playwright / playwright-core） |
| [@axe-core/playwright](https://github.com/dequelabs/axe-core-npm) | 4.14.1 | MPL-2.0 | 无障碍自动检查（含 axe-core 4.14.1，MPL-2.0；仅测试期使用） |
| [pinyin-pro](https://github.com/zh-lx/pinyin-pro) | 3.29.5 | MIT | **仅构建期**生成拼音搜索索引（`scripts/gen-search-index.mjs`），严禁进入前端运行时 bundle |

> 未引入任何 LGPL / GPL 依赖（不使用 JSXGraph、p5.js）。`scripts/check-content.mjs` 会检查 `package.json` 与 `src/` 源码，阻止 LGPL 依赖或 `pinyin-pro` 被前端导入。

## PhET 嵌入仿真（CC BY-NC 4.0，不随仓库分发）

以下 PhET 单文件 HTML5 仿真在 `embeds.manifest.json` 中登记，由 `scripts/fetch-embeds.mjs` 按固定版本 URL 按需拉取到 `public/embeds/phet/`（该目录已在 `.gitignore` 中忽略），**不提交进 Git、不打包进 MIT 主仓**。

| 仿真 | 版本 | 许可 | 署名 |
| --- | --- | --- | --- |
| Geometric Optics（几何光学） | 1.3.18 | CC BY-NC 4.0 | Simulation by PhET Interactive Simulations, University of Colorado Boulder, licensed under CC BY-NC 4.0 (https://phet.colorado.edu) |
| Circuit Construction Kit: DC（电路搭建套件：直流） | 1.5.4 | CC BY-NC 4.0 | 同上 |
| Balancing Act（平衡游戏） | 1.3.9 | CC BY-NC 4.0 | 同上 |
| Acid-Base Solutions（酸碱溶液） | 1.3.17 | CC BY-NC 4.0 | 同上 |
| Balancing Chemical Equations（配平化学方程式） | 2.1.4 | CC BY-NC 4.0 | 同上 |

**修改声明**：拉取脚本会移除每个 PhET 单文件中的统计脚本（Google Tag Manager / PhET yotta 遥测代码），其余内容未改动；该修改声明同步记录在 `embeds.manifest.json` 的 `modifications` 字段与页面交互区旁的署名区。PhET 仿真仅限非商业用途，商业使用需另行向 University of Colorado Boulder 取得授权（https://phet.colorado.edu/en/licensing）。

## 教材与内容说明

各知识点的原理讲解、小测、情境引入与模型均为 KnowViz 原创整理，并在页面底部「教材章节映射」中标注对应教材版本与章节位置，供对照学习；未复制任何教材原文或受版权保护的插图。

## WadeToolbox Web 工作区共享依赖（`web/package.json` · toolbox / portal 使用）

`check-content.mjs` 会校验整个工作区 `package.json` 的依赖许可。以下两个包的许可为宽松组合表达式（已人工确认可用，且已加入脚本许可白名单），特此登记：

| 依赖 | 版本 | 许可 | 用途 |
| --- | --- | --- | --- |
| [dompurify](https://github.com/cure53/DOMPurify) | 3.5.2 | MPL-2.0 OR Apache-2.0（双许可，任选其一） | HTML 净化防 XSS（toolbox 工具输出渲染） |
| [opencc-js](https://github.com/theowenyoung/opencc-js) | 1.4.2 | MIT AND Apache-2.0（代码 MIT + 词典数据 Apache-2.0） | 繁简中文转换 |

> 其余工作区依赖均为 MIT / ISC / Apache-2.0 / BSD 等白名单许可，无需逐条登记。未引入任何 LGPL / GPL 依赖。
