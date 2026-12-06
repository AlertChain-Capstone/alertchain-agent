// TEMPORARY — internal reference-check view, remove before the final demo.
// Shows a committed snapshot (scripts/eval_snapshot.py) of the labeled attack recordings run
// through the real agent: what each one actually was vs the verdict the agent gave. The data is
// a snapshot, not live, because the recordings live only on a local checkout (data/ is gitignored).
import { DISPOSITIONS, formatDateTime } from './fa2Data'
import snapshot from './evalSnapshot.json'

const DISPLAY = (technique) =>
  technique.replace(/^aws\./, '').replace(/[.-]/g, ' ')

function Verdict({ row }) {
  if (row.agentDisposition) {
    const d = DISPOSITIONS[row.agentDisposition] ?? { label: row.agentDisposition, tone: 'info' }
    return <span className={`fa1-badge fa1-badge-${d.tone}`}>{d.label}</span>
  }
  // No disposition means the run never reached a verdict (escalated or failed).
  const label = row.agentStatus === 'NEEDS_HUMAN_REVIEW' ? 'Needs review' : (row.agentStatus ?? '—')
  return <span className="fa1-badge fa1-badge-warning">{label}</span>
}

export default function EvaluationView() {
  const { rows = [], totals = {}, generatedAt, modelId } = snapshot
  const empty = rows.length === 0

  return (
    <section className="fa1-page fa2-page" id="fa2-content" tabIndex={-1}>
      <div className="fa2-banner fa2-banner-warning" role="status">
        <p><strong>Internal test view</strong> — reference check for the team. Remove before the final demo.</p>
      </div>

      <div className="fa1-detail-title fa2-title">
        <h1>Evaluation</h1>
      </div>
      <p className="fa1-description">
        Each labeled attack recording run through the live agent, compared with the answer key.
        Snapshot, not live — the recordings live only on a local checkout.
      </p>

      {empty ? (
        <section className="fa1-card">
          <h2 className="fa2-eyebrow">No snapshot yet</h2>
          <p className="fa2-summary">
            Run <code>python scripts/eval_snapshot.py --expected-account &lt;id&gt;</code> to generate it.
          </p>
        </section>
      ) : (
        <>
          <div className="fa2-verdict-row" style={{ gap: '1.5rem', margin: '1rem 0' }}>
            <strong style={{ fontSize: '1.4rem' }}>{totals.caught} / {totals.techniques}</strong>
            <span className="fa1-muted">attacks caught (agent said true positive)</span>
            {totals.missed > 0 && (
              <span className="fa1-badge fa1-badge-warning">{totals.missed} not caught</span>
            )}
          </div>

          <section className="fa1-card">
            <table className="fa2-eval-table">
              <thead>
                <tr>
                  <th>Recording</th>
                  <th>MITRE</th>
                  <th>Actually</th>
                  <th>Agent verdict</th>
                  <th>Severity</th>
                  <th>Match</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.technique}>
                    <td>
                      <strong>{DISPLAY(row.technique)}</strong>
                      <br /><span className="fa1-muted">{row.primaryEvent} · {row.principal}</span>
                    </td>
                    <td className="fa1-muted">{(row.mitreTactics ?? []).join(', ') || '—'}</td>
                    <td><span className="fa1-badge fa1-badge-danger">Attack</span></td>
                    <td>{'skipped' in row ? <span className="fa1-muted">{row.skipped}</span> : <Verdict row={row} />}</td>
                    <td className="fa1-muted">{row.agentSeverity ?? '—'}{row.agentConfidence ? ` · ${row.agentConfidence}` : ''}</td>
                    <td>{row.match ? <span className="fa1-badge fa1-badge-success">✓</span> : <span className="fa1-badge fa1-badge-warning">✗</span>}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <p className="fa1-demo">
            {modelId} · generated {generatedAt ? formatDateTime(generatedAt) : '—'}
          </p>
        </>
      )}
    </section>
  )
}
