import { el } from '../../core/dom'
import { debounce } from '../../core/kit'
import { parseJSON, workbench } from '../../core/workbench'

type Mode = 'query' | 'flatten' | 'unflatten' | 'stats'

const MODES: Array<{ value: Mode; label: string; hint: string }> = [
  { value: 'query', label: 'JSONPath 查询', hint: '例如 $.tools[*].name、$..id' },
  { value: 'flatten', label: '扁平化', hint: '把嵌套结构压成 a.b.0.c 一行一个' },
  { value: 'unflatten', label: '还原', hint: '把上面的扁平结构还原成树' },
  { value: 'stats', label: '结构统计', hint: '节点数、深度、类型分布' },
]

/* ---------------- JSONPath（够用版） ---------------- */

interface Token {
  type: 'key' | 'index' | 'wildcard' | 'descend'
  value?: string
}

function tokenize(path: string): Token[] {
  const src = path.trim().replace(/^\$/, '')
  const tokens: Token[] = []
  let i = 0

  while (i < src.length) {
    const ch = src[i]
    if (ch === '.') {
      if (src[i + 1] === '.') {
        const m = /^\.\.([A-Za-z0-9_$-]+|\*)/.exec(src.slice(i))
        if (!m) throw new Error('.. 后面要跟字段名')
        tokens.push(m[1] === '*' ? { type: 'descend' } : { type: 'descend', value: m[1] })
        i += m[0].length
        continue
      }
      const m = /^\.([A-Za-z0-9_$-]+|\*)/.exec(src.slice(i))
      if (!m) throw new Error('「.」后面要跟字段名')
      tokens.push(m[1] === '*' ? { type: 'wildcard' } : { type: 'key', value: m[1] })
      i += m[0].length
      continue
    }
    if (ch === '[') {
      const end = src.indexOf(']', i)
      if (end < 0) throw new Error('方括号没闭合')
      const inner = src.slice(i + 1, end).trim()
      if (inner === '*') tokens.push({ type: 'wildcard' })
      else if (/^-?\d+$/.test(inner)) tokens.push({ type: 'index', value: inner })
      else {
        const m = /^['"](.+)['"]$/.exec(inner)
        if (!m) throw new Error(`看不懂的选择器：[${inner}]`)
        tokens.push({ type: 'key', value: m[1] })
      }
      i = end + 1
      continue
    }
    if (/[A-Za-z0-9_$-]/.test(ch)) {
      const m = /^[A-Za-z0-9_$-]+/.exec(src.slice(i))
      if (!m) break
      tokens.push({ type: 'key', value: m[0] })
      i += m[0].length
      continue
    }
    throw new Error(`路径里有多余字符：${ch}`)
  }
  return tokens
}

function descend(value: unknown, key: string | undefined, out: unknown[]): void {
  if (key === undefined) out.push(value)
  else if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>
    if (Object.hasOwn(obj, key)) out.push(obj[key])
  }
  if (value && typeof value === 'object') {
    for (const child of Object.values(value as Record<string, unknown>)) descend(child, key, out)
  }
}

function query(data: unknown, path: string): unknown[] {
  let nodes: unknown[] = [data]
  for (const token of tokenize(path)) {
    const next: unknown[] = []
    for (const node of nodes) {
      if (token.type === 'descend') {
        descend(node, token.value, next)
        continue
      }
      if (token.type === 'wildcard') {
        if (Array.isArray(node)) next.push(...node)
        else if (node && typeof node === 'object') next.push(...Object.values(node as Record<string, unknown>))
        continue
      }
      if (token.type === 'index') {
        const idx = Number(token.value)
        if (Array.isArray(node)) {
          const target = node[idx < 0 ? node.length + idx : idx]
          if (target !== undefined) next.push(target)
        }
        continue
      }
      if (node && typeof node === 'object' && !Array.isArray(node)) {
        const obj = node as Record<string, unknown>
        // 用 hasOwn：$.constructor 这种键不能命中原型链上的继承属性
        if (token.value !== undefined && Object.hasOwn(obj, token.value)) next.push(obj[token.value])
      }
    }
    nodes = next
  }
  return nodes
}

