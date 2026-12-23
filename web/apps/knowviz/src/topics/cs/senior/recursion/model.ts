/** 递归调用栈分步演示纯函数模型 */

export type RecursionKind = 'factorial' | 'fibonacci' | 'hanoi'

export const KINDS: { id: RecursionKind; label: string; signature: string; baseCase: string; recurrence: string }[] = [
  {
    id: 'factorial',
    label: '阶乘 factorial(n)',
    signature: 'factorial(n) = n × factorial(n − 1)',
    baseCase: 'factorial(0) = 1',
    recurrence: 'factorial(n) = n × factorial(n − 1)',
  },
  {
    id: 'fibonacci',
    label: '斐波那契 fibonacci(n)',
    signature: 'fibonacci(n) = fibonacci(n − 1) + fibonacci(n − 2)',
    baseCase: 'fibonacci(0) = 0，fibonacci(1) = 1',
    recurrence: 'fibonacci(n) = fibonacci(n − 1) + fibonacci(n − 2)',
  },
  {
    id: 'hanoi',
    label: '汉诺塔 hanoi(n, A, C, B)',
    signature: 'hanoi(n, A, C, B)：把 n 个盘子从 A 经 B 移到 C',
    baseCase: 'n = 1 时直接把盘子从 A 移到 C',
    recurrence: 'hanoi(n) = hanoi(n − 1, A→B) + 移动最大盘 + hanoi(n − 1, B→C)',
  },
]

export interface StackFrame {
  name: string
  args: string
  /** 返回值，未返回时为 undefined */
  result?: number
  /** 当前帧是否正在执行（栈顶） */
  active: boolean
  /** 当前帧已计算到的阶段 */
  phase: string
}

export interface RecursionStep {
  /** 调用栈快照（栈底在前） */
  stack: StackFrame[]
  /** 本步输出/返回值 */
  returned: number | null
  /** 累计调用次数 */
  calls: number
  /** 本步说明 */
  description: string
}

export interface RecursionTrace {
  steps: RecursionStep[]
  totalCalls: number
  maxDepth: number
  result: number
  /** 重复子问题次数（斐波那契用来说明为什么需要记忆化） */
  repeated: number
}

const MAX_N = 6

export function snapN(raw: number): number {
  if (!Number.isFinite(raw)) return 4
  return Math.min(MAX_N, Math.max(1, Math.round(raw)))
}

export function parseKind(raw: string | null | undefined): RecursionKind {
  return raw === 'fibonacci' || raw === 'hanoi' ? raw : 'factorial'
}

interface TraceBuilder {
  steps: RecursionStep[]
  stack: StackFrame[]
  calls: number
  maxDepth: number
  repeated: number
  result: number
  seen: Map<string, number>
  snapshot: (returned: number | null, description: string) => void
}

function makeBuilder(): TraceBuilder {
  const b: TraceBuilder = {
    steps: [],
    stack: [],
    calls: 0,
    maxDepth: 0,
    repeated: 0,
    result: 0,
    seen: new Map(),
    snapshot(returned, description) {
      b.steps.push({
        stack: b.stack.map((f) => ({ ...f })),
        returned,
        calls: b.calls,
        description,
      })
    },
  }
  return b
}

function push(b: TraceBuilder, name: string, args: string, phase: string): void {
  b.calls += 1
  const key = `${name}(${args})`
  const count = b.seen.get(key) ?? 0
  if (count > 0) b.repeated += 1
  b.seen.set(key, count + 1)
  b.stack.forEach((f) => (f.active = false))
  b.stack.push({ name, args, active: true, phase })
  b.maxDepth = Math.max(b.maxDepth, b.stack.length)
}

function pop(b: TraceBuilder, result: number): void {
  const top = b.stack[b.stack.length - 1]
  if (top) {
    top.result = result
    top.active = false
  }
}

function traceFactorial(n: number): TraceBuilder {
  const b = makeBuilder()
  b.snapshot(null, `准备计算 factorial(${n})，先进入调用`)
  const go = (k: number): number => {
    push(b, 'factorial', String(k), k <= 1 ? '检查递归出口' : `等待 factorial(${k - 1})`)
    if (k <= 1) {
      b.snapshot(null, `到达递归出口：factorial(${k}) = 1，不再继续调用`)
      const r = 1
      pop(b, r)
      b.stack.pop()
      b.snapshot(r, `factorial(${k}) 返回 ${r}`)
      return r
    }
    b.snapshot(null, `factorial(${k}) 需要先调用 factorial(${k - 1})，新帧入栈`)
    const sub = go(k - 1)
    const top = b.stack[b.stack.length - 1]
    if (top) {
      top.active = true
      top.phase = `收到 ${sub}，计算 ${k} × ${sub}`
    }
    b.snapshot(null, `factorial(${k - 1}) 返回 ${sub}，回到 factorial(${k})：计算 ${k} × ${sub} = ${k * sub}`)
    const r = k * sub
    pop(b, r)
    b.stack.pop()
    b.snapshot(r, `factorial(${k}) 返回 ${r}`)
    return r
  }
  b.result = go(n)
  return b
}

