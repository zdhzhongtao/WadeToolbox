import { CATEGORIES, TOOLS, countBy, findTool } from './core/registry'
import type { ToolCtx, ToolEntry } from './core/types'
import { el } from './core/dom'
import { icon } from './core/icons'
import { copy, toast } from './core/kit'
import { btn } from './core/ui'
import { emitFiles, isTextFile, readAsText } from './core/files'
import { listSnippets, removeSnippet, renameSnippet, saveSnippet } from './core/store'
import { readSource, sendTo } from './core/transfer'
import { SHORTCUTS, openShortcuts } from './core/shortcuts'

const FAV_KEY = 'wtb.favs.v1'
const RECENT_KEY = 'wtb.recent.v1'

type Filter = 'all' | 'fav' | 'recent' | string

let filter: Filter = 'all'
let query = ''
let dispose: (() => void) | null = null
let loadToken = 0
/** 用户是在工具页里打的字：跳回首页后要把焦点还给他，否则第二个字符就丢了 */
let refocusSearch = false

let view: HTMLElement
let searchInput: HTMLInputElement
let gridHost: HTMLElement

/* ---------------- 本地存储 ---------------- */

let favsCache: string[] | null = null
let favsSetCache: Set<string> | null = null
let recentsCache: string[] | null = null
let gridRafId = 0

/** 预先拼好小写搜索串，避免每次按键重复 join + toLowerCase */
const SEARCH_INDEX = new Map<string, string>(
  TOOLS.map((t) => [t.id, `${t.name} ${t.desc} ${t.keywords.join(' ')}`.toLowerCase()]),
)

