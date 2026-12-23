#!/usr/bin/env node
/**
 * 统一静态校验：tsc --noEmit + toolbox 一致性 + knowviz 内容与合规检查。
 * 直接调用 node 执行本地 tsc，避免 shell 注入与 Node DEP0190 警告。
 */
import path from 'node:path'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const HERE = path.dirname(fileURLToPath(import.meta.url))
const WEB_ROOT = path.resolve(HERE, '..')

const STEPS = [
  ['TypeScript 类型检查', process.execPath, [path.join(WEB_ROOT, 'node_modules', 'typescript', 'bin', 'tsc'), '--noEmit']],
  ['Toolbox 一致性检查', process.execPath, [path.join(HERE, 'toolbox', 'check-consistency.mjs')]],
  ['KnowViz 内容与合规检查', process.execPath, [path.join(HERE, 'knowviz', 'check-content.mjs')]],
]

for (const [label, cmd, args] of STEPS) {
  console.log(`\n==> ${label}`)
  const res = spawnSync(cmd, args, { cwd: WEB_ROOT, stdio: 'inherit' })
  if (res.status !== 0) {
    console.error(`✗ ${label}失败（退出码 ${res.status ?? 'null'}）`)
    process.exit(res.status ?? 1)
  }
}

console.log('\n✓ 全部校验通过')
