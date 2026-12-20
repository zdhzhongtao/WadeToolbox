/**
 * 把整个工具箱打成一个 HTML 文件（JS / CSS 全部内联，classic script）。
 *
 * 为什么不用 vite build 的产物直接改：
 *   vite 输出的是 <script type="module">，而 file:// 协议下浏览器会因为
 *   CORS 拒绝加载 ES module。所以这里用 esbuild 打成 IIFE，再手工内联。
 *   最终产物双击就能在浏览器里跑，不需要任何本地服务器。
 *
 * 产物：
 *   web/release/WadeToolbox-Web.html      —— 给人下载 / 丢桌面
 *   ../desktop/MdViewer/Assets/toolbox.html   —— 嵌进 MdViewer 的 exe 里，工具栏按钮释放出来打开
 */
import { build as esbuildBuild } from 'esbuild'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const webRoot = path.resolve(here, '..')
const repoRoot = path.resolve(webRoot, '..')

const targets = [
  path.join(webRoot, 'release', 'WadeToolbox-Web.html'),
  path.join(repoRoot, 'desktop', 'MdViewer', 'Assets', 'toolbox.html'),
]

const DEFINE = { 'import.meta.env.PROD': 'true', 'import.meta.env.DEV': 'false' }

/**
 * Vite 认 `import X from './x.worker?worker&inline'`，esbuild 不认。
 * 这里补上：把 worker 单独打成 IIFE，再包装成一个「用 Blob URL 起 Worker」的构造函数。
 * 不这么做的话，单文件版里 worker 的 import 会直接解析失败。
 *
 * 用 Blob 而不是独立文件，是因为单文件版跑在 file:// 下 —— 那里既没有服务器，
 * 也加载不了同目录的 .js（CORS）。Blob Worker 在 file:// 下是允许的（实测过）。
 */
const inlineWorkerPlugin = {
  name: 'inline-worker',
  setup(pluginBuild) {
    pluginBuild.onResolve({ filter: /\?worker&inline$/ }, (args) => ({
      path: path.resolve(args.resolveDir, args.path.replace(/\?.*$/, '')),
      namespace: 'inline-worker',
    }))

    pluginBuild.onLoad({ filter: /.*/, namespace: 'inline-worker' }, async (args) => {
      const sub = await esbuildBuild({
        absWorkingDir: webRoot,
        entryPoints: [args.path],
        bundle: true,
        write: false,
        // worker 里不能用 ESM（file:// 下 module worker 会被拒），统一 IIFE
        format: 'iife',
        platform: 'browser',
        target: ['es2022'],
        minify: true,
        legalComments: 'none',
        logLevel: 'warning',
        define: DEFINE,
      })
      const code = sub.outputFiles[0].text
      return {
        loader: 'js',
        contents:
          'export default function InlineWorker(){\n' +
          `  const url = URL.createObjectURL(new Blob([${JSON.stringify(code)}], { type: 'text/javascript' }))\n` +
          '  return new Worker(url)\n' +
          '}\n',
      }
    })
  },
}

const result = await esbuildBuild({
  absWorkingDir: webRoot,
  entryPoints: ['src/main.ts'],
  bundle: true,
  write: false,
  format: 'iife',
  platform: 'browser',
  // 和 vite.config.ts 的 build.target 保持一致：两套产物支持的浏览器不该不一样
  target: ['es2022'],
  minify: true,
  // 依赖的许可证注释保留到文件末尾，别直接抹掉（MIT / Apache 都要求保留版权声明）
  legalComments: 'eof',
  logLevel: 'warning',
  define: DEFINE,
  plugins: [inlineWorkerPlugin],
  // 动态 import 全部并进同一个文件（离线单文件不允许再拆 chunk）
  splitting: false,
  outdir: 'release',
  loader: { '.woff2': 'dataurl', '.woff': 'dataurl', '.png': 'dataurl', '.svg': 'dataurl' },
})

const js = result.outputFiles.find((f) => f.path.endsWith('.js'))
const css = result.outputFiles.find((f) => f.path.endsWith('.css'))
if (!js) throw new Error('esbuild 没有产出 JS')
if (!js.text.includes('new Worker(')) throw new Error('单文件里没有内联 Worker，检查 inline-worker 插件')

let html = fs.readFileSync(path.join(webRoot, 'index.html'), 'utf8')

// 样式塞进 head，脚本塞回原来 module 标签的位置（body 末尾）
// 注意：替换串里必须用函数形式，否则压缩后的 JS 里的 $& / $' 会被当成替换占位符
if (css) {
  const cssBlock = `    <style>\n${css.text.trim()}\n    </style>\n  </head>`
  html = html.replace('</head>', () => cssBlock)
}
const jsBlock = `<script>\n${js.text.trim()}\n    </script>`
html = html.replace('<script type="module" src="/src/main.ts"></script>', () => jsBlock)

if (html.includes('/src/main.ts')) throw new Error('入口脚本没被替换，检查 index.html')
if (!html.includes('<style>')) throw new Error('CSS 没内联进去')

html = html.replace(
  '<meta name="theme-color"',
  '<meta name="generator" content="WadeToolbox standalone" />\n    <meta name="theme-color"',
)

for (const out of targets) {
  fs.mkdirSync(path.dirname(out), { recursive: true })
  fs.writeFileSync(out, html, 'utf8')
  const kb = (Buffer.byteLength(html, 'utf8') / 1024).toFixed(0)
  console.log(`OK ${path.relative(repoRoot, out).replace(/\\/g, '/')}  ${kb} KB`)
}
