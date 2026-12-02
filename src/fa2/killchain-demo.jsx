// Standalone preview of the enterprise kill-chain Attack Chain screen, rendered with the REAL
// AttackChain component + fromApiInvestigation correlation, fed a realistic multi-signal incident.
// Not part of the app; served by Vite at /killchain-demo.html for a visual demo only.
import { createRoot } from 'react-dom/client'

import '../shared/prototype.css'
import './fa2.css'
import AttackChain from './AttackChain.jsx'
import { fromApiInvestigation } from './api.js'

const ACTOR = 'data-pipeline-role/alertchain-stratus'

function ev(id, name, tactic, techId, technique, severity, min, resource, signal) {
  return {
    alertId: id, eventName: name, principal: ACTOR, resource, severity,
    eventTime: `2026-11-29T17:${String(min).padStart(2, '0')}:00Z`,
    detection: { technique_id: techId, technique, tactic, signal },
  }
}

// One actor, one hour: recon -> steal secrets -> plant creds -> grant admin -> exfil a snapshot.
const alert = ev('AC-9f2a-03', 'GetSecretValue', 'Credential Access', 'T1555.006',
  'Credentials from Password Stores', 'MEDIUM', 2,
  'secret: prod/db-master', 'Reads the plaintext value of a secret.')
const related = [
  ev('AC-9f2a-01', 'ListSecrets', 'Discovery', 'T1526', 'Cloud Service Discovery', 'LOW', 0,
    'Secrets Manager', 'Lists secrets (enumeration).'),
  ev('AC-9f2a-07', 'CreateAccessKey', 'Persistence', 'T1098.001', 'Additional Cloud Credentials',
    'HIGH', 5, 'IAM user: svc-backup', 'Creates access keys for a different IAM user than the caller.'),
  ev('AC-9f2a-09', 'AttachUserPolicy', 'Privilege Escalation', 'T1098.003', 'Additional Cloud Roles',
    'CRITICAL', 7, 'IAM user: svc-backup',
    'Attaches an account-wide privileged policy (AdministratorAccess) to the user.'),
  ev('AC-9f2a-12', 'ModifySnapshotAttribute', 'Exfiltration', 'T1537', 'Transfer Data to Cloud Account',
    'CRITICAL', 10, 'snapshot: snap-097c0c6b', 'Shares the EBS snapshot with another AWS account.'),
]

const apiInv = {
  investigationId: 'INV-demo', alertId: alert.alertId, status: 'COMPLETED', statusReason: null,
  conclusion: null, evidence: [],
  steps: [{
    stepNo: 1, thought: 'Pull the actor’s related events.', toolName: 'get_related_events',
    toolInput: { alert_id: alert.alertId },
    toolOutput: { evidence_id: 'INV-demo-ev-1', summary: 's', data: { alert, related_events: related } },
    timestamp: '2026-11-29T17:12:00Z',
  }],
}

const inv = fromApiInvestigation(apiInv)

createRoot(document.getElementById('root')).render(
  <div className="fa2-page" style={{ maxWidth: 1100, margin: '0 auto', padding: 24 }}>
    <h1 style={{ fontSize: 20, margin: '0 0 4px' }}>AlertChain — Attack Chain (demo)</h1>
    <p className="fa1-muted" style={{ margin: '0 0 16px' }}>
      Correlated incident: 5 signals by one actor across 5 MITRE tactics.
    </p>
    <AttackChain inv={inv} onViewInTrace={() => {}} />
  </div>,
)
