import { createHash } from 'node:crypto'
import { deflateRawSync } from 'node:zlib'
import { describe, expect, it } from 'vitest'
import {
  buildMaskedMarkdownSummary,
  decodeSamlInput,
  evaluateTimeWindow,
  formatXml,
  maskSensitiveValue,
  parseSamlDocument,
} from './parser'
import {
  buildSyntheticX509Der,
  compareX509Certificates,
  derToBase64,
  derToPem,
  normalizeCertInputToDer,
  parseX509Der,
  parseX509Input,
} from './x509'

const FIXED_NOW = new Date('2026-06-15T12:00:00.000Z')

function toColonUpperHex(buf: Buffer): string {
  return Array.from(buf)
    .map((b) => b.toString(16).padStart(2, '0').toUpperCase())
    .join(':')
}

function makeSyntheticResponse(certB64: string, opts?: { status?: string; statusMessage?: string; notBefore?: string; notOnOrAfter?: string }): string {
  const status = opts?.status ?? 'urn:oasis:names:tc:SAML:2.0:status:Success'
  const statusMsg = opts?.statusMessage ? `<samlp:StatusMessage>${opts.statusMessage}</samlp:StatusMessage>` : ''
  const notBefore = opts?.notBefore ?? '2026-06-15T11:55:00.000Z'
  const notOnOrAfter = opts?.notOnOrAfter ?? '2026-06-15T12:05:00.000Z'
  return `<?xml version="1.0" encoding="UTF-8"?>
<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_resp_test_01" InResponseTo="_req_test_01" Version="2.0" IssueInstant="2026-06-15T11:59:30.000Z" Destination="https://sp.example.test/saml/acs">
  <saml:Issuer>https://idp.example.test/tenant</saml:Issuer>
  <samlp:Status>
    <samlp:StatusCode Value="${status}"/>
    ${statusMsg}
  </samlp:Status>
  <saml:Assertion ID="_assert_test_01" Version="2.0" IssueInstant="2026-06-15T11:59:30.000Z">
    <saml:Issuer>https://idp.example.test/tenant</saml:Issuer>
    <ds:Signature xmlns:ds="http://www.w3.org/2000/09/xmldsig#">
      <ds:SignedInfo>
        <ds:SignatureMethod Algorithm="http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"/>
        <ds:Reference URI="#_assert_test_01">
          <ds:DigestMethod Algorithm="http://www.w3.org/2001/04/xmlenc#sha256"/>
        </ds:Reference>
      </ds:SignedInfo>
      <ds:SignatureValue>FAKE_SIGNATURE_VALUE_MUST_BE_REDACTED_XYZ987654321</ds:SignatureValue>
      <ds:KeyInfo>
        <ds:X509Data>
          <ds:X509Certificate>${certB64}</ds:X509Certificate>
        </ds:X509Data>
      </ds:KeyInfo>
    </ds:Signature>
    <saml:Subject>
      <saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">testuser@example.test</saml:NameID>
      <saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">
        <saml:SubjectConfirmationData InResponseTo="_req_test_01" NotOnOrAfter="${notOnOrAfter}" Recipient="https://sp.example.test/saml/acs"/>
      </saml:SubjectConfirmation>
    </saml:Subject>
    <saml:Conditions NotBefore="${notBefore}" NotOnOrAfter="${notOnOrAfter}">
      <saml:AudienceRestriction>
        <saml:Audience>https://sp.example.test/entity</saml:Audience>
      </saml:AudienceRestriction>
    </saml:Conditions>
    <saml:AuthnStatement AuthnInstant="2026-06-15T11:59:00.000Z" SessionIndex="_sess_01">
      <saml:AuthnContext>
        <saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:PasswordProtectedTransport</saml:AuthnContextClassRef>
      </saml:AuthnContext>
    </saml:AuthnStatement>
    <saml:AttributeStatement>
      <saml:Attribute Name="http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress" FriendlyName="email">
        <saml:AttributeValue>testuser@example.test</saml:AttributeValue>
      </saml:Attribute>
      <saml:Attribute Name="http://schemas.microsoft.com/identity/claims/objectidentifier" FriendlyName="oid">
        <saml:AttributeValue>11111111-2222-3333-4444-555555555555</saml:AttributeValue>
      </saml:Attribute>
      <saml:Attribute Name="roles">
        <saml:AttributeValue>admin</saml:AttributeValue>
        <saml:AttributeValue>auditor</saml:AttributeValue>
      </saml:Attribute>
    </saml:AttributeStatement>
  </saml:Assertion>
</samlp:Response>`
}

