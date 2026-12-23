/**
 * 正则匹配 Worker。
 *
 * 进来的是 { id, source, flags, body, replace? }，出去的是同一条 id 的结果。
 * 这里只做计算，不碰 DOM；真卡死了由主线程 terminate() 掉（见 core/worker.ts）。
 */
import { runMatch } from './match'
import type { MatchRequest } from './match'

interface Req extends MatchRequest {
  id: number
}

/** Worker 全局上只需要这两个能力，用最小接口避免 tsconfig 引入 webworker 库 */
const ctx = self as unknown as {
  postMessage(msg: unknown): void
  onmessage: ((e: MessageEvent<Req>) => void) | null
}

ctx.onmessage = (e: MessageEvent<Req>) => {
  const { id, ...req } = e.data
  try {
    ctx.postMessage({ id, ok: true, value: runMatch(req) })
  } catch (err) {
    ctx.postMessage({ id, ok: false, error: (err as Error)?.message || String(err) })
  }
}
