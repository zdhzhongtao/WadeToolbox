import { load as yamlLoad, dump as yamlDump } from 'js-yaml'
import { el } from '../../core/dom'
import { sendMenu } from '../../core/transfer'
import { btn } from '../../core/ui'
import { parseJSON, workbench } from '../../core/workbench'
import type { Workbench } from '../../core/workbench'

/* ---------------- 类型 ---------------- */

type Fmt = 'json' | 'yaml' | 'toml' | 'xml' | 'csv' | 'markdown'

const FMT_LABEL: Record<Fmt, string> = {
  json: 'JSON',
  yaml: 'YAML',
  toml: 'TOML',
  xml: 'XML',
  csv: 'CSV',
  markdown: 'Markdown 表格',
}

/* ---------------- TOML ---------------- */

/** 去掉行尾注释：只有引号外的 # 才是注释，字符串里的 # 原样保留 */
function stripTomlComment(line: string): string {
  let quote: string | null = null
  for (let i = 0; i < line.length; i++) {
    const ch = line[i]
    if (quote) {
      if (quote === '"' && ch === '\\') {
        i++
        continue
      }
      if (ch === quote) quote = null
      continue
    }
    if (ch === '"' || ch === "'") quote = ch
    else if (ch === '#') return line.slice(0, i)
  }
  return line
}

/** 按分隔符切开，但忽略引号和 {}, [] 里面的分隔符 */
function splitToml(src: string, sep: string): string[] {
  const out: string[] = []
  let depth = 0
  let quote: string | null = null
  let cur = ''
  for (let i = 0; i < src.length; i++) {
    const ch = src[i]
    if (quote) {
      cur += ch
      if (quote === '"' && ch === '\\' && i + 1 < src.length) {
        cur += src[++i]
        continue
      }
      if (ch === quote) quote = null
      continue
    }
    if (ch === '"' || ch === "'") {
      quote = ch
      cur += ch
      continue
    }
    if (ch === '{' || ch === '[') depth++
    else if (ch === '}' || ch === ']') depth--
    if (ch === sep && depth === 0) {
      out.push(cur)
      cur = ''
      continue
    }
    cur += ch
  }
  if (cur.trim()) out.push(cur)
  return out
}

function parseTomlValue(raw: string): unknown {
  const v = raw.trim()
  if (!v) throw new Error('TOML：等号右边没有值')
  if (v.startsWith('"')) {
    if (!/^"(?:[^"\\]|\\.)*"$/.test(v)) throw new Error(`TOML：字符串没闭合或后面有多余内容：${v}`)
    try {
      return JSON.parse(v)
    } catch {
      throw new Error(`TOML：字符串转义看不懂：${v}`)
    }
  }
  if (v.startsWith("'")) {
    if (!/^'[^']*'$/.test(v)) throw new Error(`TOML：字符串没闭合或后面有多余内容：${v}`)
    return v.slice(1, -1)
  }
  if (v === 'true') return true
  if (v === 'false') return false
  if (v.startsWith('{')) {
    if (!v.endsWith('}')) throw new Error(`TOML：内联表没闭合：${v}`)
    return parseTomlInlineTable(v.slice(1, -1))
  }
  if (v.startsWith('[')) {
    if (!v.endsWith(']')) throw new Error(`TOML：数组没闭合：${v}`)
    const body = v.slice(1, -1).trim()
    return body ? splitToml(body, ',').map(parseTomlValue) : []
  }
  const num = Number(v.replace(/_/g, ''))
  if (Number.isFinite(num)) return num
  // 日期时间、多行字符串等还没实现：明确报错，别再悄悄把原文当字符串返回
  throw new Error(`TOML：暂不支持这个值（${v}），目前支持字符串 / 数字 / 布尔 / 数组 / 内联表`)
}

/** 解析键名：支持 "a.b" / 'a b' 这种带引号的键，裸键原样返回 */
function parseTomlKey(raw: string): string {
  const key = raw.trim()
  if (/^".*"$/.test(key) || /^'.*'$/.test(key)) return parseTomlValue(key) as string
  return key
}

function parseTomlInlineTable(body: string): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const entry of splitToml(body, ',')) {
    const eq = entry.indexOf('=')
    if (eq < 0) throw new Error(`TOML：内联表里这一项缺少等号：${entry.trim()}`)
    out[parseTomlKey(entry.slice(0, eq))] = parseTomlValue(entry.slice(eq + 1))
  }
  return out
}

