# KnowViz 知识可视化

交互式知识点可视化学习网站，覆盖 **小学 5–6 年级 / 初中 7–9 年级 / 高中 10–12 年级** 的 **数学、物理、化学、生物、地理、信息技术**。

纯前端 **Vite + React + TypeScript SPA + PWA**：无后端、无登录、无数据库、无视频文件，所有交互在浏览器本地运行；使用 `HashRouter`（`#/<subject>/<stage>/<slug>`），可直接托管在任意子路径（如 GitHub Pages 项目页）。

## 当前收录（15 个知识点）

| 学科 | 学段 | 知识点 | 形态 | 路由 |
| --- | --- | --- | --- | --- |
| 数学 | 初中 | 勾股定理 | 探索画板（自研 SVG + Pointer Events） | `#/math/junior/pythagorean` |
| 数学 | 初中 | 二次函数图像与系数 | 参数实验室（Mafs） | `#/math/junior/quadratic-function` |
| 数学 | 初中 | 一次函数中 k 与 b 的作用 | 参数实验室（Mafs） | `#/math/junior/linear-function` |
| 数学 | 高中 | 三角函数与单位圆 | 参数实验室（Mafs + 单位圆） | `#/math/senior/unit-circle` |
| 物理 | 初中 | 凸透镜成像 | 嵌入页（PhET `geometric-optics`） | `#/physics/junior/convex-lens` |
| 物理 | 初中 | 欧姆定律与串并联电路 | 嵌入页（PhET `circuit-construction-kit-dc`） | `#/physics/junior/ohms-law` |
| 物理 | 初中 | 杠杆平衡 | 嵌入页（PhET `balancing-act`） | `#/physics/junior/lever-balance` |
| 化学 | 初中 | 酸碱 pH 与指示剂 | 嵌入页（PhET `acid-base-solutions`） | `#/chemistry/junior/acid-base-ph` |
| 化学 | 初中 | 化学方程式配平 | 嵌入页（PhET `balancing-chemical-equations`） | `#/chemistry/junior/balancing-equations` |
| 生物 | 初中 | 光合作用 | 分步演示（自研 SVG） | `#/biology/junior/photosynthesis` |
| 生物 | 初中 | 细胞结构与显微镜 | 探索画板（自研 SVG + Pointer Events） | `#/biology/junior/cell-structure` |
| 地理 | 初中 | 地球公转与四季 | 分步演示（自研 SVG） | `#/geography/junior/earth-revolution` |
| 地理 | 初中 | 水循环 | 分步演示（自研 SVG） | `#/geography/junior/water-cycle` |
| 信息技术 | 高中 | 排序算法可视化 | 分步演示（自研 SVG） | `#/cs/senior/sorting` |
| 信息技术 | 高中 | 递归调用栈 | 分步演示（自研 SVG） | `#/cs/senior/recursion` |

`embeds.manifest.json` 登记的 5 个 PhET 仿真（CC BY-NC 4.0）已全部用于上述 5 个嵌入页，可随时 `npm run fetch:embeds` 拉取或 `npm run verify:embeds` 校验。

## 快速开始

环境：Node ≥ 22.12（本地验证为 Node v24.18.0）+ npm 11。

```powershell
cd web/knowviz
npm install

# 1) 按需拉取 PhET 单文件仿真（CC BY-NC 4.0，不入库）并校验 SHA256
npm run fetch:embeds          # 仅拉取并校验 geometric-optics：npm run fetch:embeds geometric-optics
npm run verify:embeds         # 仅校验本地已拉取文件，不联网

# 2) 开发（先生成搜索索引，再启动 Vite 开发服务器，端口 5173）
npm run dev

# 3) 生产构建与本地预览（端口 4173）
npm run build
npm run preview
```

> 未执行 `npm run fetch:embeds` 时，嵌入页会给出清晰的降级提示（可打开 PhET 在线版），文字讲解与小测仍可独立阅读。

### 验收步骤（本地）

