import { el } from '../../core/dom'
import { workbench } from '../../core/workbench'

type Target = 'fetch' | 'axios' | 'python' | 'go' | 'powershell'

const TARGETS: Array<{ value: Target; label: string }> = [
  { value: 'fetch', label: 'fetch' },
  { value: 'axios', label: 'axios' },
  { value: 'python', label: 'Python requests' },
  { value: 'go', label: 'Go net/http' },
  { value: 'powershell', label: 'PowerShell' },
]

interface Parsed {
  method: string
  url: string
  headers: Array<[string, string]>
  body: string | null
  form: Array<[string, string]>
  user: string | null
  /** --data-binary @file 这类：请求体其实来自文件，生成代码时给个提示 */
  dataFile: string | null
}

function shellSplit(input: string): string[] {
  const out: string[] = []
  let cur = ''
  let quote: string | null = null
  let started = false

  for (let i = 0; i < input.length; i++) {
    const ch = input[i]
    if (quote) {
      if (ch === quote) quote = null
      else if (ch === '\\' && quote === '"' && i + 1 < input.length) {
        cur += input[++i]
      } else cur += ch
      continue
    }
    if (ch === "'" || ch === '"') {
      quote = ch
      started = true
      continue
    }
    if (/\s/.test(ch)) {
      if (cur || started) {
        out.push(cur)
        cur = ''
        started = false
      }
      continue
    }
    if (ch === '\\' && i + 1 < input.length) {
      cur += input[++i]
      continue
    }
    cur += ch
  }
  if (cur || started) out.push(cur)
  return out
}

/** UTF-8 字符串转 Base64（-u 的 Basic Auth 要按 UTF-8 编，不能拿 btoa 直接编中文） */
function base64Utf8(text: string): string {
  const bytes = new TextEncoder().encode(text)
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin)
}

