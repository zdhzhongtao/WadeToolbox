import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import 'katex/dist/katex.min.css'
import 'mafs/core.css'
import './styles.css'
import { App } from './App'
import { registerAppSw } from '@shared/pwa'

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)

registerAppSw('./sw.js')
