/**
 * 把 toolbox 打成一个离线单文件 HTML（JS / CSS 全部内联，classic script，支持双击 file:// 打开）。
 *
 * 产物：
 *   web/release/WadeToolbox-Web.html          —— 本地离线版
 *   ../desktop/MdViewer/Assets/toolbox.html   —— 可选同步至 MdViewer（目录不可访问时自动跳过）
 */
import { build as esbuildBuild } from 'esbuild'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const here = path.dirname(fileURLToPath(import.meta.url))
const webRoot = path.resolve(here, '..', '..')
const appRoot = path.join(webRoot, 'apps', 'toolbox')
const repoRoot = path.resolve(webRoot, '..')

const primaryTarget = path.join(webRoot, 'release', 'WadeToolbox-Web.html')
const mdViewerTarget = path.join(repoRoot, 'desktop', 'MdViewer', 'Assets', 'toolbox.html')
const skipSync = process.argv.includes('--no-sync')

const DEFINE = { 'import.meta.env.PROD': 'true', 'import.meta.env.DEV': 'false' }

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
        tsconfig: path.join(webRoot, 'tsconfig.json'),
        entryPoints: [args.path],
        bundle: true,
        write: false,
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
  tsconfig: path.join(webRoot, 'tsconfig.json'),
  entryPoints: ['apps/toolbox/src/main.ts'],
  bundle: true,
  write: false,
  format: 'iife',
  platform: 'browser',
  target: ['es2022'],
  minify: true,
  legalComments: 'eof',
  logLevel: 'warning',
  define: DEFINE,
  plugins: [inlineWorkerPlugin],
  splitting: false,
  outdir: 'release',
  loader: { '.woff2': 'dataurl', '.woff': 'dataurl', '.png': 'dataurl', '.svg': 'dataurl' },
})

const js = result.outputFiles.find((f) => f.path.endsWith('.js'))
const css = result.outputFiles.find((f) => f.path.endsWith('.css'))
if (!js) throw new Error('esbuild 没有产出 JS')
if (!js.text.includes('new Worker(')) throw new Error('单文件里没有内联 Worker，检查 inline-worker 插件')

let html = fs.readFileSync(path.join(appRoot, 'index.html'), 'utf8')

if (css) {
  const cssBlock = `    <style>\n${css.text.trim()}\n    </style>\n  </head>`
  html = html.replace('</head>', () => cssBlock)
}
const jsBlock = `<script>\n${js.text.trim()}\n    </script>`
html = html.replace('<script type="module" src="./src/main.ts"></script>', () => jsBlock)

if (html.includes('./src/main.ts')) throw new Error('入口脚本没被替换，检查 apps/toolbox/index.html')
if (!html.includes('<style>')) throw new Error('CSS 没内联进去')

html = html.replace(
  '<meta name="theme-color"',
  '<meta name="generator" content="WadeToolbox standalone" />\n    <meta name="theme-color"',
)

fs.mkdirSync(path.dirname(primaryTarget), { recursive: true })
fs.writeFileSync(primaryTarget, html, 'utf8')
const kb = (Buffer.byteLength(html, 'utf8') / 1024).toFixed(0)
console.log(`OK ${path.relative(repoRoot, primaryTarget).replace(/\\/g, '/')}  ${kb} KB`)

if (!skipSync) {
  const relMdViewer = path.relative(repoRoot, mdViewerTarget).replace(/\\/g, '/')
  try {
    fs.mkdirSync(path.dirname(mdViewerTarget), { recursive: true })
    fs.writeFileSync(mdViewerTarget, html, 'utf8')
    console.log(`OK ${relMdViewer}  ${kb} KB`)
  } catch (err) {
    const code = err && typeof err === 'object' ? err.code : ''
    if (code === 'EPERM' || code === 'EACCES' || code === 'ENOENT') {
      console.log(`SKIP ${relMdViewer}（目录不可访问，仅产出本地 standalone）`)
    } else {
      throw err
    }
  }
}
