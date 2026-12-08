/* 离线缓存：页面走网络优先（避免发版后引用旧 chunk），静态资源走缓存优先
 *
 * 两个必须注意的点：
 *   1. CACHE 名字里带构建 ID（`__BUILD_ID__` 由 vite.config.ts 在打包时替换）。
 *      名字不变的话 activate 里的清理永远不会命中，旧 chunk 会一直堆在同一个缓存里。
 *   2. 缓存条目有上限，超了从最早的开始删，免得 localStorage 旁边的 Cache Storage 无限长。
 */
const BUILD_ID = '__BUILD_ID__'
const CACHE = `wtb-${BUILD_ID}`
const MAX_ENTRIES = 160

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      // 预缓存清单由构建生成；开发环境没有这个文件，忽略即可
      try {
        importScripts('./precache-manifest.js')
      } catch {
        /* noop */
      }
      const list = Array.isArray(self.__PRECACHE__) ? self.__PRECACHE__ : []
      if (list.length) {
        const cache = await caches.open(CACHE)
        // 逐个加：其中任何一个 404 都不该让整次安装失败
        await Promise.all(
          list.map((url) => cache.add(new Request(url, { cache: 'reload' })).catch(() => {})),
        )
      }
      await self.skipWaiting()
    })(),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      const keys = await caches.keys()
      await Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k)))
      await self.clients.claim()
    })(),
  )
})

/** 缓存条目超过上限时，删掉最早进来的那批 */
async function trim(cache) {
  try {
    const keys = await cache.keys()
    if (keys.length <= MAX_ENTRIES) return
    for (const req of keys.slice(0, keys.length - MAX_ENTRIES)) await cache.delete(req)
  } catch {
    /* noop */
  }
}

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)
  if (url.origin !== self.location.origin) return

  const isPage = req.mode === 'navigate' || (req.headers.get('accept') || '').includes('text/html')

  if (isPage) {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone()
          caches.open(CACHE).then((c) => c.put(req, copy)).catch(() => {})
          return res
        })
        .catch(() => caches.match(req).then((hit) => hit || caches.match('./index.html'))),
    )
    return
  }

  event.respondWith(
    caches.match(req).then((hit) => {
      if (hit) return hit
      return fetch(req).then((res) => {
        // 只缓存成功的同源响应，别把 404 / opaque 塞进去
        if (res.ok && res.type === 'basic') {
          const copy = res.clone()
          caches
            .open(CACHE)
            .then(async (c) => {
              await c.put(req, copy)
              await trim(c)
            })
            .catch(() => {})
        }
        return res
      })
    }),
  )
})
