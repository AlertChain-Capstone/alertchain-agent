import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import path from 'node:path'
import { chromium } from '@playwright/test'

// Run against the public directory extracted from the hosted ZIP. All HTTP is intercepted.
const root = process.argv[2]
assert.ok(root, 'Pass the extracted public directory')
const site = 'http://127.0.0.1:5189'
const issuer = site + '/mock-pool'
const browser = await chromium.launch({ channel: process.env.PW_CHANNEL || 'msedge', headless: true })
try {
  const page = await browser.newPage()
  page.on('pageerror', error => { throw error })
  await page.clock.install()
  const calls = []
  const alert = { id: 'HOST-1', eventName: 'DescribeParameters', source: 'AWS CloudTrail',
    severity: 'HIGH', status: 'New', occurredAt: '2026-11-30T00:00:00Z', createdAt: null,
    principal: null, resource: null, region: 'us-east-2' }
  const report = { id: 'INC-test', title: 'Sandbox report', severity: 'High', status: 'Open',
    evidence: [], evidenceIds: [], createdAt: null, occurredAt: null }
  let challenge, state, nonce, authenticated = 0
  const encode = obj => Buffer.from(JSON.stringify(obj)).toString('base64url')
  await page.route('**/*', async route => {
    const req = route.request(), u = new URL(req.url())
    assert.equal(u.origin, site)
    const redirect = location => route.fulfill({ status: 302, headers: { location } })
    if (u.pathname === '/auth-config') return route.fulfill({ json: { authority: issuer, clientId: 'local-client', domain: site } })
    if (u.pathname.endsWith('openid-configuration')) return route.fulfill({ json: {
      issuer, authorization_endpoint: site + '/authorize', token_endpoint: site + '/token',
    } })
    if (u.pathname === '/authorize') {
      assert.equal(u.searchParams.get('code_challenge_method'), 'S256')
      assert.equal(u.searchParams.get('response_type'), 'code')
      challenge = u.searchParams.get('code_challenge')
      state = u.searchParams.get('state')
      nonce = u.searchParams.get('nonce')
      return redirect(site + '/?code=test-code&state=' + encodeURIComponent(state))
    }
    if (u.pathname === '/token') {
      const form = new URLSearchParams(req.postData())
      assert.equal(form.get('code'), 'test-code')
      assert.equal(createHash('sha256').update(form.get('code_verifier')).digest('base64url'), challenge)
      const now = Math.floor(Date.now()/1000)
      const id = encode({ alg: 'RS256' }) + '.' + encode({ iss: issuer, sub: 'tester', aud: 'local-client', iat: now, exp: now+900, nonce }) + '.test'
      return route.fulfill({ json: { token_type: 'Bearer', access_token: 'test-access-token', id_token: id, expires_in: 900 } })
    }
    if (u.pathname.startsWith('/api/')) {
      assert.equal(req.headers().authorization, 'Bearer test-access-token')
      authenticated++
      calls.push(req.method() + ' ' + u.pathname)
      if (req.method() === 'POST') {
        assert.ok(['/api/investigations', '/api/incidents/INC-test/questions'].includes(u.pathname))
        await new Promise(resolve => setTimeout(resolve, 75))
        return route.fulfill({ status: 504, json: { message: 'Gateway Timeout' } })
      }
      assert.equal(req.method(), 'GET')
      const reads = {
        '/api/alerts': { alerts: [alert], totalAlerts: 1, page: 1, pageSize: Number(u.searchParams.get('pageSize')) },
        '/api/alerts/HOST-1': alert,
        '/api/alerts/HOST-1/raw-event': { alertId: alert.id, rawEvent: { eventName: alert.eventName } },
        '/api/alerts/HOST-1/associated-incident': { alertId: alert.id, status: 'none', incidentId: null },
        '/api/incidents/INC-test': report,
        '/api/investigations/INV-known': { investigationId: 'INV-known', alertId: alert.id,
          status: 'NEEDS_HUMAN_REVIEW', statusReason: 'Simulated inconclusive run', steps: [], evidence: [], conclusion: null },
      }
      assert.ok(Object.hasOwn(reads, u.pathname), u.pathname)
      return route.fulfill({ json: reads[u.pathname] })
    }
    if (u.pathname === '/logout') return redirect(site + '/')
    const file = path.join(root, u.pathname === '/' ? 'index.html' : u.pathname.slice(1))
    const mime = { '.html':'text/html', '.js':'text/javascript', '.css':'text/css', '.svg':'image/svg+xml' }
    return route.fulfill({ body: await readFile(file), contentType: mime[path.extname(file)] })
  })
  await page.goto(site + '/#/alerts')
  await page.getByRole('button', { name: 'Sign in' }).waitFor()
  assert.equal(authenticated, 0)
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByRole('button', { name: alert.id, exact: true }).waitFor()
  assert.ok(authenticated > 0)
  assert.equal(new URL(page.url()).search, '')
  assert.equal(new URL(page.url()).hash, '#/alerts')
  assert.equal(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]).includes('test-access-token')), false)
  await page.getByRole('button', { name: alert.id, exact: true }).click()
  await page.getByLabel('Raw event JSON').waitFor()
  await page.getByRole('button', { name: 'Investigate', exact: true }).click()
  await page.getByText(/Completion is unknown/).waitFor()
  await Promise.all([
    page.waitForResponse(r => r.url().endsWith('/api/investigations/INV-known')),
    page.evaluate(() => { location.hash = '/investigations/INV-known' }),
  ])
  await page.evaluate(() => { location.hash = '/incidents/INC-test/ask' })
  await page.getByLabel('Your question').fill('Which event was recorded?')
  await page.getByRole('button', { name: 'Ask question' }).click()
  await page.getByText(/Completion is unknown/).waitFor()
  await page.clock.fastForward(910_000)
  await page.getByRole('button', { name: 'Sign in' }).waitFor()
  assert.deepEqual(calls.filter(call => call.startsWith('POST')), [
    'POST /api/investigations', 'POST /api/incidents/INC-test/questions',
  ])
  await page.getByRole('button', { name: 'Sign in' }).click()
  await page.getByRole('button', { name: 'Sign out' }).click()
  await page.getByRole('button', { name: 'Sign in' }).waitFor()
  console.log('PASS hosted FA1/FA2/FA3 routing, timeout recovery, one POST per action, PKCE, expiry and sign-out')
} finally {
  await browser.close()
}
