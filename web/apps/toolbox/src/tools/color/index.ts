import { el } from '../../core/dom'
import { copy } from '../../core/kit'
import { btn, pane, toolbar } from '../../core/ui'

interface Rgb {
  r: number
  g: number
  b: number
  a: number
}

const clamp255 = (n: number): number => Math.min(255, Math.max(0, Math.round(n)))

/** 用两个探针判断 CSS 颜色是否合法：合法时两次读回一致，非法时各自留在探针上 */
function normalizeColor(input: string): string | null {
  const ctx = document.createElement('canvas').getContext('2d')
  if (!ctx) return null
  // 只用一个 #010203 探针会撞车：合法的 rgb(1, 2, 3) 恰好等于探针色，会被判成「认不出」
  ctx.fillStyle = '#000000'
  ctx.fillStyle = input
  const first = String(ctx.fillStyle)
  ctx.fillStyle = '#ffffff'
  ctx.fillStyle = input
  const second = String(ctx.fillStyle)
  return first === second ? first : null
}

/** 借 canvas 把任意合法 CSS 颜色规范化成 rgb / rgba，省掉一堆解析分支 */
function parseColor(raw: string): Rgb | null {
  const input = raw.trim()
  if (!input) return null
  const out = normalizeColor(input)
  if (!out) return null

  const hexMatch = /^#([0-9a-f]{6})$/i.exec(out)
  if (hexMatch) {
    const v = hexMatch[1] as string
    return { r: parseInt(v.slice(0, 2), 16), g: parseInt(v.slice(2, 4), 16), b: parseInt(v.slice(4, 6), 16), a: 1 }
  }

  const rgbaMatch = /^rgba?\(([^)]+)\)$/i.exec(out)
  if (rgbaMatch) {
    const parts = (rgbaMatch[1] as string).split(',').map((s) => Number(s.trim()))
    return {
      r: clamp255(parts[0] ?? 0),
      g: clamp255(parts[1] ?? 0),
      b: clamp255(parts[2] ?? 0),
      a: parts.length > 3 ? (parts[3] as number) : 1,
    }
  }
  return null
}

const hex2 = (n: number): string => clamp255(n).toString(16).padStart(2, '0')

function toHex(c: Rgb): string {
  return `#${hex2(c.r)}${hex2(c.g)}${hex2(c.b)}`
}

/** 保留 1 位小数：取整会让「工具给的 HSL 粘回输入框」变色 */
const round1 = (n: number): number => Math.round(n * 10) / 10

function toHsl(c: Rgb): { h: number; s: number; l: number } {
  const r = c.r / 255
  const g = c.g / 255
  const b = c.b / 255
  const max = Math.max(r, g, b)
  const min = Math.min(r, g, b)
  const l = (max + min) / 2
  let h = 0
  let s = 0
  if (max !== min) {
    const d = max - min
    s = l > 0.5 ? d / (2 - max - min) : d / (max + min)
    if (max === r) h = ((g - b) / d + (g < b ? 6 : 0)) / 6
    else if (max === g) h = ((b - r) / d + 2) / 6
    else h = ((r - g) / d + 4) / 6
  }
  // h=360 与 h=0 是同一个颜色，但 360 粘回浏览器会被当成 0，先归一掉
  const hh = round1(h * 360) % 360
  return { h: hh, s: round1(s * 100), l: round1(l * 100) }
}

/** HSL → RGB（h 单位度，s / l 单位 %），按 CSS 规范算 */
function hslToRgb(h: number, s: number, l: number): Rgb {
  const hh = ((h % 360) + 360) % 360
  const ss = Math.min(100, Math.max(0, s)) / 100
  const ll = Math.min(100, Math.max(0, l)) / 100
  const c = (1 - Math.abs(2 * ll - 1)) * ss
  const x = c * (1 - Math.abs(((hh / 60) % 2) - 1))
  const m = ll - c / 2
  let r = 0
  let g = 0
  let b = 0
  if (hh < 60) {
    r = c
    g = x
  } else if (hh < 120) {
    r = x
    g = c
  } else if (hh < 180) {
    g = c
    b = x
  } else if (hh < 240) {
    g = x
    b = c
  } else if (hh < 300) {
    r = x
    b = c
  } else {
    r = c
    b = x
  }
  return { r: clamp255((r + m) * 255), g: clamp255((g + m) * 255), b: clamp255((b + m) * 255), a: 1 }
}