function parseToml(text: string): unknown {
  const root: Record<string, unknown> = {}
  let current: Record<string, unknown> = root

  for (const rawLine of text.split(/\r?\n/)) {
    const line = stripTomlComment(rawLine).trim()
    if (!line) continue

    const arrayTable = /^\[\[(.+)\]\]$/.exec(line)
    if (arrayTable) {
      const path = arrayTable[1].split('.').map((s) => s.trim())
      let node = root
      for (const key of path.slice(0, -1)) {
        if (!node[key] || typeof node[key] !== 'object') node[key] = {}
        node = node[key] as Record<string, unknown>
      }
      const last = path[path.length - 1]
      const arr = (node[last] as unknown[]) ?? []
      const item: Record<string, unknown> = {}
      arr.push(item)
      node[last] = arr
      current = item
      continue
    }

    const table = /^\[(.+)\]$/.exec(line)
    if (table) {
      const path = table[1].split('.').map((s) => s.trim())
      let node = root
      for (const key of path) {
        if (!node[key] || typeof node[key] !== 'object') node[key] = {}
        node = node[key] as Record<string, unknown>
      }
      current = node
      continue
    }

    const eq = line.indexOf('=')
    if (eq < 0) throw new Error(`TOML：这一行既不是表头也不是键值：${line}`)
    const rawKey = line.slice(0, eq).trim()
    if (!rawKey) throw new Error(`TOML：等号左边缺少键名：${line}`)
    current[parseTomlKey(rawKey)] = parseTomlValue(line.slice(eq + 1))
  }
  return root
}

function stringifyToml(value: unknown): string {
  const lines: string[] = []
  const isObj = (v: unknown): v is Record<string, unknown> =>
    Boolean(v) && typeof v === 'object' && !Array.isArray(v)

  /** 裸键只允许字母数字下划线横线，别的必须写成 "a.b" = 1 */
  const tomlKey = (key: string): string => (/^[A-Za-z0-9_-]+$/.test(key) ? key : JSON.stringify(key))

  const scalar = (v: unknown): string => {
    if (typeof v === 'string') return JSON.stringify(v)
    if (typeof v === 'number' || typeof v === 'boolean') return String(v)
    if (v !== null && typeof v === 'object') throw new Error('TOML：数组里混了对象 / 数组，暂不支持')
    // TOML 没有 null：值里混进 null 时明确报错，别悄悄变成空字符串
    throw new Error('TOML 不支持 null 值')
  }

  const inlineArray = (arr: unknown[]): string => `[${arr.map((v) => scalar(v)).join(', ')}]`

  const walk = (obj: Record<string, unknown>, path: string[]): void => {
    const tables: Array<[string, Record<string, unknown>]> = []
    const tableArrays: Array<[string, Array<Record<string, unknown>>]> = []

    for (const [key, val] of Object.entries(obj)) {
      // 对象里的 null 跳过：TOML 没有 null，跳过比变成 "" 丢的信息少
      if (val === null || val === undefined) continue
      if (isObj(val)) tables.push([key, val])
      else if (Array.isArray(val) && val.length > 0 && val.every(isObj)) {
        tableArrays.push([key, val as Array<Record<string, unknown>>])
      } else if (Array.isArray(val)) lines.push(`${tomlKey(key)} = ${inlineArray(val)}`)
      else lines.push(`${tomlKey(key)} = ${scalar(val)}`)
    }

    for (const [key, val] of tableArrays) {
      for (const item of val) {
        lines.push('', `[[${[...path, key].map((k) => tomlKey(k)).join('.')}]]`)
        for (const [k, v] of Object.entries(item)) {
          if (v === null || v === undefined || isObj(v)) continue
          lines.push(`${tomlKey(k)} = ${Array.isArray(v) ? inlineArray(v) : scalar(v)}`)
        }
      }
    }

    for (const [key, val] of tables) {
      lines.push('', `[${[...path, key].map((k) => tomlKey(k)).join('.')}]`)
      walk(val, [...path, key])
    }
  }

  if (!isObj(value)) throw new Error('TOML 顶层必须是对象（键值表），当前是数组或标量')
  walk(value, [])
  return lines.join('\n').replace(/^\n+/, '')
}

/* ---------------- XML ---------------- */

