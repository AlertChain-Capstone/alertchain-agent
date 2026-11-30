# Genuine CloudTrail ingestion verification plan

The live run passed after the [synthetic test](aws-synthetic-ingestion-2026-11-30.md). A genuine SSM event reached the deployed EventBridge rule, Lambda persisted the alert, and signed requests retrieved both detail and raw data. Archival of this particular probe in S3 remains unverified. Cleanup restored the rule to `ENABLED` and stopped logging on the dedicated trail while preserving the resources, logs and alert. The baseline and procedure below describe the original test window. See the [results report](aws-genuine-cloudtrail-results-2026-11-30.md) for the tested revisions and evidence.

## Observed baseline, November 30, 2026

STS confirmed account `281466185607`, profile `alertchain`, assumed role `AccountFullAccessRole`. In `us-east-2` the `alertchain-sandbox` stack was `CREATE_COMPLETE`, with API `d0495uwdyh`. CloudTrail returned zero trails including shadow trails and zero event data stores. There was no trail on which to inspect logging status or selectors.

The default bus had two enabled rules. `alertchain-sandbox-SelectedCloudTrailRule-4CFxyuJMdBaq` already matches `AWS API Call via CloudTrail`, source `aws.ssm`, detail source `ssm.amazonaws.com`, and action `DescribeParameters`. Its sole target is `AlertchainBackend` on `alertchain-backend`, with the original event as input. The Lambda permission is restricted to that rule ARN. The second rule matches GuardDuty findings.

