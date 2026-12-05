import assert from 'node:assert/strict'
import { test } from 'node:test'
import { compareSequences, incidentEvents, readHistory } from '../src/fa3/sequenceHistory.js'
import { events, history } from '../src/mock/sequenceExamples.js'

test('counts each eligible recording once and keeps attack and routine denominators separate', () => {
  const results = compareSequences(events, readHistory(history))
  assert.equal(results.length, 3)
  const [triple] = results
  assert.deepEqual(triple.totals, { malicious: 3, benign: 3 })
  assert.deepEqual(triple.matches.map(m => m.id), ['Replay A', 'Replay B', 'Replay D'])
  assert.deepEqual(triple.matches[0].events, history[0].events)
  const [a, b, c] = history[0].events
  const duplicate = [a, b, c].map(e => ({ ...e, id: e.id + '-later', eventTime: e.eventTime.replace('T10:', 'T11:') }))
  assert.equal(compareSequences(events, [{ ...history[0], events: [...duplicate, c, a, b] }])[0].matches.length, 1)
})

test('excludes overlaps, future captures, and recordings too short for the chosen length', () => {
  const [row] = history
  const overlap = { ...row, events: row.events.map((e, i) => i ? e : { ...e, id: events[0].id }) }
  const future = { ...row, events: row.events.map(e => ({ ...e, eventTime: e.eventTime.replace('-10T', '-21T') })) }
  const pair = { ...row, events: row.events.slice(0, 2) }
  const [three, two] = compareSequences(events, [overlap, future, pair])
  assert.deepEqual(three.totals, { malicious: 0, benign: 0 })
  assert.deepEqual(two.totals, { malicious: 1, benign: 0 })
})

test('never invents order across actors, equal timestamps or hour boundaries', () => {
  const [a,b,c] = events
  assert.deepEqual(compareSequences([a, { ...b, principal: 'someone else' }], history), [])
  assert.deepEqual(compareSequences([a, b, { ...c, eventTime: b.eventTime }], history), [])
  assert.deepEqual(compareSequences([a, { ...b, eventTime: b.eventTime.replace('T10:', 'T12:') }], history), [])
  assert.equal(compareSequences([a, { ...b, eventTime: b.eventTime.replace('10:01', '11:00') }], history).length, 1)
})

test('validates history and rejects duplicate captures and overlapping event IDs', () => {
  const [row] = history
  assert.throws(() => readHistory([row, row]), /capture IDs/)
  assert.throws(() => readHistory([row, { ...row, id: 'other' }]), /event ID/)
  assert.throws(() => readHistory([{ ...row, label: 'Unreviewed' }]), /label/)
  assert.throws(() => readHistory([{ ...row, events: [{ ...row.events[0], eventTime: '2026-10-17' }] }]), /timestamped/)
})

test('reads only recorded CloudTrail events from evidence scoped to the incident', () => {
  const alert = { alertId: 'A1', eventName: 'ListSecrets', principal: 'role', eventTime: events[0].eventTime,
    source: 'AWS CloudTrail', rawEvent: { eventID: 'original' } }
  const record = { incidentId: 'case', source: 'get_related_events',
    raw: { output: { alert, related_events: [alert, { ...alert, source: 'AWS GuardDuty', alertId: 'other' }] } } }
  const output = incidentEvents({ id: 'case', evidence: [record, record,
    { ...record, incidentId: 'other' }, { ...record, raw: {} }] })
  assert.deepEqual(output, [{ id: 'original', principal: 'role', eventTime: alert.eventTime, eventName: 'ListSecrets' }])
  assert.deepEqual(incidentEvents({ id: 'other', evidence: [record] }), [])
})
