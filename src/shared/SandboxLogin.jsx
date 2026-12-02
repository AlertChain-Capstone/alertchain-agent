import { useEffect, useState } from 'react'
import { InMemoryWebStorage, UserManager, WebStorageStateStore } from 'oidc-client-ts'
import { setSandboxAccessToken } from './sandboxFetch'

async function initialize() {
  const response = await fetch('/auth-config', { redirect: 'error' })
  if (!response.ok) throw new Error('Could not load sandbox sign-in.')
  const { authority, domain, clientId } = await response.json()
  const manager = new UserManager({
    authority, client_id: clientId, redirect_uri: location.origin + '/',
    response_type: 'code', scope: 'openid', loadUserInfo: false,
    automaticSilentRenew: false, monitorSession: false,
    stateStore: new WebStorageStateStore({ store: sessionStorage }),
    userStore: new WebStorageStateStore({ store: new InMemoryWebStorage() }),
  })
  const query = new URLSearchParams(location.search)
  let user
  if (query.has('code') || query.has('error')) {
    try {
      user = await manager.signinRedirectCallback()
    } finally {
      history.replaceState(null, '', '/')
    }
    if (typeof user.state === 'string' && user.state.startsWith('#/')) {
      history.replaceState(null, '', '/' + user.state)
    }
  }
  const signIn = () => manager.signinRedirect({ state: location.hash })
  const signOut = async () => {
    setSandboxAccessToken(undefined)
    await manager.removeUser()
    const query = new URLSearchParams({ client_id: clientId, logout_uri: location.origin + '/' })
    location.assign(`${domain}/logout?${query}`)
  }
  return { user, manager, signIn, signOut }
}

// React StrictMode remounts effects. Redeem a single-use authorization code once.
let initialization
export default function SandboxLogin({ children }) {
  const [auth, setAuth] = useState(null)
  const [error, setError] = useState(false)
  useEffect(() => {
    let mounted = true
    let unsubscribe
    initialization ??= initialize()
    initialization.then(result => {
      if (!mounted) return
      setSandboxAccessToken(result.user?.access_token)
      setAuth(result)
      unsubscribe = result.manager.events.addAccessTokenExpired(() => {
        setSandboxAccessToken(undefined)
        setAuth({ ...result, user: null })
      })
    }).catch(() => { if (mounted) setError(true) })
    return () => { mounted = false; unsubscribe?.() }
  }, [])
  if (error) return <main><p>Sandbox sign-in failed.</p><button onClick={() => location.replace('/')}>Try again</button></main>
  if (!auth) return <main>Loading sandbox sign-in…</main>
  if (!auth.user || auth.user.expired) {
    return <main><h1>AlertChain sandbox</h1><button onClick={() => auth.signIn().catch(() => setError(true))}>Sign in</button></main>
  }
  return children(() => auth.signOut().catch(() => setError(true)))
}
