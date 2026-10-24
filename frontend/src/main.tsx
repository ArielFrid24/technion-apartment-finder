import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import 'maplibre-gl/dist/maplibre-gl.css'
import './index.css'
import App from './App.tsx'
import { LANG, t } from './strings'

// The page's language and reading direction follow the language chosen in strings.ts
document.documentElement.lang = LANG
document.documentElement.dir = t.dir
document.title = t.title

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
