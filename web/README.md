# WadeToolbox Web

统一使用 **Vite 7 + React 19 + TypeScript 5.9 + Tailwind v4** 框架：**一套依赖 + `@shared/*` 公共组件 + 每个 App 各自管理源码与静态资源 + 按 App 输出完全自包含的 `dist/<app>/` 文件夹**。

## 一键启动（推荐）

直接双击根目录的 **`start.cmd`**，会自动起本地 HTTP 服务并用默认浏览器打开导航首页（无需敲命令，关闭窗口即停止服务）：

```bat
start.cmd                     :: 双击默认：打开导航首页 http://127.0.0.1:4173/
start.cmd toolbox             :: 直达开发者工具箱 /toolbox/
start.cmd knowviz             :: 直达知识可视化 /knowviz/
start.cmd dev [app]           :: 启动 Vite 开发模式（热更新）并自动开浏览器
start.cmd --build [app]       :: 先重新构建再自动打开浏览器
start.cmd --port 8080         :: 指定端口（被占用时自动顺延）
start.cmd --help              :: 查看用法与全部可用应用
```

## 顶层目录结构

```text
web/
  apps/                        # 所有应用（源码、入口、public 静态资源均归属各自 App 目录）
    index.html                 # Portal 导航首页入口
    portal/                    # 导航首页源码
    toolbox/                   # 开发者工具箱（含 src/ 与 public/）
    knowviz/                   # 知识可视化（含 src/、public/、tests/、embeds.manifest.json）
  shared/                      # 公共组件 / Hooks / 工具（通过 @shared/* 引用）
  scripts/                     # 构建、校验、脚手架脚本与模板（含 templates/react-app/）
  dist/                        # 构建产物（按 App 分目录，完全自包含）
  release/                     # toolbox 离线单文件版产物（支持双击 file:// 打开）
  package.json                 # 统一依赖与脚本
  vite.config.ts
  tsconfig.json
  vitest.config.ts
  playwright.config.ts
```

## 重要说明：如何打开构建产物

- **不要直接双击打开 `file:///.../dist/index.html`**：Vite 默认输出 `<script type="module">`，浏览器出于安全策略（CORS）会拦截 `file://` 协议下的 ES Module 与 `fetch()`，导致页面空白或无响应。
- **正确预览方式**：
  - 构建后预览：`npm run preview` → 打开 `http://localhost:4173/`（可同时访问 `/toolbox/`、`/knowviz/`）。
  - 本地开发：`npm run dev` → 打开 `http://localhost:5173/`。
- **需要双击 `file://` 离线运行**：使用 `npm run build:standalone` 生成的 `release/WadeToolbox-Web.html`（已将 JS/CSS/Worker 全部内联）。

## 常用命令（在 `web/` 下运行）

```bash
npm install                                           # 安装统一依赖
npm run dev                                           # 本地开发（http://localhost:5173/、/toolbox/、/knowviz/）
npm run preview                                       # 预览 dist/（http://localhost:4173/）
npm run check                                         # tsc --noEmit + toolbox 一致性 + knowviz 内容合规
npm test                                              # Vitest 运行全部 *.test.ts
npm run build                                         # 全量构建：各自输出自包含的 dist/<app>/
npm run build:app -- knowviz                          # 只重打 dist/knowviz/（不删其他 App 目录）
npm run build:app -- portal                           # 只重打 dist/index.html 与 dist/assets/
npm run build:standalone                              # 生成 toolbox 单文件离线版（release/WadeToolbox-Web.html）
npm run new:app -- <id> --name "应用名" --desc "简介"  # 基于 scripts/templates/react-app/ 创建新 App
npm run fetch:embeds                                  # 按需拉取 PhET 单文件仿真到 apps/knowviz/public/embeds/phet/
npm run verify:embeds                                 # 校验本地已拉取的 PhET 文件 SHA256
npm run test:e2e                                      # 构建后运行 Playwright E2E + axe 无障碍检查
```

## 引用 `@shared/*` 示例

```tsx
import { AppHeader } from '@shared/components/AppHeader'
import { useTheme } from '@shared/hooks/useTheme'
import { registerAppSw } from '@shared/pwa'
```
