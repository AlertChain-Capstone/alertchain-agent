// FA2 client for the investigations API (backend/api/investigations.py).
// Mock mode (the inception prototype's simulated agent) is used when VITE_USE_MOCK=true,
// or when no VITE_API_BASE_URL is configured, so local dev and e2e tests keep working.
import { requestJson } from '../shared/http.js'
import { sandboxFetch } from '../shared/sandboxFetch.js'
import { assembleChain } from './killchain.js'
export { ApiError } from '../shared/http.js'

const viteEnv = import.meta.env ?? {}

export const POLL_INTERVAL_MS = 2000
// Matches StepLimiter's DEFAULT_MAX_STEPS in backend/agent/step_limiter.py.
export const LIVE_MAX_STEPS = 10
const MAX_POLL_FAILURES = 3

// FA1 accepts VITE_API_URL or VITE_API_BASE_URL; FA2 must agree, or the Investigate
// button on a live alert would start a simulated run.
export function apiBaseUrl(env = viteEnv) {
  return (env.VITE_API_URL?.trim() || env.VITE_API_BASE_URL?.trim() || '').replace(/\/+$/, '')
}

export function isMockMode(env = viteEnv) {
  return env.VITE_USE_MOCK === 'true' || !apiBaseUrl(env)
}

function abortError() {
  return new DOMException('Polling stopped', 'AbortError')
}

function sleep(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(abortError())
    const timer = setTimeout(resolve, ms)
    signal?.addEventListener('abort', () => { clearTimeout(timer); reject(abortError()) }, { once: true })
  })
}

export function createInvestigationsApi({
  baseUrl = apiBaseUrl(),
  fetchImpl = sandboxFetch,
  wait = sleep,
} = {}) {
  const root = baseUrl.replace(/\/+$/, '')

  function request(path, options) {
    return requestJson(`${root}${path}`, { ...options, fetchImpl })
  }

  async function start(alertId) {
    const { investigationId } = await request('/investigations', { method: 'POST', body: { alertId } })
    return investigationId
  }

  function get(id, { signal } = {}) {
    return request(`/investigations/${encodeURIComponent(id)}`, { signal })
  }

  // GET every intervalMs until the status is no longer RUNNING. Calls onUpdate with each
  // response and resolves with the last one. A 4xx stops at once; network or 5xx errors
  // are retried until MAX_POLL_FAILURES in a row.
  async function poll(id, { onUpdate = () => {}, signal, intervalMs = POLL_INTERVAL_MS } = {}) {
    let failures = 0
    for (;;) {
      try {
        const inv = await get(id, { signal })
        failures = 0
        onUpdate(inv)
        if (inv.status !== 'RUNNING') return inv
      } catch (err) {
        if (err.name === 'AbortError' || (err.status >= 400 && err.status < 500)) throw err
        failures += 1
        if (failures >= MAX_POLL_FAILURES) throw err
      }
      await wait(intervalMs, signal)
    }
  }

  return { start, get, poll }
}

const STATUS = { RUNNING: 'running', COMPLETED: 'done', NEEDS_HUMAN_REVIEW: 'review', FAILED: 'failed' }

const TOOL_DECISIONS = {
  get_related_events: (input) => `Find events related to alert ${input?.alert_id ?? ''}`.trim(),
  check_actor_baseline: (input) => `Check whether ${input?.actor ?? 'the actor'} normally does this`,
  create_incident: (input) => `Open an incident: ${input?.title ?? ''}`.trim(),
}

const MAX_THOUGHT = 300

