import { test, expect } from '@playwright/test'

// A completed live investigation whose alert is NOT in the frontend fixtures (as on the real
// backend). The readable alert name therefore has to come from the agent's own get_related_events
// evidence, not from a fixture lookup. Mirrors Codex's repro on PR #38: DescribeParameters on
// fixture-project by fixture-operator, alert id ab12cdef.
const investigation = {
  investigationId: 'INV-live-1',
  alertId: 'ab12cdef',
  status: 'COMPLETED',
  statusReason: null,
  evidence: [{ id: 'INV-live-1-ev-1', source: 'get_related_events', summary: 'Alert and related events' }],
  conclusion: {
    summary: 'Secret parameter discovery by an unbaselined role.', severity: 'HIGH',
    confidence: 'HIGH', disposition: 'TRUE_POSITIVE', attackChain: [], evidenceIds: ['INV-live-1-ev-1'],
  },
  steps: [
    {
      stepNo: 1, thought: 'Start with the alert.', toolName: 'get_related_events',
      toolInput: { alert_id: 'ab12cdef' },
      toolOutput: {
        evidence_id: 'INV-live-1-ev-1', summary: 'Alert and related events',
        data: {
          alert: {
            alertId: 'ab12cdef', eventName: 'DescribeParameters', principal: 'fixture-operator',
            resource: 'fixture-project', severity: 'HIGH', eventTime: '2026-11-29T17:35:00Z',
            source: 'AWS CloudTrail',
          },
          related_events: [],
        },
      },
      timestamp: '2026-11-29T17:35:10Z',
    },
    {
      stepNo: 2, thought: 'Summarise the evidence into a verdict.', toolName: null,
      toolInput: null, toolOutput: null, timestamp: '2026-11-29T17:35:12Z',
    },
  ],
}

const payload = (body, status = 200) => ({ status, contentType: 'application/json', body: JSON.stringify(body) })

async function installApi(page) {
  page.on('pageerror', (error) => { throw error })
  await page.route('**/__fa1_api/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace('/__fa1_api', '')
    if (path === '/alerts') return route.fulfill(payload({ alerts: [], totalAlerts: 0, page: 1, pageSize: 100 }))
    if (path.startsWith('/investigations/')) return route.fulfill(payload(investigation))
    return route.fulfill(payload(investigation))
  })
}

const readable = 'DescribeParameters on fixture-project by fixture-operator'

test('a reopened live investigation keeps the readable alert name on the page and in Recent', async ({ page }) => {
  await installApi(page)

  // Step 3 in the report: open the investigation's URL directly (no in-memory snapshot from the
  // Investigate click). The header must still show the readable name, not just the alert id.
  await page.goto('/#/investigations/INV-live-1')
  await expect(page.getByRole('heading', { name: 'Investigation INV-live-1' })).toBeVisible()
  await expect(page.getByText(readable)).toBeVisible()

  // Step 2 in the report: the same investigation in Recent Investigations shows the readable name,
  // not "Alert · ab12cdef".
  await page.getByRole('button', { name: 'Investigations & Incidents' }).click()
  const recent = page.getByRole('region', { name: 'Recent investigations' })
  await expect(recent.getByText(readable)).toBeVisible()
})

test('a completed live investigation shows its disposition and a time on every trace step', async ({ page }) => {
  await installApi(page)
  await page.goto('/#/investigations/INV-live-1')
  await expect(page.getByRole('heading', { name: 'Investigation INV-live-1' })).toBeVisible()

  // Overview: the agent's classification of the alert, not just a severity.
  await expect(page.getByText('True positive', { exact: true }).first()).toBeVisible()

  // TC-FA2-INV-08: each reasoning step shows the time the agent recorded for it.
  await page.getByRole('button', { name: 'Reasoning Trace', exact: true }).click()
  await expect(page.locator('time[datetime="2026-11-29T17:35:10.000Z"]')).toHaveText('17:35:10 UTC')
  await expect(page.locator('time[datetime="2026-11-29T17:35:12.000Z"]')).toHaveText('17:35:12 UTC')
})
