/** 排序算法可视化（分步演示）的纯函数模型：生成每一步的快照，便于单测与回放 */

export type SortAlgorithm = 'bubble' | 'selection' | 'insertion'

export const ALGORITHMS: { id: SortAlgorithm; label: string; complexity: string; stable: boolean }[] = [
  { id: 'bubble', label: '冒泡排序', complexity: 'O(n²)', stable: true },
  { id: 'selection', label: '选择排序', complexity: 'O(n²)', stable: false },
  { id: 'insertion', label: '插入排序', complexity: 'O(n²)', stable: true },
]

export const ARRAY_MIN = 4
export const ARRAY_MAX = 12
export const VALUE_MIN = 1
export const VALUE_MAX = 99

export interface SortStep {
  /** 当前数组快照 */
  array: number[]
  /** 正在比较的两个下标 */
  comparing: [number, number] | null
  /** 本步发生交换/移动的两个下标 */
  swapping: [number, number] | null
  /** 已经确定最终位置的下标 */
  sorted: number[]
  /** 本步基准/锚点下标（选择排序的最小值、插入排序的当前元素） */
  pivot: number | null
  comparisons: number
  swaps: number
  description: string
}

export interface PresetArray {
  id: string
  label: string
  values: number[]
}

export const PRESETS: PresetArray[] = [
  { id: 'small', label: '少量数据', values: [5, 2, 9, 1, 6] },
  { id: 'reverse', label: '逆序', values: [8, 6, 5, 3, 1] },
  { id: 'nearly', label: '接近有序', values: [1, 2, 3, 5, 4, 6] },
  { id: 'random', label: '随机无序', values: [7, 3, 9, 2, 8, 1, 6, 4] },
]

function snapshot(
  array: number[],
  partial: Partial<SortStep> & { description: string },
): SortStep {
  return {
    array: [...array],
    comparing: null,
    swapping: null,
    sorted: [],
    pivot: null,
    comparisons: 0,
    swaps: 0,
    ...partial,
  }
}

/** 冒泡排序：相邻两两比较，大数下沉，每一轮把最大值放到末尾 */
function bubbleSteps(input: number[]): SortStep[] {
  const a = [...input]
  const steps: SortStep[] = []
  let comparisons = 0
  let swaps = 0
  const sorted: number[] = [a.length - 1]
  steps.push(snapshot(a, { sorted: [...sorted], comparisons, swaps, description: `开始冒泡排序，共 ${a.length} 个元素` }))
  for (let end = a.length - 1; end > 0; end--) {
    let swapped = false
    for (let i = 0; i < end; i++) {
      comparisons += 1
      steps.push(
        snapshot(a, {
          comparing: [i, i + 1],
          sorted: [...sorted],
          comparisons,
          swaps,
          description: `比较第 ${i + 1} 个元素 ${a[i]} 与第 ${i + 2} 个元素 ${a[i + 1]}：${a[i] > a[i + 1] ? '左边更大，需要交换' : '顺序正确，不交换'}`,
        }),
      )
      if (a[i] > a[i + 1]) {
        ;[a[i], a[i + 1]] = [a[i + 1], a[i]]
        swaps += 1
        swapped = true
        steps.push(
          snapshot(a, {
            swapping: [i, i + 1],
            sorted: [...sorted],
            comparisons,
            swaps,
            description: `交换 ${a[i + 1]} 和 ${a[i]}，较大的数向右移动`,
          }),
        )
      }
    }
    sorted.push(end - 1)
    steps.push(
      snapshot(a, {
        sorted: [...sorted],
        comparisons,
        swaps,
        description: `第 ${a.length - end} 轮结束，${a[end]} 已到达位置 ${end + 1}`,
      }),
    )
    if (!swapped) {
      steps.push(snapshot(a, { sorted: a.map((_, i) => i), comparisons, swaps, description: '本轮没有发生交换，说明数组已经有序，提前结束' }))
      break
    }
  }
  steps.push(snapshot(a, { sorted: a.map((_, i) => i), comparisons, swaps, description: `排序完成！共比较 ${comparisons} 次，交换 ${swaps} 次` }))
  return steps
}

/** 选择排序：每轮从未排序区间选出最小值，放到区间最前面 */
function selectionSteps(input: number[]): SortStep[] {
  const a = [...input]
  const steps: SortStep[] = []
  let comparisons = 0
  let swaps = 0
  const sorted: number[] = []
  steps.push(snapshot(a, { sorted: [...sorted], comparisons, swaps, description: `开始选择排序，共 ${a.length} 个元素` }))
  for (let i = 0; i < a.length - 1; i++) {
    let minIdx = i
    for (let j = i + 1; j < a.length; j++) {
      comparisons += 1
      steps.push(
        snapshot(a, {
          comparing: [minIdx, j],
          sorted: [...sorted],
          pivot: minIdx,
          comparisons,
          swaps,
          description: `当前最小值 ${a[minIdx]}（位置 ${minIdx + 1}）与 ${a[j]}（位置 ${j + 1}）比较`,
        }),
      )
      if (a[j] < a[minIdx]) {
        minIdx = j
        steps.push(
          snapshot(a, {
            pivot: minIdx,
            sorted: [...sorted],
            comparisons,
            swaps,
            description: `找到更小的元素 ${a[j]}，记为新的最小值`,
          }),
        )
      }
    }
    if (minIdx !== i) {
      ;[a[i], a[minIdx]] = [a[minIdx], a[i]]
      swaps += 1
      steps.push(
        snapshot(a, {
          swapping: [i, minIdx],
          sorted: [...sorted],
          comparisons,
          swaps,
          description: `把最小值 ${a[i]} 交换到位置 ${i + 1}`,
        }),
      )
    }
    sorted.push(i)
    steps.push(
      snapshot(a, { sorted: [...sorted], comparisons, swaps, description: `位置 ${i + 1} 已确定：${a[i]}` }),
    )
  }
  sorted.push(a.length - 1)
  steps.push(snapshot(a, { sorted: a.map((_, i) => i), comparisons, swaps, description: `排序完成！共比较 ${comparisons} 次，交换 ${swaps} 次` }))
  return steps
}

