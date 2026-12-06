// FA2 data helpers. FA1 alert fixtures are read here and never modified.
import fa1 from '../mock/fa1.json'
import fa2 from '../mock/fa2.json'
import { assembleChain } from './killchain.js'

export const config = {
  referenceTime: fa2.referenceTime,
  severityThreshold: fa2.severityThreshold,
  reviewThreshold: fa2.confidenceReviewThreshold,
  maxSteps: fa2.maxSteps,
  analystName: fa2.analystName,
  otherAnalystName: fa2.otherAnalystName,
}

export const alerts = fa1.alerts
export const alertById = (id) => alerts.find((alert) => alert.id === id)
// Live investigations can reference alerts that are not in the FA1 fixtures.
export const alertOrPlaceholder = (id) => alertById(id) ?? {
  id, title: '', eventName: '—', principal: '—', resource: '—', severity: '—', occurredAt: null, source: '',
}

const SEVERITY_RANK = { Low: 1, Medium: 2, High: 3, Critical: 4 }
export const isBelowThreshold = (alert) =>
  (SEVERITY_RANK[alert.severity] ?? 0) < SEVERITY_RANK[config.severityThreshold]

export function formatTime(iso) {
  return iso ? new Date(iso).toISOString().slice(11, 16) : '—'
}

export function formatDateTime(iso) {
  return iso ? new Date(iso).toISOString().slice(0, 16).replace('T', ' ') + ' UTC' : '—'
}

// A readable one-line title for an alert: what happened, to what, by whom. The raw alert id is a
// UUID (a stable dedup key, not meant for humans), so the title never leads with it.
export function alertTitle(alert) {
  if (!alert) return 'Alert'
  const event = alert.eventName && alert.eventName !== '—' ? alert.eventName : 'Alert'
  const resource = alert.resource && alert.resource !== '—' ? ` on ${alert.resource}` : ''
  const principal = alert.principal && alert.principal !== '—' ? ` by ${alert.principal}` : ''
  return `${event}${resource}${principal}`
}

// UUID alert ids are long and unreadable; show a short, stable reference instead. Friendly ids
// (e.g. ALT-001) are already short, so they pass through unchanged.
export function shortAlertId(id) {
  if (!id) return '—'
  return /^[0-9a-f]{8}-[0-9a-f]{4}-/i.test(id) ? id.slice(0, 8) : id
}

// Label and colour for an investigation's status chip.
// The agent's verdict classification -> how it reads and the badge colour it gets.
export const DISPOSITIONS = {
  TRUE_POSITIVE: { label: 'True positive', tone: 'danger' },
  FALSE_POSITIVE: { label: 'False positive', tone: 'info' },
  BENIGN: { label: 'Benign', tone: 'success' },
  INCONCLUSIVE: { label: 'Inconclusive', tone: 'warning' },
}

// Reads a disposition off a live (API) conclusion; null when there isn't one.
export function dispositionOf(conclusion) {
  if (!conclusion?.disposition) return null
  return DISPOSITIONS[conclusion.disposition] ?? { label: conclusion.disposition, tone: 'info' }
}

export function statusOf(inv) {
  if (inv.resolution) return { label: `Closed · ${inv.resolution.type}`, tone: inv.resolution.type === 'True positive' ? 'danger' : 'success' }
  if (inv.status === 'paused') return { label: 'Paused', tone: 'warning' }
  if (inv.status === 'review') return { label: 'Needs human review', tone: 'warning' }
  if (inv.status === 'failed') return { label: 'Failed', tone: 'danger' }
  if (inv.status === 'running') {
    const failed = inv.trace.filter((step) => step.failed).length
    return failed ? { label: `Running · ${failed} step failed`, tone: 'warning' } : { label: 'Running', tone: 'info' }
  }
  if (needsReview(inv)) return { label: 'Needs human review', tone: 'warning' }
  // A completed live investigation leads with the agent's verdict, not a bare "Completed".
  const disposition = dispositionOf(inv.conclusion)
  if (disposition) return disposition
  if (inv.source === 'api') return { label: 'Completed', tone: 'success' }
  return { label: 'Investigation done · Alert open', tone: 'info' }
}

export function needsReview(investigation) {
  return investigation.status === 'done' && investigation.confidence < config.reviewThreshold
}

