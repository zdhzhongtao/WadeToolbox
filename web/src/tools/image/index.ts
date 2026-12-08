import { el } from '../../core/dom'
import { copy, debounce, download, fmtBytes, toast } from '../../core/kit'
import { btn, foot, pane, toolbar } from '../../core/ui'
import { onFiles, readAsDataURL } from '../../core/files'

type OutFormat = 'image/jpeg' | 'image/png' | 'image/webp'

/** 能直接 drawImage 的图片源 */
type Pic = HTMLImageElement | ImageBitmap

/** 总像素上限：再大浏览器直接卡死，toBlob 也可能返回 null */
const MAX_PIXELS = 1.6e8

export default function render(root: HTMLElement, ctx: { src: string | null }) {
  let img: Pic | null = null
  let fileName = 'image'
  let blob: Blob | null = null
  let originalSize = 0
  let offFiles: (() => void) | null = null
  /** 编码序号：只有最后一次请求的回调才算数，慢的过期回调直接丢掉 */
  let encodeSeq = 0
  let doneSeq = 0
  /** 画布改过了但还没重新编码 */
  let dirty = false
  /** 点了下载但手上是旧 blob：编码完自动补一次下载 */
  let pendingDownload = false

  const msg = el('div', { class: 'msg' })
  const canvas = el('canvas', { style: { maxWidth: '100%', height: 'auto', display: 'block', margin: '0 auto' } })
  const fileInput = el('input', { type: 'file', accept: 'image/*', style: { display: 'none' } })
  const info = el('span', { class: 'hint', text: '还没选图片' })
  const gridInfo = el('span', { class: 'hint', text: '' })

  const widthInput = el('input', { class: 'inp w-md', type: 'number', min: '0', max: '8000', value: '0', placeholder: '0 = 原尺寸' })
  const formatSel = el('select', { class: 'inp w-md' })
  formatSel.append(
    el('option', { value: 'image/jpeg', text: 'JPEG' }),
    el('option', { value: 'image/webp', text: 'WebP' }),
    el('option', { value: 'image/png', text: 'PNG（无损）' }),
  )
  formatSel.value = 'image/jpeg'
  const quality = el('input', { type: 'range', min: '0.3', max: '1', step: '0.02', value: '0.82', style: { width: '130px' } })
  const qualityLabel = el('span', { class: 'hint mono', text: '82%' })
  const markInput = el('input', { class: 'inp w-md', placeholder: '水印文字（可空）' })
  const markOpacity = el('input', { type: 'range', min: '0.1', max: '1', step: '0.05', value: '0.55', style: { width: '100px' } })

  function fail(text: string): void {
    msg.className = 'msg err'
    msg.textContent = text
  }

  function clearMsg(): void {
    msg.className = 'msg'
    msg.textContent = ''
  }

  function syncQuality(): void {
    // PNG 是无损格式，浏览器直接忽略 quality 参数：禁用并标注，别让人以为调了有用
    const lossless = formatSel.value === 'image/png'
    quality.disabled = lossless
    qualityLabel.textContent = lossless ? '无损' : `${Math.round(Number(quality.value) * 100)}%`
  }

  /** 水印落点区域的平均亮度：浅色底用深色字，深色底用白字（原来固定白色，浅色照片上等于隐形） */
  function pickMarkColor(ctx2d: CanvasRenderingContext2D, x: number, y: number, w: number, h: number): string {
    const sx = Math.max(0, Math.min(canvas.width - 1, Math.round(x)))
    const sy = Math.max(0, Math.min(canvas.height - 1, Math.round(y)))
    const sw = Math.max(1, Math.min(canvas.width - sx, Math.round(w)))
    const sh = Math.max(1, Math.min(canvas.height - sy, Math.round(h)))
    try {
      const data = ctx2d.getImageData(sx, sy, sw, sh).data
      let sum = 0
      for (let i = 0; i < data.length; i += 4) {
        sum += 0.2126 * (data[i] as number) + 0.7152 * (data[i + 1] as number) + 0.0722 * (data[i + 2] as number)
      }
      return sum / (data.length / 4) > 140 ? '#101828' : '#ffffff'
    } catch {
      return '#ffffff'
    }
  }

  /** 只重绘画布（不编码），高频输入走这条 */
  function draw(): void {
    if (!img) return
    const notes: string[] = []
    const maxWidth = Number(widthInput.value) || 0
    const scale = maxWidth > 0 && maxWidth < img.width ? maxWidth / img.width : 1
    // 宽高至少 1：1200×1 的图配最大宽度 100 会算出 0 高，0 高画布 toBlob 只会给 null
    let outW = Math.max(1, Math.round(img.width * scale))
    let outH = Math.max(1, Math.round(img.height * scale))
    if (outW * outH > MAX_PIXELS) {
      const k = Math.sqrt(MAX_PIXELS / (outW * outH))
      outW = Math.max(1, Math.floor(outW * k))
      outH = Math.max(1, Math.floor(outH * k))
      notes.push(`图片太大，已缩到 ${outW}×${outH} 再处理（总像素上限 1.6 亿）`)
    }
    canvas.width = outW
    canvas.height = outH
    const ctx2d = canvas.getContext('2d')
    if (!ctx2d) return

    const format = formatSel.value as OutFormat
    if (format === 'image/jpeg') {
      ctx2d.fillStyle = '#ffffff'
      ctx2d.fillRect(0, 0, canvas.width, canvas.height)
    } else {
      ctx2d.clearRect(0, 0, canvas.width, canvas.height)
    }
    ctx2d.imageSmoothingQuality = 'high'
    ctx2d.drawImage(img, 0, 0, canvas.width, canvas.height)

    const text = markInput.value.trim()
    if (text) {
      const fontSize = Math.max(12, Math.round(canvas.width / 26))
      ctx2d.font = `600 ${fontSize}px -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif`
      const padding = fontSize
      const metrics = ctx2d.measureText(text)
      const markColor = pickMarkColor(ctx2d, padding, canvas.height - padding - fontSize, metrics.width, fontSize * 1.6)
      ctx2d.globalAlpha = Number(markOpacity.value)
      ctx2d.fillStyle = markColor
      // 反色的细阴影：不管落在什么底色上都能看清
      ctx2d.shadowColor = markColor === '#ffffff' ? 'rgba(0,0,0,.45)' : 'rgba(255,255,255,.65)'
      ctx2d.shadowBlur = 6
      ctx2d.textAlign = 'left'
      ctx2d.textBaseline = 'bottom'
      ctx2d.fillText(text, padding, canvas.height - padding)
      if (metrics.width > canvas.width * 0.9) notes.push('水印文字可能超出版面，缩短一点更安全')
      ctx2d.globalAlpha = 1
      ctx2d.shadowBlur = 0
    }

    if (notes.length) {
      msg.className = 'msg warn'
      msg.textContent = notes.join('；')
    }
  }

  /** 重绘 + 编码；回调里用序号把过期的结果丢掉 */
  function encode(): void {
    if (!img) return
    draw()
    const seq = ++encodeSeq
    dirty = false
    const format = formatSel.value as OutFormat
    canvas.toBlob((b) => {
      if (seq !== encodeSeq) return
      doneSeq = seq
      if (!b) {
        // 0 高 / 超大画布时浏览器给 null：不能留着上一次的 blob，否则下载到的还是旧图
        blob = null
        info.textContent = ''
        fail('这个尺寸编码失败了，把宽度调大一点或换个格式再试')
        return
      }
      blob = b
      const saved = originalSize ? ` · 原图 ${fmtBytes(originalSize)}（${b.size <= originalSize ? '省' : '大'} ${Math.abs(Math.round((1 - b.size / originalSize) * 100))}%）` : ''
      info.textContent = `${canvas.width}×${canvas.height} · ${fmtBytes(b.size)}${saved}`
      if (pendingDownload) {
        pendingDownload = false
        saveBlob()
      }
    }, format, Number(quality.value))
  }

  /** 编码之后才能下载（dirty 或还在编码中就先补一次） */
  function saveBlob(): void {
    if (!blob) return toast('先生成一次')
    const ext = formatSel.value === 'image/png' ? 'png' : formatSel.value === 'image/webp' ? 'webp' : 'jpg'
    download(`${fileName}-out.${ext}`, blob, formatSel.value)
  }

  /** 水印 / 滑杆输入防抖：4000×3000 的图每敲一个字符都重绘一次太贵 */
  const redrawSoon = debounce(() => {
    if (!img) return
    clearMsg()
    if (pendingDownload) {
      encode()
      return
    }
    // 画布要变了，正在跑的编码结果就此作废
    encodeSeq++
    dirty = true
    draw()
  }, 200)

  function setImage(next: Pic, size: number): void {
    const old = img
    img = next
    // ImageBitmap 不 close 会一直占着解码后的像素
    if (old && typeof (old as ImageBitmap).close === 'function') (old as ImageBitmap).close()
    originalSize = size
    clearMsg()
    info.textContent = `${next.width}×${next.height} · ${size ? fmtBytes(size) : '—'}`
    encode()
  }

  function loadImage(src: string, name: string): void {
    clearMsg()
    fileName = name.replace(/\.[^.]+$/, '') || 'image'
    const image = new Image()
    image.onload = () => setImage(image, originalSize)
    image.onerror = () => fail('这张图打不开，换一张试试')
    image.src = src
  }

  async function loadFile(file: File): Promise<void> {
    clearMsg()
    fileName = file.name.replace(/\.[^.]+$/, '') || 'image'
    originalSize = file.size
    // createImageBitmap 能按 EXIF 方向摆正（手机竖拍的照片不会横过来）
    if (typeof createImageBitmap === 'function') {
      try {
        const bmp = await createImageBitmap(file, { imageOrientation: 'from-image' })
        setImage(bmp, file.size)
        return
      } catch {
        /* 老 Safari 不认这个 option，走 <img> 兜底 */
      }
    }
    const url = await readAsDataURL(file)
    loadImage(url, file.name)
  }

  fileInput.addEventListener('change', () => {
    const file = fileInput.files?.[0]
    if (!file) return
    void loadFile(file)
  })

  offFiles = onFiles((detail) => {
    const image = detail.files.find((f) => f.type.startsWith('image/'))
    if (!image) return
    void loadFile(image)
  })

  canvas.addEventListener('click', (e) => {
    const ctx2d = canvas.getContext('2d', { willReadFrequently: true })
    if (!ctx2d) return
    const rect = canvas.getBoundingClientRect()
    const x = Math.round(((e.clientX - rect.left) / rect.width) * canvas.width)
    const y = Math.round(((e.clientY - rect.top) / rect.height) * canvas.height)
    const data = ctx2d.getImageData(x, y, 1, 1).data
    const hex = `#${[data[0], data[1], data[2]].map((n) => n.toString(16).padStart(2, '0')).join('')}`
    void copy(hex.toUpperCase(), `取到 ${hex.toUpperCase()}`)
  })

  quality.addEventListener('input', () => {
    if (!quality.disabled) qualityLabel.textContent = `${Math.round(Number(quality.value) * 100)}%`
  })
  formatSel.addEventListener('change', syncQuality)

  // input：只重绘（防抖）；change：才算编码。一个控件不再同时挂两份重活
  ;[widthInput, quality, markInput, markOpacity].forEach((control) => {
    control.addEventListener('input', () => {
      if (!img) return
      redrawSoon()
    })
  })
  ;[widthInput, formatSel, quality, markInput, markOpacity].forEach((control) => {
    control.addEventListener('change', () => {
      if (!img) return
      redrawSoon.cancel()
      clearMsg()
      encode()
    })
  })

  const bar = toolbar(
    btn('选图片', () => fileInput.click(), 'primary'),
    el('span', { class: 'hint', text: '最大宽度' }), widthInput,
    formatSel,
    el('span', { class: 'hint', text: '质量' }), quality, qualityLabel,
    el('span', { class: 'spacer' }),
    btn('下载', () => {
      if (!img) return toast('先选图片')
      // 画布改过 / 上一次编码还没回来：等这次编码完再下载，绝不下旧图
      if (blob && !dirty && doneSeq === encodeSeq) return saveBlob()
      pendingDownload = true
      redrawSoon.cancel()
      encode()
    }),
    btn('九宫格切图', () => {
      if (!img) return toast('先选图片')
      clearMsg()
      draw()
      // 先按短边居中裁成正方形再切：非方图直接切左上角会丢内容（1000×400 只覆盖左边 399px）
      const size = Math.floor(Math.min(canvas.width, canvas.height) / 3)
      if (size < 10) return toast('图太小了，切出来看不清')
      const ox = Math.floor((canvas.width - size * 3) / 2)
      const oy = Math.floor((canvas.height - size * 3) / 2)
      gridInfo.textContent = `居中裁出 ${size * 3}×${size * 3}，每块 ${size}×${size}`
      const ctx2d = canvas.getContext('2d')
      if (!ctx2d) return
      for (let r = 0; r < 3; r++) {
        for (let c = 0; c < 3; c++) {
          const tile = document.createElement('canvas')
          tile.width = size
          tile.height = size
          tile.getContext('2d')?.drawImage(canvas, ox + c * size, oy + r * size, size, size, 0, 0, size, size)
          tile.toBlob((b) => {
            if (b) download(`${fileName}-${r + 1}${c + 1}.png`, b, 'image/png')
          }, 'image/png')
        }
      }
    }, 'ghost'),
    gridInfo,
  )

  const previewPane = pane('预览', el('div', { class: 'canvas-box', style: { minHeight: '200px' } }, canvas), {
    foot: foot(info, el('span', { class: 'spacer' }), el('span', { class: 'hint', text: '点图片任意位置可取色' })),
  })

  const settings = el(
    'div',
    { class: 'card-box stack', style: { marginBottom: '12px' } },
    el('div', { class: 'row' },
      el('span', { class: 'hint', text: '水印' }), markInput,
      el('span', { class: 'hint', text: '不透明度' }), markOpacity,
    ),
    el('div', { class: 'hint', text: '压缩、缩放、格式转换都在浏览器里完成，图片不会离开这台机器。' }),
  )

  root.append(msg, bar, settings, previewPane, fileInput)
  syncQuality()

  // 接力进来的图片（data URL）走和拖拽 / 选文件同一条载入路径
  if (ctx.src && /^data:image\//i.test(ctx.src)) {
    originalSize = 0
    loadImage(ctx.src, '接力图片')
  }

  return () => {
    redrawSoon.cancel()
    offFiles?.()
    offFiles = null
  }
}
