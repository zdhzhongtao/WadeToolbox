import { el, escapeHtml } from '../../core/dom'
import { copy, debounce } from '../../core/kit'
import { btn, foot, pane, toolbar } from '../../core/ui'
import { createWorkerChannel, WorkerTimeoutError } from '../../core/worker'
import type { WorkerChannel } from '../../core/worker'
import { BUDGET_MS, MAX_BODY, MAX_MATCHES, collectMatches, runMatch } from './match'
import type { MatchResult } from './match'
import RegexWorker from './regex.worker?worker&inline'

// 老位置还能拿到它（验证脚本在用）
export { collectMatches }
export type { MatchHit } from './match'

const FLAGS = ['g', 'i', 'm', 's', 'u', 'y']

const PRESETS: Array<{ label: string; pattern: string; flags: string }> = [
  { label: '邮箱', pattern: '[\\w.%+-]+@[\\w.-]+\\.[A-Za-z]{2,}', flags: 'gi' },
  { label: '手机号（中国）', pattern: '1[3-9]\\d{9}', flags: 'g' },
  { label: '网址', pattern: 'https?://[\\w.-]+(?:/[\\w./?%&=#-]*)?', flags: 'gi' },
  { label: 'IPv4', pattern: '\\b(?:\\d{1,3}\\.){3}\\d{1,3}\\b', flags: 'g' },
  { label: '日期 YYYY-MM-DD', pattern: '\\d{4}-\\d{2}-\\d{2}', flags: 'g' },
  { label: 'HTML 标签', pattern: '</?[a-zA-Z][^>]*>', flags: 'g' },
  { label: '中文字符', pattern: '[\\u4e00-\\u9fa5]', flags: 'g' },
  { label: '重复空白', pattern: '\\s+', flags: 'g' },
]

const FLAG_TITLES: Record<string, string> = {
  g: 'g 全局匹配',
  i: 'i 忽略大小写',
  m: 'm 多行模式',
  s: 's 让 . 匹配换行',
  u: 'u Unicode 模式',
  y: 'y 粘性匹配',
}

/**
 * 单次请求的硬超时。match.ts 内部已经有 100ms 时间预算，正常情况下远用不到；
 * 这里的 800ms 只是为了兜住「单次 exec 就出不来」的灾难性回溯 —— 那种情况下
 * Worker 线程自己已经卡死，只能由主线程 terminate() 掉。
 */
const WORKER_TIMEOUT_MS = 800

/** Worker 超时被杀时补上的结果 */
type Outcome = MatchResult & { killed?: boolean }

