# Stratus detections & agent evaluation

**Status:** work in progress on branch `feat/stratus-detections`. Not merged.

This document is the handoff for anyone (human or agent) picking this up. It explains what
the work is for, how the pieces fit, how to run them, and what is done vs. still open.

## Why this exists

AlertChain is an AI SOC analyst: CloudTrail activity becomes alerts, and a Bedrock agent
investigates each alert and decides whether it is an incident. Until now the agent was only
exercised against hand-written fake alerts, so we had **no measured idea of how well it
performs on real attack data**.

This work replaces the fake alerts with **real, labeled CloudTrail** from our own AWS sandbox,
generated with [Stratus Red Team](https://stratus-red-team.cloud/) and organised by MITRE
ATT&CK. The deliverable is a repeatable measurement: _the agent catches X% of attacks with Y%
false alarms, broken down by MITRE tactic._ GuardDuty is out of scope.

## The pipeline (data flow)

```
 run_stratus.py        replay.py                     evaluate.py
 (detonate attacks) -> (normalise -> alerts in  ) -> (agent investigates each -> score vs labels)
                       ( DynamoDB; labels aside )
 benign_activity.py -> load_baselines.py
 (normal admin)        (baselines table: "normal" per actor)
```

1. **Capture** real attacks and the CloudTrail they produce (`run_stratus.py`).
2. **Benign activity** gives us "normal" traffic for baselines and false-positive tests
   (`benign_activity.py`).
3. **Detections** (`backend/ingestion/detections.py`) decide which CloudTrail calls become
   alerts, each tagged with its MITRE tactic/technique and a severity. The catalog has two
   layers: a **rule layer** (event -> base severity + MITRE tags) and a **condition layer** that
   inspects the request itself and raises severity when it shows a stronger signal (see below).
4. **Replay** pushes captures through the real ingestion code so they become alerts in DynamoDB;
   the ground-truth answer key is stored **separately** (`replay.py`).
5. **Baselines** (`load_baselines.py` + the DynamoDB table) give `check_actor_baseline` real data.
6. **Evaluate** runs the agent over the alerts and scores it against the labels (`evaluate.py`).

## Account & identities

- AWS Skill Builder sandbox (examples use the placeholder `ACCOUNT_ID`), region **us-east-2**, reached via the
  `alertchain` CLI profile (`aws login --profile alertchain`). It is governed by an Organisation
  SCP that, e.g., denies us-west-2 — some techniques may be partly blocked; denied calls are still
  captured (they carry `errorCode`) and kept as attack samples.
- **`data-pipeline-role`** (created by `scripts/attacker_role.py`) is the simulated-attacker
  identity. Deliberately neutral name — the agent sees the caller ARN in every event, so a name
  like "attacker" would leak the label. Trusted only by the account sign-in role, 1-hour sessions,
  AdministratorAccess (Stratus warmups need it). Attacks run under it so they never share a
  principal with benign activity.

## Keeping the label away from the agent

Ground truth must never reach the agent, or the evaluation is meaningless. Two safeguards:

- **Separate store:** labels go to `data/labels/ground_truth.jsonl` (keyed by alert id), never
  into the alert item. `NormalizedAlert.detection` holds only the *rule* that fired (its MITRE
  tags) plus a factual `signal` describing what the request does (e.g. "Attaches an account-wide
  privileged policy"). Both describe the detector and the request content, never the verdict of
  whether this is a real attack.
- **Scrubbing (in `replay.py`):** before an event is normalised, the `stratus-red-team` user-agent
  marker and any resource names containing it are replaced, and every replayed call (attack and
  benign) is given one neutral user agent, so the SDK used (Stratus's Go vs. our Python) cannot
  betray the label. Each change is recorded in the label row's `scrubbed_fields`.

## Content-aware severity (the condition layer)

The first version scored every alert by its event name alone: every `AttachUserPolicy` was HIGH,
every `CreateAccessKey` MEDIUM. Real SOC detections read the request. Each `Detection` now carries
an ordered tuple of `Condition`s (`detections.py`); `Detection.assess(requestParameters,
userIdentity)` returns the base severity **raised** by the first matching condition, plus the
factual `signal`. Conditions only ever escalate, never lower, and the predicates match the real
request shapes captured in `data/stratus/`:

| Rule | Base | Escalates to | When (signal) |
|------|------|--------------|---------------|
| AttachUserPolicy | HIGH | **CRITICAL** | `policyArn` is AdministratorAccess / PowerUserAccess / IAMFullAccess |
| ModifySnapshotAttribute | HIGH | **CRITICAL** | snapshot shared with another account (`add.items[].userId`) or publicly (`group=all`) |
| PutBucketPolicy | HIGH | **CRITICAL** | an Allow statement grants a wildcard (`*` / `AWS:*`) principal |
| GetParameters | MEDIUM | **HIGH** | `withDecryption=true`, or 5+ names fetched in one call |
| CreateAccessKey | MEDIUM | **HIGH** | key created for a different IAM user than the caller |

This also feeds the agent's report quality: the alert tells the agent *why* it is CRITICAL, so the
verdict can cite "attaches AdministratorAccess" rather than a bare rule name. Covered by
`test_detections.py` (the `assess`/condition tests).

## Correlation: single-event signals -> incidents (the enterprise layer)

A single CloudTrail call is rarely an incident on its own -- a lone `CreateAccessKey`, or one
`ModifySnapshotAttribute`, is routine admin far more often than attack. Real SOC/XDR platforms
(CrowdStrike indicators-of-attack, Wiz toxic combinations, Splunk risk-based alerting) treat each
detection as a low-weight **signal** and raise an **incident** only when several signals from the
same actor line up into a sequence across the MITRE kill chain.

`backend/ingestion/correlation.py` does this:

```
signals (per-event detections) -> correlate() -> incidents
```

- **Groups** signals by actor and **sessionizes** them by time (`DEFAULT_WINDOW`, 1h): activity
  more than a window apart is a separate incident.
- An incident fires only with **>= MIN_SIGNALS (3)** signals spanning **>= MIN_DISTINCT_TACTICS
  (2)** MITRE tactics. A single action, however severe, stays a signal -- it is not escalated alone.
- **Risk-based severity:** each signal contributes points by severity; the sum is multiplied for
  kill-chain breadth and for reaching a late stage (privilege escalation / exfiltration / impact),
  then banded into LOW/MEDIUM/HIGH/CRITICAL. So Discovery -> Credential Access -> Exfiltration
  scores far above its isolated parts.
- Pure and dependency-free, so it runs in the ingestion Lambda (over the actor's recent alerts,
  which the `alertsByPrincipalAndTime` GSI already serves), in `evaluate.py` (prints how many
  signals collapse into how many incidents), and in tests (`test_correlation.py`).

The FA2 **Attack Chain** screen renders the correlated incident: an incident header (severity +
risk meter + actor + tactic progression), MITRE tactics as kill-chain **lanes** in order, and each
signal as a card colored by severity. A lone signal shows an explicit "not correlated as an
incident" state. The JS mirrors the engine's stage order and thresholds (`src/fa2/api.js`
`buildChain`). Open next step if wanted: raise the incident **live** in ingestion (query the actor
GSI on each new alert, upsert an incident when the bar is crossed) -- that touches Jacob's infra.

## Capture detail: attack vs. warmup

Each Stratus technique does a **warmup** (create prerequisites) then a **detonation** (the attack),
seconds apart, both under the attacker role with the `stratus-red-team` user agent. The full chain
is saved to `data/stratus/<technique>.json`, but only the **detonation-window** events are labeled
as the attack in `<technique>.label.json`. Warmup (e.g. `CreateTrail`, `CreateBucket`,
`StartLogging`, plus the SDK's `GetBucket*`/`Describe*` preflight) is setup, not the attack —
labeling it would turn ~30 benign calls into "malicious". The split is at `detonate_start` with no
backward margin (warmup and detonate are ~2s apart). Timestamps are normalised to UTC first
(boto3 can return local-offset times). `run_stratus.py --relabel` recomputes labels from saved
captures without touching AWS.

MITRE: Stratus exposes **tactics** (in the `stratus list` table) but **no technique IDs**. The
technique IDs in the detection catalog are **our** mapping; labels note this in `mitre_source`.

## How to run it end to end

```powershell
# 0. one-time: local test deps, and the attacker role
.\.venv\Scripts\python.exe -m pip install -r backend/requirements-dev.txt
python scripts/attacker_role.py create --expected-account ACCOUNT_ID

# 1. capture attacks (prompts for the account id; ~5-12 min each)
python scripts/run_stratus.py --expected-account ACCOUNT_ID \
    --assume-role arn:aws:iam::ACCOUNT_ID:role/data-pipeline-role

# 2. benign activity: run daily for a few days, then collect
python scripts/benign_activity.py setup   --expected-account ACCOUNT_ID
python scripts/benign_activity.py run      --expected-account ACCOUNT_ID   # repeat
python scripts/benign_activity.py collect  --expected-account ACCOUNT_ID   # 15+ min later

# 3. replay captures into alerts (local Floci DynamoDB by default)
python scripts/replay.py

# 4. build baselines from benign data and load them
python scripts/load_baselines.py

# 5. score the agent
python scripts/evaluate.py --expected-account ACCOUNT_ID
```

Add `--endpoint-url ""` (with `--expected-account`) to any of 3-5 to target the deployed AWS
tables instead of local Floci. Tear down sandbox fixtures when finished:
`benign_activity.py teardown` and `attacker_role.py delete`.

## Data layout (all git-ignored)

```
data/stratus/<technique>.json         full captured CloudTrail (warmup + detonation)
data/stratus/<technique>.label.json   technique, MITRE, windows, attack vs warmup event names
data/benign/<run>.json                benign captures (+ .meta.json with twin mapping)
data/labels/ground_truth.jsonl        the answer key (alert_id -> malicious/benign, technique...)
data/eval/<timestamp>.json            per-alert evaluation results + scores
```

## Tests

`cd backend && ..\.venv\Scripts\python.exe -m pytest` — currently **383 passing**. New coverage:
`test_detections.py` (catalog + template sync), `test_baselines.py` (builder, repo, runtime,
check_actor_baseline), `test_pipeline_scripts.py` (offline capture->alert->score, scrubbing,
timezone split).

## What is done vs. open

Done and committed:
- `.gitignore`, dev deps.
- **Detection catalog: 11 MITRE-tagged rules** covering all 8 techniques' real captured events
  (StopLogging; CreateAccessKey/CreateUser/AttachUserPolicy/CreateLoginProfile;
  GetParameters/DescribeParameters; GetSecretValue/ListSecrets; PutBucketPolicy;
  ModifySnapshotAttribute), kept in sync with `template.yaml` by the test. Alert `detection` field.
- **Content-aware severity (condition layer):** `Detection.assess` raises severity from the
  request content (admin-policy attach, external/public snapshot share, wildcard bucket policy,
  bulk/decrypted SSM reads, access key for another user) and attaches a factual `signal`.
- Baselines table, `DynamoDBActorBaselineRepository`, builder, `build_dynamodb_runtime` wiring.
- **Richer baselines:** `build_baselines` also records per-action counts, regions, and
  days_observed; `check_actor_baseline` takes a `region`, flags unknown region/IP, reports how
  often the actor normally does an action, surfaces recency/volume, and treats a missing baseline
  as its own signal.
- All scripts (`run_stratus`, `attacker_role`, `benign_activity`, `replay`, `load_baselines`,
  `evaluate`) and `build_evaluation_runtime`.

Verified: all 8 techniques captured in the sandbox; relabel splits the real attack action from
warmup/SDK-preflight noise; dry-run replay turns the 39 attack events into 39 correctly-ruled,
scrubbed alerts with labels kept separate.

Sandbox SCP notes: denies `iam:CreateLoginProfile` (so that technique's
detonation is logged as AccessDenied) and `iam:DeleteLoginProfile` (so `stratus cleanup` of the
IAM-user techniques fails -- delete those users via the IAM API and remove the technique's
`~/.stratus-red-team/<technique>` state dir); also denies us-west-2.

## End-to-end results (2026-11-29, 43 alerts: 39 attack + 4 benign twins)

These are historical results reported by the PR author. The local integration review used synthetic fixtures. The original evaluator also counted failed runs as flagged. Strict verdict = agent opened an incident;
flagged = incident OR escalated-to-human (NEEDS_HUMAN_REVIEW).

| Model | Strict TPR | Strict FPR | Flagged TPR | Flagged FPR |
|-------|-----------|-----------|-------------|-------------|
| Nova Micro | 8% (3/39) | 0% | 44% | 25% |
| Nova Pro | 38% (15/39) | 0% | 44% | 25% |
| **Claude Haiku 4.5** | **90% (35/39)** | **0% (0/4)** | 100% | 100% |

Claude Haiku 4.5 strict, by tactic: Persistence 100% (5/5), Exfiltration 100% (2/2),
Credential Access 90% (28/31), Defense Evasion 0% (1 — the single StopLogging escalated).
Cost: 181 Bedrock calls, 3.8M input + 76K output tokens, ~$4 (at an assumed $1/$5 per 1M
in/out — verify current Bedrock Haiku pricing). Model id `us.anthropic.claude-haiku-4-5-20251001-v1:0`.

**Finding:** the model was the bottleneck. Nova (even Pro) mostly escalates to human review
instead of opening an incident (partly its content filter), so strict recall stays low.
**This run opened incidents on 35 of 39 selected malicious alerts and zero of four benign twins** — a clean, large jump, with
rich reports and populated attack chains (see scripts/demo.py). The attacker has no baseline by
design, so `check_actor_baseline` correctly returns "never seen"; benign twins were never turned
into incidents (0% strict FPR). Many Haiku runs still end NEEDS_HUMAN_REVIEW after creating the
incident (final-conclusion JSON doesn't always parse) — a prompt/parsing refinement, not a
detection miss. Raw output: Micro `...T215818Z`, Pro `...T221020Z`, Haiku `...T224304Z`.

Note: a first Haiku run failed 28/43 with ThrottlingException (sandbox Bedrock rate limit);
`evaluate.py` now uses adaptive retries + `--sleep` pacing, after which the run was clean.

Open / next:
- Prompt/parsing tuning so completed investigations emit a valid conclusion (fewer escalations).
- More benign `run` days for a richer baseline, then re-`load_baselines`.

Branch `feat/stratus-detections` is pushed and open as PR #21; not merged to `main`.
