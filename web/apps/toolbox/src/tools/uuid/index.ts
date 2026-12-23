import { el } from '../../core/dom'
import { copy, download } from '../../core/kit'
import { btn, check, foot, pane, seg, toolbar } from '../../core/ui'

type Mode = 'uuid' | 'nanoid' | 'ulid' | 'snowflake'

const ALPHABETS: Array<{ value: string; label: string; chars: string }> = [
  { value: 'url', label: 'URL 安全（默认）', chars: 'useandom-26T198340PX75pxJACKVERYMINDBUSHWOLF_GQZbfghjklqvwyzrict' },
  { value: 'alnum', label: '字母 + 数字', chars: '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz' },
  { value: 'hex', label: '十六进制', chars: '0123456789abcdef' },
  { value: 'digits', label: '纯数字', chars: '0123456789' },
]

function uuidv4(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const b = new Uint8Array(16)
  crypto.getRandomValues(b)
  b[6] = ((b[6] as number) & 0x0f) | 0x40
  b[8] = ((b[8] as number) & 0x3f) | 0x80
  const hex = Array.from(b, (x) => x.toString(16).padStart(2, '0')).join('')
  return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`
}

/** 无模偏差的随机串生成（拒绝采样） */
function randomId(size: number, alphabet: string): string {
  const len = alphabet.length
  const limit = 256 - (256 % len)
  const buf = new Uint8Array(size * 2)
  let out = ''
  while (out.length < size) {
    crypto.getRandomValues(buf)
    for (const b of buf) {
      if (b >= limit) continue
      out += alphabet[b % len]
      if (out.length === size) break
    }
  }
  return out
}

const clamp = (n: number, min: number, max: number): number => Math.min(max, Math.max(min, n))

/* ULID：10 位时间戳 + 16 位随机，Crockford Base32 */
const CROCKFORD = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'

/** 时间戳 → 10 位 Crockford Base32（高位在前，所以字符串排序 == 时间排序） */
function encodeTime(ms: number): string {
  let t = ms
  let out = ''
  for (let i = 0; i < 10; i++) {
    out = CROCKFORD[t % 32] + out
    t = Math.floor(t / 32)
  }
  return out
}

/** 16 位随机段 +1；Crockford 字符表本身升序，所以进位后字符串仍然更大 */
function incBase32(s: string): string {
  const chars = s.split('')
  for (let i = chars.length - 1; i >= 0; i--) {
    const idx = CROCKFORD.indexOf(chars[i] as string)
    if (idx < 31) {
      chars[i] = CROCKFORD[idx + 1] as string
      return chars.join('')
    }
    chars[i] = CROCKFORD[0] as string
  }
  return chars.join('')
}

let lastUlidMs = 0
let lastUlidRand = ''

function ulid(): string {
  let t = Date.now()
  // 同毫秒 / 时钟回拨：沿用已经用过的时间戳，再把随机段 +1，
  // 这样连续生成的结果按字符串排序一定单调（原来纯随机，同毫秒内会成片逆序）
  if (t < lastUlidMs) t = lastUlidMs
  const rand = t === lastUlidMs && lastUlidRand ? incBase32(lastUlidRand) : randomId(16, CROCKFORD)
  lastUlidMs = t
  lastUlidRand = rand
  return encodeTime(t) + rand
}

/* Snowflake：41 位毫秒时间戳 + 10 位机器号 + 12 位序列 */
const EPOCH = 1700000000000n
let seq = 0
let lastMs = 0

function snowflake(worker = 1): string {
  let now = Date.now()
  // 系统时间早于纪元时减法会得到负数，生成出来的 id 是负的：直接报错，别硬算
  if (BigInt(now) < EPOCH) throw new Error('系统时间早于 Snowflake 纪元（2023-11），先校准系统时钟再生成。')
  // 时钟回拨：沿用上一次的毫秒数，宁可重复也不能倒序
  if (now < lastMs) now = lastMs
  if (now === lastMs) {
    seq = (seq + 1) & 0xfff
    if (seq === 0) {
      // 同毫秒 4096 个序列用尽：等时钟走下一格；时间被往回拨时最多等 20ms，然后自己往前推 1ms
      const spinUntil = performance.now() + 20
      while (Date.now() <= now && performance.now() < spinUntil) {
        /* 空转等时钟 */
      }
      now = Math.max(Date.now(), now + 1)
    }
  } else {
    seq = 0
  }
  lastMs = now
  const value = (BigInt(now) - EPOCH) << 22n | (BigInt(worker & 0x3ff) << 12n) | BigInt(seq)
  return value.toString()
}

export default function render(root: HTMLElement): void {
  let mode: Mode = 'uuid'
  let upper = false
  let items: string[] = []

  const msg = el('div', { class: 'msg' })
  const countInput = el('input', { class: 'inp w-sm', type: 'number', min: '1', max: '200', value: '5' })
  const lenInput = el('input', { class: 'inp w-sm', type: 'number', min: '1', max: '128', value: '21' })
  const alphaSelect = el('select', { class: 'inp w-md' })
  for (const a of ALPHABETS) alphaSelect.append(el('option', { value: a.value, text: a.label }))

  const nanoOpts = el(
    'div',
    { class: 'row' },
    el('span', { class: 'hint', text: '长度' }),
    lenInput,
    el('span', { class: 'hint', text: '字母表' }),
    alphaSelect,
  )

  const listHost = el('div', { class: 'stack', style: { maxHeight: '460px', overflow: 'auto' } })
  const stat = el('span', { text: '' })
  const note = el('div', { style: { marginTop: '8px' } })

  function currentAlphabet(): string {
    const hit = ALPHABETS.find((a) => a.value === alphaSelect.value)
    return hit?.chars ?? ALPHABETS[0]!.chars
  }

  /** 每种模式一句实话：说清哪些坑是工具兜不住的 */
  function syncNote(): void {
    if (mode === 'snowflake') {
      note.className = 'msg warn'
      note.style.marginTop = '8px'
      note.textContent =
        'Snowflake 是 64 位整数（18–19 位十进制），已经超出 JS 安全整数 2^53-1：请一律当字符串保存和比较，别 Number() 或 JSON 解析后再看，低位会被抹平成同一个数。'
    } else if (mode === 'nanoid' && upper) {
      note.className = 'hint'
      note.style.marginTop = '8px'
      note.textContent = 'NanoID 忽略「大写」：URL 字母表靠大小写混排才凑够 64 种，压成大写会掉一大截熵。'
    } else if (mode === 'ulid') {
      note.className = 'hint'
      note.style.marginTop = '8px'
      note.textContent = 'ULID 同毫秒内随机段 +1，生成顺序就是字符串排序；时钟回拨时沿用上一毫秒，不会倒序。'
    } else {
      note.className = ''
      note.textContent = ''
      note.style.marginTop = ''
    }
  }

  function generate(): void {
    const count = clamp(Math.floor(Number(countInput.value) || 1), 1, 200)
    countInput.value = String(count)
    const size = clamp(Math.floor(Number(lenInput.value) || 21), 1, 128)

    const next: string[] = []
    try {
      for (let i = 0; i < count; i++) {
        if (mode === 'uuid') next.push(uuidv4())
        else if (mode === 'nanoid') next.push(randomId(size, currentAlphabet()))
        else if (mode === 'ulid') next.push(ulid())
        else next.push(snowflake())
      }
    } catch (err) {
      // 时钟不对时别静默吐一串负数
      msg.className = 'msg err'
      msg.textContent = (err as Error).message
      items = []
      listHost.innerHTML = ''
      stat.textContent = ''
      return
    }
    msg.className = 'msg'
    msg.textContent = ''
    // 大写只对 UUID 有意义：ULID 本身大写，Snowflake 是纯数字，NanoID 压大写会丢熵
    items = upper && mode === 'uuid' ? next.map((s) => s.toUpperCase()) : next

    listHost.innerHTML = ''
    const body = el('tbody', null)
    items.forEach((value, i) => {
      body.append(
        el(
          'tr',
          null,
          el('td', { class: 'k', text: String(i + 1) }),
          el('td', { class: 'v', text: value, title: '点击复制', style: { cursor: 'pointer' }, onclick: () => copy(value) }),
          el('td', { text: value.length + ' 位' }),
        ),
      )
    })
    listHost.append(
      el(
        'table',
        { class: 'data' },
        el(
          'thead',
          null,
          el('tr', null, el('th', { text: '#' }), el('th', { text: '生成结果（点击复制）' }), el('th', { text: '长度' })),
        ),
        body,
      ),
    )
    stat.textContent = `已生成 ${items.length} 个`
    syncNote()
  }

  const modeSeg = seg<Mode>(
    [
      { label: 'UUID v4', value: 'uuid' },
      { label: 'NanoID', value: 'nanoid' },
      { label: 'ULID', value: 'ulid' },
      { label: 'Snowflake', value: 'snowflake' },
    ],
    'uuid',
    (v) => {
      mode = v
      nanoOpts.style.display = v === 'nanoid' ? '' : 'none'
      generate()
    },
  )

  nanoOpts.style.display = 'none'
  lenInput.addEventListener('change', generate)
  alphaSelect.addEventListener('change', generate)

  const bar = toolbar(
    modeSeg,
    el('span', { class: 'hint', text: '数量' }),
    countInput,
    nanoOpts,
    el('span', { class: 'spacer' }),
    check('大写', false, (v) => {
      upper = v
      generate()
    }),
    btn('重新生成', generate, 'primary'),
  )

  countInput.addEventListener('change', generate)

  root.append(
    msg,
    bar,
    pane('结果', listHost, {
      actions: [
        btn('复制全部', () => copy(items.join('\n'), `已复制 ${items.length} 个`)),
        btn('下载 txt', () => download('ids.txt', items.join('\n'))),
      ],
      foot: foot(stat),
    }),
    note,
    el(
      'div',
      { class: 'hint', style: { marginTop: '10px' } },
      'UUID v4 / NanoID / ULID 都由浏览器 crypto.getRandomValues 生成；Snowflake 用本地时钟，只是时间有序的 64 位整数，不作分布式唯一性保证。',
    ),
  )

  generate()
}