const SAMPLE_AUTHN_REQUEST = `<samlp:AuthnRequest xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_req_99" Version="2.0" IssueInstant="2026-06-15T11:58:00.000Z" Destination="https://idp.example.test/saml/sso" AssertionConsumerServiceURL="https://sp.example.test/saml/acs" ProtocolBinding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST">
  <saml:Issuer>https://sp.example.test/entity</saml:Issuer>
  <samlp:NameIDPolicy Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress" AllowCreate="true"/>
</samlp:AuthnRequest>`

describe('SAML 智能解码', () => {
  it('识别明文 XML', async () => {
    const res = await decodeSamlInput(`  \n${SAMPLE_AUTHN_REQUEST}  `)
    expect(res.format).toBe('xml')
    expect(res.xml).toContain('AuthnRequest')
  })

  it('识别标准 Base64', async () => {
    const b64 = Buffer.from(SAMPLE_AUTHN_REQUEST, 'utf8').toString('base64')
    const res = await decodeSamlInput(b64)
    expect(res.format).toBe('base64')
    expect(res.xml).toBe(SAMPLE_AUTHN_REQUEST)
  })

  it('识别 URL-Encoded Base64（含 %2B / %2F / %3D）', async () => {
    const b64 = Buffer.from(SAMPLE_AUTHN_REQUEST + '<!-- ++// -->', 'utf8').toString('base64')
    const urlEncoded = encodeURIComponent(b64)
    expect(urlEncoded).toMatch(/%[0-9A-F]{2}/)
    const res = await decodeSamlInput(urlEncoded)
    expect(res.format).toBe('url-base64')
    expect(res.xml).toContain('AuthnRequest')
  })

  it('识别 HTTP-Redirect DeflateRaw 及完整 URL 参数', async () => {
    const deflated = deflateRawSync(Buffer.from(SAMPLE_AUTHN_REQUEST, 'utf8'))
    const payload = encodeURIComponent(deflated.toString('base64'))
    const rawRes = await decodeSamlInput(payload)
    expect(rawRes.format).toBe('redirect-deflate')
    expect(rawRes.xml).toBe(SAMPLE_AUTHN_REQUEST)

    const fullUrl = `https://idp.example.test/saml/sso?SAMLRequest=${payload}&RelayState=state123&SigAlg=${encodeURIComponent('http://www.w3.org/2001/04/xmldsig-more#rsa-sha256')}&Signature=FAKE`
    const urlRes = await decodeSamlInput(fullUrl)
    expect(urlRes.format).toBe('redirect-deflate')
    expect(urlRes.queryParamName).toBe('SAMLRequest')
    expect(urlRes.relayState).toBe('state123')
    expect(urlRes.hasSignatureParam).toBe(true)
    expect(urlRes.xml).toBe(SAMPLE_AUTHN_REQUEST)
  })

  it('拒绝非法输入与包含 <!ENTITY 的 XML', async () => {
    await expect(decodeSamlInput('not-valid-saml-$$$')).rejects.toThrow()
    const xxe = `<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///etc/passwd"> ]><samlp:Response>&xxe;</samlp:Response>`
    expect(() => parseSamlDocument(xxe, FIXED_NOW)).toThrow(/ENTITY|XXE/)
  })
})