function xmlNodeToValue(node: Element): unknown {
  const attrs: Record<string, unknown> = {}
  for (const attr of Array.from(node.attributes)) attrs[`@${attr.name}`] = attr.value
  // 只取本节点的直接文本：textContent 会把子元素的文本也算进来
  const text = Array.from(node.childNodes)
    .filter((n) => n.nodeType === 3)
    .map((n) => n.textContent ?? '')
    .join('')
    .trim()
  const children = Array.from(node.children)

  // 叶子节点也要先收属性，不能在这里就把属性丢掉
  if (!children.length) return { ...attrs, '#text': text }

  const out: Record<string, unknown> = { ...attrs }
  // 混合内容：本节点的直接文本单独放 #text
  if (text) out['#text'] = text
  for (const child of children) {
    const value = xmlNodeToValue(child)
    const name = child.tagName
    if (out[name] === undefined) out[name] = value
    else if (Array.isArray(out[name])) (out[name] as unknown[]).push(value)
    else out[name] = [out[name], value]
  }
  return out
}

function parseXml(text: string): unknown {
  const doc = new DOMParser().parseFromString(text, 'application/xml')
  const err = doc.querySelector('parsererror')
  if (err) throw new Error(`XML 不合法：${err.textContent?.slice(0, 160) ?? '解析失败'}`)
  const root = doc.documentElement
  return { [root.tagName]: xmlNodeToValue(root) }
}

function stringifyXml(value: unknown, indent = 2): string {
  const pad = (n: number) => ' '.repeat(n * indent)
  const escText = (s: string) => s.replace(/[&<>]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' })[c] ?? c)
  // 属性用双引号包，引号和单引号也得转
  const escAttr = (s: string) =>
    s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' })[c] ?? c)
  /** 标签名必须是合法的 XML 名称，JSON 的 key 里什么字符都有，非法时退回 item */
  const tagName = (raw: string): string => (/^[A-Za-z_][\w.-]*$/.test(raw) ? raw : 'item')
  /** 属性名同理：@ 后面跟的也得是合法名称，否则整份 XML 直接不可解析 */
  const attrName = (raw: string): string => (/^[A-Za-z_][\w.:-]*$/.test(raw) ? raw : 'attr')

  const build = (tag: string, val: unknown, depth: number): string => {
    const name = tagName(tag)
    if (val === null || val === undefined) return `${pad(depth)}<${name}/>`
    if (typeof val !== 'object') return `${pad(depth)}<${name}>${escText(String(val))}</${name}>`
    if (Array.isArray(val)) {
      // 顶层数组必须只有一个根：包一层 <records>，元素统一叫 row
      // 嵌套数组保持同名兄弟节点，来回转换时不额外加层级
      if (depth === 0) {
        const inner = val.map((v) => build('row', v, depth + 1)).join('\n')
        return `${pad(depth)}<${name}>\n${inner}\n${pad(depth)}</${name}>`
      }
      return val.map((v) => build(name, v, depth)).join('\n')
    }

    const obj = val as Record<string, unknown>
    const attrs = Object.entries(obj)
      .filter(([k]) => k.startsWith('@'))
      .map(([k, v]) => ` ${attrName(k.slice(1))}="${escAttr(String(v))}"`)
      .join('')
    const entries = Object.entries(obj).filter(([k]) => !k.startsWith('@') && k !== '#text')
    const textVal = obj['#text']
    const text =
      textVal === null || textVal === undefined || typeof textVal === 'object' ? '' : escText(String(textVal))

    if (!entries.length) return text ? `${pad(depth)}<${name}${attrs}>${text}</${name}>` : `${pad(depth)}<${name}${attrs}/>`
    if (entries.length === 1 && typeof entries[0][1] !== 'object' && !text) {
      return `${pad(depth)}<${name}${attrs}>${escText(String(entries[0][1]))}</${name}>`
    }
    const inner = [
      ...(text ? [`${pad(depth + 1)}${text}`] : []),
      ...entries.map(([k, v]) => build(k, v, depth + 1)),
    ].join('\n')
    return `${pad(depth)}<${name}${attrs}>\n${inner}\n${pad(depth)}</${name}>`
  }

  const doc = (body: string): string => `<?xml version="1.0" encoding="UTF-8"?>\n${body}`
  if (Array.isArray(value)) return doc(build('records', value, 0))
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>
    const keys = Object.keys(obj)
    if (keys.length === 1 && !keys[0].startsWith('@') && keys[0] !== '#text') {
      return doc(build(keys[0], obj[keys[0]], 0))
    }
  }
  return doc(build('root', value, 0))
}

/* ---------------- CSV ---------------- */

