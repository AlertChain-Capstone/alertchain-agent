let accessToken

export function setSandboxAccessToken(token) {
  accessToken = token
}

export function sandboxFetch(url, options = {}) {
  if (import.meta.env?.VITE_SANDBOX_LOGIN !== 'true') return globalThis.fetch(url, options)
  return authenticatedFetch(url, options, accessToken, location.origin)
}

export function authenticatedFetch(url, options, token, origin) {
  const target = new URL(url, origin)
  if (target.origin !== origin || !target.pathname.startsWith('/api/')) {
    throw new Error('Unexpected sandbox API destination.')
  }
  if (!token) throw new Error('Sign in to the sandbox.')
  const headers = new Headers(options.headers)
  headers.set('Authorization', `Bearer ${token}`)
  return globalThis.fetch(target, { ...options, headers, redirect: 'error' })
}
