/** 光合作用分步演示的纯函数模型 */

export const LIGHT_MIN = 0
export const LIGHT_MAX = 10
export const CO2_MIN = 0
export const CO2_MAX = 10
export const DEFAULT_LIGHT = 7
export const DEFAULT_CO2 = 6

export interface PhotoInput {
  /** 光照强度 0～10（相对值） */
  light: number
  /** 二氧化碳浓度 0～10（相对值） */
  co2: number
}

export interface PhotoPreset {
  id: string
  label: string
  light: number
  co2: number
}

export const PRESETS: PhotoPreset[] = [
  { id: 'sunny', label: '晴朗白天', light: 9, co2: 6 },
  { id: 'dim', label: '阴天弱光', light: 3, co2: 6 },
  { id: 'night', label: '夜晚无光', light: 0, co2: 6 },
  { id: 'high-co2', label: '大棚增施 CO₂', light: 8, co2: 10 },
]

export interface PhotoResult {
  lightFactor: number
  co2Factor: number
  /** 相对光合速率 0～1，受光照与 CO2 中较弱的一项限制 */
  rate: number
  /** 每小时产生氧气的相对量 */
  oxygen: number
  /** 每小时合成有机物的相对量（以葡萄糖计） */
  glucose: number
  /** 限制因素 */
  limiting: '光照' | '二氧化碳' | '光照与二氧化碳' | '无（达到最高）' | '停止'
  /** 净气体交换方向：吸收 CO₂ 释放 O₂ / 只进行呼吸作用 / 平衡 */
  gasExchange: string
}

export interface PhotoStep {
  id: string
  title: string
  description: string
  /** 本步是否真正发生 */
  active: boolean
  /** 本步涉及的物质/场所标签 */
  tags: string[]
}

function clamp01(v: number): number {
  return Math.min(1, Math.max(0, v))
}

export function snapLight(raw: number): number {
  if (!Number.isFinite(raw)) return DEFAULT_LIGHT
  return Math.round(Math.min(LIGHT_MAX, Math.max(LIGHT_MIN, raw)))
}

export function snapCo2(raw: number): number {
  if (!Number.isFinite(raw)) return DEFAULT_CO2
  return Math.round(Math.min(CO2_MAX, Math.max(CO2_MIN, raw)))
}

export function evaluatePhotosynthesis(input: PhotoInput): PhotoResult {
  const light = snapLight(input.light)
  const co2 = snapCo2(input.co2)
  const lightFactor = light / LIGHT_MAX
  const co2Factor = co2 / CO2_MAX
  if (light === 0) {
    return {
      lightFactor,
      co2Factor,
      rate: 0,
      oxygen: 0,
      glucose: 0,
      limiting: '停止',
      gasExchange: '无光时停止光合作用，只进行呼吸作用：吸收 O₂、释放 CO₂',
    }
  }
  const rate = clamp01(Math.min(lightFactor, co2Factor))
  let limiting: PhotoResult['limiting']
  if (rate >= 1) limiting = '无（达到最高）'
  else if (lightFactor < co2Factor) limiting = '光照'
  else if (co2Factor < lightFactor) limiting = '二氧化碳'
  else limiting = '光照与二氧化碳'
  return {
    lightFactor,
    co2Factor,
    rate,
    oxygen: Math.round(rate * 60) / 10,
    glucose: Math.round(rate * 10) / 10,
    limiting,
    gasExchange: rate === 0 ? '原料不足，几乎不进行光合作用' : '吸收 CO₂、释放 O₂（光合作用强于呼吸作用时）',
  }
}

export function buildSteps(input: PhotoInput): PhotoStep[] {
  const r = evaluatePhotosynthesis(input)
  const light = snapLight(input.light)
  const co2 = snapCo2(input.co2)
  const hasLight = light > 0
  return [
    {
      id: 'light',
      title: '① 叶绿体吸收光能',
      description: hasLight
        ? `光照强度 ${light}：叶肉细胞叶绿体中的色素（叶绿素等）吸收光能，光能转化为化学能。`
        : '光照强度 0：没有光能被吸收，叶绿体暂时无法启动光合作用。',
      active: hasLight,
      tags: ['叶绿体', '光能', '色素'],
    },
    {
      id: 'water',
      title: '② 根吸收水分并运输到叶',
      description: '根毛从土壤中吸收水分，经导管自下而上运输到叶肉细胞，作为光反应的原料。',
      active: true,
      tags: ['根', '导管', '水'],
    },
    {
      id: 'co2',
      title: '③ 二氧化碳经气孔进入叶片',
      description:
        co2 > 0
          ? `二氧化碳浓度 ${co2}：空气中的 CO₂ 通过叶片表皮的气孔扩散进入叶肉细胞。`
          : '二氧化碳浓度为 0：缺少暗反应原料，即使有光也无法合成有机物。',
      active: co2 > 0,
      tags: ['气孔', '二氧化碳'],
    },
    {
      id: 'light-reaction',
      title: '④ 光反应：水在光下分解',
      description: hasLight
        ? '在光能和叶绿体色素的作用下，水分解产生氧气（O₂），并生成供暗反应使用的能量物质。产生的氧气从气孔释放。'
        : '没有光照，水无法被光解，不能产生氧气。',
      active: hasLight,
      tags: ['光反应', '水分解', '氧气'],
    },
    {
      id: 'dark-reaction',
      title: '⑤ 暗反应：二氧化碳固定并合成有机物',
      description: hasLight && co2 > 0
        ? '二氧化碳被固定并与光反应提供的能量和还原剂结合，合成葡萄糖等有机物，储存在叶片中。'
        : '缺少光照或二氧化碳，暗反应无法进行，不能合成有机物。',
      active: hasLight && co2 > 0,
      tags: ['暗反应', '二氧化碳固定', '有机物'],
    },
    {
      id: 'summary',
      title: '⑥ 反应式与总结',
      description:
        r.rate > 0
          ? `综合速率 ${Math.round(r.rate * 100)}%：相对产氧 ${r.oxygen}、合成有机物 ${r.glucose}。限制因素：${r.limiting}。${r.gasExchange}。`
          : '当前条件下光合作用停止：植株只进行呼吸作用，吸收氧气、释放二氧化碳。',
      active: r.rate > 0,
      tags: ['反应式', '限制因素', '碳氧平衡'],
    },
  ]
}

export function formatRate(rate: number): string {
  return `${Math.round(rate * 100)}%`
}

export function equationText(): string {
  return '二氧化碳 + 水 →（光照、叶绿体）→ 有机物（储存能量） + 氧气'
}

export function parseParams(params: URLSearchParams): PhotoInput {
  const read = (key: string, def: number, snap: (n: number) => number): number => {
    const raw = params.get(key)
    if (raw === null || raw === '') return def
    const n = Number(raw)
    return Number.isFinite(n) ? snap(n) : def
  }
  return { light: read('light', DEFAULT_LIGHT, snapLight), co2: read('co2', DEFAULT_CO2, snapCo2) }
}
