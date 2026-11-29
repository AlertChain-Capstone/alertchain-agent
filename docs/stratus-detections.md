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
   alerts, each tagged with its MITRE tactic/technique and a severity.
4. **Replay** pushes captures through the real ingestion code so they become alerts in DynamoDB;
   the ground-truth answer key is stored **separately** (`replay.py`).
5. **Baselines** (`load_baselines.py` + the DynamoDB table) give `check_actor_baseline` real data.
6. **Evaluate** runs the agent over the alerts and scores it against the labels (`evaluate.py`).

## Account & identities

- Sandbox AWS account **281466185607** (AWS Skill Builder), region **us-east-2**, reached via the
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
  tags), which describes the detector, not the verdict.
- **Scrubbing (in `replay.py`):** before an event is normalised, the `stratus-red-team` user-agent
  marker and any resource names containing it are replaced, and every replayed call (attack and
  benign) is given one neutral user agent, so the SDK used (Stratus's Go vs. our Python) cannot
  betray the label. Each change is recorded in the label row's `scrubbed_fields`.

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
python scripts/attacker_role.py create --expected-account 281466185607

# 1. capture attacks (prompts for the account id; ~5-12 min each)
python scripts/run_stratus.py --expected-account 281466185607 \
    --assume-role arn:aws:iam::281466185607:role/data-pipeline-role

# 2. benign activity: run daily for a few days, then collect
python scripts/benign_activity.py setup   --expected-account 281466185607
python scripts/benign_activity.py run      --expected-account 281466185607   # repeat
python scripts/benign_activity.py collect  --expected-account 281466185607   # 15+ min later

# 3. replay captures into alerts (local Floci DynamoDB by default)
python scripts/replay.py

# 4. build baselines from benign data and load them
python scripts/load_baselines.py

# 5. score the agent
python scripts/evaluate.py --expected-account 281466185607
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

Sandbox SCP notes (account 281466185607): denies `iam:CreateLoginProfile` (so that technique's
detonation is logged as AccessDenied) and `iam:DeleteLoginProfile` (so `stratus cleanup` of the
IAM-user techniques fails -- delete those users via the IAM API and remove the technique's
`~/.stratus-red-team/<technique>` state dir); also denies us-west-2.

## End-to-end results (2026-11-29, 43 alerts: 39 attack + 4 benign twins)

Non-deterministic (LLM); indicative, not fixed. Strict verdict = agent opened an incident;
flagged = incident OR escalated-to-human (NEEDS_HUMAN_REVIEW).

| Model | Strict TPR | Strict FPR | Flagged TPR | Flagged FPR | Escalations |
|-------|-----------|-----------|-------------|-------------|-------------|
| Nova Micro | 8% (3/39) | 0% | 44% (17/39) | 25% (1/4) | 13/43 |
| **Nova Pro** | **38% (15/39)** | **0%** | 44% (17/39) | 25% (1/4) | 5/43 |

Nova Pro, strict, by tactic: Defense Evasion 100% (1/1), Persistence 60% (3/5),
Exfiltration 50% (1/2), Credential Access 32% (10/31).

**Finding:** the model was the bottleneck. Nova Micro mostly escalates to human review instead
of opening an incident (partly its content filter blocking the final answer on attack text), so
strict recall is only 8%. Nova Pro escalates far less (5 vs 13) and **nearly 5x's strict recall
(8% -> 38%) with FPR still 0%**. The attacker has no baseline by design, so
`check_actor_baseline` correctly returns "never seen" for attacks; benign twins (same actor as
the baseline) were almost never flagged. Raw per-alert output: `data/eval/<timestamp>.json`
(Micro `...T215818Z`, Pro `...T221020Z`). Next lever: a Claude model (not enabled in this
sandbox) and prompt tuning.

Open / next:
- More benign `run` days for a richer baseline, then re-`load_baselines`.
- Enable a Claude model in Bedrock and re-run `evaluate.py --model-id ...` to compare.

Branch `feat/stratus-detections` is pushed and open as PR #21; not merged to `main`.
