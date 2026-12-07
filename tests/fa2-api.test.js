import assert from 'node:assert/strict'
import { test } from 'node:test'
import { apiBaseUrl, createInvestigationsApi, fromApiInvestigation, isMockMode, pendingApiInvestigation, POLL_INTERVAL_MS } from '../src/fa2/api.js'
import { apiUrl } from '../src/shared/api.js'

const RUNNING = {
  investigationId: 'INV-abc', alertId: 'A-1', status: 'RUNNING', statusReason: null,
  steps: [], evidence: [], conclusion: null,
}
const COMPLETED = {
  investigationId: 'INV-abc', alertId: 'A-1', status: 'COMPLETED', statusReason: null,
  steps: [
    { stepNo: 1, thought: 'Start with the alert.', toolName: 'get_related_events', toolInput: { alert_id: 'A-1' },
      toolOutput: { evidence_id: 'INV-abc-ev-1', summary: 'Alert A-1 and 2 related events', data: { related_events: [] } },
      timestamp: '2026-11-01T10:10:00Z' },
    { stepNo: 2, thought: '', toolName: 'delete_user', toolInput: { user: 'alice.dev' },
      toolOutput: { error: "unknown tool 'delete_user'" }, timestamp: '2026-11-01T10:10:01Z' },
    { stepNo: 3, thought: 'Evidence is consistent.', toolName: null, toolInput: null, toolOutput: null,
      timestamp: '2026-11-01T10:10:02Z' },
  ],
  evidence: [{ id: 'INV-abc-ev-1', source: 'get_related_events', summary: 'Alert A-1 and 2 related events', raw: {} }],
  conclusion: {
    summary: 'Likely credential compromise.', severity: 'HIGH', confidence: 'HIGH',
    attackChain: [{ description: 'Initial access', evidenceIds: ['INV-abc-ev-1'] }], evidenceIds: ['INV-abc-ev-1'],
  },
}

// Fake fetch: answers each call from a script and records requests.
function fakeFetch(script) {
  const calls = []
  const fetchImpl = async (url, init) => {
    calls.push({ url, ...init })
    const next = script.shift()
    if (next instanceof Error) throw next
    return { ok: next.status < 400, status: next.status, json: async () => next.body }
  }
  return { fetchImpl, calls }
}

const noWait = async () => {}

test('mock mode when VITE_USE_MOCK=true or no API URL is configured', () => {
  assert.equal(isMockMode({ VITE_USE_MOCK: 'true', VITE_API_BASE_URL: 'https://api.example' }), true)
  assert.equal(isMockMode({}), true)
  assert.equal(isMockMode({ VITE_API_BASE_URL: 'https://api.example' }), false)
  assert.equal(isMockMode({ VITE_USE_MOCK: 'false', VITE_API_BASE_URL: 'https://api.example' }), false)
})

test('VITE_API_URL alone also selects live mode, matching FA1', () => {
  assert.equal(isMockMode({ VITE_API_URL: 'https://api.example' }), false)
  assert.equal(isMockMode({ VITE_API_URL: 'https://api.example', VITE_API_BASE_URL: '' }), false)
  assert.equal(isMockMode({ VITE_USE_MOCK: 'true', VITE_API_URL: 'https://api.example' }), true)
  assert.equal(isMockMode({ VITE_API_URL: '  ' }), true)
})

test('alert and investigation requests use the same configured backend when URL aliases conflict', () => {
  const env = { VITE_API_URL: ' http://127.0.0.1:4566/current/ ', VITE_API_BASE_URL: 'http://127.0.0.1:4566/stale' }
  assert.equal(apiBaseUrl(env), apiUrl(env))
  assert.equal(apiBaseUrl(env), 'http://127.0.0.1:4566/current')
})

