/**
 * 轻量纯 TypeScript ASN.1 DER X.509 证书解析、SHA-1 / SHA-256 指纹与双证书对比。
 * 零外部依赖；指纹优先使用 WebCrypto `crypto.subtle.digest`，
 * 仅在非安全上下文（如双击 `file://` 打开单文件版）下回退至纯 TS FIPS 180-4 实现。
 */

export type CertValidityStatus = 'valid' | 'expiring_soon' | 'expired' | 'not_yet_valid'

export interface CertDistinguishedName {
  formatted: string
  fields: Record<string, string[]>
}

export interface CertPublicKeyInfo {
  algorithm: string
  algorithmOid: string
  detail: string
  keySizeBits?: number
  curve?: string
}

export interface CertFingerprints {
  sha1: string
  sha1Compact: string
  sha256: string
  sha256Compact: string
}

export interface CertValidityDiagnosis {
  status: CertValidityStatus
  remainingDays: number
  label: string
}

export interface X509CertInfo {
  version: number
  serialNumber: string
  serialNumberCompact: string
  signatureAlgorithm: string
  signatureAlgorithmOid: string
  issuer: CertDistinguishedName
  subject: CertDistinguishedName
  notBefore: string
  notAfter: string
  notBeforeMs: number
  notAfterMs: number
  validity: CertValidityDiagnosis
  publicKey: CertPublicKeyInfo
  selfSigned: boolean
  derByteLength: number
  fingerprints: CertFingerprints
}

export interface X509CompareField {
  label: string
  left: string
  right: string
  match: boolean
}

export interface X509CompareResult {
  identical: boolean
  summary: string
  fields: X509CompareField[]
}

export interface SyntheticCertOptions {
  commonName: string
  organization?: string
  organizationalUnit?: string
  country?: string
  serialHex?: string
  notBefore?: Date
  notAfter?: Date
  useGeneralizedTime?: boolean
  keyType?: 'rsa' | 'ec'
  rsaBits?: number
  curveOid?: string
  signatureSeed?: number
}

interface Asn1Node {
  tag: number
  tagClass: number
  constructed: boolean
  headerStart: number
  contentStart: number
  contentEnd: number
  children: Asn1Node[]
}

const OID_NAMES: Record<string, string> = {
  // Signature algorithms
  '1.2.840.113549.1.1.4': 'md5WithRSAEncryption',
  '1.2.840.113549.1.1.5': 'sha1WithRSAEncryption',
  '1.2.840.113549.1.1.10': 'RSASSA-PSS',
  '1.2.840.113549.1.1.11': 'sha256WithRSAEncryption',
  '1.2.840.113549.1.1.12': 'sha384WithRSAEncryption',
  '1.2.840.113549.1.1.13': 'sha512WithRSAEncryption',
  '1.2.840.10045.4.1': 'ecdsa-with-SHA1',
  '1.2.840.10045.4.3.2': 'ecdsa-with-SHA256',
  '1.2.840.10045.4.3.3': 'ecdsa-with-SHA384',
  '1.2.840.10045.4.3.4': 'ecdsa-with-SHA512',
  '1.3.101.112': 'Ed25519',
  '1.3.101.113': 'Ed448',
  '1.2.840.10040.4.3': 'dsa-with-sha1',
  '2.16.840.1.101.3.4.3.2': 'dsa-with-sha256',
  // Public key algorithms
  '1.2.840.113549.1.1.1': 'RSA',
  '1.2.840.10045.2.1': 'EC',
  '1.2.840.10040.4.1': 'DSA',
}

const EC_CURVES: Record<string, string> = {
  '1.2.840.10045.3.1.7': 'P-256 (prime256v1)',
  '1.3.132.0.34': 'P-384 (secp384r1)',
  '1.3.132.0.35': 'P-521 (secp521r1)',
  '1.3.132.0.10': 'secp256k1',
}

const DN_LABELS: Record<string, string> = {
  '2.5.4.3': 'CN',
  '2.5.4.6': 'C',
  '2.5.4.7': 'L',
  '2.5.4.8': 'ST',
  '2.5.4.10': 'O',
  '2.5.4.11': 'OU',
  '2.5.4.5': 'SERIALNUMBER',
  '1.2.840.113549.1.9.1': 'E',
  '0.9.2342.19200300.100.1.25': 'DC',
}

const DAY_MS = 86_400_000
const EXPIRING_SOON_DAYS = 30
const TEXT_DECODER_UTF8 = new TextDecoder('utf-8', { fatal: false })

function bytesToHexCompact(bytes: Uint8Array): string {
  let out = ''
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i].toString(16).padStart(2, '0')
  }
  return out.toUpperCase()
}

function bytesToHexColon(bytes: Uint8Array): string {
  const parts: string[] = []
  for (let i = 0; i < bytes.length; i++) {
    parts.push(bytes[i].toString(16).padStart(2, '0').toUpperCase())
  }
  return parts.join(':')
}

