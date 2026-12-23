import { useCallback, useEffect, useState } from 'react'

const FAVORITES_KEY = 'knowviz:favorites'
const CHANGE_EVENT = 'knowviz:favorites-change'

function readFavorites(): string[] {
  try {
    const raw = window.localStorage.getItem(FAVORITES_KEY)
    if (!raw) return []
    const parsed: unknown = JSON.parse(raw)
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : []
  } catch {
    return []
  }
}

function writeFavorites(ids: string[]): void {
  try {
    window.localStorage.setItem(FAVORITES_KEY, JSON.stringify(ids))
  } catch {
    /* 忽略 */
  }
}

export function useFavorites() {
  const [favorites, setFavorites] = useState<string[]>(readFavorites)

  useEffect(() => {
    const sync = () => setFavorites(readFavorites())
    window.addEventListener(CHANGE_EVENT, sync)
    window.addEventListener('storage', sync)
    return () => {
      window.removeEventListener(CHANGE_EVENT, sync)
      window.removeEventListener('storage', sync)
    }
  }, [])

  const toggle = useCallback((id: string) => {
    const current = readFavorites()
    const next = current.includes(id) ? current.filter((x) => x !== id) : [...current, id]
    writeFavorites(next)
    setFavorites(next)
    window.dispatchEvent(new Event(CHANGE_EVENT))
  }, [])

  return { favorites, toggle, isFavorite: (id: string) => favorites.includes(id) }
}