test('API errors show the backend message, in both the alert and FastAPI error shapes', async () => {
  for (const body of [
    { error: { code: 'NOT_FOUND', message: 'alert A-9 not found' } },
    { detail: 'alert A-9 not found' },
  ]) {
    const { fetchImpl } = fakeFetch([{ status: 404, body }])
    const api = createInvestigationsApi({ baseUrl: 'https://api.example', fetchImpl, wait: noWait })
    await assert.rejects(api.start('A-9'), (err) => err.status === 404 && err.message === 'alert A-9 not found')
  }
})

test('start POSTs the alert and returns the investigation id', async () => {
  const { fetchImpl, calls } = fakeFetch([{ status: 202, body: { investigationId: 'INV-abc' } }])
  const api = createInvestigationsApi({ baseUrl: 'https://api.example/', fetchImpl, wait: noWait })

  assert.equal(await api.start('A-1'), 'INV-abc')
  assert.equal(calls[0].url, 'https://api.example/investigations')
  assert.equal(calls[0].method, 'POST')
  assert.deepEqual(JSON.parse(calls[0].body), { alertId: 'A-1' })
})

test('start surfaces the API error detail', async () => {
  const { fetchImpl } = fakeFetch([{ status: 404, body: { detail: 'alert A-9 not found' } }])
  const api = createInvestigationsApi({ baseUrl: '', fetchImpl, wait: noWait })

  await assert.rejects(api.start('A-9'), { name: 'ApiError', status: 404, message: 'alert A-9 not found' })
})

test('poll GETs every 2 s until the status is no longer RUNNING', async () => {
  const { fetchImpl, calls } = fakeFetch([
    { status: 200, body: RUNNING }, { status: 200, body: RUNNING }, { status: 200, body: COMPLETED },
  ])
  const waits = []
  const api = createInvestigationsApi({ baseUrl: '', fetchImpl, wait: async (ms) => { waits.push(ms) } })
  const seen = []

  const final = await api.poll('INV-abc', { onUpdate: (inv) => seen.push(inv.status) })

  assert.equal(final.status, 'COMPLETED')
  assert.deepEqual(seen, ['RUNNING', 'RUNNING', 'COMPLETED'])
  assert.deepEqual(waits, [POLL_INTERVAL_MS, POLL_INTERVAL_MS])
  assert.equal(POLL_INTERVAL_MS, 2000)
  assert.equal(calls[0].url, '/investigations/INV-abc')
})

test('poll stops on NEEDS_HUMAN_REVIEW and FAILED too', async () => {
  for (const status of ['NEEDS_HUMAN_REVIEW', 'FAILED']) {
    const { fetchImpl, calls } = fakeFetch([{ status: 200, body: { ...RUNNING, status, statusReason: 'x' } }])
    const api = createInvestigationsApi({ baseUrl: '', fetchImpl, wait: noWait })
    assert.equal((await api.poll('INV-abc')).status, status)
    assert.equal(calls.length, 1)
  }
})

test('poll retries transient errors but gives up after 3 in a row', async () => {
  const flaky = fakeFetch([new TypeError('network'), { status: 503, body: {} }, { status: 200, body: COMPLETED }])
  const api = createInvestigationsApi({ baseUrl: '', fetchImpl: flaky.fetchImpl, wait: noWait })
  assert.equal((await api.poll('INV-abc')).status, 'COMPLETED')

  const down = fakeFetch([new TypeError('network'), new TypeError('network'), new TypeError('network')])
  const api2 = createInvestigationsApi({ baseUrl: '', fetchImpl: down.fetchImpl, wait: noWait })
  await assert.rejects(api2.poll('INV-abc'), TypeError)
  assert.equal(down.calls.length, 3)
})

