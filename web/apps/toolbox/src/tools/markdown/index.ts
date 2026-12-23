import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { el } from '../../core/dom'
import { copy, debounce, download, toast } from '../../core/kit'
import { btn, foot, pane, toolbar } from '../../core/ui'
import { sendMenu, shareLink } from '../../core/transfer'

const SAMPLE = `# WadeToolbox

纯浏览器运行的开发者工具箱，**不上传任何数据**。

## 现在支持

| 分类 | 工具 | 说明 |
| --- | --- | --- |
| 数据 | JSON 格式化 | 高亮 + 报错定位 |
| 编码 | Base64 | 支持文件 |

> 渲染走 marked，输出前用 DOMPurify 清洗，粘进来带脚本的 HTML 也不会执行。

\`\`\`ts
export const answer = 42
\`\`\`

- [x] 离线可用
- [ ] 云同步（有意不做）
`

marked.setOptions({ gfm: true, breaks: false })

function renderHtml(md: string): string {
  const raw = marked.parse(md, { async: false })
  return DOMPurify.sanitize(raw, { USE_PROFILES: { html: true } })
}

function countMarkdownStats(md: string): { lines: number; chars: number } {
  let lines = 1
  let chars = 0
  for (let i = 0; i < md.length; i++) {
    const code = md.charCodeAt(i)
    if (code === 10) {
      lines++
    } else if (code !== 32 && code !== 9 && code !== 13 && code !== 12 && code !== 11 && code !== 160 && code !== 0x3000) {
      chars++
    }
  }
  return { lines, chars }
}

export default function render(root: HTMLElement, ctx: { src: string | null }) {
  const input = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '在这里写 Markdown，右边实时渲染…',
    style: { minHeight: '60vh' },
  })
  const preview = el('div', { class: 'md-preview', dataset: { ph: '渲染结果…' } })
  const stat = el('span', { text: '' })
  const msg = el('div', { class: 'msg' })

  let lastHtml = ''
  let lastMd: string | null = null

  /** 打印时只保留预览：global.css 里 body.printing-md 会藏掉左侧编辑框 */
  function stopPrint(): void {
    document.body.classList.remove('printing-md')
  }
  window.addEventListener('afterprint', stopPrint)

  function run(): void {
    const md = input.value
    if (md === lastMd) return
    lastMd = md
    if (!md.trim()) {
      preview.innerHTML = ''
      stat.textContent = ''
      lastHtml = ''
      return
    }
    try {
      lastHtml = renderHtml(md)
      preview.innerHTML = lastHtml
      msg.className = 'msg'
      msg.textContent = ''
      const { lines, chars } = countMarkdownStats(md)
      // 长文档上这次全量遍历代价明显，超过 200KB 就不统计节点数了
      const nodes = md.length > 200 * 1024 ? '' : ` · ${preview.querySelectorAll('*').length} 个节点`
      stat.textContent = `${lines} 行 · ${chars} 字${nodes}`
    } catch (err) {
      lastMd = null
      msg.className = 'msg err'
      msg.textContent = (err as Error).message
    }
  }

  const lazy = debounce(run, 160)
  input.addEventListener('input', lazy)
  input.addEventListener('keydown', (e) => {
    if (e.key !== 'Tab') return
    e.preventDefault()
    const start = input.selectionStart
    const end = input.selectionEnd
    if (e.shiftKey) {
      // Shift+Tab：删掉光标前最多两个空格；前面不是空格就什么都不做
      let n = 0
      while (n < 2 && start - n - 1 >= 0 && input.value[start - n - 1] === ' ') n++
      if (!n) return
      input.setRangeText('', start - n, start, 'start')
      input.setSelectionRange(start - n, end - n)
    } else {
      // Tab：插入两个空格，光标落在空格后面
      input.setRangeText('  ', start, end, 'end')
      input.setSelectionRange(start + 2, start + 2)
    }
    lazy()
  })

  const bar = toolbar(
    btn('示例', () => {
      lazy.cancel()
      input.value = SAMPLE
      run()
    }, 'ghost'),
    btn('清空', () => {
      lazy.cancel()
      input.value = ''
      run()
      input.focus()
    }, 'ghost'),
    el('span', { class: 'spacer' }),
    btn('复制 HTML', () => copy(lastHtml, 'HTML 已复制')),
    btn('复制 Markdown', () => copy(input.value, 'Markdown 已复制')),
    btn('分享链接', () => shareLink('markdown', input.value)),
    btn('下载 .html', () => {
      if (!lastHtml) return toast('先写点东西')
      const page = `<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><title>Markdown</title><style>body{max-width:760px;margin:40px auto;padding:0 20px;font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif;line-height:1.7;color:#101828}pre{background:#f6f7f9;padding:12px;border-radius:8px;overflow:auto}code{font-family:Consolas,monospace}table{border-collapse:collapse}td,th{border:1px solid #e4e7ec;padding:6px 10px}</style></head><body>${lastHtml}</body></html>`
      download('markdown.html', page, 'text/html;charset=utf-8')
    }),
    sendMenu(['html', 'markdown'], () => lastHtml || input.value),
  )

  const inputPane = pane('Markdown', input, { foot: foot(stat) })
  const previewPane = pane('预览', preview, {
    actions: [
      btn('打印 / 存 PDF', () => {
        document.body.classList.add('printing-md')
        window.print()
        // 个别浏览器不触发 afterprint，兜底把类去掉（打印样式只在 @media print 生效，去掉无副作用）
        setTimeout(stopPrint, 1000)
      }, 'ghost'),
    ],
  })

  root.append(msg, bar, el('div', { class: 'panes' }, inputPane, previewPane))

  if (ctx.src) {
    input.value = ctx.src
    run()
  } else {
    input.focus()
  }

  return () => {
    window.removeEventListener('afterprint', stopPrint)
    lazy.cancel()
  }
}
