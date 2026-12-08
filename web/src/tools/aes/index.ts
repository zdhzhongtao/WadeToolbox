import { el } from '../../core/dom'
import { copy, toast } from '../../core/kit'
import type { ToolCtx } from '../../core/types'
import { btn, foot, pane, seg, toolbar } from '../../core/ui'

const ENC = new TextEncoder()
const DEC = new TextDecoder()

const SALT_LEN = 16
/** 新格式头：1 字节版本 + 1 字节模式 + 4 字节迭代次数（大端） */
const HEADER_LEN = 6
const BLOB_VERSION = 1
const MODE_GCM = 0
const MODE_CBC = 1

type AesMode = 'GCM' | 'CBC'

function toB64(bytes: Uint8Array): string {
  let bin = ''
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000))
  return btoa(bin)
}

function fromB64(text: string): Uint8Array {
  // 顺手兼容 base64url：从 URL / 「发送到」传过来的常是 - 和 _
  const clean = text.replace(/\s/g, '').replace(/-/g, '+').replace(/_/g, '/')
  const bin = atob(clean)
  return Uint8Array.from(bin, (c) => c.charCodeAt(0))
}

function toHex(bytes: Uint8Array): string {
  return Array.from(bytes).map((b) => b.toString(16).padStart(2, '0')).join('')
}

async function deriveKey(passphrase: string, salt: Uint8Array, iterations: number, mode: AesMode): Promise<CryptoKey> {
  const base = await crypto.subtle.importKey('raw', ENC.encode(passphrase), 'PBKDF2', false, ['deriveKey'])
  return crypto.subtle.deriveKey(
    { name: 'PBKDF2', salt: salt as unknown as BufferSource, iterations, hash: 'SHA-256' },
    base,
    { name: mode === 'GCM' ? 'AES-GCM' : 'AES-CBC', length: 256 },
    false,
    ['encrypt', 'decrypt'],
  )
}

/** 新格式头，同时也是 GCM 的 AAD：改一个字节都会让解密失败 */
function makeHeader(mode: AesMode, iterations: number): Uint8Array {
  const header = new Uint8Array(HEADER_LEN)
  header[0] = BLOB_VERSION
  header[1] = mode === 'GCM' ? MODE_GCM : MODE_CBC
  new DataView(header.buffer).setUint32(2, iterations, false)
  return header
}

async function encryptText(
  plain: string,
  passphrase: string,
  mode: AesMode,
  iterations: number,
): Promise<string> {
  const salt = crypto.getRandomValues(new Uint8Array(SALT_LEN))
  const iv = crypto.getRandomValues(new Uint8Array(mode === 'GCM' ? 12 : 16))
  const header = makeHeader(mode, iterations)
  const key = await deriveKey(passphrase, salt, iterations, mode)
  const alg: AesGcmParams | AesCbcParams = mode === 'GCM'
    ? {
        name: 'AES-GCM',
        iv: iv as unknown as BufferSource,
        additionalData: header as unknown as BufferSource,
      }
    : { name: 'AES-CBC', iv: iv as unknown as BufferSource }
  const cipher = await crypto.subtle.encrypt(alg, key, ENC.encode(plain))
  // 结构：版本(1) + 模式(1) + 迭代次数(4) + salt(16) + iv + 密文
  const all = new Uint8Array(HEADER_LEN + SALT_LEN + iv.length + cipher.byteLength)
  all.set(header, 0)
  all.set(salt, HEADER_LEN)
  all.set(iv, HEADER_LEN + SALT_LEN)
  all.set(new Uint8Array(cipher), HEADER_LEN + SALT_LEN + iv.length)
  return toB64(all)
}

interface DecryptResult {
  text: string
  mode: AesMode
  iterations: number
  /** 旧格式没有参数头，只能按界面当前选择解 */
  legacy: boolean
}