/* ---------------- 扁平化 ---------------- */

/** 扁平化时把 key 里的分隔符和反斜杠转义，否则 {"a.b":1} 会和 {"a":{"b":1}} 撞车 */
function escapeKey(key: string, sep: string): string {
  const escapedSep = sep.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return key.replace(/\\/g, '\\\\').replace(new RegExp(escapedSep, 'g'), `\\${sep}`)
}

/** 按未转义的分隔符切路径，是 escapeKey 的逆操作 */
function splitPath(path: string, sep: string): string[] {
  const parts: string[] = []
  let cur = ''
  let i = 0
  while (i < path.length) {
    if (path[i] === '\\' && path.startsWith(sep, i + 1)) {
      cur += sep
      i += 1 + sep.length
      continue
    }
    if (path[i] === '\\' && path[i + 1] === '\\') {
      cur += '\\'
      i += 2
      continue
    }
    if (path.startsWith(sep, i)) {
      parts.push(cur)
      cur = ''
      i += sep.length
      continue
    }
    cur += path[i]
    i++
  }
  parts.push(cur)
  return parts
}

/** 这些键名写进普通对象会动到原型链，还原时直接拒绝 */
const UNSAFE_KEYS = new Set(['__proto__', 'constructor', 'prototype'])

function flatten(value: unknown, prefix = '', out: Record<string, unknown> = {}, sep = '.'): Record<string, unknown> {
  if (value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length === 0) {
    out[prefix || ''] = {}
    return out
  }
  if (Array.isArray(value) && value.length === 0) {
    out[prefix || ''] = []
    return out
  }
  if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
      const key = prefix ? `${prefix}${sep}${escapeKey(k, sep)}` : escapeKey(k, sep)
      flatten(v, key, out, sep)
    }
    return out
  }
  out[prefix] = value
  return out
}

function unflatten(flat: Record<string, unknown>, sep = '.'): unknown {
  // 空原型对象：__proto__ 只会是普通自有键，写不进去 Object.prototype
  const root: Record<string, unknown> = Object.create(null)
  for (const [path, value] of Object.entries(flat)) {
    const parts = splitPath(path, sep)
    let node = root as Record<string, unknown> | unknown[]
    for (let i = 0; i < parts.length; i++) {
      const key = parts[i]
      if (UNSAFE_KEYS.has(key)) throw new Error(`键名「${key}」不能用于还原（会污染原型链）`)
      const last = i === parts.length - 1
      const asIndex = /^\d+$/.test(key)
      if (last) {
        if (Array.isArray(node) && asIndex) node[Number(key)] = value
        else (node as Record<string, unknown>)[key] = value
        break
      }
      const nextKey = parts[i + 1]
      const nextIsIndex = /^\d+$/.test(nextKey)
      let next: unknown
      if (Array.isArray(node) && asIndex) {
        const idx = Number(key)
        if (!Object.hasOwn(node, idx)) node[idx] = nextIsIndex ? [] : Object.create(null)
        next = node[idx]
      } else {
        const obj = node as Record<string, unknown>
        if (!Object.hasOwn(obj, key)) obj[key] = nextIsIndex ? [] : Object.create(null)
        next = obj[key]
      }
      if (!next || typeof next !== 'object') {
        throw new Error(`路径冲突：「${parts.slice(0, i + 1).join(sep)}」已经是值，不能继续往上挂「${path}」`)
      }
      node = next as Record<string, unknown> | unknown[]
    }
  }
  return root
}

/* ---------------- 统计 ---------------- */

interface Stats {
  nodes: number
  objects: number
  arrays: number
  strings: number
  numbers: number
  booleans: number
  nulls: number
  depth: number
}