function parseCsv(text: string): unknown[] {
  const rows: string[][] = []
  let row: string[] = []
  let cell = ''
  let quoted = false

  for (let i = 0; i < text.length; i++) {
    const ch = text[i]
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') {
          cell += '"'
          i++
        } else quoted = false
      } else cell += ch
      continue
    }
    if (ch === '"') quoted = true
    else if (ch === ',') {
      row.push(cell)
      cell = ''
    } else if (ch === '\n') {
      row.push(cell)
      rows.push(row)
      row = []
      cell = ''
    } else if (ch !== '\r') cell += ch
  }
  if (cell || row.length) {
    row.push(cell)
    rows.push(row)
  }

  const clean = rows.filter((r) => r.some((c) => c.trim() !== ''))
  if (!clean.length) return []
  const header = clean[0]
  return clean.slice(1).map((r) => {
    const obj: Record<string, string> = {}
    header.forEach((h, i) => (obj[h.trim() || `col${i + 1}`] = r[i] ?? ''))
    return obj
  })
}

function stringifyCsv(value: unknown): string {
  const rows = Array.isArray(value) ? value : [value]
  const objs = rows.filter((r): r is Record<string, unknown> => Boolean(r) && typeof r === 'object' && !Array.isArray(r))
  if (!objs.length) throw new Error('CSV 需要对象数组，当前结构转不了')

  const headers: string[] = []
  for (const row of objs) for (const k of Object.keys(row)) if (!headers.includes(k)) headers.push(k)

  const cell = (v: unknown) => {
    const s = v === null || v === undefined ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v)
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }

  return [headers.join(','), ...objs.map((row) => headers.map((h) => cell(row[h])).join(','))].join('\n')
}

/* ---------------- Markdown 表格 ---------------- */

function parseMarkdownTable(text: string): unknown[] {
  const lines = text.split(/\r?\n/).filter((l) => l.trim().startsWith('|'))
  if (lines.length < 2) throw new Error('没找到 Markdown 表格（需要有 | 开头的行）')
  const cells = (line: string): string[] => {
    const src = line.trim().replace(/^\||\|$/g, '')
    const out: string[] = []
    let cur = ''
    for (let i = 0; i < src.length; i++) {
      const ch = src[i]
      // 写的时候把 | 转义成 \|，读的时候遇到 \ 就吞掉它、把后一个字符原样收下
      if (ch === '\\' && i + 1 < src.length) {
        cur += src[i + 1]
        i++
        continue
      }
      if (ch === '|') {
        out.push(cur.trim())
        cur = ''
        continue
      }
      cur += ch
    }
    out.push(cur.trim())
    return out
  }
  const header = cells(lines[0])
  const body = lines.filter((l) => !/^\s*\|?[\s:|-]+\|?\s*$/.test(l)).slice(1)
  return body.map((line) => {
    const parts = cells(line)
    const obj: Record<string, string> = {}
    header.forEach((h, i) => (obj[h || `col${i + 1}`] = parts[i] ?? ''))
    return obj
  })
}

function stringifyMarkdownTable(value: unknown): string {
  const rows = (Array.isArray(value) ? value : [value]).filter(
    (r): r is Record<string, unknown> => Boolean(r) && typeof r === 'object' && !Array.isArray(r),
  )
  if (!rows.length) throw new Error('Markdown 表格需要对象数组')

  const headers: string[] = []
  for (const row of rows) for (const k of Object.keys(row)) if (!headers.includes(k)) headers.push(k)

  // 反斜杠先转义，再把 | 转义，读的时候统一按「\ 吞下一个字符」还原
  const cell = (v: unknown) => String(v ?? '').replace(/\\/g, '\\\\').replace(/\|/g, '\\|').replace(/\n/g, ' ')
  const head = `| ${headers.join(' | ')} |`
  const sep = `| ${headers.map(() => '---').join(' | ')} |`
  const body = rows.map((r) => `| ${headers.map((h) => cell(r[h])).join(' | ')} |`)
  return [head, sep, ...body].join('\n')
}

/* ---------------- 统一入口 ---------------- */

function parse(text: string, fmt: Fmt): unknown {
  switch (fmt) {
    case 'json':
      return parseJSON(text)
    case 'yaml':
      return yamlLoad(text)
    case 'toml':
      return parseToml(text)
    case 'xml':
      return parseXml(text)
    case 'csv':
      return parseCsv(text)
    case 'markdown':
      return parseMarkdownTable(text)
  }
}

