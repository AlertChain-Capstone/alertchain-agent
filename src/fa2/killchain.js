// Kill-chain scoring shared by the live view (api.js buildChain) and the mock data (fa2Data.js).
// Mirrors backend/ingestion/correlation.py: a lone event is a weak signal; an incident needs
// several signals spanning several MITRE tactics for one actor, scored by risk.
export const KILL_CHAIN_STAGES = {
  Discovery: 0, 'Credential Access': 1, 'Defense Evasion': 2, Persistence: 3,
  'Privilege Escalation': 4, 'Lateral Movement': 5, Collection: 6, Exfiltration: 7, Impact: 8,
}
export const LATE_STAGES = new Set(['Privilege Escalation', 'Exfiltration', 'Impact'])
const SEVERITY_POINTS = { LOW: 5, MEDIUM: 15, HIGH: 40, CRITICAL: 80 }
export const MIN_INCIDENT_SIGNALS = 3
export const MIN_INCIDENT_TACTICS = 2

export function stageRank(tactic) {
  return tactic in KILL_CHAIN_STAGES ? KILL_CHAIN_STAGES[tactic] : Object.keys(KILL_CHAIN_STAGES).length
}

// Risk-based score + severity band for a set of signal nodes (mirrors _risk_score / _risk_severity).
export function scoreIncident(nodes, tactics) {
  const base = nodes.reduce((sum, n) => sum + (SEVERITY_POINTS[n.severity] ?? 0), 0)
  const late = tactics.some((t) => LATE_STAGES.has(t))
  const risk = Math.round(base * (1 + 0.25 * (tactics.length - 1) + (late ? 0.5 : 0)))
  let severity = 'LOW'
  if (risk >= 160 || (late && tactics.length >= 3)) severity = 'CRITICAL'
  else if (risk >= 80) severity = 'HIGH'
  else if (risk >= 40) severity = 'MEDIUM'
  return { risk, severity, late }
}

// Group time-ordered signal nodes into kill-chain lanes and score them as an incident.
// Expects nodes already in time order; each node carries { id, tactic, severity, principal }.
export function assembleChain(nodes, { window = '' } = {}) {
  const tactics = [...new Set(nodes.map((n) => n.tactic).filter(Boolean))]
    .sort((a, b) => stageRank(a) - stageRank(b))
  const lanes = tactics.map((tactic) => ({
    tactic,
    stage: stageRank(tactic) + 1,
    nodes: nodes.filter((n) => n.tactic === tactic),
  }))
  const edges = nodes.slice(1).map((n, i) => [nodes[i].id, n.id])
  const isIncident = nodes.length >= MIN_INCIDENT_SIGNALS && tactics.length >= MIN_INCIDENT_TACTICS
  const { risk, severity } = nodes.length ? scoreIncident(nodes, tactics) : { risk: 0, severity: 'LOW' }
  const incident = nodes.length
    ? { isIncident, actor: nodes[0].principal, riskScore: risk, severity, tactics, signalCount: nodes.length }
    : null
  return { window, nodes, edges, lanes, incident }
}