1. `npm run dev` 后打开 `http://localhost:5173/`：首页按学科分组展示 15 个知识点，顶部搜索框输入 `ggdl` 应出现「勾股定理」，输入 `ghzy` 或「光合」应出现「光合作用」。
2. 依次访问各形态代表路由：
   - `#/math/junior/pythagorean`：拖动画布上的 A/B 圆点或右侧滑块，实时数值与公式代入同步变化；预设「5 · 12 · 13」、URL 参数（`?a=5&b=12`）刷新保留、导出 PNG/SVG、重置。
   - `#/math/junior/quadratic-function`：拖动 a/b/c 滑块，Mafs 抛物线、对称轴、顶点、交点与解析式/顶点式同步更新；预设「两个实数根」「无实数根」；导出 PNG/SVG。
   - `#/math/junior/linear-function`：拖动 k/b 滑块，观察直线倾斜方向、截距、象限与增减性变化；预设「下降且交 y 轴正半轴」等；导出 PNG/SVG。
   - `#/math/senior/unit-circle`：拖动旋转角或在预设 30°/45°/60°/90°/180° 间切换，观察正弦线/余弦线与特殊角精确值、tan 不存在提示。
   - `#/cs/senior/sorting`：切换冒泡/选择/插入排序，单步、播放/暂停、速度、进度条、空格与左右方向键、换一组数据、自定义数据；观察比较/交换次数。
   - `#/cs/senior/recursion`：切换阶乘/斐波那契/汉诺塔与 n = 1～6，单步观察栈帧入栈、出栈与返回值；注意斐波那契的重复子问题与汉诺塔 2ⁿ−1 次移动。
   - `#/biology/junior/photosynthesis`：6 步光合作用演示，切换「夜晚无光」「阴天弱光」「大棚增施 CO₂」预设，观察限制因素与相对速率。
   - `#/biology/junior/cell-structure`：切换植物/动物细胞，点击结构查看功能；切换目镜/物镜观察放大倍数与视野内细胞数；在圆形视野中拖动装片。
   - `#/geography/junior/earth-revolution`：节气预设与公转位置滑块，观察太阳直射点、正午太阳高度、昼长与南北半球季节（可切换悉尼）。
   - `#/geography/junior/water-cycle`：6 步水循环演示（蒸发、蒸腾、凝结、降水、地表径流、下渗），查看所属循环类型与人类活动影响。
   - `#/physics/junior/convex-lens`、`#/physics/junior/ohms-law`、`#/physics/junior/lever-balance`、`#/chemistry/junior/acid-base-ph`、`#/chemistry/junior/balancing-equations`：5 个 PhET 嵌入页，本地 iframe 加载，全屏、新窗口打开、重载、复制本地地址；紧邻交互区显示 CC BY-NC 4.0 署名与「已移除统计脚本」修改声明；手机竖屏显示横屏提示。
3. 每个页面均包含：情境引入、猜一猜（预测）、核心交互区、探究结论/易错点/模型简化说明、MDX+KaTeX 原理讲解、1–3 道即时小测（含解析）、底部前置/相关、教材章节映射、来源与许可、无后端 GitHub Issue 勘误入口。
4. 顶栏：面包屑、收藏（localStorage 持久化）、投影模式（放大字号）、亮暗主题切换（持久化）。
5. 375px 宽度：主要交互控件触控高度 ≥ 44px，无横向溢出。
6. `npm run preview` 后可离线验证 PWA：首次访问后 Service Worker 预缓存首页与 ≤200KB 的 chunk；访问过的知识点与 PhET 仿真在运行时按需缓存。

## 脚本

| 命令 | 说明 |
| --- | --- |
| `npm run dev` | 生成搜索索引并启动 Vite 开发服务器（`0.0.0.0:5173`） |
| `npm run build` | 生成搜索索引 → `tsc --noEmit` → `check-content` → `vite build` |
| `npm run preview` | 预览 `dist/`（`0.0.0.0:4173`） |
| `npm run check` | `tsc --noEmit` + `scripts/check-content.mjs`（结构/字段/许可/隔离检查） |
| `npm test` | Vitest 运行所有 `model.test.ts` |
| `npm run test:e2e` | 构建后运行 Playwright 冒烟 + axe 无障碍检查（需先 `npx playwright install chromium`） |
| `npm run fetch:embeds` | 按 `embeds.manifest.json` 拉取 PhET 单文件到 `public/embeds/phet/` 并校验 SHA256，移除统计脚本 |
| `npm run verify:embeds` | 只校验本地已拉取文件（不联网） |

## 架构

```text
web/knowviz/
  index.html
  package.json / package-lock.json
  vite.config.ts            # base './'、MDX + KaTeX、Tailwind v4、SW 构建 ID 与预缓存清单（≤200KB，排除 embeds/**）
  vitest.config.ts
  playwright.config.ts
  embeds.manifest.json      # PhET 嵌入清单（id/url/sha256/localSha256/license/attribution/modifications）
  public/
    sw.js                   # PWA Service Worker（缓存名带构建 ID；页面网络优先，静态资源缓存优先，条目上限）
    manifest.webmanifest
    icon-192.svg / icon-512.svg
    search-index.json       # 构建期生成（已 gitignore）
    embeds/phet/            # 按需拉取（已 gitignore，CC BY-NC 4.0 与 MIT 主仓物理隔离）
  scripts/
    fetch-embeds.mjs        # 拉取 + SHA256 校验 + 移除统计脚本
    gen-search-index.mjs    # 生成中文搜索索引（pinyin-pro 仅构建期使用）
    check-content.mjs       # 内容/许可/隔离检查
    topic-utils.mjs         # 发现 src/topics/<subject>/<stage>/<slug>/ 并加载 meta.ts
  src/
    main.tsx / App.tsx      # HashRouter 路由：/ 与 /:subject/:stage/:slug
    styles.css              # Tailwind v4 + 主题变量 + MDX 排版
    core/                   # types、registry（import.meta.glob 自动发现）、theme、favorites、useUrlState、export、embeds、site、uiContext
    components/             # TopBar、SearchBox、FavoritesMenu、PredictCard、QuizCard、LazyBoundary、viz/{VizFrame,controls,viewport,EmbedFrame}
    pages/                  # HomePage、TopicPage、NotFoundPage
    topics/
      _templates/           # 新增知识点模板（canvas 自研页；嵌入页模板见 README）
      <subject>/<stage>/<slug>/
        meta.ts             # 元数据（标题、摘要、情境引入、预测、结论、易错点、模型简化说明、小测、教材映射、来源）
        content.mdx         # 原理讲解（MDX + KaTeX）
        Viz.tsx             # 自研/库页交互组件（React.lazy 按页加载）
        model.ts            # 纯函数模型（无 DOM/React 依赖）
        model.test.ts       # Vitest 单测
  tests/e2e/
    smoke.spec.ts           # Playwright 冒烟
    a11y.spec.ts            # @axe-core/playwright 无障碍检查
```