const TECHNIQUES = {
  PutBucketPolicy: 'T1530 Data from Cloud Storage',
  CreateAccessKey: 'T1098.001 Additional Cloud Credentials',
  StopLogging: 'T1562.008 Disable or Modify Cloud Logs',
  DeleteTrail: 'T1562.008 Disable or Modify Cloud Logs',
  AttachUserPolicy: 'T1098 Account Manipulation',
  ConsoleLogin: 'T1110 Brute Force',
  'UnauthorizedAccess:EC2/SSHBruteForce': 'T1110 Brute Force',
  'Recon:IAMUser/UserPermissions': 'T1087.004 Cloud Account Discovery',
  'UnauthorizedAccess:IAMUser/InstanceCredentialExfiltration.OutsideAWS': 'T1078.004 Valid Accounts: Cloud Accounts',
}

// The MITRE tactic the alert's own event belongs to (used to anchor the kill chain).
const SEV_UP = { Low: 'LOW', Medium: 'MEDIUM', High: 'HIGH', Critical: 'CRITICAL' }
const TACTIC_BY_EVENT = {
  StopLogging: 'Defense Evasion', DeleteTrail: 'Defense Evasion',
  CreateAccessKey: 'Persistence', CreateUser: 'Persistence', CreateLoginProfile: 'Persistence',
  AttachUserPolicy: 'Privilege Escalation',
  PutBucketPolicy: 'Exfiltration', ModifySnapshotAttribute: 'Exfiltration',
  GetSecretValue: 'Credential Access', GetParameters: 'Credential Access', ConsoleLogin: 'Credential Access',
  'UnauthorizedAccess:IAMUser/InstanceCredentialExfiltration.OutsideAWS': 'Credential Access',
  'UnauthorizedAccess:EC2/SSHBruteForce': 'Credential Access',
  'Recon:IAMUser/UserPermissions': 'Discovery',
  DescribeParameters: 'Discovery', ListSecrets: 'Discovery',
}
// Plausible earlier signals by the same actor that the agent correlates ahead of the alert.
const PRECURSORS = [
  { event: 'DescribeParameters', tactic: 'Discovery', technique: 'T1526 Cloud Service Discovery', severity: 'LOW', resource: 'SSM Parameter Store', min: 14, signal: 'Lists parameter names (enumeration).' },
  { event: 'GetSecretValue', tactic: 'Credential Access', technique: 'T1555.006 Cloud Secrets', severity: 'MEDIUM', resource: 'secret: prod/db-master', min: 9, signal: 'Reads the plaintext value of a secret.' },
  { event: 'CreateAccessKey', tactic: 'Persistence', technique: 'T1098.001 Additional Cloud Credentials', severity: 'HIGH', resource: 'IAM user: svc-backup', min: 4, signal: 'Creates access keys for a different IAM user than the caller.' },
]

// Synthesize the correlated kill chain for a mock investigation: a few earlier signals by the
// same actor leading up to the alert, scored as an incident (mirrors the live view's buildChain).
export function buildMockChain(alert) {
  if (!alert || !alert.occurredAt) return assembleChain([])
  const base = new Date(alert.occurredAt)
  const iso = (min) => new Date(base.getTime() - min * 60000).toISOString()
  const alertTactic = TACTIC_BY_EVENT[alert.eventName] ?? 'Defense Evasion'
  const actor = alert.principal
  const preNodes = PRECURSORS
    .filter((p) => p.tactic !== alertTactic && p.event !== alert.eventName)
    .map((p, i) => ({
      id: `S${i + 1}`, alertId: `${alert.id}·s${i + 1}`, time: formatTime(iso(p.min)),
      date: iso(p.min).slice(0, 10), event: p.event, principal: actor, resource: p.resource,
      severity: p.severity, tactic: p.tactic, technique: p.technique, signal: p.signal,
      why: `Same actor (${actor}) shortly before the alert — ${p.tactic}.`, evidence: null, traceStep: null,
    }))
  const alertNode = {
    id: 'N1', alertId: alert.id, time: formatTime(alert.occurredAt),
    date: String(alert.occurredAt).slice(0, 10), event: alert.eventName, principal: actor,
    resource: alert.resource, severity: SEV_UP[alert.severity] ?? 'MEDIUM', tactic: alertTactic,
    technique: TECHNIQUES[alert.eventName] ?? null, signal: alert.summary ?? null,
    why: 'The alert under investigation.', evidence: 'E1', traceStep: 2,
  }
  const nodes = [...preNodes, alertNode]
  return assembleChain(nodes, { window: `${nodes[0].time} → ${alertNode.time} UTC, ${alertNode.date}` })
}