describe('SAML 报文解析与有效期判定', () => {
  const certB64 = derToBase64(
    buildSyntheticX509Der({
      commonName: 'demo-idp.example.test',
      organization: 'Example Test Org',
      country: 'CN',
      serialHex: '0123456789ABCDEF',
      notBefore: new Date('2026-01-01T00:00:00.000Z'),
      notAfter: new Date('2027-01-01T00:00:00.000Z'),
      signatureSeed: 0x10,
    }),
  )

  it('完整提取 Response 字段、状态、多值 Claims 与证书', () => {
    const parsed = parseSamlDocument(makeSyntheticResponse(certB64), FIXED_NOW)
    expect(parsed.kind).toBe('response')
    if (parsed.kind !== 'response') return

    expect(parsed.id).toBe('_resp_test_01')
    expect(parsed.inResponseTo).toBe('_req_test_01')
    expect(parsed.issuer).toBe('https://idp.example.test/tenant')
    expect(parsed.destination).toBe('https://sp.example.test/saml/acs')
    expect(parsed.statusOk).toBe(true)
    expect(parsed.hasSignature).toBe(true)
    expect(parsed.hasSignatureValue).toBe(true)
    expect(parsed.certificates).toHaveLength(1)
    expect(parsed.assertion?.nameId).toBe('testuser@example.test')
    expect(parsed.assertion?.audiences).toEqual(['https://sp.example.test/entity'])
    expect(parsed.assertion?.validity.status).toBe('valid')
    expect(parsed.assertion?.claims).toHaveLength(3)
    const roles = parsed.assertion?.claims.find((c) => c.name === 'roles')
    expect(roles?.values).toEqual(['admin', 'auditor'])
  })

  it('识别失败 StatusCode 与 StatusMessage', () => {
    const xml = makeSyntheticResponse(certB64, {
      status: 'urn:oasis:names:tc:SAML:2.0:status:Responder',
      statusMessage: 'Policy denied',
    })
    const parsed = parseSamlDocument(xml, FIXED_NOW)
    expect(parsed.kind).toBe('response')
    if (parsed.kind !== 'response') return
    expect(parsed.statusOk).toBe(false)
    expect(parsed.statusShort).toBe('Responder')
    expect(parsed.statusMessage).toBe('Policy denied')
  })

  it('精确判定 4 种有效期状态', () => {
    expect(evaluateTimeWindow('2026-06-15T11:55:00Z', '2026-06-15T12:05:00Z', FIXED_NOW).status).toBe('valid')
    expect(evaluateTimeWindow('2026-06-15T12:10:00Z', '2026-06-15T12:20:00Z', FIXED_NOW).status).toBe('not_yet_valid')
    expect(evaluateTimeWindow('2026-06-15T11:00:00Z', '2026-06-15T11:30:00Z', FIXED_NOW).status).toBe('expired')
    expect(evaluateTimeWindow(undefined, undefined, FIXED_NOW).status).toBe('unknown')
  })

  it('解析 AuthnRequest 与 EncryptedAssertion', () => {
    const req = parseSamlDocument(SAMPLE_AUTHN_REQUEST, FIXED_NOW)
    expect(req.kind).toBe('authn-request')
    if (req.kind === 'authn-request') {
      expect(req.issuer).toBe('https://sp.example.test/entity')
      expect(req.acsUrl).toBe('https://sp.example.test/saml/acs')
      expect(req.protocolBindingShort).toBe('HTTP-POST')
      expect(req.nameIdPolicyAllowCreate).toBe('true')
    }

    const encXml = `<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="_enc_01"><samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status><saml:EncryptedAssertion/></samlp:Response>`
    const encRes = parseSamlDocument(encXml, FIXED_NOW)
    expect(encRes.kind).toBe('response')
    if (encRes.kind === 'response') {
      expect(encRes.hasEncryptedAssertion).toBe(true)
      expect(encRes.assertion).toBeUndefined()
    }
  })

  it('formatXml 输出安全的 2 空格缩进 XML', () => {
    const formatted = formatXml('<a><b>hi</b><c x="1"/></a>')
    expect(formatted).toBe('<a>\n  <b>hi</b>\n  <c x="1"/>\n</a>')
  })
})

