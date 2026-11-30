# Genuine CloudTrail ingestion verification — November 30, 2026

## Source and scope

The run used `feature/genuine-cloudtrail-verification` at `b5a5f400dfc330ced0e79f4acca219026f8dace8` in account `281466185607`, region `us-east-2`, profile `alertchain`. The backend remained at deployed revision `e401238d5a0768a5ae20c09f253141e3b7eb51e6`, Lambda code SHA-256 `byv6DUCmZfNotwYDEWRR7JPQp/zGGAE6JeKmA3wX2AE=`. API ID was `d0495uwdyh`. Both pre-existing untracked synthetic-test documents were preserved.

Preflight found zero regional or shadow trails and no existing audit stack. The application stack ID ended in `9399d430-ecd4-11f1-bbc5-02394f73f601`. The package referenced the same previously deployed S3 artifact. The application change set carried forward all seven existing parameter values and SAM-generated resource metadata. Its only resource change was the existing rule's State property. After the update, its pattern, sole untransformed Lambda target and invocation permission matched the baseline, and all ten HTTP routes required AWS_IAM.

## Change sets

All change sets below were inspected before execution in Ohio. IDs use ARN prefix `arn:aws:cloudformation:us-east-2:281466185607:changeSet/`.

| Stack | Change-set ID | Reviewed changes |
|---|---|---|
| alertchain-sandbox-audit | `genuine-read-162221/86236d07-f14d-4c0a-b974-0247c81b3a51` | Added only LogBucket, LogPolicy and Trail |
| alertchain-sandbox | `genuine-read-162221/1dbc849e-fc01-41c2-9c4e-401756291104` | SelectedCloudTrailRule.State from ENABLED to ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS, in place |
| alertchain-sandbox | `restore-162525/92c6d509-b9f2-49f5-99e1-baf9758e4e26` | Restore State to ENABLED, in place |
| alertchain-sandbox-audit | `restore-162525/fccc2f13-8ff1-44d3-8e70-8a21fa626d8a` | Trail.IsLogging from true to false, in place |

## Probe evidence

The dedicated Ohio-only trail was logging read-only management events. The reviewed verifier completed its strongly consistent pre-call key scan (one existing key) and started the probe at 16:23:56 UTC. It issued one SSM DescribeParameters request with a random exact-name filter and MaxResults=1. The verifier had no SDK retries or SSM pagination. No parameter was created or changed.

| Stage | Result |
|---|---|
| Caller | `arn:aws:sts::281466185607:assumed-role/AccountFullAccessRole/34d81458-3091-702a-ad40-52ce0e718384` |
| CloudTrail recording | PASS. Ohio Event History matched SSM request `d333fc3b-1130-4de0-9410-cd04c94fddba` and event `3ba32451-347f-463d-b9e0-27e01724a41b` by caller, service, action, account and region. |
| EventBridge delivery | PASS. The genuine event's normalized alert appeared without any other ingestion action. On the deployed CloudTrail rule, CloudWatch showed one TriggeredRules and one Invocations count in the 16:23 UTC minute. FailedInvocations returned no datapoints. For 16:23–16:26 UTC, Lambda had three invocations and zero recorded errors, consistent with ingestion and two API reads. These metrics are aggregated. |
| DynamoDB persistence | PASS. The derived UUID `a9c6577e-6f71-5fd5-8ff4-023b57d95e3b` was absent from the baseline. A consistent GetItem returned the normalized DescribeParameters alert in alertchain-alerts. Event and request IDs, timestamps, caller identity, request parameters, account, Region, index key and detection metadata matched; severity LOW and status New. |
| Signed API retrieval | PASS. Both GET /alerts/{id} and GET /alerts/{id}/raw-event returned 200. The normalized response matched the row, and the complete raw response matched stored raw detail in memory. The test used AccountFullAccessRole. Limited-tester permissions remain unverified. |
| S3 archival of the specific event | UNVERIFIED. The bounded 15-minute check inspected two compressed log files under the account's Ohio date prefix. Neither contained the matching request and event. Other events reached S3. The first file's earliest event was 16:24:05 UTC, after the probe at 16:23:57 UTC. This does not establish permanent absence. |

## Retention and cleanup

A subsequent strongly consistent read confirmed alert `a9c6577e-6f71-5fd5-8ff4-023b57d95e3b` remained, with event time 16:23:57 UTC and creation time 16:24:06.228509 UTC. Both cleanup change sets completed. The application rule again reports `ENABLED`; its original pattern, target and Lambda permission were verified. The deployed application remains active.

The dedicated audit stack ID ends in `38e23310-ecda-11f1-90d3-06ffc2ada065`. CloudTrail confirmed `IsLogging=false` and stop time 16:39:48 UTC. Both stacks reported `UPDATE_COMPLETE`. The trail, bucket `alertchain-sandbox-audit-logbucket-lbplbcxzyfip`, bucket policy and stored objects were retained. The bucket has versioning, SSE-S3 and all four public-access blocks enabled. Retained storage can continue to incur charges. No shared trail was used or changed.

The test covered one SSM read event. Other rule branches, GuardDuty, investigations, Bedrock and the frontend were outside the test. No replay, synthetic event, direct Lambda invocation or manual write was used.
