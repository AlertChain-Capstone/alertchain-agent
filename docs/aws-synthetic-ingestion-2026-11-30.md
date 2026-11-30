# AWS sandbox synthetic ingestion test

**PASS — November 30, 2026.** One custom EventBridge event delivered a fixed synthetic fixture to the deployed Lambda. The normalized alert appeared in DynamoDB before any direct Lambda invocation. A SigV4-signed alerts API request retrieved it. A later synchronous replay returned `duplicate` and preserved every stored value.

| Deployment | Verified value |
|---|---|
| Account, region, profile | `281466185607`, `us-east-2`, `alertchain` |
| Caller | Assumed role `AccountFullAccessRole` |
| Stack | `alertchain-sandbox`, ID suffix `9399d430-ecd4-11f1-bbc5-02394f73f601`, `CREATE_COMPLETE` |
| Deployed revision | `e401238d5a0768a5ae20c09f253141e3b7eb51e6` |
| Lambda and deployed ZIP SHA-256 (base64) | `alertchain-backend`, `byv6DUCmZfNotwYDEWRR7JPQp/zGGAE6JeKmA3wX2AE=` |
| API and table | `d0495uwdyh`, all ten routes configured for `AWS_IAM`; `alertchain-alerts` |

The fixture in the [test plan](aws-ingestion-test-plan.md) takes the CloudTrail normalization and conditional-write branch of the reviewed handler. It has neither an investigation-job discriminator nor HTTP request context. That branch returns immediately after storing the alert. The live alerts table had no DynamoDB stream enabled.

## Operations and results

The runner used the SAM Python runtime and Boto3 with the explicit profile and region. The operations below use AWS CLI names for reference. SDK retries were disabled. All times are UTC.

| Time | Command or operation | Evidence |
|---|---|---|
| 16:05:09 | `sts get-caller-identity`, `cloudformation describe-stacks/list-stack-resources`, `lambda get-function-configuration/get-policy`, `apigatewayv2 get-routes`, `events describe-rule/list-targets-by-rule`, `dynamodb describe-table/get-item --consistent-read` | Verified the deployment and absence of the fixture key. The generated test rule and permission ID were unused. |
| Before publication | `events put-rule`, `lambda add-permission`, `events put-targets` | Read back one default-bus rule matching source `alertchain.sandbox.smoke`, detail type `AlertChain ingestion smoke` and this run ID. Target `SyntheticFixture` held the fixed plan envelope. Lambda permission required the rule ARN and source account. |
| 16:05:25 | `events put-events` | Strong read again showed the key absent. Published once. Zero failed entries. EventBridge assigned ID `6d438a3e-7f06-2622-e883-4e0e34592bf0`. |
| 16:05:30 | `dynamodb get-item --consistent-read` | Observed the row within the three-minute polling window. Lambda had stored it at `2026-11-30T16:05:26.939019Z`. Verified the entire raw detail against the fixture. |
| 16:05:30 | SigV4 `GET /alerts/04a0d840-75bd-5460-9a76-f9bdb8d9bb04` | HTTP 200. ID, timestamps, severity, status, event name, principal, source, resource and region matched the stored item. API Gateway request ID `HqW_3ihiiYcEMUg=`. |
| 16:05:30 | `lambda invoke --invocation-type RequestResponse` with the same fixture, then `dynamodb get-item --consistent-read` | Status 200, no function error. Explicit result `{"alertId":"04a0d840-75bd-5460-9a76-f9bdb8d9bb04","outcome":"duplicate"}`. Invoke request ID `771258f7-9056-4758-bde3-ee94496b2f81`. |
| 16:05:31 | `events disable-rule/remove-targets/delete-rule`, `lambda remove-permission`, verification reads | Cleanup completed. A final strong read confirmed the original alert remained. |

## Retained evidence

- Alert ID `04a0d840-75bd-5460-9a76-f9bdb8d9bb04`; synthetic envelope ID `93877085-7bd6-4552-bb53-c23d74837738`; synthetic detail eventID `3dee8c7d-14e3-42ad-90b2-12ae503b7e6b`.
- Verified `DescribeParameters`, `LOW`, `New`, source label `AWS CloudTrail`, principal `alertchain-synthetic-smoke`, null resource and region `us-east-2`. Verified event time `2026-11-30T16:00:00.000000Z`, collection `ALERTS`, and the time-plus-ID index key.
- Detection matched all four expected values: `AC-CA-002`, `Discovery`, `T1526`, and `Cloud Service Discovery`.
- Complete DynamoDB wire items were saved locally as `before.json` and `after.json` under `%TEMP%/alertchain-smoke-f4e79aac30aa4d458c59080cb03cd35e-kooll1d1/`. Structural equality passed. Both canonical JSON snapshots had SHA-256 `1fe11a834de95d858eea1c8445d2d2472451da8bec0f8bf86a946e6b398f518e`.

Cleanup verified the run-specific rule ARN, description, pattern, target ARN and fixed input before removal. The rule and Lambda statement used the unique name `alertchain-smoke-f4e79aac30aa4d458c59080cb03cd35e`. The target list was empty before rule deletion, the rule lookup then returned absent, and the Lambda policy statements matched the pre-run baseline. Both deployed application rules remained enabled with their original Lambda target.

This run verified **synthetic EventBridge → Lambda → DynamoDB → protected API delivery**. The test rule supplied the CloudTrail-shaped input. The subsequent [genuine CloudTrail test](aws-genuine-cloudtrail-results-2026-11-30.md) verified capture and delivery through the deployed application rule. The signed API check used the deployment role; limited-tester permissions remain unverified. No Bedrock or investigation path was exercised.