async function decryptText(
  payload: string,
  passphrase: string,
  fallbackMode: AesMode,
  fallbackIterations: number,
): Promise<DecryptResult> {
  let all: Uint8Array
  try {
    all = fromB64(payload)
  } catch {
    throw new Error('密文不是合法 Base64')
  }

  // 新格式以版本字节开头。旧格式的第一个字节是随机 salt，撞上「版本=1 且模式=0/1」
  // 的概率约 3e-5，再用迭代次数的合理区间兜一道，误判可以忽略。
  const hasHeader = all.length >= HEADER_LEN && all[0] === BLOB_VERSION
    && (all[1] === MODE_GCM || all[1] === MODE_CBC)
  let mode: AesMode = fallbackMode
  let iterations = fallbackIterations
  let offset = 0
  let aad: Uint8Array | null = null
  if (hasHeader) {
    mode = all[1] === MODE_GCM ? 'GCM' : 'CBC'
    iterations = new DataView(all.buffer, all.byteOffset, HEADER_LEN).getUint32(2, false)
    if (iterations < 1000 || iterations > 5_000_000) throw new Error('密文头里的 PBKDF2 迭代次数不合理，密文可能损坏')
    offset = HEADER_LEN
    aad = all.slice(0, HEADER_LEN)
  }

  // 旧格式：salt(16) + iv + 密文，长度是算得出来的，参数只能用界面上的值
  const ivLen = mode === 'GCM' ? 12 : 16
  if (all.length <= offset + SALT_LEN + ivLen) throw new Error('密文太短，格式不对')
  const salt = all.slice(offset, offset + SALT_LEN)
  const iv = all.slice(offset + SALT_LEN, offset + SALT_LEN + ivLen)
  const cipher = all.slice(offset + SALT_LEN + ivLen)
  const key = await deriveKey(passphrase, salt, iterations, mode)
  const alg: AesGcmParams | AesCbcParams = mode === 'GCM'
    ? aad
      ? { name: 'AES-GCM', iv: iv as unknown as BufferSource, additionalData: aad as unknown as BufferSource }
      : { name: 'AES-GCM', iv: iv as unknown as BufferSource }
    : { name: 'AES-CBC', iv: iv as unknown as BufferSource }
  try {
    const plain = await crypto.subtle.decrypt(alg, key, cipher as unknown as BufferSource)
    return { text: DEC.decode(plain), mode, iterations, legacy: !hasHeader }
  } catch {
    if (hasHeader) throw new Error('解密失败：口令不对，或者密文被改过')
    throw new Error('解密失败：口令不对、密文被改过，或者旧格式密文没带参数，模式 / 迭代次数与当前选择不一致')
  }
}

async function hmac(text: string, secret: string, hash: 'SHA-256' | 'SHA-1' | 'SHA-512'): Promise<string> {
  const key = await crypto.subtle.importKey('raw', ENC.encode(secret), { name: 'HMAC', hash }, false, ['sign'])
  const sig = await crypto.subtle.sign('HMAC', key, ENC.encode(text))
  return toHex(new Uint8Array(sig))
}

const SAMPLE = '账号：wade，密码：不要外传，日期：2026-11-21'

