# 知识点模板

新增知识点时，复制下面任一模板目录到 `src/topics/<subject>/<stage>/<slug>/`，修改其中的内容即可，无需改动首页、路由或搜索代码。

| 形态 `kind` | 文件 | 适用场景 |
| --- | --- | --- |
| `lab`（参数实验室）/ `canvas`（探索画板）/ `steps`（分步演示） | `meta.ts` + `content.mdx` + `Viz.tsx` + `model.ts` + `model.test.ts` | 自研或使用 MIT/Apache 开源库（如 Mafs）的交互页 |
| `embed`（PhET / 外链嵌入） | `meta.ts`（`embedId` 关联 `embeds.manifest.json`）+ `content.mdx` | 直接嵌入 PhET 单文件或在线仿真 |

## 自研页模板（`_templates/canvas/`）

- `meta.ts`：页面元数据（标题、摘要、情境引入、预测、结论、易错点、模型简化说明、小测、教材映射、来源），`canvas` 可改为 `lab` / `steps`。
- `content.mdx`：原理讲解（MDX + KaTeX，行内 `$...$`，独立 `$$...$$`）。
- `model.ts`：纯函数模型（无 DOM / React 依赖），供 `model.test.ts` 单测和 `Viz.tsx` 复用。
- `model.test.ts`：Vitest 单测。
- `Viz.tsx`：交互组件，默认导出 React 组件，接收 `{ theme }`；使用 `VizFrame`（预设/重置/PNG·SVG 导出/文字等价说明）、`ParamSlider`、`ReadoutList` 与 `useUrlState`（URL 参数分享）。

## 嵌入页模板

在 `embeds.manifest.json` 中登记嵌入项（`id`、`url`、`sha256`、`license`、`attribution`、`modifications`），在知识点的 `meta.ts` 中设置 `kind: 'embed'` 与 `embedId`，并编写 `content.mdx` 即可；不需要 `Viz.tsx` / `model.ts`。运行 `npm run fetch:embeds` 拉取并校验本地文件。

## 校验

```bash
npm run check   # 结构、字段、许可与隔离检查
npm test        # 所有 model.test.ts
npm run build   # 生成搜索索引并打包
```