function base64ToBytes(raw: string): Uint8Array {
  const clean = raw.replace(/\s+/g, '').replace(/-/g, '+').replace(/_/g, '/')
  if (!clean) throw new Error('证书内容为空')
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(clean)) {
    throw new Error('证书不是有效的 Base64 编码')
  }
  const rem = clean.length % 4
  if (rem === 1) throw new Error('证书 Base64 长度不合法')
  const padded = rem === 0 ? clean : clean + '='.repeat(4 - rem)
  let bin: string
  try {
    bin = atob(padded)
  } catch {
    throw new Error('证书 Base64 解码失败，请确认内容完整')
  }
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i)
  return out
}

export function derToBase64(der: Uint8Array): string {
  let bin = ''
  for (let i = 0; i < der.length; i += 0x8000) {
    bin += String.fromCharCode(...der.subarray(i, i + 0x8000))
  }
  return btoa(bin)
}

export function derToPem(der: Uint8Array): string {
  const b64 = derToBase64(der)
  const lines = b64.match(/.{1,64}/g) ?? []
  return `-----BEGIN CERTIFICATE-----\n${lines.join('\n')}\n-----END CERTIFICATE-----`
}

/** 将 PEM、XML `<ds:X509Certificate>` 片段或裸 Base64 标准化为 DER 字节 */
export function normalizeCertInputToDer(input: string): Uint8Array {
  let text = input.trim()
  if (!text) throw new Error('请粘贴 X.509 证书（PEM / XML 片段 / 裸 Base64）')

  // 支持直接粘贴 <ds:X509Certificate>...</ds:X509Certificate>
  const xmlMatch = /<(?:[A-Za-z0-9_.-]+:)?X509Certificate\b[^>]*>([\s\S]*?)<\/(?:[A-Za-z0-9_.-]+:)?X509Certificate>/i.exec(text)
  if (xmlMatch) {
    text = xmlMatch[1].trim()
  }

  // 支持 PEM（若粘贴多张，取第一张）
  const pemMatch = /-----BEGIN (?:X509 |TRUSTED )?CERTIFICATE-----([\s\S]*?)-----END (?:X509 |TRUSTED )?CERTIFICATE-----/i.exec(text)
  if (pemMatch) {
    text = pemMatch[1].trim()
  } else if (/-----BEGIN /i.test(text)) {
    throw new Error('仅支持 X.509 证书（BEGIN CERTIFICATE），请勿粘贴私钥或其他 PEM 块')
  }

  const der = base64ToBytes(text)
  if (der.length < 4 || der[0] !== 0x30) {
    throw new Error('解码后的数据不是合法的 ASN.1 DER X.509 证书（首字节应为 0x30 SEQUENCE）')
  }
  return der
}

function readAsn1Node(bytes: Uint8Array, offset: number, end: number): Asn1Node {
  if (offset + 2 > end) throw new Error('ASN.1 数据截断：无法读取标签与长度')
  const tagByte = bytes[offset]
  const tagClass = (tagByte >> 6) & 0x03
  const constructed = (tagByte & 0x20) !== 0
  let tag = tagByte & 0x1f
  let pos = offset + 1

  if (tag === 0x1f) {
    tag = 0
    let count = 0
    while (pos < end) {
      const b = bytes[pos++]
      tag = (tag << 7) | (b & 0x7f)
      count++
      if (count > 4) throw new Error('ASN.1 标签号过长')
      if ((b & 0x80) === 0) break
    }
  }

  if (pos >= end) throw new Error('ASN.1 数据截断：缺少长度字节')
  const lenByte = bytes[pos++]
  let length = 0
  if (lenByte === 0x80) {
    throw new Error('不支持不定长 BER 编码，请提供标准 DER X.509 证书')
  } else if ((lenByte & 0x80) === 0) {
    length = lenByte
  } else {
    const numOctets = lenByte & 0x7f
    if (numOctets === 0 || numOctets > 4) throw new Error('ASN.1 长度字段不合法')
    if (pos + numOctets > end) throw new Error('ASN.1 数据截断：长度字段越界')
    for (let i = 0; i < numOctets; i++) {
      length = (length << 8) | bytes[pos++]
    }
    if (length < 0) throw new Error('ASN.1 长度溢出')
  }

  const contentStart = pos
  const contentEnd = contentStart + length
  if (contentEnd > end) {
    throw new Error(`ASN.1 内容越界（期望 ${length} 字节，仅剩 ${end - contentStart} 字节）`)
  }

  const children: Asn1Node[] = []
  if (constructed) {
    let childPos = contentStart
    while (childPos < contentEnd) {
      const child = readAsn1Node(bytes, childPos, contentEnd)
      children.push(child)
      childPos = child.contentEnd
    }
  }

  return {
    tag,
    tagClass,
    constructed,
    headerStart: offset,
    contentStart,
    contentEnd,
    children,
  }
}

