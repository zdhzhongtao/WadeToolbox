import { el } from '../../core/dom'
import { highlightJSON, jsonErrorPosition } from '../../core/highlight'
import { copy, countLines, debounce, download, fmtBytes, toast, utf8ByteLength } from '../../core/kit'
import { sendMenu } from '../../core/transfer'
import { btn, check, foot, pane, seg, toolbar } from '../../core/ui'

const SAMPLE = JSON.stringify({
  name: 'WadeToolbox',
  version: '0.1.0',
  private: true,
  tools: [
    { id: 'json-format', name: 'JSON 格式化' },
    { id: 'regex', name: '正则测试' },
  ],
  author: { name: 'wade', site: null },
  stars: 1280,
})

function sortDeep(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortDeep)
  if (value && typeof value === 'object') {
    const src = value as Record<string, unknown>
    const out: Record<string, unknown> = {}
    for (const key of Object.keys(src).sort()) out[key] = sortDeep(src[key])
    return out
  }
  return value
}

export default function render(root: HTMLElement, ctx?: { src: string | null; params?: URLSearchParams }): () => void {
  let indent: 2 | 4 | '\t' = 2
  let sortKeys = false
  let lastGood = ''
  /** 当前输出形态：压缩过后再改缩进、改输入，应该还是压缩，不能自己跳回格式化 */
  let mode: 'pretty' | 'minify' = 'pretty'

  const input = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '在这里粘贴 JSON，或点「示例」…',
  })

  const out = el('pre', { class: 'out', dataset: { ph: '格式化结果会出现在这里…' } })

  const msg = el('div', { class: 'msg' })
  const inFoot = el('span', { text: '0 字符' })
  const outFoot = el('span', { text: '' })

  function fail(text: string): void {
    // 输入不合法就把上次成功的输出作废，否则「复制」会拿到上一份内容
    lastGood = ''
    // V8 对最常见的错误（多逗号、缺值）不给 position，core 里统一处理这几类消息
    const at = jsonErrorPosition(text, input.value)
    const where = at ? `第 ${at.line} 行第 ${at.col} 列 — ` : ''
    msg.className = 'msg err'
    msg.textContent = where + text
    out.innerHTML = ''
    outFoot.textContent = ''
  }

  function run(next?: 'pretty' | 'minify'): void {
    if (next) mode = next
    const text = input.value.trim()
    inFoot.textContent = `${input.value.length} 字符`

    if (!text) {
      out.innerHTML = ''
      msg.className = 'msg'
      msg.textContent = ''
      outFoot.textContent = ''
      lastGood = ''
      return
    }

    try {
      const data: unknown = JSON.parse(text)
      const payload = sortKeys ? sortDeep(data) : data
      const final =
        mode === 'minify'
          ? JSON.stringify(payload)
          : JSON.stringify(payload, null, indent === '\t' ? '\t' : indent)
      out.innerHTML = highlightJSON(final)
      msg.className = 'msg'
      msg.textContent = ''
      lastGood = final
      outFoot.textContent = `${mode === 'minify' ? '已压缩' : '已格式化'} · ${countLines(final)} 行 · ${final.length} 字符 · ${fmtBytes(utf8ByteLength(final))}`
    } catch (err) {
      fail((err as Error).message)
    }
  }

  const lazyRun = debounce(() => run(), 220)

  input.addEventListener('input', lazyRun)
  input.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault()
      lazyRun.cancel()
      run()
    }
  })

  const indentSeg = seg<2 | 4 | '\t'>(
    [
      { label: '2 空格', value: 2 },
      { label: '4 空格', value: 4 },
      { label: 'Tab', value: '\t' },
    ],
    2,
    (v) => {
      indent = v
      run()
    },
  )

  const sortBox = check('键名排序', false, (v) => {
    sortKeys = v
    run()
  })

  const modeSeg = seg<'pretty' | 'minify'>(
    [
      { label: '格式化', value: 'pretty' },
      { label: '压缩', value: 'minify' },
    ],
    'pretty',
    (v) => setMode(v),
  )

  /** 外部改模式时，把 seg 的高亮也带上，并把只对格式化有意义的控件灰掉 */
  function setMode(next: 'pretty' | 'minify'): void {
    mode = next
    modeSeg.set(next)
    const min = next === 'minify'
    indentSeg.querySelectorAll('button').forEach((b) => {
      ;(b as HTMLButtonElement).disabled = min
      b.title = min ? '压缩不带缩进' : ''
    })
    const sortInput = sortBox.querySelector('input')
    if (sortInput) {
      sortInput.disabled = min
      sortBox.title = min ? '压缩不分行，排序后看不出差别' : ''
    }
    run()
  }

  const bar = toolbar(
    modeSeg,
    indentSeg,
    sortBox,
    el('span', { class: 'spacer' }),
    btn('示例', () => {
      input.value = SAMPLE
      indent = 2
      sortKeys = false
      setMode('pretty')
    }, 'ghost'),
    btn('清空', () => {
      input.value = ''
      run()
    }, 'ghost'),
  )

  const inputPane = pane('输入', input, { foot: foot(inFoot) })

  const outPane = pane('输出', out, {
    actions: [
      btn('复制', () => copy(lastGood || out.textContent || '')),
      btn('下载', () => {
        if (!lastGood) return toast('还没有合法 JSON')
        download('formatted.json', lastGood, 'application/json;charset=utf-8')
      }),
      sendMenu(['json'], () => lastGood),
    ],
    foot: foot(outFoot),
  })

  root.append(msg, bar, el('div', { class: 'panes' }, inputPane, outPane))

  const wantMinify = ctx?.params?.get('mode') === 'minify'
  if (ctx?.src) {
    input.value = ctx.src
    if (wantMinify) setMode('minify')
    else run()
  } else {
    if (wantMinify) setMode('minify')
    input.focus()
  }

  return () => lazyRun.cancel()
}