test('poll stops at once on 404 and when aborted', async () => {
  const missing = fakeFetch([{ status: 404, body: { detail: 'not found' } }])
  const api = createInvestigationsApi({ baseUrl: '', fetchImpl: missing.fetchImpl, wait: noWait })
  await assert.rejects(api.poll('INV-x'), { status: 404 })
  assert.equal(missing.calls.length, 1)

  const controller = new AbortController()
  const running = fakeFetch([{ status: 200, body: RUNNING }])
  const api2 = createInvestigationsApi({ baseUrl: '', fetchImpl: running.fetchImpl })
  const polling = api2.poll('INV-abc', { signal: controller.signal })
  controller.abort()
  await assert.rejects(polling, { name: 'AbortError' })
})

test('API investigations map onto the FA2 screen model', () => {
  const inv = fromApiInvestigation(COMPLETED, { ticks: { NS1: 'done' }, startedAt: '2026-11-01T10:09:59Z' })

  assert.equal(inv.source, 'api')
  assert.equal(inv.status, 'done')
  assert.deepEqual(inv.ticks, { NS1: 'done' })
  assert.equal(inv.startedAt, '2026-11-01T10:09:59Z')
  assert.equal(inv.finishedAt, '2026-11-01T10:10:02Z')
  assert.deepEqual(inv.trace.map((s) => s.n), [1, 2, 3])
  assert.equal(inv.trace[0].decision, 'Find events related to alert A-1')
  assert.equal(inv.trace[0].why, 'Start with the alert.')
  assert.deepEqual(inv.trace[0].evidence, ['INV-abc-ev-1'])
  assert.equal(inv.trace[1].failed, true)
  assert.match(inv.trace[1].result, /unknown tool 'delete_user'/)
  assert.deepEqual(inv.trace[1].evidence, [])
  assert.equal(inv.maxSteps, 10)
  assert.equal(inv.trace[2].decision, 'Write the verdict')
  assert.equal(inv.trace[2].why, 'Evidence is consistent.')
  const noThinking = { ...COMPLETED, steps: [{ ...COMPLETED.steps[2], thought: '{"summary": "x"}' }] }
  assert.equal(fromApiInvestigation(noThinking).trace[0].why, 'Summarise the evidence into a verdict.')
  assert.equal(inv.trace[2].result, 'Likely credential compromise.')
  assert.deepEqual(inv.evidence, [{ id: 'INV-abc-ev-1', alertId: null, text: 'Alert A-1 and 2 related events', source: 'get_related_events' }])
  assert.deepEqual(inv.chain.nodes, [])
})

test('all four API statuses map to screen states', () => {
  const statusOf = (status) => fromApiInvestigation({ ...RUNNING, status, statusReason: 'r' }).status
  assert.deepEqual(['RUNNING', 'COMPLETED', 'NEEDS_HUMAN_REVIEW', 'FAILED'].map(statusOf), ['running', 'done', 'review', 'failed'])

  const review = fromApiInvestigation({ ...RUNNING, status: 'NEEDS_HUMAN_REVIEW', statusReason: 'step limit of 6 reached', finishedAt: null })
  assert.equal(review.statusReason, 'step limit of 6 reached')
  assert.equal(pendingApiInvestigation('INV-new', 'A-1', '2026-11-01T10:00:00Z').status, 'running')
})

test('the investigation links to the incident saved by its own successful tool call', () => {
  const recorded = (owner) => ({
    toolName: 'create_incident', toolInput: {},
    toolOutput: { data: { incident: { id: 'INC-529A', investigation_id: owner } } },
  })
  const result = (steps) => fromApiInvestigation({ ...RUNNING, steps }).incidentId
  assert.equal(result([recorded('INV-other')]), null)
  assert.equal(result([{ toolName: 'create_incident', toolOutput: { error: 'missing evidence' } }]), null)
  assert.equal(result([recorded(RUNNING.investigationId)]), 'INC-529A')
})

