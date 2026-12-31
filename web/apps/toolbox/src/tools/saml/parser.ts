/**
 * SAML 2.0 智能解码、安全 XML 解析、AuthnRequest/Response 与 IdP/SP Metadata 提取、
 * 实时有效期诊断与脱敏 Markdown 排障摘要生成。
 *
 * 100% 浏览器内存离线运行：零网络请求、零本地存储、零 innerHTML。
 * XML 解析在浏览器中优先使用原生 `DOMParser`，在无 DOMParser 的 Node/Vitest 环境中
 * 自动回退至零依赖递归下降纯 TS XML 解析器。
 */

export type SamlEncodingFormat =
  | 'xml'
  | 'base64'
  | 'url-base64'
  | 'redirect-deflate'
  | 'redirect-url'

export interface DecodedSamlInput {
  xml: string
  format: SamlEncodingFormat
  formatLabel: string
  steps: string[]
  queryParamName?: 'SAMLRequest' | 'SAMLResponse'
  relayState?: string
  sigAlg?: string
  hasSignatureParam?: boolean
}

export type TimeWindowStatus = 'valid' | 'not_yet_valid' | 'expired' | 'unknown'

export interface TimeWindowDiagnosis {
  status: TimeWindowStatus
  deltaMs?: number
  label: string
}

export interface SamlClaim {
  name: string
  friendlyName?: string
  nameFormat?: string
  values: string[]
}

export interface SamlAssertionSummary {
  id?: string
  issuer?: string
  issueInstant?: string
  nameId?: string
  nameIdFormat?: string
  recipient?: string
  notBefore?: string
  notOnOrAfter?: string
  subjectNotOnOrAfter?: string
  validity: TimeWindowDiagnosis
  audiences: string[]
  authnInstant?: string
  sessionIndex?: string
  authnContextClassRef?: string
  claims: SamlClaim[]
}

export interface SamlResponseResult {
  kind: 'response'
  rootName: string
  id?: string
  inResponseTo?: string
  issueInstant?: string
  destination?: string
  version?: string
  issuer?: string
  statusCode?: string
  subStatusCode?: string
  statusShort?: string
  statusOk: boolean
  statusMessage?: string
  hasEncryptedAssertion: boolean
  hasSignature: boolean
  signatureMethod?: string
  digestMethod?: string
  hasSignatureValue: boolean
  certificates: string[]
  assertion?: SamlAssertionSummary
  assertions: SamlAssertionSummary[]
  rawXml: string
}

export interface SamlAuthnRequestResult {
  kind: 'authn-request'
  rootName: string
  id?: string
  issueInstant?: string
  version?: string
  destination?: string
  issuer?: string
  acsUrl?: string
  protocolBinding?: string
  protocolBindingShort?: string
  forceAuthn?: string
  isPassive?: string
  providerName?: string
  nameIdPolicyFormat?: string
  nameIdPolicyAllowCreate?: string
  requestedAuthnContext?: string
  hasSignature: boolean
  signatureMethod?: string
  hasSignatureValue: boolean
  certificates: string[]
  rawXml: string
}

export interface SamlLogoutResult {
  kind: 'logout'
  rootName: 'LogoutRequest' | 'LogoutResponse'
  id?: string
  inResponseTo?: string
  issueInstant?: string
  destination?: string
  issuer?: string
  nameId?: string
  sessionIndex?: string
  statusCode?: string
  statusShort?: string
  statusOk?: boolean
  statusMessage?: string
  hasSignature: boolean
  hasSignatureValue: boolean
  certificates: string[]
  rawXml: string
}

export interface SamlEndpoint {
  binding: string
  bindingShort: string
  location: string
  responseLocation?: string
  index?: string
  isDefault?: boolean
}

export interface SamlMetadataCertificate {
  role: 'IDP' | 'SP'
  use: 'signing' | 'encryption' | 'unspecified'
  base64: string
}

export interface SamlIdpDescriptor {
  ssoServices: SamlEndpoint[]
  sloServices: SamlEndpoint[]
  nameIdFormats: string[]
  wantAuthnRequestsSigned?: boolean
  certificates: SamlMetadataCertificate[]
}

export interface SamlSpDescriptor {
  acsServices: SamlEndpoint[]
  sloServices: SamlEndpoint[]
  nameIdFormats: string[]
  authnRequestsSigned?: boolean
  wantAssertionsSigned?: boolean
  certificates: SamlMetadataCertificate[]
}

export interface SamlEntityMetadata {
  entityID: string
  validUntil?: string
  validUntilDiagnosis?: TimeWindowDiagnosis
  cacheDuration?: string
  idp?: SamlIdpDescriptor
  sp?: SamlSpDescriptor
}

export interface SamlMetadataResult {
  kind: 'metadata'
  rootName: 'EntityDescriptor' | 'EntitiesDescriptor'
  entities: SamlEntityMetadata[]
  rawXml: string
}

export type SamlParseResult =
  | SamlResponseResult
  | SamlAuthnRequestResult
  | SamlLogoutResult
  | SamlMetadataResult

export interface CertSummaryForMarkdown {
  role?: string
  use?: string
  subject?: string
  notAfter?: string
  validityLabel?: string
  sha256?: string
}

export interface SummaryOptions {
  decoded?: Pick<DecodedSamlInput, 'formatLabel' | 'queryParamName' | 'relayState' | 'sigAlg' | 'hasSignatureParam'>
  certSummaries?: CertSummaryForMarkdown[]
  now?: Date
}

/* ---------------- 内部 XML 抽象树 ---------------- */

interface XmlElement {
  localName: string
  tagName: string
  attributes: Record<string, string>
  textContent: string
  children: XmlElement[]
}

const MAX_INFLATE_BYTES = 16 * 1024 * 1024
const TEXT_DECODER = new TextDecoder('utf-8', { fatal: false })
const TEXT_ENCODER = new TextEncoder()

function localNameOf(tagName: string): string {
  const idx = tagName.indexOf(':')
  return idx >= 0 ? tagName.slice(idx + 1) : tagName
}

function unescapeXml(s: string): string {
  return s.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|lt|gt|amp|quot|apos);/g, (whole, entity: string) => {
    switch (entity) {
      case 'lt':
        return '<'
      case 'gt':
        return '>'
      case 'amp':
        return '&'
      case 'quot':
        return '"'
      case 'apos':
        return "'"
      default:
        if (entity.startsWith('#x')) {
          const code = parseInt(entity.slice(2), 16)
          return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : whole
        }
        if (entity.startsWith('#')) {
          const code = parseInt(entity.slice(1), 10)
          return Number.isFinite(code) && code > 0 && code <= 0x10ffff ? String.fromCodePoint(code) : whole
        }
        return whole
    }
  })
}