function luminance(c: Rgb): number {
  const f = (v: number): number => {
    const s = v / 255
    return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4
  }
  return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b)
}

/** 半透明前景先按 alpha 合成到底色上，WCAG 比值才算得对 */
function composite(fg: Rgb, bg: Rgb): Rgb {
  const a = Math.min(1, Math.max(0, fg.a))
  return {
    r: clamp255(fg.r * a + bg.r * (1 - a)),
    g: clamp255(fg.g * a + bg.g * (1 - a)),
    b: clamp255(fg.b * a + bg.b * (1 - a)),
    a: 1,
  }
}

function contrast(a: Rgb, b: Rgb): number {
  const l1 = luminance(a)
  const l2 = luminance(b)
  return (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05)
}

function mix(c: Rgb, target: number, amount: number): Rgb {
  return {
    r: clamp255(c.r + (target - c.r) * amount),
    g: clamp255(c.g + (target - c.g) * amount),
    b: clamp255(c.b + (target - c.b) * amount),
    a: 1,
  }
}

const STEPS = [-0.9, -0.72, -0.54, -0.36, -0.18, 0, 0.18, 0.36, 0.54, 0.72, 0.9]

const WHITE_TEXT: Rgb = { r: 255, g: 255, b: 255, a: 1 }
/** 「黑色文字」示例与比值必须用同一个常量，否则显示的比值和眼睛看到的对不上 */
const DARK_TEXT: Rgb = { r: 0x10, g: 0x18, b: 0x28, a: 1 }

function badge(ok: boolean, label: string): HTMLElement {
  return el('span', {
    class: 'msg ' + (ok ? 'ok' : 'err'),
    style: { padding: '1px 7px', fontSize: '11px', borderRadius: '999px', display: 'inline-block' },
    text: label,
  })
}

