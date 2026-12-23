/* __SW_PREFIX__ 独立离线缓存（scope 为当前 App 目录 ./）：
 *   - CACHE 名字含应用前缀与构建 ID（由 vite.config.ts 构建时替换）
 *   - activate 仅清理同前缀旧缓存，不误删同源其他 App 缓存
 *   - embeds/**（PhET 单文件仿真）走缓存优先，离线未命中返回 503 提示（不回退 SPA 外壳）
 *   - HTML 页面走网络优先；其余同源静态资源走缓存优先并限制条目上限
 */
const BUILD_ID = '__BUILD_ID__'
const PREFIX = '__SW_PREFIX__'
const CACHE = `${PREFIX}${BUILD_ID}`
const MAX_ENTRIES = 220

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      try {
        importScripts('./precache-manifest.js')
      } catch {
        /* 开发环境无预缓存清单 */
      }
      const list = Array.isArray(self.__PRECACHE__) ? self.__PRECACHE__ : []
      if (list.length) {
        const cache = await caches.open(CACHE)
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
      await Promise.all(
        keys.filter((k) => k.startsWith(PREFIX) && k !== CACHE).map((k) => caches.delete(k)),
      )
      await self.clients.claim()
    })(),
  )
})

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

  if (url.pathname.includes('/embeds/')) {
    event.respondWith(
      caches.match(req).then((hit) => {
        if (hit) return hit
        return fetch(req)
          .then((res) => {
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
          .catch(
            () =>
              new Response(
                '<!doctype html><meta charset="utf-8"><title>离线</title><p>该仿真尚未缓存，请联网后打开一次。</p>',
                {
                  status: 503,
                  headers: { 'content-type': 'text/html; charset=utf-8' },
                },
              ),
          )
      }),
    )
    return
  }

  const isPage =
    req.mode === 'navigate' || (req.headers.get('accept') || '').includes('text/html')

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
