const hour = 60 * 60 * 1000
const hasText = (value) => typeof value === 'string' && value.trim().length > 0

function validEvent(event) {
  return event && [event.id, event.eventName, event.principal, event.eventTime].every(hasText)
    && /T.*(?:Z|[+-]\d\d:\d\d)$/i.test(event.eventTime) && Number.isFinite(Date.parse(event.eventTime))
}

export function readHistory(rows) {
  if (!Array.isArray(rows)) throw new Error('Expected a JSON array of labeled captures.')
  const captures = new Set()
  const seen = new Set()
  for (const row of rows) {
    if (!row || !hasText(row.id) || !['malicious', 'benign'].includes(row.label)
      || !Array.isArray(row.events) || !row.events.length || !row.events.every(validEvent)) {
      throw new Error('Each capture needs an ID, a malicious or benign label, and timestamped events with IDs, names and principals.')
    }
    if (captures.has(row.id)) throw new Error('The file contains duplicate capture IDs.')
    captures.add(row.id)
    for (const event of row.events) {
      if (seen.has(event.id)) throw new Error('An event ID occurs more than once in the reference data.')
      seen.add(event.id)
    }
  }
  return rows
}

export function incidentEvents(incident) {
  const events = new Map()
  function add(event) {
    if (validEvent(event)) events.set(event.id, event)
  }
  for (const item of incident.evidence) {
    if (item.incidentId !== incident.id) continue
    if (item.source === 'AWS CloudTrail') {
      add({ id: item.raw?.eventID ?? item.alertId, eventName: item.eventName,
        eventTime: item.occurredAt, principal: item.principal })
    } else if (item.source === 'get_related_events') {
      const output = item.raw?.output
      const related = Array.isArray(output?.related_events) ? output.related_events : []
      for (const alert of [output?.alert, ...related]) {
        if (alert?.source !== 'AWS CloudTrail') continue
        add({ id: alert.rawEvent?.eventID ?? alert.alertId, eventName: alert.eventName,
          eventTime: alert.eventTime, principal: alert.principal })
      }
    }
  }
  return [...events.values()]
}

export function recordedSequences(events) {
  const byActor = new Map()
  for (const event of events) {
    if (!byActor.has(event.principal)) byActor.set(event.principal, [])
    byActor.get(event.principal).push(event)
  }
  const found = new Map()
  for (const group of byActor.values()) {
    group.sort((a, b) => Date.parse(a.eventTime) - Date.parse(b.eventTime))
    let tail = []
    for (const [i, event] of group.entries()) {
      const time = Date.parse(event.eventTime)
      if (time === Date.parse(group[i - 1]?.eventTime) || time === Date.parse(group[i + 1]?.eventTime)) {
        tail = []
        continue
      }
      tail = [...tail.slice(-2), event].filter(e => time - Date.parse(e.eventTime) <= hour)
      for (let size = 2; size <= tail.length; size++) {
        const sequence = tail.slice(-size)
        const key = JSON.stringify(sequence.map(e => e.eventName))
        if (!found.has(key)) found.set(key, sequence)
      }
    }
  }
  return found
}

export function compareSequences(current, history) {
  const target = recordedSequences(current)
  if (!target.size) return []
  const eventIds = new Set(current.map(e => e.id))
  const start = current.reduce((min, e) => Math.min(min, Date.parse(e.eventTime)), Infinity)
  const past = history.filter(row => row.events.every(e => !eventIds.has(e.id) && Date.parse(e.eventTime) < start))
  const indexed = past.map(row => {
    const sequences = recordedSequences(row.events)
    const lengths = new Set([...sequences.values()].map(seq => seq.length))
    return { row, sequences, lengths }
  })
  const results = []
  for (const [key, sequence] of target) {
    const totals = { malicious: 0, benign: 0 }
    const matches = []
    for (const { row, sequences, lengths } of indexed) {
      if (!lengths.has(sequence.length)) continue
      totals[row.label]++
      if (sequences.has(key)) matches.push({ id: row.id, label: row.label, events: sequences.get(key) })
    }
    results.push({ key, sequence, totals, matches })
  }
  return results.sort((a, b) => b.sequence.length - a.sequence.length || b.matches.length - a.matches.length)
}