test('attack-chain graph is built from the alert and related events it linked', () => {
  const ev = (id, name, tech) => ({
    alertId: id, eventName: name, principal: 'data-pipeline-role', resource: `res-${id}`,
    eventTime: '2026-11-29T17:11:00Z',
    detection: { technique_id: tech, technique: 'Some Technique', tactic: 'Persistence' },
  })
  const apiInv = {
    investigationId: 'INV-chain', alertId: 'a1', status: 'COMPLETED', statusReason: null,
    conclusion: null, evidence: [],
    steps: [{ stepNo: 1, toolName: 'get_related_events', toolInput: { alert_id: 'a1' },
      toolOutput: { evidence_id: 'INV-chain-ev-1', summary: 's', data: {
        alert: ev('a1', 'CreateUser', 'T1136.003'),
        related_events: [ev('a2', 'AttachUserPolicy', 'T1098.003'), ev('a1', 'CreateUser', 'T1136.003')],
      } }, timestamp: '2026-11-29T17:12:00Z' }],
  }
  const { chain } = fromApiInvestigation(apiInv)
  assert.equal(chain.nodes.length, 2)  // a1 deduped
  assert.deepEqual(chain.nodes.map((n) => n.event), ['CreateUser', 'AttachUserPolicy'])
  assert.equal(chain.nodes[0].technique, 'T1136.003 Some Technique')
  assert.equal(chain.nodes[0].traceStep, 1)
  assert.deepEqual(chain.edges, [['a1', 'a2']])
})

test('the kill chain scores correlated signals into an incident across MITRE tactics', () => {
  const ev = (id, name, tactic, tech, severity, min) => ({
    alertId: id, eventName: name, principal: 'data-pipeline-role', resource: `res-${id}`,
    severity, eventTime: `2026-11-29T17:${String(10 + min).padStart(2, '0')}:00Z`,
    detection: { technique_id: tech, technique: 'T', tactic, signal: `did ${name}` },
  })
  const apiInv = {
    investigationId: 'INV-k', alertId: 'a1', status: 'COMPLETED', statusReason: null,
    conclusion: null, evidence: [],
    steps: [{ stepNo: 1, toolName: 'get_related_events', toolInput: { alert_id: 'a1' },
      toolOutput: { evidence_id: 'INV-k-ev-1', summary: 's', data: {
        alert: ev('a1', 'GetSecretValue', 'Credential Access', 'T1555.006', 'MEDIUM', 2),
        related_events: [
          ev('a0', 'ListSecrets', 'Discovery', 'T1526', 'LOW', 0),
          ev('a2', 'ModifySnapshotAttribute', 'Exfiltration', 'T1537', 'CRITICAL', 5),
        ],
      } }, timestamp: '2026-11-29T17:12:00Z' }],
  }
  const { chain } = fromApiInvestigation(apiInv)
  assert.equal(chain.incident.isIncident, true)
  // Lanes/tactics are in kill-chain order, not arrival order.
  assert.deepEqual(chain.incident.tactics, ['Discovery', 'Credential Access', 'Exfiltration'])
  assert.deepEqual(chain.lanes.map((l) => l.tactic), ['Discovery', 'Credential Access', 'Exfiltration'])
  assert.equal(chain.lanes[0].stage, 1)  // Discovery is stage 1
  assert.equal(chain.incident.severity, 'CRITICAL')  // 4+ breadth to a late stage
  assert.ok(chain.incident.riskScore > 0)
})

test('a single isolated signal is not escalated into an incident', () => {
  const apiInv = {
    investigationId: 'INV-s', alertId: 'a1', status: 'COMPLETED', statusReason: null,
    conclusion: null, evidence: [],
    steps: [{ stepNo: 1, toolName: 'get_related_events', toolInput: { alert_id: 'a1' },
      toolOutput: { evidence_id: 'e', summary: 's', data: {
        alert: { alertId: 'a1', eventName: 'CreateAccessKey', principal: 'role/x', severity: 'MEDIUM',
          eventTime: '2026-11-29T17:10:00Z',
          detection: { technique_id: 'T1098.001', technique: 'T', tactic: 'Persistence' } },
        related_events: [],
      } }, timestamp: '2026-11-29T17:12:00Z' }],
  }
  const { chain } = fromApiInvestigation(apiInv)
  assert.equal(chain.incident.isIncident, false)
  assert.equal(chain.incident.signalCount, 1)
})

