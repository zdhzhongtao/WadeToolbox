import { el, escapeHtml } from '../../core/dom'
import { highlightJSON } from '../../core/highlight'
import { copy, debounce } from '../../core/kit'
import type { ToolCtx } from '../../core/types'
import { btn, foot, pane, toolbar } from '../../core/ui'

const SAMPLE =
  'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IldhZGUgWmhvbmciLCJyb2xlIjoiZGV2ZWxvcGVyIiwiaWF0IjoxNzAwMDAwMDAwLCJleHAiOjE5MDAwMDAwMDB9.3Vq7m0dYk9pQ2sJ8xYb1nR4tL6cF5wZ7hG0aE2uK9oM'

function b64urlDecode(part: string): string {
  // 先剥掉空白：atob 自己会忽略空白，但补位数是按字符串长度算的，折行的令牌会算错
  const s = part.replace(/\s+/g, '')
  const clean = s.replace(/-/g, '+').replace(/_/g, '/')
  const pad = (4 - (clean.length % 4)) % 4
  const bin = atob(clean + '='.repeat(pad))
  return new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)))
}

/** JSON.parse 可能返回 null / 数组 / 标量，后面到处按对象用，先收口 */
function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

interface TimeClaim {
  sec: number
  /** 数值大到不可能是「秒」：多半是毫秒时间戳 */
  suspiciousMs: boolean
}

/** exp / nbf 宽松取数：接受数字和数字字符串，并标记疑似毫秒的 13 位时间戳 */
function timeClaim(value: unknown): TimeClaim | null {
  let sec: number
  if (typeof value === 'number') sec = value
  else if (typeof value === 'string' && /^\d+(\.\d+)?$/.test(value.trim())) sec = Number(value)
  else return null
  if (!Number.isFinite(sec)) return null
  // 1e12 秒 ≈ 公元 33658 年，正常 JWT 不会到这个量级
  if (Math.abs(sec) > 1e12) return { sec: Math.round(sec / 1000), suspiciousMs: true }
  return { sec, suspiciousMs: false }
}

function relTime(sec: number): string {
  const diff = sec * 1000 - Date.now()
  const abs = Math.abs(diff)
  const units: Array<[number, string]> = [
    [86400000, '天'],
    [3600000, '小时'],
    [60000, '分钟'],
    [1000, '秒'],
  ]
  for (const [ms, name] of units) {
    if (abs >= ms) return `${Math.round(abs / ms)} ${name}${diff < 0 ? '前' : '后'}`
  }
  return diff < 0 ? '刚刚' : '即将'
}

function fmtTime(sec: number): string {
  const d = new Date(sec * 1000)
  return d.toLocaleString('zh-CN', { hour12: false })
}

const TIME_CLAIMS = new Set(['exp', 'iat', 'nbf', 'auth_time', 'updated_at'])

