import { lazy, StrictMode, Suspense } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.jsx'

const SandboxLogin = import.meta.env.VITE_SANDBOX_LOGIN === 'true'
  ? lazy(() => import('./shared/SandboxLogin.jsx')) : null

createRoot(document.getElementById('root')).render(
  <StrictMode>
    {SandboxLogin
      ? <Suspense fallback="Loading sandbox sign-in…"><SandboxLogin>{signOut => <App signOut={signOut} />}</SandboxLogin></Suspense>
      : <App />}
  </StrictMode>,
)
