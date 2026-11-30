# PR #21 follow-up integration review

Verified November 29, 2026. PR #20 is now merged into main. PR #21 remains open against main on `feat/stratus-detections`. Its fetched head matches the earlier review exactly. The follow-up branch is `followup/pr21-main-integration` in the local worktree `test-results/pr21-followup`.

## Exact versions tested

| Revision | Commit |
| --- | --- |
| PR #21, first parent of the follow-up | `42e6686ac635b912ab3de22a17e9c88d0b26d991` |
| Fetched origin/main, second parent and GitHub merge of PR #20 | `58266a6b20d7be39857aaccf84fd81e216b2ebdd` |
| PR #20 head included in main | `57ec72fd7f2061a98cdaa162d26f84549d22443c` |
| Follow-up local merge | `c27880468a464a63d668428149876c3c8b77285e` |
| Earlier reviewed local merge on integration/pr20-pr21 | `4a24fa58610f6e3091773c38721af2c3cdd5b32c` |

The branch started at the fetched PR #21 head and merged origin/main. The only conflict was in template.yaml. The resolved Lambda environment retains both `BEDROCK_MODEL_ID: !Ref BedrockModelId` and `BASELINES_TABLE_NAME: !Ref BaselinesTable`. The resolved merge tree was identical to the earlier local merge tree. All 19 tracked working-file edits were then copied from the review worktree and checked byte for byte. That worktree and its original report remain intact.

All checks below used the new branch with those 19 uncommitted edits. Their patch SHA-256 is `bf4a0a9dcfd685dc4e4f6b4e238dc56ca25dd3da2c6f06fed01c624049aa28cf`, computed over `git diff --binary --full-index --no-ext-diff HEAD` written directly by Git. The patch excludes this untracked report and ignored dependencies and test outputs.

## Integration fixes

- Deployment snapshots discover every stack-owned DynamoDB table by physical ID and require the four original logical tables. A legacy stack can acquire the fifth table, and subsequent deployments check its rows too. The change-set removal/replacement refusal, physical-ID checks and full-record comparison still run. The SAM translation test requires the exact five tables.
- The EventBridge pattern and catalog agree on all 11 service/action combinations. The normalizer continues to reject arrays in legacy scalar resource fields and accepts lists for SSM parameter names. GuardDuty uses its existing normalizer.
- Replay keeps the answer key separately, strips known top-level evaluation annotations and neutralizes recognizable tooling markers in nested keys and values. Conflicting sanitized keys and markers in protected identity fields cause replay errors. Detector MITRE tags come from the catalog lookup on source, eventSource and eventName. The model starts with the alert ID. Tool results carry the stored event and same-principal neighbors. Synthetic pipeline tests inspect model requests. Nothing here certifies arbitrary unseen captures as label-free.
- The baseline builder and normalizer share caller-name extraction, including assumed-role issuer handling. The runtime uses the configured table and retains the empty-store fallback for older environments. Baselines compare actor familiarity, IP, action and region. Name-only matching can conflate principals if records from multiple accounts share a dataset.
- A structured verdict must cite evidence explicitly at the top level or in a stage. A missing citation cannot silently select everything gathered. The orchestrator validates the tool inputs locally, checks referenced IDs against the investigation and escalates rejected verdicts. ID ownership alone does not establish that evidence supports a particular claim. The text fallback retains JSON parsing and one repair opportunity, now subject to the same ten-call and 110-second limiter. A call already in flight can outlast the checked deadline.
- The optional Vite proxy requires the stack-owned origin and uses the `/api` prefix. The website build uses its configured API URL directly. Lint passes with the Node process import. Updated startup guidance describes both proxy and baseline behavior.
- The evaluator now credits a flagged verdict for a created incident or human-review escalation. A failed run alone previously counted as a positive. The original historical figures have not been recomputed. Sandbox account numbers in PR #21 examples were replaced with a placeholder.

## Offline checks

| Command (from the integration worktree) | Result |
| --- | --- |
| `python -B -m pytest backend/tests scripts/tests/test_floci_deployment.py -q -p no:cacheprovider` | 414 passed, eight subtests passed, one Starlette/httpx deprecation warning. Includes 12 Floci deployment-helper tests. Used the existing verification venv and PyYAML from the installed SAM runtime. |
| `sam validate --lint --template-file template.yaml` | Passed with telemetry disabled and local metadata access. |
| SAM runtime Python, `-B scripts/tests/test-bedrock-model-template.py` | One translation and model/IAM contract test passed. |
| `npm test`, `npm run lint`, `npm run build` | 37 unit tests passed, lint clean, production build succeeded. |
| `npm run test:e2e`, `npm run test:fa1-live` with Edge | 11 mock-browser tests and 21 intercepted-HTTP tests passed. |
| `git diff --check` | Passed. |