function decodeOid(bytes: Uint8Array, node: Asn1Node): string {
  const slice = bytes.subarray(node.contentStart, node.contentEnd)
  if (!slice.length) return ''
  const parts: number[] = []
  const first = slice[0]
  if (first < 40) {
    parts.push(0, first)
  } else if (first < 80) {
    parts.push(1, first - 40)
  } else {
    parts.push(2, first - 80)
  }
  let value = 0
  let inArc = false
  for (let i = 1; i < slice.length; i++) {
    const b = slice[i]
    value = value * 128 + (b & 0x7f)
    inArc = true
    if ((b & 0x80) === 0) {
      parts.push(value)
      value = 0
      inArc = false
    }
  }
  if (inArc) throw new Error('ASN.1 OID 编码不完整')
  return parts.join('.')
}

function decodeIntegerBytes(bytes: Uint8Array, node: Asn1Node): Uint8Array {
  let start = node.contentStart
  while (start < node.contentEnd - 1 && bytes[start] === 0x00) start++
  return bytes.subarray(start, node.contentEnd)
}

function decodeIntegerHex(bytes: Uint8Array, node: Asn1Node): { colon: string; compact: string } {
  const slice = decodeIntegerBytes(bytes, node)
  return {
    colon: bytesToHexColon(slice),
    compact: bytesToHexCompact(slice),
  }
}

function decodeSmallInt(bytes: Uint8Array, node: Asn1Node): number {
  let val = 0
  for (let i = node.contentStart; i < node.contentEnd; i++) {
    val = (val << 8) | bytes[i]
  }
  return val
}

function decodeAsn1String(bytes: Uint8Array, node: Asn1Node): string {
  const slice = bytes.subarray(node.contentStart, node.contentEnd)
  if (node.tag === 0x1e) {
    // BMPString: UTF-16BE
    let out = ''
    for (let i = 0; i + 1 < slice.length; i += 2) {
      out += String.fromCharCode((slice[i] << 8) | slice[i + 1])
    }
    return out
  }
  if (node.tag === 0x0c) {
    return TEXT_DECODER_UTF8.decode(slice)
  }
  // PrintableString (0x13), T61String (0x14), IA5String (0x16), VisibleString (0x1a)
  let out = ''
  for (let i = 0; i < slice.length; i++) out += String.fromCharCode(slice[i])
  return out
}

function decodeAsn1Time(bytes: Uint8Array, node: Asn1Node): { iso: string; ms: number } {
  let raw = ''
  for (let i = node.contentStart; i < node.contentEnd; i++) raw += String.fromCharCode(bytes[i])

  let year: number
  let month: number
  let day: number
  let hour: number
  let minute: number
  let second: number

  if (node.tag === 0x17) {
    // UTCTime: YYMMDDHHMMSSZ
    const m = /^(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?Z$/.exec(raw)
    if (!m) throw new Error(`无法解析 UTCTime：${raw}`)
    const yy = Number(m[1])
    year = yy >= 50 ? 1900 + yy : 2000 + yy
    month = Number(m[2])
    day = Number(m[3])
    hour = Number(m[4])
    minute = Number(m[5])
    second = Number(m[6] ?? '0')
  } else if (node.tag === 0x18) {
    // GeneralizedTime: YYYYMMDDHHMMSS(.fff)?Z
    const m = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})?(?:\.\d+)?Z$/.exec(raw)
    if (!m) throw new Error(`无法解析 GeneralizedTime：${raw}`)
    year = Number(m[1])
    month = Number(m[2])
    day = Number(m[3])
    hour = Number(m[4])
    minute = Number(m[5])
    second = Number(m[6] ?? '0')
  } else {
    throw new Error(`预期时间标签 UTCTime/GeneralizedTime，实际为 0x${node.tag.toString(16)}`)
  }

  const ms = Date.UTC(year, month - 1, day, hour, minute, second)
  return { iso: new Date(ms).toISOString(), ms }
}

function decodeDistinguishedName(bytes: Uint8Array, node: Asn1Node): CertDistinguishedName {
  const fields: Record<string, string[]> = {}
  const pairs: string[] = []
  for (const rdn of node.children) {
    if (rdn.tagClass !== 0 || rdn.tag !== 0x11) continue
    for (const atv of rdn.children) {
      if (atv.tagClass !== 0 || atv.tag !== 0x10 || atv.children.length < 2) continue
      const oid = decodeOid(bytes, atv.children[0])
      const key = DN_LABELS[oid] ?? oid
      const value = decodeAsn1String(bytes, atv.children[1])
      if (!fields[key]) fields[key] = []
      fields[key].push(value)
      pairs.push(`${key}=${value}`)
    }
  }
  return {
    formatted: pairs.join(', ') || '(空)',
    fields,
  }
}