function walkStats(value: unknown, depth: number, s: Stats): number {
  s.nodes++
  s.depth = Math.max(s.depth, depth)
  if (value === null) {
    s.nulls++
    return depth
  }
  if (Array.isArray(value)) {
    s.arrays++
    value.forEach((v) => walkStats(v, depth + 1, s))
    return depth
  }
  if (typeof value === 'object') {
    s.objects++
    Object.values(value as Record<string, unknown>).forEach((v) => walkStats(v, depth + 1, s))
    return depth
  }
  if (typeof value === 'string') s.strings++
  else if (typeof value === 'number') s.numbers++
  else if (typeof value === 'boolean') s.booleans++
  return depth
}

/* ---------------- 页面 ---------------- */

const SAMPLE = JSON.stringify(
  {
    store: {
      book: [
        { category: 'reference', author: 'Nigel Rees', title: 'Sayings of the Century', price: 8.95 },
        { category: 'fiction', author: 'Evelyn Waugh', title: 'Sword of Honour', price: 12.99 },
      ],
      bicycle: { color: 'red', price: 19.95 },
    },
    id: 42,
  },
  null,
  2,
)

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  let mode: Mode = 'query'
  const chips = el('div', { class: 'chips' })
  const argInput = el('input', { class: 'inp w-md', value: '$..price' })
  const argLabel = el('span', { class: 'hint', text: '路径' })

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
            argLabel.style.display = mode === 'query' || mode === 'flatten' || mode === 'unflatten' ? '' : 'none'
            argInput.style.display = argLabel.style.display
            argInput.value = mode === 'query' ? '$..price' : '.'
            paint()
            wb.run()
          },
        }),
      )
    }
  }

  wb = workbench(root, {
    toolId: 'json-tools',
    placeholder: '粘贴 JSON…',
    outPh: '查询结果 / 扁平结果…',
    sample: SAMPLE,
    initial: ctx.src ?? undefined,
    produces: ['json', 'text'],
    downloadName: 'json-result.json',
    run(text, w) {
      if (!text.trim()) {
        w.setOut('')
        return
      }
      const data = parseJSON(text)

      if (mode === 'query') {
        const path = argInput.value.trim() || '$'
        const hits = query(data, path)
        w.setOut(JSON.stringify(hits.length === 1 ? hits[0] : hits, null, 2) ?? '')
        w.ok(`命中 ${hits.length} 处`)
        return
      }

      if (mode === 'flatten') {
        const flat = flatten(data, '', {}, argInput.value.trim() || '.')
        w.setOut(JSON.stringify(flat, null, 2) ?? '')
        w.ok(`${Object.keys(flat).length} 个叶子节点`)
        return
      }

      if (mode === 'unflatten') {
        if (!data || typeof data !== 'object' || Array.isArray(data)) {
          throw new Error('还原需要「键 → 值」形式的扁平对象')
        }
        w.setOut(JSON.stringify(unflatten(data as Record<string, unknown>, argInput.value.trim() || '.'), null, 2) ?? '')
        w.ok('已还原')
        return
      }

      const s: Stats = { nodes: 0, objects: 0, arrays: 0, strings: 0, numbers: 0, booleans: 0, nulls: 0, depth: 0 }
      walkStats(data, 1, s)
      w.setOut(
        [
          `总节点      ${s.nodes}`,
          `对象        ${s.objects}`,
          `数组        ${s.arrays}`,
          `字符串      ${s.strings}`,
          `数字        ${s.numbers}`,
          `布尔        ${s.booleans}`,
          `null        ${s.nulls}`,
          `最大深度    ${s.depth}`,
          `字节大小    ${new Blob([text]).size} B`,
        ].join('\n'),
      )
      w.ok()
    },
  })

  paint()
  const box = el(
    'div',
    { class: 'card-box stack', style: { marginBottom: '12px' } },
    el('div', { class: 'row' }, chips),
    el('div', { class: 'row' }, argLabel, argInput),
  )
  root.insertBefore(box, root.firstChild)
  // 每敲一个字符都整段 JSON.parse 太浪费，防抖一下
  argInput.addEventListener('input', debounce(() => wb.run(), 200))
}
