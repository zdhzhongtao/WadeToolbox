import { clear, el, kv } from '../../core/dom'
import { onFiles } from '../../core/files'
import { copy, debounce, toast } from '../../core/kit'
import type { ToolCtx } from '../../core/types'
import { btn, foot, pane, toolbar } from '../../core/ui'
import {
  buildMaskedMarkdownSummary,
  decodeSamlInput,
  encodeRedirectDeflateRaw,
  formatXml,
  parseSamlDocument,
  type CertSummaryForMarkdown,
  type DecodedSamlInput,
  type SamlEndpoint,
  type SamlMetadataCertificate,
  type SamlParseResult,
  type TimeWindowDiagnosis,
} from './parser'
import {
  buildSyntheticX509Der,
  compareX509Certificates,
  derToBase64,
  derToPem,
  parseX509Input,
  type CertValidityStatus,
  type X509CertInfo,
} from './x509'

type TabId = 'saml' | 'cert' | 'compare'

function fmtUtcLocal(iso: string | undefined): string {
  if (!iso) return '-'
  const ms = Date.parse(iso)
  if (!Number.isFinite(ms)) return iso
  const local = new Date(ms).toLocaleString('zh-CN', { hour12: false })
  return `${iso}（本地 ${local}）`
}

function validityBadgeClass(status: TimeWindowDiagnosis['status'] | CertValidityStatus): string {
  if (status === 'valid') return 'saml-badge ok'
  if (status === 'expired') return 'saml-badge err'
  if (status === 'expiring_soon' || status === 'not_yet_valid') return 'saml-badge warn'
  return 'saml-badge info'
}

function msgClassForValidity(status: TimeWindowDiagnosis['status'] | CertValidityStatus): string {
  if (status === 'valid') return 'msg ok'
  if (status === 'expired') return 'msg err'
  if (status === 'expiring_soon' || status === 'not_yet_valid') return 'msg warn'
  return 'msg info'
}

function roleUseLabel(cert: { role?: string; use?: string }): string {
  const parts: string[] = []
  if (cert.role) parts.push(cert.role)
  if (cert.use === 'signing') parts.push('signing · 签名')
  else if (cert.use === 'encryption') parts.push('encryption · 加密')
  else if (cert.use === 'unspecified') parts.push('未指定用途')
  return parts.join(' / ') || '内嵌证书'
}

function makeSyntheticResponseXml(): string {
  const now = Date.now()
  const issue = new Date(now - 30_000).toISOString()
  const notBefore = new Date(now - 120_000).toISOString()
  const notOnOrAfter = new Date(now + 5 * 60_000).toISOString()
  const certB64 = derToBase64(
    buildSyntheticX509Der({
      commonName: 'demo-idp.example.test',
      organization: 'Example Test Org',
      organizationalUnit: 'SSO Lab',
      country: 'CN',
      serialHex: '0123456789ABCDEF',
      notBefore: new Date(now - 30 * 86_400_000),
      notAfter: new Date(now + 180 * 86_400_000),
      signatureSeed: 0x11,
    }),
  )
  return `<?xml version="1.0" encoding="UTF-8"?>
<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_resp_demo_001" InResponseTo="_req_demo_001" Version="2.0" IssueInstant="${issue}" Destination="https://sp.example.test/saml/acs">
  <saml:Issuer>https://idp.example.test/tenant-demo</saml:Issuer>
  <samlp:Status>
    <samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/>
  </samlp:Status>
  <saml:Assertion ID="_assert_demo_001" Version="2.0" IssueInstant="${issue}">
    <saml:Issuer>https://idp.example.test/tenant-demo</saml:Issuer>
    <ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#">
      <ds:SignedInfo>
        <ds:SignatureMethod Algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"/>
        <ds:Reference URI="#_assert_demo_001">
          <ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>
        </ds:Reference>
      </ds:SignedInfo>
      <ds:SignatureValue>SYNTHETIC_SIGNATURE_PLACEHOLDER_NOT_REAL_DATA_000111222333</ds:SignatureValue>
      <ds:KeyInfo>
        <ds:X509Data>
          <ds:X509Certificate>${certB64}</ds:X509Certificate>
        </ds:X509Data>
      </ds:KeyInfo>
    </ds:Signature>
    <saml:Subject>
      <saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">alice.demo@example.test</saml:NameID>
      <saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
        <saml:SubjectConfirmationData InResponseTo="_req_demo_001" NotOnOrAfter="${notOnOrAfter}" Recipient="https://sp.example.test/saml/acs"/>
      </saml:SubjectConfirmation>
    </saml:Subject>
    <saml:Conditions NotBefore="${notBefore}" NotOnOrAfter="${notOnOrAfter}">
      <saml:AudienceRestriction>
        <saml:Audience>https://sp.example.test/metadata</saml:Audience>
      </saml:AudienceRestriction>
    </saml:Conditions>
    <saml:AuthnStatement AuthnInstant="${issue}" SessionIndex="_sess_demo_001">
      <saml:AuthnContext>
        <saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport</saml:AuthnContextClassRef>
      </saml:AuthnContext>
    </saml:AuthnStatement>
    <saml:AttributeStatement>
      <saml:Attribute Name="http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress" FriendlyName="email">
        <saml:AttributeValue>alice.demo@example.test</saml:AttributeValue>
      </saml:Attribute>
      <saml:Attribute Name="http://schemas.xmlsoap.org/ws/2005/05/identity/claims/displayname" FriendlyName="displayName">
        <saml:AttributeValue>Alice Demo</saml:AttributeValue>
      </saml:Attribute>
      <saml:Attribute Name="groups">
        <saml:AttributeValue>Platform-Engineers</saml:AttributeValue>
        <saml:AttributeValue>SSO-Testers</saml:AttributeValue>
      </saml:Attribute>
    </saml:AttributeStatement>
  </saml:Assertion>
</samlp:Response>`
}