/** 插入排序：把当前元素插入到前面已排好序的合适位置 */
function insertionSteps(input: number[]): SortStep[] {
  const a = [...input]
  const steps: SortStep[] = []
  let comparisons = 0
  let swaps = 0
  const sorted: number[] = [0]
  steps.push(snapshot(a, { sorted: [...sorted], comparisons, swaps, description: `开始插入排序，第 1 个元素视为已排序` }))
  for (let i = 1; i < a.length; i++) {
    const key = a[i]
    steps.push(
      snapshot(a, {
        sorted: [...sorted],
        pivot: i,
        comparisons,
        swaps,
        description: `取出待插入元素 ${key}（位置 ${i + 1}），与前面已排序区间从右向左比较`,
      }),
    )
    let j = i - 1
    while (j >= 0) {
      comparisons += 1
      steps.push(
        snapshot(a, {
          comparing: [j, j + 1],
          sorted: [...sorted],
          pivot: i,
          comparisons,
          swaps,
          description: `比较 ${a[j]} 与 ${key}：${a[j] > key ? '左边更大，需要后移' : '左边不大于它，停止移动'}`,
        }),
      )
      if (a[j] > key) {
        a[j + 1] = a[j]
        swaps += 1
        steps.push(
          snapshot(a, {
            swapping: [j, j + 1],
            sorted: [...sorted],
            pivot: i,
            comparisons,
            swaps,
            description: `把 ${a[j]} 向后移动一位`,
          }),
        )
        j -= 1
      } else {
        break
      }
    }
    a[j + 1] = key
    sorted.push(i)
    sorted.sort((x, y) => x - y)
    steps.push(
      snapshot(a, {
        sorted: [...sorted],
        comparisons,
        swaps,
        description: `把 ${key} 放到位置 ${j + 2}，前 ${i + 1} 个元素已经有序`,
      }),
    )
  }
  steps.push(snapshot(a, { sorted: a.map((_, i) => i), comparisons, swaps, description: `排序完成！共比较 ${comparisons} 次，移动 ${swaps} 次` }))
  return steps
}

export function generateSteps(input: number[], algorithm: SortAlgorithm): SortStep[] {
  const clean = input.filter((n) => Number.isFinite(n))
  if (clean.length === 0) return []
  if (algorithm === 'selection') return selectionSteps(clean)
  if (algorithm === 'insertion') return insertionSteps(clean)
  return bubbleSteps(clean)
}

/** 把 URL 中的 a 参数解析成数组（逗号分隔），非法或越界时回退到默认预设 */
export function parseArrayParam(raw: string | null, length = 8): number[] {
  if (!raw) return PRESETS[3].values.slice(0, length)
  const values = raw
    .split(',')
    .map((part) => Number(part.trim()))
    .filter((n) => Number.isFinite(n) && n >= VALUE_MIN && n <= VALUE_MAX)
    .map((n) => Math.round(n))
  if (values.length < ARRAY_MIN) return PRESETS[3].values.slice(0, length)
  return values.slice(0, ARRAY_MAX)
}

/** 伪随机生成 n 个互不相同的整数（用于「换一组数据」） */
export function randomArray(length = 8, rand: () => number = Math.random): number[] {
  const n = Math.min(ARRAY_MAX, Math.max(ARRAY_MIN, Math.round(length)))
  const pool = Array.from({ length: VALUE_MAX - VALUE_MIN + 1 }, (_, i) => VALUE_MIN + i)
  const out: number[] = []
  for (let i = 0; i < n; i++) {
    const idx = Math.floor(rand() * pool.length)
    out.push(pool.splice(idx, 1)[0])
  }
  return out
}

export function arrayToParam(values: number[]): string {
  return values.join(',')
}

export function parseAlgorithm(raw: string | null): SortAlgorithm {
  return raw === 'selection' || raw === 'insertion' || raw === 'bubble' ? raw : 'bubble'
}

export function algorithmLabel(algorithm: SortAlgorithm): string {
  return ALGORITHMS.find((a) => a.id === algorithm)?.label ?? algorithm
}

export function complexityOf(algorithm: SortAlgorithm): string {
  return ALGORITHMS.find((a) => a.id === algorithm)?.complexity ?? 'O(n²)'
}