function domElementToXmlElement(node: Element): XmlElement {
  const attributes: Record<string, string> = {}
  for (let i = 0; i < node.attributes.length; i++) {
    const attr = node.attributes[i]
    attributes[attr.name] = attr.value
  }
  const children: XmlElement[] = []
  for (let i = 0; i < node.childNodes.length; i++) {
    const child = node.childNodes[i]
    if (child.nodeType === 1 /* ELEMENT_NODE */) {
      children.push(domElementToXmlElement(child as Element))
    }
  }
  return {
    localName: node.localName || localNameOf(node.tagName),
    tagName: node.tagName,
    attributes,
    textContent: node.textContent ?? '',
    children,
  }
}

/** 零依赖纯 TS 递归下降 XML 解析器（用于 Node / Vitest 等无 DOMParser 环境） */
function parseXmlFallback(src: string): XmlElement {
  const len = src.length
  let pos = 0

  function skipWs(): void {
    while (pos < len && /\s/.test(src[pos])) pos++
  }

  function skipProlog(): void {
    while (pos < len) {
      skipWs()
      if (src.startsWith('<?', pos)) {
        const end = src.indexOf('?>', pos + 2)
        if (end < 0) throw new Error('XML 声明未闭合')
        pos = end + 2
        continue
      }
      if (src.startsWith('<!--', pos)) {
        const end = src.indexOf('-->', pos + 4)
        if (end < 0) throw new Error('XML 注释未闭合')
        pos = end + 3
        continue
      }
      if (src.startsWith('<!DOCTYPE', pos)) {
        let depth = 0
        pos += 9
        while (pos < len) {
          const ch = src[pos++]
          if (ch === '[') depth++
          else if (ch === ']') depth = Math.max(0, depth - 1)
          else if (ch === '>' && depth === 0) break
        }
        continue
      }
      break
    }
  }

  function readName(): string {
    const start = pos
    while (pos < len && /[A-Za-z0-9_.:-]/.test(src[pos])) pos++
    if (pos === start) throw new Error(`XML 标签名无效（位置 ${pos}）`)
    return src.slice(start, pos)
  }

  function parseElement(): XmlElement {
    if (src[pos] !== '<') throw new Error(`XML 语法错误：预期 "<"（位置 ${pos}）`)
    pos++
    const tagName = readName()
    const attributes: Record<string, string> = {}
    let selfClosing = false

    while (pos < len) {
      skipWs()
      if (src.startsWith('/>', pos)) {
        pos += 2
        selfClosing = true
        break
      }
      if (src[pos] === '>') {
        pos++
        break
      }
      const attrName = readName()
      skipWs()
      if (src[pos] !== '=') throw new Error(`XML 属性 "${attrName}" 缺少 "="`)
      pos++
      skipWs()
      const quote = src[pos]
      if (quote !== '"' && quote !== "'") throw new Error(`XML 属性 "${attrName}" 缺少引号`)
      pos++
      const valEnd = src.indexOf(quote, pos)
      if (valEnd < 0) throw new Error(`XML 属性 "${attrName}" 引号未闭合`)
      attributes[attrName] = unescapeXml(src.slice(pos, valEnd))
      pos = valEnd + 1
    }

    const children: XmlElement[] = []
    let textBuf = ''

    if (!selfClosing) {
      while (pos < len) {
        if (src.startsWith('</', pos)) {
          pos += 2
          const closeName = readName()
          skipWs()
          if (src[pos] !== '>') throw new Error(`XML 结束标签 </${closeName}> 未闭合`)
          pos++
          if (closeName !== tagName) {
            throw new Error(`XML 标签不匹配：打开 <${tagName}>，关闭 </${closeName}>`)
          }
          return {
            localName: localNameOf(tagName),
            tagName,
            attributes,
            textContent: textBuf,
            children,
          }
        }
        if (src.startsWith('<!--', pos)) {
          const end = src.indexOf('-->', pos + 4)
          if (end < 0) throw new Error('XML 注释未闭合')
          pos = end + 3
          continue
        }
        if (src.startsWith('<![CDATA[', pos)) {
          const end = src.indexOf(']]>', pos + 9)
          if (end < 0) throw new Error('XML CDATA 未闭合')
          textBuf += src.slice(pos + 9, end)
          pos = end + 3
          continue
        }
        if (src.startsWith('<?', pos)) {
          const end = src.indexOf('?>', pos + 2)
          if (end < 0) throw new Error('XML 处理指令未闭合')
          pos = end + 2
          continue
        }
        if (src[pos] === '<') {
          const child = parseElement()
          children.push(child)
          textBuf += child.textContent
          continue
        }
        const nextLt = src.indexOf('<', pos)
        const stop = nextLt < 0 ? len : nextLt
        textBuf += unescapeXml(src.slice(pos, stop))
        pos = stop
      }
      throw new Error(`XML 标签 <${tagName}> 未闭合`)
    }

    return {
      localName: localNameOf(tagName),
      tagName,
      attributes,
      textContent: '',
      children,
    }
  }

  skipProlog()
  if (pos >= len || src[pos] !== '<') {
    throw new Error('输入不是有效的 XML 文档')
  }
  return parseElement()
}

function parseXmlSafe(xml: string): XmlElement {
  const cleaned = xml.replace(/^\uFEFF/, '').trim()
  if (!cleaned) throw new Error('XML 内容为空')
  if (/<!ENTITY\b/i.test(cleaned)) {
    throw new Error('出于安全考虑，拒绝解析包含 <!ENTITY 的 XML 文档（防 XXE / 实体扩展）')
  }

  if (typeof DOMParser !== 'undefined') {
    const doc = new DOMParser().parseFromString(cleaned, 'application/xml')
    const errNode =
      doc.getElementsByTagName('parsererror')[0] ??
      doc.getElementsByTagNameNS('http://www.mozilla.org/newlayout/xml/parsererror.xml', 'parsererror')[0]
    if (errNode) {
      const msg = (errNode.textContent ?? '').trim().slice(0, 180)
      throw new Error(`XML 解析失败：${msg || '格式不合法'}`)
    }
    const root = doc.documentElement
    if (!root) throw new Error('XML 文档缺少根元素')
    return domElementToXmlElement(root)
  }

  return parseXmlFallback(cleaned)
}

