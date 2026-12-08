import { el } from '../../core/dom'
import { parseJSON, workbench } from '../../core/workbench'

type Lang = 'ts' | 'go' | 'java' | 'csharp' | 'python'

const LANG_LABEL: Record<Lang, string> = {
  ts: 'TypeScript',
  go: 'Go',
  java: 'Java',
  csharp: 'C#',
  python: 'Python',
}

interface Field {
  key: string
  node: Node
  optional: boolean
}

type Node =
  | { kind: 'prim'; t: 'string' | 'number' | 'boolean' | 'null' | 'any' }
  | { kind: 'array'; item: Node }
  | { kind: 'object'; name: string; fields: Field[] }
  | { kind: 'union'; types: Node[] }

/* ---------------- 类型推导 ---------------- */

function pascal(raw: string): string {
  const parts = raw
    .replace(/[^a-zA-Z0-9\u4e00-\u9fa5]+/g, ' ')
    .trim()
    .split(/\s+/)
    .filter(Boolean)
  const s = parts.map((p) => p.charAt(0).toUpperCase() + p.slice(1)).join('')
  return /^[A-Za-z]/.test(s) ? s : `T${s}`
}

function mergeNodes(a: Node, b: Node): Node {
  if (a.kind === 'object' && b.kind === 'object') {
    const fields = [...a.fields]
    for (const bf of b.fields) {
      const hit = fields.find((f) => f.key === bf.key)
      if (hit) {
        hit.node = mergeNodes(hit.node, bf.node)
        hit.optional = hit.optional || bf.optional
      } else {
        fields.push({ ...bf, optional: true })
      }
    }
    return { kind: 'object', name: a.name, fields }
  }
  if (a.kind === 'array' && b.kind === 'array') return { kind: 'array', item: mergeNodes(a.item, b.item) }
  if (a.kind === 'prim' && b.kind === 'prim') {
    if (a.t === b.t) return a
    const pair = new Set([a.t, b.t])
    if (pair.has('null') && pair.size === 2) return a.t === 'null' ? b : a
    return { kind: 'prim', t: 'any' }
  }
  if (a.kind === 'union') return mergeUnion(a.types, b)
  if (b.kind === 'union') return mergeUnion(b.types, a)
  // 同一数组里对象和标量混排：退成联合类型，TS 输出 A | B，别的语言退化成 any / Object
  return { kind: 'union', types: [a, b] }
}

function sameKind(a: Node, b: Node): boolean {
  if (a.kind !== b.kind) return false
  // 两个不同的对象类型不能按名字合并，各自出接口
  if (a.kind === 'object' && b.kind === 'object') return a.name === b.name
  return true
}

function mergeUnion(types: Node[], extra: Node): Node {
  const list = [...types]
  const add = (node: Node): void => {
    if (node.kind === 'union') {
      node.types.forEach(add)
      return
    }
    const idx = list.findIndex((x) => sameKind(x, node))
    if (idx >= 0) list[idx] = mergeNodes(list[idx], node)
    else list.push(node)
  }
  add(extra)
  return list.length === 1 ? list[0] : { kind: 'union', types: list }
}

function infer(value: unknown, name: string, used: Set<string>): Node {
  if (value === null) return { kind: 'prim', t: 'null' }
  if (Array.isArray(value)) {
    if (!value.length) return { kind: 'array', item: { kind: 'prim', t: 'any' } }
    const itemName = name.endsWith('s') ? name.slice(0, -1) : `${name}Item`
    return {
      kind: 'array',
      item: value.slice(1).reduce<Node>((acc, v) => mergeNodes(acc, infer(v, itemName, used)), infer(value[0], itemName, used)),
    }
  }
  if (typeof value === 'object') {
    let typeName = pascal(name)
    let n = 2
    while (used.has(typeName)) typeName = `${pascal(name)}${n++}`
    used.add(typeName)
    const fields: Field[] = Object.entries(value as Record<string, unknown>).map(([key, val]) => ({
      key,
      node: infer(val, key, used),
      optional: val === null,
    }))
    return { kind: 'object', name: typeName, fields }
  }
  if (typeof value === 'string') return { kind: 'prim', t: 'string' }
  if (typeof value === 'number') return { kind: 'prim', t: 'number' }
  if (typeof value === 'boolean') return { kind: 'prim', t: 'boolean' }
  return { kind: 'prim', t: 'any' }
}

