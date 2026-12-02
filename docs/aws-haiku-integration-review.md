# Haiku sandbox integration review

Reviewed main `9c29488518851f4ce528cda48f2fb37b91baa3e1` on 2026-12-01. It includes Mattias's optional OpenAI Ask provider (PR #25) and Harneet's investigation, detection and frontend changes (PR #26). The earlier handoff is preserved at `bb742cea95bc08efcd29e2910b646adfb9c33f7c` on `feature/haiku-sandbox-review`.

## Provider and access

Investigations use Bedrock Runtime Converse. Ask defaults to Bedrock when ASK_PROVIDER is empty or set to bedrock. Both use BEDROCK_MODEL_ID and BEDROCK_REGION on AWS with the Lambda execution role. Setting ASK_PROVIDER=openai selects OpenAI Responses for Ask alone. That option requires server-side OPENAI_API_KEY and optionally OPENAI_MODEL (default gpt-6.2-sol) and OPENAI_MAX_OUTPUT_TOKENS (default 2048). The sandbox update uses Bedrock for both features and requires no provider key.

The browser sends unsigned fetch requests. The ten AWS application routes require SigV4. Local Floci accepts unsigned reads. For hosted browser access, the team would need a server-side signing proxy with authenticated sessions or a browser login issuing temporary scoped AWS credentials and a SigV4 client. CORS and frontend environment variables supply no user identity.

## Local verification

The merged frontend queried the existing Floci API through a local Vite server with mock mode disabled. The all-time list contained 35 stored alerts. A real row matched the combined event-name search, source, severity and status filters. Its normalized detail opened and its rendered raw JSON matched the raw-event API response. A unique search returned the empty state. Clearing filters reset the controls and sent a fresh 24-hour query. A deliberately delayed and aborted list request showed loading and the retriable error. Retry retrieved the original row from the backend. All application requests in this exercise were reads.

These results cover the browse/detail flows in the repository's J11 API and Visual Paradigm mapping. The shared Visual Paradigm project itself was outside this review. Clear filters restores Last 24 hours, so older rows reappear under All time. The J11 guide now documents that distinction and the local frontend deployment's live default.

## Proposed AWS update

1. Record the approved integration commit before packaging. Verify STS account 281466185607, stack alertchain-sandbox, API d0495uwdyh and region us-east-2. The read-only preflight found UPDATE_COMPLETE, Lambda active with Nova Micro, no Ask provider override and CloudTrailRuleState=ENABLED. Record the current stack parameters, code artifact reference and role policy for rollback without exporting secret values. Check existing endpoint and credential overrides are empty. Use a clean profile environment.
2. Build and verify Linux CPython 3.12 x86_64 dependencies with the existing vendoring workflow. Package the reviewed merged backend, including its provider and detection code. The AWS script explicitly passes BedrockModelId=us.anthropic.claude-haiku-4-5-20251001-v1:0. The local bootstrap and update use Nova for the Floci stub.
3. After deployment approval, use CLI 2.40.3 and SAM with the following PowerShell invocation. Inspect the SAM change set at its confirmation prompt. Expected changes are the packaged Lambda code and model environment on BackendFunction, and the inline AgentInvokeBedrock policy on BackendExecutionRole. SAM may upload artifacts to the existing artifact bucket. Stop on replacements, additions, deletions, route or rule changes, changes to other parameters, or policy denial.

~~~powershell
$env:AWS_PROFILE = 'alertchain'
$env:AWS_IGNORE_CONFIGURED_ENDPOINT_URLS = 'true'
$env:AWS_REGION = 'us-east-2'
.\scripts\deploy.ps1 -StackName alertchain-sandbox -ExpectedAccountId 281466185607 -Region us-east-2
~~~

4. The proposed role allows only bedrock:InvokeModel on the Ohio account profile and the exact Haiku foundation model in us-east-1, us-east-2 and us-west-2. The destination statement requires bedrock:InferenceProfileArn to equal that profile ARN. The active profile returned exactly those destinations. Harneet approved this routing for sandbox requests. Effective AWS organization policy and actual runtime invocation are still unverified. Floci credential export is outside this approval. [AWS profile IAM requirements](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-profiles-prereq.html)
5. Verify UPDATE_COMPLETE, code hash, model and effective role policy, all ten route authorizers, and unchanged EventBridge rule state. Run `python scripts/verify_sandbox_health.py --api-id d0495uwdyh --profile alertchain` and require unsigned 403 and signed 200. Preserve the audit trail, alerts and remaining data. If rollback is required, review a change set restoring the prior packaged backend, Nova parameter and previous role policy together.

## Separately approved inference smoke test

Use one standard non-streaming Bedrock Runtime Converse call signed by an explicitly approved test identity through the Ohio endpoint and the exact Haiku profile. Send only “Reply OK.” Omit tools, evidence, reasoning configuration and caching. Verify the input is at most 128 billable tokens before inference, set maxTokens=16 and AWS_MAX_ATTEMPTS=1, and stop on the first response or error. Recheck source-region prices first. At USD 1.10 and 5.50 per million input and output tokens, respectively, the maximum token charge is USD 0.0002288 against a USD 0.001 ceiling. Record the caller, request ID, usage and stop reason. A CLI probe verifies that principal only. An investigation can run multiple turns and writes application data and is outside this probe. [AWS Bedrock pricing](https://aws.amazon.com/bedrock/pricing/)