test('a reopened investigation rebuilds the readable alert snapshot from its own evidence', () => {
  // GET /investigations/{id} on a direct-link reopen: the in-memory snapshot from the Investigate
  // click is gone, but the get_related_events step carries the alert record the header needs.
  const reopened = {
    investigationId: 'INV-live', alertId: 'ab12cdef', status: 'COMPLETED', statusReason: null,
    evidence: [], conclusion: null,
    steps: [
      { stepNo: 1, thought: 'Start with the alert.', toolName: 'get_related_events',
        toolInput: { alert_id: 'ab12cdef' },
        toolOutput: { evidence_id: 'INV-live-ev-1', summary: 'Alert and related events', data: {
          alert: { alertId: 'ab12cdef', eventName: 'DescribeParameters', principal: 'fixture-operator',
            resource: 'fixture-project', severity: 'high', eventTime: '2026-11-29T17:35:00Z',
            source: 'AWS CloudTrail' },
          related_events: [] } },
        timestamp: '2026-11-29T17:35:10Z' },
      { stepNo: 2, thought: 'Verdict.', toolName: null, toolInput: null, toolOutput: null,
        timestamp: '2026-11-29T17:35:12Z' },
    ],
  }
  assert.deepEqual(fromApiInvestigation(reopened).alertSnapshot, {
    id: 'ab12cdef', title: '', eventName: 'DescribeParameters', principal: 'fixture-operator',
    resource: 'fixture-project', severity: 'HIGH', occurredAt: '2026-11-29T17:35:00Z',
    source: 'AWS CloudTrail',
  })
  // A snapshot the Investigate click already supplied is kept as-is across polls.
  const carried = { id: 'ab12cdef', eventName: 'KeptName' }
  assert.equal(fromApiInvestigation(reopened, { alertSnapshot: carried }).alertSnapshot, carried)
  // Older records with no get_related_events evidence keep the generic alert-id fallback.
  assert.equal(fromApiInvestigation({ ...reopened, steps: [] }).alertSnapshot, null)
})

test('the alert snapshot is rebuilt from a later lookup when the first one failed', () => {
  // The first get_related_events can fail (e.g. a denied CloudTrail query); a later retry returns
  // the matching alert. A fresh-tab reopen must still recover the readable name from that retry.
  const apiInv = {
    investigationId: 'INV-retry', alertId: 'ab12cdef', status: 'COMPLETED', statusReason: null,
    evidence: [], conclusion: null,
    steps: [
      { stepNo: 1, thought: 'Find related events.', toolName: 'get_related_events',
        toolInput: { alert_id: 'ab12cdef' },
        toolOutput: { error: 'AccessDenied: cloudtrail:LookupEvents' },
        timestamp: '2026-11-29T17:35:10Z' },
      { stepNo: 2, thought: 'Retry the lookup.', toolName: 'get_related_events',
        toolInput: { alert_id: 'ab12cdef' },
        toolOutput: { evidence_id: 'INV-retry-ev-1', summary: 'Alert and related events', data: {
          alert: { alertId: 'ab12cdef', eventName: 'DescribeParameters', principal: 'fixture-operator',
            resource: 'fixture-project', severity: 'high', eventTime: '2026-11-29T17:35:00Z',
            source: 'AWS CloudTrail' },
          related_events: [] } },
        timestamp: '2026-11-29T17:35:12Z' },
    ],
  }
  assert.deepEqual(fromApiInvestigation(apiInv).alertSnapshot, {
    id: 'ab12cdef', title: '', eventName: 'DescribeParameters', principal: 'fixture-operator',
    resource: 'fixture-project', severity: 'HIGH', occurredAt: '2026-11-29T17:35:00Z',
    source: 'AWS CloudTrail',
  })
})
