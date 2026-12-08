import { el } from '../../core/dom'
import { copy } from '../../core/kit'
import { btn } from '../../core/ui'

type Alg = 'HS256' | 'HS384' | 'HS512' | 'RS256' | 'RS384' | 'RS512'

const ALGS: Alg[] = ['HS256', 'HS384', 'HS512', 'RS256', 'RS384', 'RS512']
const HMAC_HASH: Record<string, string> = { HS256: 'SHA-256', HS384: 'SHA-384', HS512: 'SHA-512' }
const RSA_HASH: Record<string, string> = { RS256: 'SHA-256', RS384: 'SHA-384', RS512: 'SHA-512' }

const ENC = new TextEncoder()

function b64urlToBytes(raw: string): Uint8Array {
  const clean = raw.replace(/\s+/g, '').replace(/-/g, '+').replace(/_/g, '/')
  const pad = (4 - (clean.length % 4)) % 4
  const bin = atob(clean + '='.repeat(pad))
  return Uint8Array.from(bin, (c) => c.charCodeAt(0))
}

function bytesToB64url(bytes: Uint8Array): string {
  let bin = ''
  for (const b of bytes) bin += String.fromCharCode(b)
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

/** header 里的 alg；解析不出来就是空串 */
function headerAlgOf(headerSegment: string): string {
  try {
    const raw = new TextDecoder().decode(b64urlToBytes(headerSegment))
    const parsed: unknown = JSON.parse(raw)
    if (typeof parsed === 'object' && parsed !== null && !Array.isArray(parsed)) {
      const alg = (parsed as { alg?: unknown }).alg
      return typeof alg === 'string' ? alg : ''
    }
  } catch {
    /* header 坏了由 verifyToken 统一报错 */
  }
  return ''
}

/** DER 长度字段（短格式 / 长格式） */
function derLength(n: number): number[] {
  if (n < 0x80) return [n]
  const bytes: number[] = []
  let v = n
  while (v > 0) {
    bytes.unshift(v & 0xff)
    v = Math.floor(v / 256)
  }
  return [0x80 | bytes.length, ...bytes]
}

/**
 * 把 PKCS#1 的 RSAPublicKey 包成 SPKI（SubjectPublicKeyInfo）：
 * SEQUENCE { SEQUENCE { OID rsaEncryption, NULL }, BIT STRING { pkcs1 } }
 * Java / OpenSSL 常导出 -----BEGIN RSA PUBLIC KEY-----，WebCrypto 只认 SPKI。
 */
function pkcs1ToSpki(pkcs1: Uint8Array): Uint8Array {
  // 30 0d 06 09 2a 86 48 86 f7 0d 01 01 01 05 00
  const algorithm = [0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00]
  const bitString = [0x03, ...derLength(pkcs1.length + 1), 0x00, ...pkcs1]
  const body = [...algorithm, ...bitString]
  return Uint8Array.from([0x30, ...derLength(body.length), ...body])
}

function trimBearer(raw: string): string {
  return raw.trim().replace(/^Bearer\s+/i, '')
}

async function verifyToken(token: string, alg: Alg, secret: string, pem: string): Promise<string> {
  const parts = token.split('.')
  // JWE（5 段）之类不能只取前三段硬验，否则会把加密令牌当成签名令牌报「有效」
  if (parts.length !== 3) {
    throw new Error(`这不是标准 JWS：应该是 header.payload.signature 三段，实际有 ${parts.length} 段`)
  }
  const [h, p, s] = parts
  if (!h || !p) throw new Error('这不是 JWT：至少要 header.payload 两段')
  if (!s) throw new Error('这个令牌没有签名段，无法验签')

  const headerAlg = headerAlgOf(h)
  if (!headerAlg) throw new Error('令牌 header 里没有可用的 alg 声明，无法确定验签算法')
  if (headerAlg !== alg) {
    throw new Error(`令牌声明 ${headerAlg}，你选的是 ${alg}：算法不一致，拒绝验签（header.alg = ${headerAlg}）`)
  }

  const data = ENC.encode(`${h}.${p}`)
  const sig = b64urlToBytes(s)

  if (alg.startsWith('HS')) {
    if (!secret) throw new Error('HMAC 验签需要填密钥')
    const key = await crypto.subtle.importKey('raw', ENC.encode(secret), { name: 'HMAC', hash: HMAC_HASH[alg] }, false, ['verify'])
    const ok = await crypto.subtle.verify('HMAC', key, sig as unknown as BufferSource, data as unknown as BufferSource)
    if (!ok) throw new Error(`签名不匹配：密钥不对，或者令牌被篡改（header.alg = ${headerAlg}）`)
    return headerAlg
  }

  if (!pem.trim()) throw new Error('RSA 验签需要公钥（PEM 或裸 Base64）')
  const isPkcs1 = /-----BEGIN RSA PUBLIC KEY-----/i.test(pem)
  const clean = pem.replace(/-----[^-]+-----/g, '').replace(/\s/g, '')
  let der: Uint8Array
  try {
    der = Uint8Array.from(atob(clean), (c) => c.charCodeAt(0))
  } catch {
    throw new Error('公钥不是合法的 PEM / Base64，请重新复制')
  }
  if (isPkcs1) der = pkcs1ToSpki(der)
  let key: CryptoKey
  try {
    key = await crypto.subtle.importKey(
      'spki',
      der as unknown as BufferSource,
      { name: 'RSASSA-PKCS1-v1_5', hash: RSA_HASH[alg] },
      false,
      ['verify'],
    )
  } catch {
    throw new Error('公钥导入失败：请用 SPKI（-----BEGIN PUBLIC KEY-----）或 PKCS#1（-----BEGIN RSA PUBLIC KEY-----）格式的 PEM')
  }
  const ok = await crypto.subtle.verify('RSASSA-PKCS1-v1_5', key, sig as unknown as BufferSource, data as unknown as BufferSource)
  if (!ok) throw new Error(`签名不匹配：密钥不对，或者令牌被篡改（header.alg = ${headerAlg}）`)
  return headerAlg
}

export default function render(root: HTMLElement, ctx: { src: string | null }): void {
  const msg = el('div', { class: 'msg' })

  /* ---------------- 验签 ---------------- */

  const tokenInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴要验签的 JWT…',
    style: { minHeight: '110px' },
  })
  const algSel = el('select', { class: 'inp w-md' })
  for (const a of ALGS) algSel.append(el('option', { value: a, text: a }))
  // 密钥不该常显在屏幕上，给个「显示 / 隐藏」
  const secretInput = el('input', {
    class: 'inp',
    type: 'password',
    placeholder: 'HMAC 密钥（HS 系列用）',
    style: { flex: '1' },
  })
  const secretShow = el('button', {
    class: 'btn ghost',
    text: '显示',
    onclick: () => {
      secretInput.type = secretInput.type === 'password' ? 'text' : 'password'
      secretShow.textContent = secretInput.type === 'password' ? '显示' : '隐藏'
    },
  })
  const pemInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '-----BEGIN PUBLIC KEY-----\n…\n-----END PUBLIC KEY-----',
    style: { minHeight: '110px' },
  })
  const result = el('div', { class: 'msg' })
  let seq = 0

  tokenInput.addEventListener('input', () => {
    const header = tokenInput.value.trim().split('.')[0]
    if (!header) return
    try {
      const raw = new TextDecoder().decode(b64urlToBytes(header))
      const alg = (JSON.parse(raw) as { alg?: string }).alg
      if (alg && ALGS.includes(alg as Alg)) algSel.value = alg
    } catch {
      /* header 坏了就保持原样 */
    }
  })

  const verifyPane = el(
    'div',
    { class: 'stack' },
    el('div', { class: 'row' }, el('span', { class: 'hint', text: '算法' }), algSel, el('span', { class: 'spacer' }),
      btn('验证签名', () => {
        const my = ++seq
        result.className = 'msg'
        result.textContent = '验签中…'
        void verifyToken(trimBearer(tokenInput.value), algSel.value as Alg, secretInput.value, pemInput.value)
          .then((headerAlg) => {
            // 慢的旧请求不能覆盖新结果
            if (my !== seq) return
            result.className = 'msg ok'
            result.textContent = `签名有效，内容没被改过（header.alg = ${headerAlg}）`
          })
          .catch((err: Error) => {
            if (my !== seq) return
            result.className = 'msg err'
            result.textContent = err.message
          })
      }, 'primary'),
    ),
    result,
    tokenInput,
    el('div', { class: 'row' }, el('span', { class: 'hint', text: 'HMAC 密钥' }), secretInput, secretShow),
    pemInput,
    el('div', { class: 'hint', text: 'HS 系列填上面的密钥；RS 系列贴公钥 PEM。全程在本地计算，密钥不出浏览器。' }),
  )

  /* ---------------- 签发 ---------------- */

  const payloadInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    style: { minHeight: '150px' },
    value: `{\n  "sub": "1234567890",\n  "name": "wade",\n  "iat": ${Math.floor(Date.now() / 1000)}\n}`,
  })
  const signAlgSel = el('select', { class: 'inp w-md' })
  for (const a of ['HS256', 'HS384', 'HS512']) signAlgSel.append(el('option', { value: a, text: a }))
  const signSecret = el('input', { class: 'inp', placeholder: 'HMAC 密钥', style: { flex: '1' } })
  const tokenOut = el('pre', { class: 'out', dataset: { ph: '生成的令牌…' }, style: { minHeight: '100px' } })
  let signed = ''

  const signPane = el(
    'div',
    { class: 'stack' },
    el('div', { class: 'row' }, el('span', { class: 'hint', text: '算法' }), signAlgSel,
      el('span', { class: 'hint', text: '密钥' }), signSecret,
      el('span', { class: 'spacer' }),
      btn('生成令牌', () => {
        msg.className = 'msg'
        msg.textContent = ''
        try {
          const payload = JSON.parse(payloadInput.value) as Record<string, unknown>
          if (!signSecret.value) throw new Error('先填密钥')
          const keyBytes = ENC.encode(signSecret.value).length
          if (keyBytes < 8) throw new Error(`密钥太短：只有 ${keyBytes} 字节，HMAC 密钥至少 8 字节，建议 32 字节以上`)
          const alg = signAlgSel.value as Alg
          const h = bytesToB64url(ENC.encode(JSON.stringify({ alg, typ: 'JWT' })))
          const p = bytesToB64url(ENC.encode(JSON.stringify(payload)))
          void crypto.subtle
            .importKey('raw', ENC.encode(signSecret.value), { name: 'HMAC', hash: HMAC_HASH[alg] }, false, ['sign'])
            .then((key) => crypto.subtle.sign('HMAC', key, ENC.encode(`${h}.${p}`)))
            .then((sig) => {
              signed = `${h}.${p}.${bytesToB64url(new Uint8Array(sig))}`
              tokenOut.textContent = signed
              msg.className = keyBytes < 32 ? 'msg warn' : 'msg ok'
              msg.textContent = keyBytes < 32
                ? `已生成，但密钥只有 ${keyBytes} 字节，建议至少 32 字节`
                : '已生成，拿去调接口吧'
            })
            .catch((err: Error) => {
              msg.className = 'msg err'
              msg.textContent = err.message
            })
        } catch (err) {
          msg.className = 'msg err'
          msg.textContent = (err as Error).message
        }
      }, 'primary'),
      btn('复制', () => copy(signed)),
    ),
    payloadInput,
    tokenOut,
    el('div', { class: 'hint', text: '只支持 HMAC 签发（HS256/384/512）。RSA 签发需要私钥，不该在浏览器里放，建议交给服务端。' }),
  )

  const tabs = el('div', { class: 'tabs' })
  let tab: 'verify' | 'sign' = 'verify'

  function paint(): void {
    tabs.innerHTML = ''
    for (const item of [{ id: 'verify' as const, label: '验签' }, { id: 'sign' as const, label: '签发' }]) {
      tabs.append(
        el('button', {
          class: `tab${tab === item.id ? ' on' : ''}`,
          text: item.label,
          onclick: () => {
            tab = item.id
            paint()
          },
        }),
      )
    }
    body.innerHTML = ''
    body.append(tab === 'verify' ? verifyPane : signPane)
  }

  const body = el('div')
  root.append(msg, tabs, body)
  paint()

  if (ctx.src) {
    tokenInput.value = ctx.src
    if (ctx.src.split('.').length === 3) {
      tokenInput.dispatchEvent(new Event('input'))
    }
  }
}
