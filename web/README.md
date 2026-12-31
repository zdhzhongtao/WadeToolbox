# WadeToolbox Web

统一工作区：**Vite 7 + React 19 + TypeScript 5.9 + Tailwind v4**，共享 `@shared/*` 组件，按 App 输出自包含 `dist/<app>/`。

## 目录结构
```text
web/
  apps/       # portal/（导航首页） | toolbox/（开发者工具箱） | knowviz/（知识可视化） | index.html
  shared/     # 公共组件 / Hooks / 工具（@shared/*）
  scripts/    # build-all / build-app / check-all / new-app / serve / templates/
  dist/       # 按 App 分目录产物
  release/    # toolbox 单文件离线版（WadeToolbox-Web.html）
  start.cmd   # 一键本地 HTTP 预览
  package.json / vite.config.ts / tsconfig.json / vitest.config.ts / playwright.config.ts
```

## 快速启动与打开方式
- **勿直接双击 `dist/index.html`**：`file://` 下浏览器 CORS 会拦截 ES Module 与 `fetch()`。
- **双击 `start.cmd`** 启动本地服务并打开浏览器（可选：`toolbox` | `knowviz` | `dev [app]` | `--build [app]` | `--port <n>` | `--help`）。
- **真 `file://` 离线单文件**：使用 `npm run build:standalone` 生成的 `release/WadeToolbox-Web.html`。

## 常用命令（在 `web/` 下执行）
| 命令 | 说明 |
| --- | --- |
| `npm install` | 安装统一依赖 |
| `npm run dev` | 开发模式（`:5173`，含 `/toolbox/`、`/knowviz/`） |
| `npm run preview` | 预览构建产物（`:4173`） |
| `npm run check` | `tsc --noEmit` + `toolbox` 一致性 + `knowviz` 内容合规 |
| `npm test` | Vitest 单测 |
| `npm run build` | 全量构建到 `dist/<app>/` |
| `npm run build:app -- <app>` | 单 App 增量构建（如 `knowviz` / `portal`） |
| `npm run build:standalone` | 生成 `release/WadeToolbox-Web.html` |
| `npm run new:app -- <id> --name "名" --desc "简介"` | 新建 App 脚手架 |
| `npm run fetch:embeds` / `verify:embeds` | 拉取 / 校验 `knowviz` PhET 仿真 SHA256 |
| `npm run test:e2e` | Playwright E2E + axe 无障碍检查 |

共享引用示例：`import { AppHeader } from '@shared/components/AppHeader'`。