function bitLengthOfUnsignedBytes(bytes: Uint8Array): number {
  if (!bytes.length) return 0
  let i = 0
  while (i < bytes.length && bytes[i] === 0) i++
  if (i === bytes.length) return 0
  const msbBits = 32 - Math.clz32(bytes[i])
  return (bytes.length - i - 1) * 8 + msbBits
}

function decodeAlgorithmIdentifier(bytes: Uint8Array, node: Asn1Node): { oid: string; name: string; param?: Asn1Node } {
  if (node.tag !== 0x10 || node.children.length < 1) {
    return { oid: '', name: '未知算法' }
  }
  const oid = decodeOid(bytes, node.children[0])
  return {
    oid,
    name: OID_NAMES[oid] ?? oid,
    param: node.children[1],
  }
}

function decodeSubjectPublicKeyInfo(bytes: Uint8Array, node: Asn1Node): CertPublicKeyInfo {
  if (node.children.length < 2) {
    return { algorithm: '未知', algorithmOid: '', detail: 'SPKI 结构不完整' }
  }
  const alg = decodeAlgorithmIdentifier(bytes, node.children[0])
  const bitString = node.children[1]
  const rawLen = Math.max(0, bitString.contentEnd - bitString.contentStart - 1)

  if (alg.oid === '1.2.840.113549.1.1.1') {
    // RSA: BIT STRING contains RSAPublicKey SEQUENCE { modulus, publicExponent }
    try {
      const innerStart = bitString.contentStart + 1
      const rsaSeq = readAsn1Node(bytes, innerStart, bitString.contentEnd)
      if (rsaSeq.tag === 0x10 && rsaSeq.children.length >= 2) {
        const modBytes = decodeIntegerBytes(bytes, rsaSeq.children[0])
        const bits = bitLengthOfUnsignedBytes(modBytes)
        return {
          algorithm: 'RSA',
          algorithmOid: alg.oid,
          keySizeBits: bits,
          detail: `RSA ${bits}-bit`,
        }
      }
    } catch {
      /* fallback below */
    }
    return { algorithm: 'RSA', algorithmOid: alg.oid, detail: `RSA（约 ${rawLen * 8} bits）` }
  }

  if (alg.oid === '1.2.840.10045.2.1') {
    const curveOid = alg.param && alg.param.tag === 0x06 ? decodeOid(bytes, alg.param) : ''
    const curveName = EC_CURVES[curveOid] ?? (curveOid || '未知曲线')
    return {
      algorithm: 'EC',
      algorithmOid: alg.oid,
      curve: curveName,
      detail: `EC ${curveName}`,
    }
  }

  if (alg.oid === '1.3.101.112') {
    return { algorithm: 'Ed25519', algorithmOid: alg.oid, keySizeBits: 256, detail: 'Ed25519 (256-bit)' }
  }
  if (alg.oid === '1.3.101.113') {
    return { algorithm: 'Ed448', algorithmOid: alg.oid, keySizeBits: 448, detail: 'Ed448 (448-bit)' }
  }
  if (alg.oid === '1.2.840.10040.4.1') {
    return { algorithm: 'DSA', algorithmOid: alg.oid, detail: `DSA（公钥 ${rawLen} 字节）` }
  }

  return {
    algorithm: alg.name,
    algorithmOid: alg.oid,
    detail: `${alg.name}（公钥 ${rawLen} 字节）`,
  }
}

export function evaluateCertValidity(notBeforeMs: number, notAfterMs: number, now: Date = new Date()): CertValidityDiagnosis {
  const nowMs = now.getTime()
  if (nowMs < notBeforeMs) {
    const waitDays = Math.ceil((notBeforeMs - nowMs) / DAY_MS)
    return {
      status: 'not_yet_valid',
      remainingDays: Math.ceil((notAfterMs - nowMs) / DAY_MS),
      label: `尚未生效（约 ${waitDays} 天后生效）`,
    }
  }
  if (nowMs > notAfterMs) {
    const overDays = Math.max(1, Math.floor((nowMs - notAfterMs) / DAY_MS))
    return {
      status: 'expired',
      remainingDays: -overDays,
      label: `已过期（已超时约 ${overDays} 天）`,
    }
  }
  const remainDays = Math.max(0, Math.floor((notAfterMs - nowMs) / DAY_MS))
  if (remainDays <= EXPIRING_SOON_DAYS) {
    return {
      status: 'expiring_soon',
      remainingDays: remainDays,
      label: `即将过期（剩余 ${remainDays} 天）`,
    }
  }
  return {
    status: 'valid',
    remainingDays: remainDays,
    label: `有效（剩余 ${remainDays} 天）`,
  }
}

/* ---------------- SHA-1 / SHA-256（WebCrypto 优先 + file:// 纯 TS 兜底） ---------------- */

function rotl(x: number, n: number): number {
  return ((x << n) | (x >>> (32 - n))) >>> 0
}

