import { el } from '../../core/dom'
import { debounce } from '../../core/kit'
import { btn, check, foot, pane, toolbar } from '../../core/ui'

interface Op {
  type: 'same' | 'add' | 'del'
  text: string
  ln: number
}

const MAX_CELLS = 4_000_000

function diffLines(a: string[], b: string[], aOffset = 0, bOffset = 0): Op[] {
  const n = a.length
  const m = b.length
  const w = m + 1
  const dp = new Uint32Array((n + 1) * w)

  for (let i = n - 1; i >= 0; i--) {
    const row = i * w
    const nextRow = (i + 1) * w
    const ai = a[i]
    for (let j = m - 1; j >= 0; j--) {
      dp[row + j] = ai === b[j] ? dp[nextRow + j + 1] + 1 : Math.max(dp[nextRow + j], dp[row + j + 1])
    }
  }

  const ops: Op[] = []
  let i = 0
  let j = 0
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      ops.push({ type: 'same', text: a[i] as string, ln: bOffset + j + 1 })
      i++
      j++
    } else if (dp[(i + 1) * w + j] >= dp[i * w + j + 1]) {
      ops.push({ type: 'del', text: a[i] as string, ln: aOffset + i + 1 })
      i++
    } else {
      ops.push({ type: 'add', text: b[j] as string, ln: bOffset + j + 1 })
      j++
    }
  }
  while (i < n) {
    ops.push({ type: 'del', text: a[i++] as string, ln: aOffset + i })
  }
  while (j < m) {
    ops.push({ type: 'add', text: b[j++] as string, ln: bOffset + j })
  }
  return ops
}

export default function render(root: HTMLElement, ctx: { src: string | null }) {
  let ignoreCase = false
  let trimLine = false

  const left = el('textarea', { class: 'ta', spellcheck: false, placeholder: '原始文本（旧）…' })
  const right = el('textarea', { class: 'ta', spellcheck: false, placeholder: '对照文本（新）…' })
  const view = el('div', { class: 'diff-view' })
  const msg = el('div', { class: 'msg' })
  const stat = el('span', { text: '' })

  function norm(line: string): string {
    let s = line
    if (trimLine) s = s.trim()
    if (ignoreCase) s = s.toLowerCase()
    return s
  }

  function run(): void {
    view.innerHTML = ''
    msg.className = 'msg'
    msg.textContent = ''
    stat.textContent = ''

    const aRaw = left.value
    const bRaw = right.value
    if (!aRaw && !bRaw) return

    const a = aRaw.split('\n')
    const b = bRaw.split('\n')
    const needNorm = trimLine || ignoreCase
    const na = needNorm ? a.map(norm) : a
    const nb = needNorm ? b.map(norm) : b

    // 先剥掉首尾完全相同的公共行，只在真正有差异的中间段建 LCS DP 矩阵
    const totalA = na.length
    const totalB = nb.length
    let prefix = 0
    const minLen = Math.min(totalA, totalB)
    while (prefix < minLen && na[prefix] === nb[prefix]) prefix++

    let suffix = 0
    while (
      suffix < totalA - prefix &&
      suffix < totalB - prefix &&
      na[totalA - 1 - suffix] === nb[totalB - 1 - suffix]
    ) {
      suffix++
    }

    const midA = totalA - prefix - suffix
    const midB = totalB - prefix - suffix

    if (midA * midB > MAX_CELLS) {
      msg.className = 'msg warn'
      msg.textContent = `差异区间行数太多（${midA} × ${midB}），逐行比对会卡住浏览器，先拆分一下再比。`
      return
    }

    const ops: Op[] = []
    for (let k = 0; k < prefix; k++) {
      ops.push({ type: 'same', text: na[k] as string, ln: k + 1 })
    }
    if (midA > 0 || midB > 0) {
      const midOps = diffLines(
        na.slice(prefix, totalA - suffix),
        nb.slice(prefix, totalB - suffix),
        prefix,
        prefix,
      )
      for (const op of midOps) ops.push(op)
    }
    for (let k = 0; k < suffix; k++) {
      const bIdx = totalB - suffix + k
      ops.push({ type: 'same', text: nb[bIdx] as string, ln: bIdx + 1 })
    }

    let added = 0
    let removed = 0
    let same = 0

    const frag = document.createDocumentFragment()
    for (const op of ops) {
      if (op.type === 'add') added++
      else if (op.type === 'del') removed++
      else same++

      const row = el(
        'div',
        { class: `diff-row${op.type === 'same' ? '' : op.type === 'add' ? ' ins' : ' del'}` },
        el('span', { class: 'sign', text: op.type === 'add' ? '+' : op.type === 'del' ? '−' : '' }),
        el('span', { class: 'ln', text: String(op.ln) }),
        el('span', { text: op.text === '' ? '\u00A0' : op.text }),
      )
      frag.append(row)
    }
    view.append(frag)

    stat.textContent = `+${added} 行 / −${removed} 行 / 相同 ${same} 行`
    if (added === 0 && removed === 0) {
      msg.className = 'msg ok'
      msg.textContent = '两边内容一致'
    }
  }

  const lazy = debounce(run, 260)
  left.addEventListener('input', lazy)
  right.addEventListener('input', lazy)

  const bar = toolbar(
    check('忽略大小写', false, (v) => {
      ignoreCase = v
      run()
    }),
    check('忽略行首尾空白', false, (v) => {
      trimLine = v
      run()
    }),
    el('span', { class: 'spacer' }),
    btn('交换两侧', () => {
      const tmp = left.value
      left.value = right.value
      right.value = tmp
      run()
    }, 'ghost'),
    btn('清空', () => {
      left.value = ''
      right.value = ''
      run()
    }, 'ghost'),
  )

  root.append(
    msg,
    bar,
    el(
      'div',
      { class: 'panes' },
      pane('原始文本', left, { foot: foot(el('span', { text: '旧版本' })) }),
      pane('对照文本', right, { foot: foot(el('span', { text: '新版本' })) }),
    ),
    el('div', { class: 'card-box', style: { marginTop: '12px', padding: '0', overflow: 'hidden' } }, view),
    el('div', { class: 'row', style: { marginTop: '8px' } }, stat),
  )
  // 从「发送到…」过来的内容放左侧，并立刻比一次
  if (ctx.src) {
    left.value = ctx.src
    run()
  }
  left.focus()
  return () => lazy.cancel()
}
