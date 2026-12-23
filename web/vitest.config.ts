import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vitest/config'

const WEB_ROOT = path.dirname(fileURLToPath(import.meta.url))

export default defineConfig({
  resolve: {
    alias: {
      '@shared': path.resolve(WEB_ROOT, 'shared'),
    },
  },
  test: {
    environment: 'node',
    include: ['apps/**/*.test.ts', 'shared/**/*.test.ts'],
    exclude: ['node_modules', 'dist', 'apps/**/tests/**', 'apps/knowviz/src/topics/_templates/**'],
  },
})
