import { useCallback, useRef } from 'react'
import { useSearchParams } from 'react-router-dom'

type ParamValue = number | string | boolean

/**
 * 把参数状态同步到 HashRouter 查询串（#/subject/stage/slug?a=3&b=4），支持分享与刷新保留。
 * 默认值不写入 URL；使用 replace 避免污染浏览器历史。
 */
export function useUrlState<T extends Record<string, ParamValue>>(
  defaults: T,
): [T, (patch: Partial<T>) => void, () => void] {
  const [searchParams, setSearchParams] = useSearchParams()
  const defaultsRef = useRef(defaults)
  defaultsRef.current = defaults

  const state = { ...defaults } as T
  for (const key of Object.keys(defaults) as (keyof T & string)[]) {
    const raw = searchParams.get(key)
    if (raw === null) continue
    const def = defaults[key]
    if (typeof def === 'number') {
      const n = Number(raw)
      if (Number.isFinite(n)) state[key] = n as T[keyof T & string]
    } else if (typeof def === 'boolean') {
      state[key] = (raw === '1' || raw === 'true') as T[keyof T & string]
    } else {
      state[key] = raw as T[keyof T & string]
    }
  }

  const update = useCallback(
    (patch: Partial<T>) => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev)
          const defs = defaultsRef.current
          for (const [key, value] of Object.entries(patch) as [keyof T & string, ParamValue | undefined][]) {
            if (value === undefined) continue
            if (value === defs[key]) next.delete(key)
            else if (typeof value === 'boolean') next.set(key, value ? '1' : '0')
            else next.set(key, String(value))
          }
          return next
        },
        { replace: true },
      )
    },
    [setSearchParams],
  )

  const reset = useCallback(() => {
    setSearchParams(new URLSearchParams(), { replace: true })
  }, [setSearchParams])

  return [state, update, reset]
}
