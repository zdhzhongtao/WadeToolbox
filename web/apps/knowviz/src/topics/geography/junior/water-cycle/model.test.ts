import { describe, expect, it } from 'vitest'
import {
  DEFAULT_SPEED,
  SPEED_MAX,
  SPEED_MIN,
  STAGES,
  cycleSummary,
  formatStepLabel,
  humanConclusion,
  parseWaterParams,
  snapSpeed,
  stageIndex,
} from './model'

describe('水循环模型', () => {
  it('包含 6 个环节，覆盖蒸发、蒸腾、凝结、降水、径流、下渗', () => {
    expect(STAGES).toHaveLength(6)
    const ids = STAGES.map((s) => s.id)
    expect(ids).toEqual(['evaporation', 'transpiration', 'condensation', 'precipitation', 'runoff', 'infiltration'])
  })

  it('每个环节都有标题、描述、循环类型', () => {
    for (const s of STAGES) {
      expect(s.title.length).toBeGreaterThan(3)
      expect(s.description.length).toBeGreaterThan(25)
      expect(['海陆间循环', '海上内循环', '陆地内循环']).toContain(s.cycle)
    }
  })

  it('蒸腾属于陆地内循环，其余主要环节属于海陆间循环', () => {
    expect(STAGES.find((s) => s.id === 'transpiration')?.cycle).toBe('陆地内循环')
    expect(STAGES.find((s) => s.id === 'evaporation')?.cycle).toBe('海陆间循环')
  })

  it('参数夹紧与步数边界', () => {
    expect(stageIndex(-1)).toBe(0)
    expect(stageIndex(99)).toBe(STAGES.length - 1)
    expect(stageIndex(Number.NaN)).toBe(0)
    expect(snapSpeed(0)).toBe(SPEED_MIN)
    expect(snapSpeed(9)).toBe(SPEED_MAX)
    expect(snapSpeed(1.3)).toBe(1.25)
    expect(snapSpeed(Number.NaN)).toBe(DEFAULT_SPEED)
  })

  it('步骤标签、结论文本与 URL 参数解析', () => {
    expect(formatStepLabel(0)).toBe('1 / 6')
    expect(formatStepLabel(5)).toBe('6 / 6')
    expect(cycleSummary()).toContain('海陆间循环')
    expect(humanConclusion()).toContain('下渗')
    expect(parseWaterParams(new URLSearchParams('stage=3&speed=2'))).toEqual({ stage: 3, speed: 2 })
    expect(parseWaterParams(new URLSearchParams('stage=99&speed=0'))).toEqual({ stage: 5, speed: SPEED_MIN })
    expect(parseWaterParams(new URLSearchParams(''))).toEqual({ stage: 0, speed: DEFAULT_SPEED })
  })
})