function makeSyntheticMetadataXml(): string {
  const now = Date.now()
  const validUntil = new Date(now + 90 * 86_400_000).toISOString()
  const signCert = derToBase64(
    buildSyntheticX509Der({
      commonName: 'demo-idp-signing.example.test',
      organization: 'Example Test Org',
      country: 'CN',
      serialHex: '0A0B0C0D0E0F01',
      notBefore: new Date(now - 30 * 86_400_000),
      notAfter: new Date(now + 180 * 86_400_000),
      signatureSeed: 0x22,
    }),
  )
  const encCert = derToBase64(
    buildSyntheticX509Der({
      commonName: 'demo-idp-encrypt.example.test',
      organization: 'Example Test Org',
      country: 'CN',
      serialHex: '0A0B0C0D0E0F02',
      notBefore: new Date(now - 30 * 86_400_000),
      notAfter: new Date(now + 20 * 86_400_000),
      signatureSeed: 0x33,
    }),
  )
  return `<?xml version="1.0" encoding="UTF-8"?>
<EntityDescriptor xmlns="urn:oasis:names:tc:SAML:2.0:metadata" entityID="https://idp.example.test/tenant-demo" validUntil="${validUntil}">
  <IDPSSODescriptor WantAuthnRequestsSigned="true" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
    <KeyDescriptor use="signing">
      <KeyInfo xmlns="http://www.w3.org/2000/09/xmldsig#">
        <X509Data>
          <X509Certificate>${signCert}</X509Certificate>
        </X509Data>
      </KeyInfo>
    </KeyDescriptor>
    <KeyDescriptor use="encryption">
      <KeyInfo xmlns="http://www.w3.org/2000/09/xmldsig#">
        <X509Data>
          <X509Certificate>${encCert}</X509Certificate>
        </X509Data>
      </KeyInfo>
    </KeyDescriptor>
    <NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</NameIDFormat>
    <NameIDFormat>urn:oasis:names:tc:SAML:2.0:nameid-format:persistent</NameIDFormat>
    <SingleLogoutService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="https://idp.example.test/saml/slo"/>
    <SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="https://idp.example.test/saml/sso"/>
    <SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" Location="https://idp.example.test/saml/sso"/>
  </IDPSSODescriptor>
</EntityDescriptor>`
}

function makeSyntheticAuthnRequestXml(): string {
  const issue = new Date().toISOString()
  return `<samlp:AuthnRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_req_demo_002" Version="2.0" IssueInstant="${issue}" Destination="https://idp.example.test/saml/sso" AssertionConsumerServiceURL="https://sp.example.test/saml/acs" ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">
  <saml:Issuer>https://sp.example.test/metadata</saml:Issuer>
  <samlp:NameIDPolicy Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress" AllowCreate="true"/>
</samlp:AuthnRequest>`
}

