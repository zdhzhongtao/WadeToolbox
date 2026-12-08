/**
 * Bcrypt Worker。
 *
 * 为什么要放进来：bcrypt 是「故意算得慢」的算法，12 轮的哈希即使在不错的机器上
 * 也要两百毫秒量级，低端机上更久。放在主线程上，点一下按钮界面就僵住；
 * 放进 Worker 之后主线程完全不受影响，卡太久还能被 terminate() 掉。
 *
 * 协议：{ id, kind: 'hash', text, rounds } 或 { id, kind: 'compare', text, hash }
 *       → { id, ok: true, value } | { id, ok: false, error }
 */
import { compare, genSalt, hash } from 'bcryptjs'

type Req =
  | { id: number; kind: 'hash'; text: string; rounds: number }
  | { id: number; kind: 'compare'; text: string; hash: string }

const ctx = self as unknown as {
  postMessage(msg: unknown): void
  onmessage: ((e: MessageEvent<Req>) => void) | null
}

ctx.onmessage = (e: MessageEvent<Req>) => {
  const req = e.data
  void (async () => {
    try {
      if (req.kind === 'hash') {
        const salt = await genSalt(req.rounds)
        ctx.postMessage({ id: req.id, ok: true, value: await hash(req.text, salt) })
      } else {
        ctx.postMessage({ id: req.id, ok: true, value: await compare(req.text, req.hash) })
      }
    } catch (err) {
      ctx.postMessage({ id: req.id, ok: false, error: (err as Error)?.message || String(err) })
    }
  })()
}
