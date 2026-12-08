/**
 * 把「一条请求 / 一条响应」的 Worker 包成带超时与自动重建的通道。
 *
 * 为什么需要它：正则和 bcrypt 都可能在 Worker 里跑出几百毫秒到无限久。
 * 只靠 Worker 还不够 —— 真卡死时（灾难性回溯），Worker 线程自己出不来，
 * 唯一的办法是主线程 terminate() 把它杀掉再重建。这个文件负责这件事。
 *
 * 三个错误类型分清楚，调用方好决定要不要退回同步实现：
 *   WorkerUnavailableError  环境不给建 Worker（CSP / 老浏览器 / 被禁用）→ 永久退回
 *   WorkerTimeoutError      这次算得太久，已杀掉重建 → 本次按「中止」处理
 *   其它 Error              Worker 内部抛的异常（如 bcrypt 哈希格式非法）
 */

export class WorkerUnavailableError extends Error {
  constructor(message = '当前环境不支持 Worker') {
    super(message)
    this.name = 'WorkerUnavailableError'
  }
}

export class WorkerTimeoutError extends Error {
  constructor(message = '计算超时，已中止') {
    super(message)
    this.name = 'WorkerTimeoutError'
  }
}

interface Pending {
  resolve: (data: unknown) => void
  reject: (err: Error) => void
  timer: number
}

interface Reply {
  id?: number
  ok?: boolean
  value?: unknown
  error?: string
}

export interface WorkerChannel {
  /** 发一条请求，等到响应或超时。payload 里不要自带 id，由通道分配 */
  request<T>(payload: Record<string, unknown>, timeoutMs: number): Promise<T>
  /** 关掉并把在途请求全部 reject（工具卸载时调） */
  dispose(): void
}

export function createWorkerChannel(factory: () => Worker): WorkerChannel {
  let worker: Worker | null = null
  let seq = 0
  let disposed = false
  /** 建过一次就失败，说明这环境不支持，别每次都重试 */
  let unavailable = false
  const pending = new Map<number, Pending>()

  function rejectAll(err: Error): void {
    for (const p of pending.values()) {
      window.clearTimeout(p.timer)
      p.reject(err)
    }
    pending.clear()
  }

  function kill(): void {
    if (!worker) return
    // 不摘监听也可以，但摘掉能避免 terminate 之后的迟到事件
    worker.onmessage = null
    worker.onerror = null
    worker.terminate()
    worker = null
  }

  function handleMessage(e: MessageEvent): void {
    const data = e.data as Reply | null
    if (!data || typeof data.id !== 'number') return
    const p = pending.get(data.id)
    if (!p) return
    pending.delete(data.id)
    window.clearTimeout(p.timer)
    if (data.ok) p.resolve(data.value)
    else p.reject(new Error(data.error || 'Worker 内部出错'))
  }

  function handleError(e: ErrorEvent): void {
    // Worker 连脚本都跑不起来（语法错 / 被拦截）：本通道作废，让调用方退回同步
    unavailable = true
    rejectAll(new WorkerUnavailableError(e.message || 'Worker 启动失败'))
    kill()
    e.preventDefault()
  }

  function ensure(): Worker {
    if (disposed) throw new WorkerUnavailableError('通道已关闭')
    if (unavailable) throw new WorkerUnavailableError()
    if (worker) return worker
    let created: Worker
    try {
      created = factory()
    } catch {
      unavailable = true
      throw new WorkerUnavailableError()
    }
    created.onmessage = handleMessage
    created.onerror = handleError
    worker = created
    return created
  }

  return {
    request<T>(payload: Record<string, unknown>, timeoutMs: number): Promise<T> {
      let w: Worker
      try {
        w = ensure()
      } catch (err) {
        return Promise.reject(err as Error)
      }
      const id = ++seq
      return new Promise<T>((resolve, reject) => {
        const timer = window.setTimeout(() => {
          pending.delete(id)
          // 这个 worker 已经被死循环占死了，谈不了「取消」，只能杀掉重建
          kill()
          reject(new WorkerTimeoutError())
        }, timeoutMs)
        pending.set(id, { resolve: resolve as (d: unknown) => void, reject, timer })
        try {
          w.postMessage({ ...payload, id })
        } catch (err) {
          pending.delete(id)
          window.clearTimeout(timer)
          reject(err as Error)
        }
      })
    },
    dispose(): void {
      disposed = true
      rejectAll(new WorkerUnavailableError('通道已关闭'))
      kill()
    },
  }
}
