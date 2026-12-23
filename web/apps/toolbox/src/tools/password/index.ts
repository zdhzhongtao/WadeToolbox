import { compare, genSalt, hash, truncates } from 'bcryptjs'
import { el } from '../../core/dom'
import { copy } from '../../core/kit'
import type { ToolCtx } from '../../core/types'
import { btn, check, foot, pane } from '../../core/ui'
import { createWorkerChannel, WorkerTimeoutError } from '../../core/worker'
import type { WorkerChannel } from '../../core/worker'
import BcryptWorker from './bcrypt.worker?worker&inline'

/** Bcrypt 是故意慢的：12 轮在低端机上可能要上秒，给足余量 */
const BCRYPT_TIMEOUT_MS = 20_000

const LOWER = 'abcdefghijklmnopqrstuvwxyz'
const UPPER = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'
const DIGITS = '0123456789'
const SYMBOLS = '!@#$%^&*()-_=+[]{};:,.?/'
const AMBIGUOUS = /[Il1O0o]/g

type Tab = 'gen' | 'strength' | 'bcrypt'

function pick(pool: string, count: number): string[] {
  const out: string[] = []
  const max = Math.floor(256 / pool.length) * pool.length
  while (out.length < count) {
    const bytes = crypto.getRandomValues(new Uint8Array(count * 2))
    for (const b of bytes) {
      if (b >= max) continue
      out.push(pool[b % pool.length])
      if (out.length === count) break
    }
  }
  return out
}

/**
 * 每条密码先给每个勾选的字符类各取 1 个，剩下的从合集里补，最后打乱。
 * 只从合集随机取的话，长度 4 时有 92.8% 的概率至少缺一类，很多站点会拒。
 */
function pickPassword(groups: string[], length: number): string {
  const all = groups.join('')
  const must = groups.slice(0, Math.min(groups.length, length)).map((g) => pick(g, 1)[0])
  const rest = pick(all, Math.max(0, length - must.length))
  return shuffle([...must, ...rest]).join('')
}

function shuffle(list: string[]): string[] {
  const arr = [...list]
  for (let i = arr.length - 1; i > 0; i--) {
    const j = crypto.getRandomValues(new Uint32Array(1))[0] % (i + 1)
    ;[arr[i], arr[j]] = [arr[j], arr[i]]
  }
  return arr
}

function entropyBits(pool: number, length: number): number {
  return pool > 1 ? Math.round(length * Math.log2(pool)) : 0
}

