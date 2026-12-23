import { sm2, sm3, sm4 } from 'sm-crypto'
import { el } from '../../core/dom'
import { copy, debounce, toast } from '../../core/kit'
import type { ToolCtx } from '../../core/types'
import { btn, foot, pane, toolbar } from '../../core/ui'

const DEFAULT_SM4_KEY = '0123456789abcdeffedcba9876543210'
const ENC = new TextEncoder()

/** 统一转 UTF-8 字节：库自带的 utf8ToArray 在 4 字节码点上用 & 0x1c 掩码，U+40000 以上会丢位 */
const utf8 = (text: string): number[] => Array.from(ENC.encode(text))

/**
 * 运行时这三个 API 都接受字节数组，但仓库里的 .d.ts 只声明了 string；
 * 按运行时真实签名收窄一次，省得每个调用点都写断言。
 */
const sm4Arr = sm4 as unknown as {
  encrypt(msg: number[], key: string, options?: { mode?: 'cbc' | 'ecb'; iv?: string }): string
}
const sm2Arr = sm2 as unknown as {
  doEncrypt(msg: number[], publicKey: string, cipherMode?: 0 | 1): string
  doSignature(msg: number[], privateKey: string, options?: { hash?: boolean }): string
  doVerifySignature(msg: number[], signHex: string, publicKey: string, options?: { hash?: boolean }): boolean
}

/** 16 字节随机 IV（32 位 hex）：固定全零 IV 在 CBC 下等于没加 IV，不能拿来做默认值 */
function randomIvHex(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, '0')).join('')
}

/** sm-crypto 只抛英文异常且不分场景，这里按消息映射成人话 */
function translateSmError(err: unknown): string {
  const raw = (err as Error)?.message || String(err)
  if (/padding is invalid/i.test(raw)) return '解密失败：密文被改过，或者密钥 / IV / 密文格式对不上'
  if (/key is invalid/i.test(raw)) return '密钥必须是 16 字节（32 位十六进制）'
  if (/iv is invalid/i.test(raw)) return 'IV 必须是 16 字节（32 位十六进制）'
  if (/Invalid public key/i.test(raw)) return '公钥格式不对：需要 04 开头的 130 位十六进制'
  if (/input is not supported/i.test(raw)) return '输入里有不支持的字符（超出 UTF-8 编码范围）'
  return raw
}

type Tab = 'sm4' | 'sm3' | 'sm2'

