import { describe, expect, it } from 'vitest'
import {
  CELL_TYPES,
  EYEPIECES,
  FIELD_CONSTANT_UM,
  OBJECTIVES,
  ORGANELLES,
  cellsAcross,
  clampOffset,
  fieldDiameterMicrons,
  findOrganelle,
  organellesFor,
  parseCellType,
  snapEyepiece,
  snapObjective,
  totalMagnification,
} from './model'

describe('细胞结构模型', () => {
  it('植物细胞有细胞壁、叶绿体、液泡，动物细胞没有', () => {
    const plant = organellesFor('plant').map((o) => o.id)
    const animal = organellesFor('animal').map((o) => o.id)
    expect(plant).toContain('cell-wall')
    expect(plant).toContain('chloroplast')
    expect(plant).toContain('vacuole')
    expect(animal).not.toContain('cell-wall')
    expect(animal).not.toContain('chloroplast')
    expect(animal).not.toContain('vacuole')
    expect(animal).toContain('nucleus')
    expect(animal).toContain('mitochondria')
  })

  it('所有结构都有名称与功能说明', () => {
    for (const o of ORGANELLES) {
      expect(o.name.length).toBeGreaterThan(0)
      expect(o.function.length).toBeGreaterThan(8)
    }
  })

  it('findOrganelle 对不存在的结构回退到第一个', () => {
    expect(findOrganelle('plant', 'nucleus').name).toBe('细胞核')
    expect(findOrganelle('animal', 'chloroplast').id).toBe('cell-membrane')
  })
})

describe('显微镜模型', () => {
  it('放大倍数 = 目镜倍数 × 物镜倍数', () => {
    expect(totalMagnification(10, 10)).toBe(100)
    expect(totalMagnification(10, 40)).toBe(400)
    expect(totalMagnification(5, 4)).toBe(20)
  })

  it('放大倍数越大，视野直径越小', () => {
    expect(fieldDiameterMicrons(10, 10)).toBeCloseTo(FIELD_CONSTANT_UM / 100, 6)
    expect(fieldDiameterMicrons(10, 40)).toBeCloseTo(FIELD_CONSTANT_UM / 400, 6)
    expect(fieldDiameterMicrons(10, 40)).toBeLessThan(fieldDiameterMicrons(10, 10))
  })

  it('视野内可容纳的细胞数随放大倍数增大而减少', () => {
    const low = cellsAcross(fieldDiameterMicrons(10, 10), 'plant')
    const high = cellsAcross(fieldDiameterMicrons(10, 40), 'plant')
    expect(low).toBe(18)
    expect(high).toBe(4)
    expect(high).toBeLessThan(low)
  })

  it('高倍镜下视野直径更小', () => {
    expect(fieldDiameterMicrons(10, 40)).toBeLessThan(fieldDiameterMicrons(16, 10))
  })

  it('倍数合法性回退与偏移夹紧', () => {
    for (const e of EYEPIECES) expect(snapEyepiece(e)).toBe(e)
    for (const o of OBJECTIVES) expect(snapObjective(o)).toBe(o)
    expect(snapEyepiece(7)).toBe(10)
    expect(snapObjective(100)).toBe(10)
    expect(clampOffset(5)).toBe(1)
    expect(clampOffset(-5)).toBe(-1)
    expect(clampOffset(0.123)).toBe(0.12)
    expect(clampOffset(Number.NaN)).toBe(0)
  })

  it('细胞类型解析与细胞尺寸', () => {
    expect(parseCellType('animal')).toBe('animal')
    expect(parseCellType('plant')).toBe('plant')
    expect(parseCellType(null)).toBe('plant')
    expect(CELL_TYPES.plant.cellDiameterMicrons).toBeGreaterThan(CELL_TYPES.animal.cellDiameterMicrons)
  })
})
