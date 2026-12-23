import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'
import { App } from './App'

// 仅开发模式下清理遗留同源根 SW；生产环境不在根路径注册 SW，避免覆盖各子 App 独立 scope
if (!import.meta.env.PROD && 'serviceWorker' in navigator) {
  navigator.serviceWorker
    .getRegistrations?.()
    .then((rs) => rs.forEach((r) => r.unregister()))
    .catch(() => {})
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
