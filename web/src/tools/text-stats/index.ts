import { el } from '../../core/dom'
import { copy, download } from '../../core/kit'
import { btn, foot, pane, toolbar } from '../../core/ui'
import { sendMenu } from '../../core/transfer'

type Op = 'none' | 'dedupe' | 'sort' | 'sortDesc' | 'reverse' | 'noBlank' | 'number' | 'trim'

const OPS: Array<{ id: Op; label: string }> = [
  { id: 'dedupe', label: '去重' },
  { id: 'sort', label: '升序' },
  { id: 'sortDesc', label: '降序' },
  { id: 'reverse', label: '反转行序' },
  { id: 'noBlank', label: '去空行' },
  { id: 'number', label: '加行号' },
  { id: 'trim', label: '去首尾空格' },
]

function transform(text: string, op: Op): string {
  const lines = text.split('\n')
  switch (op) {
    case 'dedupe':
      return Array.from(new Set(lines)).join('\n')
    case 'sort':
      return [...lines].sort((a, b) => a.localeCompare(b, 'zh-CN')).join('\n')
    case 'sortDesc':
      return [...lines].sort((a, b) => b.localeCompare(a, 'zh-CN')).join('\n')
    case 'reverse':
      return [...lines].reverse().join('\n')
    case 'noBlank':
      return lines.filter((l) => l.trim() !== '').join('\n')
    case 'number':
      return lines.map((l, i) => `${String(i + 1).padStart(String(lines.length).length, ' ')}  ${l}`).join('\n')
    case 'trim':
      return lines.map((l) => l.trim()).join('\n')
    default:
      return text
  }
}

/** 字素 / 分词器缓存：Intl.Segmenter 构造一次就够，别每次统计都新建 */
const segmenters = new Map<string, Intl.Segmenter | null>()

function segmenter(granularity: 'grapheme' | 'word'): Intl.Segmenter | null {
  const cached = segmenters.get(granularity)
  if (cached !== undefined) return cached
  let made: Intl.Segmenter | null = null
  try {
    if (typeof Intl.Segmenter === 'function') made = new Intl.Segmenter('zh', { granularity })
  } catch {
    made = null
  }
  segmenters.set(granularity, made)
  return made
}

/** 字符数按字素算：😀 是 1 个，👨‍👩‍👧‍👦 也是 1 个，而不是 UTF-16 的 2 / 11 */
export function charCount(text: string): number {
  const seg = segmenter('grapheme')
  if (!seg) return Array.from(text).length
  return Array.from(seg.segment(text)).length
}

export function analyze(text: string): Array<[string, string]> {
  // 逐码点判断：UTF-16 的 length 会把 emoji、扩展区汉字（𠀀）算错
  const chars = Array.from(text)
  const lines = text ? text.split('\n').length : 0
  const words = text.trim() ? text.trim().split(/\s+/).length : 0
  const cjk = chars.filter((c) => /\p{Script=Han}/u.test(c)).length
  const latin = chars.filter((c) => /[A-Za-z]/.test(c)).length
  const digits = chars.filter((c) => /\d/.test(c)).length
  // 只认 Unicode 标点：emoji、é 这类既不是标点也不是 ASCII 字母，别被「非 \w」的老写法算进去
  const punct = chars.filter((c) => /\p{P}/u.test(c)).length
  const bytes = new Blob([text]).size
  return [
    ['字符（含空格）', charCount(text).toLocaleString('en-US')],
    ['字符（不含空白）', charCount(text.replace(/\s/g, '')).toLocaleString('en-US')],
    ['行数', lines.toLocaleString('en-US')],
    ['词数（按空白切）', words.toLocaleString('en-US')],
    ['汉字', cjk.toLocaleString('en-US')],
    ['英文字母', latin.toLocaleString('en-US')],
    ['数字', digits.toLocaleString('en-US')],
    ['标点', punct.toLocaleString('en-US')],
    ['字节（UTF-8）', `${bytes.toLocaleString('en-US')} B`],
  ]
}