The no-change case on a healthy CREATE_COMPLETE stack was exercised offline through deploy(). Fake Bedrock turns exercised valid stage citations, unknown evidence, missing evidence, parser repair and limit exhaustion. These checks validate control flow and persistence contracts without measuring inference quality.

## Running Floci on the follow-up

The existing Floci 2.4.0 stack and volume served all live checks. Service operations used explicit local endpoints and dummy credentials. The packaged backend used the previously installed vendored dependencies.

| Check | Result |
| --- | --- |
| `python -B scripts/floci-j11.py deploy --origin http://127.0.0.1:5182` | The change set modified BackendFunction in place. The stack reached UPDATE_COMPLETE, kept all five table identities and passed the full-row preservation check. Health returned 200 and the allowed development origin passed preflight. |
| `scripts/deploy-floci-frontend.ps1` and Vite proxy | Rebuilt and uploaded the live frontend to the existing Floci website. Website-origin preflight passed. A separate HTTP request through Vite at /api/health reached the stack and returned ok. |
| Synthetic baseline and event probe | Ran the preserved `../pr20-pr21/test-results/probe.py` with the follow-up worktree as its working directory so imports and fixtures came from the tested version. An inserted baseline was found by actor. Known, unknown and differing IP/action/region checks passed. GetParameters and ListSecrets passed EventBridge delivery, DynamoDB rule metadata, API/raw equality and duplicate checks. |
| `python -B scripts/floci-j11.py verify --origin http://127.0.0.1:5182` | GuardDuty, CreateAccessKey and StopLogging passed ingestion and duplicate redelivery. API paging, filters, raw details, missing and invalid queries, association states and CORS passed. The helper removed only its own temporary association records. |
| `node scripts/verify-floci-browser.mjs --investigate` | Edge paged all 35 stored alerts. No failed requests, console errors or browser errors occurred. The API accepted a new investigation (202) and the local model stub finished in NEEDS_HUMAN_REVIEW with zero evidence records. |
| Final independent data check | Compared full row values against the snapshot taken before deployment. All 42 original rows survived across five tables. The original incident still resolved both cited evidence records. |

| Local table | Before | After |
| --- | ---: | ---: |
| Alerts | 30 | 35 |
| Baselines | 2 | 3 |
| Evidence | 3 | 3 |
| Incidents | 1 | 1 |
| Investigations | 6 | 7 |

The five synthetic alerts, one baseline and one stub investigation remain in local storage. The browser evidence is under the ignored `test-results/integration/integration-6b78e5fd-b483-495b-b296-dc3e5d22bbc1` directory in the follow-up worktree.

## Model and evaluation limits

The deployed Lambda environment showed `us.amazon.nova-micro-v1:0` in `us-east-2` with `BEDROCK_ENDPOINT_URL=http://host.docker.internal:4566`. The template, Floci helper, SDK settings, standalone spike, demo and evaluator all default to that Micro ID. The SAM role grants InvokeModel for the Micro profile and the Micro foundation model in us-east-1, us-east-2 and us-west-2. The local real-profile deployment guard rejects US/EU/APAC/global model profiles before credential export and rejects bare Micro. The review leaves those restrictions and IAM scope intact.

PR #21 reports a historical Haiku 4.5 run with `us.anthropic.claude-haiku-4-5-20251001-v1:0`. Demo and evaluation can select a model explicitly and use a real profile-backed Bedrock client. Giving evaluation a local DynamoDB endpoint only localizes storage. Its adaptive retries can make additional service requests. The credential-provisioning and Lambda credential-injection scripts are outside the supported stub workflow. No credentials were created or exported, and no paid inference, AWS activity generation or attack execution was performed. Actual Nova Micro inference remains unverified.

Captured event files, ground-truth labels and original model-run output were absent from both worktrees. The reported 35/39 malicious incidents and 0/4 benign incidents cannot establish generalization. Actor familiarity correlates with class by design. The demo manually seeds a baseline, and evaluating against benign events also used to train a baseline risks leakage. Related events can include later traffic from the same actor. Report strict incident creation, escalations, failures and rule misses separately. Before using these numbers to choose a model, evaluate on held-out times and actors, with both familiar and unfamiliar actors in both classes, and audit actual agent-visible raw fields, resource names and neighbor events.

## Publication recommendation

Publish a follow-up PR from this branch targeting `feat/stratus-detections` after committing the reviewed edits and report. Its history includes main's merge of PR #20. Keep generated builds, local data, HARs and snapshots outside the PR. Review the real-AWS credential utilities separately before treating them as supported workflows.

The local integration is ready for teammate review. The open product decision is whether to retain Micro for future real inference or propose an approved model/profile, region, signing identity and permissions. Any change needs coordinated review of template.yaml, backend/infra/bedrock/client.py and model docs, scripts/floci-j11.py, scripts/demo.py, scripts/evaluate.py, the spike, IAM policies and model contract tests. This decision does not block reviewing the local stub integration.