### 目录即注册表

知识点放在 `src/topics/<subject>/<stage>/<slug>/`（`subject` ∈ `math | physics | chemistry | biology | geography | cs`，`stage` ∈ `primary | junior | senior`）。`src/core/registry.ts` 通过 `import.meta.glob` 自动发现 `meta.ts` / `content.mdx` / `Viz.tsx`，**新增知识点不需要改首页、路由或搜索代码**。

- 自研/开源库页：`meta.ts` + `content.mdx` + `Viz.tsx` + `model.ts` + `model.test.ts`
- 嵌入页：`meta.ts`（`kind: 'embed'` + `embedId`）+ `content.mdx`，无需 `Viz.tsx`
- 模板见 `src/topics/_templates/`（`canvas/` 自研页示例 + `README.md` 说明）

### 四类形态

| `kind` | 形态 | 说明 |
| --- | --- | --- |
| `lab` | 参数实验室 | 滑块调参，实时数值与公式代入面板、预设情境、URL 参数分享、PNG/SVG 导出（如二次函数，使用 Mafs） |
| `canvas` | 探索画板 | 画板拖拽（Pointer Events + `touch-action: none`），文字等价说明（如勾股定理） |
| `steps` | 分步演示 | 单步/播放/进度条回放每一步（如排序算法） |
| `embed` | 嵌入页 | `EmbedFrame` 加载本地 PhET iframe（缺失/离线降级），全屏/新窗口/横屏提示/CC BY-NC 4.0 署名 |

## 搜索与体积红线

- **中文搜索**：构建期 `scripts/gen-search-index.mjs` 生成 `public/search-index.json`（标题/摘要/标签/别名/教材章节 + 全拼 + 拼音首字母），前端首次聚焦或输入时懒加载。`pinyin-pro` 仅在 `devDependencies`，`check-content.mjs` 会检查前端源码禁止导入它。
- **PWA 预缓存**：单文件上限 200KB，显式排除 `embeds/**`、`search-index.json`、字体与超限 chunk；访问过的页面与 PhET 仿真由运行时缓存按需补上；`sw.js` 缓存名带构建 ID（`__BUILD_ID__` 由 `vite.config.ts` 替换），activate 时清理旧缓存。
- **首屏 JS**：≤ 200KB gzip（不含按需加载的搜索索引、Viz chunk 与嵌入文件）。当前构建入口 `dist/assets/index-*.js` 约 125 kB gzip；Mafs 所在 chunk 约 81 kB gzip 仅在二次函数 / 一次函数 / 单位圆页按需加载；各知识点 `Viz` 与 `content` chunk 均单独懒加载。

## 许可与合规

- 本站代码采用 **MIT** 许可；依赖清单见 `package.json`，第三方许可声明见 [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)。仅引入 MIT / Apache-2.0 / ISC 等宽松许可依赖，不引入 LGPL 库。
- **PhET 仿真（CC BY-NC 4.0）与 MIT 主仓物理隔离**：PhET 单文件 HTML 绝不提交进 Git（`public/embeds/phet/` 已在仓库根 `.gitignore` 中忽略），由 `scripts/fetch-embeds.mjs` 按 `embeds.manifest.json` 中的固定版本 URL 拉取，校验上游原始 SHA256 与处理后本地 SHA256，并移除统计脚本（Google Tag Manager / PhET yotta），在页面署名处写明「已移除统计脚本」。PhET 仿真仅可用于非商业用途。
- 不做 SEO / SSG 静态预渲染 / sitemap，不做 `file://` 单文件版。

## 已知限制

- 嵌入页（PhET 黑盒 iframe）不提供实时读数联动、URL 参数分享或 PNG 导出。
- 嵌入页离线可用需要先联网访问一次或执行 `npm run fetch:embeds`。
- 浏览器需支持 ES2022、Pointer Events 与 Service Worker（现代 Chrome / Edge / Firefox / Safari）。