function rotr(x: number, n: number): number {
  return ((x >>> n) | (x << (32 - n))) >>> 0
}

function sha1Fallback(data: Uint8Array): Uint8Array {
  const len = data.length
  const bitLen = len * 8
  const padLen = ((len + 9 + 63) & ~63)
  const buf = new Uint8Array(padLen)
  buf.set(data)
  buf[len] = 0x80
  const view = new DataView(buf.buffer)
  view.setUint32(padLen - 8, Math.floor(bitLen / 0x100000000), false)
  view.setUint32(padLen - 4, bitLen >>> 0, false)

  let h0 = 0x67452301
  let h1 = 0xefcdab89
  let h2 = 0x98badcfe
  let h3 = 0x10325476
  let h4 = 0xc3d2e1f0
  const w = new Uint32Array(80)

  for (let i = 0; i < padLen; i += 64) {
    for (let j = 0; j < 16; j++) w[j] = view.getUint32(i + j * 4, false)
    for (let j = 16; j < 80; j++) w[j] = rotl(w[j - 3] ^ w[j - 8] ^ w[j - 14] ^ w[j - 16], 1)

    let a = h0
    let b = h1
    let c = h2
    let d = h3
    let e = h4

    for (let j = 0; j < 80; j++) {
      let f = 0
      let k = 0
      if (j < 20) {
        f = (b & c) | (~b & d)
        k = 0x5a827999
      } else if (j < 40) {
        f = b ^ c ^ d
        k = 0x6ed9eba1
      } else if (j < 60) {
        f = (b & c) | (b & d) | (c & d)
        k = 0x8f1bbcdc
      } else {
        f = b ^ c ^ d
        k = 0xca62c1d6
      }
      const temp = (rotl(a, 5) + f + e + k + w[j]) >>> 0
      e = d
      d = c
      c = rotl(b, 30)
      b = a
      a = temp
    }

    h0 = (h0 + a) >>> 0
    h1 = (h1 + b) >>> 0
    h2 = (h2 + c) >>> 0
    h3 = (h3 + d) >>> 0
    h4 = (h4 + e) >>> 0
  }

  const out = new Uint8Array(20)
  const outView = new DataView(out.buffer)
  outView.setUint32(0, h0, false)
  outView.setUint32(4, h1, false)
  outView.setUint32(8, h2, false)
  outView.setUint32(12, h3, false)
  outView.setUint32(16, h4, false)
  return out
}

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
  0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
  0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
  0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
  0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
  0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
])

function sha256Fallback(data: Uint8Array): Uint8Array {
  const len = data.length
  const bitLen = len * 8
  const padLen = ((len + 9 + 63) & ~63)
  const buf = new Uint8Array(padLen)
  buf.set(data)
  buf[len] = 0x80
  const view = new DataView(buf.buffer)
  view.setUint32(padLen - 8, Math.floor(bitLen / 0x100000000), false)
  view.setUint32(padLen - 4, bitLen >>> 0, false)

  let h0 = 0x6a09e667
  let h1 = 0xbb67ae85
  let h2 = 0x3c6ef372
  let h3 = 0xa54ff53a
  let h4 = 0x510e527f
  let h5 = 0x9b05688c
  let h6 = 0x1f83d9ab
  let h7 = 0x5be0cd19
  const w = new Uint32Array(64)

  for (let i = 0; i < padLen; i += 64) {
    for (let j = 0; j < 16; j++) w[j] = view.getUint32(i + j * 4, false)
    for (let j = 16; j < 64; j++) {
      const s0 = rotr(w[j - 15], 7) ^ rotr(w[j - 15], 18) ^ (w[j - 15] >>> 3)
      const s1 = rotr(w[j - 2], 17) ^ rotr(w[j - 2], 19) ^ (w[j - 2] >>> 10)
      w[j] = (w[j - 16] + s0 + w[j - 7] + s1) >>> 0
    }

    let a = h0
    let b = h1
    let c = h2
    let d = h3
    let e = h4
    let f = h5
    let g = h6
    let h = h7

    for (let j = 0; j < 64; j++) {
      const S1 = rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)
      const ch = (e & f) ^ (~e & g)
      const temp1 = (h + S1 + ch + SHA256_K[j] + w[j]) >>> 0
      const S0 = rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)
      const maj = (a & b) ^ (a & c) ^ (b & c)
      const temp2 = (S0 + maj) >>> 0
      h = g
      g = f
      f = e
      e = (d + temp1) >>> 0
      d = c
      c = b
      b = a
      a = (temp1 + temp2) >>> 0
    }

    h0 = (h0 + a) >>> 0
    h1 = (h1 + b) >>> 0
    h2 = (h2 + c) >>> 0
    h3 = (h3 + d) >>> 0
    h4 = (h4 + e) >>> 0
    h5 = (h5 + f) >>> 0
    h6 = (h6 + g) >>> 0
    h7 = (h7 + h) >>> 0
  }

  const out = new Uint8Array(32)
  const outView = new DataView(out.buffer)
  outView.setUint32(0, h0, false)
  outView.setUint32(4, h1, false)
  outView.setUint32(8, h2, false)
  outView.setUint32(12, h3, false)
  outView.setUint32(16, h4, false)
  outView.setUint32(20, h5, false)
  outView.setUint32(24, h6, false)
  outView.setUint32(28, h7, false)
  return out
}