export default function render(root: HTMLElement, ctx: { src: string | null }): (() => void) | void {
  /** 懒创建：不动手就不起 Worker */
  let channel: WorkerChannel | null = createWorkerChannel(() => new RegexWorker())
  /** 请求序号：只有最新一次的结果才允许上屏 */
  let seq = 0

  const activeFlags = new Set<string>(['g'])

  const patternInput = el('input', {
    class: 'inp',
    type: 'text',
    spellcheck: false,
    style: { flex: '1', minWidth: '220px' },
    placeholder: '正则表达式，不用写两侧的斜杠。例：\\d{3}-\\d{4}',
  })

  const text = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '在这里放入要被匹配的文本…',
  })

  const highlightBox = el('div', { class: 'mark-box', dataset: { ph: '填好正则和文本，匹配处会在这里高亮…' } })
  const groupHost = el('div')
  const groupCard = el('div', { class: 'card-box', style: { marginTop: '12px', display: 'none' } }, groupHost)
  const replaceIn = el('input', { class: 'inp', type: 'text', style: { flex: '1' }, placeholder: '替换成什么？可以用 $1 / $& / $<name>' })
  const replaceOut = el('div', { class: 'mark-box', style: { display: 'none' } })
  const msg = el('div', { class: 'msg' })
  const stat = el('span', { text: '' })

  function flags(): string {
    return FLAGS.filter((f) => activeFlags.has(f)).join('')
  }

  /**
   * 交给 Worker 算；Worker 用不了就退回同步实现（同步那条自己有时间预算，
   * 最坏情况是主线程被卡 100ms 左右，但不会像以前那样卡到用户关标签页）。
   */
  async function ask(req: { source: string; flags: string; body: string; replace?: string }): Promise<Outcome> {
    if (channel) {
      try {
        return await channel.request<MatchResult>(req, WORKER_TIMEOUT_MS)
      } catch (err) {
        if (err instanceof WorkerTimeoutError) return { matches: [], aborted: 'time', killed: true }
        // 建不起来 / 崩了：本次及以后都走同步
        channel.dispose()
        channel = null
      }
    }
    return runMatch(req)
  }

  function clearAll(): void {
    highlightBox.innerHTML = ''
    groupHost.innerHTML = ''
    groupCard.style.display = 'none'
    stat.textContent = ''
    msg.className = 'msg'
    msg.textContent = ''
  }

  function paint(res: Outcome, body: string, truncated: boolean): void {
    if (res.aborted === 'risky') {
      replaceOut.style.display = 'none'
      msg.className = 'msg err'
      msg.textContent = '表达式含嵌套量词（如 (a+)+），可能回溯爆炸，已中止匹配；改写成不会重复匹配同一段文字的形式再试'
      stat.textContent = '已中止'
      highlightBox.innerHTML = escapeHtml(body)
      return
    }

    // ---- 高亮 ----
    let html = ''
    let last = 0
    for (const hit of res.matches) {
      html += escapeHtml(body.slice(last, hit.index))
      const shown = hit.value === '' ? '∅' : escapeHtml(hit.value)
      html += `<mark class="hit">${shown}</mark>`
      last = hit.index + hit.value.length
    }
    html += escapeHtml(body.slice(last))
    highlightBox.innerHTML = html || '<span class="hint">（没有内容）</span>'

    if (res.killed) stat.textContent = '已强制中止'
    else if (res.aborted === 'time') stat.textContent = `${res.matches.length} 处匹配后超时中止`
    else if (res.matches.length) stat.textContent = `${res.matches.length} 处匹配${res.aborted === 'count' ? `（已截断到 ${MAX_MATCHES}）` : ''}`
    else stat.textContent = '没有匹配'

    if (res.killed) {
      msg.className = 'msg err'
      msg.textContent = `这个表达式在 ${WORKER_TIMEOUT_MS}ms 内没跑完（典型的灾难性回溯），已强制中止。页面没有被卡住，改表达式再试`
    } else if (res.aborted === 'time') {
      msg.className = 'msg err'
      msg.textContent = `表达式可能回溯爆炸，已中止（超过 ${BUDGET_MS}ms 时间预算）`
    } else if (truncated) {
      msg.className = 'msg warn'
      msg.textContent = `文本超过 ${MAX_BODY.toLocaleString('en-US')} 字符，只匹配了前面这部分`
    }

    // ---- 捕获组 ----
    if (res.matches.length) {
      groupCard.style.display = ''
      const rows = res.matches.slice(0, 200).map((hit, i) => {
        const groupText = hit.groups.length
          ? hit.groups.map((g, gi) => `$${gi + 1}=${g}`).join('  ')
          : '—'
        return el(
          'tr',
          null,
          el('td', { class: 'k', text: `#${i + 1}` }),
          el('td', { class: 'v', text: hit.value || '（空）' }),
          el('td', { class: 'v', text: String(hit.index) }),
          el('td', { class: 'v', text: groupText }),
        )
      })
      groupHost.append(
        el(
          'table',
          { class: 'data' },
          el(
            'thead',
            null,
            el('tr', null, el('th', { text: '序' }), el('th', { text: '匹配内容' }), el('th', { text: '起始位置' }), el('th', { text: '分组' })),
          ),
          el('tbody', null, ...rows),
        ),
      )
    }

    // ---- 替换预览（由 Worker 一起算好，主线程不再跑一遍正则）----
    if (typeof res.replaced === 'string') {
      replaceOut.style.display = ''
      replaceOut.textContent = res.replaced
    } else {
      replaceOut.style.display = 'none'
    }
  }

  function run(): void {
    clearAll()

    const source = patternInput.value
    const replace = replaceIn.value || undefined
    let body = text.value
    let truncated = false

    if (!source) {
      replaceOut.style.display = 'none'
      if (text.value.trim()) highlightBox.innerHTML = escapeHtml(text.value)
      return
    }

    try {
      // 只做语法校验；真正的匹配交给 Worker（那里会重新构造同样的正则）
      void new RegExp(source, flags())
    } catch (err) {
      msg.className = 'msg err'
      msg.textContent = `正则写法有误：${(err as Error).message}`
      return
    }

    // 超长文本先截断：正则耗时随长度非线性增长，200KB 已经足够测表达式了
    if (body.length > MAX_BODY) {
      body = body.slice(0, MAX_BODY)
      truncated = true
    }

    const my = ++seq
    void ask({ source, flags: flags(), body, replace }).then((res) => {
      // 期间又改过输入就丢弃这次结果
      if (my !== seq) return
      paint(res, body, truncated)
    })
  }

  /** 打字走防抖；点按钮/示例/开关立刻跑（先取消挂起的那次，避免跑两遍） */
  const lazyRun = debounce(run, 120)
  const runNow = (): void => {
    lazyRun.cancel()
    run()
  }

  patternInput.addEventListener('input', lazyRun)
  text.addEventListener('input', lazyRun)
  replaceIn.addEventListener('input', lazyRun)

  const flagBtns = new Map<string, HTMLButtonElement>()
  const flagBoxes = el('div', { class: 'seg' })
  for (const f of FLAGS) {
    const b = el('button', {
      class: activeFlags.has(f) ? 'on' : '',
      text: f,
      title: FLAG_TITLES[f] ?? f,
      onclick: () => {
        if (activeFlags.has(f)) {
          activeFlags.delete(f)
          b.classList.remove('on')
        } else {
          activeFlags.add(f)
          b.classList.add('on')
        }
        runNow()
      },
    })
    flagBtns.set(f, b)
    flagBoxes.append(b)
  }

  const presetBox = el('div', { class: 'row', style: { marginBottom: '12px', gap: '6px' } })
  presetBox.append(el('span', { class: 'hint', text: '常用：' }))
  for (const p of PRESETS) {
    presetBox.append(
      btn(p.label, () => {
        patternInput.value = p.pattern
        activeFlags.clear()
        for (const f of p.flags) activeFlags.add(f)
        // 同步开关状态
        for (const [f, b] of flagBtns) b.classList.toggle('on', activeFlags.has(f))
        runNow()
      }, 'ghost'),
    )
  }

  const bar = toolbar(
    el('span', { class: 'hint', text: '/' }),
    patternInput,
    el('span', { class: 'hint', text: '/' }),
    flagBoxes,
    el('span', { class: 'spacer' }),
    btn('清空', () => {
      patternInput.value = ''
      text.value = ''
      replaceIn.value = ''
      runNow()
    }, 'ghost'),
  )

  root.append(
    msg,
    bar,
    presetBox,
    el(
      'div',
      { class: 'panes' },
      pane('测试文本', text, { actions: [btn('复制', () => copy(text.value))] }),
      pane('匹配高亮', highlightBox, { foot: foot(stat) }),
    ),
    el('div', { class: 'card-box', style: { marginTop: '12px' } }, el('div', { class: 'hint', style: { marginBottom: '8px' }, text: '替换预览' }), el('div', { class: 'row', style: { marginBottom: '10px' } }, replaceIn), replaceOut),
    groupCard,
  )
  // 接力进来的文本先填进测试框，再跑一次（此时正则可能还是空的，那就只做纯文本展示）
  if (ctx.src) {
    text.value = ctx.src
    runNow()
  }
  patternInput.focus()

  return () => {
    lazyRun.cancel()
    // 序号 +1：在途结果回来后会被丢弃，不会往已卸载的节点上写
    seq++
    channel?.dispose()
    channel = null
  }
}