function collect(node: Node, out: Node[] = []): Node[] {
  if (node.kind === 'object') {
    out.push(node)
    node.fields.forEach((f) => collect(f.node, out))
  } else if (node.kind === 'array') collect(node.item, out)
  else if (node.kind === 'union') node.types.forEach((t) => collect(t, out))
  return out
}

/* ---------------- 各语言输出 ---------------- */

function emitTS(root: Node): string {
  const out: string[] = []
  for (const node of collect(root).filter((n): n is Extract<Node, { kind: 'object' }> => n.kind === 'object')) {
    out.push(`export interface ${node.name} {`)
    for (const f of node.fields) {
      const key = /^[A-Za-z_$][\w$]*$/.test(f.key) ? f.key : JSON.stringify(f.key)
      out.push(`  ${key}${f.optional ? '?' : ''}: ${tsType(f.node)}`)
    }
    out.push('}', '')
  }
  return out.join('\n').trimEnd()
}

function tsType(n: Node): string {
  if (n.kind === 'prim') return n.t === 'null' ? 'null' : n.t
  if (n.kind === 'array') {
    const inner = tsType(n.item)
    return /[|&]/.test(inner) ? `(${inner})[]` : `${inner}[]`
  }
  if (n.kind === 'union') {
    const parts = [...new Set(n.types.map((t) => tsType(t)))]
    return parts.includes('any') ? 'any' : parts.join(' | ')
  }
  return n.name
}

function goType(n: Node): string {
  if (n.kind === 'prim') return n.t === 'number' ? 'float64' : n.t === 'boolean' ? 'bool' : n.t === 'any' || n.t === 'null' ? 'interface{}' : 'string'
  if (n.kind === 'array') return `[]${goType(n.item)}`
  if (n.kind === 'union') return 'interface{}'
  return n.name
}

function snapKey(key: string): string {
  const s = key.replace(/[^A-Za-z0-9]+/g, ' ').trim().split(/\s+/)
  return pascal(s.join(' ') || 'Field')
}

/**
 * 清洗后的标识符会撞车（user_id / userId 都变成 UserId），
 * 按字段顺序追加 _2 / _3；空名回退 fallback。
 */
function uniqueNames(keys: string[], clean: (key: string) => string, fallback = 'Field'): string[] {
  const used = new Set<string>()
  return keys.map((key) => {
    const base = clean(key) || fallback
    let name = base
    let n = 2
    while (used.has(name)) name = `${base}_${n++}`
    used.add(name)
    return name
  })
}

function emitGo(root: Node): string {
  const out: string[] = []
  for (const node of collect(root).filter((n): n is Extract<Node, { kind: 'object' }> => n.kind === 'object')) {
    out.push(`type ${node.name} struct {`)
    const names = uniqueNames(node.fields.map((f) => f.key), snapKey)
    node.fields.forEach((f, i) => {
      out.push(`\t${names[i]} ${goType(f.node)} \`json:"${f.key}${f.optional ? ',omitempty' : ''}"\``)
    })
    out.push('}', '')
  }
  return out.join('\n').trimEnd()
}

function javaType(n: Node): string {
  if (n.kind === 'prim') {
    if (n.t === 'number') return 'Double'
    if (n.t === 'boolean') return 'Boolean'
    if (n.t === 'any' || n.t === 'null') return 'Object'
    return 'String'
  }
  if (n.kind === 'array') return `List<${javaType(n.item)}>`
  if (n.kind === 'union') return 'Object'
  return n.name
}

function emitJava(root: Node): string {
  const nodes = collect(root).filter((n): n is Extract<Node, { kind: 'object' }> => n.kind === 'object')
  const out: string[] = ['import java.util.List;', '']
  for (const node of nodes) {
    out.push(`public class ${node.name} {`)
    const names = uniqueNames(node.fields.map((f) => f.key), (key) => key.replace(/[^A-Za-z0-9_]/g, '_'))
    node.fields.forEach((f, i) => {
      out.push(`    public ${javaType(f.node)} ${names[i]};`)
    })
    out.push('}', '')
  }
  return out.join('\n').trimEnd()
}