describe('IdP / SP Metadata 解析', () => {
  const signCert = derToBase64(buildSyntheticX509Der({ commonName: 'sign.example.test', signatureSeed: 0x01 }))
  const encCert = derToBase64(buildSyntheticX509Der({ commonName: 'enc.example.test', signatureSeed: 0x02 }))
  const unspecCert = derToBase64(buildSyntheticX509Der({ commonName: 'sp.example.test', signatureSeed: 0x03 }))

  const metadataXml = `<?xml version="1.0" encoding="UTF-8"?>
<EntitiesDescriptor xmlns="urn:oasis:names:tc:SAML:2.0:metadata" xmlns:ds="http://www.w3.org/2000/09/xmldsig#">
  <EntityDescriptor entityID="https://idp.example.test/meta" validUntil="2027-01-01T00:00:00Z">
    <IDPSSODescriptor WantAuthnRequestsSigned="true" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
      <KeyDescriptor use="signing"><ds:KeyInfo><ds:X509Data><ds:X509Certificate>${signCert}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></KeyDescriptor>
      <KeyDescriptor use="encryption"><ds:KeyInfo><ds:X509Data><ds:X509Certificate>${encCert}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></KeyDescriptor>
      <NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</NameIDFormat>
      <SingleLogoutService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="https://idp.example.test/slo"/>
      <SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect" Location="https://idp.example.test/sso"/>
      <SingleSignOnService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" Location="https://idp.example.test/sso"/>
    </IDPSSODescriptor>
  </EntityDescriptor>
  <EntityDescriptor entityID="https://sp.example.test/meta">
    <SPSSODescriptor AuthnRequestsSigned="true" WantAssertionsSigned="true" protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">
      <KeyDescriptor><ds:KeyInfo><ds:X509Data><ds:X509Certificate>${unspecCert}</ds:X509Certificate></ds:X509Data></ds:KeyInfo></KeyDescriptor>
      <AssertionConsumerService index="0" isDefault="true" Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" Location="https://sp.example.test/acs"/>
    </SPSSODescriptor>
  </EntityDescriptor>
</EntitiesDescriptor>`

  it('提取 EntitiesDescriptor 中全部 IdP / SP 端点、NameIDFormat 与分类证书', () => {
    const parsed = parseSamlDocument(metadataXml, FIXED_NOW)
    expect(parsed.kind).toBe('metadata')
    if (parsed.kind !== 'metadata') return

    expect(parsed.rootName).toBe('EntitiesDescriptor')
    expect(parsed.entities).toHaveLength(2)

    const idpEntity = parsed.entities[0]
    expect(idpEntity.entityID).toBe('https://idp.example.test/meta')
    expect(idpEntity.validUntilDiagnosis?.status).toBe('valid')
    expect(idpEntity.idp?.wantAuthnRequestsSigned).toBe(true)
    expect(idpEntity.idp?.ssoServices).toHaveLength(2)
    expect(idpEntity.idp?.ssoServices[0].bindingShort).toBe('HTTP-Redirect')
    expect(idpEntity.idp?.ssoServices[1].bindingShort).toBe('HTTP-POST')
    expect(idpEntity.idp?.sloServices).toHaveLength(1)
    expect(idpEntity.idp?.nameIdFormats).toEqual(['urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress'])
    expect(idpEntity.idp?.certificates.map((c) => c.use)).toEqual(['signing', 'encryption'])

    const spEntity = parsed.entities[1]
    expect(spEntity.sp?.authnRequestsSigned).toBe(true)
    expect(spEntity.sp?.wantAssertionsSigned).toBe(true)
    expect(spEntity.sp?.acsServices[0].isDefault).toBe(true)
    expect(spEntity.sp?.certificates[0].use).toBe('unspecified')
    expect(spEntity.sp?.certificates[0].role).toBe('SP')
  })
})

