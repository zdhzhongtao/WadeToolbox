import { describe, expect, it } from 'vitest'
import { snapValue, templateResult } from './model'

describe('模板模型', () => {
  it('snapValue 夹紧并按步长取整', () => {
    expect(snapValue(-1)).toBe(0)
    expect(snapValue(100)).toBe(10)
    expect(snapValue(1.26)).toBe(1.5)
  })

  it('templateResult 计算结果', () => {
    expect(templateResult({ value: 3 })).toEqual({ doubled: 6, squared: 9 })
  })
})