export default function render(root: HTMLElement, ctx: ToolCtx): void {
  let mode: AesMode = 'GCM'
  let iterations = 150000

  const msg = el('div', { class: 'msg' })
  const input = el('textarea', { class: 'ta', spellcheck: false, placeholder: '要加密的明文，或要解密的 Base64 密文…' })
  const out = el('pre', { class: 'out', dataset: { ph: '结果…' } })
  const passInput = el('input', { class: 'inp', type: 'password', placeholder: '口令（自己记住，丢了没法恢复）', style: { flex: '1', minWidth: '220px' } })
  const showBtn = el('button', {
    class: 'btn ghost',
    text: '显示',
    onclick: () => {
      passInput.type = passInput.type === 'password' ? 'text' : 'password'
      showBtn.textContent = passInput.type === 'password' ? '显示' : '隐藏'
    },
  })
  const iterSel = el('select', { class: 'inp w-md' })
  for (const n of [10000, 100000, 150000, 300000, 600000]) {
    iterSel.append(el('option', { value: String(n), text: `${n.toLocaleString('en-US')} 次迭代` }))
  }
  iterSel.value = String(iterations)
  iterSel.addEventListener('change', () => {
    iterations = Number(iterSel.value)
  })

  let last = ''

  async function run(dir: 'enc' | 'dec'): Promise<void> {
    msg.className = 'msg'
    msg.textContent = ''
    const text = input.value
    if (!text.trim()) {
      out.textContent = ''
      return
    }
    if (!passInput.value) {
      msg.className = 'msg err'
      msg.textContent = '口令不能为空'
      return
    }
    try {
      if (dir === 'enc') {
        const result = await encryptText(text, passInput.value, mode, iterations)
        last = result
        out.textContent = result
        msg.className = 'msg ok'
        msg.textContent = `已用 AES-${mode} 加密（PBKDF2 ${iterations.toLocaleString('en-US')} 次），结果自带版本头 / salt / iv，直接整段带走`
        return
      }
      const result = await decryptText(text.trim(), passInput.value, mode, iterations)
      last = result.text
      out.textContent = result.text
      const params = `AES-${result.mode} / PBKDF2 ${result.iterations.toLocaleString('en-US')} 次`
      if (result.legacy) {
        msg.className = 'msg warn'
        msg.textContent = `解密成功（旧格式密文，没有参数头），按当前选择的 ${params} 解开`
      } else if (result.mode !== mode || result.iterations !== iterations) {
        // 按密文头里的参数解开，不因为下拉框不一致就误报「口令不对」
        msg.className = 'msg warn'
        msg.textContent = `解密成功：已按密文头里的参数（${params}）解开，与当前选择不同`
      } else {
        msg.className = 'msg ok'
        msg.textContent = `解密成功（${params}）`
      }
    } catch (err) {
      out.textContent = ''
      last = ''
      msg.className = 'msg err'
      // fromB64 的 atob 异常也在这里被翻译，不再把英文原文甩给用户
      msg.textContent = (err as Error).message
    }
  }

  const bar = toolbar(
    seg<'GCM' | 'CBC'>([{ label: 'AES-GCM', value: 'GCM' }, { label: 'AES-CBC', value: 'CBC' }], mode, (v) => {
      mode = v
    }),
    iterSel,
    el('span', { class: 'spacer' }),
    btn('示例', () => {
      input.value = SAMPLE
    }, 'ghost'),
    btn('清空', () => {
      input.value = ''
      out.textContent = ''
      msg.textContent = ''
      msg.className = 'msg'
    }, 'ghost'),
  )

  const passRow = el('div', { class: 'card-box row', style: { marginBottom: '12px' } },
    el('span', { class: 'hint', text: '口令' }), passInput, showBtn,
    btn('加密 →', () => void run('enc'), 'primary'),
    btn('← 解密', () => void run('dec')),
  )

  const inputPane = pane('输入', input, { foot: foot(el('span', { text: '口令只在本页内存里参与计算，不会被保存' })) })
  const outPane = pane('输出', out, {
    actions: [
      btn('复制', () => copy(last || out.textContent || '')),
      btn('拿去当输入', () => {
        input.value = last || out.textContent || ''
        toast('已填入左侧')
      }),
    ],
  })

  /* ---------- HMAC ---------- */

  const hInput = el('textarea', { class: 'ta', spellcheck: false, placeholder: '要签名的内容…', style: { minHeight: '90px' } })
  const hKey = el('input', { class: 'inp', type: 'password', placeholder: 'HMAC 密钥', style: { flex: '1' } })
  const hShow = el('button', {
    class: 'btn ghost',
    text: '显示',
    onclick: () => {
      hKey.type = hKey.type === 'password' ? 'text' : 'password'
      hShow.textContent = hKey.type === 'password' ? '显示' : '隐藏'
    },
  })
  const hHash = el('select', { class: 'inp w-md' })
  for (const h of ['SHA-256', 'SHA-1', 'SHA-512']) hHash.append(el('option', { value: h, text: h }))
  const hOut = el('pre', { class: 'out', dataset: { ph: '签名结果（Hex）…' }, style: { minHeight: '80px' } })
  let hValue = ''

  const hmacPane = pane('HMAC 签名', hOut, {
    actions: [
      btn('签名', () => {
        if (!hKey.value) return toast('先填密钥')
        void hmac(hInput.value, hKey.value, hHash.value as 'SHA-256').then((sig) => {
          hValue = sig
          hOut.textContent = sig
        })
      }, 'primary'),
      btn('复制', () => copy(hValue)),
    ],
    foot: foot(el('span', { text: 'Hex 小写输出，可直接和网关返回的签名比对' })),
  })

  root.append(
    msg,
    bar,
    passRow,
    el('div', { class: 'panes' }, inputPane, outPane),
    el('div', { class: 'card-box stack', style: { marginTop: '16px' } },
      el('div', { class: 'row' }, hKey, hShow, hHash),
      hInput,
      hmacPane,
    ),
  )
  if (ctx.src) {
    input.value = ctx.src
  }
  input.focus()
}
