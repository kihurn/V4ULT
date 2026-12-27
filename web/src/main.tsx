import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { registerServiceWorker } from './lib/appUpdate'
import { listenForOpenRequests } from './lib/openRequest'
import { trackScrolling } from './lib/scrollbars'
import { trackViewport } from './lib/viewport'
import './styles/tokens.css'
import './index.css'
import './styles/glass.css'
listenForOpenRequests()
createRoot(document.getElementById('root')!).render(<StrictMode><App/></StrictMode>)
registerServiceWorker()
trackViewport()
trackScrolling()