function csType(n: Node): string {
  if (n.kind === 'prim') {
    if (n.t === 'number') return 'double'
    if (n.t === 'boolean') return 'bool'
    if (n.t === 'any' || n.t === 'null') return 'object?'
    return 'string'
  }
  if (n.kind === 'array') return `List<${csType(n.item).replace('?', '')}>`
  if (n.kind === 'union') return 'object'
  return n.name
}

function emitCSharp(root: Node): string {
  const nodes = collect(root).filter((n): n is Extract<Node, { kind: 'object' }> => n.kind === 'object')
  const out: string[] = ['using System.Collections.Generic;', '']
  for (const node of nodes) {
    out.push(`public class ${node.name}`, '{')
    const names = uniqueNames(node.fields.map((f) => f.key), snapKey)
    node.fields.forEach((f, i) => {
      const type = csType(f.node)
      // object? 这类类型自带 ?，别再拼一个变成 object??
      const nullable = type.endsWith('?') ? '' : '?'
      out.push(`    public ${type}${nullable} ${names[i]} { get; set; }`)
    })
    out.push('}', '')
  }
  return out.join('\n').trimEnd()
}

function pyType(n: Node): string {
  if (n.kind === 'prim') {
    if (n.t === 'number') return 'float'
    if (n.t === 'boolean') return 'bool'
    if (n.t === 'any' || n.t === 'null') return 'Any'
    return 'str'
  }
  if (n.kind === 'array') return `List[${pyType(n.item)}]`
  if (n.kind === 'union') return 'Any'
  return n.name
}

function emitPython(root: Node): string {
  const nodes = collect(root).filter((n): n is Extract<Node, { kind: 'object' }> => n.kind === 'object')
  const out: string[] = ['from dataclasses import dataclass', 'from typing import Any, List, Optional', '']
  for (const node of nodes) {
    out.push('@dataclass', `class ${node.name}:`)
    if (!node.fields.length) out.push('    pass')
    const names = uniqueNames(node.fields.map((f) => f.key), (key) => key.replace(/[^A-Za-z0-9_]/g, '_'), 'field')
    node.fields.forEach((f, i) => {
      const type = pyType(f.node)
      out.push(`    ${names[i]}: ${f.optional ? `Optional[${type}]` : type}`)
    })
    out.push('')
  }
  return out.join('\n').trimEnd()
}

const EMIT: Record<Lang, (n: Node) => string> = {
  ts: emitTS,
  go: emitGo,
  java: emitJava,
  csharp: emitCSharp,
  python: emitPython,
}

/* ---------------- 页面 ---------------- */

const SAMPLE = JSON.stringify(
  {
    id: 1024,
    name: 'WadeToolbox',
    active: true,
    tags: ['dev', 'offline'],
    owner: { name: 'wade', email: 'wade@example.com' },
    items: [{ sku: 'A-1', price: 9.9, qty: 2 }],
  },
  null,
  2,
)

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  let lang: Lang = 'ts'
  const chips = el('div', { class: 'chips' })
  let wb: ReturnType<typeof workbench>

  function paint(): void {
    chips.innerHTML = ''
    for (const key of Object.keys(LANG_LABEL) as Lang[]) {
      chips.append(
        el('button', {
          class: `chip${lang === key ? ' on' : ''}`,
          text: LANG_LABEL[key],
          onclick: () => {
            lang = key
            paint()
            wb.run()
          },
        }),
      )
    }
  }

  wb = workbench(root, {
    toolId: 'codegen',
    placeholder: '粘贴一段 JSON 样例…',
    outPh: '类型定义…',
    sample: SAMPLE,
    initial: ctx.src ?? undefined,
    produces: ['code', 'ts'],
    downloadName: 'types.txt',
    controls: [],
    run(text, w) {
      if (!text.trim()) {
        w.setOut('')
        return
      }
      const data = parseJSON(text)
      // 根是标量时下面生成不出任何类型，别再报「已生成」
      if (!data || typeof data !== 'object') throw new Error('JSON 根必须是对象或数组')
      const rootNode = infer(data, 'Root', new Set<string>())
      w.setOut(EMIT[lang](rootNode))
      w.ok(`已按 ${LANG_LABEL[lang]} 生成`)
    },
  })

  paint()
  const box = el('div', { class: 'card-box row', style: { marginBottom: '12px' } }, el('span', { class: 'hint', text: '目标语言' }), chips)
  root.insertBefore(box, root.firstChild)
}
