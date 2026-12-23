import { createContext, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useProjector, useTheme } from './theme'
import type { ThemeMode } from './theme'

export interface Crumb {
  label: string
  to?: string
}

interface UiContextValue {
  theme: ThemeMode
  toggleTheme: () => void
  projector: boolean
  toggleProjector: () => void
  crumbs: Crumb[]
  setCrumbs: (crumbs: Crumb[]) => void
}

const UiContext = createContext<UiContextValue | null>(null)

export function UiProvider({ children }: { children: ReactNode }) {
  const { theme, toggle: toggleTheme } = useTheme()
  const { projector, toggle: toggleProjector } = useProjector()
  const [crumbs, setCrumbsState] = useState<Crumb[]>([])

  const setCrumbs = useCallback((next: Crumb[]) => setCrumbsState(next), [])

  const value = useMemo<UiContextValue>(
    () => ({ theme, toggleTheme, projector, toggleProjector, crumbs, setCrumbs }),
    [theme, toggleTheme, projector, toggleProjector, crumbs, setCrumbs],
  )

  return <UiContext.Provider value={value}>{children}</UiContext.Provider>
}

export function useUi(): UiContextValue {
  const ctx = useContext(UiContext)
  if (!ctx) throw new Error('useUi 必须在 UiProvider 内使用')
  return ctx
}
