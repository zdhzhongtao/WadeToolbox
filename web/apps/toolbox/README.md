# WadeToolbox Web · Toolbox

34 个纯前端本地开发者工具（Vite + 原生 TS，无后端，支持接力/深链/片段库/PWA/单文件离线版）。

- 扩展：新增 `src/tools/<id>/index.ts` 并在 `src/core/registry.ts` 注册，由 `scripts/check-consistency.mjs` 校验。
- 同步至 MdViewer：`npm run build:standalone` 后运行 `../../desktop/MdViewer/compress-toolbox.ps1`。

```bash
npm run dev | typecheck | check | build | build:standalone
```
