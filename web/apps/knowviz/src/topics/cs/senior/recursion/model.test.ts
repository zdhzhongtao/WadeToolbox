import { describe, expect, it } from 'vitest'
import {
  KINDS,
  buildTrace,
  formatKindLabel,
  formatResult,
  parseKind,
  parseRecursionParams,
  snapN,
} from './model'

describe('递归调用栈模型', () => {
  it('阶乘 factorial(4) = 24，调用次数 4 次，最大栈深 4', () => {
    const t = buildTrace('factorial', 4)
    expect(t.result).toBe(24)
    expect(t.totalCalls).toBe(4)
    expect(t.maxDepth).toBe(4)
    expect(t.steps.length).toBeGreaterThan(10)
    // 最后一步栈为空，返回 24
    const last = t.steps[t.steps.length - 1]
    expect(last.stack).toHaveLength(0)
    expect(last.returned).toBe(24)
    // 递归出口 factorial(1) 返回 1
    expect(t.steps.some((s) => s.description.includes('factorial(1) = 1'))).toBe(true)
  })

  it('阶乘边界值 n=1 与 n=6', () => {
    const one = buildTrace('factorial', 1)
    expect(one.result).toBe(1)
    expect(one.totalCalls).toBe(1)
    expect(one.maxDepth).toBe(1)
    const six = buildTrace('factorial', 6)
    expect(six.result).toBe(720)
    expect(six.maxDepth).toBe(6)
  })

  it('斐波那契 fibonacci(5) = 5，存在重复子问题', () => {
    const t = buildTrace('fibonacci', 5)
    expect(t.result).toBe(5)
    expect(t.totalCalls).toBe(15)
    expect(t.repeated).toBeGreaterThan(0)
    expect(t.maxDepth).toBe(5)
    expect(buildTrace('fibonacci', 1).result).toBe(1)
    expect(buildTrace('fibonacci', 2).result).toBe(1)
  })

  it('汉诺塔 n 个盘子移动 2^n − 1 次', () => {
    for (const n of [1, 2, 3, 4]) {
      const t = buildTrace('hanoi', n)
      expect(t.result).toBe(2 ** n - 1)
      expect(t.totalCalls).toBe(2 ** n - 1)
      expect(t.maxDepth).toBe(n)
    }
    const t3 = buildTrace('hanoi', 3)
    expect(t3.steps.some((s) => s.description.includes('从 A 移到 C'))).toBe(true)
    expect(t3.steps.some((s) => s.description.includes('从 A 直接移到 B'))).toBe(true)
    expect(t3.steps.some((s) => s.description.includes('从 C 移到 B'))).toBe(true)
  })

  it('每个步骤都是快照，栈帧变化不会影响之前步骤', () => {
    const t = buildTrace('factorial', 3)
    const depths = t.steps.map((s) => s.stack.length)
    expect(depths[0]).toBe(0)
    expect(Math.max(...depths)).toBe(3)
    expect(depths[depths.length - 1]).toBe(0)
    // 任意时刻栈帧都有名称与参数
    for (const step of t.steps) {
      for (const frame of step.stack) {
        expect(frame.name).toBeTruthy()
        expect(frame.args).toBeTruthy()
      }
    }
  })

  it('参数夹紧、标签与格式化', () => {
    expect(snapN(-5)).toBe(1)
    expect(snapN(99)).toBe(6)
    expect(snapN(Number.NaN)).toBe(4)
    expect(parseKind('fibonacci')).toBe('fibonacci')
    expect(parseKind('hanoi')).toBe('hanoi')
    expect(parseKind(null)).toBe('factorial')
    expect(formatKindLabel('factorial')).toContain('阶乘')
    expect(formatResult('factorial', 4, 24)).toBe('4! = 24')
    expect(formatResult('fibonacci', 5, 5)).toBe('fibonacci(5) = 5')
    expect(formatResult('hanoi', 3, 7)).toContain('7')
    expect(KINDS).toHaveLength(3)
    expect(parseRecursionParams(new URLSearchParams('kind=hanoi&n=3&step=2'))).toEqual({ kind: 'hanoi', n: 3, step: 2 })
    expect(parseRecursionParams(new URLSearchParams('kind=xx&n=99&step=-3'))).toEqual({ kind: 'factorial', n: 6, step: 0 })
  })
})
