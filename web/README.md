# WadeToolbox Web

34 个纯前端开发者工具：无后端、不上传数据、全本地计算。在线版：<https://zdhzhongtao.github.io/WadeToolbox/>（推送 `main` 命中 `web/**` 自动发 Pages）。

## 命令

```bash
npm install
npm run dev              # 开发
npm run typecheck        # tsc --noEmit
npm run check            # scripts/check-consistency.mjs 契约自检
npm run build            # 闸门 + dist/
npm run build:standalone # 闸门 + 单文件离线版 web/release/WadeToolbox-Web.html
npm run build:all        # 常规 + 单文件版
```

## 能力与架构

- **34 工具**：数据格式（JSON/YAML/TOML/XML/CSV/SQL/Markdown/curl/Diff）、编码（Base64/URL/HTML/Unicode/Hex）、加密认证（JWT/Hash/AES/HMAC/SM2-4/Bcrypt）、时间运维（时间戳/Cron/日期/速查/IPv4）、文本（正则/统计/命名/中文/假数据）、设计（颜色/CSS/SVG/图片）、生成（UUID/NanoID/ULID/Snowflake/二维码/条码）。
- **框架**：工具接力（「发送到…」）、深链 `#/t/<id>?src=<base64url>`、localStorage 片段库、全局拖拽、正则/Bcrypt Worker 隔离（800ms 超时重建）、PWA（`http(s)`）、快捷键（`?`/`Ctrl+K`/`Ctrl+Enter`）。
- **扩展**：新建 `src/tools/<id>/index.ts` 默认导出 `render(root, ctx)`（可选返回清理函数），在 `src/core/registry.ts` `TOOLS` 注册静态 `load: () => import('../tools/<id>')`，由 `check-consistency.mjs` 校验。
- **目录**：`index.html`/`vite.config.ts`（`base='./'`）、`public/`（PWA）、`src/{main,app}.ts`、`src/core/`、`src/styles/global.css`、`src/tools/<id>/`、`scripts/`。

## 单文件与边界

- `build:standalone` 用 esbuild 打成 IIFE 内联单文件（规避 `file://` CORS）；同步到 `src/MdViewer/Assets/toolbox.html` 后执行 `src/MdViewer/compress-toolbox.ps1` 压成 `.gz` 嵌入 MdViewer。
- 边界：纯静态页面不支持跨页截屏/取色、跨域调试、抓包、PDF 转 Office、云同步及 `SharedArrayBuffer`。MIT License。