/* ---------------- 编解码与 HTTP-Redirect DeflateRaw ---------------- */

function tryBase64ToBytes(raw: string): Uint8Array | null {
  const clean = raw.replace(/\s+/g, '').replace(/-/g, '+').replace(/_/g, '/')
  if (clean.length < 4) return null
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(clean)) return null
  const rem = clean.length % 4
  if (rem === 1) return null
  const padded = rem === 0 ? clean : clean + '='.repeat(4 - rem)
  try {
    const bin = atob(padded)
    const out = new Uint8Array(bin.length)
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
    return out
  } catch {
    return null
  }
}

function looksLikeXml(text: string): boolean {
  const t = text.replace(/^\uFEFF/, '').trimStart()
  return t.startsWith('<')
}

async function inflateBytes(bytes: Uint8Array, format: 'deflate-raw' | 'deflate'): Promise<Uint8Array> {
  if (typeof DecompressionStream === 'undefined') {
    throw new Error('当前运行环境不支持原生 DecompressionStream')
  }
  const ds = new DecompressionStream(format)
  const writer = ds.writable.getWriter()
  const reader = ds.readable.getReader()

  // 吞掉异步 write rejection，防止异常流产生 unhandledRejection；真实错误会在 reader.read() 中抛出
  const writePromise = writer
    .write(new Uint8Array(bytes))
    .then(() => writer.close())
    .catch(() => {
      try {
        void writer.abort()
      } catch {
        /* ignore */
      }
    })

  const chunks: Uint8Array[] = []
  let total = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      if (value) {
        total += value.byteLength
        if (total > MAX_INFLATE_BYTES) {
          await reader.cancel()
          throw new Error('解压后 XML 超过 16 MB 安全上限，已中止解压')
        }
        chunks.push(value)
      }
    }
  } finally {
    await writePromise
  }

  const merged = new Uint8Array(total)
  let offset = 0
  for (const c of chunks) {
    merged.set(c, offset)
    offset += c.byteLength
  }
  return merged
}

async function tryInflateXml(bytes: Uint8Array): Promise<{ xml: string; algo: string } | null> {
  try {
    const raw = await inflateBytes(bytes, 'deflate-raw')
    const xml = TEXT_DECODER.decode(raw)
    if (looksLikeXml(xml)) return { xml, algo: 'DeflateRaw' }
  } catch (err) {
    if (err instanceof Error && err.message.includes('安全上限')) throw err
  }
  try {
    const raw = await inflateBytes(bytes, 'deflate')
    const xml = TEXT_DECODER.decode(raw)
    if (looksLikeXml(xml)) return { xml, algo: 'Deflate' }
  } catch (err) {
    if (err instanceof Error && err.message.includes('安全上限')) throw err
  }
  return null
}

/** 将 XML 编码为 HTTP-Redirect Binding 用的 URL-Encoded Base64(DeflateRaw(xml)) */
export async function encodeRedirectDeflateRaw(xml: string): Promise<string> {
  if (typeof CompressionStream === 'undefined') {
    throw new Error('当前环境不支持原生 CompressionStream')
  }
  const cs = new CompressionStream('deflate-raw')
  const writer = cs.writable.getWriter()
  const reader = cs.readable.getReader()
  const writePromise = writer.write(TEXT_ENCODER.encode(xml)).then(() => writer.close())

  const chunks: Uint8Array[] = []
  let total = 0
  try {
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      if (value) {
        total += value.byteLength
        chunks.push(value)
      }
    }
  } finally {
    await writePromise
  }

  const merged = new Uint8Array(total)
  let offset = 0
  for (const c of chunks) {
    merged.set(c, offset)
    offset += c.byteLength
  }
  let bin = ''
  for (let i = 0; i < merged.length; i += 0x8000) {
    bin += String.fromCharCode(...merged.subarray(i, i + 0x8000))
  }
  return encodeURIComponent(btoa(bin))
}

function safeDecodeURIComponent(raw: string): string | null {
  try {
    return decodeURIComponent(raw.replace(/\+/g, '%2B'))
  } catch {
    return null
  }
}

/**
 * 智能识别并解码 SAML 输入：
 * 明文 XML / 标准 Base64 / URL-Encoded Base64 / HTTP-Redirect DeflateRaw / 完整 Redirect URL
 */