function parseCurl(command: string): Parsed {
  const tokens = shellSplit(command.replace(/\\\r?\n/g, ' '))
  if (!tokens.length) throw new Error('粘贴一条 curl 命令')
  // 允许 `$ curl …` / `sudo curl …` / `CURL.EXE …`：从第一个 curl 开始读
  const start = tokens.findIndex((t) => /^curl(\.exe)?$/i.test(t))
  if (start < 0) throw new Error('命令里要包含 curl（前面可以有 $、sudo 等前缀）')

  const parsed: Parsed = { method: '', url: '', headers: [], body: null, form: [], user: null, dataFile: null }
  const dataParts: string[] = []

  for (let i = start + 1; i < tokens.length; i++) {
    const token = tokens[i]

    /* 连写的短选项（-H"x: y" 经 shellSplit 会粘成 -Hx: y）与 --opt=value 都拆成「选项 + 值」 */
    let opt = token
    let inline: string | null = null
    const glued = /^-(H|d|X|u|F|A|e|b)(.+)$/.exec(token)
    if (glued) {
      opt = `-${glued[1]}`
      inline = glued[2]
    } else if (token.startsWith('--')) {
      const eq = token.indexOf('=')
      if (eq > 2) {
        opt = token.slice(0, eq)
        inline = token.slice(eq + 1)
      }
    }

    const next = (): string => {
      if (inline !== null) return inline
      const v = tokens[++i]
      if (v === undefined) throw new Error(`${token} 后面缺参数`)
      return v
    }

    switch (opt) {
      case '-X':
      case '--request':
        parsed.method = next().toUpperCase()
        break
      case '-H':
      case '--header': {
        const raw = next()
        const idx = raw.indexOf(':')
        if (idx > 0) parsed.headers.push([raw.slice(0, idx).trim(), raw.slice(idx + 1).trim()])
        break
      }
      case '-d':
      case '--data':
      case '--data-raw':
      case '--data-binary':
      case '--data-ascii':
      case '--data-urlencode': {
        const v = next()
        // @file 是「从文件读请求体」，不是字面量；这里只留个提示，别把路径当内容发出去
        if (v.startsWith('@')) parsed.dataFile = v.slice(1)
        else dataParts.push(v)
        break
      }
      case '-F':
      case '--form': {
        const raw = next()
        const idx = raw.indexOf('=')
        if (idx > 0) parsed.form.push([raw.slice(0, idx), raw.slice(idx + 1)])
        break
      }
      case '-u':
      case '--user':
        parsed.user = next()
        break
      case '--url':
        parsed.url = next()
        break
      case '-I':
      case '--head':
        parsed.method = 'HEAD'
        break
      case '-A':
      case '--user-agent':
        parsed.headers.push(['User-Agent', next()])
        break
      case '-e':
      case '--referer':
        parsed.headers.push(['Referer', next()])
        break
      case '-b':
      case '--cookie':
        parsed.headers.push(['Cookie', next()])
        break
      case '-T':
      case '--upload-file':
      case '-o':
      case '--output':
      case '-w':
      case '--write-out':
      case '-c':
      case '--cookie-jar':
      case '--connect-timeout':
      case '-m':
      case '--max-time':
      case '-x':
      case '--proxy':
        next()
        break
      default:
        if (!opt.startsWith('-')) parsed.url = opt
    }
  }

  if (dataParts.length) parsed.body = dataParts.join('&')
  if (!parsed.method) parsed.method = dataParts.length || parsed.dataFile !== null || parsed.form.length ? 'POST' : 'GET'
  if (!parsed.url) throw new Error('没找到 URL')

  if (parsed.body !== null && !parsed.form.length && !parsed.headers.some(([k]) => k.toLowerCase() === 'content-type')) {
    const looksJson = /^\s*[{[]/.test(parsed.body)
    parsed.headers.push(['Content-Type', looksJson ? 'application/json' : 'application/x-www-form-urlencoded'])
  }

  if (parsed.user && !parsed.headers.some(([k]) => k.toLowerCase() === 'authorization')) {
    // curl -u 的语义是 user:password；只给了 user 时按空密码处理，界面上再提示
    const raw = parsed.user.includes(':') ? parsed.user : `${parsed.user}:`
    parsed.headers.push(['Authorization', `Basic ${base64Utf8(raw)}`])
  }

  // 同名头合并：fetch/axios 里重复对象键会互相覆盖，PowerShell 哈希表会直接报错
  const merged: Array<[string, string]> = []
  for (const [k, v] of parsed.headers) {
    const hit = merged.find(([mk]) => mk.toLowerCase() === k.toLowerCase())
    if (hit) hit[1] = `${hit[1]}, ${v}`
    else merged.push([k, v])
  }
  parsed.headers = merged

  return parsed
}

const q = (s: string) => JSON.stringify(s)
const py = (s: string) => JSON.stringify(s)
const goStr = (s: string) => JSON.stringify(s)

/** -F 的值：@ 开头表示上传文件，;type= / ;filename= 是 curl 的附加参数 */
function formField(raw: string): { file: string | null; value: string } {
  const isFile = raw.startsWith('@')
  const value = (isFile ? raw.slice(1) : raw).replace(/;type=[^;]*/gi, '').replace(/;filename=[^;]*/gi, '')
  return { file: isFile ? value : null, value }
}

/** multipart 的 Content-Type 带 boundary，必须由运行时生成，手写一定是错的 */
function headersOf(p: Parsed): Array<[string, string]> {
  if (!p.form.length) return p.headers
  return p.headers.filter(([k]) => k.toLowerCase() !== 'content-type')
}

function toFetch(p: Parsed): string {
  const lines: string[] = []
  if (p.form.length) {
    lines.push('const body = new FormData()')
    for (const [k, v] of p.form) {
      const f = formField(v)
      if (f.file) lines.push(`body.append(${q(k)}, ${q(f.file)}) // TODO: 原命令是 @${f.file}，需换成 File 对象（如 input.files[0]）`)
      else lines.push(`body.append(${q(k)}, ${q(f.value)})`)
    }
    lines.push('')
  }
  lines.push('const res = await fetch(' + q(p.url) + ', {', `  method: ${q(p.method)},`)
  const headers = headersOf(p)
  if (headers.length) {
    lines.push('  headers: {')
    for (const [k, v] of headers) lines.push(`    ${q(k)}: ${q(v)},`)
    lines.push('  },')
  }
  if (p.form.length) lines.push('  body,')
  else if (p.body !== null) lines.push(`  body: ${q(p.body)},`)
  lines.push('})', '', 'const data = await res.json()', 'console.log(data)')
  return lines.join('\n')
}

function toAxios(p: Parsed): string {
  const lines: string[] = [`import axios from 'axios'`, '']
  if (p.form.length) {
    lines.push('const body = new FormData()')
    for (const [k, v] of p.form) {
      const f = formField(v)
      if (f.file) lines.push(`body.append(${q(k)}, ${q(f.file)}) // TODO: 原命令是 @${f.file}，需换成 File 对象`)
      else lines.push(`body.append(${q(k)}, ${q(f.value)})`)
    }
    lines.push('')
  }
  lines.push('const { data } = await axios({', `  url: ${q(p.url)},`, `  method: ${q(p.method.toLowerCase())},`)
  const headers = headersOf(p)
  if (headers.length) {
    lines.push('  headers: {')
    for (const [k, v] of headers) lines.push(`    ${q(k)}: ${q(v)},`)
    lines.push('  },')
  }
  if (p.form.length) lines.push('  data: body,')
  else if (p.body !== null) lines.push(`  data: ${q(p.body)},`)
  lines.push('})', '', 'console.log(data)')
  return lines.join('\n')
}

function toPython(p: Parsed): string {
  const lines: string[] = ['import requests', '', `url = ${py(p.url)}`]
  const headers = headersOf(p)
  if (headers.length) {
    lines.push('headers = {')
    for (const [k, v] of headers) lines.push(`    ${py(k)}: ${py(v)},`)
    lines.push('}')
  } else lines.push('headers = {}')

  const formData = p.form.filter(([, v]) => !v.startsWith('@'))
  const formFiles = p.form.filter(([, v]) => v.startsWith('@'))
  if (p.form.length) {
    if (formData.length) {
      lines.push('', 'form_data = {')
      for (const [k, v] of formData) lines.push(`    ${py(k)}: ${py(formField(v).value)},`)
      lines.push('}')
    }
    if (formFiles.length) {
      lines.push('', 'files = {')
      for (const [k, v] of formFiles) lines.push(`    ${py(k)}: open(${py(formField(v).file ?? '')}, "rb"),`)
      lines.push('}')
    }
    const args = ['headers=headers']
    if (formData.length) args.push('data=form_data')
    if (formFiles.length) args.push('files=files')
    lines.push('', `resp = requests.request(${py(p.method)}, url, ${args.join(', ')}, timeout=30)`)
  } else {
    if (p.body !== null) lines.push('', `body = ${py(p.body)}`)
    lines.push('')
    const bodyArg = p.body !== null ? ', data=body' : ''
    lines.push(`resp = requests.request(${py(p.method)}, url, headers=headers${bodyArg}, timeout=30)`)
  }
  lines.push('print(resp.status_code, resp.text)')
  return lines.join('\n')
}

function toGo(p: Parsed): string {
  const imports = p.form.length
    ? ['"bytes"', '"fmt"', '"io"', '"mime/multipart"', '"net/http"']
    : ['"fmt"', '"io"', '"net/http"', '"strings"']
  const lines: string[] = ['package main', '', 'import (']
  for (const imp of imports) lines.push(`\t${imp}`)
  lines.push(')', '', 'func main() {')
  if (p.form.length) {
    lines.push('\tvar buf bytes.Buffer', '\tmw := multipart.NewWriter(&buf)')
    for (const [k, v] of p.form) {
      const f = formField(v)
      if (f.file) lines.push(`\t// 文件字段 ${goStr(k)}：用 mw.CreateFormFile(${goStr(k)}, ${goStr(f.file)}) 自己写入`)
      else lines.push(`\t_ = mw.WriteField(${goStr(k)}, ${goStr(f.value)})`)
    }
    lines.push('\tif err := mw.Close(); err != nil {', '\t\tpanic(err)', '\t}', '')
  } else if (p.body !== null) {
    lines.push(`\tbody := strings.NewReader(${goStr(p.body)})`)
  } else lines.push('\tvar body io.Reader')
  const bodyArg = p.form.length ? '&buf' : 'body'
  lines.push(`\treq, err := http.NewRequest(${goStr(p.method)}, ${goStr(p.url)}, ${bodyArg})`, '\tif err != nil {', '\t\tpanic(err)', '\t}')
  for (const [k, v] of headersOf(p)) lines.push(`\treq.Header.Set(${goStr(k)}, ${goStr(v)})`)
  if (p.form.length) lines.push('\treq.Header.Set("Content-Type", mw.FormDataContentType())')
  lines.push(
    '',
    '\tresp, err := http.DefaultClient.Do(req)',
    '\tif err != nil {',
    '\t\tpanic(err)',
    '\t}',
    '\tdefer resp.Body.Close()',
    '\tout, _ := io.ReadAll(resp.Body)',
    '\tfmt.Println(resp.Status)',
    '\tfmt.Println(string(out))',
    '}',
  )
  return lines.join('\n')
}

/**
 * PowerShell 单引号字符串：值里的 ' 写成 ''，$() 之类不会被插值。
 * 单引号里反引号不生效，所以真实换行用 "`n" 拼接；含换行时整体加括号，避免当参数时被拆开。
 */
function psStr(s: string): string {
  const lit = (part: string): string => `'${part.replace(/'/g, "''")}'`
  const parts = s.split(/\r\n|\r|\n/)
  if (parts.length === 1) return lit(s)
  return `(${parts.map(lit).join(' + "`n" + ')})`
}

function toPowerShell(p: Parsed): string {
  const lines: string[] = []
  const headers = headersOf(p)
  if (headers.length) {
    lines.push('$headers = @{')
    for (const [k, v] of headers) lines.push(`  ${psStr(k)} = ${psStr(v)}`)
    lines.push('}', '')
  }
  if (p.form.length) {
    lines.push('$form = @{')
    for (const [k, v] of p.form) {
      const f = formField(v)
      if (f.file) lines.push(`  ${psStr(k)} = Get-Item ${psStr(f.file)} # TODO: 确认文件路径（原命令 @${f.file}）`)
      else lines.push(`  ${psStr(k)} = ${psStr(f.value)}`)
    }
    lines.push('}', '')
  }
  const parts = [
    `-Uri ${psStr(p.url)}`,
    `-Method ${psStr(p.method)}`,
    headers.length ? '-Headers $headers' : '',
    p.form.length ? '-Form $form' : p.body !== null ? `-Body ${psStr(p.body)}` : '',
  ].filter(Boolean)
  lines.push(`$resp = Invoke-RestMethod ${parts.join(' `\n  ')}`)
  lines.push('$resp | ConvertTo-Json -Depth 8')
  return lines.join('\n')
}

const GEN: Record<Target, (p: Parsed) => string> = {
  fetch: toFetch,
  axios: toAxios,
  python: toPython,
  go: toGo,
  powershell: toPowerShell,
}

/** 请求体其实来自文件时，各语言用不同注释符给个 TODO */
const COMMENT: Record<Target, string> = {
  fetch: '//',
  axios: '//',
  python: '#',
  go: '//',
  powershell: '#',
}

const SAMPLE = `curl -X POST 'https://api.example.com/v1/orders' \\
  -H 'Content-Type: application/json' \\
  -H 'Authorization: Bearer eyJhbGciOi...' \\
  -d '{"sku":"A-1001","qty":2}'`

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  let target: Target = 'fetch'
  const chips = el('div', { class: 'chips' })
  let wb: ReturnType<typeof workbench>

  function paint(): void {
    chips.innerHTML = ''
    for (const t of TARGETS) {
      chips.append(
        el('button', {
          class: `chip${target === t.value ? ' on' : ''}`,
          text: t.label,
          onclick: () => {
            target = t.value
            paint()
            wb.run()
          },
        }),
      )
    }
  }

  wb = workbench(root, {
    toolId: 'curl',
    placeholder: '粘贴 curl 命令（支持多行，行尾反斜杠也行）…',
    outPh: '生成的代码…',
    sample: SAMPLE,
    initial: ctx.src ?? undefined,
    produces: ['code'],
    downloadName: 'request.txt',
    run(text, w) {
      if (!text.trim()) {
        w.setOut('')
        return
      }
      const parsed = parseCurl(text)
      const note = parsed.dataFile
        ? `${COMMENT[target]} TODO: 请求体来自文件 ${parsed.dataFile}（原命令 @${parsed.dataFile}），请自行读取文件内容后填入\n\n`
        : ''
      w.setOut(note + GEN[target](parsed))

      // URL 校验放在 setOut 之后、ok 之前：哪怕格式不完整也别把生成好的代码清空
      let host = ''
      try {
        host = new URL(parsed.url).host
      } catch {
        host = ''
      }
      const extra = parsed.user ? ` · Basic Auth ${parsed.user.split(':')[0]}` : ''
      const noPass = parsed.user && !parsed.user.includes(':') ? '（-u 没写密码，已按空密码生成，请自行补上）' : ''
      if (!host) {
        w.ok(`⚠ URL 缺协议（http:// 或 https://），生成代码里的地址需要补全：${parsed.url}`)
        return
      }
      w.ok(`${parsed.method} ${host}${extra}${noPass}`)
    },
  })

  paint()
  root.insertBefore(el('div', { class: 'card-box row', style: { marginBottom: '12px' } }, el('span', { class: 'hint', text: '目标语言' }), chips), root.firstChild)
}
