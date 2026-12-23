import { describe, expect, it } from 'vitest'
import {
  CO2_MAX,
  DEFAULT_CO2,
  DEFAULT_LIGHT,
  LIGHT_MAX,
  PRESETS,
  buildSteps,
  equationText,
  evaluatePhotosynthesis,
  formatRate,
  parseParams,
  snapCo2,
  snapLight,
} from './model'

describe('光合作用模型', () => {
  it('无光时停止光合作用，只进行呼吸作用', () => {
    const r = evaluatePhotosynthesis({ light: 0, co2: 6 })
    expect(r.rate).toBe(0)
    expect(r.oxygen).toBe(0)
    expect(r.glucose).toBe(0)
    expect(r.limiting).toBe('停止')
    expect(r.gasExchange).toContain('呼吸作用')
  })

  it('光合速率受光照与 CO₂ 中较弱的一方限制', () => {
    const lightLimited = evaluatePhotosynthesis({ light: 3, co2: 9 })
    expect(lightLimited.limiting).toBe('光照')
    expect(lightLimited.rate).toBeCloseTo(0.3, 10)

    const co2Limited = evaluatePhotosynthesis({ light: 9, co2: 2 })
    expect(co2Limited.limiting).toBe('二氧化碳')
    expect(co2Limited.rate).toBeCloseTo(0.2, 10)

    const saturated = evaluatePhotosynthesis({ light: 10, co2: 10 })
    expect(saturated.rate).toBe(1)
    expect(saturated.limiting).toContain('最高')
  })

  it('产氧量与合成有机物的相对量与速率一致', () => {
    const r = evaluatePhotosynthesis({ light: 5, co2: 5 })
    expect(r.rate).toBeCloseTo(0.5, 10)
    expect(r.oxygen).toBeCloseTo(3, 10)
    expect(r.glucose).toBeCloseTo(0.5, 10)
  })

  it('分步演示共 6 步，步骤随光照与 CO₂ 变化激活状态', () => {
    const sunny = buildSteps({ light: 8, co2: 8 })
    expect(sunny).toHaveLength(6)
    expect(sunny.every((s) => s.active)).toBe(true)

    const night = buildSteps({ light: 0, co2: 8 })
    expect(night[0].active).toBe(false)
    expect(night[3].active).toBe(false)
    expect(night[4].active).toBe(false)
    expect(night[1].active).toBe(true)
  })

  it('缺少 CO₂ 时暗反应不进行', () => {
    const steps = buildSteps({ light: 8, co2: 0 })
    expect(steps[2].active).toBe(false)
    expect(steps[3].active).toBe(true)
    expect(steps[4].active).toBe(false)
  })

  it('预设与数值夹紧', () => {
    expect(snapLight(-3)).toBe(0)
    expect(snapLight(99)).toBe(LIGHT_MAX)
    expect(snapCo2(99)).toBe(CO2_MAX)
    expect(snapCo2(Number.NaN)).toBe(DEFAULT_CO2)
    expect(snapLight(Number.NaN)).toBe(DEFAULT_LIGHT)
    for (const p of PRESETS) {
      expect(snapLight(p.light)).toBe(p.light)
      expect(snapCo2(p.co2)).toBe(p.co2)
    }
  })

  it('格式化与 URL 参数解析', () => {
    expect(formatRate(0.5)).toBe('50%')
    expect(equationText()).toContain('叶绿体')
    expect(parseParams(new URLSearchParams('light=4&co2=8'))).toEqual({ light: 4, co2: 8 })
    expect(parseParams(new URLSearchParams('light=99&co2=-1'))).toEqual({ light: LIGHT_MAX, co2: 0 })
    expect(parseParams(new URLSearchParams(''))).toEqual({ light: DEFAULT_LIGHT, co2: DEFAULT_CO2 })
  })
})