async function computeDigest(alg: 'SHA-1' | 'SHA-256', data: Uint8Array): Promise<Uint8Array> {
  if (typeof crypto !== 'undefined' && crypto.subtle && typeof crypto.subtle.digest === 'function') {
    const digest = await crypto.subtle.digest(alg, new Uint8Array(data))
    return new Uint8Array(digest)
  }
  return alg === 'SHA-1' ? sha1Fallback(data) : sha256Fallback(data)
}

/** 解析 DER 编码的 X.509 证书并计算 SHA-1 / SHA-256 指纹 */
export async function parseX509Der(der: Uint8Array, now: Date = new Date()): Promise<X509CertInfo> {
  if (der.length < 4 || der[0] !== 0x30) {
    throw new Error('不是合法的 DER X.509 证书（根节点应为 SEQUENCE）')
  }
  const root = readAsn1Node(der, 0, der.length)
  if (root.tagClass !== 0 || root.tag !== 0x10 || root.children.length < 3) {
    throw new Error('X.509 Certificate 顶层结构不完整（需要 tbsCertificate、signatureAlgorithm、signatureValue）')
  }

  const certDer = der.subarray(root.headerStart, root.contentEnd)
  const tbs = root.children[0]
  if (tbs.tagClass !== 0 || tbs.tag !== 0x10 || tbs.children.length < 6) {
    throw new Error('X.509 tbsCertificate 结构不完整')
  }

  let idx = 0
  let version = 1
  if (tbs.children[0].tagClass === 2 && tbs.children[0].tag === 0 && tbs.children[0].constructed) {
    const verNode = tbs.children[0].children[0]
    if (!verNode || verNode.tag !== 0x02) throw new Error('X.509 version 字段不合法')
    version = decodeSmallInt(der, verNode) + 1
    idx = 1
  }

  const serialNode = tbs.children[idx++]
  const tbsSigAlgNode = tbs.children[idx++]
  const issuerNode = tbs.children[idx++]
  const validityNode = tbs.children[idx++]
  const subjectNode = tbs.children[idx++]
  const spkiNode = tbs.children[idx++]

  if (!serialNode || !tbsSigAlgNode || !issuerNode || !validityNode || !subjectNode || !spkiNode) {
    throw new Error('X.509 tbsCertificate 缺少必要字段')
  }
  if (validityNode.tag !== 0x10 || validityNode.children.length < 2) {
    throw new Error('X.509 Validity 字段不完整')
  }

  const serial = decodeIntegerHex(der, serialNode)
  const sigAlg = decodeAlgorithmIdentifier(der, root.children[1] ?? tbsSigAlgNode)
  const issuer = decodeDistinguishedName(der, issuerNode)
  const notBefore = decodeAsn1Time(der, validityNode.children[0])
  const notAfter = decodeAsn1Time(der, validityNode.children[1])
  const subject = decodeDistinguishedName(der, subjectNode)
  const publicKey = decodeSubjectPublicKeyInfo(der, spkiNode)

  const [sha1Bytes, sha256Bytes] = await Promise.all([
    computeDigest('SHA-1', certDer),
    computeDigest('SHA-256', certDer),
  ])

  const fingerprints: CertFingerprints = {
    sha1: bytesToHexColon(sha1Bytes),
    sha1Compact: bytesToHexCompact(sha1Bytes),
    sha256: bytesToHexColon(sha256Bytes),
    sha256Compact: bytesToHexCompact(sha256Bytes),
  }

  const validity = evaluateCertValidity(notBefore.ms, notAfter.ms, now)

  return {
    version,
    serialNumber: serial.colon,
    serialNumberCompact: serial.compact,
    signatureAlgorithm: sigAlg.name,
    signatureAlgorithmOid: sigAlg.oid,
    issuer,
    subject,
    notBefore: notBefore.iso,
    notAfter: notAfter.iso,
    notBeforeMs: notBefore.ms,
    notAfterMs: notAfter.ms,
    validity,
    publicKey,
    selfSigned: issuer.formatted === subject.formatted && issuer.formatted !== '(空)',
    derByteLength: certDer.length,
    fingerprints,
  }
}

export async function parseX509Input(input: string, now: Date = new Date()): Promise<X509CertInfo> {
  const der = normalizeCertInputToDer(input)
  return parseX509Der(der, now)
}