export default function render(root: HTMLElement, ctx: ToolCtx): void {
  let tab: Tab = 'sm4'
  // SM2 密钥对提到外层：切到别的 tab 再切回来不能把刚生成的密钥弄丢
  let sm2PrivateKey = ''
  let sm2PublicKey = ''
  // 「发送到…」送进来的内容只消费一次，避免每次重绘 tab 都覆盖用户新输入
  let incoming: string | null = ctx.src
  const requested = ctx.params.get('mode')
  if (requested === 'sm3' || requested === 'sm2' || requested === 'sm4') tab = requested
  const msg = el('div', { class: 'msg' })
  const tabs = el('div', { class: 'tabs' })
  const host = el('div')

  const TABS: Array<{ id: Tab; label: string }> = [
    { id: 'sm4', label: 'SM4 对称加密' },
    { id: 'sm3', label: 'SM3 摘要' },
    { id: 'sm2', label: 'SM2 非对称' },
  ]

  function paintTabs(): void {
    tabs.innerHTML = ''
    for (const t of TABS) {
      tabs.append(
        el('button', {
          class: `tab${tab === t.id ? ' on' : ''}`,
          text: t.label,
          onclick: () => {
            tab = t.id
            paintTabs()
            paintBody()
          },
        }),
      )
    }
  }

  function showError(err: unknown): void {
    msg.className = 'msg err'
    msg.textContent = translateSmError(err)
  }

  /* ---------------- SM4 ---------------- */

  function sm4View(): void {
    host.innerHTML = ''
    const modeSel = el('select', { class: 'inp w-md' })
    modeSel.append(el('option', { value: 'cbc', text: 'CBC（需要 IV）' }), el('option', { value: 'ecb', text: 'ECB' }))
    const keyInput = el('input', { class: 'inp', value: DEFAULT_SM4_KEY, style: { flex: '1', minWidth: '260px' } })
    const ivInput = el('input', { class: 'inp', value: randomIvHex(), style: { width: '160px' } })
    const input = el('textarea', { class: 'ta', spellcheck: false, placeholder: '明文，或要解密的 Hex 密文…' })
    const out = el('pre', { class: 'out', dataset: { ph: '结果…' } })
    let value = ''
    if (incoming !== null) {
      input.value = incoming
      incoming = null
    }

    const run = (dir: 'enc' | 'dec'): void => {
      msg.className = 'msg'
      msg.textContent = ''
      try {
        if (!input.value.trim()) return
        const key = keyInput.value.trim()
        if (!/^[0-9a-fA-F]{32}$/.test(key)) throw new Error('SM4 密钥必须是 32 位十六进制（16 字节）')
        const mode = modeSel.value as 'cbc' | 'ecb'
        const iv = ivInput.value.trim()
        if (mode === 'cbc' && !/^[0-9a-fA-F]{32}$/.test(iv)) throw new Error('CBC 模式的 IV 也必须是 32 位十六进制')
        if (dir === 'enc') {
          // 自己转 UTF-8 字节：库自带的 utf8ToArray 在 4 字节码点上会丢位（& 0x1c）
          value = sm4Arr.encrypt(utf8(input.value), key, { mode, iv })
        } else {
          const cipher = input.value.trim()
          if (!/^[0-9a-fA-F]+$/.test(cipher)) throw new Error('要解密的密文必须是十六进制字符串（别把 Base64 粘进来）')
          if (cipher.length % 32 !== 0) throw new Error('密文长度必须是 32 位十六进制的整数倍（SM4 分组 16 字节）')
          value = sm4.decrypt(cipher, key, { mode, iv })
          // 库解密失败会静默返回空串，不能当成「解密完成」
          if (!value) throw new Error('解密失败：密钥或 IV 不对，或者密文不是这套参数加密的')
        }
        out.textContent = value
        msg.className = 'msg ok'
        msg.textContent =
          dir === 'enc'
            ? mode === 'cbc'
              ? '加密完成，输出 Hex；CBC 模式下 IV 也要一起保存，否则解不回来'
              : '加密完成，输出 Hex'
            : '解密完成'
      } catch (err) {
        value = ''
        out.textContent = ''
        showError(err)
      }
    }

    const bar = toolbar(
      el('span', { class: 'hint', text: '模式' }), modeSel,
      el('span', { class: 'hint', text: '密钥' }), keyInput,
      el('span', { class: 'hint', text: 'IV' }), ivInput,
      btn('换 IV', () => {
        ivInput.value = randomIvHex()
      }, 'ghost'),
      el('span', { class: 'spacer' }),
      btn('加密 →', () => run('enc'), 'primary'),
      btn('← 解密', () => run('dec')),
    )

    host.append(
      bar,
      el('div', { class: 'panes' },
        pane('输入', input, { foot: foot(el('span', { text: 'SM4 密钥与 IV 都是 16 字节十六进制' })) }),
        pane('输出', out, {
          actions: [
            btn('复制', () => copy(value || out.textContent || '')),
            btn('拿去当输入', () => {
              input.value = value || out.textContent || ''
              toast('已填入左侧')
            }),
          ],
        }),
      ),
    )
  }

  /* ---------------- SM3 ---------------- */

  function sm3View(): void {
    host.innerHTML = ''
    const input = el('textarea', { class: 'ta', spellcheck: false, placeholder: '要算摘要的文本…' })
    const out = el('pre', { class: 'out', dataset: { ph: 'SM3 摘要（Hex）…' } })
    let value = ''
    if (incoming !== null) {
      input.value = incoming
      incoming = null
    }

    const run = (): void => {
      msg.className = 'msg'
      msg.textContent = ''
      try {
        value = input.value ? sm3(utf8(input.value)) : ''
        out.textContent = value
      } catch (err) {
        showError(err)
      }
    }

    host.append(
      toolbar(btn('计算', run, 'primary'), el('span', { class: 'spacer' }), btn('示例', () => {
        input.value = 'abc'
        run()
      }, 'ghost')),
      el('div', { class: 'panes' },
        pane('输入', input, { foot: foot(el('span', { text: '输出 256 位摘要，等同 SHA-256 长度' })) }),
        pane('输出', out, { actions: [btn('复制', () => copy(value))] }),
      ),
    )
    // 2MB 文本一次全量 SM3 要 77ms，跟着每次按键跑会明显卡手
    input.addEventListener('input', debounce(run, 200))
    run()
  }

  /* ---------------- SM2 ---------------- */

  function sm2View(): void {
    host.innerHTML = ''
    const privInput = el('textarea', { class: 'ta', spellcheck: false, placeholder: '私钥（Hex）…', style: { minHeight: '80px' } })
    const pubInput = el('textarea', { class: 'ta', spellcheck: false, placeholder: '公钥（04 开头的 Hex）…', style: { minHeight: '80px' } })
    const dataInput = el('textarea', { class: 'ta', spellcheck: false, placeholder: '明文 / 密文 / 待签名内容…', style: { minHeight: '80px' } })
    // 验签的原文和签名分开填：以前按行拆，多行原文自己签自己都验不过
    const signInput = el('textarea', { class: 'ta', spellcheck: false, placeholder: '验签用的签名（Hex）…', style: { minHeight: '60px' } })
    const out = el('pre', { class: 'out', dataset: { ph: '结果…' }, style: { minHeight: '80px' } })
    const cipherSel = el('select', { class: 'inp w-md' })
    cipherSel.append(el('option', { value: '1', text: 'C1C3C2（新标准）' }), el('option', { value: '0', text: 'C1C2C3（旧标准）' }))
    let value = ''
    if (incoming !== null) {
      dataInput.value = incoming
      incoming = null
    }

    const sync = (): void => {
      privInput.value = sm2PrivateKey
      pubInput.value = sm2PublicKey
    }

    const gen = (): void => {
      const pair = sm2.generateKeyPairHex()
      sm2PrivateKey = pair.privateKey
      sm2PublicKey = pair.publicKey
      sync()
      msg.className = 'msg ok'
      msg.textContent = '已生成一对新密钥，私钥不要发给别人'
    }

    const act = (kind: 'enc' | 'dec' | 'sign' | 'verify'): void => {
      msg.className = 'msg'
      msg.textContent = ''
      try {
        const mode = (cipherSel.value === '0' ? 0 : 1) as 0 | 1
        const data = dataInput.value.trim()
        if (!data) return
        if (kind === 'enc') {
          if (!sm2PublicKey) throw new Error('先填公钥')
          value = sm2Arr.doEncrypt(utf8(data), sm2PublicKey, mode)
        } else if (kind === 'dec') {
          if (!sm2PrivateKey) throw new Error('先填私钥')
          value = sm2.doDecrypt(data, sm2PrivateKey, mode)
          if (!value) throw new Error('解密失败：私钥不对，或者密文不是这把私钥能解的')
        } else if (kind === 'sign') {
          if (!sm2PrivateKey) throw new Error('先填私钥')
          value = sm2Arr.doSignature(utf8(data), sm2PrivateKey, { hash: true })
          signInput.value = value
        } else {
          if (!sm2PublicKey) throw new Error('先填公钥')
          const sign = signInput.value.trim()
          if (!sign) throw new Error('验签要先填签名')
          value = sm2Arr.doVerifySignature(utf8(data), sign, sm2PublicKey, { hash: true })
            ? '验签通过'
            : '验签失败'
        }
        out.textContent = value
      } catch (err) {
        value = ''
        out.textContent = ''
        showError(err)
      }
    }

    host.append(
      toolbar(
        btn('生成密钥对', gen, 'primary'),
        el('span', { class: 'hint', text: '密文顺序' }), cipherSel,
        el('span', { class: 'spacer' }),
        btn('加密', () => act('enc')),
        btn('解密', () => act('dec')),
        btn('签名', () => act('sign')),
        btn('验签', () => act('verify')),
      ),
      el('div', { class: 'grid-2' },
        el('div', { class: 'field' }, el('span', { class: 'field-label', text: '私钥' }), privInput),
        el('div', { class: 'field' }, el('span', { class: 'field-label', text: '公钥' }), pubInput),
      ),
      el('div', { style: { marginTop: '10px' } },
        pane('内容', dataInput, {
          foot: foot(el('span', { text: '加密 / 解密 / 签名都用这里；验签时这里填原文' })),
        }),
      ),
      el('div', { style: { marginTop: '10px' } },
        pane('签名', signInput, { foot: foot(el('span', { text: '只有验签需要，签名完成后会自动填进来' })) }),
      ),
      el('div', { style: { marginTop: '10px' } },
        pane('输出', out, { actions: [btn('复制', () => copy(value || out.textContent || ''))] }),
      ),
    )

    sync()
    privInput.addEventListener('input', () => {
      sm2PrivateKey = privInput.value.trim()
    })
    pubInput.addEventListener('input', () => {
      sm2PublicKey = pubInput.value.trim()
    })
  }

  function paintBody(): void {
    if (tab === 'sm4') sm4View()
    else if (tab === 'sm3') sm3View()
    else sm2View()
  }

  paintTabs()
  root.append(msg, tabs, host)
  paintBody()
}
