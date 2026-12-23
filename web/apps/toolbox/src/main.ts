import './styles/global.css'
import { renderApp } from './app'
import { registerAppSw } from '@shared/pwa'

const root = document.getElementById('app')
if (root) renderApp(root)

registerAppSw('./sw.js')