export default function render(root: HTMLElement, ctx: ToolCtx): (() => void) | void {
  let tab: Tab = 'gen'
  // 「发送到…」送进来的内容当作待评估的密码，直接切到强度评估
  let incoming: string | null = ctx.src
  if (incoming !== null) tab = 'strength'
  const msg = el('div', { class: 'msg' })
  const tabs = el('div', { class: 'tabs' })
  const body = el('div')

  /**
   * Bcrypt 放 Worker 里跑：它是刻意设计成慢的算法，12 轮在主线程上就是一次可见的卡顿。
   * Worker 建不起来（CSP / 老浏览器）时退回库自带的异步版本 ——
   * 那条路径内部每 ~100ms 会让出一次，虽然不如 Worker 干净，但也不会长时间僵住。
   */
  let bcryptChannel: WorkerChannel | null = createWorkerChannel(() => new BcryptWorker())

  async function bcryptHash(text: string, rounds: number): Promise<string> {
    if (bcryptChannel) {
      try {
        return await bcryptChannel.request<string>({ kind: 'hash', text, rounds }, BCRYPT_TIMEOUT_MS)
      } catch (err) {
        if (err instanceof WorkerTimeoutError) throw new Error('哈希算太久了，已中止；把轮数调低一点再试')
        bcryptChannel.dispose()
        bcryptChannel = null
      }
    }
    const salt = await genSalt(rounds)
    return hash(text, salt)
  }

  async function bcryptCompare(text: string, hashed: string): Promise<boolean> {
    if (bcryptChannel) {
      try {
        return await bcryptChannel.request<boolean>({ kind: 'compare', text, hash: hashed }, BCRYPT_TIMEOUT_MS)
      } catch (err) {
        if (err instanceof WorkerTimeoutError) throw new Error('校验算太久了，已中止')
        bcryptChannel.dispose()
        bcryptChannel = null
      }
    }
    return compare(text, hashed)
  }

  const TABS: Array<{ id: Tab; label: string }> = [
    { id: 'gen', label: '随机密码' },
    { id: 'strength', label: '强度评估' },
    { id: 'bcrypt', label: 'Bcrypt' },
  ]

  /* ---------------- 生成器 ---------------- */

  function genView(): void {
    body.innerHTML = ''
    let length = 20
    let count = 5
    let useLower = true
    let useUpper = true
    let useDigits = true
    let useSymbols = true
    let excludeAmbiguous = false

    const lenInput = el('input', { class: 'inp w-sm', type: 'number', min: '4', max: '128', value: String(length) })
    const countInput = el('input', { class: 'inp w-sm', type: 'number', min: '1', max: '50', value: String(count) })
    const out = el('pre', { class: 'out', dataset: { ph: '点「生成」…' }, style: { minHeight: '180px' } })
    const stat = el('span', { text: '' })
    let list: string[] = []

    /** 勾选的字符类；排除易混淆字符后仍要保持「类」的边界，生成时才能每类都覆盖 */
    const groups = (): string[] => {
      const list: string[] = []
      if (useLower) list.push(LOWER)
      if (useUpper) list.push(UPPER)
      if (useDigits) list.push(DIGITS)
      if (useSymbols) list.push(SYMBOLS)
      return (excludeAmbiguous ? list.map((g) => g.replace(AMBIGUOUS, '')) : list).filter(Boolean)
    }

    const run = (): void => {
      msg.className = 'msg'
      msg.textContent = ''
      length = Math.max(4, Math.min(128, Number(lenInput.value) || 20))
      count = Math.max(1, Math.min(50, Number(countInput.value) || 5))
      const classes = groups()
      const chars = classes.join('')
      if (!chars) {
        msg.className = 'msg err'
        msg.textContent = '字符集至少要选一类'
        return
      }
      list = Array.from({ length: count }, () => pickPassword(classes, length))
      out.textContent = list.join('\n')
      const bits = entropyBits(chars.length, length)
      const perChar = chars.length > 1 ? Math.round(Math.log2(chars.length) * 10) / 10 : 0
      stat.textContent = `${chars.length} 个字符可选 · 整串约 ${bits} bit（每字符 ${perChar} bit）${bits >= 80 ? '（足够强）' : bits >= 60 ? '（够用）' : '（偏弱）'}`
    }

    lenInput.addEventListener('change', run)
    countInput.addEventListener('change', run)

    body.append(
      el('div', { class: 'card-box stack', style: { marginBottom: '12px' } },
        el('div', { class: 'row' },
          el('span', { class: 'hint', text: '长度' }), lenInput,
          el('span', { class: 'hint', text: '数量' }), countInput,
          el('span', { class: 'spacer' }),
          btn('生成', run, 'primary'),
          btn('全部复制', () => copy(list.join('\n'), `已复制 ${list.length} 条`)),
        ),
        el('div', { class: 'row' },
          check('小写 a-z', useLower, (v) => { useLower = v; run() }),
          check('大写 A-Z', useUpper, (v) => { useUpper = v; run() }),
          check('数字 0-9', useDigits, (v) => { useDigits = v; run() }),
          check('符号 !@#$', useSymbols, (v) => { useSymbols = v; run() }),
          check('排除易混淆 Il1O0o', excludeAmbiguous, (v) => { excludeAmbiguous = v; run() }),
        ),
      ),
      pane('结果', out, { foot: foot(stat) }),
    )
    run()
  }

  /* ---------------- 强度 ---------------- */

  function strengthView(): void {
    body.innerHTML = ''
    const input = el('input', { class: 'inp', style: { flex: '1' }, placeholder: '输入要评估的密码（只在本地计算）' })
    const barHost = el('div', { class: 'swatch-lg', style: { height: '10px', borderRadius: '999px', background: '#eef0f4', overflow: 'hidden' } })
    const bar = el('div', { style: { height: '100%', width: '0%', background: 'var(--err)', transition: 'width .2s, background .2s' } })
    barHost.append(bar)
    const verdict = el('div', { class: 'msg' })
    const detail = el('div', { class: 'stat-grid', style: { marginTop: '12px' } })

    const run = (): void => {
      const pwd = input.value
      const sets = [
        { re: /[a-z]/, size: 26, label: '小写字母' },
        { re: /[A-Z]/, size: 26, label: '大写字母' },
        { re: /[0-9]/, size: 10, label: '数字' },
        { re: /[^A-Za-z0-9]/, size: 33, label: '符号' },
      ]
      const used = sets.filter((s) => s.re.test(pwd))
      const poolSize = used.reduce((sum, s) => sum + s.size, 0)
      const bits = pwd ? entropyBits(poolSize, pwd.length) : 0
      const hasRepeat = /(.)\1{2,}/.test(pwd)
      // 整串只是某个短串的重复："abababab…" 的字符集熵看着不低，实际没信息量
      const repeatedPattern = /^(.{1,6}?)\1+$/.test(pwd)
      const hasSequence = /(abc|bcd|cde|123|234|345|456|567|678|789|qwe|asd|zxc)/i.test(pwd)
      // 键盘平移（含顺手斜着按的那种）："1qaz2wsx3edc"
      const keyboardWalk = /(qwert|werty|ertyu|rtyu|tyui|yuio|uiop|asdf|sdfg|dfgh|fghj|ghjk|hjkl|zxcv|xcvb|cvbn|vbnm|1qaz|2wsx|3edc|4rfv|5tgb|6yhn|7ujm|8ik|9ol)/i.test(pwd)
      const hasDate = /(19|20)\d{2}/.test(pwd)
      const common = /^(password|admin|123456|qwerty|letmein|welcome|iloveyou|monkey|dragon)/i.test(pwd)
      // 只用了一类字符又拉得挺长，熵全押在长度上
      const lowVariety = used.length === 1 && pwd.length >= 8

      let score = Math.min(100, Math.round((bits / 90) * 100))
      if (hasRepeat) score -= 15
      if (repeatedPattern) score -= 35
      if (hasSequence) score -= 20
      if (keyboardWalk) score -= 35
      if (lowVariety) score -= 20
      if (hasDate) score -= 10
      if (common) score = Math.min(score, 15)
      score = Math.max(0, score)

      const color = score >= 75 ? 'var(--ok)' : score >= 45 ? '#d97706' : 'var(--err)'
      bar.style.width = `${score}%`
      bar.style.background = color

      verdict.className = `msg ${score >= 75 ? 'ok' : score >= 45 ? 'warn' : 'err'}`
      verdict.textContent = !pwd
        ? ''
        : score >= 75
          ? `强度 ${score}/100 · 大约 ${bits} bit 熵，离线爆破也很难啃`
          : score >= 45
            ? `强度 ${score}/100 · 大约 ${bits} bit 熵，日常够用但别用来守金库`
            : `强度 ${score}/100 · 大约 ${bits} bit 熵，太弱了`

      detail.innerHTML = ''
      const items: Array<[string, string]> = [
        ['长度', String(pwd.length)],
        ['字符集', String(poolSize)],
        ['熵', `${bits} bit`],
        ['重复字符', hasRepeat ? '有' : '无'],
        ['重复模式', repeatedPattern ? '有' : '无'],
        ['键盘/数字序列', hasSequence ? '有' : '无'],
        ['键盘平移', keyboardWalk ? '有' : '无'],
        ['疑似年份', hasDate ? '有' : '无'],
        ['常见弱口令', common ? '命中' : '未命中'],
      ]
      for (const [k, v] of items) {
        detail.append(el('div', { class: 'stat' }, el('b', { text: v }), el('span', { text: k })))
      }
    }

    input.addEventListener('input', run)
    body.append(
      el('div', { class: 'card-box stack' },
        input,
        barHost,
        verdict,
        detail,
        el('div', { class: 'hint', text: '熵按「字符集大小 ^ 长度」估算；命中常见弱口令、重复模式或键盘平移会降档。' }),
      ),
    )
    if (incoming !== null) {
      input.value = incoming
      incoming = null
      run()
    }
    input.focus()
  }

  /* ---------------- Bcrypt ---------------- */

  function bcryptView(): void {
    body.innerHTML = ''
    const plain = el('input', { class: 'inp', style: { flex: '1' }, placeholder: '明文密码' })
    const rounds = el('select', { class: 'inp w-md' })
    // 14 轮实测要 930ms 卡住主线程，上限收到 12 轮
    for (const r of [4, 6, 8, 10, 12]) rounds.append(el('option', { value: String(r), text: `${r} 轮（2^${r}）` }))
    rounds.value = '10'
    const hashOut = el('pre', { class: 'out', dataset: { ph: 'Bcrypt 哈希…' }, style: { minHeight: '80px' } })
    const verifyInput = el('input', { class: 'inp', style: { flex: '1' }, placeholder: '要校验的哈希' })
    const verifyMsg = el('div', { class: 'msg' })
    let hashValue = ''

    const doHash = async (): Promise<void> => {
      msg.className = 'msg'
      msg.textContent = ''
      if (!plain.value) {
        msg.className = 'msg err'
        msg.textContent = '先填明文'
        return
      }
      const cost = Math.max(4, Math.min(12, Number(rounds.value) || 10))
      const over = truncates(plain.value)
      msg.className = 'msg info'
      msg.textContent = '计算中…'
      const t0 = performance.now()
      try {
        hashValue = await bcryptHash(plain.value, cost)
      } catch (err) {
        msg.className = 'msg err'
        msg.textContent = (err as Error).message || '哈希失败'
        return
      }
      hashOut.textContent = hashValue
      msg.className = over ? 'msg warn' : 'msg ok'
      msg.textContent = over
        ? `Bcrypt 只取前 72 字节，超出部分会被忽略；耗时 ${Math.round(performance.now() - t0)} ms`
        : `耗时 ${Math.round(performance.now() - t0)} ms —— 轮数越高越慢，暴力破解也越贵`
    }

    const doVerify = async (): Promise<void> => {
      verifyMsg.className = 'msg'
      // 空明文以前会被 compareSync 当成「非法哈希」，提示完全指错了地方
      if (!plain.value) {
        verifyMsg.className = 'msg err'
        verifyMsg.textContent = '先填明文密码'
        return
      }
      if (!verifyInput.value.trim()) {
        verifyMsg.className = 'msg err'
        verifyMsg.textContent = '先粘一段哈希'
        return
      }
      try {
        const ok = await bcryptCompare(plain.value, verifyInput.value.trim())
        verifyMsg.className = ok ? 'msg ok' : 'msg err'
        verifyMsg.textContent = ok
          ? truncates(plain.value)
            ? '匹配：但 Bcrypt 只比对前 72 字节，超出部分没参与'
            : '匹配：这份哈希就是用这个密码生成的'
          : '不匹配'
      } catch (err) {
        const text = (err as Error)?.message ?? ''
        // 「中止」是我们自己的超时提示，别把它说成「哈希格式不对」
        const aborted = text.includes('中止')
        verifyMsg.className = 'msg err'
        verifyMsg.textContent = aborted ? text : '这段不是合法的 Bcrypt 哈希'
      }
    }

    body.append(
      el('div', { class: 'card-box stack' },
        el('div', { class: 'row' }, el('span', { class: 'hint', text: '明文' }), plain, el('span', { class: 'hint', text: '轮数' }), rounds,
          btn('生成哈希', () => void doHash(), 'primary'),
          btn('复制', () => copy(hashValue)),
        ),
        hashOut,
        el('div', { class: 'row' }, el('span', { class: 'hint', text: '校验' }), verifyInput, btn('比对', () => void doVerify())),
        verifyMsg,
        el('div', { class: 'hint', text: 'Bcrypt 每次生成都带随机 salt，同样的密码两次结果不同，这是正常的。' }),
      ),
    )
    plain.focus()
  }

  function paintTabs(): void {
    tabs.innerHTML = ''
    for (const t of TABS) {
      tabs.append(
        el('button', {
          class: `tab${tab === t.id ? ' on' : ''}`,
          text: t.label,
          onclick: () => {
            tab = t.id
            paintTabs()
            paintBody()
          },
        }),
      )
    }
  }

  function paintBody(): void {
    if (tab === 'gen') genView()
    else if (tab === 'strength') strengthView()
    else bcryptView()
  }

  paintTabs()
  root.append(msg, tabs, body)
  paintBody()

  return () => {
    bcryptChannel?.dispose()
    bcryptChannel = null
  }
}