function readIds(key: string): string[] {
  try {
    const raw = localStorage.getItem(key)
    const arr = raw ? JSON.parse(raw) : []
    return Array.isArray(arr) ? arr.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

function getFavs(): string[] {
  if (!favsCache) {
    favsCache = readIds(FAV_KEY)
    favsSetCache = new Set(favsCache)
  }
  return favsCache
}

function getFavsSet(): Set<string> {
  if (!favsSetCache) getFavs()
  return favsSetCache as Set<string>
}

function getRecents(): string[] {
  if (!recentsCache) recentsCache = readIds(RECENT_KEY)
  return recentsCache
}

function invalidateIdCaches(): void {
  favsCache = null
  favsSetCache = null
  recentsCache = null
}

function writeIds(key: string, ids: string[]): void {
  try {
    localStorage.setItem(key, JSON.stringify(ids))
  } catch {
    /* 隐私模式 / 存储被禁用时静默忽略，不影响功能 */
  }
}

function toggleFav(id: string): void {
  const favs = getFavs()
  const favSet = getFavsSet()
  const wasFav = favSet.has(id)
  let fallbackId: string | null = null
  if (filter === 'fav' && wasFav) {
    const currentIds = filtered().map((t) => t.id)
    const idx = currentIds.indexOf(id)
    if (idx >= 0) fallbackId = currentIds[idx + 1] ?? currentIds[idx - 1] ?? null
  }
  const next = wasFav ? favs.filter((x) => x !== id) : [id, ...favs]
  favsCache = next
  favsSetCache = new Set(next)
  writeIds(FAV_KEY, next)
  renderGrid()
  syncSideCounts()
  if (!gridHost) return
  const sameBtn = gridHost.querySelector<HTMLElement>(`.card-fav[data-fav-id="${CSS.escape(id)}"]`)
  if (sameBtn) {
    sameBtn.focus()
  } else if (fallbackId) {
    gridHost.querySelector<HTMLElement>(`.card-fav[data-fav-id="${CSS.escape(fallbackId)}"]`)?.focus()
  } else {
    const empty = gridHost.querySelector<HTMLElement>('.empty')
    if (empty) {
      empty.setAttribute('tabindex', '-1')
      empty.focus()
    }
  }
}

function pushRecent(id: string): void {
  const next = [id, ...getRecents().filter((x) => x !== id)].slice(0, 8)
  recentsCache = next
  writeIds(RECENT_KEY, next)
}

function cancelScheduledGridRender(): void {
  if (gridRafId) {
    window.cancelAnimationFrame(gridRafId)
    gridRafId = 0
  }
}

function scheduleGridRender(): void {
  if (gridRafId) return
  gridRafId = window.requestAnimationFrame(() => {
    gridRafId = 0
    renderGrid()
  })
}

/* ---------------- 卡片 ---------------- */

function makeCard(tool: ToolEntry, favs: Set<string>): HTMLElement {
  const on = favs.has(tool.id)

  const favBtn = el('button', {
    class: `card-fav${on ? ' on' : ''}`,
    type: 'button',
    dataset: { favId: tool.id },
    title: on ? '取消收藏' : '收藏',
    'aria-label': `收藏 ${tool.name}`,
    'aria-pressed': on ? 'true' : 'false',
    text: on ? '★' : '☆',
    onclick: () => toggleFav(tool.id),
  })

  // 链接与收藏按钮是并列的兄弟节点：既不能用 <a> 套 <button>，也不能把按钮塞进
  // role=link 容器（键盘 Enter/Space 会冒泡到卡片上，把「收藏」误触成「进入工具」）
  return el(
    'div',
    { class: 'card', title: tool.desc },
    el(
      'a',
      { class: 'card-link', href: `#/t/${tool.id}` },
      el('span', { class: 'card-ico' }, icon(tool.icon)),
      el(
        'div',
        { class: 'card-main' },
        el('div', { class: 'card-name', text: tool.name }),
        el('div', { class: 'card-desc', text: tool.desc }),
      ),
    ),
    favBtn,
  )
}

/* ---------------- 过滤 ---------------- */

function filtered(): ToolEntry[] {
  let list = TOOLS

  if (filter === 'fav') {
    const favSet = getFavsSet()
    list = list.filter((t) => favSet.has(t.id))
  } else if (filter === 'recent') {
    list = getRecents().map((id) => findTool(id)).filter((t): t is ToolEntry => Boolean(t))
  } else if (filter !== 'all') {
    list = list.filter((t) => t.category === filter)
  }

  if (query) {
    const q = query.toLowerCase()
    list = list.filter((t) => (SEARCH_INDEX.get(t.id) ?? '').includes(q))
  }
  return list
}

/* ---------------- 网格 ---------------- */

function renderGrid(): void {
  cancelScheduledGridRender()
  if (!gridHost) return
  gridHost.innerHTML = ''
  const items = filtered()

  if (!items.length) {
    const hint =
      filter === 'fav'
        ? '还没有收藏。点卡片右上角的 ☆ 收藏常用工具。'
        : filter === 'recent'
          ? '还没有使用记录。打开任意工具后会出现在这里。'
          : '没有匹配的工具，换个关键词试试。'
    gridHost.append(el('div', { class: 'empty', text: hint }))
    return
  }

  const favSet = getFavsSet()
  const g = el('div', { class: 'grid' })
  const frag = document.createDocumentFragment()
  for (const t of items) frag.append(makeCard(t, favSet))
  g.append(frag)
  gridHost.append(g)
}

/* ---------------- 侧边栏 ---------------- */

function setSideCount(sideId: string, count: number): void {
  const item = view.querySelector<HTMLElement>(`.side-item[data-side-id="${sideId}"]`)
  if (!item) return
  const badge = item.querySelector<HTMLElement>('.count')
  if (count > 0) {
    if (badge) badge.textContent = String(count)
    else item.append(el('span', { class: 'count', text: String(count) }))
  } else {
    badge?.remove()
  }
}

function syncSideCounts(): void {
  setSideCount('fav', getFavs().length)
  setSideCount('recent', getRecents().length)
}

function buildSide(): HTMLElement {
  const side = el('aside', { class: 'side', 'aria-label': '工具分类与筛选' })
  const recents = getRecents()
  const favs = getFavs()
  const snippets = listSnippets()

  const addItem = (id: Filter, label: string, icoKey: string, count: number) => {
    const btn = el(
      'button',
      {
        class: `side-item${filter === id ? ' active' : ''}`,
        type: 'button',
        'aria-pressed': filter === id ? 'true' : 'false',
        dataset: { sideId: id },
        onclick: () => {
          filter = id
          renderHome()
          // 侧栏是整块重建的：把焦点还给新的同项按钮，键盘用户不用每次从顶部重新 Tab
          view.querySelector<HTMLElement>(`.side-item[data-side-id="${id}"]`)?.focus()
        },
      },
      el('span', { class: 'side-ico' }, icon(icoKey)),
      el('span', { text: label }),
      count > 0 ? el('span', { class: 'count', text: String(count) }) : null,
    )
    side.append(btn)
  }

  side.append(el('div', { class: 'side-label', text: '快速' }))
  addItem('all', '全部工具', 'grid', TOOLS.length)
  addItem('fav', '我的收藏', 'star', favs.length)
  addItem('recent', '最近使用', 'history', recents.length)
  side.append(
    el(
      'a',
      {
        class: 'side-item',
        href: '#/snippets',
      },
      el('span', { class: 'side-ico' }, icon('file')),
      el('span', { text: '片段库' }),
      snippets.length ? el('span', { class: 'count', text: String(snippets.length) }) : null,
    ),
  )

  side.append(el('div', { class: 'side-label', text: '分类' }))
  for (const c of CATEGORIES) addItem(c.id, c.label, c.icon, countBy(c.id))

  return side
}

/* ---------------- 首页 ---------------- */

function renderHome(): void {
  cleanup()
  loadToken++
  view.innerHTML = ''
  document.title = 'WadeToolbox · 前端开发者工具箱'
  searchInput.value = query
  if (refocusSearch) {
    refocusSearch = false
    searchInput.focus()
    const end = searchInput.value.length
    searchInput.setSelectionRange(end, end)
  } else {
    searchInput.blur()
  }

  gridHost = el('div', { class: 'content' })
  view.append(el('div', { class: 'home' }, buildSide(), gridHost))
  renderGrid()
}

/* ---------------- 片段库 ---------------- */

function renderSnippets(): void {
  cleanup()
  loadToken++
  view.innerHTML = ''
  document.title = '片段库 · WadeToolbox'

  const nameInput = el('input', { class: 'inp w-md', placeholder: '片段名称（比如「生产 JWT 公钥」）' })
  const textInput = el('textarea', {
    class: 'ta',
    spellcheck: false,
    placeholder: '粘贴要长期留存的 JSON / 正则 / Token / 命令…存在本机浏览器里，不上传。',
    style: { minHeight: '110px' },
  })

  const listHost = el('div', { class: 'stack', style: { marginTop: '18px' } })

  function renderList(): void {
    listHost.innerHTML = ''
    const items = listSnippets()
    if (!items.length) {
      listHost.append(el('div', { class: 'empty', text: '还没有片段。上面粘点东西，保存下来就会出现在这里。' }))
      return
    }
    for (const s of items) {
      const select = el('select', { class: 'inp w-md' })
      select.append(el('option', { value: '', text: '打开到…' }))
      for (const t of TOOLS) select.append(el('option', { value: t.id, text: t.name }))
      select.addEventListener('change', () => {
        if (select.value) sendTo(select.value, s.text)
      })

      const card = el(
        'div',
        { class: 'card-box' },
        el(
          'div',
          { class: 'row' },
          el('strong', { text: s.name }),
          el('span', { class: 'hint', text: new Date(s.at).toLocaleString('zh-CN') }),
          el('span', { class: 'spacer' }),
          btn('复制', () => copy(s.text)),
          select,
          btn(
            '重命名',
            () => {
              const next = window.prompt('新名字', s.name)
              if (next) {
                renameSnippet(s.id, next)
                renderList()
              }
            },
            'ghost',
          ),
          btn(
            '删除',
            () => {
              if (!window.confirm(`删除片段「${s.name}」？`)) return
              removeSnippet(s.id)
              renderList()
            },
            'ghost',
          ),
        ),
        el('pre', { class: 'plain', style: { marginTop: '8px', color: 'var(--text-dim)' }, text: s.text.slice(0, 320) + (s.text.length > 320 ? '…' : '') }),
      )
      listHost.append(card)
    }
  }

  view.append(
    el(
      'div',
      { class: 'tool-wrap' },
      el('a', { class: 'back', href: '#/' }, '← 全部工具'),
      el('h1', { class: 'tool-title', text: '片段库' }),
      el('p', { class: 'tool-desc', text: '常用的长文本存在本机浏览器，随时复制或一键发到任意工具。' }),
      el(
        'div',
        { class: 'card-box stack' },
        el('div', { class: 'row' }, nameInput),
        textInput,
        el(
          'div',
          { class: 'row' },
          btn(
            '保存片段',
            () => {
              if (!textInput.value.trim()) return toast('内容是空的')
              saveSnippet(nameInput.value, textInput.value)
              nameInput.value = ''
              textInput.value = ''
              renderList()
              toast('已保存到本机')
            },
            'primary',
          ),
          el('span', { class: 'hint', text: '只存在这台浏览器的 localStorage，换设备不同步。' }),
        ),
      ),
      listHost,
    ),
  )
  renderList()
  textInput.focus()
}

/* ---------------- 工具页 ---------------- */

function cleanup(): void {
  cancelScheduledGridRender()
  if (dispose) {
    try {
      dispose()
    } catch {
      /* 清理失败不影响后续 */
    }
    dispose = null
  }
}

async function openTool(id: string, src: string | null, params = new URLSearchParams()): Promise<void> {
  const tool = findTool(id)
  if (!tool) {
    location.hash = '#/'
    return
  }

  cleanup()
  const token = ++loadToken
  query = ''
  view.innerHTML = ''
  searchInput.value = ''

  const body = el('div', { class: 'tool-body' })
  const heading = el('h1', { class: 'tool-title', tabindex: -1, text: tool.name })
  view.append(
    el(
      'div',
      { class: 'tool-wrap' },
      el('a', { class: 'back', href: '#/' }, '← 全部工具'),
      el(
        'div',
        { class: 'tool-head' },
        heading,
        el('p', { class: 'tool-desc', text: tool.desc }),
      ),
      body,
    ),
  )
  body.append(el('div', { class: 'loading', text: '加载中…' }))
  document.title = `${tool.name} · WadeToolbox`

  const ctx: ToolCtx = { src, files: [], params }

  try {
    const mod = await tool.load()
    if (token !== loadToken) return
    body.innerHTML = ''
    const d = mod.default(body, ctx)
    if (typeof d === 'function') dispose = d
    // 只有真的接得住输入的工具才说「已填入」，不然就是在骗人
    if (src && tool.accepts?.length) toast('已填入传入的内容')
    // 加载成功才记「最近使用」，加载失败的工具不该赖在列表里
    pushRecent(id)
  } catch (err) {
    if (token !== loadToken) return
    body.innerHTML = ''
    body.append(el('div', { class: 'msg err', text: `工具加载失败：${String(err)}` }))
  }
  // 路由切换后把焦点交给标题：读屏能读到页面变了，键盘也不会停在已被删掉的节点上
  heading.focus({ preventScroll: true })
  window.scrollTo({ top: 0, behavior: 'auto' })
}

/* ---------------- 路由 ---------------- */

function onRoute(): void {
  const raw = location.hash.replace(/^#\/?/, '')
  const qIndex = raw.indexOf('?')
  const path = qIndex >= 0 ? raw.slice(0, qIndex) : raw
  const search = qIndex >= 0 ? raw.slice(qIndex + 1) : ''

  if (path === 'snippets') {
    renderSnippets()
    return
  }
  if (path.startsWith('t/')) {
    const params = new URLSearchParams(search)
    let id = path.slice(2)
    try {
      id = decodeURIComponent(id)
    } catch {
      // 畸形 % 转义：按原样用，别让整个路由挂掉
    }
    // readSource 统一处理 ?src= 与 ?pending=（transfer 里那份是唯一的实现）
    void openTool(id, readSource(), params)
    return
  }
  renderHome()
}

/* ---------------- 搜索 ---------------- */

function onSearchInput(e: Event): void {
  query = (e.target as HTMLInputElement).value
  if (!document.querySelector('.home')) {
    // 在工具页里打字：先回首页，并把焦点还给搜索框（否则只吃进第一个字符）
    refocusSearch = true
    location.hash = '#/'
    return
  }
  scheduleGridRender()
}

/* ---------------- 全局拖拽 ---------------- */

function setupDrop(): void {
  let overlay: HTMLElement | null = null
  let depth = 0

  const hasFiles = (e: DragEvent): boolean => Boolean(e.dataTransfer?.types.includes('Files'))

  const show = () => {
    if (overlay) return
    overlay = el('div', { class: 'drop-overlay' }, el('div', { class: 'drop-card' }, '松手就丢给当前工具'))
    document.body.appendChild(overlay)
  }
  const hide = () => {
    overlay?.remove()
    overlay = null
    depth = 0
  }

  window.addEventListener('dragenter', (e) => {
    if (!hasFiles(e)) return
    depth++
    show()
  })
  window.addEventListener('dragover', (e) => {
    if (!hasFiles(e)) return
    e.preventDefault()
  })
  window.addEventListener('dragleave', (e) => {
    // 拖别的东西（选中的文字、链接）不进这里，否则 depth 会被减成负数
    if (!hasFiles(e)) return
    depth = Math.max(0, depth - 1)
    if (depth === 0) hide()
  })
  window.addEventListener('drop', (e) => {
    if (!e.dataTransfer?.files?.length) return
    e.preventDefault()
    hide()
    void handleDrop(Array.from(e.dataTransfer.files))
  })
}

async function handleDrop(files: File[]): Promise<void> {
  const first = files.find(isTextFile)
  let text: string | undefined
  if (first && first.size < 8 * 1024 * 1024) {
    try {
      text = await readAsText(first)
    } catch {
      text = undefined
    }
  }
  const handled = emitFiles({ files, text, textName: first?.name })
  if (handled) return

  const body = document.querySelector('.tool-body')
  if (text !== undefined && body) {
    const ta = body.querySelector('textarea')
    if (ta) {
      ta.value = text
      ta.dispatchEvent(new Event('input', { bubbles: true }))
      toast(`已填入 ${first?.name ?? '文件内容'}`)
      return
    }
  }
  toast(files.length > 1 ? '这个工具一次只吃一个文件' : '当前工具不支持这种文件')
}

/* ---------------- 启动 ---------------- */

export function renderApp(root: HTMLElement): void {
  const brand = el(
    'a',
    {
      class: 'brand',
      href: '#/',
      onclick: (e: Event) => {
        if (document.querySelector('.home') && (filter !== 'all' || query !== '')) {
          e.preventDefault()
          filter = 'all'
          query = ''
          searchInput.value = ''
          renderHome()
        }
      },
    },
    el('span', { class: 'logo', text: 'W' }),
    el('span', { class: 'brand-text' }, 'WadeToolbox', el('em', null, '前端工具箱')),
  )

  searchInput = el('input', {
    type: 'search',
    'aria-label': '搜索工具',
    placeholder: '搜索工具…（Ctrl / ⌘ + K）',
    autocomplete: 'off',
    spellcheck: false,
    oninput: onSearchInput,
    onkeydown: (e: Event) => {
      const ev = e as KeyboardEvent
      if (ev.key === 'Escape') {
        searchInput.value = ''
        query = ''
        searchInput.blur()
        if (document.querySelector('.home')) renderGrid()
        else location.hash = '#/'
      }
    },
  })

  const bar = el(
    'header',
    { class: 'topbar' },
    brand,
    el('div', { class: 'search', role: 'search' }, searchInput),
    el(
      'div',
      { class: 'top-actions' },
      el('div', { class: 'topmeta', text: `${TOOLS.length} 个工具 · 全部本地运行 · 不上传数据` }),
      el('button', {
        class: 'btn ghost kb-btn',
        type: 'button',
        title: `快捷键（${SHORTCUTS.length} 条）`,
        'aria-label': '快捷键',
        text: '?',
        onclick: () => openShortcuts(),
      }),
    ),
  )

  view = el('main', { class: 'view' })
  root.append(bar, view)

  window.addEventListener('hashchange', onRoute)
  window.addEventListener('storage', (e) => {
    if (e.key === FAV_KEY || e.key === RECENT_KEY || e.key === null) {
      invalidateIdCaches()
      if (document.querySelector('.home')) {
        syncSideCounts()
        renderGrid()
      }
    }
  })
  window.addEventListener('keydown', (e) => {
    const target = e.target as HTMLElement | null
    const typing = target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName)
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault()
      searchInput.focus()
      searchInput.select()
      return
    }
    if (!typing && (e.key === '?' || (e.shiftKey && e.key === '/'))) {
      e.preventDefault()
      openShortcuts()
    }
  })

  setupDrop()
  onRoute()
}