export default function render(root: HTMLElement, ctx: ToolCtx): () => void {
  const input = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴 JWT（形如 xxx.yyy.zzz）…',
  })

  const headerOut = el('pre', { class: 'out', dataset: { ph: 'Header 解析结果…' } })
  const payloadOut = el('pre', { class: 'out', dataset: { ph: 'Payload 解析结果…' } })
  const status = el('div', { class: 'msg' })
  const claimsHost = el('div', { class: 'stack' })
  const algTag = el('span', { class: 'hint' })

  function clearAll(): void {
    headerOut.innerHTML = ''
    payloadOut.innerHTML = ''
    claimsHost.innerHTML = ''
    status.className = 'msg'
    status.textContent = ''
    algTag.textContent = ''
  }

  /** 真正的解析逻辑；任何异常都由 run() 兜住，不让它冲出事件回调 */
  function decode(): void {
    clearAll()
    const token = input.value.trim()
    if (!token) return

    const parts = token.split('.')
    if (parts.length < 2) {
      status.className = 'msg err'
      status.textContent = '不是一个 JWT：至少要有「Header.Payload」两段，用点号分隔'
      return
    }

    let header: Record<string, unknown> = {}
    let payload: Record<string, unknown> = {}

    // 解码失败时只能复用已经解出来的原始串，绝不能再调一次 b64urlDecode（会二次抛错）
    let headerText = ''
    try {
      headerText = b64urlDecode(parts[0])
      const parsed: unknown = JSON.parse(headerText)
      if (!isPlainObject(parsed)) throw new Error('不是 JSON 对象')
      header = parsed
    } catch {
      headerOut.innerHTML = `<span class="tok-null">Header 不是合法 JSON 对象，原始内容：</span>\n${escapeHtml(
        headerText || parts[0],
      )}`
    }
    let payloadText = ''
    try {
      payloadText = b64urlDecode(parts[1])
      const parsed: unknown = JSON.parse(payloadText)
      if (!isPlainObject(parsed)) throw new Error('不是 JSON 对象')
      payload = parsed
    } catch {
      payloadOut.innerHTML = `<span class="tok-null">Payload 不是合法 JSON 对象，原始内容：</span>\n${escapeHtml(
        payloadText || parts[1],
      )}`
    }

    if (Object.keys(header).length) {
      headerOut.innerHTML = highlightJSON(JSON.stringify(header, null, 2))
    }
    if (Object.keys(payload).length) {
      payloadOut.innerHTML = highlightJSON(JSON.stringify(payload, null, 2))
    }

    const alg = typeof header.alg === 'string' ? header.alg : ''
    const typ = typeof header.typ === 'string' ? header.typ : 'JWT'
    algTag.textContent = alg ? `${typ} · ${alg}` : typ

    // ---- 时间状态 ----
    const now = Math.floor(Date.now() / 1000)
    const exp = timeClaim(payload.exp)
    const nbf = timeClaim(payload.nbf)

    status.className = 'msg'
    if (!('exp' in payload)) {
      status.className = 'msg warn'
      status.textContent = '这个令牌没有 exp 声明，也就是不会过期（长期有效令牌要留意）'
    } else if (!exp) {
      status.className = 'msg warn'
      status.textContent = 'exp 声明不是数字，无法判断过期时间'
    } else if (exp.suspiciousMs) {
      status.className = 'msg warn'
      status.textContent = `exp 是 ${String(payload.exp)}，疑似毫秒时间戳（JWT 标准用秒），不能按秒判断是否过期；换算后约为 ${fmtTime(exp.sec)}`
    } else if (exp.sec <= now) {
      status.className = 'msg err'
      status.textContent = `令牌已过期 ${relTime(exp.sec)}（过期时间 ${fmtTime(exp.sec)}）`
    } else if (nbf && nbf.sec > now) {
      status.className = 'msg warn'
      status.textContent = nbf.suspiciousMs
        ? `nbf 是 ${String(payload.nbf)}，疑似毫秒时间戳（JWT 标准用秒），无法按秒判断生效时间`
        : `令牌还没生效，${relTime(nbf.sec)}才可用`
    } else {
      status.className = 'msg ok'
      status.textContent = `时间上未过期（未校验签名），${relTime(exp.sec)}过期（剩余 ${Math.floor((exp.sec - now) / 60)} 分钟）`
    }

    // ---- 声明明细 ----
    const rows = Object.entries(payload).map(([k, v]) => {
      const valueText = typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v)
      const time = TIME_CLAIMS.has(k) ? timeClaim(v) : null
      const tr = el(
        'tr',
        null,
        el('td', { class: 'k' }, el('span', { text: k }), time ? el('span', { class: 'hint', text: ' · 时间' }) : null),
        el('td', { class: 'v', text: valueText }),
      )
      if (time) {
        tr.append(
          el('td', {
            class: 'hint',
            text: `${fmtTime(time.sec)}（${relTime(time.sec)}）${time.suspiciousMs ? ' · 疑似毫秒时间戳' : ''}`,
          }),
        )
      }
      return tr
    })

    claimsHost.innerHTML = ''
    if (rows.length) {
      const head = el(
        'tr',
        null,
        el('th', { text: '声明' }),
        el('th', { text: '值' }),
        el('th', { text: '说明' }),
      )
      claimsHost.append(el('table', { class: 'data' }, el('thead', null, head), el('tbody', null, ...rows)))
    }

    if (parts[2]) {
      claimsHost.append(
        el('div', {
          class: 'hint',
          text: `签名段长度 ${parts[2].length} 字符，本工具只解码、不校验签名。要验签得用密钥在服务端或脚本里算 HMAC。`,
        }),
      )
    }
  }

  function run(): void {
    try {
      decode()
    } catch (err) {
      // 解析失败只清空结果并给中文提示，绝不让异常冲出事件回调
      clearAll()
      status.className = 'msg err'
      status.textContent = `这个令牌解析失败：${(err as Error)?.message || String(err)}`
    }
  }

  const lazy = debounce(run, 200)
  input.addEventListener('input', lazy)

  const bar = toolbar(
    el('span', { class: 'hint', text: '支持标准 JWT / JWS，Base64URL 解码' }),
    el('span', { class: 'spacer' }),
    btn('示例', () => {
      input.value = SAMPLE
      run()
    }, 'ghost'),
    btn('清空', () => {
      input.value = ''
      clearAll()
    }, 'ghost'),
  )

  const inputPane = pane('令牌', input, {
    label: algTag,
    actions: [btn('复制', () => copy(input.value))],
    foot: foot(el('span', { text: '解析全程在本地，令牌不会离开浏览器' })),
  })

  root.append(
    status,
    bar,
    inputPane,
    el(
      'div',
      { class: 'panes', style: { marginTop: '12px' } },
      pane('Header', headerOut, { actions: [btn('复制', () => copy(headerOut.textContent ?? ''))] }),
      pane('Payload', payloadOut, { actions: [btn('复制', () => copy(payloadOut.textContent ?? ''))] }),
    ),
    el('div', { style: { marginTop: '12px' } }, claimsHost),
  )

  if (ctx.src) {
    input.value = ctx.src
    run()
  }

  input.focus()
  // 防抖里挂着一个 setTimeout，卸载时取消掉，别再拿已脱离文档的节点跑一遍
  return () => lazy.cancel()
}