export async function decodeSamlInput(rawInput: string): Promise<DecodedSamlInput> {
  const trimmed = rawInput.replace(/^\uFEFF/, '').trim()
  if (!trimmed) throw new Error('请粘贴 SAML 报文、Metadata XML 或 HTTP-Redirect 链接')

  // 1. 明文 XML
  if (looksLikeXml(trimmed)) {
    return {
      xml: trimmed,
      format: 'xml',
      formatLabel: '明文 XML',
      steps: ['明文 XML'],
    }
  }

  // 1b. URL 编码后的明文 XML（以 %3C 开头）
  if (/^%3c/i.test(trimmed)) {
    try {
      const decoded = decodeURIComponent(trimmed)
      if (looksLikeXml(decoded)) {
        return {
          xml: decoded.trim(),
          format: 'xml',
          formatLabel: 'URL 编码明文 XML',
          steps: ['URL-Decode', '明文 XML'],
        }
      }
    } catch {
      /* continue */
    }
  }

  // 2. 完整 HTTP-Redirect URL 或 Query 片段（含 SAMLRequest / SAMLResponse）
  const queryMatch = /(?:^|[?&])(SAMLRequest|SAMLResponse)=([^&#\s]+)/i.exec(trimmed)
  if (queryMatch) {
    const paramName = queryMatch[1].toLowerCase() === 'samlrequest' ? 'SAMLRequest' : 'SAMLResponse'
    const encodedPayload = queryMatch[2]
    const qsStart = trimmed.indexOf('?')
    const queryStr = qsStart >= 0 ? trimmed.slice(qsStart + 1).split('#')[0] : trimmed.split('#')[0]
    const params = new URLSearchParams(queryStr)
    const relayState = params.get('RelayState') ?? undefined
    const sigAlg = params.get('SigAlg') ?? undefined
    const hasSignatureParam = Boolean(params.get('Signature'))

    const sub = await decodeSamlInput(encodedPayload)
    return {
      ...sub,
      format: sub.format === 'redirect-deflate' ? 'redirect-deflate' : 'redirect-url',
      formatLabel: `Redirect URL（${paramName} · ${sub.formatLabel}）`,
      steps: [`提取 ${paramName}`, ...sub.steps],
      queryParamName: paramName,
      relayState,
      sigAlg,
      hasSignatureParam,
    }
  }

  // 3. 标准 Base64 / Base64URL（直接得到 XML 或 DeflateRaw）
  const hasPercent = /%[0-9a-fA-F]{2}/.test(trimmed)
  if (!hasPercent) {
    const b64Bytes = tryBase64ToBytes(trimmed)
    if (b64Bytes) {
      const asText = TEXT_DECODER.decode(b64Bytes)
      if (looksLikeXml(asText)) {
        return {
          xml: asText.trim(),
          format: 'base64',
          formatLabel: 'Base64',
          steps: ['Base64-Decode', 'UTF-8 XML'],
        }
      }
      const inflated = await tryInflateXml(b64Bytes)
      if (inflated) {
        return {
          xml: inflated.xml.trim(),
          format: 'redirect-deflate',
          formatLabel: `HTTP-Redirect ${inflated.algo}`,
          steps: ['Base64-Decode', `Inflate (${inflated.algo})`, 'UTF-8 XML'],
        }
      }
    }
  }

  // 4. URL-Encoded Base64 或 URL-Encoded Base64(DeflateRaw)
  if (hasPercent) {
    const urlDecoded = safeDecodeURIComponent(trimmed)
    if (urlDecoded) {
      if (looksLikeXml(urlDecoded)) {
        return {
          xml: urlDecoded.trim(),
          format: 'xml',
          formatLabel: 'URL 编码明文 XML',
          steps: ['URL-Decode', '明文 XML'],
        }
      }
      const b64Bytes = tryBase64ToBytes(urlDecoded)
      if (b64Bytes) {
        const asText = TEXT_DECODER.decode(b64Bytes)
        if (looksLikeXml(asText)) {
          return {
            xml: asText.trim(),
            format: 'url-base64',
            formatLabel: 'URL-Encoded Base64',
            steps: ['URL-Decode', 'Base64-Decode', 'UTF-8 XML'],
          }
        }
        const inflated = await tryInflateXml(b64Bytes)
        if (inflated) {
          return {
            xml: inflated.xml.trim(),
            format: 'redirect-deflate',
            formatLabel: `HTTP-Redirect ${inflated.algo} (URL+Base64)`,
            steps: ['URL-Decode', 'Base64-Decode', `Inflate (${inflated.algo})`, 'UTF-8 XML'],
          }
        }
      }
    }
  }

  throw new Error('未能识别为有效的 SAML 报文（支持明文 XML / Base64 / URL-Encoded Base64 / HTTP-Redirect DeflateRaw）')
}

/* ---------------- XML 遍历辅助 ---------------- */

function findChild(el: XmlElement, localName: string): XmlElement | undefined {
  return el.children.find((c) => c.localName === localName)
}

function findChildren(el: XmlElement, localName: string): XmlElement[] {
  return el.children.filter((c) => c.localName === localName)
}

function findDescendants(el: XmlElement, localName: string): XmlElement[] {
  const out: XmlElement[] = []
  for (const c of el.children) {
    if (c.localName === localName) out.push(c)
    out.push(...findDescendants(c, localName))
  }
  return out
}

function attrOf(el: XmlElement, name: string): string | undefined {
  const v = el.attributes[name]
  return v !== undefined && v !== '' ? v : undefined
}

function childText(el: XmlElement, localName: string): string | undefined {
  const node = findChild(el, localName)
  const text = node?.textContent.trim()
  return text ? text : undefined
}

function shortUri(uri: string | undefined): string | undefined {
  if (!uri) return undefined
  const parts = uri.split(/[:/]/)
  return parts[parts.length - 1] || uri
}

export function abbreviateBinding(binding: string): string {
  const lower = binding.toLowerCase()
  if (lower.includes('http-redirect')) return 'HTTP-Redirect'
  if (lower.includes('http-post-simplesign')) return 'HTTP-POST-SimpleSign'
  if (lower.includes('http-post')) return 'HTTP-POST'
  if (lower.includes('http-artifact')) return 'HTTP-Artifact'
  if (lower.includes('soap')) return 'SOAP'
  if (lower.includes('paos')) return 'PAOS'
  return shortUri(binding) ?? binding
}

function formatDurationHuman(absMs: number): string {
  const totalSec = Math.floor(absMs / 1000)
  if (totalSec < 60) return `${totalSec} 秒`
  const days = Math.floor(totalSec / 86400)
  const hours = Math.floor((totalSec % 86400) / 3600)
  const mins = Math.floor((totalSec % 3600) / 60)
  const secs = totalSec % 60
  if (days > 0) return hours > 0 ? `${days} 天 ${hours} 小时` : `${days} 天`
  if (hours > 0) return mins > 0 ? `${hours} 小时 ${mins} 分` : `${hours} 小时`
  return secs > 0 ? `${mins} 分 ${secs} 秒` : `${mins} 分钟`
}

/** 实时对比 NotBefore / NotOnOrAfter 与当前 UTC 时间 */
export function evaluateTimeWindow(
  notBefore?: string,
  notOnOrAfter?: string,
  now: Date = new Date(),
): TimeWindowDiagnosis {
  const nowMs = now.getTime()
  const nbMs = notBefore ? Date.parse(notBefore) : Number.NaN
  const naMs = notOnOrAfter ? Date.parse(notOnOrAfter) : Number.NaN
  const hasNb = Number.isFinite(nbMs)
  const hasNa = Number.isFinite(naMs)

  if (!hasNb && !hasNa) {
    return { status: 'unknown', label: '未包含 NotBefore / NotOnOrAfter 有效期声明' }
  }
  if (hasNb && nowMs < nbMs) {
    const delta = nbMs - nowMs
    return {
      status: 'not_yet_valid',
      deltaMs: delta,
      label: `尚未生效（距生效还有 ${formatDurationHuman(delta)}）`,
    }
  }
  if (hasNa && nowMs >= naMs) {
    const delta = nowMs - naMs
    return {
      status: 'expired',
      deltaMs: -delta,
      label: `已过期（已超时 ${formatDurationHuman(delta)}）`,
    }
  }
  if (hasNa) {
    const delta = naMs - nowMs
    return {
      status: 'valid',
      deltaMs: delta,
      label: `有效（剩余 ${formatDurationHuman(delta)}）`,
    }
  }
  return {
    status: 'valid',
    label: '已生效（未设置 NotOnOrAfter 截止时间）',
  }
}

function extractCertificates(el: XmlElement): string[] {
  const seen = new Set<string>()
  const out: string[] = []
  for (const node of findDescendants(el, 'X509Certificate')) {
    const clean = node.textContent.replace(/\s+/g, '')
    if (clean && !seen.has(clean)) {
      seen.add(clean)
      out.push(clean)
    }
  }
  return out
}

function extractSignatureInfo(el: XmlElement): {
  hasSignature: boolean
  signatureMethod?: string
  digestMethod?: string
  hasSignatureValue: boolean
} {
  const sig = findDescendants(el, 'Signature')[0]
  if (!sig) return { hasSignature: false, hasSignatureValue: false }
  const sigMethod = findDescendants(sig, 'SignatureMethod')[0]
  const digestMethod = findDescendants(sig, 'DigestMethod')[0]
  const sigValue = findDescendants(sig, 'SignatureValue')[0]
  return {
    hasSignature: true,
    signatureMethod: sigMethod ? attrOf(sigMethod, 'Algorithm') : undefined,
    digestMethod: digestMethod ? attrOf(digestMethod, 'Algorithm') : undefined,
    hasSignatureValue: Boolean(sigValue?.textContent.trim()),
  }
}

function parseAssertion(el: XmlElement, now: Date): SamlAssertionSummary {
  const subject = findChild(el, 'Subject')
  const nameIdNode = subject ? findChild(subject, 'NameID') : findChild(el, 'NameID')
  const subjConf = subject ? findChild(subject, 'SubjectConfirmation') : undefined
  const subjConfData = subjConf ? findChild(subjConf, 'SubjectConfirmationData') : undefined

  const conditions = findChild(el, 'Conditions')
  const notBefore = conditions ? attrOf(conditions, 'NotBefore') : undefined
  const notOnOrAfter = conditions ? attrOf(conditions, 'NotOnOrAfter') : undefined
  const subjectNotOnOrAfter = subjConfData ? attrOf(subjConfData, 'NotOnOrAfter') : undefined
  const recipient = subjConfData ? attrOf(subjConfData, 'Recipient') : undefined

  const audiences: string[] = []
  if (conditions) {
    for (const ar of findChildren(conditions, 'AudienceRestriction')) {
      for (const aud of findChildren(ar, 'Audience')) {
        const val = aud.textContent.trim()
        if (val) audiences.push(val)
      }
    }
  }

  const authnStmt = findChild(el, 'AuthnStatement')
  const authnCtx = authnStmt ? findChild(authnStmt, 'AuthnContext') : undefined
  const authnContextClassRef = authnCtx ? childText(authnCtx, 'AuthnContextClassRef') : undefined

  const claims: SamlClaim[] = []
  for (const stmt of findChildren(el, 'AttributeStatement')) {
    for (const attr of findChildren(stmt, 'Attribute')) {
      const name = attrOf(attr, 'Name') ?? '(未命名属性)'
      const values = findChildren(attr, 'AttributeValue').map((v) => v.textContent.trim())
      claims.push({
        name,
        friendlyName: attrOf(attr, 'FriendlyName'),
        nameFormat: attrOf(attr, 'NameFormat'),
        values,
      })
    }
  }

  return {
    id: attrOf(el, 'ID'),
    issuer: childText(el, 'Issuer'),
    issueInstant: attrOf(el, 'IssueInstant'),
    nameId: nameIdNode?.textContent.trim() || undefined,
    nameIdFormat: nameIdNode ? attrOf(nameIdNode, 'Format') : undefined,
    recipient,
    notBefore,
    notOnOrAfter,
    subjectNotOnOrAfter,
    validity: evaluateTimeWindow(notBefore, notOnOrAfter ?? subjectNotOnOrAfter, now),
    audiences,
    authnInstant: authnStmt ? attrOf(authnStmt, 'AuthnInstant') : undefined,
    sessionIndex: authnStmt ? attrOf(authnStmt, 'SessionIndex') : undefined,
    authnContextClassRef,
    claims,
  }
}

function parseEndpoints(el: XmlElement, localName: string): SamlEndpoint[] {
  return findChildren(el, localName).map((node) => {
    const binding = attrOf(node, 'Binding') ?? ''
    const isDefaultRaw = attrOf(node, 'isDefault')
    return {
      binding,
      bindingShort: abbreviateBinding(binding),
      location: attrOf(node, 'Location') ?? '',
      responseLocation: attrOf(node, 'ResponseLocation'),
      index: attrOf(node, 'index'),
      isDefault: isDefaultRaw ? isDefaultRaw.toLowerCase() === 'true' : undefined,
    }
  })
}

function parseKeyDescriptorCerts(descriptor: XmlElement, role: 'IDP' | 'SP'): SamlMetadataCertificate[] {
  const certs: SamlMetadataCertificate[] = []
  for (const kd of findChildren(descriptor, 'KeyDescriptor')) {
    const useRaw = (attrOf(kd, 'use') ?? '').toLowerCase()
    const use: SamlMetadataCertificate['use'] =
      useRaw === 'signing' ? 'signing' : useRaw === 'encryption' ? 'encryption' : 'unspecified'
    for (const certNode of findDescendants(kd, 'X509Certificate')) {
      const b64 = certNode.textContent.replace(/\s+/g, '')
      if (b64) certs.push({ role, use, base64: b64 })
    }
  }
  return certs
}

function parseBoolAttr(val: string | undefined): boolean | undefined {
  if (!val) return undefined
  const lower = val.toLowerCase()
  if (lower === 'true' || lower === '1') return true
  if (lower === 'false' || lower === '0') return false
  return undefined
}

function parseEntityDescriptor(el: XmlElement, now: Date): SamlEntityMetadata {
  const entityID = attrOf(el, 'entityID') ?? ''
  const validUntil = attrOf(el, 'validUntil')
  const cacheDuration = attrOf(el, 'cacheDuration')

  const idpEl = findChild(el, 'IDPSSODescriptor')
  let idp: SamlIdpDescriptor | undefined
  if (idpEl) {
    idp = {
      ssoServices: parseEndpoints(idpEl, 'SingleSignOnService'),
      sloServices: parseEndpoints(idpEl, 'SingleLogoutService'),
      nameIdFormats: findChildren(idpEl, 'NameIDFormat')
        .map((n) => n.textContent.trim())
        .filter(Boolean),
      wantAuthnRequestsSigned: parseBoolAttr(attrOf(idpEl, 'WantAuthnRequestsSigned')),
      certificates: parseKeyDescriptorCerts(idpEl, 'IDP'),
    }
  }

  const spEl = findChild(el, 'SPSSODescriptor')
  let sp: SamlSpDescriptor | undefined
  if (spEl) {
    sp = {
      acsServices: parseEndpoints(spEl, 'AssertionConsumerService'),
      sloServices: parseEndpoints(spEl, 'SingleLogoutService'),
      nameIdFormats: findChildren(spEl, 'NameIDFormat')
        .map((n) => n.textContent.trim())
        .filter(Boolean),
      authnRequestsSigned: parseBoolAttr(attrOf(spEl, 'AuthnRequestsSigned')),
      wantAssertionsSigned: parseBoolAttr(attrOf(spEl, 'WantAssertionsSigned')),
      certificates: parseKeyDescriptorCerts(spEl, 'SP'),
    }
  }

  return {
    entityID,
    validUntil,
    validUntilDiagnosis: validUntil ? evaluateTimeWindow(undefined, validUntil, now) : undefined,
    cacheDuration,
    idp,
    sp,
  }
}

/** 解析 SAML 报文（Response / Assertion / AuthnRequest / Logout）或 Metadata XML */
export function parseSamlDocument(xml: string, now: Date = new Date()): SamlParseResult {
  const root = parseXmlSafe(xml)
  const name = root.localName

  if (name === 'EntityDescriptor') {
    return {
      kind: 'metadata',
      rootName: 'EntityDescriptor',
      entities: [parseEntityDescriptor(root, now)],
      rawXml: xml.trim(),
    }
  }

  if (name === 'EntitiesDescriptor') {
    const entityNodes = findDescendants(root, 'EntityDescriptor')
    return {
      kind: 'metadata',
      rootName: 'EntitiesDescriptor',
      entities: entityNodes.map((n) => parseEntityDescriptor(n, now)),
      rawXml: xml.trim(),
    }
  }

  if (name === 'Response' || name === 'Assertion') {
    const isDirectAssertion = name === 'Assertion'
    const statusEl = findChild(root, 'Status')
    const statusCodeEl = statusEl ? findChild(statusEl, 'StatusCode') : undefined
    const subStatusCodeEl = statusCodeEl ? findChild(statusCodeEl, 'StatusCode') : undefined
    const statusCode = statusCodeEl ? attrOf(statusCodeEl, 'Value') : undefined
    const subStatusCode = subStatusCodeEl ? attrOf(subStatusCodeEl, 'Value') : undefined
    const statusMessage = statusEl ? childText(statusEl, 'StatusMessage') : undefined
    const statusOk = isDirectAssertion
      ? true
      : Boolean(statusCode && statusCode.endsWith(':status:Success'))

    const assertionNodes = isDirectAssertion ? [root] : findChildren(root, 'Assertion')
    const assertions = assertionNodes.map((n) => parseAssertion(n, now))
    const hasEncryptedAssertion = findChildren(root, 'EncryptedAssertion').length > 0
    const sigInfo = extractSignatureInfo(root)

    return {
      kind: 'response',
      rootName: name,
      id: attrOf(root, 'ID'),
      inResponseTo: attrOf(root, 'InResponseTo'),
      issueInstant: attrOf(root, 'IssueInstant'),
      destination: attrOf(root, 'Destination'),
      version: attrOf(root, 'Version'),
      issuer: childText(root, 'Issuer') ?? assertions[0]?.issuer,
      statusCode,
      subStatusCode,
      statusShort: shortUri(statusCode),
      statusOk,
      statusMessage,
      hasEncryptedAssertion,
      hasSignature: sigInfo.hasSignature,
      signatureMethod: sigInfo.signatureMethod,
      digestMethod: sigInfo.digestMethod,
      hasSignatureValue: sigInfo.hasSignatureValue,
      certificates: extractCertificates(root),
      assertion: assertions[0],
      assertions,
      rawXml: xml.trim(),
    }
  }

  if (name === 'AuthnRequest') {
    const nameIdPolicy = findChild(root, 'NameIDPolicy')
    const reqCtx = findChild(root, 'RequestedAuthnContext')
    const reqCtxRef = reqCtx ? childText(reqCtx, 'AuthnContextClassRef') : undefined
    const protocolBinding = attrOf(root, 'ProtocolBinding')
    const sigInfo = extractSignatureInfo(root)
    return {
      kind: 'authn-request',
      rootName: 'AuthnRequest',
      id: attrOf(root, 'ID'),
      issueInstant: attrOf(root, 'IssueInstant'),
      version: attrOf(root, 'Version'),
      destination: attrOf(root, 'Destination'),
      issuer: childText(root, 'Issuer'),
      acsUrl: attrOf(root, 'AssertionConsumerServiceURL'),
      protocolBinding,
      protocolBindingShort: protocolBinding ? abbreviateBinding(protocolBinding) : undefined,
      forceAuthn: attrOf(root, 'ForceAuthn'),
      isPassive: attrOf(root, 'IsPassive'),
      providerName: attrOf(root, 'ProviderName'),
      nameIdPolicyFormat: nameIdPolicy ? attrOf(nameIdPolicy, 'Format') : undefined,
      nameIdPolicyAllowCreate: nameIdPolicy ? attrOf(nameIdPolicy, 'AllowCreate') : undefined,
      requestedAuthnContext: reqCtxRef,
      hasSignature: sigInfo.hasSignature,
      signatureMethod: sigInfo.signatureMethod,
      hasSignatureValue: sigInfo.hasSignatureValue,
      certificates: extractCertificates(root),
      rawXml: xml.trim(),
    }
  }

  if (name === 'LogoutRequest' || name === 'LogoutResponse') {
    const statusEl = findChild(root, 'Status')
    const statusCodeEl = statusEl ? findChild(statusEl, 'StatusCode') : undefined
    const statusCode = statusCodeEl ? attrOf(statusCodeEl, 'Value') : undefined
    const sigInfo = extractSignatureInfo(root)
    return {
      kind: 'logout',
      rootName: name,
      id: attrOf(root, 'ID'),
      inResponseTo: attrOf(root, 'InResponseTo'),
      issueInstant: attrOf(root, 'IssueInstant'),
      destination: attrOf(root, 'Destination'),
      issuer: childText(root, 'Issuer'),
      nameId: childText(root, 'NameID'),
      sessionIndex: childText(root, 'SessionIndex'),
      statusCode,
      statusShort: shortUri(statusCode),
      statusOk: statusCode ? statusCode.endsWith(':status:Success') : undefined,
      statusMessage: statusEl ? childText(statusEl, 'StatusMessage') : undefined,
      hasSignature: sigInfo.hasSignature,
      hasSignatureValue: sigInfo.hasSignatureValue,
      certificates: extractCertificates(root),
      rawXml: xml.trim(),
    }
  }

  throw new Error(
    `不支持的 XML 根节点 <${root.tagName}>（支持 Response、Assertion、AuthnRequest、LogoutRequest/Response、EntityDescriptor/EntitiesDescriptor）`,
  )
}

/* ---------------- 安全纯文本 XML 格式化（仅用于 textContent 输出） ---------------- */

export function formatXml(xml: string, indentUnit = '  '): string {
  const cleaned = xml.replace(/^\uFEFF/, '').trim()
  if (!cleaned) return ''
  // 拆分标签与文本片段
  const tokens = cleaned.match(/<!--[\s\S]*?-->|<!\[CDATA\[[\s\S]*?\]\]>|<\?[\s\S]*?\?>|<[^>]+>|[^<]+/g) ?? []
  const lines: string[] = []
  let depth = 0

  for (let i = 0; i < tokens.length; i++) {
    const tok = tokens[i]
    if (!tok.startsWith('<')) {
      const txt = tok.trim()
      if (txt) lines.push(indentUnit.repeat(depth) + txt)
      continue
    }
    if (tok.startsWith('<?') || tok.startsWith('<!--') || tok.startsWith('<!')) {
      lines.push(indentUnit.repeat(depth) + tok.trim())
      continue
    }
    if (tok.startsWith('</')) {
      depth = Math.max(0, depth - 1)
      lines.push(indentUnit.repeat(depth) + tok.trim())
      continue
    }
    if (tok.endsWith('/>')) {
      lines.push(indentUnit.repeat(depth) + tok.trim())
      continue
    }
    // 合并 <tag>text</tag> 为单行
    const next = tokens[i + 1]
    const after = tokens[i + 2]
    if (
      next &&
      !next.startsWith('<') &&
      after &&
      after.startsWith('</')
    ) {
      const text = next.trim()
      lines.push(indentUnit.repeat(depth) + tok.trim() + text + after.trim())
      i += 2
      continue
    }
    lines.push(indentUnit.repeat(depth) + tok.trim())
    depth++
  }

  return lines.join('\n')
}

/* ---------------- 脱敏与 Markdown 排障摘要 ---------------- */

const SENSITIVE_FIELD_RE =
  /(email|mail|upn|userprincipalname|nameid|givenname|surname|displayname|fullname|mobile|phone|tel|employeeid|objectidentifier|\/oid$|^oid$|^sub$|surname|streetaddress)/i

function maskEmailLike(value: string): string {
  const at = value.indexOf('@')
  if (at <= 0 || at === value.length - 1) return value
  const local = value.slice(0, at)
  const domain = value.slice(at + 1)
  if (local.length <= 2) return `***@${domain}`
  return `${local[0]}***${local[local.length - 1]}@${domain}`
}

export function maskSensitiveValue(value: string, fieldHint = ''): string {
  const trimmed = value.trim()
  if (!trimmed) return ''

  // 邮箱 / UPN：保留域名，掩码本地部分
  if (/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(trimmed)) {
    return maskEmailLike(trimmed)
  }

  // 超长不透明字符串（如签名值、证书体、令牌）
  if (trimmed.length > 80 && !/\s/.test(trimmed)) {
    return `[REDACTED: ${trimmed.length} chars]`
  }

  // 敏感 Claim / NameID
  if (fieldHint && SENSITIVE_FIELD_RE.test(fieldHint)) {
    if (trimmed.length <= 4) return '[REDACTED]'
    if (trimmed.length <= 10) return `${trimmed[0]}***${trimmed[trimmed.length - 1]}`
    return `${trimmed.slice(0, 2)}***${trimmed.slice(-2)}`
  }

  return trimmed
}

function escapeMdCell(s: string): string {
  return s.replace(/\|/g, '\\|').replace(/\r?\n/g, ' ')
}

export function buildMaskedMarkdownSummary(result: SamlParseResult, opts: SummaryOptions = {}): string {
  const nowIso = (opts.now ?? new Date()).toISOString()
  const lines: string[] = ['### SAML 排障摘要（已脱敏）', '']

  if (opts.decoded) {
    lines.push(`- **输入格式**：${opts.decoded.formatLabel}`)
    if (opts.decoded.queryParamName) lines.push(`- **Query 参数**：\`${opts.decoded.queryParamName}\``)
    if (opts.decoded.sigAlg) lines.push(`- **URL SigAlg**：\`${opts.decoded.sigAlg}\``)
    if (opts.decoded.hasSignatureParam !== undefined) {
      lines.push(`- **URL Signature**：${opts.decoded.hasSignatureParam ? '存在（已遮蔽）' : '无'}`)
    }
    if (opts.decoded.relayState) {
      lines.push(`- **RelayState**：\`${maskSensitiveValue(opts.decoded.relayState, 'relaystate')}\``)
    }
  }

  if (result.kind === 'response') {
    lines.push(`- **类型**：\`${result.rootName}\``)
    if (result.issuer) lines.push(`- **Issuer**：\`${result.issuer}\``)
    if (result.destination) lines.push(`- **Destination**：\`${result.destination}\``)
    if (result.id) lines.push(`- **ID**：\`${result.id}\``)
    if (result.inResponseTo) lines.push(`- **InResponseTo**：\`${result.inResponseTo}\``)
    if (result.issueInstant) lines.push(`- **IssueInstant**：\`${result.issueInstant}\``)
    if (result.statusCode) {
      lines.push(`- **Status**：${result.statusOk ? '成功' : '失败'} (\`${result.statusShort ?? result.statusCode}\`)`)
    }
    if (result.statusMessage) lines.push(`- **StatusMessage**：${maskSensitiveValue(result.statusMessage)}`)
    if (result.hasEncryptedAssertion) lines.push('- **EncryptedAssertion**：是（断言内容已加密）')
    lines.push(
      `- **XML 签名**：${result.hasSignature ? '存在' : '无'}${result.signatureMethod ? ` (\`${shortUri(result.signatureMethod)}\`)` : ''}${result.hasSignatureValue ? ' · SignatureValue: `[REDACTED: SignatureValue]`' : ''}`,
    )

    const a = result.assertion
    if (a) {
      lines.push('', '#### 主断言（Assertion）')
      if (a.nameId) lines.push(`- **NameID**：\`${maskSensitiveValue(a.nameId, 'nameid')}\``)
      if (a.nameIdFormat) lines.push(`- **NameIDFormat**：\`${a.nameIdFormat}\``)
      if (a.notBefore || a.notOnOrAfter) {
        lines.push(`- **有效期窗口**：\`${a.notBefore ?? '-'}\` → \`${a.notOnOrAfter ?? a.subjectNotOnOrAfter ?? '-'}\``)
      }
      lines.push(`- **有效期诊断（UTC ${nowIso}）**：${a.validity.label}`)
      if (a.audiences.length) lines.push(`- **Audience**：${a.audiences.map((x) => `\`${x}\``).join(', ')}`)
      if (a.authnContextClassRef) lines.push(`- **AuthnContext**：\`${a.authnContextClassRef}\``)

      if (a.claims.length) {
        lines.push('', '| Claim 名称 | 脱敏值 |', '| --- | --- |')
        for (const c of a.claims) {
          const maskedVals = c.values.map((v) => maskSensitiveValue(v, c.friendlyName ?? c.name)).join(', ')
          lines.push(`| ${escapeMdCell(c.name)} | ${escapeMdCell(maskedVals)} |`)
        }
      }
    }
  } else if (result.kind === 'authn-request') {
    lines.push(`- **类型**：\`${result.rootName}\``)
    if (result.issuer) lines.push(`- **Issuer**：\`${result.issuer}\``)
    if (result.destination) lines.push(`- **Destination**：\`${result.destination}\``)
    if (result.acsUrl) lines.push(`- **ACS URL**：\`${result.acsUrl}\``)
    if (result.protocolBindingShort) lines.push(`- **ProtocolBinding**：\`${result.protocolBindingShort}\``)
    if (result.id) lines.push(`- **ID**：\`${result.id}\``)
    if (result.issueInstant) lines.push(`- **IssueInstant**：\`${result.issueInstant}\``)
    if (result.nameIdPolicyFormat) lines.push(`- **NameIDPolicy**：\`${result.nameIdPolicyFormat}\``)
    if (result.requestedAuthnContext) lines.push(`- **RequestedAuthnContext**：\`${result.requestedAuthnContext}\``)
    lines.push(
      `- **XML 签名**：${result.hasSignature ? '存在' : '无'}${result.hasSignatureValue ? ' · SignatureValue: `[REDACTED: SignatureValue]`' : ''}`,
    )
  } else if (result.kind === 'logout') {
    lines.push(`- **类型**：\`${result.rootName}\``)
    if (result.issuer) lines.push(`- **Issuer**：\`${result.issuer}\``)
    if (result.destination) lines.push(`- **Destination**：\`${result.destination}\``)
    if (result.nameId) lines.push(`- **NameID**：\`${maskSensitiveValue(result.nameId, 'nameid')}\``)
    if (result.statusCode) lines.push(`- **Status**：\`${result.statusShort ?? result.statusCode}\``)
    if (result.hasSignatureValue) lines.push('- **SignatureValue**：`[REDACTED: SignatureValue]`')
  } else {
    lines.push(`- **类型**：Metadata (\`${result.rootName}\`，共 ${result.entities.length} 个实体)`)
    for (const ent of result.entities) {
      lines.push('', `#### Entity: \`${ent.entityID || '(未指定)'}\``)
      if (ent.validUntil) {
        lines.push(`- **validUntil**：\`${ent.validUntil}\`（${ent.validUntilDiagnosis?.label ?? ''}）`)
      }
      if (ent.idp) {
        lines.push(`- **IDP SSO 端点**：${ent.idp.ssoServices.length} 个`)
        for (const ep of ent.idp.ssoServices) {
          lines.push(`  - \`${ep.bindingShort}\` → \`${ep.location}\``)
        }
        if (ent.idp.sloServices.length) {
          lines.push(`- **IDP SLO 端点**：${ent.idp.sloServices.length} 个`)
          for (const ep of ent.idp.sloServices) {
            lines.push(`  - \`${ep.bindingShort}\` → \`${ep.location}\``)
          }
        }
      }
      if (ent.sp) {
        lines.push(`- **SP ACS 端点**：${ent.sp.acsServices.length} 个`)
        for (const ep of ent.sp.acsServices) {
          lines.push(`  - \`${ep.bindingShort}\` → \`${ep.location}\``)
        }
        if (ent.sp.sloServices.length) {
          lines.push(`- **SP SLO 端点**：${ent.sp.sloServices.length} 个`)
          for (const ep of ent.sp.sloServices) {
            lines.push(`  - \`${ep.bindingShort}\` → \`${ep.location}\``)
          }
        }
      }
    }
  }

  if (opts.certSummaries && opts.certSummaries.length > 0) {
    lines.push('', '#### 证书摘要（正文已遮蔽）', '')
    lines.push('| 角色/用途 | Subject | 有效期 | SHA-256 指纹 |', '| --- | --- | --- | --- |')
    for (const c of opts.certSummaries) {
      const roleUse = [c.role, c.use].filter(Boolean).join(' / ') || 'embedded'
      lines.push(
        `| ${escapeMdCell(roleUse)} | ${escapeMdCell(c.subject ?? '-')} | ${escapeMdCell(c.validityLabel ?? c.notAfter ?? '-')} | \`${c.sha256 ?? '-'}\` |`,
      )
    }
  } else if (result.kind !== 'metadata' && result.certificates.length > 0) {
    lines.push('', `- **内嵌证书**：${result.certificates.length} 张（完整正文已遮蔽 \`[REDACTED: X509Certificate]\`）`)
  }

  lines.push('', `> 脱敏说明：已自动遮蔽 SignatureValue、完整证书正文、邮箱/UPN 本地部分及敏感个人标识 Claim。生成时间：${nowIso}`)
  return lines.join('\n')
}
