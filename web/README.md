# WadeToolbox Web · 前端开发者工具箱

纯前端开发者小工具集（34 个）：无后端、无账号、不上传数据，全部本地计算。

- 在线版：<https://zdhzhongtao.github.io/WadeToolbox/>
- 部署：推送 `main` 且命中 `web/**` 时由 GitHub Actions 自动发布 Pages

## 常用命令

```bash
npm install
npm run dev              # 本地开发
npm run typecheck        # tsc --noEmit（严格模式）
npm run check            # 契约自检 scripts/check-consistency.mjs
npm run build            # 过闸门 + 构建到 dist/
npm run build:standalone # 过闸门 + 打包单文件离线版 web/release/WadeToolbox-Web.html
npm run build:all        # 普通构建 + 单文件版
```

## 工具与框架能力

- **工具分类（34 个）**：数据与格式（JSON/YAML/TOML/XML/CSV/SQL/Markdown/curl/Text Diff）、编码（Base64/URL/HTML/Unicode/Hex）、加密认证（JWT/Hash/AES/HMAC/国密 SM2-4/Bcrypt）、时间运维（时间戳/Cron/日期/速查/IPv4）、文本（正则/统计/命名/中文/假数据）、设计（颜色/CSS/SVG/图片）、生成器（UUID/NanoID/ULID/Snowflake/二维码/条码）。
- **框架能力**：工具接力（「发送到…」）、深链 `#/t/<id>?src=<base64url>`、localStorage 片段库、全局文件拖拽、正则/Bcrypt Worker 隔离（800ms 超时重建）、PWA 离线（`http(s)`）、快捷键（`?`、`Ctrl/⌘+K`、`Ctrl/⌘+Enter`）、收藏/最近使用。

## 目录与扩展

```
web/
├── index.html / vite.config.ts   base='./'，可任意子路径部署
├── public/                       manifest.webmanifest、sw.js
├── src/
│   ├── main.ts / app.ts          入口与外壳（路由、搜索、拖拽、片段库）
│   ├── core/                     workbench / registry / transfer / store / worker 等
│   ├── styles/global.css         全局样式（不引 UI 框架）
│   └── tools/<id>/index.ts       各工具模块（重活可配 *.worker.ts）
└── scripts/                      build-standalone.mjs、check-consistency.mjs
```

新增工具：创建 `src/tools/<id>/index.ts` 默认导出 `render(root, ctx)`（可返回清理函数），并在 `src/core/registry.ts` 的 `TOOLS` 注册（`load: () => import('../tools/<id>')` 需为静态字符串）。`check-consistency.mjs` 会校验 `accepts`/`produces` 类型、`ctx` 读取及 `load` 路径。

## 单文件版与能力边界

- `npm run build:standalone` 使用 esbuild 打为 IIFE 内联单文件（规避 `file://` 下 ESM CORS）；同步到 `src/MdViewer/Assets/toolbox.html` 后可用 `src/MdViewer/compress-toolbox.ps1` 压成 `.gz` 嵌入 MdViewer。
- 纯静态页面不支持跨页截屏/取色、跨域调试、抓包、PDF 转 Office、云同步及依赖 `SharedArrayBuffer` 的特性。
- 主要依赖：`qrcode`、`js-yaml`、`sql-formatter`、`marked`、`dompurify`、`bcryptjs`、`sm-crypto`、`jsbarcode`、`jsqr`、`opencc-js`、`pinyin-pro`。MIT License。