AWS requires a logging trail covering the call and delivers service events via CloudTrail to the default bus. Read-only management calls such as SSM DescribeParameters require the rule state `ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS`. Event History also exists independently of trails. A lookup hit proves recording; it cannot establish target delivery. [CloudTrail delivery to EventBridge](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-service-event-cloudtrail.html) · [Read-only management events](https://docs.aws.amazon.com/eventbridge/latest/userguide/eb-service-event-cloudtrail-management.html) · [SSM events](https://docs.aws.amazon.com/eventbridge/latest/ref/events-ref-ssm.html)

## Proposed change sets — execute only after approval

1. Recheck STS, stack ownership, routes, rules and `cloudtrail describe-trails --include-shadow-trails`. For each candidate, call `get-trail-status` and `get-event-selectors` using its ARN in its home Region. Reuse a healthy logging trail covering Ohio and SSM management reads, including an organization or multi-Region trail. Leave its configuration under its owner's control. If selectors/status cannot be inspected, resolve access before creating another copy.
2. With the currently observed empty inventory, propose stack `alertchain-sandbox-audit` from [the standalone CloudFormation template](../infra/cloudtrail-read-management.yaml). Check the proposed stack and trail name are available. Expect three additions: one generated-name S3 bucket, one bucket policy, and the same-named single-Region trail. S3 uses public access blocking, bucket-owner enforcement, versioning and SSE-S3. The policy requires TLS and grants CloudTrail ACL-check and account-prefix write access restricted to this trail ARN. Log file validation is on. The trail uses read-only management events with global service events off. No data events, Lake, Insights, KMS key or CloudWatch Logs delivery are provisioned. Trail management selectors cannot filter down to this single API name; expect other regional reads. [Bucket policy requirements](https://docs.aws.amazon.com/awscloudtrail/latest/userguide/create-s3-bucket-policy-for-cloudtrail.html) · [Selector limits](https://docs.aws.amazon.com/awscloudtrail/latest/APIReference/API_AdvancedFieldSelector.html)
3. In the application stack, set the new `CloudTrailRuleState` parameter to `ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS`. It defaults to the existing `ENABLED` setting for existing workflows including Floci. Expect **one in-place modification** to `SelectedCloudTrailRule.State`. The complete detection pattern, target, Lambda permission, IAM authentication and model configuration stay as reviewed. Any matching read in the existing pattern can now trigger ingestion.

Future PowerShell commands for review, from the repository root, using the login-capable AWS CLI:

```powershell
$env:AWS_PROFILE = 'alertchain'
$env:AWS_DEFAULT_REGION = 'us-east-2'
$env:AWS_IGNORE_CONFIGURED_ENDPOINT_URLS = 'true'
$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -or $account -ne '281466185607') { throw 'Account check failed' }
aws cloudformation deploy --stack-name alertchain-sandbox-audit --template-file infra/cloudtrail-read-management.yaml --no-execute-changeset
```

For the application change set, reuse the exact previously deployed S3 object. Avoid a new build or ZIP upload. Check the live processed function's S3 bucket and key plus Lambda CodeSha256 against the [deployment evidence](aws-ingestion-test-plan.md) before substituting the existing object in a temporary packaging copy. Stop if the stack revision differs. In a clean shell with no other SAM parameter overrides:

```powershell
$source = [IO.File]::ReadAllText((Resolve-Path template.yaml))
$from = '      CodeUri: backend/'
if ([regex]::Matches($source, [regex]::Escape($from)).Count -ne 1) { throw 'Review packaging path' }
$uri = 's3://aws-sam-cli-managed-default-samclisourcebucket-36eogzjqafvb/3a9ceb6ee454b5faefde0354b779d5ac'
$packaged = Join-Path $env:TEMP ("alertchain-rule-" + [guid]::NewGuid() + ".yaml")
[IO.File]::WriteAllText($packaged, $source.Replace($from, "      CodeUri: $uri"))
aws cloudformation deploy --stack-name alertchain-sandbox --template-file $packaged --capabilities CAPABILITY_IAM --parameter-overrides CloudTrailRuleState=ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS --no-execute-changeset
```

Review each returned change-set ARN with `aws cloudformation describe-change-set --change-set-name <arn>`. Stop for any ownership conflict, replacement, deletion, additional resource, Lambda code modification, or IAM change. After approval execute the specific reviewed ARN and wait for the respective stack completion. Verify trail logging, selectors, absence of a current delivery error, and the rule's final state, ARN, entire pattern, target, Lambda permission and IAM routes. Confirm the only rules targeting this Lambda on the default bus are the two application rules and that only the CloudTrail rule matches this event. Allow configuration propagation before testing.

## One bounded probe

Use the existing Python environment with login-capable boto3/botocore and CRT. Run this once after the above checks. Substitute the actual ARN if reusing another trail.

```powershell
python scripts/verify_cloudtrail_ingestion.py --trail-arn arn:aws:cloudtrail:us-east-2:281466185607:trail/alertchain-sandbox-audit
```

- Record a quiet UTC test window. The script strongly reads all pre-call alert IDs using a paginated key-only scan, capped at 20 pages of 100. Abort if the cap is exhausted. AWS assigns the CloudTrail eventID after the call, so a pre-call GetItem on its derived key is impossible. Run without concurrent cleanup; a strongly consistent scan does not provide whole-table snapshot isolation.
- Issue one SSM `DescribeParameters` request filtered by an exact random name, `MaxResults=1`, without retries or pagination. The call reads metadata, creates no parameter, and retrieves no value. Record STS caller ARN, UTC and the AWS response request ID. If the call times out, inspect history before considering another run.
- Poll regional Event History for up to 15 minutes, filtered by action and starting time. Join on the SSM request ID, caller ARN, account, Region, service and action. Print the actual CloudTrail eventID. Compute UUIDv5 in the URL namespace over `cloudtrail:<eventID>` and require absence from the pre-call baseline.
- Perform at most 36 strongly consistent GetItem calls on that key, five seconds apart. Require event name, event time and index key, `New`, `LOW`, caller principal, region, null resource, `AC-CA-002`, `T1526` and the detection labels. Compare raw event identity, request ID, caller, parameters, timestamps and source against the CloudTrail record.
- Sign both `GET /alerts/{id}` and `GET /alerts/{id}/raw-event` for `execute-api` in Ohio. Both must return 200. Check normalized data against the stored row and the entire raw response against stored raw detail in memory. Record IDs and pass/fail only; omit headers and raw identity details from the report.
- Capture the deployed rule's `AWS/Events` invocation and failure metrics for the UTC window, using its `RuleName` dimension, and the Lambda invocation/error metrics as corroboration. Metrics are aggregated and can lag. For trail-specific S3 archival evidence, inspect the private `AWSLogs/281466185607/CloudTrail/us-east-2/YYYY/MM/DD/` files for the same eventID and requestID, allowing up to 15 more minutes. Record the matching object key, never its contents. Report S3 delivery as pending if that match is unavailable.
- Report recording, rule/target evidence, persistence, and both API checks separately. A history hit with no row means recording passed and ingestion is unverified. A stored row with HTTP 403 means retrieval failed for the tested identity. On timeout inspect selectors, delivery errors, rule metrics and Lambda errors. Retain all data and the previous synthetic evidence. No replay or substitute invocation is part of this procedure.

## Permissions, charges and end state

Inventory reads succeeded. Effective permission to create/start/stop a trail, set its event selectors, create/configure its bucket and policy, update the rule through CloudFormation, and read SSM metadata has not been exercised. An explicit organization deny was previously observed for GuardDuty discovery. That observation establishes no CloudTrail or SSM deny. Require the owning administrator to resolve any explicit deny; keep the restriction intact. The verifier also needs trail/status/selector reads, EventBridge rule/target reads, `cloudtrail:LookupEvents`, table Scan/GetItem and `execute-api:Invoke` on both alert routes. A health-only tester grant is insufficient. The separate archival check needs scoped S3 List/Get access.

The first management-event copy delivered to S3 in a Region has no CloudTrail delivery charge. Overlapping copies cost **USD 2.00 per 100,000 events**, or USD 0.02 for 1,000 additional copies. Event History is free. Classic EventBridge ingestion of AWS management events is free. The test still consumes S3 storage and requests, including digest files, and normal API Gateway, Lambda, CloudWatch Logs and DynamoDB usage. The baseline scan reads item capacity even with a key-only projection. Costs scale with **all qualifying Ohio management reads during the logging window** and subsequent retention. Recheck trail overlap at execution. No fixed total or free-tier credit is assumed. [CloudTrail pricing](https://aws.amazon.com/cloudtrail/pricing/) · [EventBridge pricing](https://aws.amazon.com/eventbridge/pricing/) · [S3 pricing](https://aws.amazon.com/s3/pricing/) · [Parameter Store pricing](https://aws.amazon.com/systems-manager/pricing/)

After evidence collection, keep the alert, security logs, and application stack. If ongoing coverage is desired, both settings can remain active with continuing usage charges. For a test-only window, first verify delivery of the final security logs. With separate approval, review a rule-only change set restoring `CloudTrailRuleState=ENABLED`, then update **only the dedicated audit stack** with `Logging=false` via a reviewed change set. Confirm the rule state, trail stopped status, and retained log objects. If an existing trail was reused, leave it running under its owner's policy. Do not run application teardown, empty a bucket, expire versions, or delete a stack as cleanup. The dedicated trail, retained bucket and policy remain, preserving log and digest files; storage charges continue.
