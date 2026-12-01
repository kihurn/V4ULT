import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { registerServiceWorker } from './lib/appUpdate'
import { trackViewport } from './lib/viewport'
import './styles/tokens.css'
import './index.css'
createRoot(document.getElementById('root')!).render(<StrictMode><App/></StrictMode>)
registerServiceWorker()
trackViewport()
