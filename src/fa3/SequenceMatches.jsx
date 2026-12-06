import { useMemo, useRef, useState } from 'react'
import { compareSequences, incidentEvents, readHistory } from './sequenceHistory.js'
import { formatDate } from './fa3Data.js'

const labelNames = { malicious: 'Attack', benign: 'Routine' }

export default function SequenceMatches({ incident, example }) {
  const [showExample, setShowExample] = useState(false)
  const [history, setHistory] = useState(null)
  const [error, setError] = useState('')
  const importVersion = useRef(0)
  const comparison = showExample ? example.history : history?.rows
  const events = useMemo(() => showExample ? example.events : incidentEvents(incident), [example, incident, showExample])
  const results = useMemo(() => compareSequences(events, comparison ?? []), [events, comparison])
  const [selected, setSelected] = useState('')
  const result = results.find(r => r.key === selected) ?? results[0]

  async function loadFile(file) {
    if (!file) return
    const version = ++importVersion.current
    setError('')
    setHistory(null)
    setSelected('')
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('Choose a JSON file smaller than 5 MB.')
      const rows = readHistory(JSON.parse(await file.text()))
      if (version === importVersion.current) setHistory({ rows, name: file.name })
    } catch (err) {
      if (version === importVersion.current) setError(err instanceof SyntaxError ? 'This file is not valid JSON.' : err.message)
    }
  }

  return <section className="fa3-card fa3-sequences" aria-labelledby="sequence-title">
    <h2 id="sequence-title">Have we seen this sequence before?</h2>
    <p>Compare consecutive recorded actions by one actor within an hour.</p>
    {example && <button type="button" onClick={() => { setShowExample(!showExample); setSelected('') }}>
      {showExample ? 'Back to this incident' : 'Try a sample sequence'}
    </button>}
    {showExample ? <p className="fa3-muted">Worked example · fictional incident and six labeled captures.</p>
      : <div className="fa3-sequence-import">
        <label>Reference captures (JSON)<input type="file" accept=".json,application/json"
          onChange={event => loadFile(event.target.files[0])} /></label>
        <small>{history ? `${history.name} · ${history.rows.length} labeled captures` : 'Choose a local reference file to compare earlier captures.'}</small>
      </div>}
    {error && !showExample && <p role="alert" className="fa3-error">{error}</p>}
    {!result ? <p>No ordered pair is available in this incident’s recorded CloudTrail evidence.</p>
      : <>
        <label>Event sequence<select value={result.key} onChange={event => setSelected(event.target.value)}>
          {results.map(row => <option key={row.key} value={row.key}>{row.sequence.map(e => e.eventName).join(' → ')}</option>)}
        </select></label>
        <p className="fa3-muted">{result.sequence[0].principal} · {formatDate(result.sequence[0].eventTime)}</p>
        {comparison && <>
          <div className="fa3-sequence-counts">{Object.entries(labelNames).map(([label, name]) => <div key={label}>
            <span>{name} captures</span>
            <strong>{result.totals[label] ? `${result.matches.filter(m => m.label === label).length} of ${result.totals[label]}` : 'No eligible captures'}</strong>
          </div>)}</div>
          <p className="fa3-muted">Each earlier capture counts once if it has an ordered sequence this long. Counts describe these recordings only.</p>
          {result.matches.length ? <details key={result.key}>
            <summary>View matching sessions ({result.matches.length})</summary>
            {result.matches.map(match => <details key={match.id}>
              <summary>{match.id} · {labelNames[match.label]}</summary>
              <ol>{match.events.map(e => <li key={e.id}><strong>{e.eventName}</strong> · {formatDate(e.eventTime)} · {e.principal} · {e.id}</li>)}</ol>
            </details>)}
          </details> : <p>{result.totals.benign + result.totals.malicious
            ? 'No eligible capture contains this sequence.' : 'No eligible comparison captures yet.'}</p>}
        </>}
      </>}
  </section>
}
