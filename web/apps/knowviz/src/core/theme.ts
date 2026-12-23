import { useCallback, useEffect, useState } from 'react'

export type ThemeMode = 'light' | 'dark'

const THEME_KEY = 'knowviz:theme'
const PROJECTOR_KEY = 'knowviz:projector'

function readStored(key: string): string | null {
  try {
    return window.localStorage.getItem(key)
  } catch {
    return null
  }
}

function writeStored(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value)
  } catch {
    /* 隐私模式下忽略 */
  }
}

function initialTheme(): ThemeMode {
  const stored = readStored(THEME_KEY)
  if (stored === 'light' || stored === 'dark') return stored
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) {
    return 'dark'
  }
  return 'light'
}

export function applyThemeClass(theme: ThemeMode): void {
  document.documentElement.classList.toggle('dark', theme === 'dark')
  document.documentElement.style.colorScheme = theme
  const meta = document.querySelector('meta[name="theme-color"]')
  if (meta) {
    meta.setAttribute('content', theme === 'dark' ? '#0b1220' : '#f6f8fb')
  }
}

export function useTheme() {
  const [theme, setTheme] = useState<ThemeMode>(initialTheme)

  useEffect(() => {
    applyThemeClass(theme)
    writeStored(THEME_KEY, theme)
  }, [theme])

  const toggle = useCallback(() => setTheme((t) => (t === 'dark' ? 'light' : 'dark')), [])
  return { theme, setTheme, toggle }
}

export function useProjector() {
  const [projector, setProjector] = useState<boolean>(() => readStored(PROJECTOR_KEY) === '1')

  useEffect(() => {
    document.documentElement.classList.toggle('projector', projector)
    writeStored(PROJECTOR_KEY, projector ? '1' : '0')
  }, [projector])

  const toggle = useCallback(() => setProjector((p) => !p), [])
  return { projector, toggle }
}
