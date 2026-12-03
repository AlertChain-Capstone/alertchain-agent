# Haiku sandbox deployment completed after change-set review

## Final outcome

On December 1, 2026 at 20:05:32 Toronto time (December 2 at 01:05:32 UTC), stack `arn:aws:cloudformation:us-east-2:281466185607:stack/alertchain-sandbox/9399d430-ecd4-11f1-bbc5-02394f73f601` reached UPDATE_COMPLETE. Following explicit approval of all seven modifications and the two conditional replacements, the existing change set recorded below went from AVAILABLE to EXECUTE_COMPLETE. AWS CLI 2.40.3 verified the alertchain profile and target account before execution. The deployed and candidate processed templates, stack parameters, change-set creation time and stack update time matched the reviewed scope.

| Verification | Observed result |
| --- | --- |
| Backend artifact | All 464 archived files matched the staged package and tracked Python sources matched commit `96a7d45abd8fe52bcaae61077232d3ad76c5d4ef`. S3 object version `wWOuga7wmrH1fsS3rVXHTywuep5LPDMP` and the active Lambda had the same SHA-256, `v9LeNupDClM71jcLqT3KEv49BSeeOApq2luxh6GUYhM=` (base64). |
| Lambda | Active, LastUpdateStatus Successful, revision `3b56336e-6a3f-456f-b270-85598df6155e`. BEDROCK_MODEL_ID was `us.anthropic.claude-haiku-4-5-20251001-v1:0`. |
| IAM | The live execution role's AgentInvokeBedrock statements matched the reviewed policy. They allow bedrock:InvokeModel on the Ohio Haiku profile and its exact model in us-east-1, us-east-2 and us-west-2. The destination grant requires bedrock:InferenceProfileArn to equal the account's Ohio Haiku profile ARN. |
| Protected API | All ten routes on `d0495uwdyh` required AWS_IAM. Unsigned GET /health returned 403. Signed GET /health under AccountFullAccessRole returned 200 with `{"status":"ok"}`. |
| EventBridge | Both rules retained their pre-update patterns, ENABLED states, ARNs and complete Lambda target configurations. Both live permissions still granted events.amazonaws.com lambda:InvokeFunction on alertchain-backend, each scoped to its own rule ARN. Neither permission was replaced. Their physical IDs remained `alertchain-sandbox-GuardDutyInvokePermission-RsEMKMOq3PJn` and `alertchain-sandbox-SelectedCloudTrailInvokePermission-I8usI3sAVBWk`. |
| Audit trail | The dedicated trail reported IsLogging=false after completion. |

Deployment verification used configuration reads and health requests. The separate caller smoke test below verified Haiku inference under AccountFullAccessRole. Limited-tester IAM access was outside those checks. The update did not target application tables, the frontend or Floci.

## Caller inference smoke test — passed under revised authorization

Profile `alertchain` authenticated as the `AccountFullAccessRole` assumed role in account `281466185607`. One Converse request to `https://bedrock-runtime.us-east-2.amazonaws.com` used `us.anthropic.claude-haiku-4-5-20251001-v1:0`. It contained the single user message `Reply OK`, with `maxTokens=16`. The revised authorization allowed skipping pre-inference token counting.

| Result | Observed |
| --- | --- |
| Response and stop reason | `OK`, `end_turn` |
| Request ID | `c408b3ba-0015-4f4f-a51c-977c7d73f671` |
| Attempts | 1, with 0 retries |
| Token usage | 9 input, 4 output, 13 total. Cache reads and writes were zero. |
| Estimated inference cost | **USD 0.0000319**, below the USD 0.001 target. |