export default function render(root: HTMLElement, ctx: ToolCtx): () => void {
  let disposed = false
  let activeTab: TabId = 'saml'
  let samlSeq = 0
  let certSeq = 0
  let cmpSeq = 0

  let lastDecoded: DecodedSamlInput | null = null
  let lastParsed: SamlParseResult | null = null
  let lastCertSummaries: CertSummaryForMarkdown[] = []
  let lastFormattedXml = ''

  /* ---------------- 公共切换辅助 ---------------- */

  function switchTab(next: TabId): void {
    activeTab = next
    paintTabs()
  }

  function inspectCert(b64OrPem: string): void {
    certInput.value = b64OrPem
    switchTab('cert')
    void runCertParse()
  }

  function sendToCompare(side: 'A' | 'B', b64OrPem: string): void {
    if (side === 'A') cmpLeftInput.value = b64OrPem
    else cmpRightInput.value = b64OrPem
    switchTab('compare')
    void runCompare()
  }

  /* ---------------- Tab 1: SAML 报文 / Metadata ---------------- */

  const samlFormatBadge = el('span', { class: 'hint', text: '自动识别 XML / Base64 / URL / DeflateRaw' })
  const samlStatus = el('div', { class: 'msg' })
  const samlInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴 SAML Response / AuthnRequest / IdP or SP Metadata XML、Base64、URL-Encoded Base64，或完整 HTTP-Redirect URL…',
    style: { minHeight: '160px' },
  })
  const samlOutput = el('div', { class: 'stack', style: { marginTop: '12px' } })
  const samlFilePicker = el('input', {
    type: 'file',
    accept: '.xml,.txt,.saml',
    style: { display: 'none' },
  })

  function renderEndpointsTable(title: string, endpoints: SamlEndpoint[]): HTMLElement {
    const tbody = el('tbody', null)
    for (const ep of endpoints) {
      const idxLabel = ep.index ? ` #${ep.index}` : ''
      const defBadge = ep.isDefault ? el('span', { class: 'saml-badge info', text: '默认' }) : null
      tbody.append(
        el(
          'tr',
          null,
          el(
            'td',
            { class: 'k' },
            el('div', { class: 'row', style: { gap: '6px' } },
              el('span', { class: 'saml-badge info', text: `${ep.bindingShort}${idxLabel}` }),
              defBadge,
            ),
          ),
          el('td', { class: 'v', text: ep.location || '-' }),
          el(
            'td',
            { style: { width: '74px', textAlign: 'right' } },
            ep.location ? btn('复制', () => copy(ep.location, '端点 URL 已复制'), 'ghost') : null,
          ),
        ),
      )
    }
    return el(
      'div',
      { class: 'stack', style: { gap: '6px' } },
      el('div', { class: 'saml-section-title', text: `${title}（${endpoints.length}）` }),
      el(
        'div',
        { class: 'table-wrap' },
        el(
          'table',
          { class: 'data' },
          el('thead', null, el('tr', null, el('th', { text: 'Binding' }), el('th', { text: 'Location URL' }), el('th', { text: '' }))),
          tbody,
        ),
      ),
    )
  }

  function renderCertCard(
    item: { role?: string; use?: string; base64: string },
    index: number,
    onInfo: (info: X509CertInfo) => void,
  ): HTMLElement {
    const card = el('div', { class: 'saml-cert-card' })
    const head = el(
      'div',
      { class: 'row' },
      el('span', { class: 'saml-badge info', text: roleUseLabel(item) }),
      el('span', { class: 'hint', text: `证书 #${index + 1}` }),
      el('span', { class: 'spacer' }),
      btn('证书详情', () => inspectCert(item.base64), 'ghost'),
      btn('设为对比 A', () => sendToCompare('A', item.base64), 'ghost'),
      btn('设为对比 B', () => sendToCompare('B', item.base64), 'ghost'),
    )
    const metaBox = el('div', { class: 'hint', text: '正在解析证书指纹…' })
    card.append(head, metaBox)

    void parseX509Input(item.base64)
      .then((info) => {
        if (disposed) return
        onInfo(info)
        clear(metaBox)
        metaBox.className = 'stack'
        metaBox.style.gap = '6px'
        metaBox.append(
          el(
            'div',
            { class: 'row' },
            el('span', { class: validityBadgeClass(info.validity.status), text: info.validity.label }),
            el('span', { class: 'hint', text: `${info.publicKey.detail} · ${info.signatureAlgorithm}` }),
          ),
          el('div', { class: 'mono-sm', text: `Subject: ${info.subject.formatted}` }),
          el(
            'div',
            { class: 'saml-fp-row' },
            el('span', { class: 'hint', text: 'SHA-256' }),
            el('code', { class: 'mono-sm', text: info.fingerprints.sha256 }),
            btn('复制', () => copy(info.fingerprints.sha256, 'SHA-256 指纹已复制'), 'ghost'),
          ),
        )
      })
      .catch((err: unknown) => {
        if (disposed) return
        metaBox.className = 'msg err'
        metaBox.textContent = `证书解析失败：${err instanceof Error ? err.message : String(err)}`
      })

    return card
  }

  function renderRawXmlSection(xml: string): HTMLElement {
    const details = el('details', { class: 'card-box saml-raw-xml' })
    const summary = el('summary', { class: 'saml-summary', text: `格式化原始 XML（${xml.length} 字符，点击展开）` })
    const pre = el('pre', { class: 'out saml-xml-pre' })
    pre.textContent = xml
    details.append(summary, pre)
    return details
  }

  async function runSamlParse(): Promise<void> {
    const my = ++samlSeq
    clear(samlOutput)
    lastDecoded = null
    lastParsed = null
    lastCertSummaries = []
    lastFormattedXml = ''

    const raw = samlInput.value.trim()
    if (!raw) {
      samlStatus.className = 'msg'
      samlStatus.textContent = ''
      samlFormatBadge.textContent = '自动识别 XML / Base64 / URL / DeflateRaw'
      return
    }

    samlStatus.className = 'msg info'
    samlStatus.textContent = '正在本地解码与解析…'

    let decoded: DecodedSamlInput
    let parsed: SamlParseResult
    try {
      decoded = await decodeSamlInput(raw)
      if (disposed || my !== samlSeq) return
      parsed = parseSamlDocument(decoded.xml)
      lastFormattedXml = formatXml(decoded.xml)
    } catch (err) {
      if (disposed || my !== samlSeq) return
      samlFormatBadge.textContent = '识别失败'
      samlStatus.className = 'msg err'
      samlStatus.textContent = err instanceof Error ? err.message : String(err)
      return
    }

    lastDecoded = decoded
    lastParsed = parsed
    samlFormatBadge.textContent = `${decoded.formatLabel} · ${decoded.steps.join(' → ')}`

    // 顶栏操作区：一键脱敏导出 Markdown
    const actionBar = el(
      'div',
      { class: 'row' },
      btn(
        '复制脱敏排障摘要 (Markdown)',
        () => {
          if (!lastParsed) return
          const md = buildMaskedMarkdownSummary(lastParsed, {
            decoded: lastDecoded ?? undefined,
            certSummaries: lastCertSummaries,
          })
          void copy(md, '脱敏 Markdown 摘要已复制')
        },
        'primary',
      ),
      btn('复制格式化 XML', () => copy(lastFormattedXml, '格式化 XML 已复制')),
    )

    if (parsed.kind === 'response' && parsed.assertion?.claims.length) {
      actionBar.append(
        btn('复制 Claims JSON', () => {
          const obj: Record<string, string | string[]> = {}
          for (const c of parsed.assertion!.claims) {
            obj[c.name] = c.values.length <= 1 ? (c.values[0] ?? '') : c.values
          }
          void copy(JSON.stringify(obj, null, 2), 'Claims JSON 已复制')
        }),
      )
    }

    samlOutput.append(actionBar)

    // ---- 1) Response / Assertion ----
    if (parsed.kind === 'response') {
      const a = parsed.assertion
      if (!parsed.statusOk) {
        samlStatus.className = 'msg err'
        samlStatus.textContent = `SAML 状态失败：${parsed.statusShort ?? parsed.statusCode ?? '未知'}${parsed.statusMessage ? ` · ${parsed.statusMessage}` : ''}`
      } else if (a) {
        samlStatus.className = msgClassForValidity(a.validity.status)
        samlStatus.textContent = `${parsed.rootName} 解析成功 · 状态：Success · 断言有效期：${a.validity.label}`
      } else if (parsed.hasEncryptedAssertion) {
        samlStatus.className = 'msg warn'
        samlStatus.textContent = `${parsed.rootName} 包含 <EncryptedAssertion>（加密断言需 SP 私钥在服务端解密，浏览器不处理私钥）`
      } else {
        samlStatus.className = 'msg info'
        samlStatus.textContent = `${parsed.rootName} 解析成功（未包含 Assertion 节点）`
      }

      const pairs: Array<[string, string]> = [
        ['类型', parsed.rootName],
        ['Issuer', parsed.issuer ?? '-'],
        ['Destination', parsed.destination ?? '-'],
        ['ID', parsed.id ?? '-'],
        ['InResponseTo', parsed.inResponseTo ?? '-'],
        ['IssueInstant', fmtUtcLocal(parsed.issueInstant)],
        ['StatusCode', parsed.statusCode ?? (parsed.rootName === 'Assertion' ? '(直接断言)' : '-')],
      ]
      if (parsed.subStatusCode) pairs.push(['SubStatusCode', parsed.subStatusCode])
      if (parsed.statusMessage) pairs.push(['StatusMessage', parsed.statusMessage])
      if (a) {
        pairs.push(['NameID', a.nameId ?? '-'])
        if (a.nameIdFormat) pairs.push(['NameIDFormat', a.nameIdFormat])
        if (a.recipient) pairs.push(['Recipient', a.recipient])
        pairs.push(['NotBefore', fmtUtcLocal(a.notBefore)])
        pairs.push(['NotOnOrAfter', fmtUtcLocal(a.notOnOrAfter ?? a.subjectNotOnOrAfter)])
        pairs.push(['Audience', a.audiences.join(', ') || '-'])
        if (a.authnContextClassRef) pairs.push(['AuthnContext', a.authnContextClassRef])
        if (a.sessionIndex) pairs.push(['SessionIndex', a.sessionIndex])
      }
      pairs.push([
        'XML 签名',
        parsed.hasSignature
          ? `存在${parsed.signatureMethod ? ` · ${parsed.signatureMethod}` : ''}${parsed.hasSignatureValue ? ' · 含 SignatureValue' : ''}`
          : '无',
      ])
      if (parsed.assertions.length > 1) {
        pairs.push(['Assertion 数量', String(parsed.assertions.length)])
      }

      samlOutput.append(el('div', { class: 'saml-section-title', text: '核心字段' }), kv(pairs))

      if (a && a.claims.length) {
        const tbody = el('tbody', null)
        for (const c of a.claims) {
          const valContainer = el('div', { class: 'stack', style: { gap: '4px' } })
          for (const v of c.values) {
            valContainer.append(
              el(
                'div',
                { class: 'row', style: { gap: '6px' } },
                el('span', { class: 'mono-sm', text: v }),
                btn('复制', () => copy(v, '属性值已复制'), 'ghost'),
              ),
            )
          }
          tbody.append(
            el(
              'tr',
              null,
              el(
                'td',
                { class: 'k' },
                el('div', { text: c.name }),
                c.friendlyName ? el('div', { class: 'hint', text: `FriendlyName: ${c.friendlyName}` }) : null,
              ),
              el('td', { class: 'v' }, valContainer),
            ),
          )
        }
        samlOutput.append(
          el('div', { class: 'saml-section-title', text: `Claims 属性表（${a.claims.length} 项）` }),
          el(
            'div',
            { class: 'table-wrap' },
            el(
              'table',
              { class: 'data' },
              el('thead', null, el('tr', null, el('th', { text: '属性名（Name）' }), el('th', { text: '值（AttributeValue）' }))),
              tbody,
            ),
          ),
        )
      }

      if (parsed.certificates.length) {
        samlOutput.append(el('div', { class: 'saml-section-title', text: `内嵌证书（${parsed.certificates.length} 张）` }))
        parsed.certificates.forEach((b64, i) => {
          const slot: CertSummaryForMarkdown = { role: 'embedded', use: 'signing' }
          lastCertSummaries.push(slot)
          samlOutput.append(
            renderCertCard({ base64: b64 }, i, (info) => {
              slot.subject = info.subject.formatted
              slot.notAfter = info.notAfter
              slot.validityLabel = info.validity.label
              slot.sha256 = info.fingerprints.sha256
            }),
          )
        })
      }
    }

    // ---- 2) AuthnRequest ----
    else if (parsed.kind === 'authn-request') {
      samlStatus.className = 'msg ok'
      samlStatus.textContent = `AuthnRequest 解析成功（来源：${decoded.formatLabel}）`

      const pairs: Array<[string, string]> = [
        ['类型', 'AuthnRequest'],
        ['Issuer', parsed.issuer ?? '-'],
        ['Destination', parsed.destination ?? '-'],
        ['ACS URL', parsed.acsUrl ?? '-'],
        ['ProtocolBinding', parsed.protocolBinding ? `${parsed.protocolBindingShort} (${parsed.protocolBinding})` : '-'],
        ['ID', parsed.id ?? '-'],
        ['IssueInstant', fmtUtcLocal(parsed.issueInstant)],
        ['Version', parsed.version ?? '-'],
        ['ForceAuthn / IsPassive', `${parsed.forceAuthn ?? '-'} / ${parsed.isPassive ?? '-'}`],
      ]
      if (parsed.providerName) pairs.push(['ProviderName', parsed.providerName])
      if (parsed.nameIdPolicyFormat) {
        pairs.push([
          'NameIDPolicy',
          `${parsed.nameIdPolicyFormat}${parsed.nameIdPolicyAllowCreate ? ` (AllowCreate=${parsed.nameIdPolicyAllowCreate})` : ''}`,
        ])
      }
      if (parsed.requestedAuthnContext) pairs.push(['RequestedAuthnContext', parsed.requestedAuthnContext])
      if (decoded.relayState) pairs.push(['RelayState', decoded.relayState])
      if (decoded.sigAlg) pairs.push(['URL SigAlg', decoded.sigAlg])
      if (decoded.hasSignatureParam !== undefined) {
        pairs.push(['URL Signature', decoded.hasSignatureParam ? '存在' : '无'])
      }
      pairs.push(['XML 签名', parsed.hasSignature ? '存在' : '无'])

      samlOutput.append(el('div', { class: 'saml-section-title', text: 'AuthnRequest 字段' }), kv(pairs))

      if (parsed.certificates.length) {
        samlOutput.append(el('div', { class: 'saml-section-title', text: `内嵌证书（${parsed.certificates.length} 张）` }))
        parsed.certificates.forEach((b64, i) => {
          const slot: CertSummaryForMarkdown = { role: 'embedded', use: 'signing' }
          lastCertSummaries.push(slot)
          samlOutput.append(
            renderCertCard({ base64: b64 }, i, (info) => {
              slot.subject = info.subject.formatted
              slot.notAfter = info.notAfter
              slot.validityLabel = info.validity.label
              slot.sha256 = info.fingerprints.sha256
            }),
          )
        })
      }
    }

    // ---- 3) LogoutRequest / LogoutResponse ----
    else if (parsed.kind === 'logout') {
      samlStatus.className = parsed.statusOk === false ? 'msg err' : 'msg ok'
      samlStatus.textContent = `${parsed.rootName} 解析成功${parsed.statusShort ? ` · 状态：${parsed.statusShort}` : ''}`
      const pairs: Array<[string, string]> = [
        ['类型', parsed.rootName],
        ['Issuer', parsed.issuer ?? '-'],
        ['Destination', parsed.destination ?? '-'],
        ['ID', parsed.id ?? '-'],
        ['InResponseTo', parsed.inResponseTo ?? '-'],
        ['IssueInstant', fmtUtcLocal(parsed.issueInstant)],
        ['NameID', parsed.nameId ?? '-'],
        ['SessionIndex', parsed.sessionIndex ?? '-'],
        ['StatusCode', parsed.statusCode ?? '-'],
      ]
      samlOutput.append(el('div', { class: 'saml-section-title', text: '注销报文字段' }), kv(pairs))
    }

    // ---- 4) Metadata ----
    else {
      const totalCerts = parsed.entities.reduce(
        (sum, e) => sum + (e.idp?.certificates.length ?? 0) + (e.sp?.certificates.length ?? 0),
        0,
      )
      samlStatus.className = 'msg ok'
      samlStatus.textContent = `Metadata 解析成功 · 共 ${parsed.entities.length} 个 EntityDescriptor · ${totalCerts} 张证书`

      for (const entity of parsed.entities) {
        const entityBox = el('div', { class: 'card-box stack' })
        const entityPairs: Array<[string, string]> = [['entityID', entity.entityID || '-']]
        if (entity.validUntil) {
          entityPairs.push([
            'validUntil',
            `${fmtUtcLocal(entity.validUntil)}${entity.validUntilDiagnosis ? ` · ${entity.validUntilDiagnosis.label}` : ''}`,
          ])
        }
        if (entity.cacheDuration) entityPairs.push(['cacheDuration', entity.cacheDuration])
        if (entity.idp?.wantAuthnRequestsSigned !== undefined) {
          entityPairs.push(['IDP WantAuthnRequestsSigned', String(entity.idp.wantAuthnRequestsSigned)])
        }
        if (entity.sp?.authnRequestsSigned !== undefined) {
          entityPairs.push(['SP AuthnRequestsSigned', String(entity.sp.authnRequestsSigned)])
        }
        if (entity.sp?.wantAssertionsSigned !== undefined) {
          entityPairs.push(['SP WantAssertionsSigned', String(entity.sp.wantAssertionsSigned)])
        }

        entityBox.append(
          el(
            'div',
            { class: 'row' },
            el('strong', { text: entity.entityID || '(未命名 EntityDescriptor)' }),
            entity.validUntilDiagnosis
              ? el('span', { class: validityBadgeClass(entity.validUntilDiagnosis.status), text: entity.validUntilDiagnosis.label })
              : null,
            el('span', { class: 'spacer' }),
            entity.entityID ? btn('复制 entityID', () => copy(entity.entityID, 'entityID 已复制'), 'ghost') : null,
          ),
          kv(entityPairs),
        )

        if (entity.idp) {
          if (entity.idp.ssoServices.length) entityBox.append(renderEndpointsTable('IDP SingleSignOnService (SSO)', entity.idp.ssoServices))
          if (entity.idp.sloServices.length) entityBox.append(renderEndpointsTable('IDP SingleLogoutService (SLO)', entity.idp.sloServices))
          if (entity.idp.nameIdFormats.length) {
            entityBox.append(
              el('div', { class: 'saml-section-title', text: 'IDP NameIDFormat' }),
              el(
                'div',
                { class: 'chips' },
                ...entity.idp.nameIdFormats.map((f) => el('span', { class: 'chip', text: f, onclick: () => copy(f, 'NameIDFormat 已复制') })),
              ),
            )
          }
        }

        if (entity.sp) {
          if (entity.sp.acsServices.length) entityBox.append(renderEndpointsTable('SP AssertionConsumerService (ACS)', entity.sp.acsServices))
          if (entity.sp.sloServices.length) entityBox.append(renderEndpointsTable('SP SingleLogoutService (SLO)', entity.sp.sloServices))
          if (entity.sp.nameIdFormats.length) {
            entityBox.append(
              el('div', { class: 'saml-section-title', text: 'SP NameIDFormat' }),
              el(
                'div',
                { class: 'chips' },
                ...entity.sp.nameIdFormats.map((f) => el('span', { class: 'chip', text: f, onclick: () => copy(f, 'NameIDFormat 已复制') })),
              ),
            )
          }
        }

        const allCerts: SamlMetadataCertificate[] = [
          ...(entity.idp?.certificates ?? []),
          ...(entity.sp?.certificates ?? []),
        ]
        if (allCerts.length) {
          entityBox.append(el('div', { class: 'saml-section-title', text: `KeyDescriptor 证书（${allCerts.length} 张）` }))
          allCerts.forEach((certItem, i) => {
            const slot: CertSummaryForMarkdown = { role: certItem.role, use: certItem.use }
            lastCertSummaries.push(slot)
            entityBox.append(
              renderCertCard(certItem, i, (info) => {
                slot.subject = info.subject.formatted
                slot.notAfter = info.notAfter
                slot.validityLabel = info.validity.label
                slot.sha256 = info.fingerprints.sha256
              }),
            )
          })
        }

        samlOutput.append(entityBox)
      }
    }

    samlOutput.append(renderRawXmlSection(lastFormattedXml))
  }

  const samlLazy = debounce(() => void runSamlParse(), 220)
  samlInput.addEventListener('input', samlLazy)

  samlFilePicker.addEventListener('change', () => {
    const f = samlFilePicker.files?.[0]
    if (!f) return
    void f.text().then((txt) => {
      if (disposed) return
      samlInput.value = txt
      void runSamlParse()
      toast(`已载入 ${f.name}`)
    })
    samlFilePicker.value = ''
  })

  const samlPane = el(
    'div',
    { class: 'stack' },
    toolbar(
      el('span', { class: 'hint', text: '示例（合成非敏感）：' }),
      btn('示例 Response', () => {
        samlInput.value = makeSyntheticResponseXml()
        void runSamlParse()
      }, 'ghost'),
      btn('示例 Metadata', () => {
        samlInput.value = makeSyntheticMetadataXml()
        void runSamlParse()
      }, 'ghost'),
      btn('示例 Redirect AuthnRequest', () => {
        const xml = makeSyntheticAuthnRequestXml()
        void encodeRedirectDeflateRaw(xml)
          .then((encoded) => {
            if (disposed) return
            samlInput.value = `https://idp.example.test/saml/sso?SAMLRequest=${encoded}&RelayState=demo-state&SigAlg=http%3A%2F%2Fwww.w3.org%2F2001%2F04%2Fxmldsig-more%23rsa-sha256`
            void runSamlParse()
          })
          .catch(() => {
            samlInput.value = xml
            void runSamlParse()
          })
      }, 'ghost'),
      el('span', { class: 'spacer' }),
      btn('导入 XML 文件', () => samlFilePicker.click()),
      btn('清空', () => {
        samlInput.value = ''
        void runSamlParse()
      }, 'ghost'),
    ),
    samlStatus,
    pane('SAML 输入（XML / Base64 / URL-Encoded Base64 / HTTP-Redirect URL）', samlInput, {
      label: samlFormatBadge,
      foot: foot(el('span', { text: '100% 浏览器内存离线解析 · 不发请求 · 不写入 localStorage / sessionStorage' })),
    }),
    samlOutput,
    samlFilePicker,
  )

  /* ---------------- Tab 2: X.509 证书剖析 ---------------- */

  const certStatus = el('div', { class: 'msg' })
  const certInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴 PEM（-----BEGIN CERTIFICATE-----）、<ds:X509Certificate> XML 片段，或裸 Base64…',
    style: { minHeight: '150px' },
  })
  const certOutput = el('div', { class: 'stack', style: { marginTop: '12px' } })
  const certFilePicker = el('input', {
    type: 'file',
    accept: '.pem,.cer,.crt,.der,.txt',
    style: { display: 'none' },
  })

  function readCertFileInto(file: File, targetInput: HTMLTextAreaElement, onDone: () => void): void {
    void file.arrayBuffer().then((buf) => {
      if (disposed) return
      const bytes = new Uint8Array(buf)
      if (bytes.length > 0 && bytes[0] === 0x30) {
        // 二进制 DER 证书
        targetInput.value = derToPem(bytes)
      } else {
        targetInput.value = new TextDecoder('utf-8').decode(bytes)
      }
      onDone()
      toast(`已载入 ${file.name}`)
    })
  }

  function renderFingerprintRow(label: string, colonHex: string, compactHex: string): HTMLElement {
    return el(
      'div',
      { class: 'saml-fp-card' },
      el('div', { class: 'hint', text: label }),
      el(
        'div',
        { class: 'saml-fp-row' },
        el('code', { class: 'mono-sm', text: colonHex }),
        btn('复制冒号格式', () => copy(colonHex, `${label}（冒号格式）已复制`), 'ghost'),
        btn('复制纯 Hex', () => copy(compactHex, `${label}（纯 Hex）已复制`), 'ghost'),
      ),
    )
  }

  async function runCertParse(): Promise<void> {
    const my = ++certSeq
    clear(certOutput)
    const raw = certInput.value.trim()
    if (!raw) {
      certStatus.className = 'msg'
      certStatus.textContent = ''
      return
    }
    try {
      const info = await parseX509Input(raw)
      if (disposed || my !== certSeq) return
      certStatus.className = msgClassForValidity(info.validity.status)
      certStatus.textContent = `证书解析成功 · ${info.validity.label} · ${info.publicKey.detail}`

      certOutput.append(
        el(
          'div',
          { class: 'card-box stack' },
          el('div', { class: 'saml-section-title', text: '指纹（SHA-256 / SHA-1）' }),
          renderFingerprintRow('SHA-256', info.fingerprints.sha256, info.fingerprints.sha256Compact),
          renderFingerprintRow('SHA-1', info.fingerprints.sha1, info.fingerprints.sha1Compact),
        ),
        kv([
          ['Subject（使用者）', info.subject.formatted],
          ['Issuer（颁发者）', info.issuer.formatted],
          ['是否自签名', info.selfSigned ? '是（Subject === Issuer）' : '否'],
          ['版本', `v${info.version}`],
          ['序列号（Serial）', `${info.serialNumber}（${info.serialNumberCompact}）`],
          ['NotBefore（生效）', fmtUtcLocal(info.notBefore)],
          ['NotAfter（到期）', fmtUtcLocal(info.notAfter)],
          ['有效期状态', info.validity.label],
          ['公钥算法', info.publicKey.detail],
          ['签名算法', `${info.signatureAlgorithm} (${info.signatureAlgorithmOid})`],
          ['DER 字节数', `${info.derByteLength} B`],
        ]),
      )
    } catch (err) {
      if (disposed || my !== certSeq) return
      certStatus.className = 'msg err'
      certStatus.textContent = err instanceof Error ? err.message : String(err)
    }
  }

  const certLazy = debounce(() => void runCertParse(), 220)
  certInput.addEventListener('input', certLazy)
  certFilePicker.addEventListener('change', () => {
    const f = certFilePicker.files?.[0]
    if (!f) return
    readCertFileInto(f, certInput, () => void runCertParse())
    certFilePicker.value = ''
  })

  const certPane = el(
    'div',
    { class: 'stack' },
    toolbar(
      btn('导入证书 (.pem/.cer/.crt/.der)', () => certFilePicker.click()),
      btn('示例证书', () => {
        certInput.value = derToPem(
          buildSyntheticX509Der({
            commonName: 'demo-idp.example.test',
            organization: 'Example Test Org',
            organizationalUnit: 'Identity Lab',
            country: 'CN',
            serialHex: '1122334455667788',
            signatureSeed: 0x45,
          }),
        )
        void runCertParse()
      }, 'ghost'),
      el('span', { class: 'spacer' }),
      btn('设为对比 A', () => {
        if (!certInput.value.trim()) return toast('先输入证书内容')
        sendToCompare('A', certInput.value)
      }),
      btn('设为对比 B', () => {
        if (!certInput.value.trim()) return toast('先输入证书内容')
        sendToCompare('B', certInput.value)
      }),
      btn('清空', () => {
        certInput.value = ''
        void runCertParse()
      }, 'ghost'),
    ),
    certStatus,
    pane('X.509 证书输入', certInput, {
      foot: foot(el('span', { text: '支持 PEM / <ds:X509Certificate> / 裸 Base64 / 二进制 DER · 指纹优先使用 WebCrypto' })),
    }),
    certOutput,
    certFilePicker,
  )

  /* ---------------- Tab 3: 双证书对比 ---------------- */

  const cmpStatus = el('div', { class: 'msg' })
  const cmpLeftInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴证书 A（例如 IdP Metadata 新证书）…',
    style: { minHeight: '140px' },
  })
  const cmpRightInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴证书 B（例如 SP 当前配置证书）…',
    style: { minHeight: '140px' },
  })
  const cmpLeftFp = el('span', { text: '等待输入证书 A' })
  const cmpRightFp = el('span', { text: '等待输入证书 B' })
  const cmpOutput = el('div', { class: 'stack', style: { marginTop: '12px' } })
  const cmpPickerA = el('input', { type: 'file', accept: '.pem,.cer,.crt,.der,.txt', style: { display: 'none' } })
  const cmpPickerB = el('input', { type: 'file', accept: '.pem,.cer,.crt,.der,.txt', style: { display: 'none' } })

  async function runCompare(): Promise<void> {
    const my = ++cmpSeq
    clear(cmpOutput)

    const leftRaw = cmpLeftInput.value.trim()
    const rightRaw = cmpRightInput.value.trim()

    let leftInfo: X509CertInfo | null = null
    let rightInfo: X509CertInfo | null = null
    let leftErr = ''
    let rightErr = ''

    if (leftRaw) {
      try {
        leftInfo = await parseX509Input(leftRaw)
      } catch (err) {
        leftErr = err instanceof Error ? err.message : String(err)
      }
    }
    if (rightRaw) {
      try {
        rightInfo = await parseX509Input(rightRaw)
      } catch (err) {
        rightErr = err instanceof Error ? err.message : String(err)
      }
    }
    if (disposed || my !== cmpSeq) return

    cmpLeftFp.textContent = leftInfo
      ? `SHA-256: ${leftInfo.fingerprints.sha256.slice(0, 29)}…`
      : leftErr
        ? `解析失败：${leftErr}`
        : '等待输入证书 A'

    cmpRightFp.textContent = rightInfo
      ? `SHA-256: ${rightInfo.fingerprints.sha256.slice(0, 29)}…`
      : rightErr
        ? `解析失败：${rightErr}`
        : '等待输入证书 B'

    if (!leftRaw && !rightRaw) {
      cmpStatus.className = 'msg'
      cmpStatus.textContent = ''
      return
    }
    if (leftErr || rightErr) {
      cmpStatus.className = 'msg err'
      cmpStatus.textContent = [leftErr && `证书 A：${leftErr}`, rightErr && `证书 B：${rightErr}`].filter(Boolean).join('；')
      return
    }
    if (!leftInfo || !rightInfo) {
      cmpStatus.className = 'msg info'
      cmpStatus.textContent = '请同时填入证书 A 和证书 B 以执行指纹与属性对比'
      return
    }

    const res = compareX509Certificates(leftInfo, rightInfo)
    cmpStatus.className = res.identical ? 'msg ok' : 'msg err'
    cmpStatus.textContent = res.summary

    const tbody = el('tbody', null)
    for (const f of res.fields) {
      tbody.append(
        el(
          'tr',
          { class: f.match ? 'saml-row-match' : 'saml-row-diff' },
          el('td', { class: 'k', text: f.label }),
          el('td', { class: 'v', text: f.left }),
          el('td', { class: 'v', text: f.right }),
          el(
            'td',
            { style: { width: '72px', textAlign: 'center' } },
            el('span', { class: f.match ? 'saml-badge ok' : 'saml-badge err', text: f.match ? '一致' : '差异' }),
          ),
        ),
      )
    }

    cmpOutput.append(
      el(
        'div',
        { class: 'table-wrap' },
        el(
          'table',
          { class: 'data' },
          el(
            'thead',
            null,
            el('tr', null, el('th', { text: '对比项' }), el('th', { text: '证书 A' }), el('th', { text: '证书 B' }), el('th', { text: '结果' })),
          ),
          tbody,
        ),
      ),
    )
  }

  const cmpLazy = debounce(() => void runCompare(), 220)
  cmpLeftInput.addEventListener('input', cmpLazy)
  cmpRightInput.addEventListener('input', cmpLazy)

  cmpPickerA.addEventListener('change', () => {
    const f = cmpPickerA.files?.[0]
    if (!f) return
    readCertFileInto(f, cmpLeftInput, () => void runCompare())
    cmpPickerA.value = ''
  })
  cmpPickerB.addEventListener('change', () => {
    const f = cmpPickerB.files?.[0]
    if (!f) return
    readCertFileInto(f, cmpRightInput, () => void runCompare())
    cmpPickerB.value = ''
  })

  const cmpPane = el(
    'div',
    { class: 'stack' },
    toolbar(
      btn('互换左右', () => {
        const tmp = cmpLeftInput.value
        cmpLeftInput.value = cmpRightInput.value
        cmpRightInput.value = tmp
        void runCompare()
      }),
      btn('示例对比（证书轮换）', () => {
        const now = Date.now()
        cmpLeftInput.value = derToPem(
          buildSyntheticX509Der({
            commonName: 'demo-idp.example.test',
            organization: 'Example Test Org',
            country: 'CN',
            serialHex: '00AA11BB22CC33DD',
            notBefore: new Date(now - 5 * 86_400_000),
            notAfter: new Date(now + 360 * 86_400_000),
            signatureSeed: 0x71,
          }),
        )
        cmpRightInput.value = derToPem(
          buildSyntheticX509Der({
            commonName: 'demo-idp.example.test',
            organization: 'Example Test Org',
            country: 'CN',
            serialHex: '0099887766554433',
            notBefore: new Date(now - 350 * 86_400_000),
            notAfter: new Date(now + 15 * 86_400_000),
            signatureSeed: 0x29,
          }),
        )
        void runCompare()
      }, 'ghost'),
      el('span', { class: 'spacer' }),
      btn('清空两侧', () => {
        cmpLeftInput.value = ''
        cmpRightInput.value = ''
        void runCompare()
      }, 'ghost'),
    ),
    cmpStatus,
    el(
      'div',
      { class: 'panes' },
      pane('证书 A（如 IdP Metadata）', cmpLeftInput, {
        actions: [btn('导入文件', () => cmpPickerA.click())],
        foot: foot(cmpLeftFp),
      }),
      pane('证书 B（如 SP 配置）', cmpRightInput, {
        actions: [btn('导入文件', () => cmpPickerB.click())],
        foot: foot(cmpRightFp),
      }),
    ),
    cmpOutput,
    cmpPickerA,
    cmpPickerB,
  )

  /* ---------------- 标签页外壳 ---------------- */

  const tabs = el('div', { class: 'tabs' })
  const body = el('div')

  function paintTabs(): void {
    clear(tabs)
    const items: Array<{ id: TabId; label: string }> = [
      { id: 'saml', label: 'SAML 报文 / Metadata' },
      { id: 'cert', label: 'X.509 证书剖析' },
      { id: 'compare', label: '双证书对比' },
    ]
    for (const item of items) {
      tabs.append(
        el('button', {
          class: `tab${activeTab === item.id ? ' on' : ''}`,
          type: 'button',
          text: item.label,
          onclick: () => switchTab(item.id),
        }),
      )
    }
    clear(body)
    if (activeTab === 'saml') body.append(samlPane)
    else if (activeTab === 'cert') body.append(certPane)
    else body.append(cmpPane)
  }

  root.append(tabs, body)
  paintTabs()

  /* ---------------- 文件拖拽接管 ---------------- */

  const offFiles = onFiles((detail) => {
    const file = detail.files[0]
    if (!file) return
    const isCertFile = /\.(pem|cer|crt|der)$/i.test(file.name)
    if (isCertFile) {
      void file.arrayBuffer().then((buf) => {
        if (disposed) return
        const bytes = new Uint8Array(buf)
        const content = bytes.length > 0 && bytes[0] === 0x30
          ? derToPem(bytes)
          : new TextDecoder('utf-8').decode(bytes)
        if (activeTab === 'compare') {
          if (!cmpLeftInput.value.trim()) cmpLeftInput.value = content
          else cmpRightInput.value = content
          void runCompare()
        } else {
          certInput.value = content
          switchTab('cert')
          void runCertParse()
        }
        toast(`已载入证书 ${file.name}`)
      })
      return
    }
    if (detail.text !== undefined) {
      samlInput.value = detail.text
      switchTab('saml')
      void runSamlParse()
      toast(`已载入 ${detail.textName ?? file.name}`)
    }
  })

  /* ---------------- 初始接力内容 ---------------- */

  if (ctx.src) {
    if (/-----BEGIN (?:X509 |TRUSTED )?CERTIFICATE-----/i.test(ctx.src)) {
      certInput.value = ctx.src
      switchTab('cert')
      void runCertParse()
    } else {
      samlInput.value = ctx.src
      void runSamlParse()
    }
  } else {
    samlInput.focus()
  }

  return () => {
    disposed = true
    samlLazy.cancel()
    certLazy.cancel()
    cmpLazy.cancel()
    offFiles()
  }
}
