import { sandboxFetch } from './sandboxFetch.js'

export class ApiError extends Error {
  constructor(message, status, completionUnknown = false) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.completionUnknown = completionUnknown
  }
}

export async function requestJson(url, { method = 'GET', body, signal, fetchImpl = sandboxFetch } = {}) {
  let res
  try {
    res = await fetchImpl(url, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : undefined,
      body: body ? JSON.stringify(body) : undefined,
      signal,
    })
  } catch (error) {
    if (method !== 'POST' || error.name === 'AbortError') throw error
    throw new ApiError('No response was received. Completion is unknown.', undefined, true)
  }
  if (!res.ok) {
    if (method === 'POST' && (res.status === 502 || res.status === 504)) {
      const reason = res.status === 504 ? 'The request timed out.' : 'The gateway lost contact with the backend.'
      throw new ApiError(reason + ' Completion is unknown. The backend may still be processing this submission.', res.status, true)
    }
    const detail = await res.json().then((data) => data?.error?.message ?? data?.detail, () => null)
    throw new ApiError(typeof detail === 'string' ? detail : `HTTP ${res.status}`, res.status)
  }
  return res.json()
}
