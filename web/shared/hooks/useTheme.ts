import { useCallback, useEffect, useState } from 'react'

export type ThemeMode = 'light' | 'dark'

interface UseThemeOptions {
  storageKey?: string
  lightThemeColor?: string
  darkThemeColor?: string
}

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

function resolveInitialTheme(storageKey: string): ThemeMode {
  const stored = readStored(storageKey)
  if (stored === 'light' || stored === 'dark') return stored
  if (typeof window !== 'undefined' && window.matchMedia?.('(prefers-color-scheme: dark)').matches) {
    return 'dark'
  }
  return 'light'
}

export function useTheme(options: UseThemeOptions = {}) {
  const {
    storageKey = 'wtb:theme',
    lightThemeColor = '#f6f8fb',
    darkThemeColor = '#0b1220',
  } = options

  const [theme, setTheme] = useState<ThemeMode>(() => resolveInitialTheme(storageKey))

  useEffect(() => {
    const isDark = theme === 'dark'
    document.documentElement.classList.toggle('dark', isDark)
    document.documentElement.style.colorScheme = theme
    const meta = document.querySelector('meta[name="theme-color"]')
    if (meta) meta.setAttribute('content', isDark ? darkThemeColor : lightThemeColor)
    writeStored(storageKey, theme)
  }, [theme, storageKey, lightThemeColor, darkThemeColor])

  const toggle = useCallback(() => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'))
  }, [])

  return {
    theme,
    dark: theme === 'dark',
    setTheme,
    toggle,
  }
}
