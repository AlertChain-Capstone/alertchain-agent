import { test } from 'node:test'
import assert from 'node:assert/strict'
import { authenticatedFetch } from '../src/shared/sandboxFetch.js'

test('hosted API sends its access token only to the same-origin API and refuses redirects', async t => {
  const origin = 'https://example.test'
  const send = t.mock.method(globalThis, 'fetch', async () => new Response('{}'))
  for (const url of ['https://other.test/api/alerts', '//other.test/api/alerts', '/api/../outside']) {
    assert.throws(() => authenticatedFetch(url, {}, 'test-token', origin))
  }
  assert.throws(() => authenticatedFetch('/api/health', {}, undefined, origin))
  assert.equal(send.mock.callCount(), 0)
  await authenticatedFetch('/api/alerts?search=test', { headers: { Accept: 'application/json' } }, 'test-token', origin)
  const [url, options] = send.mock.calls[0].arguments
  assert.equal(url.href, origin + '/api/alerts?search=test')
  assert.equal(options.headers.get('Authorization'), 'Bearer test-token')
  assert.equal(options.headers.get('Accept'), 'application/json')
  assert.equal(options.redirect, 'error')
})