/** 对比两张已解析的 X.509 证书 */
export function compareX509Certificates(a: X509CertInfo, b: X509CertInfo): X509CompareResult {
  const fields: X509CompareField[] = [
    {
      label: 'SHA-256 指纹',
      left: a.fingerprints.sha256,
      right: b.fingerprints.sha256,
      match: a.fingerprints.sha256Compact === b.fingerprints.sha256Compact,
    },
    {
      label: 'SHA-1 指纹',
      left: a.fingerprints.sha1,
      right: b.fingerprints.sha1,
      match: a.fingerprints.sha1Compact === b.fingerprints.sha1Compact,
    },
    {
      label: 'Subject（使用者）',
      left: a.subject.formatted,
      right: b.subject.formatted,
      match: a.subject.formatted === b.subject.formatted,
    },
    {
      label: 'Issuer（颁发者）',
      left: a.issuer.formatted,
      right: b.issuer.formatted,
      match: a.issuer.formatted === b.issuer.formatted,
    },
    {
      label: '序列号（Serial）',
      left: a.serialNumber,
      right: b.serialNumber,
      match: a.serialNumberCompact === b.serialNumberCompact,
    },
    {
      label: '生效时间（NotBefore）',
      left: a.notBefore,
      right: b.notBefore,
      match: a.notBeforeMs === b.notBeforeMs,
    },
    {
      label: '到期时间（NotAfter）',
      left: a.notAfter,
      right: b.notAfter,
      match: a.notAfterMs === b.notAfterMs,
    },
    {
      label: '公钥算法与参数',
      left: a.publicKey.detail,
      right: b.publicKey.detail,
      match: a.publicKey.detail === b.publicKey.detail,
    },
    {
      label: '签名算法',
      left: a.signatureAlgorithm,
      right: b.signatureAlgorithm,
      match: a.signatureAlgorithm === b.signatureAlgorithm,
    },
  ]

  const identical = a.fingerprints.sha256Compact === b.fingerprints.sha256Compact
  let summary: string
  if (identical) {
    summary = '两张证书完全一致（SHA-256 指纹相同）。'
  } else if (a.subject.formatted === b.subject.formatted && a.issuer.formatted === b.issuer.formatted) {
    summary = '指纹不一致，但 Subject 与 Issuer 相同——常见于证书轮换场景（如 IdP 已更新证书而 SP 仍配置旧证书）。'
  } else {
    summary = '两张证书不一致（指纹与主体信息均存在差异）。'
  }

  return { identical, summary, fields }
}

/* ---------------- 合成非敏感测试证书 DER 构造器（仅用于 Demo 与单测） ---------------- */

const TEXT_ENCODER = new TextEncoder()

function derLength(len: number): number[] {
  if (len < 0x80) return [len]
  const out: number[] = []
  let v = len
  while (v > 0) {
    out.unshift(v & 0xff)
    v = Math.floor(v / 256)
  }
  return [0x80 | out.length, ...out]
}

function derTlv(tag: number, content: Uint8Array | number[]): Uint8Array {
  const body = content instanceof Uint8Array ? content : Uint8Array.from(content)
  const header = Uint8Array.from([tag, ...derLength(body.length)])
  const out = new Uint8Array(header.length + body.length)
  out.set(header, 0)
  out.set(body, header.length)
  return out
}

function concatBytes(parts: Uint8Array[]): Uint8Array {
  let total = 0
  for (const p of parts) total += p.length
  const out = new Uint8Array(total)
  let offset = 0
  for (const p of parts) {
    out.set(p, offset)
    offset += p.length
  }
  return out
}

function derSeq(parts: Uint8Array[]): Uint8Array {
  return derTlv(0x30, concatBytes(parts))
}

function derSet(parts: Uint8Array[]): Uint8Array {
  return derTlv(0x31, concatBytes(parts))
}

function derOid(oid: string): Uint8Array {
  const nums = oid.split('.').map(Number)
  const bytes: number[] = [nums[0] * 40 + nums[1]]
  for (let i = 2; i < nums.length; i++) {
    let v = nums[i]
    const tmp: number[] = [v & 0x7f]
    v = Math.floor(v / 128)
    while (v > 0) {
      tmp.unshift(0x80 | (v & 0x7f))
      v = Math.floor(v / 128)
    }
    bytes.push(...tmp)
  }
  return derTlv(0x06, bytes)
}

function derInt(raw: Uint8Array): Uint8Array {
  let start = 0
  while (start < raw.length - 1 && raw[start] === 0) start++
  const trimmed = raw.subarray(start)
  if (trimmed.length === 0) return derTlv(0x02, [0x00])
  if (trimmed[0] & 0x80) {
    const prefixed = new Uint8Array(trimmed.length + 1)
    prefixed[0] = 0x00
    prefixed.set(trimmed, 1)
    return derTlv(0x02, prefixed)
  }
  return derTlv(0x02, trimmed)
}