/** AA / AAA 分档：正文 4.5 / 7，大号文字 3 / 4.5 */
function level(ratio: number, aa: number, aaa: number): { text: string; ok: boolean } {
  if (ratio >= aaa) return { text: 'AAA', ok: true }
  if (ratio >= aa) return { text: 'AA', ok: true }
  return { text: '不达标', ok: false }
}

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  const initial = ctx.src && parseColor(ctx.src) ? ctx.src.trim() : '#2563eb'
  const textInput = el('input', {
    class: 'inp',
    type: 'text',
    style: { flex: '1', minWidth: '180px' },
    placeholder: '#2563eb / rgb(37 99 235) / hsl(221 83% 53%) / tomato',
    value: initial,
  })
  const picker = el('input', { type: 'color', value: '#2563eb', style: { width: '42px', height: '30px', padding: '0', border: '1px solid var(--border-strong)', borderRadius: '7px', background: 'none' } })

  const swatch = el('div', { class: 'swatch', style: { height: '96px' } })
  const swatchText = el('div', {
    style: { position: 'absolute', inset: '0', display: 'grid', placeItems: 'center', fontFamily: 'var(--mono)', fontSize: '18px', fontWeight: '600' },
  })
  const swatchWrap = el('div', {
    style: {
      position: 'relative',
      borderRadius: '8px',
      // 棋盘底：带透明度的颜色才看得出「透出什么」
      backgroundImage: 'conic-gradient(#e5e7eb 0 25%, #ffffff 0 50%, #e5e7eb 0 75%, #ffffff 0)',
      backgroundSize: '16px 16px',
    },
  }, swatch, swatchText)

  const tableHost = el('div')
  const rampHost = el('div')
  const contrastHost = el('div', { class: 'stack' })
  const alphaHost = el('div', { class: 'stack' })
  const twHost = el('div')
  const msg = el('div', { class: 'msg' })

  /* Tailwind 式 11 级色阶：固定 h / s，只按阶梯调 l。
     在 sRGB 上直接插值会偏色（#2563eb 的 50 档会算成 #F4F7FE），纯白还会插出一堆重复色。
     l 参考 Tailwind 由浅到深的实际亮度，纯白 / 纯黑落到中性灰。 */
  const TW_STEPS: Array<[number, number]> = [
    [50, 97],
    [100, 93.5],
    [200, 87],
    [300, 78],
    [400, 68],
    [500, 60],
    [600, 53],
    [700, 45],
    [800, 37],
    [900, 30],
    [950, 21],
  ]

  function renderAll(raw: string): void {
    const c = parseColor(raw)
    msg.className = 'msg'
    msg.textContent = ''
    if (!c) {
      msg.className = 'msg err'
      msg.textContent = '认不出这个颜色。支持 HEX / rgb() / rgba() / hsl() / CSS 颜色名。'
      return
    }

    const hex = toHex(c)
    const hsl = toHsl(c)
    // 半透明颜色：预览按 rgba 画，算可读性时先合成到白底上
    const solid = composite(c, WHITE_TEXT)
    const lum = luminance(solid)

    // 色块
    swatch.style.background = c.a < 1 ? `rgba(${c.r}, ${c.g}, ${c.b}, ${c.a})` : hex
    swatchText.textContent = c.a < 1 ? `${hex.toUpperCase()} · ${Math.round(c.a * 100)}%` : hex.toUpperCase()
    swatchText.style.color = lum > 0.45 ? '#101828' : '#ffffff'
    if (!picker.matches(':focus')) picker.value = hex

    // 格式表
    const formats: Array<[string, string]> = [
      ['HEX（不含透明度）', hex.toUpperCase()],
      ['HEX（8 位，含透明度）', `${hex.toUpperCase()}${hex2(c.a * 255)}`],
      ['RGB', `rgb(${c.r}, ${c.g}, ${c.b})`],
      ['RGBA', `rgba(${c.r}, ${c.g}, ${c.b}, ${Number(c.a.toFixed(2))})`],
      ['HSL', `hsl(${hsl.h}, ${hsl.s}%, ${hsl.l}%)`],
      ['HSLA', `hsla(${hsl.h}, ${hsl.s}%, ${hsl.l}%, ${Number(c.a.toFixed(2))})`],
      ['CSS 变量', `--color: ${hex.toUpperCase()};`],
    ]

    tableHost.innerHTML = ''
    const body = el('tbody', null)
    for (const [k, v] of formats) {
      body.append(
        el(
          'tr',
          null,
          el('td', { class: 'k', text: k }),
          el('td', { class: 'v', text: v }),
          el('td', { style: { width: '64px' } }, btn('复制', () => copy(v), 'ghost')),
        ),
      )
    }
    tableHost.append(el('table', { class: 'data' }, el('thead', null, el('tr', null, el('th', { text: '格式' }), el('th', { text: '值' }), el('th'))), body))

    // 色阶
    rampHost.innerHTML = ''
    const ramp = el('div', { class: 'ramp' })
    for (const step of STEPS) {
      const color = step < 0 ? mix(c, 255, -step) : mix(c, 0, step)
      const value = toHex(color)
      ramp.append(
        el('div', {
          style: { background: value },
          dataset: { hex: value.toUpperCase() },
          title: value.toUpperCase(),
          onclick: () => copy(value.toUpperCase()),
        }),
      )
    }
    rampHost.append(ramp)

    // 对比度
    const semi = c.a < 1
    const bgHex = toHex(solid)
    const ratioWhite = contrast(WHITE_TEXT, solid)
    const ratioBlack = contrast(DARK_TEXT, solid)
    const pickBest = ratioWhite >= ratioBlack ? '白色文字' : '深色文字'
    contrastHost.innerHTML = ''

    const row = (label: string, ratio: number, fg: Rgb): HTMLElement => {
      const main = level(ratio, 4.5, 7)
      const large = level(ratio, 3, 4.5)
      return el(
        'div',
        { class: 'row', style: { padding: '8px 10px', border: '1px solid var(--border)', borderRadius: '8px', background: 'var(--surface)' } },
        el('span', { style: { background: bgHex, color: toHex(fg), padding: '3px 10px', borderRadius: '6px', fontSize: '12px' }, text: '示例文字 Aa' }),
        el('span', { class: 'mono', text: semi ? `≈${ratio.toFixed(2)}:1` : `${ratio.toFixed(2)}:1` }),
        semi ? badge(false, '半透明无法判定') : badge(main.ok, `正文 ${main.text}`),
        semi ? badge(false, '半透明无法判定') : badge(large.ok, `大字 ${large.text}`),
        el('span', { class: 'hint', text: label }),
      )
    }

    contrastHost.append(
      row('白色文字放在这个底色上', ratioWhite, WHITE_TEXT),
      row('深色文字放在这个底色上', ratioBlack, DARK_TEXT),
      el('div', {
        class: 'hint',
        text: semi
          ? '这个颜色带透明度：比值是按白底合成后估的，AA / AAA 无法判定，请先把它合成到真实底色上。'
          : `建议用${pickBest}。正文要 4.5:1 以上（AA）、7:1 以上（AAA）；大号文字（≥24px 或 ≥18.66px 粗体）3:1 就够（AA），4.5:1 为 AAA。`,
      }),
    )

    // 明暗（用于选 hover / active 色）
    alphaHost.innerHTML = ''
    const variants: Array<[string, Rgb]> = [
      ['hover 加深 12%', mix(c, 0, 0.12)],
      ['active 加深 24%', mix(c, 0, 0.24)],
      ['浅色背景 8%', mix(c, 255, 0.88)],
      ['边框 40%', mix(c, 255, 0.6)],
    ]
    const vRow = el('div', { class: 'row' })
    for (const [label, color] of variants) {
      const value = toHex(color)
      vRow.append(
        el(
          'div',
          { class: 'row', style: { gap: '6px', cursor: 'pointer' }, onclick: () => copy(value.toUpperCase()) },
          el('span', { style: { width: '22px', height: '22px', borderRadius: '6px', background: value, border: '1px solid var(--border)' } }),
          el('span', { class: 'hint', text: label }),
          el('span', { class: 'mono', style: { fontSize: '11.5px' }, text: value.toUpperCase() }),
        ),
      )
    }
    alphaHost.append(vRow)

    // Tailwind 色阶
    twHost.innerHTML = ''
    const grid = el('div', { class: 'grid-3' })
    const seen = new Set<string>()
    const twRows: Array<[number, string]> = []
    for (const [step, l] of TW_STEPS) {
      const value = toHex(hslToRgb(hsl.h, hsl.s, l))
      // 色阶去重：极端颜色下两个档位可能落到同一个颜色，多的不重复堆
      if (seen.has(value)) continue
      seen.add(value)
      twRows.push([step, value])
    }
    for (const [step, value] of twRows) {
      grid.append(
        el(
          'div',
          { style: { cursor: 'pointer', border: '1px solid var(--border)', borderRadius: '8px', overflow: 'hidden' }, onclick: () => copy(value.toUpperCase()) },
          el('div', { style: { height: '44px', background: value } }),
          el('div', { style: { padding: '5px 8px', background: 'var(--surface)' } },
            el('div', { class: 'mono', style: { fontSize: '11px' }, text: String(step) }),
            el('div', { class: 'hint', style: { fontSize: '11px' }, text: value.toUpperCase() }),
          ),
        ),
      )
    }
    const vars = twRows.map(([step, value]) => `  --brand-${step}: ${value.toUpperCase()};`).join('\n')
    twHost.append(
      grid,
      el('div', { class: 'row', style: { marginTop: '8px' } },
        el('span', { class: 'spacer' }),
        btn('复制整套 CSS 变量', () => copy(`:root {\n${vars}\n}`), 'ghost'),
      ),
    )
  }

  textInput.addEventListener('input', () => renderAll(textInput.value))
  picker.addEventListener('input', () => {
    textInput.value = picker.value
    renderAll(picker.value)
  })

  const bar = toolbar(
    textInput,
    picker,
    el('span', { class: 'spacer' }),
    btn('随机取色', () => {
      const b = new Uint8Array(3)
      crypto.getRandomValues(b)
      const hex = `#${Array.from(b, (x) => hex2(x)).join('')}`
      textInput.value = hex
      renderAll(hex)
    }, 'ghost'),
  )

  root.append(
    msg,
    bar,
    el(
      'div',
      { class: 'panes', style: { marginBottom: '12px' } },
      pane('预览', el('div', { style: { padding: '12px' } }, swatchWrap)),
      pane('格式', el('div', { style: { padding: '12px', overflow: 'auto' } }, tableHost)),
    ),
    el(
      'div',
      { class: 'card-box', style: { marginBottom: '12px' } },
      el('div', { class: 'hint', style: { marginBottom: '8px' }, text: '明暗色阶（点击复制）' }),
      rampHost,
    ),
    el('div', { class: 'card-box', style: { marginBottom: '12px' } }, el('div', { class: 'hint', style: { marginBottom: '8px' }, text: '可读性 / WCAG 对比度' }), contrastHost),
    el('div', { class: 'card-box', style: { marginBottom: '12px' } }, el('div', { class: 'hint', style: { marginBottom: '8px' }, text: '派生色（点击复制）' }), alphaHost),
    el('div', { class: 'card-box' }, el('div', { class: 'hint', style: { marginBottom: '8px' }, text: 'Tailwind 式 11 级色阶（点击复制）' }), twHost),
  )

  renderAll(textInput.value)
}