function serialize(value: unknown, fmt: Fmt): string {
  switch (fmt) {
    case 'json':
      return JSON.stringify(value, null, 2) ?? ''
    case 'yaml':
      return yamlDump(value, { indent: 2, lineWidth: 120, noRefs: true })
    case 'toml':
      return stringifyToml(value)
    case 'xml':
      return stringifyXml(value)
    case 'csv':
      return stringifyCsv(value)
    case 'markdown':
      return stringifyMarkdownTable(value)
  }
}

/* ---------------- 页面 ---------------- */

/** 「发送到…」只带内容不带格式，按内容猜源格式，猜不出再按 JSON */
function sniffFormat(text: string): Fmt {
  const s = text.trim()
  if (!s) return 'json'
  if (s.startsWith('{') || s.startsWith('[')) return 'json'
  if (s.startsWith('<')) return 'xml'
  const lines = s.split(/\r?\n/).filter((l) => l.trim() !== '')
  // 表头行 + 分隔行 → Markdown 表格
  if (lines.length >= 2 && /^\s*\|.*\|\s*$/.test(lines[0]) && /^\s*\|?[\s:|-]+\|?\s*$/.test(lines[1])) {
    return 'markdown'
  }
  if (lines.some((l) => /^[^#\s[][^=]*=\s*\S/.test(l))) return 'toml'
  if (lines.some((l) => /^[^#\s[][^:]*:\s*\S/.test(l))) return 'yaml'
  return 'json'
}

const SAMPLE = '{"name":"WadeToolbox","version":"0.2.0","tools":[{"id":"convert","on":true}],"author":{"name":"wade"}}'

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  let wb: Workbench
  // 打开发送进来的内容时先按内容嗅探源格式，不能一律当 JSON
  let from: Fmt = ctx?.src ? sniffFormat(ctx.src) : 'json'
  let to: Fmt = 'yaml'

  const fromBar = el('div', { class: 'chips' })
  const toBar = el('div', { class: 'chips' })

  // 「发送到…」的目标要跟着当前输出格式走，静态 kinds 会把内容送错工具
  const makeSendMenu = (): HTMLElement => sendMenu([to], () => wb.current || '')
  let sendMenuEl = makeSendMenu()
  const refreshSendMenu = (): void => {
    const next = makeSendMenu()
    sendMenuEl.replaceWith(next)
    sendMenuEl = next
  }

  const renderChips = (): void => {
    fromBar.innerHTML = ''
    toBar.innerHTML = ''
    for (const f of Object.keys(FMT_LABEL) as Fmt[]) {
      fromBar.append(
        el('button', {
          class: `chip${from === f ? ' on' : ''}`,
          text: FMT_LABEL[f],
          onclick: () => {
            from = f
            renderChips()
            wb.run()
          },
        }),
      )
      toBar.append(
        el('button', {
          class: `chip${to === f ? ' on' : ''}`,
          text: FMT_LABEL[f],
          onclick: () => {
            to = f
            renderChips()
            refreshSendMenu()
            wb.run()
          },
        }),
      )
    }
  }
  renderChips()

  const bar = el(
    'div',
    { class: 'card-box stack', style: { marginBottom: '12px' } },
    el('div', { class: 'row' }, el('span', { class: 'hint', style: { width: '46px' } }, '从'), fromBar),
    el('div', { class: 'row' }, el('span', { class: 'hint', style: { width: '46px' } }, '到'), toBar),
    el(
      'div',
      { class: 'row' },
      btn('⇅ 交换', () => {
        const t = from
        from = to
        to = t
        renderChips()
        refreshSendMenu()
        wb.run()
      }, 'ghost'),
      el('span', { class: 'hint', text: 'CSV / Markdown 表格按「对象数组」处理，第一行自动当表头。' }),
    ),
  )

  wb = workbench(root, {
    toolId: 'convert',
    placeholder: '粘贴源格式内容…',
    outPh: '转换结果…',
    sample: SAMPLE,
    accepts: ['json', 'yaml', 'xml', 'csv', 'markdown', 'text'],
    initial: ctx.src ?? undefined,
    downloadName: 'converted.txt',
    // 发送目标按当前输出格式动态生成，不用静态 produces
    outActions: [sendMenuEl],
    run(text, w) {
      if (!text.trim()) {
        w.setOut('')
        return
      }
      const data = parse(text, from)
      w.setOut(serialize(data, to))
      w.ok(`${FMT_LABEL[from]} → ${FMT_LABEL[to]}`)
    },
  })

  root.insertBefore(bar, root.firstChild)
}
