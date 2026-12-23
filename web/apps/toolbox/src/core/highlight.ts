import { escapeHtml } from './dom'

/** 超大 JSON 不拆海量 <span> 节点，退回纯文本转义避免主线程卡死 */
const HIGHLIGHT_MAX_CHARS = 200_000

/** 给已经格式化好的 JSON 字符串上色，返回可安全插入的 HTML */
export function highlightJSON(raw: string): string {
  if (raw.length > HIGHLIGHT_MAX_CHARS) return escapeHtml(raw)

  const re = /("(?:\\u[a-fA-F0-9]{4}|\\[^u]|[^\\"])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g
  const parts: string[] = []
  let last = 0
  let m: RegExpExecArray | null

  while ((m = re.exec(raw)) !== null) {
    if (m.index > last) parts.push(escapeHtml(raw.slice(last, m.index)))
    const [full, str, colon, lit, num] = m
    if (str !== undefined) {
      parts.push(`<span class="tok-${colon ? 'key' : 'str'}">${escapeHtml(str)}</span>`)
      if (colon) parts.push(escapeHtml(colon))
    } else if (lit !== undefined) {
      parts.push(`<span class="tok-bool">${lit}</span>`)
    } else if (num !== undefined) {
      parts.push(`<span class="tok-num">${escapeHtml(num)}</span>`)
    }
    last = m.index + full.length
  }
  if (last < raw.length) parts.push(escapeHtml(raw.slice(last)))
  return parts.join('')
}

/** 把字节偏移换算成行列号（1 起） */
export function locate(text: string, pos: number): { line: number; col: number } {
  const clamped = Math.max(0, Math.min(pos, text.length))
  let line = 1
  let lastNl = -1
  let idx = text.indexOf('\n')
  while (idx !== -1 && idx < clamped) {
    line++
    lastNl = idx
    idx = text.indexOf('\n', idx + 1)
  }
  return { line, col: clamped - lastNl }
}

/**
 * 从 JSON.parse 的报错消息里还原出错位置。
 * V8 的消息有两种形态：
 *   `... in JSON at position 6 (line 1 column 7)`   ← 新版本带 position
 *   `Unexpected token ']', "[1,2,3,]" is not valid JSON`  ← 最常见的那类，俩都没有
 * 所以位置拿不到时返回 null，调用方别再假装能定位。
 */
export function jsonErrorPosition(msg: string, text: string): { line: number; col: number } | null {
  const pos = /position (\d+)/i.exec(msg)
  if (pos) return locate(text, Number(pos[1]))

  const lc = /line (\d+) column (\d+)/i.exec(msg)
  if (lc) return { line: Number(lc[1]), col: Number(lc[2]) }

  // 输入被截断：位置就是结尾
  if (/Unexpected end|end of JSON input|Unterminated/i.test(msg)) {
    return locate(text, text.length)
  }
  return null
}