function stepToTrace(step, apiInv) {
  const out = step.toolOutput
  const isFinal = !step.toolName
  // Without <thinking>, the final step's thought is the raw answer JSON; it is not a reason.
  const rawAnswer = isFinal && /^\s*(\{|```)/.test(step.thought ?? '')
  const thought = rawAnswer ? 'Summarise the evidence into a verdict.'
    : step.thought?.length > MAX_THOUGHT ? `${step.thought.slice(0, MAX_THOUGHT)}…` : step.thought
  let result
  if (out?.error) result = `Error: ${out.error}`
  else if (out?.summary) result = out.summary
  else if (isFinal) result = apiInv.conclusion?.summary ?? apiInv.statusReason ?? 'Final answer recorded.'
  else result = 'No result.'
  return {
    n: step.stepNo,
    decision: isFinal ? 'Write the verdict' : (TOOL_DECISIONS[step.toolName]?.(step.toolInput) ?? `Call ${step.toolName}`),
    why: thought || '—',
    tool: isFinal ? 'Amazon Bedrock' : step.toolName,
    query: isFinal ? 'final answer' : JSON.stringify(step.toolInput ?? {}),
    result,
    raw: out ? JSON.stringify(out.data ?? out, null, 2) : result,
    evidence: out?.evidence_id ? [out.evidence_id] : [],
    failed: Boolean(out?.error),
    at: step.timestamp,
  }
}

function hhmm(iso) {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toISOString().slice(11, 16)
}

function ymd(iso) {
  const d = new Date(iso)
  return Number.isNaN(d.getTime()) ? '' : d.toISOString().slice(0, 10)
}

// Build the attack-chain graph from the events the agent actually linked: the alert and the
// related events it pulled with get_related_events. Each node is a signal tagged with its MITRE
// tactic/technique and severity; assembleChain() groups them into kill-chain lanes and scores
// them as an incident so the view shows a single event as a weak signal, not a full-blown alert.
function buildChain(apiInv) {
  const step = apiInv.steps.find((s) => s.toolName === 'get_related_events')
  const data = step?.toolOutput?.data
  if (!data?.alert) return assembleChain([])
  const events = [data.alert, ...(data.related_events ?? [])]
  const seen = new Set()
  const unique = events
    .filter((e) => e && e.alertId && !seen.has(e.alertId) && seen.add(e.alertId))
    .sort((a, b) => String(a.eventTime ?? '').localeCompare(String(b.eventTime ?? '')))
  if (!unique.length) return assembleChain([])
  const nodes = unique.map((e) => ({
    id: e.alertId,
    alertId: e.alertId,
    time: hhmm(e.eventTime),
    date: ymd(e.eventTime),
    event: e.eventName ?? 'event',
    principal: e.principal ?? '—',
    resource: e.resource ?? '—',
    tactic: e.detection?.tactic ?? null,
    severity: (e.severity ?? '').toUpperCase() || null,
    signal: e.detection?.signal ?? null,
    technique: e.detection ? `${e.detection.technique_id} ${e.detection.technique}` : null,
    why: e.alertId === apiInv.alertId
      ? 'The alert under investigation.'
      : `Same actor (${e.principal ?? 'unknown'}) as the alert, ${e.detection?.tactic ?? 'related activity'}.`,
    evidence: step?.toolOutput?.evidence_id ?? null,
    traceStep: step?.stepNo ?? null,
  }))
  return assembleChain(nodes, { window: `${nodes[0].time} → ${nodes.at(-1).time} UTC, ${nodes[0].date}` })
}

// Reconstruct the alert's readable details from the agent's own evidence. The in-memory
// alertSnapshot set when the Investigate button is clicked is gone on a direct-link reopen, so
// without this the header and the Recent Investigations row fall back to the bare alert id. A
// get_related_events step carries the full alert record for the alert under investigation. Scan
// every such step rather than just the first: the first lookup can fail (denied query, no data)
// while a later retry returns the matching alert. Return null when none carry it, so callers keep
// the generic alert-id fallback for older records.
export function alertSnapshotFrom(apiInv) {
  for (const step of apiInv.steps ?? []) {
    if (step.toolName !== 'get_related_events') continue
    const a = step.toolOutput?.data?.alert
    if (!a || a.alertId !== apiInv.alertId) continue
    return {
      id: a.alertId,
      title: '',
      eventName: a.eventName ?? '—',
      principal: a.principal ?? '—',
      resource: a.resource ?? '—',
      severity: (a.severity ?? '').toUpperCase() || '—',
      occurredAt: a.eventTime ?? null,
      source: a.source ?? '',
    }
  }
  return null
}

// Maps a GET /investigations/{id} response onto the investigation shape the FA2 screens
// render. `previous` keeps UI-only state (ticks, notices) across polls.
export function fromApiInvestigation(apiInv, previous = {}) {
  const trace = apiInv.steps.map((step) => stepToTrace(step, apiInv))
  const finished = apiInv.status !== 'RUNNING'
  const created = apiInv.steps.find((step) =>
    step.toolName === 'create_incident' && step.toolOutput?.data?.incident?.investigation_id === apiInv.investigationId)
  return {
    ticks: {}, skipReasons: {}, nextSteps: [],
    ...previous,
    incidentId: created?.toolOutput.data.incident.id ?? null,
    source: 'api',
    maxSteps: LIVE_MAX_STEPS,
    id: apiInv.investigationId,
    alertId: apiInv.alertId,
    // Keep a snapshot the Investigate click already supplied; otherwise rebuild it from evidence
    // so a reopened investigation still shows the readable alert name.
    alertSnapshot: previous.alertSnapshot ?? alertSnapshotFrom(apiInv),
    status: STATUS[apiInv.status] ?? 'failed',
    apiStatus: apiInv.status,
    statusReason: apiInv.statusReason,
    startedAt: previous.startedAt ?? trace[0]?.at ?? null,
    finishedAt: finished ? (trace.at(-1)?.at ?? null) : null,
    trace,
    evidence: apiInv.evidence.map((ev) => ({ id: ev.id, alertId: null, text: ev.summary, source: ev.source })),
    conclusion: apiInv.conclusion,
    chain: buildChain(apiInv),
  }
}

// Placeholder shown between POST and the first GET.
export function pendingApiInvestigation(id, alertId, startedAt = new Date().toISOString()) {
  return fromApiInvestigation(
    { investigationId: id, alertId, status: 'RUNNING', statusReason: null, steps: [], evidence: [], conclusion: null },
    { startedAt },
  )
}
