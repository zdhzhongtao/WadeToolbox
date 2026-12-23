/**
 * 正则匹配的纯逻辑：主线程和 Worker 共用同一份实现，
 * 这样「Worker 不可用时退回同步」和「Worker 里跑」得到的结果必然一致。
 *
 * 这个文件不许碰 DOM。
 */

/** 单次匹配的输入上限：再长就不是「测正则」而是拿页面当批处理机了 */
export const MAX_BODY = 200_000
/** 匹配时间预算（毫秒）：超了就中断，别让一次按键把页面冻住 */
export const BUDGET_MS = 100
/** 最多收多少个匹配 */
export const MAX_MATCHES = 3000

/**
 * 粗筛「嵌套量词」形状：括号里的**最后一个原子**已经带了量词，括号外又跟量词，
 * 例如 (a+)+、([a-z]+\s?)*、(a{2,})+。这类表达式单次 exec 就可能指数级回溯，
 * 靠两次 exec 之间看时钟是救不回来的，所以在入口直接拦掉。
 *
 * 注意别写成「括号内出现过 +/* 就算危险」——那会把 ^(\d+\.)*$、([a-z]+\s)* 这种
 * 完全线性的常见写法也误伤掉。关键在「结束位置」而不是「出现过」。
 */
const NESTED_QUANT = /\((?:[^()\\]|\\.)*[+*?}]\s*\)\s*[+*{]/

export interface MatchHit {
  value: string
  index: number
  groups: string[]
}

export type AbortReason = 'risky' | 'time' | 'count' | null

export interface MatchResult {
  matches: MatchHit[]
  aborted: AbortReason
  /** 只有请求里带了 replace 才会填 */
  replaced?: string
}

/**
 * 纯匹配。两种情况一定在预算内返回：表达式形状危险（直接不跑）、
 * 匹配次数或耗时超限（跳出循环）。
 */
export function collectMatches(
  source: string,
  flags: string,
  body: string,
  budgetMs = BUDGET_MS,
): { matches: MatchHit[]; aborted: Exclude<AbortReason, 'risky'> | 'risky' } {
  const matches: MatchHit[] = []
  if (NESTED_QUANT.test(source)) return { matches, aborted: 'risky' }

  const re = new RegExp(source, flags.includes('g') ? flags : `${flags}g`)
  const start = performance.now()
  let iter = 0
  let aborted: 'time' | 'count' | null = null
  let m: RegExpExecArray | null
  while ((m = re.exec(body)) !== null) {
    matches.push({ value: m[0], index: m.index, groups: m.slice(1).map((g) => g ?? '') })
    // 零宽匹配要手动推进 lastIndex，否则 exec 会原地死循环
    if (m[0] === '') re.lastIndex++
    if (++iter >= MAX_MATCHES) {
      aborted = 'count'
      break
    }
    // 每 500 次才看一次时钟：performance.now() 本身也不便宜
    if (iter % 500 === 0 && performance.now() - start > budgetMs) {
      aborted = 'time'
      break
    }
  }
  return { matches, aborted }
}

export interface MatchRequest {
  source: string
  /** 用户在界面上选的原始 flags（可能没有 g） */
  flags: string
  body: string
  /** 传了就当替换模板，同时返回替换结果 */
  replace?: string
}

/**
 * 一次完整的「匹配 + 可选替换」。
 * 替换也放在这里跑：`String.replace` 同样会重新执行整个正则，
 * 留在主线程上等于把刚绕开的回溯风险又请回来。
 */
export function runMatch(req: MatchRequest): MatchResult {
  const { source, flags, body } = req
  const { matches, aborted } = collectMatches(source, flags, body)
  const result: MatchResult = { matches, aborted }

  // 已经炸了就别再跑一遍替换
  if (typeof req.replace === 'string' && aborted !== 'risky' && aborted !== 'time') {
    try {
      result.replaced = body.replace(new RegExp(source, flags), req.replace)
    } catch {
      result.replaced = undefined
    }
  }
  return result
}