const NEXT_STEPS = {
  PutBucketPolicy: (alert) => [
    { text: `Remove any public access from ${alert.resource}`, action: { kind: 'copy', label: 'Copy CLI command', value: `aws s3api delete-bucket-policy --bucket ${alert.resource}` } },
    { text: `Ask ${alert.principal} whether the policy change was planned`, action: { kind: 'copy', label: 'Copy message', value: `Hi ${alert.principal} – did you plan the bucket policy change on ${alert.resource}? AlertChain flagged it.` } },
    { text: `Review what ${alert.principal} did today`, action: { kind: 'trace', label: 'Open filtered trace', filter: alert.principal } },
  ],
  CreateAccessKey: (alert) => [
    { text: `Confirm ${alert.principal} created the new key on purpose`, action: { kind: 'copy', label: 'Copy message', value: `Hi ${alert.principal} – did you create access key ${alert.accessKeyId} today?` } },
    { text: `If not, deactivate key ${alert.accessKeyId}`, action: { kind: 'copy', label: 'Copy CLI command', value: `aws iam update-access-key --user-name ${alert.principal} --access-key-id ${alert.accessKeyId} --status Inactive` } },
    { text: `Review what ${alert.sourceIp ?? 'the same IP'} did after the key was created`, action: { kind: 'trace', label: 'Open filtered trace', filter: alert.sourceIp ?? alert.principal } },
  ],
}

function defaultNextSteps(alert) {
  return [
    { text: `Confirm with the owner of ${alert.principal} that this activity was expected`, action: { kind: 'copy', label: 'Copy message', value: `Hi – AlertChain flagged ${alert.eventName} by ${alert.principal} (${alert.id}). Was this expected?` } },
    { text: `Review everything ${alert.principal} did in the last 24 hours`, action: { kind: 'trace', label: 'Open filtered trace', filter: alert.principal } },
    { text: `If it was not expected, revoke active sessions for ${alert.principal}`, action: { kind: 'copy', label: 'Copy CLI command', value: `aws iam put-role-policy --role-name ${alert.principal} --policy-name AWSRevokeOlderSessions --policy-document file://revoke.json` } },
  ]
}

// Steps a simulated investigation adds one at a time. `kind` marks where the
// Bedrock (paused) and CloudTrail (failed step) demo scenarios take effect.
export function buildRunPlan(alert) {
  const t = formatTime(alert.occurredAt)
  const steps = [
    { kind: 'bedrock', decision: 'Plan the first check', why: 'Amazon Bedrock decides what to look at first.', tool: 'Amazon Bedrock', query: `plan(alert=${alert.id})`, result: `Start with the principal's recent CloudTrail activity.`, evidence: [] },
    { kind: 'cloudtrail', decision: `Find everything ${alert.principal} did around ${t}`, why: 'Related calls show what else the principal touched.', tool: 'AWS CloudTrail', query: `LookupEvents Username=${alert.principal}, last 24 hours`, result: `5 events, including ${alert.eventName} at ${t}.`, evidence: ['E1'], links: [{ label: `${alert.id} ${alert.eventName} event`, alertId: alert.id, available: alert.rawEvent != null }] },
    { kind: 'baseline', decision: `Check whether ${alert.principal} normally does this`, why: 'A first-time action is more suspicious.', tool: 'AWS CloudTrail', query: `LookupEvents Username=${alert.principal} EventName=${alert.eventName}, last 90 days`, result: '0 earlier events in 90 days.', evidence: ['E2'] },
    { kind: 'guardduty', decision: 'Check GuardDuty findings in the same window', why: 'GuardDuty may have seen related behaviour.', tool: 'Amazon GuardDuty', query: 'ListFindings, last 24 hours', result: 'No related findings.', evidence: [] },
    { kind: 'correlate', decision: 'Link the events into an attack chain', why: 'Correlate anything related within 24 h.', tool: 'Correlation rules', query: 'correlate(E1, E2, window=24h)', result: 'Linked the related events into a kill chain across multiple MITRE tactics.', evidence: ['E1'] },
    { kind: 'verdict', decision: 'Write the verdict and next steps', why: 'The analyst needs a decision and concrete actions.', tool: 'Amazon Bedrock', query: 'summarize(evidence=E1–E2)', result: '', evidence: ['E1', 'E2'] },
  ]
  const evidenceByStep = {
    cloudtrail: { id: 'E1', alertId: alert.id, text: `${alert.id} · ${alert.eventName} by ${alert.principal} · ${t}`, source: alert.source.replace('Amazon ', '').replace('AWS ', '') },
    baseline: { id: 'E2', alertId: null, text: `Baseline · ${alert.principal} has not done ${alert.eventName} in 90 days`, source: 'Baseline' },
  }
  const high = alert.severity === 'High'
  const final = {
    verdict: high ? 'Likely malicious' : 'Suspicious',
    confidence: high ? 81 : 74,
    summary: `${alert.summary} ${alert.principal} has not done this in the last 90 days and no related activity explains it (E1, E2).`,
    nextSteps: (NEXT_STEPS[alert.eventName] ?? defaultNextSteps)(alert).map((step, i) => ({ id: `NS${i + 1}`, ...step })),
  }
  steps[5].result = `${final.verdict}, confidence ${final.confidence}%. ${final.nextSteps.length} next steps.`
  const node = {
    id: 'N1', alertId: alert.id, time: t, event: alert.eventName, principal: alert.principal,
    resource: alert.resource, technique: TECHNIQUES[alert.eventName] ?? null, evidence: 'E1', traceStep: 2,
    why: `This is the only event linked to ${alert.id} so far.`,
  }
  return { steps, evidenceByStep, final, node }
}