describe('X.509 ASN.1 DER 解析、指纹与双证书比对', () => {
  it('解析 RSA 2048 证书并与 node:crypto 指纹完全一致（DER / PEM / XML / 裸 Base64）', async () => {
    const der = buildSyntheticX509Der({
      commonName: 'demo-rsa.example.test',
      organization: 'Example Test Org',
      organizationalUnit: 'SSO',
      country: 'CN',
      serialHex: '00AABBCCDDEEFF11',
      notBefore: new Date('2026-01-01T00:00:00.000Z'),
      notAfter: new Date('2027-01-01T00:00:00.000Z'),
      keyType: 'rsa',
      rsaBits: 2048,
      signatureSeed: 0x55,
    })

    const expectedSha1 = toColonUpperHex(createHash('sha1').update(der).digest())
    const expectedSha256 = toColonUpperHex(createHash('sha256').update(der).digest())

    const info = await parseX509Der(der, FIXED_NOW)
    expect(info.version).toBe(3)
    expect(info.serialNumberCompact).toBe('AABBCCDDEEFF11')
    expect(info.subject.fields.CN).toEqual(['demo-rsa.example.test'])
    expect(info.subject.fields.O).toEqual(['Example Test Org'])
    expect(info.publicKey.algorithm).toBe('RSA')
    expect(info.publicKey.keySizeBits).toBe(2048)
    expect(info.signatureAlgorithm).toBe('sha256WithRSAEncryption')
    expect(info.selfSigned).toBe(true)
    expect(info.validity.status).toBe('valid')
    expect(info.fingerprints.sha1).toBe(expectedSha1)
    expect(info.fingerprints.sha256).toBe(expectedSha256)

    // 多种输入格式应归一到相同 DER 与指纹
    const fromPem = await parseX509Input(derToPem(der), FIXED_NOW)
    const fromB64 = await parseX509Input(derToBase64(der), FIXED_NOW)
    const fromXml = await parseX509Input(`<ds:X509Certificate>\n${derToBase64(der)}\n</ds:X509Certificate>`, FIXED_NOW)
    expect(fromPem.fingerprints.sha256).toBe(expectedSha256)
    expect(fromB64.fingerprints.sha256).toBe(expectedSha256)
    expect(fromXml.fingerprints.sha256).toBe(expectedSha256)
    expect(normalizeCertInputToDer(derToPem(der))).toEqual(der)
  })

  it('解析 EC P-256 证书（GeneralizedTime）及 expiring_soon / expired / not_yet_valid 状态', async () => {
    const ecDer = buildSyntheticX509Der({
      commonName: 'demo-ec.example.test',
      keyType: 'ec',
      curveOid: '1.2.840.10045.3.1.7',
      useGeneralizedTime: true,
      notBefore: new Date('2026-06-01T00:00:00.000Z'),
      notAfter: new Date('2026-06-25T00:00:00.000Z'),
      signatureSeed: 0x66,
    })

    const expiring = await parseX509Der(ecDer, FIXED_NOW)
    expect(expiring.publicKey.algorithm).toBe('EC')
    expect(expiring.publicKey.curve).toContain('P-256')
    expect(expiring.signatureAlgorithm).toBe('ecdsa-with-SHA256')
    expect(expiring.validity.status).toBe('expiring_soon')

    const notYet = await parseX509Der(ecDer, new Date('2026-05-01T00:00:00.000Z'))
    expect(notYet.validity.status).toBe('not_yet_valid')

    const expired = await parseX509Der(ecDer, new Date('2026-07-01T00:00:00.000Z'))
    expect(expired.validity.status).toBe('expired')
  })

  it('双证书对比准确识别完全一致与证书轮换差异', async () => {
    const certA = await parseX509Der(
      buildSyntheticX509Der({ commonName: 'idp.example.test', serialHex: '01', signatureSeed: 0x11 }),
      FIXED_NOW,
    )
    const certSame = await parseX509Der(
      buildSyntheticX509Der({ commonName: 'idp.example.test', serialHex: '01', signatureSeed: 0x11 }),
      FIXED_NOW,
    )
    const certRotated = await parseX509Der(
      buildSyntheticX509Der({ commonName: 'idp.example.test', serialHex: '02', signatureSeed: 0x99 }),
      FIXED_NOW,
    )

    expect(compareX509Certificates(certA, certSame).identical).toBe(true)
    const diff = compareX509Certificates(certA, certRotated)
    expect(diff.identical).toBe(false)
    expect(diff.summary).toContain('轮换')
    expect(diff.fields.find((f) => f.label.includes('SHA-256'))?.match).toBe(false)
    expect(diff.fields.find((f) => f.label.includes('Subject'))?.match).toBe(true)
  })
})

describe('脱敏 Markdown 排障摘要', () => {
  it('遮蔽 SignatureValue、完整证书正文与个人邮箱/标识，保留关键排障元数据', async () => {
    const der = buildSyntheticX509Der({ commonName: 'demo-idp.example.test', signatureSeed: 0x77 })
    const certB64 = derToBase64(der)
    const certInfo = await parseX509Der(der, FIXED_NOW)
    const xml = makeSyntheticResponse(certB64)
    const parsed = parseSamlDocument(xml, FIXED_NOW)

    const md = buildMaskedMarkdownSummary(parsed, {
      decoded: { formatLabel: 'Base64' },
      certSummaries: [
        {
          role: 'embedded',
          use: 'signing',
          subject: certInfo.subject.formatted,
          validityLabel: certInfo.validity.label,
          sha256: certInfo.fingerprints.sha256,
        },
      ],
      now: FIXED_NOW,
    })

    expect(md).toContain('https://idp.example.test/tenant')
    expect(md).toContain('https://sp.example.test/entity')
    expect(md).toContain('Success')
    expect(md).toContain(certInfo.fingerprints.sha256)
    expect(md).toContain('[REDACTED: SignatureValue]')
    expect(md).not.toContain('FAKE_SIGNATURE_VALUE_MUST_BE_REDACTED_XYZ987654321')
    expect(md).not.toContain(certB64.slice(0, 64))
    expect(md).not.toContain('testuser@example.test')
    expect(md).toContain('@example.test')
    expect(md).not.toContain('11111111-2222-3333-4444-555555555555')

    expect(maskSensitiveValue('alice.smith@example.test', 'email')).toBe('a***h@example.test')
  })
})
