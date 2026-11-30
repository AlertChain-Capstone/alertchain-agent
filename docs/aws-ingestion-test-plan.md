# Sandbox ingestion test plan

This was the plan for the synthetic test. See the [synthetic results](aws-synthetic-ingestion-2026-11-30.md) and the [subsequent genuine CloudTrail results](aws-genuine-cloudtrail-results-2026-11-30.md) for the completed runs.

Prepared against deployed commit `e401238d5a0768a5ae20c09f253141e3b7eb51e6` and fetched main `dbe64a06dcbb98a85b48a4b79fc680f5999bb618`. Only the deployment report differs. The live Lambda CodeSha256 is `byv6DUCmZfNotwYDEWRR7JPQp/zGGAE6JeKmA3wX2AE=`. It matches the stack-owned SAM ZIP; its 44 production Python files match the reviewed commit after newline normalization.

## Fixture and preconditions

Save this ASCII JSON as `envelope.json` in a temporary working directory. This is a deliberately synthetic fixture; the IAM user, timestamp and API call in its detail are test values. No SSM action or IAM user creation is necessary.

```json
{
  "version": "0",
  "id": "93877085-7bd6-4552-bb53-c23d74837738",
  "detail-type": "AWS API Call via CloudTrail",
  "source": "aws.ssm",
  "account": "281466185607",
  "time": "2026-11-30T16:00:00Z",
  "region": "us-east-2",
  "resources": [],
  "detail": {
    "eventID": "3dee8c7d-14e3-42ad-90b2-12ae503b7e6b",
    "eventTime": "2026-11-30T16:00:00Z",
    "eventSource": "ssm.amazonaws.com",
    "eventName": "DescribeParameters",
    "awsRegion": "us-east-2",
    "userIdentity": {
      "type": "IAMUser",
      "userName": "alertchain-synthetic-smoke"
    },
    "requestParameters": {},
    "userAgent": "alertchain-synthetic-ingestion-test"
  }
}
```

The deployed CloudTrail pattern returned true for this fixture with `events test-event-pattern`. The local normalizer produced alert ID `04a0d840-75bd-5460-9a76-f9bdb8d9bb04` (UUIDv5, URL namespace, name `cloudtrail:3dee8c7d-14e3-42ad-90b2-12ae503b7e6b`). A pattern match does not invoke a target.

## Proposed run after approval

Run the commands in PowerShell with AWS CLI 2.40.3 first on PATH, in a clean shell. Use a temporary directory for the fixture and result files. Check the exit status of each CLI operation before continuing. This test intentionally leaves one clearly marked synthetic alert.

```powershell
$env:AWS_PROFILE = 'alertchain'
$env:AWS_DEFAULT_REGION = 'us-east-2'
$env:AWS_IGNORE_CONFIGURED_ENDPOINT_URLS = 'true'
$env:AWS_PAGER = ''
$account = aws sts get-caller-identity --query Account --output text
if ($LASTEXITCODE -or $account -ne '281466185607') { throw 'Account check failed' }
$id = '04a0d840-75bd-5460-9a76-f9bdb8d9bb04'
@{alertId=@{S=$id}} | ConvertTo-Json -Compress | Set-Content -Encoding ascii key.json
function Read-TestAlert {
    $json = aws dynamodb get-item --consistent-read --table-name alertchain-alerts --key file://key.json --output json
    if ($LASTEXITCODE) { throw 'Alert lookup failed' }
    ($json | ConvertFrom-Json).Item
}
if (Read-TestAlert) { throw 'Fixture ID already exists. Preserve it and select a new eventID before testing.' }
```

### EventBridge delivery

The two deployed rules select reserved AWS sources. A customer PutEvents request must use a custom source. For a controlled synthetic test, provision a **test-only rule** on the existing default bus, a target with the fixed fixture as constant input, and one Lambda resource-policy statement restricted to that rule. No code, existing rule, execution-role policy, trail or detector change is required. Get approval for these temporary resources and their later removal. Check that the rule name and statement ID are unused first; stop on collision. Keep the fixture fixed so a publisher cannot supply arbitrary Lambda input.

```powershell
$rule = 'alertchain-smoke-3dee8c7d'
$function = 'arn:aws:lambda:us-east-2:281466185607:function:alertchain-backend'
$pattern = @{source=@('alertchain.sandbox.smoke'); 'detail-type'=@('AlertChain ingestion smoke'); detail=@{run=@('3dee8c7d')}}
$pattern | ConvertTo-Json -Depth 5 -Compress | Set-Content -Encoding ascii pattern.json
$ruleArn = aws events put-rule --name $rule --event-bus-name default --event-pattern file://pattern.json --state ENABLED --query RuleArn --output text
if ($LASTEXITCODE) { throw 'Test rule creation failed' }
aws lambda add-permission --function-name alertchain-backend --statement-id $rule --principal events.amazonaws.com --action lambda:InvokeFunction --source-account 281466185607 --source-arn $ruleArn
$target = @{Id='SyntheticFixture'; Arn=$function; Input=(Get-Content envelope.json -Raw)}
ConvertTo-Json -InputObject @($target) -Compress | Set-Content -Encoding ascii targets.json
aws events put-targets --rule $rule --event-bus-name default --targets file://targets.json
```