/**
 * 词频统计：中文交给 Intl.Segmenter 分词（单字词也计入），英文按词切。
 * 没有 Segmenter 时退回老的粗切分：单字词会丢、无空格长句整段算一个词（UI 里会注明）。
 */
export function topWords(text: string, limit = 12): { top: Array<[string, number]>; segmented: boolean } {
  const map = new Map<string, number>()
  const add = (word: string) => {
    const key = word.toLowerCase()
    map.set(key, (map.get(key) ?? 0) + 1)
  }
  const seg = segmenter('word')
  if (seg) {
    for (const part of seg.segment(text.toLowerCase())) {
      if (!part.isWordLike) continue
      add(part.segment)
    }
  } else {
    for (const t of text.toLowerCase().match(/[a-z0-9']+|[\u4e00-\u9fa5]{2,}/g) ?? []) add(t)
  }
  const top = [...map.entries()].sort((a, b) => b[1] - a[1]).slice(0, limit)
  return { top, segmented: !!seg }
}

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  const input = el('textarea', { class: 'ta', spellcheck: false, placeholder: '粘贴要统计 / 整理的文本…' })
  const out = el('pre', { class: 'out', dataset: { ph: '点上面的操作按钮，结果出现在这里…' } })
  const statsHost = el('div', { class: 'stat-grid', style: { marginBottom: '12px' } })
  const freqHost = el('div', { style: { marginTop: '12px' } })
  const statFoot = el('span', { text: '' })
  let current = ''

  function refreshStats(): void {
    const text = input.value
    statsHost.innerHTML = ''
    for (const [k, v] of analyze(text)) {
      statsHost.append(el('div', { class: 'stat' }, el('b', { text: v }), el('span', { text: k })))
    }
    statFoot.textContent = `${charCount(text).toLocaleString('en-US')} 字符`

    freqHost.innerHTML = ''
    const { top, segmented } = topWords(text)
    if (!top.length) return
    // 没有 Segmenter 时说清楚退化成了什么统计口径，别让人以为词频是准的
    if (!segmented) {
      freqHost.append(el('div', { class: 'hint', style: { marginBottom: '6px' }, text: '当前环境不支持 Intl.Segmenter，中文按连续汉字粗切：单字词不计、长句会整段算一个词' }))
    }
    const table = el('table', { class: 'data' })
    table.append(el('thead', null, el('tr', null, el('th', { text: '词' }), el('th', { text: '次数' }))))
    table.append(el('tbody', null, ...top.map(([w, n]) => el('tr', null, el('td', { class: 'k', text: w }), el('td', { class: 'v', text: String(n) })))))
    freqHost.append(el('div', { class: 'group-title', text: '词频 Top 12' }), el('div', { class: 'table-wrap' }, table))
  }

  function apply(op: Op): void {
    current = transform(input.value, op)
    out.textContent = current
  }

  const opButtons = OPS.map((o) => btn(o.label, () => apply(o.id)))

  const inputPane = pane('输入', input, { foot: foot(statFoot) })
  const outPane = pane('输出', out, {
    actions: [
      btn('复制', () => copy(current || out.textContent || '')),
      sendMenu(['text'], () => current || out.textContent || ''),
      btn('下载', () => {
        if (!current) return
        download('text.txt', current)
      }, 'ghost'),
    ],
  })

  input.addEventListener('input', refreshStats)

  root.append(
    statsHost,
    toolbar(...opButtons, el('span', { class: 'spacer' }), btn('清空', () => {
      input.value = ''
      out.textContent = ''
      current = ''
      refreshStats()
      input.focus()
    }, 'ghost')),
    el('div', { class: 'panes' }, inputPane, outPane),
    freqHost,
  )

  if (ctx.src) {
    input.value = ctx.src
  }
  refreshStats()
  input.focus()
}
