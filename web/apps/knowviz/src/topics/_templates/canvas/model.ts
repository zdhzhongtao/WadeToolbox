/** 模板模型的纯函数（无 DOM / React 依赖，便于 Vitest 单测） */

export interface TemplateParams {
  value: number
}

export function snapValue(raw: number, min = 0, max = 10, step = 0.5): number {
  if (!Number.isFinite(raw)) return min
  const clamped = Math.min(max, Math.max(min, raw))
  return Math.round(clamped / step) * step
}

export function templateResult(params: TemplateParams): { doubled: number; squared: number } {
  return { doubled: params.value * 2, squared: params.value * params.value }
}