function derBitString(raw: Uint8Array): Uint8Array {
  const body = new Uint8Array(raw.length + 1)
  body[0] = 0x00
  body.set(raw, 1)
  return derTlv(0x03, body)
}

function hexToBytes(hex: string): Uint8Array {
  const clean = hex.replace(/[^0-9a-fA-F]/g, '')
  const padded = clean.length % 2 === 1 ? '0' + clean : clean
  const out = new Uint8Array(padded.length / 2)
  for (let i = 0; i < out.length; i++) {
    out[i] = parseInt(padded.slice(i * 2, i * 2 + 2), 16)
  }
  return out
}

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

function derTime(date: Date, generalized: boolean): Uint8Array {
  const yyyy = date.getUTCFullYear()
  const rest =
    pad2(date.getUTCMonth() + 1) +
    pad2(date.getUTCDate()) +
    pad2(date.getUTCHours()) +
    pad2(date.getUTCMinutes()) +
    pad2(date.getUTCSeconds()) +
    'Z'
  if (generalized || yyyy < 1950 || yyyy >= 2050) {
    return derTlv(0x18, TEXT_ENCODER.encode(`${yyyy}${rest}`))
  }
  return derTlv(0x17, TEXT_ENCODER.encode(`${pad2(yyyy % 100)}${rest}`))
}

function derDn(entries: Array<[string, string]>): Uint8Array {
  return derSeq(
    entries.map(([oid, value]) =>
      derSet([derSeq([derOid(oid), derTlv(0x0c, TEXT_ENCODER.encode(value))])]),
    ),
  )
}

/**
 * 生成结构合规但非真实签名的合成 X.509 DER 证书，仅用于内置示例与单元测试。
 * 不包含任何真实私钥、真实证书或生产数据。
 */
export function buildSyntheticX509Der(opts: SyntheticCertOptions): Uint8Array {
  const now = new Date()
  const notBefore = opts.notBefore ?? new Date(now.getTime() - 7 * DAY_MS)
  const notAfter = opts.notAfter ?? new Date(now.getTime() + 180 * DAY_MS)
  const generalized = opts.useGeneralizedTime ?? false
  const serial = hexToBytes(opts.serialHex ?? '01A2B3C4D5E6F708')
  const seed = opts.signatureSeed ?? 0x42

  const dnEntries: Array<[string, string]> = []
  if (opts.country) dnEntries.push(['2.5.4.6', opts.country])
  if (opts.organization) dnEntries.push(['2.5.4.10', opts.organization])
  if (opts.organizationalUnit) dnEntries.push(['2.5.4.11', opts.organizationalUnit])
  dnEntries.push(['2.5.4.3', opts.commonName])
  const dn = derDn(dnEntries)

  const keyType = opts.keyType ?? 'rsa'
  const sigAlg =
    keyType === 'ec'
      ? derSeq([derOid('1.2.840.10045.4.3.2')])
      : derSeq([derOid('1.2.840.113549.1.1.11'), derTlv(0x05, [])])

  let spki: Uint8Array
  if (keyType === 'ec') {
    const curveOid = opts.curveOid ?? '1.2.840.10045.3.1.7'
    const fakePoint = new Uint8Array(65)
    fakePoint[0] = 0x04
    for (let i = 1; i < fakePoint.length; i++) fakePoint[i] = (i * 13 + seed) & 0xff
    spki = derSeq([
      derSeq([derOid('1.2.840.10045.2.1'), derOid(curveOid)]),
      derBitString(fakePoint),
    ])
  } else {
    const bits = opts.rsaBits ?? 2048
    const byteLen = Math.ceil(bits / 8)
    const mod = new Uint8Array(byteLen)
    for (let i = 0; i < byteLen; i++) mod[i] = ((i * 31 + seed) ^ 0x5a) & 0xff
    mod[0] = mod[0] | 0x80 // 确保有效位长精准等于 bits
    const exp = Uint8Array.from([0x01, 0x00, 0x01])
    const rsaPub = derSeq([derInt(mod), derInt(exp)])
    spki = derSeq([
      derSeq([derOid('1.2.840.113549.1.1.1'), derTlv(0x05, [])]),
      derBitString(rsaPub),
    ])
  }

  const fakeSig = new Uint8Array(keyType === 'ec' ? 64 : 64)
  for (let i = 0; i < fakeSig.length; i++) fakeSig[i] = (i * 17 + seed) & 0xff

  const version = derTlv(0xa0, derInt(Uint8Array.from([0x02]))) // v3
  const tbs = derSeq([
    version,
    derInt(serial),
    sigAlg,
    dn,
    derSeq([derTime(notBefore, generalized), derTime(notAfter, generalized)]),
    dn,
    spki,
  ])

  return derSeq([tbs, sigAlg, derBitString(fakeSig)])
}
