import { el } from '../../core/dom'
import { copy } from '../../core/kit'
import { btn, foot, pane, toolbar } from '../../core/ui'

function ipToInt(ip: string): number {
  const parts = ip.trim().split('.')
  if (parts.length !== 4) throw new Error('IPv4 需要四段，比如 192.168.1.10')
  let n = 0
  for (const part of parts) {
    // 只认不带前导零的十进制：010 这种写法既像八进制又像十进制，直接拒绝
    if (!/^(0|[1-9]\d{0,2})$/.test(part)) throw new Error(`每段必须是不带前导零的 0–255：${part}`)
    const v = Number(part)
    if (v > 255) throw new Error(`每段必须是 0–255：${part}`)
    n = (n << 8) + v
  }
  return n >>> 0
}

function intToIp(n: number): string {
  return [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join('.')
}

function toBin(n: number): string {
  return [(n >>> 24) & 255, (n >>> 16) & 255, (n >>> 8) & 255, n & 255]
    .map((b) => b.toString(2).padStart(8, '0'))
    .join('.')
}

function maskFromCidr(cidr: number): number {
  return cidr === 0 ? 0 : (0xffffffff << (32 - cidr)) >>> 0
}

const CIDR_TABLE = [8, 16, 20, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32]

/**
 * 解析 "a.b.c.d/xx" 形式的输入。
 * 前缀只认 1–2 位十进制（`/` 后面留空、写 0x10 都要报错，不能悄悄变成 /0、/16），
 * IP 段由 ipToInt 拒掉前导零写法。
 */
export function parseTarget(raw: string): { ip: number; cidr: number } {
  const [ipPart, cidrPart] = raw.split('/')
  const ip = ipToInt(ipPart)
  let cidr = 24
  if (cidrPart !== undefined) {
    if (!/^\d{1,2}$/.test(cidrPart)) throw new Error('CIDR 前缀只能写 0–32 的数字，比如 /24')
    cidr = Number(cidrPart)
    if (cidr > 32) throw new Error('CIDR 前缀要在 0–32 之间')
  }
  return { ip, cidr }
}

/** 可用主机数：/31 的两端都可用（点对点），/32 就是那一个地址，别按 total-2 算成 0 */
export function usableCount(cidr: number): number {
  const total = 2 ** (32 - cidr)
  return cidr >= 31 ? total : Math.max(0, total - 2)
}

/**
 * 生成一段 fd00::/8 的 ULA（前 8 字节里第 1 字节固定 fd，其余随机）。
 * 128 位要 8 字节 = 16 个 hex 字符 = 4 组，少取字节会拼出 undefined。
 * 末尾用 URL 自检：解析不过就返回 null，宁可不输出也不给坏地址。
 */
export function genUlaAddr(): string | null {
  const bytes = crypto.getRandomValues(new Uint8Array(8))
  bytes[0] = 0xfd
  const hex = Array.from(bytes).map((b) => b.toString(16).padStart(2, '0')).join('')
  const groups = hex.match(/.{4}/g) ?? []
  const addr = `${groups[0]}:${groups[1]}:${groups[2]}:${groups[3]}::1`
  try {
    new URL(`http://[${addr}]/`)
  } catch {
    return null
  }
  return addr
}

/**
 * 地址类型分层判断：从「范围更特殊」到「更普通」依次判断，
 * 组播 / 保留 / 测试网 / 回环 / 链路本地 都不该再说成「公网地址」。
 */
export function ipKind(n: number): string {
  const a = n >>> 24
  const b = (n >>> 16) & 255
  const c = (n >>> 8) & 255
  // 组播 224.0.0.0/4
  if (a >= 224 && a <= 239) return '组播'
  // 保留 240.0.0.0/4（含 255.255.255.255 广播）
  if (a >= 240) return '保留'
  // 本网 0.0.0.0/8、回环 127.0.0.0/8、链路本地 169.254.0.0/16
  if (a === 0 || a === 127) return '保留'
  if (a === 169 && b === 254) return '保留'
  // 私有：10/8、172.16/12、192.168/16、运营商级 NAT 100.64/10
  if (a === 10) return '私有'
  if (a === 172 && b >= 16 && b <= 31) return '私有'
  if (a === 192 && b === 168) return '私有'
  if (a === 100 && b >= 64 && b <= 127) return '私有'
  // 基准测试 / 文档专用网段：198.18/15、192.0.0/24、192.0.2/24、198.51.100/24、203.0.113/24
  if (a === 198 && (b === 18 || b === 19)) return '测试网'
  if (a === 192 && b === 0 && (c === 0 || c === 2)) return '测试网'
  if (a === 198 && b === 51 && c === 100) return '测试网'
  if (a === 203 && b === 0 && c === 113) return '测试网'
  return '公网'
}

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  const input = el('input', {
    class: 'inp mono',
    style: { flex: '1', minWidth: '240px', fontSize: '14px' },
    value: ctx.src ?? '192.168.1.10/24',
    spellcheck: false,
  })
  const msg = el('div', { class: 'msg' })
  const kvBox = el('div', { class: 'kv', style: { marginBottom: '12px' } })
  const tableHost = el('div')
  const ulaOut = el('pre', { class: 'out', dataset: { ph: '点「生成」得到一段 fd00::/8 的 ULA…' }, style: { minHeight: '70px' } })

  function run(): void {
    msg.className = 'msg'
    msg.textContent = ''
    kvBox.innerHTML = ''
    tableHost.innerHTML = ''
    const raw = input.value.trim()
    if (!raw) return

    let ip: number
    let cidr: number
    try {
      ({ ip, cidr } = parseTarget(raw))
    } catch (err) {
      msg.className = 'msg err'
      msg.textContent = (err as Error).message
      return
    }

    const mask = maskFromCidr(cidr)
    const network = (ip & mask) >>> 0
    const broadcast = (network | (~mask >>> 0)) >>> 0
    const total = 2 ** (32 - cidr)
    const usable = usableCount(cidr)
    const first = cidr >= 31 ? network : network + 1
    const last = cidr >= 31 ? broadcast : broadcast - 1

    const pairs: Array<[string, string]> = [
      ['网络地址', intToIp(network)],
      ['广播地址', intToIp(broadcast)],
      ['子网掩码', intToIp(mask)],
      ['反掩码（通配符）', intToIp(~mask >>> 0)],
      ['前缀长度', `/${cidr}`],
      ['可用地址段', usable ? `${intToIp(first)} – ${intToIp(last)}` : '（无）'],
      ['地址总数', total.toLocaleString('en-US')],
      ['可用主机数', usable.toLocaleString('en-US')],
      ['类型', ipKind(ip)],
      ['整数表示', String(ip)],
      ['二进制', toBin(ip)],
    ]

    for (const [k, v] of pairs) {
      kvBox.append(el('div', { text: k }), el('div', { class: 'copyable', text: v, title: '点击复制', onclick: () => copy(v) }))
    }

    // 常见前缀表
    const table = el('table', { class: 'data' })
    table.append(
      el('thead', null, el('tr', null, el('th', { text: '前缀' }), el('th', { text: '掩码' }), el('th', { text: '地址数' }), el('th', { text: '可用主机' }))),
    )
    table.append(
      el('tbody', null, ...CIDR_TABLE.map((c) => {
        const m = maskFromCidr(c)
        const count = 2 ** (32 - c)
        return el('tr', null,
          el('td', { class: 'k', text: `/${c}` }),
          el('td', { class: 'v', text: intToIp(m) }),
          el('td', { class: 'v', text: count.toLocaleString('en-US') }),
          el('td', { class: 'v', text: usableCount(c).toLocaleString('en-US') }),
        )
      })),
    )
    tableHost.append(el('div', { class: 'group-title', text: '常见前缀对照' }), el('div', { class: 'table-wrap' }, table))
  }

  function genUla(): void {
    const addr = genUlaAddr()
    if (!addr) {
      ulaOut.textContent = '生成失败：拿到的地址不是合法 IPv6'
      return
    }
    ulaOut.textContent = `${addr}\n\n# 可用范围 fd00::/8，本地唯一地址，不经过公网`
  }

  input.addEventListener('input', run)
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') run()
  })

  root.append(
    msg,
    toolbar(input, btn('计算', run, 'primary'), btn('清空', () => { input.value = ''; run(); input.focus() }, 'ghost')),

    kvBox,
    tableHost,
    el('div', { style: { marginTop: '16px' } },
      pane('IPv6 ULA 生成', ulaOut, {
        actions: [btn('生成', genUla), btn('复制', () => copy(ulaOut.textContent ?? ''))],
        foot: foot(el('span', { text: '纯本地随机生成，不需要联网' })),
      }),
    ),
  )
  run()
}