function traceFibonacci(n: number): TraceBuilder {
  const b = makeBuilder()
  b.snapshot(null, `准备计算 fibonacci(${n})`)
  const go = (k: number): number => {
    push(b, 'fibonacci', String(k), k <= 1 ? '检查递归出口' : `等待 fibonacci(${k - 1}) 和 fibonacci(${k - 2})`)
    if (k <= 1) {
      b.snapshot(null, `到达递归出口：fibonacci(${k}) = ${k}`)
      const r = k
      pop(b, r)
      b.stack.pop()
      b.snapshot(r, `fibonacci(${k}) 返回 ${r}`)
      return r
    }
    b.snapshot(null, `fibonacci(${k}) 先调用 fibonacci(${k - 1})`)
    const a = go(k - 1)
    const top = b.stack[b.stack.length - 1]
    if (top) {
      top.active = true
      top.phase = `已得 ${a}，等待 fibonacci(${k - 2})`
    }
    b.snapshot(null, `fibonacci(${k - 1}) 返回 ${a}，接着调用 fibonacci(${k - 2})`)
    const c = go(k - 2)
    const top2 = b.stack[b.stack.length - 1]
    if (top2) {
      top2.active = true
      top2.phase = `计算 ${a} + ${c}`
    }
    b.snapshot(null, `fibonacci(${k - 2}) 返回 ${c}，回到 fibonacci(${k})：计算 ${a} + ${c} = ${a + c}`)
    const r = a + c
    pop(b, r)
    b.stack.pop()
    b.snapshot(r, `fibonacci(${k}) 返回 ${r}`)
    return r
  }
  b.result = go(n)
  return b
}

function traceHanoi(n: number): TraceBuilder {
  const b = makeBuilder()
  let moves = 0
  b.snapshot(null, `准备计算 hanoi(${n}, A, C, B)，目标：把 ${n} 个盘子从 A 移到 C`)
  const go = (k: number, from: string, to: string, via: string): number => {
    push(b, 'hanoi', `${k}, ${from}→${to}`, k === 1 ? '递归出口' : `等待 hanoi(${k - 1}, ${from}→${via})`)
    if (k === 1) {
      moves += 1
      b.snapshot(moves, `递归出口：把第 1 个盘子从 ${from} 移到 ${to}（第 ${moves} 次移动）`)
      pop(b, moves)
      b.stack.pop()
      b.snapshot(moves, `hanoi(1, ${from}→${to}) 完成，累计移动 ${moves} 次`)
      return moves
    }
    b.snapshot(null, `hanoi(${k}, ${from}→${to})：先把上面 ${k - 1} 个盘子借助 ${to} 移到 ${via}`)
    go(k - 1, from, via, to)
    moves += 1
    const top = b.stack[b.stack.length - 1]
    if (top) {
      top.active = true
      top.phase = `移动最大盘 ${from}→${to}`
    }
    b.snapshot(moves, `把第 ${k} 个（最大）盘子从 ${from} 直接移到 ${to}（第 ${moves} 次移动）`)
    if (top) top.phase = `等待 hanoi(${k - 1}, ${via}→${to})`
    b.snapshot(null, `再把 ${k - 1} 个盘子从 ${via} 借助 ${from} 移到 ${to}`)
    go(k - 1, via, to, from)
    pop(b, moves)
    b.stack.pop()
    b.snapshot(moves, `hanoi(${k}, ${from}→${to}) 完成，累计移动 ${moves} 次`)
    return moves
  }
  b.result = go(n, 'A', 'C', 'B')
  return b
}

export function buildTrace(kind: RecursionKind, nRaw: number): RecursionTrace {
  const n = snapN(nRaw)
  const b = kind === 'fibonacci' ? traceFibonacci(n) : kind === 'hanoi' ? traceHanoi(n) : traceFactorial(n)
  return {
    steps: b.steps,
    totalCalls: b.calls,
    maxDepth: b.maxDepth,
    result: b.result,
    repeated: b.repeated,
  }
}

export function formatKindLabel(kind: RecursionKind): string {
  return KINDS.find((k) => k.id === kind)?.label ?? kind
}

export function formatResult(kind: RecursionKind, n: number, result: number): string {
  if (kind === 'factorial') return `${n}! = ${result}`
  if (kind === 'fibonacci') return `fibonacci(${n}) = ${result}`
  return `hanoi(${n}) 共移动 ${result} 次（2^${n} − 1 = ${result}）`
}

export function parseRecursionParams(params: URLSearchParams): { kind: RecursionKind; n: number; step: number } {
  const rawN = params.get('n')
  const rawStep = params.get('step')
  const n = rawN !== null && rawN !== '' && Number.isFinite(Number(rawN)) ? snapN(Number(rawN)) : 4
  const step = rawStep !== null && rawStep !== '' && Number.isFinite(Number(rawStep)) ? Math.max(0, Math.round(Number(rawStep))) : 0
  return { kind: parseKind(params.get('kind')), n, step }
}
