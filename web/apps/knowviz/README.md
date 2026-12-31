# KnowViz 知识可视化

交互式知识点学习 SPA + PWA（Vite + React + TS + `HashRouter`），无后端/登录/数据库，可直接托管于任意子路径。覆盖小学 5–6 / 初中 7–9 / 高中 10–12 的数学、物理、化学、生物、地理、信息技术。

## 当前知识点（15 个）
| 学科 | 学段 | 知识点 | 形态 | 路由 |
| --- | --- | --- | --- | --- |
| 数学 | 初中 | 勾股定理 | `canvas` | `#/math/junior/pythagorean` |
| 数学 | 初中 | 二次函数图像与系数 | `lab` (Mafs) | `#/math/junior/quadratic-function` |
| 数学 | 初中 | 一次函数中 k 与 b 的作用 | `lab` (Mafs) | `#/math/junior/linear-function` |
| 数学 | 高中 | 三角函数与单位圆 | `lab` (Mafs) | `#/math/senior/unit-circle` |
| 物理 | 初中 | 凸透镜成像 | `embed` (`geometric-optics`) | `#/physics/junior/convex-lens` |
| 物理 | 初中 | 欧姆定律与串并联电路 | `embed` (`circuit-construction-kit-dc`) | `#/physics/junior/ohms-law` |
| 物理 | 初中 | 杠杆平衡 | `embed` (`balancing-act`) | `#/physics/junior/lever-balance` |
| 化学 | 初中 | 酸碱 pH 与指示剂 | `embed` (`acid-base-solutions`) | `#/chemistry/junior/acid-base-ph` |
| 化学 | 初中 | 化学方程式配平 | `embed` (`balancing-chemical-equations`) | `#/chemistry/junior/balancing-equations` |
| 生物 | 初中 | 光合作用 | `steps` | `#/biology/junior/photosynthesis` |
| 生物 | 初中 | 细胞结构与显微镜 | `canvas` | `#/biology/junior/cell-structure` |
| 地理 | 初中 | 地球公转与四季 | `steps` | `#/geography/junior/earth-revolution` |
| 地理 | 初中 | 水循环 | `steps` | `#/geography/junior/water-cycle` |
| 信息技术 | 高中 | 排序算法可视化 | `steps` | `#/cs/senior/sorting` |
| 信息技术 | 高中 | 递归调用栈 | `steps` | `#/cs/senior/recursion` |

## 常用命令（在 `web/` 下执行）
```powershell
npm run dev                     # 启动开发服务（:5173/knowviz/）
npm run build:app -- knowviz    # 单 App 构建至 web/dist/knowviz/
npm run preview                 # 预览（:4173/knowviz/）
npm run check                   # tsc + 内容/许可/隔离检查
npm test                        # Vitest 模型单测
npm run test:e2e                # Playwright 冒烟 + axe 无障碍
npm run fetch:embeds            # 拉取 PhET 单文件至 public/embeds/phet/ 并校验 SHA256
npm run verify:embeds           # 仅校验本地已拉取文件
```

## 目录即注册表与合规红线
- 知识点目录：`src/topics/<subject>/<stage>/<slug>/`（`subject` ∈ `math|physics|chemistry|biology|geography|cs`，`stage` ∈ `primary|junior|senior`）；`src/core/registry.ts` 通过 `import.meta.glob` 自动发现，新增无需改首页/路由/搜索。模板见 [src/topics/_templates/README.md](src/topics/_templates/README.md)。
- 自研/库页：`meta.ts` + `content.mdx` + `Viz.tsx` + `model.ts` + `model.test.ts`；嵌入页：`meta.ts`（`kind: 'embed'` + `embedId`）+ `content.mdx`。
- **搜索与体积红线**：`pinyin-pro` 仅用于构建期生成 `public/search-index.json`（前端源码禁引）；PWA 预缓存单文件 ≤200 KB（排除 `embeds/**` 与 `search-index.json`）；首屏 JS ≤200 KB gzip。
- **许可隔离**：本站 MIT（见 [../../THIRD-PARTY-NOTICES.md](../../THIRD-PARTY-NOTICES.md)）；PhET 仿真（CC BY-NC 4.0）不入库（gitignore），拉取时移除统计脚本并校验 SHA256，仅限非商业用途。
