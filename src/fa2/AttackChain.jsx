import { useState } from 'react'

const SEV_LABEL = { CRITICAL: 'Critical', HIGH: 'High', MEDIUM: 'Medium', LOW: 'Low' }

// A simple 0..200 risk meter (200 maps to a full bar); mirrors the engine's risk bands.
function RiskMeter({ score, severity }) {
  const pct = Math.max(6, Math.min(100, Math.round((score / 200) * 100)))
  return (
    <div className="fa2-risk">
      <div className="fa2-risk-track">
        <div className={`fa2-risk-fill fa2-risk-${severity.toLowerCase()}`} style={{ width: `${pct}%` }} />
      </div>
      <span className="fa2-risk-score">Risk {score}</span>
    </div>
  )
}

function IncidentHeader({ incident, window }) {
  if (!incident) return null
  if (!incident.isIncident) {
    const n = incident.signalCount
    return (
      <div className="fa2-incident fa2-incident-none">
        <p className="fa2-eyebrow">Correlation</p>
        <h2 id="fa2-chain-title">{n} isolated signal{n === 1 ? '' : 's'} — not correlated as an incident</h2>
        <p className="fa1-muted">
          AlertChain raises an incident only when ≥3 signals span ≥2 MITRE tactics for one actor.
          A single action (one CreateAccessKey, one snapshot share) is kept as a low-weight signal
          for context, not escalated into an alert on its own.
        </p>
      </div>
    )
  }
  return (
    <div className={`fa2-incident fa2-incident-${incident.severity.toLowerCase()}`}>
      <div className="fa2-incident-top">
        <span className={`fa2-sev-badge fa2-sev-${incident.severity.toLowerCase()}`}>
          {SEV_LABEL[incident.severity] ?? incident.severity}
        </span>
        <h2 id="fa2-chain-title">Incident · {incident.tactics.join(' → ')}</h2>
      </div>
      <p className="fa1-muted">
        Actor <strong>{incident.actor}</strong> · {incident.signalCount} correlated signals across{' '}
        {incident.tactics.length} MITRE tactic{incident.tactics.length === 1 ? '' : 's'} · {window}
      </p>
      <RiskMeter score={incident.riskScore} severity={incident.severity} />
    </div>
  )
}

export default function AttackChain({ inv, onViewInTrace }) {
  const chain = inv.chain ?? { window: '', nodes: [], edges: [], lanes: [], incident: null }
  const { lanes = [], nodes = [], incident } = chain
  const [selectedId, setSelectedId] = useState(
    nodes.find((n) => n.alertId === inv.alertId)?.id ?? nodes[0]?.id ?? null)
  const selected = nodes.find((n) => n.id === selectedId) ?? nodes.at(-1) ?? null

  return (
    <div className="fa2-chain-layout">
      <section className="fa1-card fa2-chain-card" aria-labelledby="fa2-chain-title">
        <IncidentHeader incident={incident} window={chain.window} />

        {nodes.length === 0 ? (
          <p className="fa2-chain-empty">No signals linked yet. The first node appears when the agent finds the alert's event.</p>
        ) : (
          <div className="fa2-killchain" role="list" aria-label="Attack chain by MITRE tactic, in kill-chain order">
            {lanes.map((lane, i) => (
              <div key={lane.tactic} className="fa2-lane-wrap" role="presentation">
                {i > 0 && <span className="fa2-arrow" aria-hidden="true">→</span>}
                <div className="fa2-lane" role="listitem">
                  <div className="fa2-lane-head">
                    <span className="fa2-stage-badge">{lane.stage}</span>
                    <strong>{lane.tactic}</strong>
                  </div>
                  <div className="fa2-lane-signals">
                    {lane.nodes.map((node) => (
                      <button
                        key={node.id}
                        type="button"
                        className={`fa2-signal fa2-sev-border-${(node.severity ?? 'none').toLowerCase()}${selected?.id === node.id ? ' fa2-signal-selected' : ''}`}
                        aria-pressed={selected?.id === node.id}
                        onClick={() => setSelectedId(node.id)}
                      >
                        <span className="fa2-signal-top">
                          <span className="fa1-muted">{node.time}</span>
                          {node.severity && (
                            <span className={`fa2-sev-pill fa2-sev-${node.severity.toLowerCase()}`}>
                              {SEV_LABEL[node.severity] ?? node.severity}
                            </span>
                          )}
                        </span>
                        <strong>{node.event}</strong>
                        <span className="fa1-muted">{node.principal}</span>
                        {node.technique
                          ? <span className="fa2-technique">{node.technique}</span>
                          : <span className="fa2-warning-text">Technique: could not be mapped</span>}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
        {nodes.length === 1 && (
          <p className="fa2-chain-note">Only one signal is linked to this alert. A kill chain needs several linked signals across tactics.</p>
        )}
        <p className="fa1-muted">Lanes are MITRE ATT&amp;CK tactics in kill-chain order · select a signal for detail</p>
      </section>

      <aside className="fa1-card fa2-node-details" aria-labelledby="fa2-node-title">
        <p className="fa2-eyebrow">Selected signal</p>
        {selected ? (
          <>
            <h2 id="fa2-node-title">{selected.event}{selected.alertId ? ` · ${selected.alertId}` : ''}</h2>
            <dl className="fa2-node-fields">
              <dt>Time</dt><dd>{selected.date ? `${selected.date} ` : ''}{selected.time} UTC</dd>
              <dt>Severity</dt><dd>{selected.severity ? (SEV_LABEL[selected.severity] ?? selected.severity) : '—'}</dd>
              <dt>Tactic</dt><dd>{selected.tactic ?? '—'}</dd>
              <dt>Technique</dt><dd>{selected.technique ?? <span className="fa2-warning-text">Could not be mapped – the event did not match a known MITRE ATT&amp;CK technique.</span>}</dd>
              <dt>Principal</dt><dd>{selected.principal}</dd>
              <dt>Resource</dt><dd>{selected.resource}</dd>
              {selected.signal && (<><dt>Signal</dt><dd>{selected.signal}</dd></>)}
              <dt>Why it is linked</dt><dd>{selected.why}</dd>
            </dl>
            {selected.evidence && <p className="fa2-node-evidence">Evidence: {selected.evidence}</p>}
            {selected.traceStep && (
              <button type="button" onClick={() => onViewInTrace(selected.traceStep)}>View in reasoning trace (step {selected.traceStep})</button>
            )}
          </>
        ) : (
          <h2 id="fa2-node-title">No signal selected</h2>
        )}
      </aside>
    </div>
  )
}