Require `FailedEntryCount=0`, confirm the target/permission and allow rule propagation. Publish **once**, saving the response event ID.

```powershell
$entry = @{Source='alertchain.sandbox.smoke'; DetailType='AlertChain ingestion smoke'; EventBusName='default'; Detail='{"run":"3dee8c7d"}'}
ConvertTo-Json -InputObject @($entry) -Compress | Set-Content -Encoding ascii entry.json
aws events put-events --entries file://entry.json
```

Require zero failed entries. Poll `Read-TestAlert` every five seconds for up to three minutes. The first appearance of this previously absent ID must follow the custom event and **precede any direct Lambda invocation**. Capture the complete DynamoDB item and UTC observation time. Check the dedicated rule's CloudWatch invocation/failure metrics if delivery is delayed. If no item arrives, stop and diagnose; do not inject it directly to pass this step.

| Stored field | Expected |
|---|---|
| alertId, alertCollection | `04a0d840-75bd-5460-9a76-f9bdb8d9bb04`, `ALERTS` |
| eventName, severity, status | `DescribeParameters`, `LOW`, `New` |
| source, principal, region, resource | `AWS CloudTrail`, `alertchain-synthetic-smoke`, `us-east-2`, null |
| eventTime, eventTimeAlertId | `2026-11-30T16:00:00.000000Z`, that timestamp followed by `#` and the alert ID |
| createdTime, rawEvent | First ingestion time in UTC, exact fixture detail including synthetic userAgent |
| detection | `AC-CA-002`, `Discovery`, `T1526`, `Cloud Service Discovery` |

### Signed retrieval

Using the login-capable Python environment from the sandbox access runbook, run the following Python snippet. Use the signed API response to check ID, event name and severity against the saved row. The deployer's effective access is separate from a health-only tester grant, which does not cover the alerts path.

```python
from http.client import HTTPSConnection
import json
import boto3
from botocore.auth import SigV4Auth
from botocore.awsrequest import AWSRequest

region = "us-east-2"
host = "d0495uwdyh.execute-api.us-east-2.amazonaws.com"
alert_id = "04a0d840-75bd-5460-9a76-f9bdb8d9bb04"
path = "/alerts/" + alert_id
creds = boto3.Session(profile_name="alertchain", region_name=region).get_credentials()
request = AWSRequest(method="GET", url=f"https://{host}{path}")
SigV4Auth(creds.get_frozen_credentials(), "execute-api", region).add_auth(request)
conn = HTTPSConnection(host, timeout=30)
try:
    conn.request("GET", path, headers=dict(request.headers))
    response = conn.getresponse()
    if response.status != 200:
        raise RuntimeError(f"Signed alert lookup returned {response.status}")
    alert = json.loads(response.read())
    assert (alert["id"], alert["eventName"], alert["severity"], alert["status"],
            alert["principal"]) == (alert_id, "DescribeParameters", "LOW", "New",
                                    "alertchain-synthetic-smoke")
    print("Signed alert retrieval passed", alert_id)
finally:
    conn.close()
```

### Acknowledged duplicate

Save the pre-replay full item. Synchronously replay the same fixture to the same Lambda so the application return value is observable. The first delivery traverses EventBridge; this second delivery explicitly tests handler idempotency. An async PutEvents receipt alone cannot establish that Lambda processed a duplicate.

```powershell
$before = Read-TestAlert
if (-not $before) { throw 'Missing EventBridge-delivered item' }
aws lambda invoke --function-name alertchain-backend --invocation-type RequestResponse --cli-binary-format raw-in-base64-out --payload fileb://envelope.json duplicate.json
Get-Content duplicate.json
$after = Read-TestAlert
$before | ConvertTo-Json -Depth 30 | Set-Content -Encoding ascii before.json
$after | ConvertTo-Json -Depth 30 | Set-Content -Encoding ascii after.json
python -c "import json; load=lambda p:json.load(open(p)); assert load('duplicate.json')=={'alertId':'04a0d840-75bd-5460-9a76-f9bdb8d9bb04','outcome':'duplicate'}; assert load('before.json')==load('after.json')"
```

Require status 200 with no FunctionError, the exact duplicate response, and identical complete item including createdTime, rawEvent, detection and index keys. Do not delete the row. After testing, disable the dedicated test rule and arrange removal of only its target, rule and unique permission under the approved cleanup scope.

## Without infrastructure changes

After separate approval for a test write, substitute a synchronous invoke with the same fixture for the first PutEvents path. Require `inserted` on first invocation, then perform the same signed lookup and duplicate checks. This proves the deployed handler, table and API path. It provides no live EventBridge delivery evidence. Use a fresh eventID for a later independent EventBridge run.

A genuine CloudTrail test is separate. No trail or event data store was visible in Ohio, including shadow trails. For a later authorized read-only `DescribeParameters` test, an active logging trail must capture read management events and the rule must use `ENABLED_WITH_ALL_CLOUDTRAIL_MANAGEMENT_EVENTS`; its current state is `ENABLED`. Correlate the real CloudTrail eventID to the stored UUID and signed API result. Do not enable logging or change the production rule as part of this plan.
