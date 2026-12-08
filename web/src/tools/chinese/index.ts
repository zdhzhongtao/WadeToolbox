import { Converter } from 'opencc-js'
import { pinyin } from 'pinyin-pro'
import { el } from '../../core/dom'
import { workbench } from '../../core/workbench'

type Mode = 'cn2tw' | 'cn2hk' | 't2cn' | 'pinyin' | 'pinyinPlain' | 'initials' | 'toHalf' | 'toFull'

const MODES: Array<{ value: Mode; label: string }> = [
  { value: 'cn2tw', label: '简体 → 繁体（台湾）' },
  { value: 'cn2hk', label: '简体 → 繁体（香港）' },
  { value: 't2cn', label: '繁体 → 简体' },
  { value: 'pinyin', label: '拼音（带声调）' },
  { value: 'pinyinPlain', label: '拼音（无声调）' },
  { value: 'initials', label: '拼音首字母' },
  { value: 'toHalf', label: '全角 → 半角' },
  { value: 'toFull', label: '半角 → 全角' },
]

type ConvMode = 'cn2tw' | 'cn2hk' | 'tw2cn' | 'hk2cn'

/** opencc 词典在模块加载时同步构造很贵（几百毫秒），改成用到哪个才建哪个 */
const converters = new Map<ConvMode, (text: string) => string>()

const CONV_OPTIONS: Record<ConvMode, { from: string; to: string }> = {
  cn2tw: { from: 'cn', to: 'tw' },
  cn2hk: { from: 'cn', to: 'hk' },
  tw2cn: { from: 'tw', to: 'cn' },
  hk2cn: { from: 'hk', to: 'cn' },
}

/** 取（并缓存）一个转换器；词典加载失败返回 null，由 UI 兜底提示 */
function converter(mode: ConvMode): ((text: string) => string) | null {
  const cached = converters.get(mode)
  if (cached) return cached
  try {
    const made = Converter(CONV_OPTIONS[mode])
    converters.set(mode, made)
    return made
  } catch {
    return null
  }
}

/** 这几组全角字符没有「减 0xFEE0」的规律，单独列出来（FF61–FF9F 是半角片假名，本来就是半角，不动） */
const HALF_CHARS: Record<string, string> = {
  '\uFF5F': '(',
  '\uFF60': ')',
  '\uFFE0': '¢',
  '\uFFE1': '£',
  '\uFFE2': '¬',
  '\uFFE3': '¯',
  '\uFFE4': '¦',
  '\uFFE5': '¥',
  '\uFFE6': '₩',
}

/** 全角 → 半角：ASCII 全角区折回，扩展标点查表，全角空格单独还原 */
export function toHalf(text: string): string {
  return text
    .replace(/[\uFF01-\uFF5E]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
    .replace(/[\uFF5F-\uFF9F\uFFE0-\uFFE6]/g, (c) => HALF_CHARS[c] ?? c)
    .replace(/\u3000/g, ' ')
}

/** 半角 → 全角：只转半角字母 / 数字 / 标点，普通空格不动（否则代码缩进全变 U+3000） */
export function toFull(text: string): string {
  return text.replace(/[\u0021-\u007E]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0xfee0))
}

export function convert(text: string, mode: Mode): string | null {
  switch (mode) {
    case 'cn2tw': {
      const c = converter('cn2tw')
      return c ? c(text) : null
    }
    case 'cn2hk': {
      const c = converter('cn2hk')
      return c ? c(text) : null
    }
    case 't2cn': {
      // 先过台湾词典再过香港词典：单用 tw 转不出「衞」，单用 hk 又转不出「著 → 着」
      const tw = converter('tw2cn')
      const hk = converter('hk2cn')
      return tw && hk ? hk(tw(text)) : null
    }
    case 'pinyin':
      return pinyin(text, { toneType: 'symbol', type: 'string', nonZh: 'consecutive' })
    case 'pinyinPlain':
      return pinyin(text, { toneType: 'none', type: 'string', nonZh: 'consecutive' })
    case 'initials':
      // 首字母缩写默认连成一串：w m z w → wmzw
      return pinyin(text, { pattern: 'first', toneType: 'none', type: 'string', nonZh: 'consecutive', separator: '' })
    case 'toHalf':
      return toHalf(text)
    case 'toFull':
      return toFull(text)
  }
}

const SAMPLE = '我们在维护一个关账平台，支持简体与繁體互转、拼音标注，还有全角ＡＢＣ和半角abc。'

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  let mode: Mode = 'cn2tw'
  const chips = el('div', { class: 'chips' })
  let wb: ReturnType<typeof workbench>

  function paint(): void {
    chips.innerHTML = ''
    for (const m of MODES) {
      chips.append(
        el('button', {
          class: `chip${mode === m.value ? ' on' : ''}`,
          text: m.label,
          onclick: () => {
            mode = m.value
            paint()
            wb.run()
          },
        }),
      )
    }
  }

  wb = workbench(root, {
    toolId: 'chinese',
    placeholder: '粘贴中文…',
    outPh: '转换结果…',
    sample: SAMPLE,
    initial: ctx.src ?? undefined,
    produces: ['text'],
    downloadName: 'chinese.txt',
    run(text, w) {
      if (!text.trim()) {
        w.setOut('')
        return
      }
      const out = convert(text, mode)
      if (out === null) {
        w.fail('繁简词典加载失败，可改用拼音 / 全半角')
        return
      }
      w.setOut(out)
      w.ok()
    },
  })

  paint()
  root.insertBefore(el('div', { class: 'card-box row', style: { marginBottom: '12px' } }, chips), root.firstChild)
}