function hydrate(raw) {
  if (raw.status !== 'running') {
    return {
      ...raw, chain: buildMockChain(alertById(raw.alertId)),
      ticks: Object.fromEntries((raw.resolution?.done ?? []).map((id) => [id, 'done'])),
      skipReasons: raw.resolution?.skipped ?? {},
    }
  }
  const alert = alertById(raw.alertId)
  const plan = buildRunPlan(alert)
  // INV-003 is already partway through when the demo opens.
  const done = 2
  return {
    ...raw, plan, cursor: done, scenario: 'normal', holdUntilOpened: true,
    trace: plan.steps.slice(0, done).map((step, i) => ({ ...step, n: i + 1 })),
    evidence: [plan.evidenceByStep.cloudtrail],
    nextSteps: [], ticks: {}, skipReasons: {},
    chain: buildMockChain(alert),
  }
}

export function initialInvestigations() {
  return fa2.investigations.map(hydrate)
}

export function newInvestigation(alert, id, scenario) {
  const plan = buildRunPlan(alert)
  return {
    id, alertId: alert.id, incidentId: null, status: scenario === 'bedrock' ? 'paused' : 'running',
    startedAt: config.referenceTime, finishedAt: null, plan, cursor: 0, scenario,
    trace: [], evidence: [], nextSteps: [], ticks: {}, skipReasons: {},
    chain: assembleChain([]),
  }
}

// Advance a running investigation by one reasoning step.
export function advance(inv) {
  if (inv.status !== 'running') return inv
  const step = inv.plan.steps[inv.cursor]
  const n = inv.trace.length + 1
  const failed = inv.scenario === 'cloudtrail' && step.kind === 'cloudtrail'
  const traced = failed
    ? { ...step, n, failed: true, result: 'AccessDenied – the agent is not allowed to call cloudtrail:LookupEvents.', evidence: [], links: [] }
    : { ...step, n }
  const next = { ...inv, cursor: inv.cursor + 1, trace: [...inv.trace, traced] }
  const ev = !failed && inv.plan.evidenceByStep[step.kind]
  if (ev) next.evidence = [...inv.evidence, ev]
  // When the CloudTrail lookup succeeds, the related events become a correlated kill chain.
  if (step.kind === 'cloudtrail' && !failed) next.chain = buildMockChain(alertById(inv.alertId))
  if (step.kind === 'verdict') {
    Object.assign(next, inv.plan.final, { status: 'done', finishedAt: config.referenceTime })
    if (inv.trace.some((s) => s.failed)) {
      next.confidence = Math.max(60, next.confidence - 8)
      next.summary = next.summary.replace('(E1, E2)', '(E2 – the CloudTrail query in step 2 failed, so the agent is less sure)')
    }
  }
  return next
}