The estimate uses the published US geographic rates of USD 1.10 per million input tokens and USD 5.50 per million output tokens. This verifies inference for the signed-in caller only. Harneet separately reported successful Haiku inference through the deployed Lambda execution role and owns the FA2 `submit_conclusion` conclusion-format fix. This report contains no independent invocation trace for her run. End-to-end investigation completion remains unverified. [AWS geographic pricing table](https://aws.amazon.com/jp/blogs/news/amazon-bedrock-now-supports-japan-cross-region-inference/)

## Earlier caller preflight — stopped at token verification

Profile `alertchain` verified account `281466185607` in `us-east-2`. STS returned the `AccountFullAccessRole` assumed role. The active sandbox Lambda still selected `us.anthropic.claude-haiku-4-5-20251001-v1:0`.

The planned request contained one user message, `Reply OK`, with 16 output tokens maximum and one total attempt. The official US geographic rates were USD 1.10 per million input tokens and USD 5.50 per million output tokens. At the authorized 128-input-token limit the maximum charge would have been USD 0.0002288. [AWS geographic pricing table](https://aws.amazon.com/jp/blogs/news/amazon-bedrock-now-supports-japan-cross-region-inference/)

Ohio Bedrock Runtime returned ValidationException for CountTokens on the specified profile. AWS documents the Ohio Bedrock Mantle model ID `anthropic.claude-haiku-4-5` for the same model's count-only API. That endpoint returned HTTP 403 permission_error and reported that the model was unavailable for this account. Neither preflight produced a token count. This denial concerned Mantle token counting. The later Runtime Converse caller test succeeded. [AWS token-count guidance](https://docs.aws.amazon.com/bedrock/latest/userguide/count-tokens.html) · [AWS Haiku model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-anthropic-claude-haiku-4-5.html)

Converse attempts: **0**. Inference request ID and response text: none. Billed inference tokens: 0. Estimated inference cost: **USD 0**.

### Lambda-role check — stopped before calling Ask

Profile `alertchain` verified account `281466185607` in Ohio. Stack `alertchain-sandbox` was UPDATE_COMPLETE. API `d0495uwdyh` routed the IAM-protected `POST /incidents/{incidentId}/questions` to the active `alertchain-backend` Lambda, whose code hash matched the reviewed deployment. The deployed provider settings select Bedrock Haiku 4.5 in Ohio with the Lambda execution role `arn:aws:iam::281466185607:role/alertchain-sandbox-BackendExecutionRole-ESe4rYCw5yZk`. No Bedrock endpoint or credential override was active.

The handler reads an incident and its linked evidence, validates evidence ownership and returns a limitation before inference if the context is empty. A populated request makes one logical Converse call, with up to eight SDK retries and at most 600 output tokens per attempt. The evidence builder caps serialized evidence at 12,000 characters. The full prompt also includes system instructions, the question, the incident ID and message framing. The Ask path performs no application writes.

Complete strongly consistent DynamoDB scans of the two tables configured on this Lambda found **0 incidents and 0 evidence records**, one page each. There was no eligible prompt to estimate or submit under the USD 0.05 target. Signed Ask requests: **0**. Inference attempts: **0**. Inference cost: **USD 0**. There is no HTTP result, answer, citation, Lambda or Bedrock request ID, or model usage for this check. The earlier caller test passed. This Ask check produced no independent Lambda-role inference evidence.

### Original Lambda-role test proposal

Use one signed POST to the deployed incident question route for an existing sandbox incident with a small, approved, non-sensitive evidence record. First confirm it has evidence and that the deployed Ask provider selects Bedrock. Pre-count the exact system prompt, incident question and serialized evidence with an authorized Haiku counter. Proceed only at or below 1,024 input tokens with stable evidence. Send the API request once and disable caller retries. Verify a grounded answer citing the selected evidence so a local early-return limitation cannot be mistaken for inference.

Ask reads the existing incident and evidence and has no application database writes. Normal service logs and metrics are expected. The deployed gateway makes one logical Converse call, permits eight SDK retries (up to nine attempts in total), and caps output at 600 tokens per attempt. At the reviewed rates, charging all nine at both caps would cost at most **USD 0.0398376** for inference. This proposal needs its own budget. A strict one-attempt Lambda check would require a separately reviewed retry-setting change. If there is no suitable stored incident or the input cannot be counted, stop before calling the route.

On December 1, 2026, SAM packaged commit `96a7d45abd8fe52bcaae61077232d3ad76c5d4ef` from `feature/haiku-integration-review`. The reviewed helper targeted stack `alertchain-sandbox`, account `281466185607`, Ohio (`us-east-2`). AWS CLI 2.40.3 verified profile `alertchain` under `AccountFullAccessRole`. Local checks passed for 477 Python tests, 14 subtests, the translated SAM model/IAM/route contract, and imports in the network-isolated Linux x86_64 Lambda Python 3.12 runtime.

## Initial execution decision

Change set `arn:aws:cloudformation:us-east-2:281466185607:changeSet/samcli-deploy1796172927/cdf38a53-a21f-4577-9f41-1a53ed2bfc8f` proposed seven modifications. Execution was authorized for two in-place modifications only. The operator declined SAM's confirmation prompt.

| Resource | CloudFormation detail | Replacement |
| --- | --- | --- |
| BackendExecutionRole | Inline policies | False |
| BackendFunction | Code, environment and role ARN dependency | False |
| GuardDutyFindingsRule | Dynamic target reference to BackendFunction.Arn | False |
| SelectedCloudTrailRule | Dynamic target reference to BackendFunction.Arn | False |
| HttpApi | Dynamic API body reference to BackendFunction.Arn | False |
| GuardDutyInvokePermission | Dynamic function and rule ARN references | Conditional |
| SelectedCloudTrailInvokePermission | Dynamic function and rule ARN references | Conditional |

SAM uploaded the candidate backend object `db73b7368500e83f627eef40429f024b` and template `c9ac09af792780eb9b4bba3708d37bac.template` to the existing artifact bucket. CloudFormation left the change set unexecuted at this initial review. It ran after the subsequent approval recorded above.

## Pre-update deployment and rollback references

- Active Lambda artifact: `s3://aws-sam-cli-managed-default-samclisourcebucket-36eogzjqafvb/3a9ceb6ee454b5faefde0354b779d5ac`. S3 confirmed version `XREsxKHf2jYKrjV8yV9YQvTQz9omNQ9b`. Lambda CodeSha256 before and after the attempt was `byv6DUCmZfNotwYDEWRR7JPQp/zGGAE6JeKmA3wX2AE=`.
- Existing stack parameter and Lambda model: `us.amazon.nova-micro-v1:0`.
- Existing role: `alertchain-sandbox-BackendExecutionRole-ESe4rYCw5yZk`, inline policy `AgentInvokeBedrock`. Its single Allow statement grants `bedrock:InvokeModel` on the Ohio account's Nova Micro profile and `amazon.nova-micro-v1:0` foundation models in us-east-1, us-east-2 and us-west-2. The preflight snapshot of the policy and artifact is in the ignored local file `test-results/haiku-deploy-96a7d45/rollback.json`.
- The stack retained its previous UPDATE_COMPLETE state. Both application rules were ENABLED at preflight. The dedicated audit trail reported IsLogging=false before and after the attempt.
- API `d0495uwdyh` returned AWS_IAM for all ten routes. On the existing deployment the health verifier observed unsigned 403 and signed 200 with `{"status":"ok"}` under AccountFullAccessRole. This pre-update health check covered only the signed-in role and made no inference request.

At the initial review the deployment was paused pending explicit approval covering the additional resources and conditional replacements. The final outcome above records the subsequent approval and execution.
